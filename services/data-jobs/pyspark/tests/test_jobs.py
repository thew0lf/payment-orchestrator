"""Jobs on a local Spark session over small synthetic archives."""
from __future__ import annotations

import ast
import json
import math
import pathlib
import re
from datetime import datetime, timedelta, timezone

import pytest

from payorch_jobs import ratios, settlement, training_set
from payorch_jobs.archive import events, session

REPO = pathlib.Path(__file__).resolve().parents[4]
T0 = datetime(2026, 3, 1, 9, 0, tzinfo=timezone.utc)
CUTOFF = datetime(2026, 11, 1, tzinfo=timezone.utc)


@pytest.fixture(scope="session")
def spark():
    s = session("payorch-tests", "local[2]")
    yield s
    s.stop()


def env(kind: str, at: datetime, tenant: str = "ten_1", **body) -> dict:
    return {"eventId": f"ev_{kind}_{body.get('payment_id', body.get('dispute_id', ''))}_{at.timestamp()}", "eventType": kind,
            "tenant": {"tenantId": tenant}, "occurredAt": at.isoformat().replace("+00:00", "Z"), "body": body}


def created(pid: str, at: datetime, fp: str, email: str = "h_1", amount: int = 2500, currency: str = "USD", tenant: str = "ten_1", **signals) -> dict:
    return env("payment.created", at, tenant, payment_id=pid, customer_id="cus_1", amount={"amount_minor": amount, "currency": currency},
               fraud_signals={"fingerprint": fp, "email_hash": email, **signals})


def archive(spark, tmp_path, items: list[dict], name: str = "events"):
    d = tmp_path / name
    d.mkdir()
    (d / "part-0.jsonl").write_text("\n".join(json.dumps(e) for e in items))
    return events(spark, str(d))


def labels(spark, rows: list[tuple[str, str, datetime]]):
    return spark.createDataFrame([(p, lab, at) for p, lab, at in rows] or [("none", "LABEL_GOOD", T0)], "payment_id string, label string, occurred_at timestamp")


def test_feature_layout_and_rates_match_the_online_service():
    src = (REPO / "services/risk-scoring/python/src/risk_scoring/features.py").read_text()
    tree = ast.parse(src)
    consts = {t.id: ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign) for t in n.targets if isinstance(t, ast.Name) and t.id in ("FEATURES", "USD_RATES", "MINOR_DIGITS")}
    assert consts["FEATURES"] == training_set.FEATURES
    assert consts["USD_RATES"] == training_set.USD_RATES
    assert consts["MINOR_DIGITS"] == training_set.MINOR_DIGITS


def test_velocity_counts_as_of_decision_time_only(spark, tmp_path):
    items = [
        created("p1", T0, "fp_a", issuer_country="GB", billing_country="US", funding="prepaid", attempt_kind="trial"),
        created("p2", T0 + timedelta(minutes=10), "fp_a"),
        created("p3", T0 + timedelta(minutes=20), "fp_b"),
        created("p4", T0 + timedelta(minutes=90), "fp_a"),  # p1 and p2 are now outside the hour
    ]
    rows = {r.payment_id: r for r in training_set.build(archive(spark, tmp_path, items), labels(spark, []), CUTOFF).collect()}
    assert [rows[p].velocity_card_1h for p in ("p1", "p2", "p3", "p4")] == [1, 2, 1, 1]
    assert [rows[p].velocity_email_24h for p in ("p1", "p2", "p3", "p4")] == [1, 2, 3, 4]
    assert [rows[p].distinct_cards_email_24h for p in ("p1", "p2", "p3", "p4")] == [1, 1, 2, 2]
    p1 = rows["p1"]
    assert (p1.is_trial, p1.is_initial, p1.country_mismatch, p1.prepaid, p1.hour_of_day) == (1, 0, 1, 1, 9)
    assert math.isclose(p1.log_amount_usd, math.log1p(25.0))


def test_network_signals_become_features(spark, tmp_path):
    items = [
        created("n1", T0, "fp_n1", avs_result="z", cvv_result="N", three_ds="authenticated", network_token=True, wallet="apple_pay"),
        created("n2", T0, "fp_n2", avs_result="N", three_ds="rejected"),
        created("n3", T0, "fp_n3"),
    ]
    rows = {r.payment_id: r for r in training_set.build(archive(spark, tmp_path, items), labels(spark, []), CUTOFF).collect()}
    net = ["avs_match", "avs_no_match", "avs_partial", "cvv_no_match", "three_ds_authenticated", "three_ds_failed", "network_token", "wallet"]
    assert [rows["n1"][f] for f in net] == [0, 0, 1, 1, 1, 0, 1, 1]
    assert [rows["n2"][f] for f in net] == [0, 1, 0, 0, 0, 1, 0, 0]
    assert [rows["n3"][f] for f in net] == [0, 0, 0, 0, 0, 0, 0, 0]


