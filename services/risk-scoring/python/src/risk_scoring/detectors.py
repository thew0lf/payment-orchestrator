"""Streaming fraud detectors over the platform event stream.

Each detector watches one pattern no single payment shows, keeps windowed state per tenant and
emits a `rule.fired` body (contracts/events/rule/rule.fired.v1.json) when it matches. Detectors
start in shadow: a shadow fire records the effect that would apply, with `applied: false`.

Input is the event envelope as JSON, one per Kafka message:
    {"eventId", "eventType", "tenant": {"tenantId"}, "aggregateId", "occurredAt", "body": {...}}
`body` is the event body in its catalog schema. Card facts arrive on `payment.created` in the
optional `fraud_signals` object (fingerprint, BIN, device, hashed IP and email: no card number).

Run: `python -m risk_scoring.detectors < events.jsonl` prints one fired rule per line; in a
cluster the same `Detectors.handle` sits behind a Kafka consumer group keyed by tenant.
"""
from __future__ import annotations

import json
import pathlib
import sys
import time
import uuid
from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Iterable, Iterator

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]


def ts(value: str | None) -> float:
    if not value:
        return time.time()
    return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()


@dataclass
class Fired:
    rule_id: str
    rule_version: int
    mode: str
    scope_type: str
    scope_id: str
    subject_type: str
    subject_id: str
    effects: list[str]
    evidence: dict[str, Any] = field(default_factory=dict)

    def body(self) -> dict[str, Any]:
        """The rule.fired event body. Evidence travels in the alert, not in this schema."""
        return {
            "rule_id": self.rule_id, "rule_version": self.rule_version, "scope_type": self.scope_type, "scope_id": self.scope_id,
            "mode": self.mode, "subject_type": self.subject_type, "subject_id": self.subject_id,
            "effects": [{"type": e, "target": self.subject_id, "applied": self.mode == "live"} for e in self.effects],
        }


class Window:
    """Timestamped entries kept for `span` seconds."""

    def __init__(self, span: float):
        self.span = span
        self.items: deque[tuple[float, Any]] = deque()

    def add(self, t: float, item: Any) -> None:
        self.items.append((t, item))
        self.trim(t)

    def trim(self, now: float) -> None:
        while self.items and self.items[0][0] < now - self.span:
            self.items.popleft()

    def values(self) -> list[Any]:
        return [v for _, v in self.items]


class Cooldown:
    """One fire per subject per window, so a running attack raises one alert, not thousands."""

    def __init__(self) -> None:
        self.until: dict[tuple[str, str], float] = {}

    def ready(self, rule: str, subject: str, now: float, span: float) -> bool:
        if self.until.get((rule, subject), 0) > now:
            return False
        self.until[(rule, subject)] = now + span
        return True


