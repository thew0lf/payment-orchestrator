"""Score drift: the population stability index (PSI) of recent champion scores against the score
distribution the model was trained on (the `reference` in its metadata).

Scores fall into the reference's ten bins; PSI = sum over bins of (live - expected) * ln(live / expected).
A window of the most recent scores is checked every `every` scores; at or above `threshold` the
service logs a `risk.drift` event, which the log pipeline turns into an alarm.
"""
from __future__ import annotations

import bisect
import math
import threading
from collections import deque

EPS = 1e-4


def psi(expected: list[float], actual: list[float]) -> float:
    total = 0.0
    for e, a in zip(expected, actual):
        e, a = max(e, EPS), max(a, EPS)
        total += (a - e) * math.log(a / e)
    return total


class DriftMonitor:
    def __init__(self, edges: list[float], shares: list[float], window: int = 2000, every: int = 500, threshold: float = 0.2):
        if len(shares) != len(edges) + 1:
            raise ValueError("a reference needs one more share than edges")
        self.edges, self.shares = edges, shares
        self.window, self.every, self.threshold = window, every, threshold
        self._scores: deque[float] = deque(maxlen=window)
        self._seen = 0
        self._lock = threading.Lock()

    def add(self, score: float) -> float | None:
        """Adds one score. Returns the PSI when a check ran on a full window, else None."""
        with self._lock:
            self._scores.append(score)
            self._seen += 1
            if self._seen % self.every or len(self._scores) < self.window:
                return None
            counts = [0] * len(self.shares)
            for s in self._scores:
                counts[bisect.bisect_right(self.edges, s)] += 1
            return psi(self.shares, [c / len(self._scores) for c in counts])