def test_events_after_a_payment_never_change_its_features(spark, tmp_path):
    base = [created("p1", T0, "fp_a"), created("p2", T0 + timedelta(minutes=5), "fp_a")]
    future = [created(f"f{i}", T0 + timedelta(minutes=6 + i), "fp_a") for i in range(5)]
    future.append(created("late", CUTOFF + timedelta(days=1), "fp_a"))
    before = training_set.build(archive(spark, tmp_path, base, "a"), labels(spark, []), CUTOFF)
    after = training_set.build(archive(spark, tmp_path, base + future, "b"), labels(spark, []), CUTOFF)
    pick = lambda df: {r.payment_id: tuple(r[f] for f in training_set.FEATURES) for r in df.where("payment_id in ('p1', 'p2')").collect()}  # noqa: E731
    assert pick(before) == pick(after)
    assert after.where("payment_id = 'late'").count() == 0


def test_labels_count_only_by_the_cutoff_and_only_for_matured_payments(spark, tmp_path):
    items = [
        created("old_fraud", T0, "fp_1"),
        created("old_late_label", T0, "fp_2"),
        created("old_good", T0, "fp_3"),
        created("too_new", CUTOFF - timedelta(days=30), "fp_4"),
    ]
    lab = labels(spark, [
        ("old_fraud", "LABEL_CHARGEBACK_FRAUD", T0 + timedelta(days=40)),
        ("old_late_label", "LABEL_FRAUD_REPORT", CUTOFF + timedelta(days=3)),
        ("old_good", "LABEL_CHARGEBACK_OTHER", T0 + timedelta(days=20)),
    ])
    rows = {r.payment_id: r.label for r in training_set.build(archive(spark, tmp_path, items), lab, CUTOFF).collect()}
    assert rows == {"old_fraud": 1, "old_late_label": 0, "old_good": 0}


def test_tenants_have_separate_windows(spark, tmp_path):
    items = [created("a", T0, "fp_x", tenant="ten_a"), created("b", T0 + timedelta(minutes=1), "fp_x", tenant="ten_b")]
    rows = {r.payment_id: r.velocity_card_1h for r in training_set.build(archive(spark, tmp_path, items), labels(spark, []), CUTOFF).collect()}
    assert rows == {"a": 1, "b": 1}


def test_monthly_ratios_per_merchant_account(spark, tmp_path):
    items = []
    for i in range(200):
        items.append(env("payment.authorized", T0 + timedelta(minutes=i), payment_id=f"p{i}", merchant_account_id="ma_a", processor_id="p", processor_transaction_id=f"t{i}", amount={"amount_minor": 1000, "currency": "USD"}))
    for i in range(3):
        items.append(env("dispute.opened", T0 + timedelta(days=2, minutes=i), dispute_id=f"d{i}", payment_id=f"p{i}", merchant_account_id="ma_a", amount={"amount_minor": 1000, "currency": "USD"}, reason_code="10.4"))
    items.append(env("dispute.opened", T0 + timedelta(days=40), dispute_id="d_april", payment_id="p9", merchant_account_id="ma_a", amount={"amount_minor": 1000, "currency": "USD"}, reason_code="13.1"))
    lab = labels(spark, [("p0", "LABEL_CHARGEBACK_FRAUD", T0 + timedelta(days=30)), ("p1", "LABEL_FRAUD_REPORT", T0 + timedelta(days=10))])
    rows = {r.month: r for r in ratios.build(archive(spark, tmp_path, items), lab).collect()}
    march, april = rows["2026-03"], rows["2026-04"]
    assert (march.sales, march.disputes, march.fraud_minor) == (200, 3, 2000)
    assert math.isclose(march.dispute_ratio, 0.015) and math.isclose(march.fraud_amount_ratio, 0.01)
    assert (april.sales, april.disputes, april.dispute_ratio) == (0, 1, None)


def test_settlement_statuses_and_proposed_adjustments(spark):
    s = spark.createDataFrame([
        ("proc_a", "t1", "sale", 5000, 150, "USD", "2026-11-02"),
        ("proc_a", "t2", "sale", 4900, 147, "USD", "2026-11-02"),
        ("proc_a", "t9", "sale", 1000, 30, "USD", "2026-11-02"),
    ], "processor_id string, processor_transaction_id string, type string, gross_minor long, fee_minor long, currency string, settled_on string")
    l = spark.createDataFrame([
        ("pay_1", "ma_a", "proc_a", "t1", "sale", 5000, "USD"),
        ("pay_2", "ma_a", "proc_a", "t2", "sale", 5000, "USD"),
        ("pay_3", "ma_a", "proc_a", "t3", "sale", 2000, "USD"),
    ], "payment_id string, merchant_account_id string, processor_id string, processor_transaction_id string, type string, amount_minor long, currency string")
    report, adj = settlement.reconcile(s, l)
    status = {r.processor_transaction_id: (r.status, r.difference_minor) for r in report.collect()}
    assert status == {"t1": ("matched", 0), "t2": ("amount_mismatch", -100), "t9": ("missing_in_ledger", 1000), "t3": ("missing_in_settlement", -2000)}
    props = sorted((r.processor_transaction_id, r.reason, r.debit_account, r.credit_account, r.amount_minor, r.state) for r in adj.collect())
    assert props == [
        ("t1", "processing_fee", "processing_fees:ma_a", "processor_receivable:ma_a", 150, "proposed"),
        ("t2", "amount_difference", "settlement_suspense", "processor_receivable:ma_a", 100, "proposed"),
        ("t2", "processing_fee", "processing_fees:ma_a", "processor_receivable:ma_a", 147, "proposed"),
        ("t9", "processing_fee", "processing_fees:unknown", "processor_receivable:unknown", 30, "proposed"),
    ]
    # Every proposal balances by construction: one debit and one credit of the same amount.
    assert all(r.amount_minor > 0 for r in adj.collect())


