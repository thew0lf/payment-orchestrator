"""Feature extraction and velocity counters.

Features use only data allowed outside the cardholder data environment: card fingerprint, BIN
facts, hashed email, IP, amounts, attempt kind. No card number ever reaches this service.
"""
from __future__ import annotations

import hashlib
import logging
import math
import threading
import time
import uuid
from collections import defaultdict, deque
from typing import Any, Protocol

log = logging.getLogger("risk")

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
    "avs_match",
    "avs_no_match",
    "avs_partial",
    "cvv_no_match",
    "three_ds_authenticated",
    "three_ds_failed",
    "network_token",
    "wallet",
]

# Card network AVS letters: Y, X, D and M match address and postal code; N matches neither; A, Z and W
# match only one. Other letters (P, U, R, S, G and others) are neither, and count as no result.
AVS_MATCH = {"Y", "X", "D", "M"}
AVS_NO_MATCH = {"N"}
AVS_PARTIAL = {"A", "Z", "W"}
THREE_DS = {0: "unspecified", 1: "not_attempted", 2: "authenticated", 3: "attempted", 4: "failed", 5: "unavailable", 6: "rejected"}

# Rough fixed rates for the slice; production reads a daily FX table.
USD_RATES = {"USD": 1.0, "EUR": 1.08, "GBP": 1.27, "CAD": 0.73, "BRL": 0.18, "JPY": 0.0067}
MINOR_DIGITS = {"JPY": 0}


def amount_usd(amount_minor: int, currency: str) -> float:
    digits = MINOR_DIGITS.get(currency, 2)
    return amount_minor / (10**digits) * USD_RATES.get(currency, 1.0)


DAY = 86400.0


class VelocityStore(Protocol):
    def record(self, key: str, member: str = "", now: float | None = None, event_id: str | None = None) -> None: ...
    def count(self, key: str, window_s: float, now: float | None = None) -> int: ...
    def distinct(self, key: str, window_s: float, now: float | None = None) -> int: ...


class Velocity:
    """Sliding-window counters in process: tests and a single local replica. Replicas share
    `RedisVelocity` instead."""

    def __init__(self) -> None:
        self._events: dict[str, deque[tuple[float, str]]] = defaultdict(deque)
        self._seen: dict[str, set[str]] = defaultdict(set)
        self._lock = threading.Lock()

    def record(self, key: str, member: str = "", now: float | None = None, event_id: str | None = None) -> None:
        with self._lock:
            if event_id is not None:
                if event_id in self._seen[key]:
                    return
                self._seen[key].add(event_id)
            self._events[key].append((now or time.time(), member))

    def _window(self, key: str, window_s: float, now: float | None) -> list[tuple[float, str]]:
        t = now or time.time()
        with self._lock:
            q = self._events[key]
            # Only events older than the longest window (a day) are dropped; shorter windows filter.
            while q and q[0][0] < t - DAY:
                q.popleft()
            return [(at, m) for at, m in q if t - window_s <= at <= t]

    def count(self, key: str, window_s: float, now: float | None = None) -> int:
        return len(self._window(key, window_s, now))

    def distinct(self, key: str, window_s: float, now: float | None = None) -> int:
        return len({m for _, m in self._window(key, window_s, now)})


class RedisVelocity:
    """Sliding windows as Redis sorted sets shared by every replica. Each event is one member scored
    by its time; members older than a day are trimmed on write and keys expire after a day idle.
    Timeouts are tight and retries off because scoring has a 30 ms budget. On a Redis error the
    store reports zero, skips Redis for a cooldown, and rules see `velocity_degraded`."""

    PREFIX = "payorch:risk:vel:"

    def __init__(self, client: Any, timeout_s: float = 0.02, cooldown_s: float = 5.0):
        self.r = client
        self.timeout_s = timeout_s
        self.cooldown_s = cooldown_s
        self.degraded = False
        self._open_until = 0.0  # breaker: after a failure, skip Redis until then

    def _closed(self) -> bool:
        if time.monotonic() < self._open_until:
            self.degraded = True
            return False
        return True

    def record(self, key: str, member: str = "", now: float | None = None, event_id: str | None = None) -> None:
        if not self._closed():
            return
        t = now or time.time()
        k = self.PREFIX + key
        try:
            p = self.r.pipeline(transaction=False)
            # One sorted-set member per event: the same payment recorded twice (by the score and by
            # its payment.created event) stays one member, at the time first recorded.
            p.zadd(k, {f"{event_id or uuid.uuid4().hex}|{member}": t}, nx=True)
            p.zremrangebyscore(k, "-inf", t - DAY)
            p.expire(k, int(DAY) + 60)
            p.execute()
        except Exception as e:  # noqa: BLE001 (any Redis failure degrades, never fails the score)
            self._degrade(e)

    def count(self, key: str, window_s: float, now: float | None = None) -> int:
        if not self._closed():
            return 0
        try:
            return int(self.r.zcount(self.PREFIX + key, (now or time.time()) - window_s, "+inf"))
        except Exception as e:  # noqa: BLE001
            self._degrade(e)
            return 0

    def distinct(self, key: str, window_s: float, now: float | None = None) -> int:
        if not self._closed():
            return 0
        try:
            members = self.r.zrangebyscore(self.PREFIX + key, (now or time.time()) - window_s, "+inf")
        except Exception as e:  # noqa: BLE001
            self._degrade(e)
            return 0
        return len({(m.decode() if isinstance(m, bytes) else m).split("|", 1)[1] for m in members})

    def _degrade(self, e: Exception) -> None:
        self._open_until = time.monotonic() + self.cooldown_s
        if not self.degraded:
            log.warning('{"event":"risk.velocity_degraded","error":"%s"}', type(e).__name__)
        self.degraded = True


