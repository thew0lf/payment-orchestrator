"""Merchant account health: dispute and fraud ratios against thresholds, and routing proposals (J5).

Reads the monthly ratios the data job writes (services/data-jobs ratios) and the router's config.
For each account it emits merchant_account.chargeback_ratio. When an account crosses a threshold,
it proposes a new version of every routing config that weights it: half the weight at early
warning, none at excessive, given to the healthy accounts in that config in proportion to their
current weights. A proposal changes nothing until two people approve it.

Volume is never split to hide a ratio: a breaching account's weight only goes down, weight never
moves onto another breaching account, no account enters a config it was not in, and when no
healthy account can take the volume there is no proposal, only the alert.
"""
from __future__ import annotations

import json
import sys
import uuid
from dataclasses import dataclass
from typing import Any, Iterable

import yaml

LEVELS = {"none": 0, "early_warning": 1, "excessive": 2}


@dataclass
class Health:
    merchant_account_id: str
    tenant_id: str
    level: str
    reason: str | None
    ratio: float | None
    threshold: float | None
    event: dict[str, Any]


def classify(row: dict[str, Any], t: dict[str, Any]) -> Health:
    """The worse of the dispute and fraud levels for one account and month."""
    found: list[tuple[int, str, float, float]] = []
    d, s = row.get("disputes") or 0, row.get("sales") or 0
    dr = row.get("dispute_ratio")
    if dr is not None and d >= t["dispute"]["min_count"]:
        for lvl in ("excessive", "early_warning"):
            if dr >= t["dispute"][lvl]:
                found.append((LEVELS[lvl], f"dispute_ratio_{lvl}", dr, t["dispute"][lvl]))
                break
    fr = row.get("fraud_amount_ratio")
    if fr is not None and (row.get("fraud_minor") or 0) >= t["fraud"]["min_amount_minor"]:
        for lvl in ("excessive", "early_warning"):
            if fr >= t["fraud"][lvl]:
                found.append((LEVELS[lvl], f"fraud_ratio_{lvl}", fr, t["fraud"][lvl]))
                break
    worst = max(found, default=None)
    level = {v: k for k, v in LEVELS.items()}[worst[0]] if worst else "none"
    event = {
        "merchant_account_id": row["merchant_account_id"], "window_days": 30, "disputes": int(d), "transactions": int(s),
        "ratio": float(dr or 0.0), "threshold_breached": any(r.startswith("dispute") for _, r, _, _ in found),
    }
    return Health(row["merchant_account_id"], row["tenant_id"], level, worst[1] if worst else None, worst[2] if worst else None, worst[3] if worst else None, event)


def shift(weights: dict[str, int], target: str, response: str, unhealthy: set[str]) -> dict[str, int] | None:
    """New weights with the target reduced and the difference given to healthy accounts, or None."""
    before = weights[target]
    keep = 0 if response == "remove" else before // 2
    freed = before - keep
    takers = {k: w for k, w in weights.items() if k != target and k not in unhealthy and w > 0}
    if freed == 0 or not takers:
        return None
    after = dict(weights)
    after[target] = keep
    total = sum(takers.values())
    # Largest remainder: each taker gets its share of the freed weight, rounded so the total is exact.
    shares = {k: freed * w / total for k, w in takers.items()}
    adds = {k: int(v) for k, v in shares.items()}
    for k in sorted(takers, key=lambda k: (adds[k] - shares[k], k))[: freed - sum(adds.values())]:
        adds[k] += 1
    for k, a in adds.items():
        after[k] = takers[k] + a
    return after


def check(before: dict[str, int], after: dict[str, int], unhealthy: set[str]) -> None:
    """The rules a proposal must keep, checked on every proposal before it is emitted."""
    assert set(after) == set(before), "no account enters or leaves a config"
    assert sum(after.values()) == sum(before.values()), "total weight is unchanged"
    for k in unhealthy & set(before):
        assert after[k] <= before[k], f"{k} is breaching and cannot gain weight"


def run(ratios: Iterable[dict[str, Any]], routing: dict[str, Any], thresholds: dict[str, Any], month: str) -> list[tuple[str, dict[str, Any]]]:
    rows = [r for r in ratios if r["month"] == month]
    health = [classify(r, thresholds) for r in rows]
    out: list[tuple[str, dict[str, Any]]] = [("merchant_account.chargeback_ratio", h.event) for h in health]
    for tid, tenant in routing["tenants"].items():
        unhealthy = {h.merchant_account_id for h in health if h.tenant_id == tid and h.level != "none"}
        for h in sorted((h for h in health if h.tenant_id == tid and h.level != "none"), key=lambda h: (-LEVELS[h.level], h.merchant_account_id)):
            for cfg in tenant["configs"]:
                weights = {k: int(v) for k, v in cfg["weights"].items()}
                if weights.get(h.merchant_account_id, 0) == 0:
                    continue
                after = shift(weights, h.merchant_account_id, thresholds["response"][h.level], unhealthy)
                if after is None:
                    continue
                check(weights, after, unhealthy)
                out.append(("routing.weight_proposed", {
                    "proposal_id": "wp_" + uuid.uuid4().hex[:16], "config_name": cfg["name"], "from_version": int(cfg["version"]),
                    "merchant_account_id": h.merchant_account_id, "reason": h.reason, "ratio": round(h.ratio, 6), "threshold": h.threshold,
                    "weights_before": weights, "weights_after": after, "approvals_required": int(thresholds["approvals_required"]),
                }))
    return out


def main(argv: list[str] | None = None) -> int:
    """ratio_monitor <ratios.jsonl> <routing.yaml> <thresholds.yaml> <YYYY-MM>: one event per line."""
    a = argv if argv is not None else sys.argv[1:]
    with open(a[0]) as fh:
        ratios = [json.loads(l) for l in fh if l.strip()]
    for kind, body in run(ratios, yaml.safe_load(open(a[1])), yaml.safe_load(open(a[2])), a[3]):
        print(json.dumps({"eventType": kind, "body": body}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
