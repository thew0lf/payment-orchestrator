"""Feature extraction and velocity counters.

Features use only data allowed outside the cardholder data environment: card fingerprint, BIN
facts, hashed email, IP, amounts, attempt kind. No card number ever reaches this service.
"""
from __future__ import annotations

import math
import threading
import time
from collections import defaultdict, deque
from typing import Any

# Order matters: it is the model's input layout. Changing it requires a new model version.
FEATURES = [
    "log_amount_usd",
    "is_initial",
    "is_trial",
    "is_rebill",
    "country_mismatch",
    "prepaid",
    "velocity_card_1h",
    "velocity_email_24h",
    "distinct_cards_email_24h",
    "hour_of_day",
]

# Rough fixed rates for the slice; production reads a daily FX table.
USD_RATES = {"USD": 1.0, "EUR": 1.08, "GBP": 1.27, "CAD": 0.73, "BRL": 0.18, "JPY": 0.0067}
MINOR_DIGITS = {"JPY": 0}


def amount_usd(amount_minor: int, currency: str) -> float:
    digits = MINOR_DIGITS.get(currency, 2)
    return amount_minor / (10**digits) * USD_RATES.get(currency, 1.0)


class Velocity:
    """Sliding-window counters keyed by tenant. In-process for the slice; the production adapter is
    Redis sorted sets with the same interface, shared across replicas."""

    def __init__(self) -> None:
        self._events: dict[str, deque[tuple[float, str]]] = defaultdict(deque)
        self._lock = threading.Lock()

    def record(self, key: str, member: str = "", now: float | None = None) -> None:
        with self._lock:
            self._events[key].append((now or time.time(), member))

    def count(self, key: str, window_s: float, now: float | None = None) -> int:
        cutoff = (now or time.time()) - window_s
        with self._lock:
            q = self._events[key]
            while q and q[0][0] < cutoff:
                q.popleft()
            return len(q)

    def distinct(self, key: str, window_s: float, now: float | None = None) -> int:
        cutoff = (now or time.time()) - window_s
        with self._lock:
            q = self._events[key]
            while q and q[0][0] < cutoff:
                q.popleft()
            return len({m for _, m in q})


def build_facts(req: Any, velocity: Velocity, blocklist: set[str], now: float | None = None) -> dict[str, Any]:
    """Turns a ScoreRequest into rule facts plus model features, and records this attempt."""
    tenant = req.context.tenant.tenant_id if req.HasField("context") else ""
    card = req.payment_method.card if req.HasField("payment_method") else None
    fingerprint = card.fingerprint if card else ""
    kind = {1: "initial", 2: "trial", 3: "rebill", 4: "reattempt", 5: "salvage"}.get(req.attempt_kind, "initial")
    usd = amount_usd(req.amount.amount_minor, req.amount.currency or "USD")
    issuer = (card.issuer_country if card else "") or ""
    mismatch = bool(issuer and req.billing_country and issuer.upper() != req.billing_country.upper())

    card_key, email_key = f"{tenant}:card:{fingerprint}", f"{tenant}:email:{req.email_hash}"
    if fingerprint:
        velocity.record(card_key, now=now)
    if req.email_hash:
        velocity.record(email_key, member=fingerprint, now=now)
    t = now or time.time()
    facts = {
        "tenant_id": tenant,
        "amount_usd": usd,
        "attempt_kind": kind,
        "country_mismatch": mismatch,
        "funding": (card.funding if card else "") or "unknown",
        "email_blocklisted": bool(req.email_hash) and req.email_hash in blocklist,
        "velocity_card_1h": velocity.count(card_key, 3600, now) if fingerprint else 0,
        "velocity_email_24h": velocity.count(email_key, 86400, now) if req.email_hash else 0,
        "distinct_cards_email_24h": velocity.distinct(email_key, 86400, now) if req.email_hash else 0,
        "hour_of_day": time.gmtime(t).tm_hour,
    }
    facts.update(dict(req.signals))
    return facts


def vector(facts: dict[str, Any]) -> list[float]:
    kind = facts["attempt_kind"]
    return [
        math.log1p(facts["amount_usd"]),
        float(kind == "initial"),
        float(kind == "trial"),
        float(kind == "rebill"),
        float(facts["country_mismatch"]),
        float(facts["funding"] == "prepaid"),
        float(facts["velocity_card_1h"]),
        float(facts["velocity_email_24h"]),
        float(facts["distinct_cards_email_24h"]),
        float(facts["hour_of_day"]),
    ]
