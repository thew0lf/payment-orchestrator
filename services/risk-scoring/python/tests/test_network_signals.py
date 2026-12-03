"""Network signals (3DS, AVS, CVV, network token, wallet) reach the rules and the model."""
from __future__ import annotations

from payorch.risk.v1 import risk_pb2 as r
from risk_scoring.features import FEATURES, Velocity, build_facts, vector

from test_risk import req, stub  # noqa: F401  (fixture)


def with_network(**net) -> r.ScoreRequest:
    q = req(payment_id=net.pop("payment_id", "pay_net"), fp=net.pop("fp", "fp_net"))
    q.network.CopyFrom(r.NetworkSignals(**net))
    return q


def test_facts_and_vector_carry_the_signals():
    q = with_network(three_ds=r.THREE_DS_OUTCOME_AUTHENTICATED, eci="05", avs_result="z", cvv_result="N", network_token=True, wallet="apple_pay")
    facts = build_facts(q, Velocity(), set())
    assert facts["avs_result"] == "Z" and facts["cvv_result"] == "N"
    assert facts["three_ds"] == "authenticated" and facts["eci"] == "05"
    assert facts["network_token"] is True and facts["wallet"] == "apple_pay"
    v = dict(zip(FEATURES, vector(facts)))
    assert len(vector(facts)) == len(FEATURES)
    assert v["avs_partial"] == 1.0 and v["avs_no_match"] == 0.0 and v["avs_match"] == 0.0 and v["cvv_no_match"] == 1.0
    assert v["three_ds_authenticated"] == 1.0 and v["three_ds_failed"] == 0.0
    assert v["network_token"] == 1.0 and v["wallet"] == 1.0


def test_absent_signals_are_neutral():
    facts = build_facts(req(payment_id="pay_none", fp="fp_none"), Velocity(), set())
    assert facts["three_ds"] == "unspecified" and facts["avs_result"] == "" and not facts["network_token"]
    v = dict(zip(FEATURES, vector(facts)))
    assert all(v[f] == 0.0 for f in ("avs_match", "avs_no_match", "avs_partial", "cvv_no_match", "three_ds_authenticated", "three_ds_failed", "network_token", "wallet"))


def test_rejected_3ds_declines(stub):  # noqa: F811
    resp = stub.Score(with_network(payment_id="pay_r", fp="fp_r", three_ds=r.THREE_DS_OUTCOME_REJECTED), timeout=2)
    assert resp.decision == r.RISK_DECISION_DECLINE
    assert "three-ds-rejected" in [h.rule_id for h in resp.rule_hits]


def test_cvv_no_match_rule_is_shadow_only(stub):  # noqa: F811
    resp = stub.Score(with_network(payment_id="pay_c", fp="fp_c", cvv_result="N"), timeout=2)
    assert resp.decision != r.RISK_DECISION_STEP_UP
    assert "cvv-no-match-last-authorization (shadow)" in [h.rule_id for h in resp.rule_hits]


def test_tenant_signals_never_replace_network_facts():
    q = with_network(payment_id="pay_t", fp="fp_t", network_token=True)
    q.signals["network_token"] = "false"
    q.signals["wallet"] = "none"
    q.signals["campaign"] = "spring"
    facts = build_facts(q, Velocity(), set())
    assert facts["network_token"] is True and facts["wallet"] == "" and facts["campaign"] == "spring"
    v = dict(zip(FEATURES, vector(facts)))
    assert v["network_token"] == 1.0 and v["wallet"] == 0.0


def test_full_avs_match_is_its_own_feature():
    v = dict(zip(FEATURES, vector(build_facts(with_network(payment_id="pay_y", fp="fp_y", avs_result="Y"), Velocity(), set()))))
    assert (v["avs_match"], v["avs_no_match"], v["avs_partial"]) == (1.0, 0.0, 0.0)
    v = dict(zip(FEATURES, vector(build_facts(with_network(payment_id="pay_p", fp="fp_p", avs_result="P"), Velocity(), set()))))
    assert (v["avs_match"], v["avs_no_match"], v["avs_partial"]) == (0.0, 0.0, 0.0)


def test_authenticated_network_token_scores_lower_than_failed_checks(stub):  # noqa: F811
    good = stub.Score(with_network(payment_id="pay_g", fp="fp_g", three_ds=r.THREE_DS_OUTCOME_AUTHENTICATED, network_token=True, avs_result="Y", cvv_result="M"), timeout=2)
    bad = stub.Score(with_network(payment_id="pay_b", fp="fp_b", three_ds=r.THREE_DS_OUTCOME_FAILED, avs_result="N"), timeout=2)
    assert good.score < bad.score
