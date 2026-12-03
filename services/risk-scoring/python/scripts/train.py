#!/usr/bin/env python3
"""Trains the reference risk model on synthetic data and writes models/risk-<version>.{txt,json}.

The synthetic generator encodes the patterns the rules also look for (cross-border first charges,
prepaid trials, card and email velocity, odd hours) plus noise, so the model learns interactions the
rules cannot express. In production the same script trains on labeled history from ReportLabel.
Deterministic: same seed, same model.
"""
from __future__ import annotations

import json
import pathlib
import sys

import lightgbm as lgb
import numpy as np

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))
from risk_scoring.features import FEATURES  # noqa: E402

VERSION = "risk-2026.12.1"
SEED = 20261202


def synth(n: int, rng: np.random.Generator) -> tuple[np.ndarray, np.ndarray]:
    kind = rng.choice(3, size=n, p=[0.45, 0.15, 0.40])  # initial, trial, rebill
    amount = np.exp(rng.normal(3.6, 1.0, n))
    mismatch = rng.random(n) < 0.12
    prepaid = rng.random(n) < 0.08
    v_card = rng.poisson(0.4, n) + (rng.random(n) < 0.03) * rng.poisson(6, n)
    v_email = v_card + rng.poisson(0.3, n)
    distinct = np.minimum(v_email, 1 + (rng.random(n) < 0.04) * rng.poisson(3, n))
    hour = rng.integers(0, 24, n)
    # Network signals: AVS and CVV from the method's last authorization, 3DS, network tokens, wallets.
    avs = rng.choice(4, size=n, p=[0.55, 0.31, 0.09, 0.05])  # match, no result, partial, no match
    cvv_n = rng.random(n) < 0.03
    tds = rng.choice(3, size=n, p=[0.70, 0.27, 0.03])  # not run, authenticated, failed
    ntok = rng.random(n) < 0.20
    wallet = rng.random(n) < 0.12
    logit = (
        -4.2
        + 1.1 * mismatch * (kind == 0)
        + 0.9 * prepaid * (kind == 1)
        + 0.35 * np.minimum(v_card, 10)
        + 0.45 * np.maximum(distinct - 1, 0)
        + 0.25 * np.log1p(amount) * mismatch
        + 0.6 * ((hour >= 1) & (hour <= 5))
        - 1.3 * (kind == 2)
        - 0.4 * (avs == 0)
        + 0.5 * (avs == 2)
        + 1.2 * (avs == 3)
        + 1.4 * cvv_n
        - 1.1 * (tds == 1)
        + 1.6 * (tds == 2)
        - 0.6 * ntok
        - 0.5 * wallet
        + rng.normal(0, 0.5, n)
    )
    y = (rng.random(n) < 1 / (1 + np.exp(-logit))).astype(int)
    x = np.column_stack([
        np.log1p(amount), kind == 0, kind == 1, kind == 2, mismatch, prepaid, v_card, v_email, distinct, hour,
        avs == 0, avs == 3, avs == 2, cvv_n, tds == 1, tds == 2, ntok, wallet,
    ]).astype(np.float64)
    return x, y


def auc(y: np.ndarray, p: np.ndarray) -> float:
    order = np.argsort(p)
    ranks = np.empty_like(order, dtype=np.float64)
    ranks[order] = np.arange(1, len(p) + 1)
    pos = y == 1
    return float((ranks[pos].sum() - pos.sum() * (pos.sum() + 1) / 2) / (pos.sum() * (~pos).sum()))


def main() -> None:
    rng = np.random.default_rng(SEED)
    x, y = synth(60_000, rng)
    split = 48_000
    params = {"objective": "binary", "learning_rate": 0.08, "num_leaves": 15, "min_data_in_leaf": 40, "feature_fraction": 0.9, "seed": SEED, "deterministic": True, "verbose": -1}
    booster = lgb.train(params, lgb.Dataset(x[:split], y[:split], feature_name=FEATURES), num_boost_round=120)
    p = booster.predict(x[split:])
    metrics = {"auc": round(auc(y[split:], p), 4), "positive_rate": round(float(y.mean()), 4), "rows": int(len(y))}
    out = pathlib.Path(__file__).resolve().parents[1] / "models" / f"{VERSION}.txt"
    booster.save_model(str(out))
    # The holdout's score distribution in ten equal bins: drift is measured against it (drift.py).
    edges = [float(v) for v in np.quantile(p, [i / 10 for i in range(1, 10)])]
    shares = [float(v) for v in np.bincount(np.searchsorted(edges, p, side="right"), minlength=10) / len(p)]
    meta = {
        "version": VERSION, "features": FEATURES, "seed": SEED, "metrics": metrics, "trained_on": "synthetic",
        "reference": {"score_edges": [round(e, 6) for e in edges], "score_shares": [round(s, 6) for s in shares]},
        # Inputs no caller sends: the core runs no 3DS before scoring and charges cards only.
        "inputs_without_source": ["three_ds_authenticated", "three_ds_failed", "wallet"],
    }
    out.with_suffix(".json").write_text(json.dumps(meta, indent=2) + "\n")
    print(f"wrote {out.name}: {metrics}")


if __name__ == "__main__":
    main()
