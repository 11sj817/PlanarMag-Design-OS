"""Small-data predictors for physics-driven corrections K(x).

The physics baseline always computes R_dc analytically; the learned model only
predicts the dimensionless correction factor K.  Models are deliberately simple
and data-efficient: ridge regression / quadratic response surface, Gaussian
process regression and bootstrap ridge ensembles.  Deep networks / XGBoost are
kept out of V0.1 because the dataset is small.
"""

from __future__ import annotations

import json
import math
import warnings
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import joblib
import numpy as np
from sklearn.gaussian_process import GaussianProcessRegressor
from sklearn.gaussian_process.kernels import ConstantKernel, RBF, WhiteKernel
from sklearn.linear_model import Ridge
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import PolynomialFeatures, StandardScaler

SUPPORTED_MODEL_TYPES = [
    "physics_baseline",
    "ridge_linear",
    "ridge_poly2",
    "gpr",
    "bootstrap_ridge_poly2",
]


def regression_metrics(y_true: np.ndarray, y_pred: np.ndarray) -> dict[str, float]:
    y_true = np.asarray(y_true, dtype=float).ravel()
    y_pred = np.asarray(y_pred, dtype=float).ravel()
    if len(y_true) == 0:
        return {"n": 0, "mae": float("nan"), "rmse": float("nan"), "r2": float("nan"), "mape_pct": float("nan"), "max_abs_error": float("nan"), "max_abs_rel_error_pct": float("nan")}
    err = y_pred - y_true
    mae = float(np.mean(np.abs(err)))
    rmse = float(np.sqrt(np.mean(err**2)))
    ss_res = float(np.sum(err**2))
    ss_tot = float(np.sum((y_true - np.mean(y_true)) ** 2))
    r2 = float(1.0 - ss_res / ss_tot) if ss_tot > 0 else float("nan")
    rel = np.abs(err) / np.maximum(np.abs(y_true), 1e-15)
    return {
        "n": int(len(y_true)),
        "mae": mae,
        "rmse": rmse,
        "r2": r2,
        "mape_pct": float(np.mean(rel) * 100.0),
        "max_abs_error": float(np.max(np.abs(err))),
        "max_abs_rel_error_pct": float(np.max(rel) * 100.0),
        "mean_error_bias": float(np.mean(err)),
    }


def _to_2d(X: Any) -> np.ndarray:
    arr = np.asarray(X, dtype=float)
    if arr.ndim == 1:
        arr = arr.reshape(1, -1)
    return arr


class _ConstantPredictor:
    def __init__(self, value: float = 1.0):
        self.value = float(value)

    def predict(self, X: np.ndarray, return_std: bool = False):
        n = _to_2d(X).shape[0]
        mean = np.full(n, self.value, dtype=float)
        return (mean, np.zeros(n)) if return_std else mean


class _EnsemblePredictor:
    def __init__(self, estimators: list[Any]):
        self.estimators = estimators

    def predict(self, X: np.ndarray, return_std: bool = False):
        X = _to_2d(X)
        preds = np.vstack([np.asarray(est.predict(X), dtype=float).ravel() for est in self.estimators])
        mean = preds.mean(axis=0)
        std = preds.std(axis=0, ddof=0)
        return (mean, std) if return_std else mean


def _make_ridge_pipeline(alpha: float, poly: bool) -> Pipeline:
    steps: list[tuple[str, Any]] = [("scaler", StandardScaler())]
    if poly:
        steps.append(("poly", PolynomialFeatures(degree=2, include_bias=False)))
        steps.append(("poly_scaler", StandardScaler()))
    steps.append(("ridge", Ridge(alpha=float(alpha))))
    return Pipeline(steps)


