"""gRPC servicer for payorch.risk.v1.RiskScoringService.

Order of evaluation: live rules, then the model (unless the kill switch is on), then the most severe
of the two wins. Shadow rules are reported with the response but never change the decision. The
service advises; the payments core applies tenant policy and may override it.
"""
from __future__ import annotations

import json
import logging
import pathlib
import threading
import time
from dataclasses import dataclass, field

from google.protobuf.timestamp_pb2 import Timestamp

from payorch.risk.v1 import risk_pb2, risk_pb2_grpc

from . import registry
from .drift import DriftMonitor
from .features import Velocity, VelocityStore, build_facts, vector
from .model import Model
from .rules import SEVERITY, RuleSet

log = logging.getLogger("risk")

DECISION = {
    "approve": risk_pb2.RISK_DECISION_APPROVE,
    "review": risk_pb2.RISK_DECISION_REVIEW,
    "step_up": risk_pb2.RISK_DECISION_STEP_UP,
    "decline": risk_pb2.RISK_DECISION_DECLINE,
}


@dataclass
class Thresholds:
    """Model score bands. Above `decline` the model alone declines; tenants can only tighten these."""

    review: float = 0.35
    step_up: float = 0.55
    decline: float = 0.85

    def band(self, score: float, can_step_up: bool) -> str:
        if score >= self.decline:
            return "decline"
        if score >= self.step_up:
            return "step_up" if can_step_up else "review"
        if score >= self.review:
            return "review"
        return "approve"


class Models:
    """The champion and challenger from the registry, with a drift monitor for the champion. The
    registry file is checked for changes at most every `recheck_s` seconds; a change loads the models
    it names, and a registry that fails to load keeps the models in use."""

    def __init__(self, path: pathlib.Path, recheck_s: float = 5.0, drift_window: int = 2000, drift_every: int = 500, drift_threshold: float = 0.2):
        self.path, self.recheck_s = path, recheck_s
        self.drift_args = (drift_window, drift_every, drift_threshold)
        self.champion: Model | None = None
        self.challenger: Model | None = None
        self.drift: DriftMonitor | None = None
        self._stamp_seen: tuple[int, int, int] = (0, 0, 0)
        self._checked = 0.0
        self._lock = threading.Lock()
        self._load()

    def _model(self, version: str) -> Model:
        return Model(self.path.parent / f"{version}.txt")

    def _stamp(self) -> tuple[int, int, int]:
        st = self.path.stat()
        return (st.st_ino, st.st_mtime_ns, st.st_size)

    def _load(self) -> None:
        stamp = self._stamp()  # before reading, so a write during the load is seen on the next check
        entry = registry.load(self.path)
        champion = self._model(entry["champion"])
        challenger = self._model(entry["challenger"]) if entry["challenger"] else None
        ref = champion.reference
        drift = DriftMonitor(ref["score_edges"], ref["score_shares"], *self.drift_args) if ref else None
        if self.champion is None or champion.version != self.champion.version:
            self.drift = drift
        self.champion, self.challenger = champion, challenger
        self._stamp_seen = stamp
        log.info(json.dumps({"event": "risk.models", "champion": champion.version, "challenger": challenger.version if challenger else None}))

    def refresh(self) -> None:
        now = time.monotonic()
        if now - self._checked < self.recheck_s:
            return
        with self._lock:
            self._checked = now
            try:
                if self._stamp() != self._stamp_seen:
                    self._load()
            except Exception as e:  # noqa: BLE001 (a bad registry must not stop scoring)
                log.error(json.dumps({"event": "risk.models_error", "error": str(e)}))


@dataclass
class Settings:
    model_enabled: bool = True
    thresholds: Thresholds = field(default_factory=Thresholds)
    blocklist: set[str] = field(default_factory=set)
    labels_path: pathlib.Path | None = None


