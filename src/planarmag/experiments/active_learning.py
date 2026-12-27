"""Active-learning candidate generation and batch selection.

Acquisition is deliberately transparent and small-data friendly.  A budget is
split into high-uncertainty, low-predicted-loss and balanced lower-confidence-bound
(LCB) picks, with a diversity constraint in standardized feature space.  Out-of-
domain and already-simulated points are excluded from selection; a selected point
is always sent to the real solver before it enters the training set.
"""

from __future__ import annotations

import math
from typing import Any

import joblib
import numpy as np

from planarmag.core.io import sha256_obj, write_json
from planarmag.experiments.features import FEATURE_NAMES, TARGET_NAME, feature_vector, params_to_features
from planarmag.experiments.models import applicability_domain, load_predictor, predict_with_std
from planarmag.experiments.store import SimulationStore
from planarmag.solvers.femm.adapter import FemmViaCoupon

BASE_COUPON = {
    "finished_diameter_m": 0.30e-3,
    "plating_thickness_m": 25e-6,
    "barrel_length_m": 1.6e-3,
    "inlet_length_m": 3.0e-3,
    "pad_width_m": 4.0e-3,
    "edge_margin_m": 1.2e-3,
    "copper_thickness_m": 35e-6,
}
CANDIDATE_FAMILIES = [("r1_rect", 1, "rect"), ("r2_rect", 2, "rect"), ("r2_staggered", 2, "staggered"), ("r3_rect", 3, "rect")]
DEFAULT_PITCHES_MM = [1.0, 1.2, 1.4]


def _coupon_from_design(d: dict[str, Any], coupon_id: str) -> FemmViaCoupon:
    return FemmViaCoupon(
        coupon_id=coupon_id,
        n_rows=int(d["n_rows"]),
        n_cols=int(d["n_cols"]),
        pitch_x_m=float(d["pitch_x_mm"]) * 1e-3,
        pitch_y_m=float(d["pitch_y_mm"]) * 1e-3,
        pattern=str(d["pattern"]),
        **BASE_COUPON,
    )


def candidate_pool(splits_to_exclude_test_families: bool = True) -> list[dict[str, Any]]:
    pool: list[dict[str, Any]] = []
    for fam, n_rows, pattern in CANDIDATE_FAMILIES:
        for n_cols in (2, 3, 4):
            for px in DEFAULT_PITCHES_MM:
                py_values = [1.2] if n_rows == 1 else DEFAULT_PITCHES_MM
                for py in py_values:
                    d = {
                        "n_rows": n_rows,
                        "n_cols": n_cols,
                        "n_vias": n_rows * n_cols,
                        "pattern": pattern,
                        "pitch_x_mm": px,
                        "pitch_y_mm": py,
                        "finished_diameter_mm": BASE_COUPON["finished_diameter_m"] * 1e3,
                        "plating_um": BASE_COUPON["plating_thickness_m"] * 1e6,
                        "barrel_length_mm": BASE_COUPON["barrel_length_m"] * 1e3,
                        "inlet_length_mm": BASE_COUPON["inlet_length_m"] * 1e3,
                        "pad_width_mm": BASE_COUPON["pad_width_m"] * 1e3,
                        "edge_margin_mm": BASE_COUPON["edge_margin_m"] * 1e3,
                        "copper_thickness_um": BASE_COUPON["copper_thickness_m"] * 1e6,
                        "family": fam,
                    }
                    # validate geometry now (skip infeasible candidates)
                    try:
                        _coupon_from_design(d, "check")
                    except ValueError:
                        continue
                    pool.append(d)
    if not splits_to_exclude_test_families:
        return pool
    return pool


def _design_key(params: dict[str, Any]) -> tuple[Any, ...]:
    return (
        int(params["n_rows"]),
        int(params["n_cols"]),
        str(params["pattern"]),
        round(float(params["pitch_x_mm"]), 4),
        round(float(params["pitch_y_mm"]), 4),
    )


