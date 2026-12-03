"""Velocity from the event stream: the same keys and counts as scoring, each payment once."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from risk_scoring.features import Velocity, build_facts, ip_hash
from risk_scoring.velocity_stream import ingest, run
from test_risk import req

T0 = datetime(2026, 11, 14, 10, tzinfo=timezone.utc)


def created(pid: str, minute: float, fp: str, tenant: str = "ten_1", **signals) -> dict:
    at = (T0 + timedelta(minutes=minute)).isoformat().replace("+00:00", "Z")
    return {"eventType": "payment.created", "tenant": {"tenantId": tenant}, "occurredAt": at,
            "body": {"payment_id": pid, "customer_id": "cus_1", "amount": {"amount_minor": 100, "currency": "USD"},
                     "fraud_signals": {"fingerprint": fp, **signals}}}


def test_events_feed_the_windows_scoring_reads():
    v = Velocity()
    lines = [json.dumps(created(f"p{i}", i, f"fp_{i % 2}", email_hash="h_1", ip_hash=ip_hash("203.0.113.9"), bin="411111")) for i in range(4)]
    lines.append(json.dumps({"eventType": "payment.captured", "body": {"payment_id": "p0"}}))
    assert run(lines, v) == 4
    now = (T0 + timedelta(minutes=5)).timestamp()
    facts = build_facts(req(fp="fp_9", email="h_1", ip_address="203.0.113.9", payment_id="p_new"), v, set(), now=now)
    assert facts["velocity_email_24h"] == 5            # four from events, plus this payment
    assert facts["distinct_cards_email_24h"] == 3      # fp_0, fp_1 and fp_9
    assert facts["velocity_ip_1h"] == 5 and facts["distinct_cards_ip_1h"] == 3
    assert facts["distinct_cards_bin_1h"] == 3


def test_a_payment_counts_once_whether_scored_first_or_streamed_first():
    v = Velocity()
    now = (T0 + timedelta(minutes=1)).timestamp()
    build_facts(req(fp="fp_a", email="h_2", payment_id="pay_x"), v, set(), now=now)
    assert ingest(created("pay_x", 1, "fp_a", email_hash="h_2"), v)
    assert ingest(created("pay_x", 1, "fp_a", email_hash="h_2"), v)  # redelivered
    again = build_facts(req(fp="fp_b", email="h_2", payment_id="pay_y"), v, set(), now=now + 1)
    assert again["velocity_email_24h"] == 2


def test_tenants_stay_apart_and_events_without_a_payment_id_are_skipped():
    v = Velocity()
    assert ingest(created("p1", 0, "fp_1", tenant="ten_other", email_hash="h_3"), v)
    assert not ingest({"eventType": "payment.created", "body": {}}, v)
    facts = build_facts(req(email="h_3", payment_id="p2"), v, set(), now=(T0 + timedelta(minutes=1)).timestamp())
    assert facts["velocity_email_24h"] == 1
