"""V0.1.8 isolated v004 research-candidate helpers (KI-14 degenerate joint feature).

Pure functions only: no FEMM calls, no SQLite writes, no filesystem side effects.
They support ``scripts/run_v004_candidate_v018.py`` and its read-only tests.

Design idea
-----------
``r1_staggered`` (``n_rows == 1``) is a physically degenerate label: only row 0
exists, so the odd-row lateral shift is never applied and the 2-D hole layout is
identical to the ``r1_rect`` twin with the same geometry.  The frozen v003
feature vector still used a raw ``staggered`` indicator, so a model trained
without any ``n_rows == 1`` staggered row extrapolated a staggered uplift onto
the degenerate layout (KI-14: +4.44% / +4.73% in V0.1.6).

The candidate feature transform replaces raw ``staggered`` with
``staggered_effective = staggered * I(n_rows >= 2)``.  In this transformed
space a degenerate ``r1_staggered`` query has exactly the same feature vector as
its ``r1_rect`` twin.  The candidate joint-support rule correspondingly treats
the degenerate staggered joint combination as covered when the training rows
contain ``n_rows <= 1`` effective-rect support (``R1_RECT`` rows) instead of
requiring the unsupported joint label.  This is a research-candidate rule; the
production ``experiments/domain.py`` gate is intentionally NOT modified here.
"""

from __future__ import annotations

from typing import Any, Iterable

import numpy as np

from planarmag.experiments.domain import (
    DEGENERATE_STAGGERED_MAX_N_ROWS,
    DOMAIN_FALLBACK_DECISION,
    DOMAIN_IN_DECISION,
    build_raw_param_domain,
    check_raw_param_domain,
    combine_domains,
    normalize_raw_param_domain,
)
from planarmag.experiments.features import (
    FEATURE_NAMES,
    family_id,
    normalize_raw_param_value,
    physical_design_hash,
    raw_param_value,
)
from planarmag.experiments.models import applicability_domain, regression_metrics

MODEL_ID = "via-coupon-kgeom-dc"
CANDIDATE_VERSION = "v004-candidate"
CANDIDATE_STATUS = "CANDIDATE_RESEARCH_ONLY"
CANDIDATE_FEATURE_TRANSFORM = (
    "replace raw 'staggered' with 'staggered_effective' = staggered * I(n_rows >= 2); "
    "for n_rows == 1 staggered is a geometric no-op and maps to the rect twin feature vector"
)
V004_FEATURE_NAMES = [
    "inv_sqrt_n",
    "log_n",
    "staggered_effective",
    "n_rows",
    "d_over_px",
    "d_over_py",
    "px_over_py",
    "inlet_over_width",
]
CANDIDATE_JOINT_FEATURE_RULE = (
    "degenerate_staggered_n_rows_le_1_equivalent_to_rect_requires_effective_n_rows_le_1_support"
)
CANDIDATE_JOINT_REJECT_REASON = "degenerate_staggered_unsupported_effective_rect_twin"
CANDIDATE_JOINT_RULE_DESCRIPTION = (
    "a query with pattern='staggered' and n_rows<=1 is treated as the physically identical rect "
    "layout in the effective feature space; it is in joint-support when training rows contain "
    "n_rows<=1 support with staggered_effective=0 (rect), otherwise it is rejected with fallback"
)


def _pattern_and_rows(params: dict[str, Any]) -> tuple[str | None, float | None]:
    pattern: str | None = None
    n_rows: float | None = None
    if isinstance(params, dict):
        raw_pattern = params.get("pattern")
        if raw_pattern is not None:
            text = str(raw_pattern).strip().lower()
            pattern = text or None
        if params.get("n_rows") is not None:
            try:
                n_rows = float(normalize_raw_param_value("n_rows", params["n_rows"]))
            except (TypeError, ValueError):
                n_rows = None
    return pattern, n_rows


def staggered_effective(params: dict[str, Any]) -> float:
    """Physics-informed effective staggering indicator.

    Only rows ``r >= 1`` are shifted by ``px/2`` in ``FemmViaCoupon.positions_m``;
    with ``n_rows == 1`` there is no odd row and ``staggered`` is a no-op.
    """
    pattern, n_rows = _pattern_and_rows(params)
    if pattern not in ("rect", "staggered"):
        raise ValueError(f"pattern must be 'rect' or 'staggered', got {params.get('pattern')!r}")
    if n_rows is None:
        raise ValueError("missing/invalid n_rows")
    return 1.0 if (pattern == "staggered" and n_rows >= 2.0) else 0.0