def ip_hash(ip: str) -> str:
    """The form of a client IP in events and velocity keys: hex SHA-256, so no raw IP is stored."""
    return hashlib.sha256(ip.encode()).hexdigest() if ip else ""


def velocity_keys(tenant: str, fingerprint: str, email_hash: str, ip_digest: str, device: str, bin_: str) -> dict[str, str | None]:
    """The velocity keys of one payment, shared by scoring and the event stream (velocity_stream)."""
    return {
        "card": f"{tenant}:card:{fingerprint}" if fingerprint else None,
        "email": f"{tenant}:email:{email_hash}" if email_hash else None,
        "ip": f"{tenant}:ip:{ip_digest}" if ip_digest else None,
        "device": f"{tenant}:device:{device}" if device else None,
        "bin": f"{tenant}:bin:{bin_}" if bin_ else None,
    }


def build_facts(req: Any, velocity: VelocityStore, blocklist: set[str], now: float | None = None) -> dict[str, Any]:
    """Turns a ScoreRequest into rule facts plus model features, and records this attempt."""
    tenant = req.context.tenant.tenant_id if req.HasField("context") else ""
    card = req.payment_method.card if req.HasField("payment_method") else None
    fingerprint = card.fingerprint if card else ""
    kind = {1: "initial", 2: "trial", 3: "rebill", 4: "reattempt", 5: "salvage"}.get(req.attempt_kind, "initial")
    usd = amount_usd(req.amount.amount_minor, req.amount.currency or "USD")
    issuer = (card.issuer_country if card else "") or ""
    mismatch = bool(issuer and req.billing_country and issuer.upper() != req.billing_country.upper())

    bin_ = (card.bin if card else "") or ""
    ip, device, email = req.ip_address, req.device_fingerprint, req.email_hash
    keys = velocity_keys(tenant, fingerprint, email, ip_hash(ip), device, bin_)
    if hasattr(velocity, "degraded"):
        velocity.degraded = False
    # Every key records the card fingerprint as its member, so "distinct cards per X" is one query.
    # The payment id makes the record idempotent: the payment.created event for the same payment,
    # fed in by velocity_stream, does not count it again.
    for k in keys.values():
        if k:
            velocity.record(k, member=fingerprint, now=now, event_id=req.payment_id or None)

    def cnt(name: str, window: float) -> int:
        return velocity.count(keys[name], window, now) if keys[name] else 0

    def dist(name: str, window: float) -> int:
        return velocity.distinct(keys[name], window, now) if keys[name] else 0

    t = now or time.time()
    net = req.network if req.HasField("network") else None
    avs = (net.avs_result if net else "").strip().upper()
    cvv = (net.cvv_result if net else "").strip().upper()
    facts = {
        "tenant_id": tenant,
        "amount_usd": usd,
        "attempt_kind": kind,
        "country_mismatch": mismatch,
        "funding": (card.funding if card else "") or "unknown",
        "email_blocklisted": bool(email) and email in blocklist,
        "velocity_card_1m": cnt("card", 60),
        "velocity_card_1h": cnt("card", 3600),
        "velocity_email_24h": cnt("email", DAY),
        "distinct_cards_email_24h": dist("email", DAY),
        "velocity_ip_1h": cnt("ip", 3600),
        "distinct_cards_ip_1h": dist("ip", 3600),
        "distinct_cards_device_24h": dist("device", DAY),
        "velocity_bin_1m": cnt("bin", 60),
        "distinct_cards_bin_1h": dist("bin", 3600),
        "velocity_degraded": bool(getattr(velocity, "degraded", False)),
        "hour_of_day": time.gmtime(t).tm_hour,
        "avs_result": avs,
        "cvv_result": cvv,
        "three_ds": THREE_DS.get(net.three_ds if net else 0, "unspecified"),
        "eci": net.eci if net else "",
        "network_token": bool(net and net.network_token),
        "wallet": (net.wallet if net else "") or "",
    }
    # Tenant signals add facts for rules; they never replace the service's own facts, which feed the model.
    for k, v in req.signals.items():
        facts.setdefault(k, v)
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
        float(facts["avs_result"] in AVS_MATCH),
        float(facts["avs_result"] in AVS_NO_MATCH),
        float(facts["avs_result"] in AVS_PARTIAL),
        float(facts["cvv_result"] == "N"),
        float(facts["three_ds"] == "authenticated"),
        float(facts["three_ds"] in ("failed", "rejected")),
        float(facts["network_token"]),
        float(bool(facts["wallet"])),
    ]