def test_velocity_backfill_matches_online_windows(spark, tmp_path):
    from payorch_jobs import velocity

    m = timedelta(minutes=1)
    items = [
        created("p1", T0, "fp_a", "h_1", ip_hash="ip_1", device="d_1", bin="411111"),
        created("p2", T0 + 30 * timedelta(seconds=1), "fp_a", "h_1", ip_hash="ip_1", device="d_1", bin="411111"),
        created("p3", T0 + 2 * m, "fp_b", "h_1", ip_hash="ip_1", device="d_1", bin="411111"),
        created("p4", T0 + 61 * m, "fp_c", "h_1", ip_hash="ip_1", device="d_1", bin="411111"),
        created("p5", T0 + 2 * m, "fp_z", "h_9", tenant="ten_2", ip_hash="ip_1", bin="411111"),
        created("p6", T0 + timedelta(days=2), "fp_a", "h_1"),
    ]
    rows = {r["payment_id"]: r.asDict() for r in velocity.build(archive(spark, tmp_path, items)).collect()}
    assert rows["p2"]["velocity_card_1m"] == 2 and rows["p2"]["velocity_card_1h"] == 2
    assert rows["p3"]["velocity_card_1m"] == 1 and rows["p3"]["velocity_bin_1m"] == 1
    assert rows["p3"]["distinct_cards_ip_1h"] == 2 and rows["p3"]["velocity_ip_1h"] == 3
    # p4 is 61 minutes after p1: the hour window drops p1 and p2, the day window keeps them.
    assert rows["p4"]["velocity_ip_1h"] == 2 and rows["p4"]["distinct_cards_ip_1h"] == 2
    assert rows["p4"]["velocity_email_24h"] == 4 and rows["p4"]["distinct_cards_email_24h"] == 3
    assert rows["p4"]["distinct_cards_device_24h"] == 3
    # Another tenant shares nothing; a missing key is 0.
    assert rows["p5"]["velocity_ip_1h"] == 1 and rows["p5"]["distinct_cards_device_24h"] == 0
    assert rows["p6"]["velocity_ip_1h"] == 0 and rows["p6"]["velocity_card_1h"] == 1
    assert str(rows["p6"]["date"]) == "2026-03-03"


def test_velocity_backfill_date_range_keeps_full_windows(spark, tmp_path):
    from payorch_jobs import velocity

    late = datetime(2026, 3, 1, 23, 30, tzinfo=timezone.utc)
    items = [created("p1", late, "fp_a", "h_1"), created("p2", late + timedelta(hours=1), "fp_b", "h_1"),
             created("p3", late + timedelta(days=2), "fp_c", "h_1")]
    rows = velocity.build(archive(spark, tmp_path, items), "2026-03-02", "2026-03-02").collect()
    assert [r["payment_id"] for r in rows] == ["p2"]
    assert rows[0]["velocity_email_24h"] == 2  # p1, the day before the range, still counts


def test_velocity_feature_names_match_the_online_service():
    from payorch_jobs import velocity

    src = (REPO / "services" / "risk-scoring" / "python" / "src" / "risk_scoring" / "features.py").read_text()
    online = re.findall(r'"(\w+)": (?:cnt|dist)\(', src)
    assert [f[0] for f in velocity.FEATURES] == online

def test_cli_writes_parquet(spark, tmp_path):
    from payorch_jobs.cli import main

    ev = tmp_path / "ev"
    ev.mkdir()
    (ev / "x.jsonl").write_text(json.dumps(created("p1", T0, "fp_a")))
    lab = tmp_path / "labels.jsonl"
    lab.write_text(json.dumps({"payment_id": "p1", "label": "LABEL_FRAUD_REPORT", "occurred_at": "2026-04-01T00:00:00Z"}))
    main(["training-set", "--events", str(ev), "--labels", str(lab), "--cutoff", "2026-11-01", "--out", str(tmp_path / "out"), "--master", "local[1]"])
    out = session("payorch-tests", "local[2]").read.parquet(str(tmp_path / "out")).collect()
    assert [(r.payment_id, r.label) for r in out] == [("p1", 1)]