def v004_feature_dict(params: dict[str, Any]) -> dict[str, float]:
    """Candidate feature dictionary (keys == ``V004_FEATURE_NAMES``)."""
    from planarmag.experiments.features import params_to_features

    base = params_to_features(params)
    out: dict[str, float] = {}
    for name in V004_FEATURE_NAMES:
        if name == "staggered_effective":
            out[name] = staggered_effective(params)
        else:
            out[name] = float(base[name])
    return out


def v004_feature_vector(params: dict[str, Any], names: list[str] | None = None) -> list[float]:
    feats = v004_feature_dict(params)
    selected = list(V004_FEATURE_NAMES if names is None else names)
    return [float(feats[name]) for name in selected]


def build_effective_joint_support(train_params: Iterable[dict[str, Any]] | dict[str, Any] | None = None) -> dict[str, Any]:
    """Summarize candidate joint support in the effective-staggering feature space.

    The candidate does not require literal ``(staggered, n_rows<=1)`` training
    rows because that label is physically identical to ``(rect, n_rows<=1)``.
    It requires actual ``n_rows<=1`` effective-rect support (``R1_RECT`` rows).
    """
    if train_params is None:
        rows: list[dict[str, Any]] = []
    elif isinstance(train_params, dict):
        rows = [train_params]
    else:
        rows = [p if isinstance(p, dict) else {} for p in train_params]
    pattern_counts: dict[tuple[str, int], int] = {}
    effective_counts: dict[tuple[int, int], int] = {}
    parsed = 0
    unparsed = 0
    literal_degenerate_staggered = 0
    for params in rows:
        pattern, n_rows = _pattern_and_rows(params)
        if pattern not in ("rect", "staggered") or n_rows is None:
            unparsed += 1
            continue
        parsed += 1
        nr = int(round(n_rows))
        pattern_counts[(pattern, nr)] = pattern_counts.get((pattern, nr), 0) + 1
        eff = 1 if (pattern == "staggered" and nr >= 2) else 0
        effective_counts[(eff, nr)] = effective_counts.get((eff, nr), 0) + 1
        if pattern == "staggered" and nr <= DEGENERATE_STAGGERED_MAX_N_ROWS:
            literal_degenerate_staggered += 1
    effective_le1_support = sum(
        count for (eff, nr), count in effective_counts.items() if eff == 0 and nr <= DEGENERATE_STAGGERED_MAX_N_ROWS
    )
    return {
        "schema_version": "1.0",
        "rule": CANDIDATE_JOINT_FEATURE_RULE,
        "max_n_rows_degenerate": DEGENERATE_STAGGERED_MAX_N_ROWS,
        "support_available": bool(parsed > 0),
        "n_training_rows": int(len(rows)),
        "n_parsed_rows": int(parsed),
        "n_unparsed_rows": int(unparsed),
        "observed_pattern_n_rows": [
            {"pattern": pat, "n_rows": nr, "count": pattern_counts[(pat, nr)]}
            for pat, nr in sorted(pattern_counts)
        ],
        "observed_effective_staggered_n_rows": [
            {"staggered_effective": eff, "n_rows": nr, "count": effective_counts[(eff, nr)]}
            for eff, nr in sorted(effective_counts)
        ],
        "effective_n_rows_le_1_supported": bool(effective_le1_support > 0),
        "effective_n_rows_le_1_support_count": int(effective_le1_support),
        "degenerate_staggered_training_row_count": int(literal_degenerate_staggered),
        "degenerate_staggered_resolved_by_rect_twin": bool(effective_le1_support > 0),
        "source": "inferred_from_effective_training_rows",
        "note": (
            "Literal (staggered, n_rows<=1) training rows are not required by this candidate "
            "rule because the layout equals rect; training rows with n_rows<=1 and "
            "staggered_effective=0 provide the effective support. V0.1.7 production gate "
            "in experiments/domain.py is unchanged and still rejects unsupported literal "
            "degenerate staggered joint features."
        ),
    }


