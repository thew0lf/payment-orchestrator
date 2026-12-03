from pathlib import Path

import yaml

from risk_scoring.ratio_monitor import check, classify, run, shift

ROOT = Path(__file__).resolve().parents[1]
T = yaml.safe_load((ROOT / "rules" / "ratio-thresholds.yaml").read_text())
ROUTING = yaml.safe_load((ROOT.parents[1] / "router" / "go" / "config" / "routing.yaml").read_text())


def row(ma, sales=10000, disputes=0, fraud_minor=0, sales_minor=100_000_000):
    return {"tenant_id": "ten_demo", "month": "2026-10", "merchant_account_id": ma, "sales": sales, "disputes": disputes,
            "sales_minor": sales_minor, "fraud_minor": fraud_minor,
            "dispute_ratio": disputes / sales if sales else None,
            "fraud_amount_ratio": fraud_minor / sales_minor if sales_minor else None}


def proposals(events):
    return [b for k, b in events if k == "routing.weight_proposed"]


def test_levels():
    assert classify(row("a", disputes=50), T).level == "none"
    assert classify(row("a", disputes=70), T).reason == "dispute_ratio_early_warning"
    assert classify(row("a", disputes=95), T).reason == "dispute_ratio_excessive"
    assert classify(row("a", sales=100, disputes=5), T).level == "none"  # too few disputes to count
    assert classify(row("a", fraud_minor=6_000_000, sales_minor=1_000_000_000), T).reason == "fraud_ratio_early_warning"
    assert classify(row("a", fraud_minor=1_000_000, sales_minor=10_000_000), T).level == "none"  # under the minimum amount


def test_worst_level_wins():
    h = classify(row("a", disputes=70, fraud_minor=8_000_000, sales_minor=1_000_000_000), T)
    assert h.reason == "fraud_ratio_excessive" and h.event["threshold_breached"] is True


def test_early_warning_halves_and_spreads_by_weight():
    out = proposals(run([row("ma_atlas_1", disputes=70), row("ma_beacon_1")], ROUTING, T, "2026-10"))
    default = next(p for p in out if p["config_name"] == "default")
    assert default["weights_after"] == {"ma_atlas_1": 200, "ma_atlas_2": 267, "ma_beacon_1": 400, "ma_cobalt_rebill": 133}
    assert default["approvals_required"] == 2 and default["from_version"] == 4


def test_excessive_removes_from_every_config_it_is_in():
    out = proposals(run([row("ma_beacon_1", disputes=95)], ROUTING, T, "2026-10"))
    assert {p["config_name"] for p in out} == {"default", "international"}
    assert all(p["weights_after"]["ma_beacon_1"] == 0 for p in out)
    intl = next(p for p in out if p["config_name"] == "international")
    assert intl["weights_after"] == {"ma_beacon_intl": 1000, "ma_beacon_1": 0}


def test_never_moves_weight_onto_another_breaching_account():
    out = proposals(run([row("ma_atlas_1", disputes=95), row("ma_atlas_2", disputes=70)], ROUTING, T, "2026-10"))
    for p in out:
        for ma in ("ma_atlas_1", "ma_atlas_2"):
            if ma in p["weights_before"]:
                assert p["weights_after"][ma] <= p["weights_before"][ma]


def test_no_healthy_taker_means_alert_only():
    routing = {"tenants": {"ten_demo": {"configs": [{"name": "solo", "version": 1, "weights": {"ma_x": 100}}]}}}
    events = run([row("ma_x", disputes=95)], routing, T, "2026-10")
    assert proposals(events) == [] and events[0][0] == "merchant_account.chargeback_ratio"


def test_other_months_ignored():
    r = row("ma_atlas_1", disputes=95)
    r["month"] = "2026-09"
    assert run([r], ROUTING, T, "2026-10") == []


def test_check_rejects_a_gain_on_a_breaching_account():
    try:
        check({"a": 100, "b": 100}, {"a": 150, "b": 50}, {"a"})
    except AssertionError:
        return
    raise AssertionError("expected a refusal")


def test_shift_keeps_total():
    after = shift({"a": 333, "b": 7, "c": 11}, "a", "halve", set())
    assert sum(after.values()) == 351 and after["a"] == 166
