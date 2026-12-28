"""Active-learning candidate generation and batch selection.

Acquisition is deliberately transparent and small-data friendly.  A budget is
split into high-uncertainty, low-predicted-loss and balanced lower-confidence-bound
(LCB) picks.  Candidate families that are held out in the database (any sample
assigned to TEST / VERIFY / VERIFY2 or explicitly marked held-out) are removed
before scoring.  Diversity is enforced in a standardized feature space whose
zero-variance dimensions use the same magnitude-based scale floor as
``models.applicability_domain``.  Out-of-domain and already-simulated points are
never selected; a selected point is always sent to the real solver before it
enters the training set.  Deliberate domain expansion is a separate explicit
workflow and is not implemented here.
"""

from __future__ import annotations

import math
from collections import Counter
from typing import Any, Iterable

import joblib
import numpy as np

from planarmag.core.io import sha256_obj, write_json
from planarmag.experiments.features import FEATURE_NAMES, TARGET_NAME, family_id, feature_vector, params_to_features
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

# Held-out split detection: exact names, plus prefix/substring markers for custom
# held-out split labels (e.g. "HOLDOUT_A", "CUSTOM_HOLDOUT", "TEST_V2").
DEFAULT_HELDOUT_SPLITS = ("TEST", "VERIFY", "VERIFY2")
HELDOUT_SPLIT_PREFIXES = ("TEST", "VERIFY")
HELDOUT_SPLIT_SUBSTRINGS = ("HOLD", "HELD")
HELDOUT_PARAM_FLAGS = ("held_out", "heldout", "holdout", "is_heldout", "is_holdout")

# Same magnitude-based floor as models.applicability_domain (see AGENTS.md).
SCALE_FLOOR_REL = 0.05
SCALE_FLOOR_ABS = 1e-6

POLICY_VERSION = "active_learning_policy_v2"
POLICY_DESCRIPTION = (
    "LCB split = ~1/3 max uncertainty + ~1/3 lowest predicted K + remainder balanced LCB (mean - beta*std); "
    "candidates restricted to non-held-out geometry families (dynamic group_id exclusion for TEST/VERIFY/VERIFY2 and custom held-out markers) "
    "and in-domain only; feature-space diversity uses training std with magnitude floor 0.05*max(|min|,|max|,1e-6) for zero-variance features; "
    "greedy picks prefer an unused (family, pitch_x_mm) stratum, then a family not yet used for the same reason, and enforce "
    "min_diversity_distance to already-selected points and 0.5*min_diversity_distance to training points; "
    "any remaining budget is filled by a max-min distance fallback; out-of-domain / held-out points are never selected."
)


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


def _enumerate_candidate_pool() -> list[dict[str, Any]]:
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
    return pool


def _family_names(params: dict[str, Any]) -> set[str]:
    """All family identifiers carried by a design/params dict."""
    names: set[str] = set()
    if not isinstance(params, dict):
        return names
    fam = params.get("family")
    if fam not in (None, ""):
        names.add(str(fam))
    try:
        names.add(family_id(params))
    except (KeyError, TypeError, ValueError):
        pass
    return names


def _truthy_marker(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "y", "heldout", "held_out", "holdout")
    return bool(value)