class RiskService(risk_pb2_grpc.RiskScoringServiceServicer):
    def __init__(self, rules: RuleSet, model: Model | Models | None, settings: Settings, velocity: VelocityStore | None = None):
        self.rules = rules
        # A single Model (tests, the kill switch's absence of one) or the registry's Models.
        self.models = model if isinstance(model, Models) else None
        self.model = model.champion if isinstance(model, Models) else model
        self.settings = settings
        self.velocity = velocity or Velocity()
        self._labels_lock = threading.Lock()
        # Idempotency keys of labels already recorded, from the labels file when there is one.
        self._label_keys: set[str] = set()
        if settings.labels_path and settings.labels_path.exists():
            # A crash mid-append can leave a last line without its newline; end it, so the next
            # record starts on a line of its own.
            with settings.labels_path.open("rb+") as fh:
                fh.seek(0, 2)
                if fh.tell():
                    fh.seek(-1, 2)
                    if fh.read(1) != b"\n":
                        fh.write(b"\n")
            for line in settings.labels_path.read_text().splitlines():
                try:
                    key = json.loads(line).get("idempotency_key") if line.strip() else None
                except json.JSONDecodeError:
                    continue  # a line cut short by a crash mid-append
                if key:
                    self._label_keys.add(key)

    def Score(self, request, context):  # noqa: N802 (gRPC naming)
        started = time.perf_counter()
        facts = build_facts(request, self.velocity, self.settings.blocklist)
        hits = self.rules.evaluate(facts)
        live = [h for h in hits if not h.shadow]
        decision = max((h.rule.action for h in live), key=SEVERITY.get, default="approve")

        # One champion, challenger and drift monitor for the whole request, even if the registry changes meanwhile.
        if self.models is not None:
            self.models.refresh()
            model, challenger, drift = self.models.champion, self.models.challenger, self.models.drift
        else:
            model, challenger, drift = self.model, None, None
        rules_only = not (self.settings.model_enabled and model is not None)
        score, contributions, version = 0.0, [], "rules-only"
        if not rules_only:
            x = vector(facts)
            pred = model.predict(x)
            score, contributions, version = pred.score, pred.contributions, model.version
            can_step_up = request.payment_method.type == 1  # cards can do 3DS
            model_band = self.settings.thresholds.band(score, can_step_up)
            self._shadow(request.payment_id, facts["tenant_id"], x, model.version, score, model_band, can_step_up, challenger, drift)
            if SEVERITY[model_band] > SEVERITY[decision]:
                decision = model_band

        latency_ms = int((time.perf_counter() - started) * 1000)
        ts = Timestamp()
        ts.GetCurrentTime()
        response = risk_pb2.ScoreResponse(
            decision=DECISION[decision],
            score=score,
            model_version=version,
            rule_hits=[
                risk_pb2.RuleHit(rule_id=h.rule.id + (" (shadow)" if h.shadow else ""), rule_version=h.rule.version, action=DECISION[h.rule.action], reason=h.rule.reason)
                for h in hits
            ],
            contributions=[risk_pb2.Contribution(feature=f, weight=w) for f, w in contributions],
            latency_ms=latency_ms,
            rules_only=rules_only,
            evaluated_at=ts,
        )
        log.info(json.dumps({"event": "risk.scored", "payment_id": request.payment_id, "tenant_id": facts["tenant_id"], "decision": decision, "score": round(score, 4), "model_version": version, "rules": [h.rule.id for h in hits], "latency_ms": latency_ms}))
        return response

    def _shadow(self, payment_id: str, tenant: str, x: list[float], champion: str, score: float, band: str, can_step_up: bool,
                challenger: Model | None, drift: DriftMonitor | None) -> None:
        """The challenger scores the same payment in shadow, and the champion's score feeds the drift check."""
        if challenger is not None:
            try:
                c = challenger.predict(x, top=0).score
                c_band = self.settings.thresholds.band(c, can_step_up)
                log.info(json.dumps({"event": "risk.challenger", "payment_id": payment_id, "tenant_id": tenant, "champion": champion, "champion_score": round(score, 4), "champion_band": band,
                                     "challenger": challenger.version, "challenger_score": round(c, 4), "challenger_band": c_band, "agree": c_band == band}))
            except Exception as e:  # noqa: BLE001 (a challenger never affects scoring)
                log.warning(json.dumps({"event": "risk.challenger_error", "challenger": challenger.version, "error": str(e)}))
        if drift is not None:
            value = drift.add(score)
            if value is not None:
                level = logging.WARNING if value >= drift.threshold else logging.INFO
                log.log(level, json.dumps({"event": "risk.drift" if value >= drift.threshold else "risk.drift_check", "model": champion, "psi": round(value, 4), "threshold": drift.threshold, "window": drift.window}))

    def ReportLabel(self, request, context):  # noqa: N802
        # A label sent again under the same idempotency key is recorded once. The key is kept only after
        # the record is written, so a failed write is recorded on the retry. One key per label stays in
        # memory; without RISK_LABELS_PATH the keys last until the process restarts.
        key = request.context.idempotency_key
        record = {
            "payment_id": request.payment_id,
            "tenant_id": request.context.tenant.tenant_id,
            "label": risk_pb2.ReportLabelRequest.Label.Name(request.label),
            "source": request.source,
            "occurred_at": request.occurred_at.ToJsonString() if request.HasField("occurred_at") else None,
            "idempotency_key": key or None,
        }
        with self._labels_lock:
            if key and key in self._label_keys:
                return risk_pb2.ReportLabelResponse()
            if self.settings.labels_path:
                with self.settings.labels_path.open("a") as fh:
                    fh.write(json.dumps(record) + "\n")
            if key:
                self._label_keys.add(key)
        log.info(json.dumps({"event": "risk.label", **record}))
        return risk_pb2.ReportLabelResponse()
