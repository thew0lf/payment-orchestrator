"""Champion and challenger models, two-person promotion, and drift checks."""
from __future__ import annotations

import json
import logging
import pathlib
import shutil

import pytest

from payorch.risk.v1 import risk_pb2 as r
from risk_scoring import registry
from risk_scoring.drift import DriftMonitor, psi
from risk_scoring.rules import RuleSet
from risk_scoring.service import Models, RiskService, Settings

from test_risk import req

ROOT = pathlib.Path(__file__).resolve().parents[1]
CHAMPION = "risk-2026.12.1"


@pytest.fixture
def models_dir(tmp_path):
    """The champion, a copy of it under another version as the challenger, and a registry."""
    d = tmp_path / "models"
    d.mkdir()
    for ext in ("txt", "json"):
        shutil.copy(ROOT / "models" / f"{CHAMPION}.{ext}", d / f"{CHAMPION}.{ext}")
    shutil.copy(ROOT / "models" / f"{CHAMPION}.txt", d / "risk-test-challenger.txt")
    meta = json.loads((d / f"{CHAMPION}.json").read_text())
    (d / "risk-test-challenger.json").write_text(json.dumps({**meta, "version": "risk-test-challenger"}))
    (d / "registry.yaml").write_text(f"champion: {CHAMPION}\nchallenger: null\npromotion: null\n")
    return d


def test_promotion_takes_two_people(models_dir):
    path = models_dir / "registry.yaml"
    with pytest.raises(registry.RegistryError):
        registry.request(path, "ana")  # no challenger yet
    with pytest.raises(registry.RegistryError):
        registry.set_challenger(path, "risk-missing", "ana")
    registry.set_challenger(path, "risk-test-challenger", "ana")
    registry.request(path, "ana")
    with pytest.raises(registry.RegistryError, match="cannot approve"):
        registry.approve(path, " Ana ")  # the same name, however it is typed
    with pytest.raises(registry.RegistryError):
        registry.set_challenger(path, None, "ben")  # a pending promotion pins the challenger
    after = registry.approve(path, "ben")
    assert after == {"champion": "risk-test-challenger", "challenger": None, "promotion": None}
    actions = [json.loads(line)["action"] for line in (models_dir / "promotions.jsonl").read_text().splitlines()]
    assert actions == ["challenger", "request", "approve"]
    assert oct(path.stat().st_mode & 0o777) == "0o644"
    assert registry.main(["--registry", str(path), "approve", "--by", "ben"]) == 2


def service(models_dir, **kw) -> RiskService:
    models = Models(models_dir / "registry.yaml", recheck_s=0, **kw)
    return RiskService(RuleSet.from_yaml((ROOT / "rules/default.yaml").read_text()), models, Settings(labels_path=None))


def test_challenger_scores_in_shadow_and_changes_nothing(models_dir, caplog):
    registry.set_challenger(models_dir / "registry.yaml", "risk-test-challenger", "ana")
    svc = service(models_dir)
    with caplog.at_level(logging.INFO, logger="risk"):
        resp = svc.Score(req(payment_id="pay_shadow", fp="fp_shadow"), None)
    assert resp.model_version == CHAMPION
    shadow = [json.loads(m) for m in caplog.messages if '"risk.challenger"' in m]
    assert shadow and shadow[0]["challenger"] == "risk-test-challenger" and shadow[0]["agree"] is True
    assert shadow[0]["champion_score"] == shadow[0]["challenger_score"]


def test_an_approved_promotion_is_picked_up_without_a_restart(models_dir):
    path = models_dir / "registry.yaml"
    svc = service(models_dir)
    assert svc.Score(req(payment_id="pay_a", fp="fp_a1"), None).model_version == CHAMPION
    registry.set_challenger(path, "risk-test-challenger", "ana")
    registry.request(path, "ana")
    registry.approve(path, "ben")
    assert svc.Score(req(payment_id="pay_b", fp="fp_b1"), None).model_version == "risk-test-challenger"
    # A broken registry keeps the models in use.
    path.write_text("champion: risk-missing\n")
    assert svc.Score(req(payment_id="pay_c", fp="fp_c1"), None).model_version == "risk-test-challenger"


def test_psi_is_zero_for_the_reference_and_large_for_a_shift():
    ref = [0.1] * 10
    assert psi(ref, ref) == 0
    assert psi(ref, [0.0] * 9 + [1.0]) > 1


def test_drift_is_checked_on_full_windows():
    edges = [0.1 * i for i in range(1, 10)]
    m = DriftMonitor(edges, [0.1] * 10, window=100, every=50, threshold=0.2)
    steady = [m.add((i % 10) / 10 + 0.05) for i in range(100)]
    assert steady[:99] == [None] * 99 and steady[99] < 0.01
    shifted = [m.add(0.95) for _ in range(100)]
    assert shifted[-1] > 0.2


def test_drift_logs_an_event_when_scores_move(models_dir, caplog):
    svc = service(models_dir, drift_window=20, drift_every=20, drift_threshold=0.2)
    with caplog.at_level(logging.INFO, logger="risk"):
        # The same card again and again: velocity climbs, scores leave the training distribution.
        for i in range(20):
            svc.Score(req(payment_id=f"pay_d{i}", fp="fp_drift", email="h_drift"), None)
    events = [json.loads(m) for m in caplog.messages if '"risk.drift' in m]
    assert events and events[-1]["model"] == CHAMPION
    assert events[-1]["event"] == "risk.drift" and events[-1]["psi"] >= 0.2


def test_a_pending_promotion_can_be_cancelled(models_dir):
    path = models_dir / "registry.yaml"
    registry.set_challenger(path, "risk-test-challenger", "ana")
    registry.request(path, "ana")
    with pytest.raises(registry.RegistryError):
        registry.cancel(path, " ")
    assert registry.load(path)["promotion"] is not None
    assert registry.cancel(path, "ben")["promotion"] is None
    with pytest.raises(registry.RegistryError):
        registry.approve(path, "ben")
