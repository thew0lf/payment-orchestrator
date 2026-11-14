"""Streaming detectors over synthetic event streams. Every fire must validate as rule.fired."""
from __future__ import annotations

import json
import pathlib

import jsonschema
import pytest

from risk_scoring.detectors import Detectors, run

ROOT = pathlib.Path(__file__).resolve().parents[1]
EVENTS = ROOT.parents[2] / "contracts" / "events"
RULE_FIRED = json.loads((EVENTS / "rule" / "rule.fired.v1.json").read_text())


@pytest.fixture
def det() -> Detectors:
    return Detectors.from_yaml((ROOT / "rules" / "detectors.yaml").read_text())


def at(minute: float) -> str:
    from datetime import datetime, timedelta, timezone

    return (datetime(2026, 11, 14, 10, tzinfo=timezone.utc) + timedelta(minutes=minute)).isoformat().replace("+00:00", "Z")


def ev(event_type: str, minute: float, tenant: str = "ten_1", **body) -> dict:
    return {"eventType": event_type, "tenant": {"tenantId": tenant}, "occurredAt": at(minute), "body": body}


def money(minor: int) -> dict:
    return {"amount_minor": minor, "currency": "USD"}


def feed(det: Detectors, events: list[dict]) -> list:
    fired = []
    for e in events:
        for f in det.handle(e):
            jsonschema.validate(f.body(), RULE_FIRED)
            fired.append(f)
    return fired


def test_card_testing_fires_once_per_cohort_on_small_declines(det):
    events = []
    for i in range(30):
        pid = f"pay_{i}"
        events.append(ev("payment.created", i * 0.1, payment_id=pid, customer_id=f"cus_{i}", amount=money(100), fraud_signals={"fingerprint": f"fp_{i}", "bin": "411111"}))
        if i % 4 == 0:
            events.append(ev("payment.authorized", i * 0.1, payment_id=pid, merchant_account_id="ma_a", processor_id="p", processor_transaction_id=f"t{i}", amount=money(100)))
        else:
            events.append(ev("payment.declined", i * 0.1, payment_id=pid, attempt_number=1, merchant_account_id="ma_a", decline={"code": "do_not_honor"}, terminal=True))
    fired = feed(det, events)
    cohorts = sorted((f.subject_type, f.subject_id) for f in fired if f.rule_id == "card-testing")
    assert cohorts == [("bin", "411111"), ("merchant_account", "ma_a")]
    assert all(f.mode == "shadow" and not any(e["applied"] for e in f.body()["effects"]) for f in fired)


def test_ordinary_traffic_and_large_amounts_do_not_look_like_card_testing(det):
    events = []
    for i in range(40):
        pid = f"pay_{i}"
        events.append(ev("payment.created", i, payment_id=pid, customer_id=f"cus_{i}", amount=money(9900), fraud_signals={"fingerprint": f"fp_{i}"}))
        events.append(ev("payment.declined", i, payment_id=pid, attempt_number=1, merchant_account_id="ma_a", decline={"code": "insufficient_funds"}, terminal=True))
    assert feed(det, events) == []


def test_enumeration_on_one_device(det):
    events = [ev("payment.created", i, payment_id=f"pay_{i}", customer_id=f"cus_{i}", amount=money(2000), fraud_signals={"fingerprint": f"fp_{i}", "device": "dev_9"}) for i in range(7)]
    fired = feed(det, events)
    assert [(f.rule_id, f.subject_type, f.subject_id) for f in fired] == [("enumeration", "device", "dev_9")]
    assert fired[0].evidence == {"distinct_cards": 6}


def test_refunds_beyond_captures_for_a_customer(det):
    events = [
        ev("payment.created", 0, payment_id="pay_1", customer_id="cus_1", amount=money(5000)),
        ev("payment.captured", 1, payment_id="pay_1", amount=money(5000)),
        ev("refund.succeeded", 2, refund_id="re_1", payment_id="pay_1", amount=money(5000)),
    ]
    assert feed(det, events) == []
    fired = feed(det, [ev("refund.succeeded", 3, refund_id="re_2", payment_id="pay_1", amount=money(1))])
    assert [(f.rule_id, f.subject_id) for f in fired] == [("refund-abuse", "cus_1")]


def test_large_payout_soon_after_a_new_destination_but_not_after_the_window(det):
    added = ev("payee.destination_added", 0, payee_id="pye_1", destination_id="dst_2", kind="bank_account", currency="USD")
    soon = ev("payout.created", 60, payout_id="po_1", payee_id="pye_1", amount=money(250000), speed="standard", provider_id="prov")
    small = ev("payout.created", 61, payout_id="po_2", payee_id="pye_1", amount=money(5000), speed="standard", provider_id="prov")
    later = ev("payout.created", 60 * 80, payout_id="po_3", payee_id="pye_1", amount=money(250000), speed="standard", provider_id="prov")
    fired = feed(det, [added, soon, small, later])
    assert [f.subject_id for f in fired] == ["po_1"]


def test_dispute_ratio_early_warning_per_merchant_account(det):
    events = [ev("payment.authorized", i * 0.01, payment_id=f"pay_{i}", merchant_account_id="ma_b", processor_id="p", processor_transaction_id=f"t{i}", amount=money(4000)) for i in range(1000)]
    events += [ev("dispute.opened", 30 + i, dispute_id=f"dp_{i}", payment_id=f"pay_{i}", merchant_account_id="ma_b", amount=money(4000), reason_code="10.4") for i in range(9)]
    assert feed(det, events) == []
    fired = feed(det, [ev("dispute.opened", 50, dispute_id="dp_x", payment_id="pay_x", merchant_account_id="ma_b", amount=money(4000), reason_code="10.4")])
    assert [(f.rule_id, f.scope_type, f.scope_id) for f in fired] == [("dispute-ratio", "merchant_account", "ma_b")]
    assert fired[0].evidence["ratio"] == 0.01


def test_tenants_never_share_state(det):
    events = [ev("payment.created", i, tenant=f"ten_{i}", payment_id=f"pay_{i}", customer_id="cus", amount=money(100), fraud_signals={"fingerprint": f"fp_{i}", "device": "dev_shared"}) for i in range(10)]
    assert feed(det, events) == []


def test_command_line_reads_jsonl(det):
    lines = [json.dumps(ev("payment.created", i, payment_id=f"p{i}", customer_id="c", amount=money(100), fraud_signals={"fingerprint": f"f{i}", "device": "d"})) for i in range(7)]
    out = list(run(lines, det))
    assert out[0]["eventType"] == "rule.fired" and out[0]["body"]["rule_id"] == "enumeration"