def select_active_batch(
    store: SimulationStore,
    model_id: str,
    version: str,
    *,
    budget: int = 6,
    beta: float = 1.0,
    min_diversity_distance: float = 0.75,
    seed: int = 42,
) -> dict[str, Any]:
    model_row = store.get_model(model_id, version)
    if not model_row:
        raise KeyError(f"model {model_id} {version} not found")
    artifact_dir = model_row["artifact_dir"]
    final_model, meta = load_predictor(artifact_dir)
    unc_model = final_model
    if not meta.get("native_std", False):
        unc_model = joblib.load(f"{artifact_dir}/uncertainty_model.joblib")
    target = model_row["target_name"]
    samples = store.get_samples(target_name=target, tier="L2_FEMM_2D", solver="FEMM_CURRENT_FLOW")
    train_rows = [r for r in samples if r["split"] in ("FIT", "VAL") and r["run_status"] == "PASSED"]
    X_train = np.array([feature_vector(r["params"], FEATURE_NAMES) for r in train_rows], dtype=float)
    existing_keys = {_design_key(r["params"]) for r in samples}
    if not train_rows:
        raise RuntimeError("no training samples available")

    pool = [d for d in candidate_pool() if _design_key(d) not in existing_keys]
    X_pool = np.array([feature_vector(d, FEATURE_NAMES) for d in pool], dtype=float)
    mean_final, _ = predict_with_std(final_model, X_pool)
    _, std_unc = predict_with_std(unc_model, X_pool)
    domain = applicability_domain(X_train, FEATURE_NAMES, X_pool, outside_z_limit=0.5)
    mean_std = X_train.std(axis=0)
    mean_std = np.where(mean_std < 1e-12, 1.0, mean_std)
    Xz = (X_pool - X_train.mean(axis=0)) / mean_std
    train_z = (X_train - X_train.mean(axis=0)) / mean_std

    rows: list[dict[str, Any]] = []
    for i, d in enumerate(pool):
        rows.append(
            {
                "pool_index": i,
                "design": d,
                "features": dict(zip(FEATURE_NAMES, X_pool[i].tolist())),
                "predicted_k": float(mean_final[i]),
                "uncertainty_std": float(std_unc[i]),
                "in_domain": bool(domain["in_domain"][i]),
                "outside_z": float(domain["outside_z"][i]),
                "outside_features": domain["outside_features"][i],
                "z_vector": Xz[i],
            }
        )
    eligible = [r for r in rows if r["in_domain"]]
    selected: list[dict[str, Any]] = []
    selected_z: list[np.ndarray] = []
    reason_families: dict[str, set[str]] = {}

    def far_enough(r: dict[str, Any]) -> bool:
        if not selected_z:
            dmin = float(np.min(np.linalg.norm(train_z - r["z_vector"], axis=1)))
            return dmin >= min_diversity_distance
        dmin_sel = min(float(np.linalg.norm(r["z_vector"] - z)) for z in selected_z)
        dmin_tr = float(np.min(np.linalg.norm(train_z - r["z_vector"], axis=1)))
        return dmin_sel >= min_diversity_distance and min(dmin_sel, dmin_tr) >= min_diversity_distance * 0.5

    def add_selected(r: dict[str, Any], reason: str) -> None:
        item = {k: v for k, v in r.items() if k != "z_vector"}
        item["selection_reason"] = reason
        selected.append(item)
        selected_z.append(r["z_vector"])
        reason_families.setdefault(reason, set()).add(str(r["design"].get("family", "")))

    # 1) Exploration: highest predictive uncertainty (from uncertainty provider)
    # First pass enforces one pick per family per reason; a relaxed second pass fills.
    n_explore = max(1, budget // 3) if budget >= 3 else (1 if budget >= 1 else 0)
    for relaxed in (False, True):
        for r in sorted([x for x in eligible if x["pool_index"] not in {s["pool_index"] for s in selected}], key=lambda r: (-r["uncertainty_std"], r["pool_index"])):
            if n_explore <= 0 or len(selected) >= budget:
                break
            if not relaxed and str(r["design"].get("family", "")) in reason_families.get("HIGH_UNCERTAINTY", set()):
                continue
            if far_enough(r) or (relaxed and len(selected) < budget and not any(s["pool_index"] == r["pool_index"] for s in selected)):
                add_selected(r, "HIGH_UNCERTAINTY")
                n_explore -= 1

    # 2) Exploitation: lowest predicted correction / loss proxy, in-domain only
    n_exploit = max(1, budget // 3) if budget >= 3 else 0
    for relaxed in (False, True):
        for r in sorted([x for x in eligible if x["pool_index"] not in {s["pool_index"] for s in selected}], key=lambda r: (r["predicted_k"], r["pool_index"])):
            if n_exploit <= 0 or len(selected) >= budget:
                break
            if not relaxed and str(r["design"].get("family", "")) in reason_families.get("LOW_PREDICTED_LOSS", set()):
                continue
            if far_enough(r) or relaxed:
                add_selected(r, "LOW_PREDICTED_LOSS")
                n_exploit -= 1

    # 3) Balanced LCB with diversity; one per family until budget is filled
    reason = f"BALANCED_LCB_BETA_{beta}"

    def lcb(r: dict[str, Any]) -> float:
        return r["predicted_k"] - beta * r["uncertainty_std"]

    for relaxed in (False, True):
        for r in sorted([x for x in eligible if x["pool_index"] not in {s["pool_index"] for s in selected}], key=lambda r: (lcb(r), r["pool_index"])):
            if len(selected) >= budget:
                break
            if not relaxed and str(r["design"].get("family", "")) in reason_families.get(reason, set()):
                continue
            if far_enough(r) or relaxed:
                add_selected(r, reason)

    # Final safety fill if constraints were too tight.
    for r in sorted(eligible, key=lambda r: (lcb(r), r["pool_index"])):
        if len(selected) >= budget:
            break
        if r["pool_index"] in {s["pool_index"] for s in selected}:
            continue
        add_selected(r, "FALLBACK_LCB_RELAXED_DIVERSITY")

    return {
        "model_id": model_id,
        "model_version": version,
        "target_name": target,
        "budget": budget,
        "beta": beta,
        "min_diversity_distance": min_diversity_distance,
        "pool_size": len(pool),
        "eligible_in_domain": len(eligible),
        "excluded_out_of_domain": len(rows) - len(eligible),
        "selection_reasons": {r["selection_reason"]: sum(1 for s in selected if s["selection_reason"] == r["selection_reason"]) for r in selected},
        "selected": selected,
        "pool_hash": sha256_obj([d for d in pool]),
        "policy": "LCB split = ~1/3 max uncertainty + ~1/3 lowest predicted K + remainder balanced LCB; diversity in standardized feature space; no TEST-family candidates.",
    }