def fit_predictor(
    model_type: str,
    X: np.ndarray,
    y: np.ndarray,
    *,
    alpha: float = 1.0,
    n_bootstrap: int = 24,
    seed: int = 42,
) -> tuple[Any, dict[str, Any]]:
    """Fit a predictor and return (fitted estimator, hyperparameters)."""
    X = _to_2d(X)
    y = np.asarray(y, dtype=float).ravel()
    if len(X) != len(y) or len(y) == 0:
        raise ValueError("X and y must be non-empty and have the same length")
    if model_type == "physics_baseline":
        return _ConstantPredictor(1.0), {"baseline": "K=1 (analytical R_ideal)"}
    if model_type == "ridge_linear":
        est = _make_ridge_pipeline(alpha, poly=False)
        est.fit(X, y)
        return est, {"alpha": float(alpha), "poly_degree": 1}
    if model_type == "ridge_poly2":
        est = _make_ridge_pipeline(alpha, poly=True)
        est.fit(X, y)
        return est, {"alpha": float(alpha), "poly_degree": 2}
    if model_type == "gpr":
        # Regularized small-data kernel: ARD RBF with moderate length-scale bounds
        # and a non-negligible white-noise floor.  Earlier settings drove the noise
        # to 1e-8 and saturated length scales at their upper bound, producing
        # overconfident training fits and near-constant, uninformative uncertainty.
        kernel = ConstantKernel(1.0, (1e-2, 1e2)) * RBF(
            length_scale=np.full(X.shape[1], 2.0), length_scale_bounds=(0.3, 10.0)
        ) + WhiteKernel(noise_level=2e-3, noise_level_bounds=(1e-5, 1e-1))
        est = Pipeline(
            [
                ("scaler", StandardScaler()),
                (
                    "gpr",
                    GaussianProcessRegressor(
                        kernel=kernel,
                        normalize_y=True,
                        alpha=1e-8,
                        n_restarts_optimizer=2,
                        random_state=seed,
                    ),
                ),
            ]
        )
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            est.fit(X, y)
        hp = {"kernel": str(est.named_steps["gpr"].kernel_), "alpha": float(est.named_steps["gpr"].alpha)}
        return est, hp
    if model_type == "bootstrap_ridge_poly2":
        rng = np.random.default_rng(seed)
        estimators = []
        n = len(y)
        for _ in range(n_bootstrap):
            idx = rng.integers(0, n, size=n)
            est = _make_ridge_pipeline(alpha, poly=True)
            est.fit(X[idx], y[idx])
            estimators.append(est)
        return _EnsemblePredictor(estimators), {"alpha": float(alpha), "poly_degree": 2, "n_bootstrap": n_bootstrap, "seed": seed}
    raise ValueError(f"unknown model_type {model_type!r}; supported: {SUPPORTED_MODEL_TYPES}")


def predict_with_std(model: Any, X: Any) -> tuple[np.ndarray, np.ndarray]:
    X2 = _to_2d(X)
    if isinstance(model, _ConstantPredictor):
        return model.predict(X2, return_std=True)
    if isinstance(model, _EnsemblePredictor):
        return model.predict(X2, return_std=True)
    if isinstance(model, Pipeline):
        est = model.steps[-1][1]
        if isinstance(est, GaussianProcessRegressor):
            mean, std = model.predict(X2, return_std=True)
            return np.asarray(mean, dtype=float), np.asarray(std, dtype=float)
        mean = np.asarray(model.predict(X2), dtype=float)
        # residual-based heuristic uncertainty for deterministic linear models
        return mean, np.zeros_like(mean)
    mean = np.asarray(model.predict(X2), dtype=float)
    return mean, np.zeros_like(mean)


def save_predictor(model: Any, metadata: dict[str, Any], directory: str | Path) -> Path:
    d = Path(directory)
    d.mkdir(parents=True, exist_ok=True)
    joblib.dump(model, d / "model.joblib")
    (d / "metadata.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    return d


def load_predictor(directory: str | Path) -> tuple[Any, dict[str, Any]]:
    d = Path(directory)
    model = joblib.load(d / "model.joblib")
    meta = json.loads((d / "metadata.json").read_text(encoding="utf-8"))
    return model, meta


def applicability_domain(
    X_train: np.ndarray,
    feature_names: list[str],
    X_query: np.ndarray,
    *,
    outside_z_limit: float = 1.0,
) -> dict[str, Any]:
    """Distance-based applicability check using per-feature training range.

    The score is the maximum positive outside-range displacement divided by the
    training standard deviation (0 when inside the training box).  Queries inside
    the observed box are in-domain; queries outside by more than ``outside_z_limit``
    training standard deviations are flagged for fallback to real simulation.
    """
    X_train = _to_2d(X_train)
    Xq = _to_2d(X_query)
    mean = X_train.mean(axis=0)
    std = X_train.std(axis=0)
    lo = X_train.min(axis=0)
    hi = X_train.max(axis=0)
    # For a feature that was constant in training, std=0.  Using 1.0 as a fallback
    # would silently accept real extrapolation (e.g. pitch_y 1.2 -> 1.4 gives only
    # 0.2 "z").  Use a floor tied to the feature magnitude instead, so any material
    # departure from a constant training feature is rejected by the domain check.
    scale_floor = 0.05 * np.maximum(np.maximum(np.abs(lo), np.abs(hi)), 1e-6)
    effective_std = np.where(std < 1e-12, scale_floor, std)
    scores = []
    outside = []
    for row in Xq:
        above = np.maximum(row - hi, 0.0) / effective_std
        below = np.maximum(lo - row, 0.0) / effective_std
        dz = np.maximum(above, below)
        scores.append(float(np.max(dz)))
        outside.append([feature_names[i] for i in range(len(feature_names)) if dz[i] > 0])
    return {
        "outside_z": scores,
        "in_domain": [bool(s <= outside_z_limit + 1e-12) for s in scores],
        "outside_features": outside,
        "feature_min": dict(zip(feature_names, lo.tolist())),
        "feature_max": dict(zip(feature_names, hi.tolist())),
        "feature_mean": dict(zip(feature_names, mean.tolist())),
        "feature_std": dict(zip(feature_names, std.tolist())),
        "feature_scale_effective": dict(zip(feature_names, effective_std.tolist())),
        "outside_z_limit": outside_z_limit,
    }
