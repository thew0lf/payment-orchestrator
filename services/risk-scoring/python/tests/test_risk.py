"""Tests through a real gRPC server on a random port."""
from __future__ import annotations

import json
import pathlib
import time
from concurrent import futures

import grpc
import pytest

import risk_scoring  # noqa: F401  (generated stubs on the path)
from payorch.common.v1 import common_pb2 as c
from payorch.risk.v1 import risk_pb2 as r
from payorch.risk.v1 import risk_pb2_grpc
from risk_scoring.rules import RuleSet
from risk_scoring.server import build

ROOT = pathlib.Path(__file__).resolve().parents[1]


def start(env: dict[str, str]):
    svc = build({"RISK_RULES": str(ROOT / "rules/default.yaml"), "RISK_MODEL": str(ROOT / "models/risk-2026.12.1.txt"), **env})
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=4))
    risk_pb2_grpc.add_RiskScoringServiceServicer_to_server(svc, server)
    port = server.add_insecure_port("127.0.0.1:0")
    server.start()
    return server, risk_pb2_grpc.RiskScoringServiceStub(grpc.insecure_channel(f"127.0.0.1:{port}"))


@pytest.fixture
def stub(tmp_path):
    server, stub = start({"RISK_LABELS_PATH": str(tmp_path / "labels.jsonl"), "RISK_BLOCKLIST": "h_bad"})
    yield stub
    server.stop(0)


def req(**kw) -> r.ScoreRequest:
    card = c.CardFacts(brand=c.CARD_BRAND_VISA, bin="411111", last4="1111", issuer_country=kw.pop("issuer", "US"), funding=kw.pop("funding", "credit"), fingerprint=kw.pop("fp", "fp_a"))
    return r.ScoreRequest(
        context=c.RequestContext(tenant=c.TenantRef(tenant_id=kw.pop("tenant", "ten_1"))),
        payment_id=kw.pop("payment_id", "pay_1"),
        amount=c.Money(amount_minor=kw.pop("amount", 4999), currency=kw.pop("currency", "USD")),
        payment_method=c.PaymentMethodRef(type=c.PAYMENT_METHOD_TYPE_CARD, token="vt_x", card=card),
        email_hash=kw.pop("email", "h_good"),
        billing_country=kw.pop("billing", "US"),
        attempt_kind=kw.pop("kind", c.ATTEMPT_KIND_INITIAL),
        ip_address=kw.pop("ip_address", ""),
        device_fingerprint=kw.pop("device", ""),
    )


def test_ordinary_charge_is_approved_with_model_and_contributions(stub):
    resp = stub.Score(req(), timeout=2)
    assert resp.decision == r.RISK_DECISION_APPROVE
    assert resp.model_version == "risk-2026.12.1"
    assert not resp.rules_only
    assert 0 <= resp.score < 0.35
    assert len(resp.contributions) == 5
    assert resp.latency_ms < 100


def test_blocklisted_email_declines_by_rule(stub):
    resp = stub.Score(req(email="h_bad"), timeout=2)
    assert resp.decision == r.RISK_DECISION_DECLINE
    assert [h.rule_id for h in resp.rule_hits] == ["blocklisted-email"]


def test_large_cross_border_first_charge_steps_up(stub):
    resp = stub.Score(req(amount=90000, issuer="BR", billing="US"), timeout=2)
    assert resp.decision in (r.RISK_DECISION_STEP_UP, r.RISK_DECISION_DECLINE)
    assert any(h.rule_id == "large-first-charge-cross-border" and h.rule_version == 2 for h in resp.rule_hits)


def test_card_velocity_declines_on_the_sixth_attempt_in_an_hour(stub):
    decisions = [stub.Score(req(fp="fp_hot", payment_id=f"p{i}"), timeout=2).decision for i in range(7)]
    assert decisions[:5] != [r.RISK_DECISION_DECLINE] * 5
    assert decisions[-1] == r.RISK_DECISION_DECLINE


def test_velocity_is_tenant_scoped(stub):
    for i in range(7):
        stub.Score(req(fp="fp_shared", tenant="ten_a", payment_id=f"a{i}"), timeout=2)
    other = stub.Score(req(fp="fp_shared", tenant="ten_b"), timeout=2)
    assert not any(h.rule_id == "card-velocity-1h" for h in other.rule_hits)


def test_shadow_rules_are_reported_but_never_decide(tmp_path):
    server, stub = start({"RISK_MODEL_ENABLED": "false", "RISK_LABELS_PATH": str(tmp_path / "l.jsonl")})
    try:
        for i in range(5):
            resp = stub.Score(req(fp=f"fp_{i}", email="h_many", payment_id=f"s{i}"), timeout=2)
        assert any(h.rule_id == "email-velocity-24h (shadow)" for h in resp.rule_hits)
        assert resp.decision == r.RISK_DECISION_APPROVE, "a shadow review rule must not change the decision"
    finally:
        server.stop(0)


def test_kill_switch_runs_rules_only(tmp_path):
    server, stub = start({"RISK_MODEL_ENABLED": "false", "RISK_LABELS_PATH": str(tmp_path / "l.jsonl")})
    try:
        resp = stub.Score(req(), timeout=2)
        assert resp.rules_only and resp.model_version == "rules-only" and resp.score == 0
        assert resp.decision == r.RISK_DECISION_APPROVE
    finally:
        server.stop(0)


