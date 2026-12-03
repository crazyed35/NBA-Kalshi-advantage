"""Per-stat logistic (Platt) recalibration of raw model probabilities.

Parameters are fitted by `python -m app.backtest --fit` on walk-forward predictions and saved to
calibration.json. p_cal = sigmoid(a + b * logit(p_raw)); b < 1 pulls overconfident probabilities toward 50%.
"""
from __future__ import annotations

import json
import math
import os

import numpy as np

PATH = os.path.join(os.path.dirname(__file__), "calibration.json")
_params: dict[str, tuple[float, float]] = {}


def _load() -> None:
    global _params
    try:
        with open(PATH) as fh:
            _params = {k: (v["a"], v["b"]) for k, v in json.load(fh).items()}
    except (OSError, ValueError, KeyError):
        _params = {}


_load()


def _logit(p: float) -> float:
    p = min(max(p, 1e-4), 1 - 1e-4)
    return math.log(p / (1 - p))


def apply(stat: str, p: float, params: dict | None = None) -> float:
    ab = (params or _params).get(stat)
    if not ab:
        return p
    a, b = ab
    return 1.0 / (1.0 + math.exp(-(a + b * _logit(p))))


def fit(p: np.ndarray, y: np.ndarray) -> tuple[float, float]:
    """Logistic regression of y on logit(p), by Newton's method (2 parameters, no sklearn needed)."""
    x = np.log(np.clip(p, 1e-4, 1 - 1e-4) / (1 - np.clip(p, 1e-4, 1 - 1e-4)))
    X = np.column_stack([np.ones_like(x), x])
    w = np.array([0.0, 1.0])
    for _ in range(50):
        q = 1 / (1 + np.exp(-X @ w))
        g = X.T @ (y - q)
        H = -(X * (q * (1 - q))[:, None]).T @ X - 1e-6 * np.eye(2)
        step = np.linalg.solve(H, g)
        w = w - step
        if np.abs(step).max() < 1e-8:
            break
    return float(w[0]), float(w[1])


def save(params: dict[str, tuple[float, float]]) -> None:
    with open(PATH, "w") as fh:
        json.dump({k: {"a": round(a, 5), "b": round(b, 5)} for k, (a, b) in params.items()}, fh, indent=2)
    _load()
