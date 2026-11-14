"""Velocity features from the event stream (D4).

Reads `payment.created` envelopes (one JSON object per line: eventType, tenant.tenantId,
occurredAt, body) and records each payment in the velocity store under the same keys scoring
uses, at the time the payment was created. Every payment is recorded once per key, by payment id,
so a payment that scoring already recorded and a redelivered event are both no-ops. With REDIS_URL
set, payments the risk service never scored count too; without it, records go to an in-process
store local to this command.

    python -m risk_scoring.velocity_stream < events.jsonl     # REDIS_URL set: the shared store
"""
from __future__ import annotations

import json
import os
import sys
from typing import Any, Iterable

from .detectors import ts
from .features import Velocity, VelocityStore, velocity_keys


def ingest(env: dict[str, Any], velocity: VelocityStore) -> bool:
    """Records one envelope; false when it is not a payment.created event with a payment id."""
    if env.get("eventType") != "payment.created":
        return False
    body = env.get("body") or {}
    payment = body.get("payment_id")
    if not payment:
        return False
    s = body.get("fraud_signals") or {}
    tenant = (env.get("tenant") or {}).get("tenantId", "")
    fingerprint = s.get("fingerprint", "")
    keys = velocity_keys(tenant, fingerprint, s.get("email_hash", ""), s.get("ip_hash", ""), s.get("device", ""), s.get("bin", ""))
    when = ts(env.get("occurredAt"))
    for k in keys.values():
        if k:
            velocity.record(k, member=fingerprint, now=when, event_id=payment)
    return True


def run(lines: Iterable[str], velocity: VelocityStore) -> int:
    n = 0
    for line in lines:
        if line.strip() and ingest(json.loads(line), velocity):
            n += 1
    return n


def main() -> None:
    url = os.environ.get("REDIS_URL", "")
    if url:
        import redis

        from .features import RedisVelocity

        velocity: VelocityStore = RedisVelocity(redis.Redis.from_url(url), timeout_s=1.0)
    else:
        velocity = Velocity()
    print(json.dumps({"recorded": run(sys.stdin, velocity)}))


if __name__ == "__main__":
    main()
