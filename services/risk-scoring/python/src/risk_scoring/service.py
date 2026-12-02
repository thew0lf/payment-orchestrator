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


@dataclass
class Settings:
    model_enabled: bool = True
    thresholds: Thresholds = field(default_factory=Thresholds)
    blocklist: set[str] = field(default_factory=set)
    labels_path: pathlib.Path | None = None


class RiskService(risk_pb2_grpc.RiskScoringServiceServicer):
    def __init__(self, rules: RuleSet, model: Model | None, settings: Settings, velocity: VelocityStore | None = None):
        self.rules = rules
        self.model = model
        self.settings = settings
        self.velocity = velocity or Velocity()
        self._labels_lock = threading.Lock()
        # Idempotency keys of labels already recorded, from the labels file when there is one.
        self._label_keys: set[str] = set()
        if settings.labels_path and settings.labels_path.exists():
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

        rules_only = not (self.settings.model_enabled and self.model is not None)
        score, contributions, version = 0.0, [], "rules-only"
        if not rules_only:
            pred = self.model.predict(vector(facts))
            score, contributions, version = pred.score, pred.contributions, self.model.version
            can_step_up = request.payment_method.type == 1  # cards can do 3DS
            model_band = self.settings.thresholds.band(score, can_step_up)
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