class Detectors:
    def __init__(self, config: dict[str, Any]):
        self.cfg = {d["id"]: d for d in config["detectors"]}
        self.payments: dict[str, dict[str, Any]] = {}  # payment_id -> facts from payment.created
        self.windows: dict[tuple, Window] = {}
        self.totals: dict[tuple, int] = defaultdict(int)
        self.cooldown = Cooldown()
        self.devices: dict[tuple[str, str], set[str]] = defaultdict(set)  # (tenant, customer) -> devices seen

    @classmethod
    def from_yaml(cls, text: str) -> "Detectors":
        return cls(yaml.safe_load(text))

    def _w(self, key: tuple, span: float) -> Window:
        w = self.windows.get(key)
        if w is None:
            w = self.windows[key] = Window(span)
        return w

    def _fire(self, rule: str, now: float, scope: tuple[str, str], subject: tuple[str, str], evidence: dict[str, Any]) -> list[Fired]:
        c = self.cfg[rule]
        if not self.cooldown.ready(rule, f"{scope[1]}:{subject[1]}", now, c["window_s"]):
            return []
        return [Fired(rule, c["version"], c["mode"], scope[0], scope[1], subject[0], subject[1], c["effects"], evidence)]

    def handle(self, env: dict[str, Any]) -> list[Fired]:
        kind, body = env["eventType"], env.get("body") or {}
        tenant = (env.get("tenant") or {}).get("tenantId", "")
        now = ts(env.get("occurredAt"))
        out: list[Fired] = []
        if kind == "payment.created":
            self.payments[body["payment_id"]] = {
                "customer_id": body.get("customer_id"), "amount_minor": (body.get("amount") or {}).get("amount_minor", 0),
                **(body.get("fraud_signals") or {}),
            }
            out += self._enumeration(tenant, body["payment_id"], now)
        elif kind in ("payment.authorized", "payment.declined"):
            out += self._card_testing(tenant, body, kind == "payment.declined", now)
        elif kind == "payment.captured":
            p = self.payments.get(body["payment_id"], {})
            self.totals[(tenant, "captured", p.get("customer_id"))] += (body.get("amount") or {}).get("amount_minor", p.get("amount_minor", 0))
        elif kind == "refund.succeeded":
            out += self._refund_abuse(tenant, body, now)
        elif kind == "payee.destination_added":
            self._w((tenant, "new_destination", body["payee_id"]), self.cfg["payout-after-new-destination"]["window_s"]).add(now, body["destination_id"])
        elif kind == "payout.created":
            out += self._payout(tenant, body, now)
        elif kind == "dispute.opened":
            out += self._disputes(tenant, body, now)
        elif kind == "customer.session_started":
            self._session(tenant, body, now)
        elif kind == "customer.profile_changed":
            self._profile_changed(tenant, body, now)
        if kind == "payment.created":
            out += self._takeover(tenant, body, now)
        if kind == "payment.authorized" and body.get("merchant_account_id"):
            self._w((tenant, "sales", body["merchant_account_id"]), self.cfg["dispute-ratio"]["window_s"]).add(now, body["payment_id"])
        return out

    def _card_testing(self, tenant: str, body: dict[str, Any], declined: bool, now: float) -> list[Fired]:
        c = self.cfg["card-testing"]
        p = self.payments.get(body["payment_id"], {})
        if declined and not body.get("terminal", True) and body.get("will_cascade"):
            return []  # a cascading hop is not an outcome yet
        if p.get("amount_minor", 0) > c["small_amount_minor"]:
            return []
        out: list[Fired] = []
        cohorts = [("merchant_account", body.get("merchant_account_id"))]
        if p.get("bin"):
            cohorts.append(("bin", p["bin"]))
        for scope, key in cohorts:
            if not key:
                continue
            w = self._w((tenant, "small_auths", scope, key), c["window_s"])
            w.add(now, declined)
            outcomes = w.values()
            if len(outcomes) >= c["min_attempts"] and sum(outcomes) / len(outcomes) >= c["min_decline_rate"]:
                out += self._fire("card-testing", now, ("tenant", tenant), (scope, key), {"attempts": len(outcomes), "declines": sum(outcomes)})
        return out

    def _enumeration(self, tenant: str, payment_id: str, now: float) -> list[Fired]:
        c = self.cfg["enumeration"]
        p = self.payments[payment_id]
        out: list[Fired] = []
        if not p.get("fingerprint"):
            return out
        for subject in ("device", "customer_id"):
            key = p.get(subject)
            if not key:
                continue
            w = self._w((tenant, "cards", subject, key), c["window_s"])
            w.add(now, p["fingerprint"])
            cards = len(set(w.values()))
            if cards > c["max_distinct_cards"]:
                out += self._fire("enumeration", now, ("tenant", tenant), ("device" if subject == "device" else "customer", key), {"distinct_cards": cards})
        return out

    def _refund_abuse(self, tenant: str, body: dict[str, Any], now: float) -> list[Fired]:
        p = self.payments.get(body["payment_id"], {})
        customer = p.get("customer_id")
        if not customer:
            return []
        refunded = self.totals[(tenant, "refunded", customer)] = self.totals[(tenant, "refunded", customer)] + (body.get("amount") or {}).get("amount_minor", 0)
        captured = self.totals[(tenant, "captured", customer)]
        if refunded > captured:
            return self._fire("refund-abuse", now, ("tenant", tenant), ("customer", customer), {"refunded_minor": refunded, "captured_minor": captured})
        return []

    def _payout(self, tenant: str, body: dict[str, Any], now: float) -> list[Fired]:
        c = self.cfg["payout-after-new-destination"]
        w = self._w((tenant, "new_destination", body["payee_id"]), c["window_s"])
        w.trim(now)
        amount = (body.get("amount") or {}).get("amount_minor", 0)
        if w.values() and amount >= c["min_amount_minor"]:
            return self._fire("payout-after-new-destination", now, ("tenant", tenant), ("payout", body["payout_id"]), {"payee_id": body["payee_id"], "amount_minor": amount})
        return []

    def _disputes(self, tenant: str, body: dict[str, Any], now: float) -> list[Fired]:
        c = self.cfg["dispute-ratio"]
        ma = body["merchant_account_id"]
        disputes = self._w((tenant, "disputes", ma), c["window_s"])
        disputes.add(now, body["dispute_id"])
        sales = self._w((tenant, "sales", ma), c["window_s"])
        sales.trim(now)
        n_disputes, n_sales = len(disputes.values()), len(sales.values())
        if n_disputes >= c["min_disputes"] and n_sales and n_disputes / n_sales >= c["early_warning_ratio"]:
            return self._fire("dispute-ratio", now, ("merchant_account", ma), ("merchant_account", ma), {"disputes": n_disputes, "sales": n_sales, "ratio": round(n_disputes / n_sales, 5)})
        return []


    # Account takeover: a session from a device the customer has not used before (the customer has
    # used another one), contact details changed, then a large charge, all within the window.
    def _session(self, tenant: str, body: dict[str, Any], now: float) -> None:
        known = self.devices[(tenant, body["customer_id"])]
        if known and body["device"] not in known:
            self._w((tenant, "new_device", body["customer_id"]), self.cfg["account-takeover"]["window_s"]).add(now, body["device"])
        known.add(body["device"])

    def _profile_changed(self, tenant: str, body: dict[str, Any], now: float) -> None:
        c = self.cfg["account-takeover"]
        new = self._w((tenant, "new_device", body["customer_id"]), c["window_s"])
        new.trim(now)
        changed = [f for f in body["fields"] if f in c["fields"]]
        if new.values() and changed:
            self._w((tenant, "takeover_profile", body["customer_id"]), c["window_s"]).add(now, changed)

    def _takeover(self, tenant: str, body: dict[str, Any], now: float) -> list[Fired]:
        c = self.cfg["account-takeover"]
        customer = body.get("customer_id")
        amount = (body.get("amount") or {}).get("amount_minor", 0)
        if not customer or amount < c["min_amount_minor"]:
            return []
        changes = self._w((tenant, "takeover_profile", customer), c["window_s"])
        changes.trim(now)
        if not changes.values():
            return []
        devices = self._w((tenant, "new_device", customer), c["window_s"]).values()
        fields = sorted({f for change in changes.values() for f in change})
        return self._fire("account-takeover", now, ("tenant", tenant), ("customer", customer),
                          {"payment_id": body["payment_id"], "amount_minor": amount, "new_devices": sorted(set(devices)), "changed": fields})


def run(lines: Iterable[str], detectors: Detectors) -> Iterator[dict[str, Any]]:
    """rule.fired events in the outbox envelope, for payorch.rule.v1. The event id is derived from
    the source event and the rule, so a replayed source event yields the same id."""
    for line in lines:
        if line.strip():
            env = json.loads(line)
            tenant = (env.get("tenant") or {}).get("tenantId", "")
            source = env.get("eventId")
            for f in detectors.handle(env):
                yield {
                    # Without a source event id there is nothing stable to derive from, so the id is random.
                    "eventId": str(uuid.uuid5(uuid.NAMESPACE_URL, f"rule.fired/{source}/{f.rule_id}/{f.subject_id}")) if source else str(uuid.uuid4()),
                    "eventType": "rule.fired", "schemaVersion": 1, "tenant": {"tenantId": tenant},
                    "aggregateType": "rule", "aggregateId": f.rule_id, "occurredAt": env.get("occurredAt"),
                    "producer": "risk-detectors", "body": f.body(), "evidence": f.evidence,
                }


def main() -> None:
    config = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "rules" / "detectors.yaml"
    for record in run(sys.stdin, Detectors.from_yaml(config.read_text())):
        print(json.dumps(record), flush=True)


if __name__ == "__main__":
    main()