def collect_heldout_families(
    store: SimulationStore,
    *,
    heldout_splits: Iterable[str] | None = None,
    extra_heldout_families: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Dynamically collect family identifiers that must stay out of candidate pools.

    Sources:
      * every sample whose ``split`` is TEST / VERIFY / VERIFY2 (or another split
        matching the configured held-out prefixes / HOLD|HELD markers),
      * every sample carrying a truthy held-out flag in ``params`` or in an
        optional row-level held-out column (if a future schema adds one).

    For each held-out sample, the DB ``group_id``, ``params["family"]`` and the
    derived ``r{n_rows}_{pattern}`` family are recorded.  Explicit
    ``extra_heldout_families`` are always included.
    """
    split_set = {
        str(s).strip().upper()
        for s in (DEFAULT_HELDOUT_SPLITS if heldout_splits is None else heldout_splits)
        if str(s).strip()
    }
    families: set[str] = set()
    by_split: dict[str, set[str]] = {}
    n_heldout_samples = 0
    for row in store.get_samples():
        split_raw = str(row.get("split") or "UNASSIGNED").strip()
        split_upper = split_raw.upper()
        params = row.get("params") or {}
        is_heldout_split = split_upper in split_set
        if not is_heldout_split:
            if any(split_upper.startswith(p) for p in HELDOUT_SPLIT_PREFIXES):
                is_heldout_split = True
            elif any(marker in split_upper for marker in HELDOUT_SPLIT_SUBSTRINGS):
                is_heldout_split = True
        has_heldout_flag = any(_truthy_marker(params.get(k)) for k in HELDOUT_PARAM_FLAGS) or any(
            k in row and _truthy_marker(row.get(k)) for k in HELDOUT_PARAM_FLAGS
        )
        if not (is_heldout_split or has_heldout_flag):
            continue
        names = _family_names(params)
        gid = row.get("group_id")
        if gid not in (None, ""):
            names.add(str(gid))
        if not names:
            continue
        n_heldout_samples += 1
        families |= names
        key = split_raw.upper() if is_heldout_split else "PARAM_HELD_OUT_FLAG"
        by_split.setdefault(key, set()).update(names)
    extra = sorted({str(x) for x in (extra_heldout_families or []) if str(x)})
    if extra:
        families.update(extra)
        by_split.setdefault("EXPLICIT", set()).update(extra)
    return {
        "families": sorted(families),
        "heldout_splits": sorted(split_set),
        "by_split": {k: sorted(v) for k, v in sorted(by_split.items())},
        "n_heldout_samples": n_heldout_samples,
        "explicit_extra_families": extra,
    }


def filter_candidate_pool_by_heldout(
    pool: Iterable[dict[str, Any]],
    heldout_families: Iterable[str],
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Remove designs whose family/group is held out; return (kept, counts_by_family)."""
    held = {str(f) for f in heldout_families if f not in (None, "")}
    kept: list[dict[str, Any]] = []
    removed: Counter[str] = Counter()
    for d in pool:
        hits = _family_names(d) & held
        if hits:
            fam = str(d.get("family") or sorted(hits)[0])
            removed[fam] += 1
        else:
            kept.append(d)
    return kept, dict(sorted(removed.items()))


def candidate_pool(
    splits_to_exclude_test_families: bool = True,
    *,
    store: SimulationStore | None = None,
    heldout_splits: Iterable[str] | None = None,
    extra_heldout_families: Iterable[str] | None = None,
) -> list[dict[str, Any]]:
    """Enumerate feasible candidate designs, optionally excluding held-out families.

    Backwards compatible: with no ``store`` this returns the static training-family
    grid (which never enumerates the project's r3_staggered TEST family).  Passing
    ``store`` dynamically reads TEST/VERIFY/VERIFY2/custom held-out families from
    the database and removes any matching candidate designs.  Passing
    ``splits_to_exclude_test_families=False`` returns the raw enumeration and is
    reserved for audits; ``select_active_batch`` never uses that bypass.
    """
    pool = _enumerate_candidate_pool()
    if not splits_to_exclude_test_families:
        return pool
    held: set[str] = {str(x) for x in (extra_heldout_families or []) if x not in (None, "")}
    if store is not None:
        held.update(collect_heldout_families(store, heldout_splits=heldout_splits)["families"])
    if not held:
        return pool
    kept, _ = filter_candidate_pool_by_heldout(pool, held)
    return kept


def effective_feature_scale(X_train: np.ndarray | list[list[float]]) -> np.ndarray:
    """Per-feature scale with a magnitude floor identical to applicability_domain.

    A feature that was constant in training must not fall back to std=1.0; its
    effective scale is ``0.05 * max(|min|, |max|, 1e-6)`` so a material departure
    from the constant training value produces a large standardized displacement.
    """
    X = np.asarray(X_train, dtype=float)
    if X.ndim == 1:
        X = X.reshape(1, -1)
    if X.size == 0:
        return np.zeros(X.shape[1] if X.ndim == 2 else 0, dtype=float)
    std = X.std(axis=0)
    lo = X.min(axis=0)
    hi = X.max(axis=0)
    floor = SCALE_FLOOR_REL * np.maximum(np.maximum(np.abs(lo), np.abs(hi)), SCALE_FLOOR_ABS)
    return np.where(std < 1e-12, floor, std)


def standardize_features(
    X_train: np.ndarray | list[list[float]],
    X_query: np.ndarray | list[list[float]],
    *,
    scale: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return (X_query_z, X_train_z, effective_scale) using the training center/scale."""
    Xtr = np.asarray(X_train, dtype=float)
    if Xtr.ndim == 1:
        Xtr = Xtr.reshape(1, -1)
    Xq = np.asarray(X_query, dtype=float)
    if Xq.ndim == 1:
        Xq = Xq.reshape(1, -1)
    eff = effective_feature_scale(Xtr) if scale is None else np.asarray(scale, dtype=float)
    if eff.shape != (Xtr.shape[1],):
        raise ValueError("scale shape must match the number of features")
    mean = Xtr.mean(axis=0)
    return (Xq - mean) / eff, (Xtr - mean) / eff, eff


def _design_key(params: dict[str, Any]) -> tuple[Any, ...]:
    return (
        int(params["n_rows"]),
        int(params["n_cols"]),
        str(params["pattern"]),
        round(float(params["pitch_x_mm"]), 4),
        round(float(params["pitch_y_mm"]), 4),
    )


def _selection_coverage(
    pool: list[dict[str, Any]],
    eligible: list[dict[str, Any]],
    selected: list[dict[str, Any]],
) -> dict[str, Any]:
    def _fam(item: dict[str, Any]) -> str:
        design = item.get("design", item)
        return str(design.get("family", ""))

    def _px(item: dict[str, Any]) -> float:
        return round(float(item["design"]["pitch_x_mm"]), 4)

    def _py(item: dict[str, Any]) -> float:
        return round(float(item["design"]["pitch_y_mm"]), 4)

    pool_families = sorted({str(d.get("family", "")) for d in pool})
    eligible_families = sorted({_fam(r) for r in eligible})
    selected_families = [_fam(s) for s in selected]
    family_counter = Counter(selected_families)
    px_keys = [f"{_px(s):g}" for s in selected]
    py_keys = [f"{_py(s):g}" for s in selected]
    xy_keys = [f"{_px(s):g}x{_py(s):g}" for s in selected]
    region_keys = [f"{_fam(s)}|px={_px(s):g}" for s in selected]
    all_families = sorted(set(pool_families) | set(eligible_families) | set(selected_families))
    by_family = {
        fam: {
            "pool": sum(1 for d in pool if str(d.get("family", "")) == fam),
            "eligible_in_domain": sum(1 for r in eligible if _fam(r) == fam),
            "selected": int(family_counter.get(fam, 0)),
        }
        for fam in all_families
    }
    return {
        "pool_families": pool_families,
        "eligible_families": eligible_families,
        "selected_families": sorted(family_counter),
        "selected_family_count": len(family_counter),
        "by_family": by_family,
        "selected_by_family": dict(sorted(family_counter.items())),
        "selected_by_pitch_x_mm": dict(sorted(Counter(px_keys).items())),
        "selected_by_pitch_y_mm": dict(sorted(Counter(py_keys).items())),
        "selected_by_pitch_xy_mm": dict(sorted(Counter(xy_keys).items())),
        "selected_by_region": dict(sorted(Counter(region_keys).items())),
        "unique_pitch_x_count": len(set(px_keys)),
        "unique_pitch_y_count": len(set(py_keys)),
        "unique_pitch_xy_count": len(set(xy_keys)),
        "unique_region_count": len(set(region_keys)),
        "n_selected": len(selected),
    }


def select_active_batch(
    store: SimulationStore,
    model_id: str,
    version: str,
    *,
    budget: int = 6,
    beta: float = 1.0,
    min_diversity_distance: float = 0.75,
    seed: int = 42,
    heldout_splits: Iterable[str] | None = None,
    extra_heldout_families: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Select an in-domain, non-held-out, non-duplicate active-learning batch.

    ``budget`` is the maximum number of designs returned; the batch is shorter
    only when fewer in-domain, non-held-out, not-yet-simulated candidates exist.
    If no in-domain candidate exists, an explicit empty selection with
    ``status == "NO_IN_DOMAIN_CANDIDATES"`` is returned (no out-of-domain pick).
    """
    try:
        budget_int = int(budget)
    except (TypeError, ValueError) as exc:
        raise ValueError("budget must be a non-negative integer") from exc
    if budget_int != budget or budget_int < 0:
        raise ValueError("budget must be a non-negative integer")
    budget = budget_int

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
    if not train_rows:
        raise RuntimeError("no training samples available")
    X_train = np.array([feature_vector(r["params"], FEATURE_NAMES) for r in train_rows], dtype=float)
    existing_keys = {_design_key(r["params"]) for r in samples}

    # Dynamic held-out family registry from the database (TEST/VERIFY/VERIFY2 +
    # custom held-out split labels / params flags) plus explicit extras.
    heldout_info = collect_heldout_families(
        store, heldout_splits=heldout_splits, extra_heldout_families=extra_heldout_families
    )
    heldout_families = list(heldout_info["families"])
    raw_pool = _enumerate_candidate_pool()
    pool_after_heldout, removed_counts = filter_candidate_pool_by_heldout(raw_pool, heldout_families)
    excluded_heldout_count = int(sum(removed_counts.values()))
    excluded_heldout_counts = {fam: int(removed_counts.get(fam, 0)) for fam in heldout_families}
    for fam in sorted(set(removed_counts) - set(excluded_heldout_counts)):
        excluded_heldout_counts[fam] = int(removed_counts[fam])

    pool: list[dict[str, Any]] = []
    seen_keys: set[tuple[Any, ...]] = set()
    excluded_existing_count = 0
    for d in pool_after_heldout:
        key = _design_key(d)
        if key in existing_keys:
            excluded_existing_count += 1
            continue
        if key in seen_keys:
            continue
        seen_keys.add(key)
        pool.append(d)

    eff_scale_train = effective_feature_scale(X_train)
    standardization = {
        "method": "training_std_with_magnitude_floor",
        "relative_floor": SCALE_FLOOR_REL,
        "absolute_floor": SCALE_FLOOR_ABS,
        "effective_scale": {name: float(val) for name, val in zip(FEATURE_NAMES, eff_scale_train)},
        "source": "consistent with models.applicability_domain feature_scale_effective",
    }
    pool_hash = sha256_obj([d for d in pool])
    explore_quota = max(1, budget // 3) if budget >= 3 else (1 if budget >= 1 else 0)
    exploit_quota = max(1, budget // 3) if budget >= 3 else 0
    stratification = {
        "region_definition": "(family, pitch_x_mm)",
        "passes": [
            "unused (family, pitch_x_mm) region + diversity distance + acquisition score",
            "family unused for this reason + diversity distance + acquisition score",
            "any diverse candidate + acquisition score",
            "max-min distance fallback for any remaining budget",
        ],
        "diversity_distance_space": "features standardized by training std with magnitude floor for zero-variance features",
        "min_diversity_distance": float(min_diversity_distance),
        "train_distance_fraction": 0.5,
        "explore_quota": explore_quota,
        "exploit_quota": exploit_quota,
        "lcb_quota": max(0, budget - explore_quota - exploit_quota),
    }

    def build_result(
        status: str,
        *,
        eligible_rows: list[dict[str, Any]],
        selected_rows: list[dict[str, Any]],
        warning: str | None = None,
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        coverage = _selection_coverage(pool, eligible_rows, selected_rows)
        reason_counts = Counter(s["selection_reason"] for s in selected_rows)
        result: dict[str, Any] = {
            "model_id": model_id,
            "model_version": version,
            "target_name": target,
            "budget": budget,
            "beta": beta,
            "min_diversity_distance": min_diversity_distance,
            "status": status,
            "pool_size": len(pool),
            "eligible_in_domain": len(eligible_rows),
            "excluded_out_of_domain": len(pool) - len(eligible_rows),
            "excluded_heldout_families": heldout_families,
            "excluded_heldout_count": excluded_heldout_count,
            "excluded_heldout_counts": excluded_heldout_counts,
            "heldout_families_detected": heldout_families,
            "heldout_splits_checked": heldout_info["heldout_splits"],
            "excluded_existing_count": excluded_existing_count,
            "selected_count": len(selected_rows),
            "shortfall": max(0, budget - len(selected_rows)),
            "budget_truncated": len(selected_rows) < budget,
            "selection_reasons": dict(reason_counts),
            "selected": selected_rows,
            "pool_hash": pool_hash,
            "policy": POLICY_DESCRIPTION,
            "policy_version": POLICY_VERSION,
            "standardization": standardization,
            "stratification": stratification,
            "family_coverage": coverage,
            "selected_by_family": coverage["selected_by_family"],
            "selected_by_pitch_x_mm": coverage["selected_by_pitch_x_mm"],
            "selected_by_pitch_xy_mm": coverage["selected_by_pitch_xy_mm"],
        }
        if warning:
            result["warning"] = warning
        if extra:
            result.update(extra)
        return result

    if not pool:
        return build_result(
            "NO_CANDIDATES",
            eligible_rows=[],
            selected_rows=[],
            warning="No candidate designs remain after held-out family and existing-design exclusions.",
        )

    X_pool = np.array([feature_vector(d, FEATURE_NAMES) for d in pool], dtype=float)
    mean_final, _ = predict_with_std(final_model, X_pool)
    _, std_unc = predict_with_std(unc_model, X_pool)
    domain = applicability_domain(X_train, FEATURE_NAMES, X_pool, outside_z_limit=0.5)
    # Reuse the exact effective scale computed by applicability_domain so that
    # zero-variance features get the same magnitude floor in diversity distance.
    eff_scale = np.array([float(domain["feature_scale_effective"][n]) for n in FEATURE_NAMES], dtype=float)
    Xz, train_z, _ = standardize_features(X_train, X_pool, scale=eff_scale)
    standardization = {
        "method": "training_std_with_magnitude_floor",
        "relative_floor": SCALE_FLOOR_REL,
        "absolute_floor": SCALE_FLOOR_ABS,
        "effective_scale": {name: float(val) for name, val in zip(FEATURE_NAMES, eff_scale)},
        "source": "applicability_domain.feature_scale_effective (reused)",
    }

    rows: list[dict[str, Any]] = []
    for i, d in enumerate(pool):
        fam = str(d.get("family", ""))
        px = round(float(d["pitch_x_mm"]), 4)
        py = round(float(d["pitch_y_mm"]), 4)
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
                "family": fam,
                "region": {"family": fam, "pitch_x_mm": px},
                "pitch_region": f"{px:g}x{py:g}",
                "stratum": f"{fam}|px={px:g}",
                "z_vector": Xz[i],
            }
        )
    eligible = [r for r in rows if r["in_domain"]]
    if not eligible:
        return build_result(
            "NO_IN_DOMAIN_CANDIDATES",
            eligible_rows=[],
            selected_rows=[],
            warning=(
                "No candidate design is inside the applicability domain; returning an empty selection "
                "instead of selecting out-of-domain points. Use explicit domain-expansion workflow if intended."
            ),
        )

    selected: list[dict[str, Any]] = []
    selected_z: list[np.ndarray] = []
    selected_indices: set[int] = set()
    used_regions: set[tuple[str, float]] = set()
    reason_families: dict[str, set[str]] = {}
    fallback_used = False

    def dist_to_train(z: np.ndarray) -> float:
        return float(np.min(np.linalg.norm(train_z - z, axis=1)))

    def dist_to_selected(z: np.ndarray) -> float:
        if not selected_z:
            return float("inf")
        return min(float(np.linalg.norm(z - zz)) for zz in selected_z)

    def far_enough(r: dict[str, Any]) -> bool:
        dtr = dist_to_train(r["z_vector"])
        if not selected_z:
            return dtr >= min_diversity_distance
        dsel = dist_to_selected(r["z_vector"])
        return dsel >= min_diversity_distance and min(dsel, dtr) >= min_diversity_distance * 0.5

    def add_selected(r: dict[str, Any], reason: str) -> None:
        item = {k: v for k, v in r.items() if k != "z_vector"}
        item["selection_reason"] = reason
        selected.append(item)
        selected_z.append(r["z_vector"])
        selected_indices.add(int(r["pool_index"]))
        used_regions.add((r["family"], r["region"]["pitch_x_mm"]))
        reason_families.setdefault(reason, set()).add(r["family"])

    def remaining() -> list[dict[str, Any]]:
        return [r for r in eligible if int(r["pool_index"]) not in selected_indices]

    def select_reason(reason: str, quota: int, score_key: Any) -> None:
        picked = 0
        # Pass 1: never repeat a (family, pitch_x_mm) stratum while unused strata exist.
        while picked < quota and len(selected) < budget:
            cands = [
                r
                for r in remaining()
                if (r["family"], r["region"]["pitch_x_mm"]) not in used_regions and far_enough(r)
            ]
            if not cands:
                break
            add_selected(min(cands, key=score_key), reason)
            picked += 1
        # Pass 2: prefer a family not yet used for this reason.
        while picked < quota and len(selected) < budget:
            used_fams = reason_families.get(reason, set())
            cands = [r for r in remaining() if r["family"] not in used_fams and far_enough(r)]
            if not cands:
                break
            add_selected(min(cands, key=score_key), reason)
            picked += 1
        # Pass 3: any candidate satisfying the diversity-distance constraint.
        while picked < quota and len(selected) < budget:
            cands = [r for r in remaining() if far_enough(r)]
            if not cands:
                break
            add_selected(min(cands, key=score_key), reason)
            picked += 1

    # 1) Exploration: highest predictive uncertainty.
    select_reason(
        "HIGH_UNCERTAINTY",
        explore_quota,
        lambda r: (-r["uncertainty_std"], r["pool_index"]),
    )

    # 2) Exploitation: lowest predicted correction / loss proxy, in-domain only.
    select_reason(
        "LOW_PREDICTED_LOSS",
        exploit_quota,
        lambda r: (r["predicted_k"], r["pool_index"]),
    )

    # 3) Balanced LCB with diversity.
    lcb_reason = f"BALANCED_LCB_BETA_{beta}"

    def lcb(r: dict[str, Any]) -> float:
        return r["predicted_k"] - beta * r["uncertainty_std"]

    select_reason(
        lcb_reason,
        max(0, budget - len(selected)),
        lambda r: (lcb(r), r["pool_index"]),
    )

    # 4) Final safety fill: max-min distance in standardized feature space,
    # preserving the legacy reason string for downstream consumers.
    while len(selected) < budget and len(selected) < len(eligible):
        rem = remaining()
        if not rem:
            break

        def maxmin_key(r: dict[str, Any]) -> tuple[float, float, int]:
            dtr = dist_to_train(r["z_vector"])
            dsel = dist_to_selected(r["z_vector"])
            dmin = dtr if not selected_z else min(dsel, dtr)
            return (-dmin, lcb(r), r["pool_index"])

        add_selected(min(rem, key=maxmin_key), "FALLBACK_LCB_RELAXED_DIVERSITY")
        fallback_used = True

    stratification["fallback_used"] = fallback_used
    if budget == 0:
        status = "ZERO_BUDGET"
    else:
        status = "OK"
    return build_result(status, eligible_rows=eligible, selected_rows=selected)