def _normalize_effective_support(support: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(support, dict) or "effective_n_rows_le_1_supported" not in support:
        return {
            "schema_version": "1.0",
            "rule": CANDIDATE_JOINT_FEATURE_RULE,
            "max_n_rows_degenerate": DEGENERATE_STAGGERED_MAX_N_ROWS,
            "support_available": False,
            "n_training_rows": 0,
            "n_parsed_rows": 0,
            "n_unparsed_rows": 0,
            "observed_pattern_n_rows": [],
            "observed_effective_staggered_n_rows": [],
            "effective_n_rows_le_1_supported": False,
            "effective_n_rows_le_1_support_count": 0,
            "degenerate_staggered_training_row_count": 0,
            "degenerate_staggered_resolved_by_rect_twin": False,
            "source": "unavailable",
        }
    out = dict(support)
    out["schema_version"] = str(out.get("schema_version", "1.0"))
    out["rule"] = str(out.get("rule", CANDIDATE_JOINT_FEATURE_RULE))
    out["max_n_rows_degenerate"] = int(out.get("max_n_rows_degenerate", DEGENERATE_STAGGERED_MAX_N_ROWS))
    out["support_available"] = bool(out.get("support_available", False))
    out["effective_n_rows_le_1_supported"] = bool(out.get("effective_n_rows_le_1_supported", False))
    out["effective_n_rows_le_1_support_count"] = int(out.get("effective_n_rows_le_1_support_count", 0))
    out["degenerate_staggered_training_row_count"] = int(out.get("degenerate_staggered_training_row_count", 0))
    out["degenerate_staggered_resolved_by_rect_twin"] = bool(
        out.get("degenerate_staggered_resolved_by_rect_twin", out["effective_n_rows_le_1_supported"])
    )
    return out


def check_candidate_joint_support(
    support: dict[str, Any] | None,
    params_list: Iterable[dict[str, Any]] | dict[str, Any],
) -> dict[str, Any]:
    """Candidate joint-feature check; output schema matches domain.check_joint_feature_support."""
    normalized = _normalize_effective_support(support)
    if isinstance(params_list, dict):
        rows = [params_list]
    else:
        rows = [p if isinstance(p, dict) else {} for p in params_list]
    supported = bool(normalized.get("support_available", False) and normalized.get("effective_n_rows_le_1_supported", False))
    max_rows = float(normalized.get("max_n_rows_degenerate", DEGENERATE_STAGGERED_MAX_N_ROWS))
    joint_in: list[bool] = []
    outside: list[list[str]] = []
    details: list[dict[str, Any]] = []
    warnings: list[list[str]] = []
    for i, params in enumerate(rows):
        pattern, n_rows = _pattern_and_rows(params)
        is_degen_staggered = bool(pattern == "staggered" and n_rows is not None and float(n_rows) <= max_rows + 1e-9)
        reasons: list[str] = []
        det: dict[str, Any] = {}
        warns: list[str] = []
        if is_degen_staggered:
            det["degenerate_staggered_effective_equivalent_to_rect"] = True
            det["staggered_effective"] = 0.0
            det["effective_twin_pattern"] = "rect"
            det["effective_n_rows_le_1_supported"] = bool(normalized.get("effective_n_rows_le_1_supported", False))
            det["effective_n_rows_le_1_support_count"] = int(normalized.get("effective_n_rows_le_1_support_count", 0))
            if not supported:
                reasons.append(CANDIDATE_JOINT_REJECT_REASON)
                det["rule"] = CANDIDATE_JOINT_FEATURE_RULE
                warns.append(
                    f"query[{i}]: degenerate staggered has no effective n_rows<=1 rect-twin support in "
                    "training; fallback_to_real_simulation=True"
                )
        joint_in.append(not reasons)
        outside.append(reasons)
        details.append(det)
        warnings.append(warns)
    return {
        "joint_feature_in_domain": joint_in,
        "joint_feature_outside": outside,
        "joint_feature_details": details,
        "joint_feature_warnings": warnings,
        "joint_feature_support": normalized,
        "joint_feature_rule": CANDIDATE_JOINT_FEATURE_RULE,
        "joint_feature_decision_rule": CANDIDATE_JOINT_RULE_DESCRIPTION,
    }


def evaluate_candidate_domain(
    X_train: Any,
    feature_names: list[str],
    X_query: Any,
    *,
    train_params: Iterable[dict[str, Any]] | dict[str, Any],
    query_params: Iterable[dict[str, Any]] | dict[str, Any],
    raw_param_domain: dict[str, Any] | None = None,
    outside_z_limit: float = 1.0,
    raw_param_abs_tol: float = 1e-9,
    joint_support: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Candidate applicability domain: effective-feature box AND raw box AND effective joint support."""
    feature_domain = applicability_domain(X_train, feature_names, X_query, outside_z_limit=outside_z_limit)
    raw_domain = (
        normalize_raw_param_domain(raw_param_domain)
        if raw_param_domain
        else build_raw_param_domain(train_params)
    )
    raw_check = check_raw_param_domain(raw_domain, query_params, abs_tol=raw_param_abs_tol)
    support = _normalize_effective_support(
        joint_support if joint_support is not None else build_effective_joint_support(train_params)
    )
    joint_check = check_candidate_joint_support(support, query_params)
    combined = combine_domains(feature_domain, raw_check, joint_check=joint_check)
    return combined


def _safe_design_hash(params: dict[str, Any]) -> str | None:
    required = ("n_rows", "n_cols", "pattern", "pitch_x_mm", "pitch_y_mm")
    if not all(k in params for k in required):
        return None
    try:
        return physical_design_hash(params)
    except Exception:
        return None


def assert_group_disjoint(splits: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    """Raise ValueError when sample ids, geometry families or physical designs leak across splits.

    Each row must provide ``sample_id`` and ``params`` (the stored design dict).
    """
    ids_by: dict[str, set[str]] = {}
    families_by: dict[str, set[str]] = {}
    hashes_by: dict[str, dict[str, str]] = {}
    duplicate_within: dict[str, list[str]] = {}
    for split, rows in splits.items():
        ids: set[str] = set()
        families: set[str] = set()
        hashes: dict[str, str] = {}
        dup: list[str] = []
        for row in rows:
            sid = str(row["sample_id"])
            params = row["params"]
            ids.add(sid)
            families.add(str(row.get("group_id") or family_id(params)))
            h = _safe_design_hash(params)
            if h is not None:
                if h in hashes:
                    dup.append(sid)
                hashes[h] = sid
        ids_by[split] = ids
        families_by[split] = families
        hashes_by[split] = hashes
        duplicate_within[split] = dup
    names = list(splits)
    for i, a in enumerate(names):
        for b in names[i + 1 :]:
            id_overlap = sorted(ids_by[a] & ids_by[b])
            if id_overlap:
                raise ValueError(f"sample id leakage between {a} and {b}: {id_overlap}")
            fam_overlap = sorted(families_by[a] & families_by[b])
            if fam_overlap:
                raise ValueError(f"geometry family leakage between {a} and {b}: {fam_overlap}")
            hash_overlap = sorted(set(hashes_by[a]) & set(hashes_by[b]))
            if hash_overlap:
                raise ValueError(
                    f"physical design leakage between {a} and {b}: {hash_overlap} "
                    f"({[hashes_by[a][h] for h in hash_overlap]} vs {[hashes_by[b][h] for h in hash_overlap]})"
                )
    dup_any = {k: v for k, v in duplicate_within.items() if v}
    if dup_any:
        raise ValueError(f"duplicate physical design inside split: {dup_any}")
    return {
        "pairwise_disjoint": True,
        "families_by_split": {k: sorted(v) for k, v in families_by.items()},
        "n_by_split": {k: len(v) for k, v in ids_by.items()},
        "physical_designs_unique_within_split": True,
    }


def metrics_by_group(records: list[dict[str, Any]], *, group_key: str = "family", target_key: str = "actual", pred_key: str = "predicted") -> dict[str, Any]:
    """Compute regression metrics per group from prediction records."""
    groups: dict[str, list[tuple[float, float]]] = {}
    for rec in records:
        if rec.get(target_key) is None or rec.get(pred_key) is None:
            continue
        g = str(rec.get(group_key, "unknown"))
        groups.setdefault(g, []).append((float(rec[target_key]), float(rec[pred_key])))
    out: dict[str, Any] = {}
    for g in sorted(groups):
        pairs = groups[g]
        y_true = np.array([p[0] for p in pairs], dtype=float)
        y_pred = np.array([p[1] for p in pairs], dtype=float)
        m = regression_metrics(y_true, y_pred)
        out[g] = {k: (int(v) if k == "n" else float(v)) for k, v in m.items()}
    return out


def research_point_verdict(
    in_domain: bool,
    femm_verified: bool,
    rel_error: float | None,
    *,
    tol: float = 0.02,
) -> str:
    """Point verdict identical in spirit to the V0.1.6/V0.1.7 checks."""
    if not femm_verified:
        return "FEMM_FAILED"
    if not in_domain:
        return "OOD_REJECTED"
    if rel_error is not None and rel_error <= tol:
        return "IN_DOMAIN_PASS"
    return "IN_DOMAIN_LARGE_DEVIATION"


def evaluate_candidate_gate(
    *,
    femm_all_verified: bool,
    n_new_points: int,
    integrity_ok: bool,
    cleanup_ok: bool,
    no_leakage: bool,
    val_n: int,
    val_domain_coverage: float,
    val_metrics: dict[str, Any] | None,
    test_n: int,
    test_domain_coverage: float,
    test_metrics: dict[str, Any] | None,
    ood_control_n: int,
    ood_control_coverage: float,
    thresholds: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Pre-registered research-candidate gate (never a production release gate)."""
    th = {
        "ki14_val_max_rel_error_pct": 2.0,
        "ki14_val_mape_pct": 2.0,
        "test_max_rel_error_pct": 2.0,
        "test_mape_pct": 1.0,
        "domain_coverage_required": 1.0,
        "ood_control_coverage_required": 0.0,
    }
    if thresholds:
        th.update({k: float(v) for k, v in thresholds.items()})
    val_m = val_metrics or {}
    test_m = test_metrics or {}

    def _finite_le(value: Any, bound: float) -> bool:
        try:
            x = float(value)
        except (TypeError, ValueError):
            return False
        return bool(np.isfinite(x) and x <= bound)

    checks = {
        "femm_all_new_points_verified": bool(femm_all_verified and n_new_points > 0),
        "integrity_main_db_and_v003_unchanged": bool(integrity_ok),
        "cleanup_no_temp_residue": bool(cleanup_ok),
        "group_split_no_leakage": bool(no_leakage),
        "val_r1_staggered_n_ge_4": bool(val_n >= 4),
        "val_r1_staggered_coverage_eq_1": bool(val_domain_coverage + 1e-12 >= th["domain_coverage_required"]),
        "val_r1_staggered_max_rel_error_le_tol": _finite_le(val_m.get("max_abs_rel_error_pct"), th["ki14_val_max_rel_error_pct"]),
        "val_r1_staggered_mape_le_tol": _finite_le(val_m.get("mape_pct"), th["ki14_val_mape_pct"]),
        "test_r3_staggered_n_ge_4": bool(test_n >= 4),
        "test_r3_staggered_coverage_eq_1": bool(test_domain_coverage + 1e-12 >= th["domain_coverage_required"]),
        "test_r3_staggered_max_rel_error_le_tol": _finite_le(test_m.get("max_abs_rel_error_pct"), th["test_max_rel_error_pct"]),
        "test_r3_staggered_mape_le_tol": _finite_le(test_m.get("mape_pct"), th["test_mape_pct"]),
        "ood_control_n_ge_1": bool(ood_control_n >= 1),
        "ood_control_rejected_coverage_zero": bool(abs(float(ood_control_coverage) - th["ood_control_coverage_required"]) <= 1e-12),
    }
    return {
        "pass": bool(all(checks.values())),
        "checks": checks,
        "thresholds": th,
        "scope": (
            "Pre-registered research-candidate gate only; passing it never writes the main DB, "
            "never promotes v004-candidate, never changes frozen v003 and never releases hardware."
        ),
    }


def resolve_candidate_status(gate_pass: bool) -> str:
    """Only two honest top-level outcomes exist for this isolated experiment."""
    return CANDIDATE_STATUS if gate_pass else "FAILED"
