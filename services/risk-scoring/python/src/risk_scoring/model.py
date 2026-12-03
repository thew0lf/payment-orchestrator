"""Versioned gradient-boosted model with per-feature contributions."""
from __future__ import annotations

import json
import pathlib
from dataclasses import dataclass

import lightgbm as lgb
import numpy as np

from .features import FEATURES


@dataclass
class Prediction:
    score: float
    contributions: list[tuple[str, float]]


class Model:
    def __init__(self, path: pathlib.Path):
        meta = json.loads(path.with_suffix(".json").read_text())
        if meta["features"] != FEATURES:
            raise ValueError(f"model {meta['version']} was trained on a different feature layout")
        self.version: str = meta["version"]
        self.metrics: dict = meta.get("metrics", {})
        # Training score distribution, for drift checks.
        self.reference: dict | None = meta.get("reference")
        self._booster = lgb.Booster(model_file=str(path))

    def predict(self, x: list[float], top: int = 5) -> Prediction:
        arr = np.asarray([x], dtype=np.float64)
        score = float(self._booster.predict(arr)[0])
        if top == 0:
            return Prediction(score=score, contributions=[])
        # SHAP-style contributions in log-odds space; the last column is the bias term.
        contrib = self._booster.predict(arr, pred_contrib=True)[0][:-1]
        ranked = sorted(zip(FEATURES, (float(c) for c in contrib)), key=lambda kv: abs(kv[1]), reverse=True)
        return Prediction(score=score, contributions=ranked[:top])