def test_labels_are_recorded_for_training(stub, tmp_path):
    stub.ReportLabel(r.ReportLabelRequest(context=c.RequestContext(tenant=c.TenantRef(tenant_id="ten_1")), payment_id="pay_9", label=r.ReportLabelRequest.LABEL_CHARGEBACK_FRAUD, source="dispute.opened"), timeout=2)
    rows = [json.loads(l) for l in (tmp_path / "labels.jsonl").read_text().splitlines()]
    assert rows == [{"payment_id": "pay_9", "tenant_id": "ten_1", "label": "LABEL_CHARGEBACK_FRAUD", "source": "dispute.opened", "occurred_at": None, "idempotency_key": None}]


def test_p99_latency_under_budget(stub):
    lat = []
    for i in range(200):
        t = time.perf_counter()
        stub.Score(req(fp=f"fp_l{i}", payment_id=f"l{i}"), timeout=2)
        lat.append((time.perf_counter() - t) * 1000)
    lat.sort()
    assert lat[int(len(lat) * 0.99) - 1] < 100, f"p99 {lat[int(len(lat) * 0.99) - 1]:.1f} ms"


def test_rule_validation_rejects_deep_nesting_and_unknown_actions():
    with pytest.raises(ValueError):
        RuleSet.from_yaml("rules: [{id: x, action: nuke, when: {op: all, children: []}}]")
    deep = "rules: [{id: x, action: review, when: {op: all, children: [{op: any, children: [{op: all, children: []}]}]}}]"
    with pytest.raises(ValueError):
        RuleSet.from_yaml(deep)


def test_redis_velocity_is_shared_across_replicas_and_feeds_card_testing_rules():
    import fakeredis

    from risk_scoring.features import RedisVelocity
    from risk_scoring.rules import RuleSet
    from risk_scoring.service import RiskService, Settings

    shared = fakeredis.FakeRedis()
    rules = RuleSet.from_yaml((ROOT / "rules/default.yaml").read_text())
    a = RiskService(rules, None, Settings(model_enabled=False), RedisVelocity(shared))
    b = RiskService(rules, None, Settings(model_enabled=False), RedisVelocity(shared))
    # Seven different cards from one IP, alternating replicas: the second replica sees all of them.
    resp = None
    for i in range(7):
        svc = a if i % 2 == 0 else b
        resp = svc.Score(req(fp=f"fp_{i}", ip_address="203.0.113.9", payment_id=f"pay_{i}"), None)
    hits = [h.rule_id for h in resp.rule_hits]
    assert "card-testing-ip (shadow)" in hits
    # Shadow rules are reported but change nothing.
    assert resp.decision == r.RISK_DECISION_APPROVE


def test_redis_outage_degrades_velocity_and_still_scores():
    import redis

    from risk_scoring.features import RedisVelocity, build_facts

    from redis.backoff import NoBackoff
    from redis.retry import Retry

    dead = RedisVelocity(redis.Redis(host="127.0.0.1", port=1, socket_timeout=0.02, socket_connect_timeout=0.02, retry=Retry(NoBackoff(), 0), retry_on_error=[]))
    started = time.perf_counter()
    facts = build_facts(req(ip_address="203.0.113.9"), dead, set())
    assert facts["velocity_degraded"] is True
    assert facts["velocity_card_1h"] == 0
    # One failed call opens the breaker; the rest of the request skips Redis.
    assert time.perf_counter() - started < 0.2


def test_a_label_sent_twice_under_one_key_is_recorded_once(tmp_path):
    path = tmp_path / "labels.jsonl"
    server, stub = start({"RISK_LABELS_PATH": str(path)})
    try:
        req = r.ReportLabelRequest(context=c.RequestContext(tenant=c.TenantRef(tenant_id="ten_1"), idempotency_key="label/case_1"), payment_id="pay_1", label=r.ReportLabelRequest.LABEL_GOOD, source="analyst_review")
        stub.ReportLabel(req, timeout=2)
        stub.ReportLabel(req, timeout=2)
    finally:
        server.stop(0)
    assert len(path.read_text().splitlines()) == 1
    # A restarted service remembers keys from the file.
    server, stub = start({"RISK_LABELS_PATH": str(path)})
    try:
        stub.ReportLabel(req, timeout=2)
    finally:
        server.stop(0)
    assert len(path.read_text().splitlines()) == 1


def test_a_label_after_a_cut_off_line_starts_its_own_line(tmp_path):
    path = tmp_path / "labels.jsonl"
    path.write_text('{"payment_id": "pay_0", "idempotency_key": "label/a"}\n{"payment_id": "pay_1", "idem')
    server, stub = start({"RISK_LABELS_PATH": str(path)})
    try:
        stub.ReportLabel(r.ReportLabelRequest(context=c.RequestContext(tenant=c.TenantRef(tenant_id="ten_1"), idempotency_key="label/b"), payment_id="pay_2", label=r.ReportLabelRequest.LABEL_GOOD), timeout=2)
    finally:
        server.stop(0)
    assert json.loads(path.read_text().splitlines()[-1])["idempotency_key"] == "label/b"
