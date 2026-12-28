"""Training, independent evaluation and versioned registration of correction models."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import joblib
import numpy as np

from planarmag.core.io import sha256_obj, write_json
from planarmag.experiments.domain import (
    build_raw_param_domain,
    evaluate_domain,
    raw_param_tolerance_from_meta,
    resolve_raw_param_domain,
)
from planarmag.experiments.features import FEATURE_NAMES, RAW_PARAM_ABS_TOL, TARGET_NAME, feature_vector
from planarmag.experiments.models import (
    _ConstantPredictor,
    _EnsemblePredictor,
    applicability_domain,
    fit_predictor,
    load_predictor,
    predict_with_std,
    regression_metrics,
    save_predictor,
)
from planarmag.experiments.store import SimulationStore

MODEL_ID = "via-coupon-kgeom-dc"
MODEL_FAMILY = "physics_correction"
DEFAULT_ALPHA_GRID = [0.01, 0.1, 1.0, 10.0, 100.0]
DEFAULT_MODEL_TYPES = ["physics_baseline", "ridge_linear", "ridge_poly2", "gpr", "bootstrap_ridge_poly2"]


def _xy(rows: list[dict[str, Any]]) -> tuple[np.ndarray, np.ndarray, list[str]]:
    X = np.array([feature_vector(r["params"], FEATURE_NAMES) for r in rows], dtype=float)
    y = np.array([float(r["target_value"]) for r in rows], dtype=float)
    ids = [r["sample_id"] for r in rows]
    return X, y, ids


def next_version(store: SimulationStore, model_id: str = MODEL_ID) -> str:
    existing = [m["version"] for m in store.list_models(model_id=model_id)]
    nums = []
    for v in existing:
        try:
            nums.append(int(v.lstrip("v")))
        except ValueError:
            pass
    return f"v{max(nums) + 1 if nums else 1:03d}"


def train_model_version(
    store: SimulationStore,
    *,
    target_name: str = TARGET_NAME,
    model_id: str = MODEL_ID,
    version: str | None = None,
    artifact_root: str | Path = "artifacts/models",
    model_types: list[str] | None = None,
    alpha_grid: list[float] | None = None,
    seed: int = 42,
    notes: str = "",
) -> dict[str, Any]:
    rows = store.get_samples(target_name=target_name, tier="L2_FEMM_2D", solver="FEMM_CURRENT_FLOW")
    fit_rows = [r for r in rows if r["split"] == "FIT" and r["run_status"] == "PASSED"]
    val_rows = [r for r in rows if r["split"] == "VAL" and r["run_status"] == "PASSED"]
    test_rows = [r for r in rows if r["split"] == "TEST" and r["run_status"] == "PASSED"]
    if not fit_rows or not val_rows or not test_rows:
        raise ValueError(f"FIT/VAL/TEST samples are required (got {len(fit_rows)}/{len(val_rows)}/{len(test_rows)})")

    X_fit, y_fit, ids_fit = _xy(fit_rows)
    X_val, y_val, ids_val = _xy(val_rows)
    X_test, y_test, ids_test = _xy(test_rows)
    # Guard leakage: no sample id or run may appear in more than one split.
    if (set(ids_fit) & set(ids_val)) or (set(ids_fit) & set(ids_test)) or (set(ids_val) & set(ids_test)):
        raise ValueError("data leakage: sample IDs overlap across FIT/VAL/TEST")
    groups = {r["group_id"] for r in fit_rows + val_rows}
    if groups & {r["group_id"] for r in test_rows}:
        raise ValueError("group leakage: a geometry family appears in both train/val and TEST")

    model_types = model_types or DEFAULT_MODEL_TYPES
    alpha_grid = alpha_grid or DEFAULT_ALPHA_GRID
    comparison: list[dict[str, Any]] = []
    fitted_on_fit: list[tuple[str, float, Any, dict[str, Any], dict[str, float]]] = []
    for mt in model_types:
        alphas = alpha_grid if mt in ("ridge_linear", "ridge_poly2", "bootstrap_ridge_poly2") else [float("nan")]
        for alpha in alphas:
            try:
                est, hp = fit_predictor(mt, X_fit, y_fit, alpha=alpha, seed=seed)
                pred_val, _ = predict_with_std(est, X_val)
                mv = regression_metrics(y_val, pred_val)
                comparison.append({"model_type": mt, "alpha": None if np.isnan(alpha) else alpha, "val_metrics": mv, "hyperparams": hp})
                fitted_on_fit.append((mt, alpha, est, hp, mv))
            except Exception as exc:  # keep failed candidates visible
                comparison.append({"model_type": mt, "alpha": None if np.isnan(alpha) else alpha, "error": repr(exc)})

    valid = [c for c in fitted_on_fit if np.isfinite(c[4]["rmse"])]
    if not valid:
        raise RuntimeError("no candidate model could be fitted")
    valid.sort(key=lambda t: (t[4]["rmse"], t[0] != "physics_baseline"))
    best_mt, best_alpha, best_est_fit, best_hp, best_val_metrics = valid[0]
    best_val_metrics = {k: float(v) if isinstance(v, (int, float, np.floating)) else v for k, v in best_val_metrics.items()}

    # Refit selected configuration on FIT+VAL; TEST remains untouched.
    X_train = np.vstack([X_fit, X_val])
    y_train = np.concatenate([y_fit, y_val])
    ids_train = ids_fit + ids_val
    final_model, final_hp = fit_predictor(best_mt, X_train, y_train, alpha=best_alpha, seed=seed)

    # Uncertainty provider: native if model has it, otherwise a bootstrap ensemble.
    native_std = best_mt in ("gpr", "bootstrap_ridge_poly2")
    if native_std:
        uncertainty_model = None
        predict_provider = final_model
    else:
        uncertainty_model, _ = fit_predictor("bootstrap_ridge_poly2", X_train, y_train, alpha=best_alpha if np.isfinite(best_alpha) else 1.0, seed=seed)
        predict_provider = uncertainty_model

    def _predict_arrays(Xq: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        mean, _ = predict_with_std(final_model, Xq)
        if native_std:
            _, std = predict_with_std(final_model, Xq)
        else:
            _, std = predict_with_std(uncertainty_model, Xq)
            if isinstance(final_model, _ConstantPredictor):
                mean = np.full(len(Xq), final_model.value, dtype=float)
        return np.asarray(mean, dtype=float), np.asarray(std, dtype=float)

    train_pred, train_std = _predict_arrays(X_train)
    test_pred, test_std = _predict_arrays(X_test)
    val_pred, val_std = _predict_arrays(X_val)
    train_metrics = regression_metrics(y_train, train_pred)
    test_metrics = regression_metrics(y_test, test_pred)
    val_metrics_final = regression_metrics(y_val, val_pred)

    # Applicability domain = 8-D feature box AND raw geometry/material parameter box.
    train_params = [r["params"] for r in fit_rows + val_rows]
    test_params = [r["params"] for r in test_rows]
    raw_param_domain = build_raw_param_domain(train_params)
    domain = evaluate_domain(
        X_train,
        FEATURE_NAMES,
        X_test,
        train_params=train_params,
        query_params=test_params,
        raw_param_domain=raw_param_domain,
    )
    applicability_metadata = {
        k: domain[k] for k in ("feature_min", "feature_max", "feature_mean", "feature_std", "outside_z_limit")
    }
    applicability_metadata["raw_param_domain"] = raw_param_domain
    applicability_metadata["raw_param_abs_tol"] = RAW_PARAM_ABS_TOL
    version = version or next_version(store, model_id)
    artifact_dir = Path(artifact_root) / model_id / version
    artifact_dir.mkdir(parents=True, exist_ok=True)
    data_hash = sha256_obj(
        {
            "target": target_name,
            "feature_names": FEATURE_NAMES,
            "samples": [
                {"sample_id": r["sample_id"], "features": r["features"], "target_value": r["target_value"], "group": r["group_id"]}
                for r in sorted(fit_rows + val_rows, key=lambda z: z["sample_id"])
            ],
        }
    )
    metadata = {
        "model_id": model_id,
        "version": version,
        "target_name": target_name,
        "model_type": best_mt,
        "hyperparameters": final_hp,
        "feature_names": FEATURE_NAMES,
        "physics_equation": "R_dc_eff_pred = R_dc_ideal(params) * K_pred(features); R_dc_ideal = rho*L_inlet/(W*t) + R_via_single/N",
        "data_hash": data_hash,
        "training_sample_ids": ids_train,
        "validation_sample_ids": ids_val,
        "test_sample_ids": ids_test,
        "training_groups": sorted(groups),
        "test_groups": sorted({r["group_id"] for r in test_rows}),
        "train_metrics": train_metrics,
        "validation_metrics_holdout": val_metrics_final,
        "test_metrics_independent": test_metrics,
        "selection_validation_metrics": best_val_metrics,
        "candidate_comparison": comparison,
        "native_std": native_std,
        "applicability_domain": applicability_metadata,
        "raw_param_domain": raw_param_domain,
        "raw_param_abs_tol": RAW_PARAM_ABS_TOL,
        "seed": seed,
        "sklearn_version": __import__("sklearn").__version__,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "notes": notes,
        "status_scope": "RESEARCH_CORRECTION_ONLY: DC L2 FEMM 2-D coupon, not AC loss, not manufacturing release.",
    }
    save_predictor(final_model, metadata, artifact_dir)
    if uncertainty_model is not None:
        joblib.dump(uncertainty_model, artifact_dir / "uncertainty_model.joblib")
    write_json(artifact_dir / "artifact_manifest.json", {"files": ["model.joblib", "metadata.json", "evaluation.json"] + (["uncertainty_model.joblib"] if uncertainty_model is not None else [])})
    evaluation = {
        "model_id": model_id,
        "version": version,
        "selected_model_type": best_mt,
        "selected_alpha": None if not np.isfinite(best_alpha) else best_alpha,
        "train_metrics": train_metrics,
        "validation_metrics_selection": best_val_metrics,
        "validation_metrics_after_refit": val_metrics_final,
        "test_metrics_independent": test_metrics,
        "test_predictions": [
            {
                "sample_id": sid,
                "group_id": row["group_id"],
                "design": {k: row["params"].get(k) for k in ("n_rows", "n_cols", "pattern", "pitch_x_mm", "pitch_y_mm")},
                "actual": float(yt),
                "predicted": float(yp),
                "std": float(sp),
                "abs_error": float(abs(yp - yt)),
                "rel_error_pct": float(abs(yp - yt) / abs(yt) * 100.0) if yt else None,
            }
            for sid, row, yt, yp, sp in zip(ids_test, test_rows, y_test, test_pred, test_std)
        ],
        "test_applicability": domain,
        "candidate_comparison": comparison,
    }
    write_json(artifact_dir / "evaluation.json", evaluation)
    store.upsert_model(
        {
            "model_id": model_id,
            "version": version,
            "target_name": target_name,
            "model_type": best_mt,
            "status": "CANDIDATE",
            "metrics_json": {"validation": val_metrics_final, "validation_selection": best_val_metrics, "test": test_metrics, "train": train_metrics},
            "validation_json": evaluation,
            "data_hash": data_hash,
            "artifact_dir": str(artifact_dir),
            "notes": notes,
        }
    )
    return {
        "model_id": model_id,
        "version": version,
        "selected_model_type": best_mt,
        "selected_alpha": None if not np.isfinite(best_alpha) else best_alpha,
        "artifact_dir": str(artifact_dir),
        "train_metrics": train_metrics,
        "validation_metrics_selection": best_val_metrics,
        "validation_metrics_after_refit": val_metrics_final,
        "test_metrics": test_metrics,
        "test_predictions": evaluation["test_predictions"],
        "candidate_comparison": comparison,
        "data_hash": data_hash,
        "status": "CANDIDATE",
    }


def acceptance_gate(metrics: dict[str, float], n_test: int, *, min_r2: float = 0.75, max_mape_pct: float = 5.0, max_rel_error_pct: float = 10.0) -> dict[str, Any]:
    checks = {
        "n_test_ge_3": n_test >= 3,
        "r2_ge_threshold": bool(np.isfinite(metrics.get("r2", np.nan)) and metrics["r2"] >= min_r2),
        "mape_le_threshold": bool(metrics.get("mape_pct", np.inf) <= max_mape_pct),
        "max_rel_error_le_threshold": bool(metrics.get("max_abs_rel_error_pct", np.inf) <= max_rel_error_pct),
    }
    return {
        "pass": all(checks.values()),
        "checks": checks,
        "thresholds": {"n_test_min": 3, "min_r2": min_r2, "max_mape_pct": max_mape_pct, "max_rel_error_pct": max_rel_error_pct},
    }


def evaluate_frozen_model(
    store: SimulationStore,
    model_id: str,
    version: str,
    *,
    split: str = "VERIFY",
    target_name: str = TARGET_NAME,
) -> dict[str, Any]:
    """Evaluate a saved frozen model on an untouched split; never refits."""
    row = store.get_model(model_id, version)
    if not row:
        raise KeyError(f"model {model_id} {version} not found")
    artifact_dir = Path(row["artifact_dir"])
    model, meta = load_predictor(artifact_dir)
    feature_names = list(meta["feature_names"])
    samples = [r for r in store.get_samples(target_name=target_name, tier="L2_FEMM_2D", solver="FEMM_CURRENT_FLOW", split=split) if r["run_status"] == "PASSED"]
    if not samples:
        raise ValueError(f"no PASSED samples in split {split}")
    X = np.array([feature_vector(r["params"], feature_names) for r in samples], dtype=float)
    y = np.array([float(r["target_value"]) for r in samples], dtype=float)
    mean, std = predict_with_std(model, X)
    if not meta.get("native_std", False):
        unc = joblib.load(artifact_dir / "uncertainty_model.joblib")
        _, std = predict_with_std(unc, X)
    else:
        _, std = predict_with_std(model, X)
    mean = np.asarray(mean, dtype=float)
    metrics = regression_metrics(y, mean)
    # Domain relative to frozen training settings: 8-D feature box AND raw parameter box.
    training_ids = set(meta["training_sample_ids"])
    train_rows = [r for r in store.get_samples(target_name=target_name, tier="L2_FEMM_2D", solver="FEMM_CURRENT_FLOW") if r["sample_id"] in training_ids]
    X_train = np.array([feature_vector(r["params"], feature_names) for r in train_rows], dtype=float)
    train_params = [r["params"] for r in train_rows]
    # Old metadata (pre-V0.1.2) has no raw_param_domain: rebuild it from training_sample_ids.
    raw_param_domain = resolve_raw_param_domain(meta, train_params)
    meta_ad = meta.get("applicability_domain") or {}
    domain = evaluate_domain(
        X_train,
        feature_names,
        X,
        train_params=train_params,
        query_params=[r["params"] for r in samples],
        raw_param_domain=raw_param_domain,
        outside_z_limit=float(meta_ad.get("outside_z_limit", 1.0)),
        raw_param_abs_tol=raw_param_tolerance_from_meta(meta),
    )
    payload = {
        "model_id": model_id,
        "version": version,
        "split": split,
        "metrics": metrics,
        "domain_coverage": float(np.mean(domain["in_domain"])) if len(domain["in_domain"]) else 0.0,
        "n_in_domain": int(sum(1 for x in domain["in_domain"] if x)),
        "n_out_of_domain": int(sum(1 for x in domain["in_domain"] if not x)),
        "all_in_domain": bool(all(domain["in_domain"])) if domain["in_domain"] else False,
        "predictions": [
            {
                "sample_id": r["sample_id"],
                "run_id": r["run_id"],
                "group_id": r["group_id"],
                "design": {k: r["params"].get(k) for k in ("n_rows", "n_cols", "pattern", "pitch_x_mm", "pitch_y_mm")},
                "actual": float(yt),
                "predicted": float(yp),
                "std": float(sp),
                "abs_error": float(abs(yp - yt)),
                "rel_error_pct": float(abs(yp - yt) / abs(yt) * 100.0) if yt else None,
            }
            for r, yt, yp, sp in zip(samples, y, mean, std)
        ],
        "applicability": domain,
        "note": "Frozen model evaluated without refitting on untouched split; research-only correction.",
    }
    write_json(artifact_dir / f"evaluation_{split.lower()}.json", payload)
    store.update_model_evaluation(model_id, version, metrics_key=split.lower(), metrics=metrics, validation_key=f"{split.lower()}_evaluation", validation=payload)
    return payload


def release_research_model(
    store: SimulationStore,
    model_id: str,
    version: str,
    *,
    reason: str,
    min_r2: float = 0.75,
    max_mape_pct: float = 5.0,
    max_rel_error_pct: float = 10.0,
    require_verify: bool = True,
    verify_split: str = "verify2",
    min_domain_coverage: float = 1.0,
) -> dict[str, Any]:
    """Promote a candidate to RELEASED_RESEARCH only after independent gates pass.

    This never marks a model as manufacturing-released or as a replacement for
    real simulation/measurement in the design release process.  If ``require_verify``
    is true, an untouched verification split (default ``verify2``) must also pass.
    Both TEST and the verification split must lie inside the model applicability
    domain (default coverage 100%); out-of-domain points are not allowed to carry
    a release decision even if their numeric error happens to be small.
    """
    model = store.get_model(model_id, version)
    if not model:
        raise KeyError(f"model {model_id} {version} not found")
    validation = model.get("validation") or {}
    test = model["metrics"].get("test", {})
    n_test = int(test.get("n", 0))
    gate = acceptance_gate(test, n_test, min_r2=min_r2, max_mape_pct=max_mape_pct, max_rel_error_pct=max_rel_error_pct)
    test_cov = float(((validation.get("test_applicability") or {}).get("in_domain") or []) and sum(1 for x in validation["test_applicability"]["in_domain"] if x) / max(1, len(validation["test_applicability"]["in_domain"])) or 0.0)
    test_domain_ok = test_cov + 1e-12 >= min_domain_coverage
    gate["test_domain_coverage"] = test_cov
    gate["test_domain_ok"] = test_domain_ok
    gate["splits"] = {"test": bool(gate["pass"] and test_domain_ok)}
    gate["min_domain_coverage"] = min_domain_coverage
    verify_eval = validation.get(f"{verify_split}_evaluation")
    if require_verify:
        if not verify_eval:
            gate["splits"][verify_split] = False
            gate["pass"] = False
            gate["verify_split"] = verify_split
            gate["verify_error"] = f"missing {verify_split}_evaluation"
        else:
            verify = verify_eval.get("metrics", {})
            vg = acceptance_gate(verify, int(verify.get("n", 0)), min_r2=min_r2, max_mape_pct=max_mape_pct, max_rel_error_pct=max_rel_error_pct)
            verify_cov = float(verify_eval.get("domain_coverage", 0.0))
            verify_domain_ok = verify_cov + 1e-12 >= min_domain_coverage
            gate["verify_split"] = verify_split
            gate["verify_domain_coverage"] = verify_cov
            gate["verify_domain_ok"] = verify_domain_ok
            gate["verify_gate"] = vg
            gate["splits"][verify_split] = bool(vg["pass"] and verify_domain_ok)
            gate["pass"] = bool(gate["splits"]["test"] and gate["splits"][verify_split])
    else:
        gate["pass"] = bool(gate["splits"]["test"])
    if not gate["pass"]:
        store.set_model_status(model_id, version, "CANDIDATE", note=f"release gate FAILED: {gate['checks']}; splits={gate['splits']}; domain(min={min_domain_coverage}) test={test_cov:.2f} verify={gate.get('verify_domain_coverage')}")
        return {"released": False, "gate": gate, "model_id": model_id, "version": version}
    # supersede other released versions for this model id
    for other in store.list_models(model_id=model_id, status="RELEASED_RESEARCH"):
        if other["version"] != version:
            store.set_model_status(model_id, other["version"], "SUPERSEDED", note=f"superseded by {version} on {datetime.now(timezone.utc).isoformat(timespec='seconds')}")
    store.set_model_status(model_id, version, "RELEASED_RESEARCH", note=f"gate passed; reason: {reason}; scope: research surrogate only, not for manufacturing release")
    return {"released": True, "gate": gate, "model_id": model_id, "version": version}


def rollback_model(store: SimulationStore, model_id: str, to_version: str, *, reason: str) -> dict[str, Any]:
    target = store.get_model(model_id, to_version)
    if not target:
        raise KeyError(f"model {model_id} {to_version} not found")
    if target["status"] not in ("SUPERSEDED", "RELEASED_RESEARCH"):
        raise ValueError(f"cannot roll back to status {target['status']}")
    current = [m for m in store.list_models(model_id=model_id, status="RELEASED_RESEARCH") if m["version"] != to_version]
    for m in current:
        store.set_model_status(model_id, m["version"], "SUPERSEDED", note=f"rolled back to {to_version}: {reason}")
    store.set_model_status(model_id, to_version, "RELEASED_RESEARCH", note=f"rollback release: {reason}")
    return {"model_id": model_id, "active_version": to_version, "superseded": [m["version"] for m in current]}
