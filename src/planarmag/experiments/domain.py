"""Combined applicability-domain checks: 8-D feature box + raw parameter box
+ joint-feature support for degenerate geometry combinations.

``planarmag.experiments.models.applicability_domain`` only sees the 8-D feature
vector, which collapses or drops raw inputs such as ``plating_um``,
``barrel_length_mm`` and ``copper_thickness_um``.  This module keeps that
suite-independent feature check intact and adds an explicit raw-parameter
min/max domain over ``RAW_DOMAIN_PARAMS`` (``1e-9`` absolute float tolerance).
A query is in domain only when the feature check, the raw-parameter check AND
the joint-feature support check all pass.

V0.1.7 (KI-14 gate hardening): marginal per-feature / per-parameter boxes can
admit a joint combination that never occurred in training/validation.  In
particular ``staggered=1`` with ``n_rows<=1`` is geometrically degenerate (only
row 0 exists, so no odd-row lateral shift is applied and the hole layout is
identical to ``rect``), yet v003's marginal boxes admitted it as in-domain
while the model had never seen the joint feature combination.  Such queries are
now explicitly rejected with ``in_domain=False`` and
``fallback_to_real_simulation=True`` unless the joint combination was actually
observed in the training/validation rows.
"""

from __future__ import annotations

import math
from typing import Any, Iterable

import numpy as np

from planarmag.experiments.features import (
    RAW_DOMAIN_PARAMS,
    RAW_PARAM_ABS_TOL,
    normalize_raw_param_value,
    raw_param_value,
)
from planarmag.experiments.models import applicability_domain

DEGENERATE_STAGGERED_MAX_N_ROWS = 1
DEGENERATE_STAGGERED_REASON = "degenerate_staggered_joint_feature"
JOINT_SUPPORT_UNAVAILABLE_REASON = "joint_feature_support_unavailable"
JOINT_FEATURE_SUPPORT_RULE = "degenerate_staggered_n_rows_le_1_requires_joint_training_support"
DOMAIN_IN_DECISION = "IN_DOMAIN"
DOMAIN_FALLBACK_DECISION = "OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION"


def normalize_raw_param_domain(raw_domain: dict[str, Any] | None) -> dict[str, dict[str, float]]:
    """Validate/normalize ``{name: {min, max}}`` into canonical float bounds."""
    if not raw_domain:
        return {}
    if not isinstance(raw_domain, dict):
        raise ValueError("raw_param_domain must be a mapping of name -> {min, max}")
    order = [n for n in RAW_DOMAIN_PARAMS if n in raw_domain] + sorted(n for n in raw_domain if n not in RAW_DOMAIN_PARAMS)
    out: dict[str, dict[str, float]] = {}
    for name in order:
        bounds = raw_domain[name]
        if not isinstance(bounds, dict) or "min" not in bounds or "max" not in bounds:
            raise ValueError(f"raw_param_domain[{name!r}] must contain 'min' and 'max'")
        lo = normalize_raw_param_value(name, bounds["min"])
        hi = normalize_raw_param_value(name, bounds["max"])
        if lo > hi:
            raise ValueError(f"raw_param_domain[{name!r}] has min {lo!r} > max {hi!r}")
        out[name] = {"min": float(lo), "max": float(hi)}
    return out


def build_raw_param_domain(params_rows: Iterable[dict[str, Any]] | dict[str, Any]) -> dict[str, dict[str, float]]:
    """Min/max of raw parameters actually present in the training ``params``.

    Only ``RAW_DOMAIN_PARAMS`` keys present (and non-null) in at least one
    training row are recorded.  Derived fields (``n_vias``, ``family``, 8-D
    features) are ignored by construction.
    """
    rows = [params_rows] if isinstance(params_rows, dict) else [p for p in params_rows if isinstance(p, dict)]
    out: dict[str, dict[str, float]] = {}
    for name in RAW_DOMAIN_PARAMS:
        values: list[float] = []
        for params in rows:
            if name not in params or params[name] is None:
                continue
            values.append(normalize_raw_param_value(name, params[name]))
        if values:
            out[name] = {"min": float(min(values)), "max": float(max(values))}
    return out


def check_raw_param_domain(
    raw_domain: dict[str, Any] | None,
    params_list: Iterable[dict[str, Any]] | dict[str, Any],
    *,
    abs_tol: float = RAW_PARAM_ABS_TOL,
) -> dict[str, Any]:
    """Check query ``params`` against the raw parameter min/max box.

    A query is outside when a parameter is missing/unparseable or lies beyond
    ``[min - abs_tol, max + abs_tol]``.  An empty domain cannot certify any
    query and therefore marks every query outside.
    """
    domain = normalize_raw_param_domain(raw_domain)
    rows = [params_list] if isinstance(params_list, dict) else list(params_list)
    raw_in: list[bool] = []
    raw_outside: list[list[str]] = []
    raw_details: list[dict[str, dict[str, Any]]] = []
    for params in rows:
        params = params if isinstance(params, dict) else {}
        outside: list[str] = []
        details: dict[str, dict[str, Any]] = {}
        if not domain:
            outside.append("raw_param_domain_unavailable")
        for name, bounds in domain.items():
            lo, hi = bounds["min"], bounds["max"]
            try:
                value = raw_param_value(params, name)
            except (KeyError, TypeError, ValueError):
                outside.append(name)
                details[name] = {"value": None, "min": lo, "max": hi, "reason": "missing_or_invalid"}
                continue
            if value < lo - abs_tol or value > hi + abs_tol:
                outside.append(name)
                details[name] = {"value": value, "min": lo, "max": hi, "reason": "out_of_range"}
        raw_in.append(not outside)
        raw_outside.append(outside)
        raw_details.append(details)
    return {
        "raw_param_in_domain": raw_in,
        "raw_param_outside": raw_outside,
        "raw_param_domain": domain,
        "raw_param_abs_tol": float(abs_tol),
        "raw_param_details": raw_details,
    }


def _as_feature_matrix(X: Any, feature_names: list[str] | None) -> tuple[Any | None, list[str]]:
    """Coerce a feature query/training matrix to 2-D without losing row alignment."""
    if X is None:
        return None, list(feature_names or [])
    arr = np.asarray(X, dtype=float)
    if arr.ndim == 1:
        arr = arr.reshape(1, -1)
    elif arr.ndim != 2:
        arr = np.atleast_2d(arr)
    return arr, list(feature_names or [])


def _feature_value(feature_row: Any, feature_names: list[str], name: str) -> float | None:
    if feature_row is None or name not in feature_names:
        return None
    idx = feature_names.index(name)
    try:
        value = float(feature_row[idx])
    except (IndexError, TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def _joint_row_state(
    params: dict[str, Any] | None,
    feature_row: Any,
    feature_names: list[str],
) -> dict[str, Any]:
    """Extract (pattern, staggered, n_rows) from params with feature fallback."""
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
    staggered_feature = _feature_value(feature_row, feature_names, "staggered")
    if pattern is None and staggered_feature is not None:
        pattern = "staggered" if staggered_feature >= 0.5 else "rect"
    if n_rows is None:
        n_rows_feature = _feature_value(feature_row, feature_names, "n_rows")
        if n_rows_feature is not None:
            n_rows = n_rows_feature
    staggered = pattern == "staggered"
    if pattern is None and staggered_feature is not None:
        staggered = staggered_feature >= 0.5
    return {
        "pattern": pattern,
        "staggered": bool(staggered),
        "staggered_feature": staggered_feature,
        "n_rows": n_rows,
    }


def build_joint_feature_support(
    train_params: Iterable[dict[str, Any]] | dict[str, Any] | None = None,
    *,
    train_features: Any = None,
    feature_names: list[str] | None = None,
) -> dict[str, Any]:
    """Summarize which (pattern, n_rows) joint combinations training rows contain.

    ``train_params`` is the primary source (raw ``pattern``/``n_rows``); if a row
    lacks them, the 8-D training feature matrix (``staggered``, ``n_rows``) is
    used as a fallback.  The only rule enforced by ``check_joint_feature_support``
    is that a degenerate staggered query (``staggered=1`` and ``n_rows<=1``)
    requires joint support from at least one parsed training/validation row.
    """
    if train_params is None:
        params_rows: list[dict[str, Any]] = []
    elif isinstance(train_params, dict):
        params_rows = [train_params]
    else:
        params_rows = [p if isinstance(p, dict) else {} for p in train_params]
    feat_arr, names = _as_feature_matrix(train_features, feature_names)
    n_feature_rows = int(feat_arr.shape[0]) if feat_arr is not None else 0
    n_rows_total = max(len(params_rows), n_feature_rows)
    pairs: dict[tuple[str, int], int] = {}
    parsed_rows = 0
    unparsed_rows = 0
    for i in range(n_rows_total):
        params = params_rows[i] if i < len(params_rows) else {}
        frow = feat_arr[i] if feat_arr is not None and i < n_feature_rows else None
        state = _joint_row_state(params, frow, names)
        if state["pattern"] is None or state["n_rows"] is None:
            unparsed_rows += 1
            continue
        parsed_rows += 1
        key = (str(state["pattern"]), int(round(float(state["n_rows"]))))
        pairs[key] = pairs.get(key, 0) + 1
    degenerate_supported = any(
        pattern == "staggered" and n_rows <= DEGENERATE_STAGGERED_MAX_N_ROWS
        for pattern, n_rows in pairs
    )
    degenerate_count = sum(
        count
        for (pattern, n_rows), count in pairs.items()
        if pattern == "staggered" and n_rows <= DEGENERATE_STAGGERED_MAX_N_ROWS
    )
    observed = [
        {
            "pattern": pattern,
            "n_rows": n_rows,
            "n_rows_le_1": bool(n_rows <= DEGENERATE_STAGGERED_MAX_N_ROWS),
            "count": pairs[(pattern, n_rows)],
        }
        for pattern, n_rows in sorted(pairs.keys())
    ]
    return {
        "schema_version": "1.0",
        "rule": JOINT_FEATURE_SUPPORT_RULE,
        "max_n_rows_degenerate": DEGENERATE_STAGGERED_MAX_N_ROWS,
        "support_available": bool(parsed_rows > 0),
        "n_training_rows": int(n_rows_total),
        "n_parsed_rows": int(parsed_rows),
        "n_unparsed_rows": int(unparsed_rows),
        "observed_pattern_n_rows": observed,
        "degenerate_staggered_joint_supported": bool(degenerate_supported),
        "degenerate_staggered_training_row_count": int(degenerate_count),
        "source": "inferred_from_training_rows",
    }


def normalize_joint_feature_support(support: dict[str, Any] | None) -> dict[str, Any] | None:
    """Validate a stored ``joint_feature_support`` metadata block."""
    if not isinstance(support, dict) or "degenerate_staggered_joint_supported" not in support:
        return None
    out = dict(support)
    out["schema_version"] = str(out.get("schema_version", "1.0"))
    out["rule"] = str(out.get("rule", JOINT_FEATURE_SUPPORT_RULE))
    out["max_n_rows_degenerate"] = int(out.get("max_n_rows_degenerate", DEGENERATE_STAGGERED_MAX_N_ROWS))
    out["degenerate_staggered_joint_supported"] = bool(out["degenerate_staggered_joint_supported"])
    out["support_available"] = bool(out.get("support_available", True))
    out["n_training_rows"] = int(out.get("n_training_rows", 0))
    out["n_parsed_rows"] = int(out.get("n_parsed_rows", 0))
    out.setdefault("n_unparsed_rows", 0)
    if not isinstance(out.get("observed_pattern_n_rows"), list):
        out["observed_pattern_n_rows"] = []
    out["degenerate_staggered_training_row_count"] = int(
        out.get(
            "degenerate_staggered_training_row_count",
            0 if not out["degenerate_staggered_joint_supported"] else 1,
        )
    )
    out.setdefault("source", "metadata")
    return out


def resolve_joint_feature_support(
    meta: dict[str, Any] | None,
    train_params: Iterable[dict[str, Any]] | dict[str, Any] | None,
    *,
    train_features: Any = None,
    feature_names: list[str] | None = None,
) -> dict[str, Any]:
    """Use metadata ``joint_feature_support``; infer from training rows if absent.

    Backward compatible with pre-V0.1.7 metadata (e.g. v003) that has no
    ``joint_feature_support`` field: the support summary is rebuilt from the
    training ``params`` (and feature matrix fallback).
    """
    meta = meta or {}
    ad = meta.get("applicability_domain")
    stored = meta.get("joint_feature_support")
    if stored is None and isinstance(ad, dict):
        stored = ad.get("joint_feature_support")
    normalized = normalize_joint_feature_support(stored)
    if normalized is not None:
        normalized["source"] = "metadata"
        return normalized
    return build_joint_feature_support(train_params, train_features=train_features, feature_names=feature_names)


def check_joint_feature_support(
    support: dict[str, Any] | None,
    params_list: Iterable[dict[str, Any]] | dict[str, Any],
    *,
    query_features: Any = None,
    feature_names: list[str] | None = None,
    abs_tol: float = RAW_PARAM_ABS_TOL,
) -> dict[str, Any]:
    """Reject unsupported degenerate staggered joint features.

    A query is outside the joint support when ``staggered=1`` (``pattern ==
    "staggered"`` or feature ``staggered >= 0.5``) AND ``n_rows<=1`` AND the
    ``(staggered, n_rows<=1)`` combination was not observed in training/validation.
    If no support data is available at all, a degenerate staggered query is
    rejected conservatively and tagged ``joint_feature_support_unavailable``.
    """
    normalized = normalize_joint_feature_support(support)
    if normalized is None:
        normalized = {
            "schema_version": "1.0",
            "rule": JOINT_FEATURE_SUPPORT_RULE,
            "max_n_rows_degenerate": DEGENERATE_STAGGERED_MAX_N_ROWS,
            "support_available": False,
            "n_training_rows": 0,
            "n_parsed_rows": 0,
            "n_unparsed_rows": 0,
            "observed_pattern_n_rows": [],
            "degenerate_staggered_joint_supported": False,
            "degenerate_staggered_training_row_count": 0,
            "source": "unavailable",
        }
    if isinstance(params_list, dict):
        rows = [params_list]
    else:
        rows = [p if isinstance(p, dict) else {} for p in params_list]
    feat_arr, names = _as_feature_matrix(query_features, feature_names)
    supported = bool(normalized.get("degenerate_staggered_joint_supported", False))
    support_available = bool(normalized.get("support_available", supported))
    max_rows = float(normalized.get("max_n_rows_degenerate", DEGENERATE_STAGGERED_MAX_N_ROWS))
    joint_in: list[bool] = []
    outside: list[list[str]] = []
    details: list[dict[str, Any]] = []
    warnings_per_query: list[list[str]] = []
    for i, params in enumerate(rows):
        frow = feat_arr[i] if feat_arr is not None and i < feat_arr.shape[0] else None
        state = _joint_row_state(params, frow, names)
        n_rows = state["n_rows"]
        is_degenerate = bool(state["staggered"]) and n_rows is not None and float(n_rows) <= max_rows + abs_tol
        reasons: list[str] = []
        det: dict[str, Any] = {}
        warns: list[str] = []
        if is_degenerate and not (support_available and supported):
            if not support_available:
                reasons.append(JOINT_SUPPORT_UNAVAILABLE_REASON)
            reasons.append(DEGENERATE_STAGGERED_REASON)
            det[DEGENERATE_STAGGERED_REASON] = {
                "pattern": state["pattern"] or "staggered",
                "staggered": 1.0,
                "n_rows": float(n_rows),
                "rule": JOINT_FEATURE_SUPPORT_RULE,
                "max_n_rows_degenerate": max_rows,
                "joint_supported_in_training": False,
                "support_available": support_available,
                "reason_codes": list(reasons),
                "note": (
                    "staggered=1 with n_rows<=1 is geometrically degenerate (only row 0 exists, "
                    "so no odd-row shift is applied and the hole layout equals rect), and this "
                    "joint feature was not observed in training/validation; marginal feature/raw "
                    "boxes must not admit it. Fall back to real simulation."
                ),
            }
            warns.append(
                f"query[{i}]: joint_feature_outside={reasons} -> out of domain, "
                "fallback_to_real_simulation=True (unsupported degenerate staggered joint feature)"
            )
        joint_in.append(not reasons)
        outside.append(reasons)
        details.append(det)
        warnings_per_query.append(warns)
    return {
        "joint_feature_in_domain": joint_in,
        "joint_feature_outside": outside,
        "joint_feature_details": details,
        "joint_feature_warnings": warnings_per_query,
        "joint_feature_support": normalized,
        "joint_feature_rule": JOINT_FEATURE_SUPPORT_RULE,
        "joint_feature_decision_rule": (
            "joint_feature_in_domain=False when pattern='staggered' (or feature staggered>=0.5) AND "
            "n_rows<=max_n_rows_degenerate AND the joint combination was not observed in training/validation"
        ),
    }


def combine_domains(
    feature_domain: dict[str, Any],
    raw_check: dict[str, Any],
    joint_check: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Merge the 8-D feature domain, raw-parameter box and joint-feature support.

    All old ``applicability_domain`` keys are preserved.  ``in_domain`` becomes
    the conjunction of feature, raw-parameter and joint-feature membership; the
    feature-only result is kept as ``feature_in_domain``, the raw result as
    ``raw_param_in_domain`` / ``raw_param_outside`` / ``raw_param_domain``, and
    the joint check as ``joint_feature_in_domain`` / ``joint_feature_outside`` /
    ``joint_feature_details`` / ``joint_feature_support`` / ``joint_feature_rule``.
    Explicit fallback fields (``decisions``, ``fallback_to_real_simulation``,
    ``any_fallback_to_real_simulation``, ``warnings``) let upper layers route
    rejected queries to real simulation instead of silently using a surrogate.
    """
    feature_in = [bool(x) for x in feature_domain["in_domain"]]
    raw_in = [bool(x) for x in raw_check["raw_param_in_domain"]]
    if len(feature_in) != len(raw_in):
        raise ValueError("feature and raw-parameter domain checks have different query counts")
    if joint_check is None:
        joint_in = [True] * len(feature_in)
        joint_outside = [[] for _ in feature_in]
        joint_details = [{} for _ in feature_in]
        joint_warnings = [[] for _ in feature_in]
        joint_support: dict[str, Any] = {
            "schema_version": "1.0",
            "rule": JOINT_FEATURE_SUPPORT_RULE,
            "max_n_rows_degenerate": DEGENERATE_STAGGERED_MAX_N_ROWS,
            "support_available": False,
            "n_training_rows": 0,
            "n_parsed_rows": 0,
            "n_unparsed_rows": 0,
            "observed_pattern_n_rows": [],
            "degenerate_staggered_joint_supported": False,
            "degenerate_staggered_training_row_count": 0,
            "source": "not_checked",
            "note": "combine_domains called without a joint-feature check; use evaluate_domain for the full gate",
        }
        joint_rule = JOINT_FEATURE_SUPPORT_RULE
    else:
        joint_in = [bool(x) for x in joint_check["joint_feature_in_domain"]]
        if len(joint_in) != len(feature_in):
            raise ValueError("joint, feature and raw-parameter domain checks have different query counts")
        joint_outside = [list(x) for x in joint_check.get("joint_feature_outside", [[] for _ in joint_in])]
        joint_details = [dict(x) for x in joint_check.get("joint_feature_details", [{} for _ in joint_in])]
        joint_warnings = [list(x) for x in joint_check.get("joint_feature_warnings", [[] for _ in joint_in])]
        joint_support = dict(joint_check.get("joint_feature_support") or {})
        joint_rule = str(joint_check.get("joint_feature_rule", JOINT_FEATURE_SUPPORT_RULE))
    combined = dict(feature_domain)
    combined["feature_in_domain"] = feature_in
    combined["raw_param_in_domain"] = raw_in
    combined["raw_param_outside"] = [list(x) for x in raw_check["raw_param_outside"]]
    combined["raw_param_domain"] = raw_check["raw_param_domain"]
    combined["raw_param_abs_tol"] = raw_check.get("raw_param_abs_tol", RAW_PARAM_ABS_TOL)
    if "raw_param_details" in raw_check:
        combined["raw_param_details"] = raw_check["raw_param_details"]
    combined["joint_feature_in_domain"] = joint_in
    combined["joint_feature_outside"] = joint_outside
    combined["joint_feature_details"] = joint_details
    combined["joint_feature_warnings"] = joint_warnings
    combined["joint_feature_support"] = joint_support
    combined["joint_feature_rule"] = joint_rule
    combined["in_domain"] = [bool(f and r and j) for f, r, j in zip(feature_in, raw_in, joint_in)]
    combined["decisions"] = [
        DOMAIN_IN_DECISION if in_d else DOMAIN_FALLBACK_DECISION for in_d in combined["in_domain"]
    ]
    combined["fallback_to_real_simulation"] = [not in_d for in_d in combined["in_domain"]]
    combined["any_fallback_to_real_simulation"] = any(combined["fallback_to_real_simulation"])
    combined_warnings: list[str] = []
    for i, (j_in, j_out, j_warn) in enumerate(zip(joint_in, joint_outside, joint_warnings)):
        if not j_in:
            if j_warn:
                combined_warnings.extend(j_warn)
            else:
                combined_warnings.append(
                    f"query[{i}]: joint_feature_outside={j_out} -> out of domain, fallback_to_real_simulation=True"
                )
    combined["warnings"] = combined_warnings
    return combined


def resolve_raw_param_domain(
    meta: dict[str, Any] | None,
    train_params: Iterable[dict[str, Any]] | dict[str, Any],
) -> dict[str, dict[str, float]]:
    """Use metadata ``raw_param_domain``; recompute from training rows if absent.

    Keeps backward compatibility with pre-V0.1.2 model metadata that only stored
    ``training_sample_ids`` and the 8-D feature domain.
    """
    meta = meta or {}
    ad = meta.get("applicability_domain")
    stored = meta.get("raw_param_domain")
    if not stored and isinstance(ad, dict):
        stored = ad.get("raw_param_domain")
    if stored:
        return normalize_raw_param_domain(stored)
    return build_raw_param_domain(train_params)


def raw_param_tolerance_from_meta(meta: dict[str, Any] | None) -> float:
    meta = meta or {}
    ad = meta.get("applicability_domain")
    value = meta.get("raw_param_abs_tol")
    if value is None and isinstance(ad, dict):
        value = ad.get("raw_param_abs_tol")
    return float(RAW_PARAM_ABS_TOL if value is None else value)


def evaluate_domain(
    X_train: Any,
    feature_names: list[str],
    X_query: Any,
    *,
    query_params: Iterable[dict[str, Any]] | dict[str, Any],
    train_params: Iterable[dict[str, Any]] | dict[str, Any] | None = None,
    raw_param_domain: dict[str, Any] | None = None,
    outside_z_limit: float = 1.0,
    raw_param_abs_tol: float = RAW_PARAM_ABS_TOL,
    joint_feature_support: dict[str, Any] | None = None,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Full applicability check: feature domain AND raw parameter domain AND joint support.

    ``joint_feature_support`` may be supplied explicitly (e.g. from stored model
    metadata).  If omitted, ``meta`` (if given) is consulted first via
    ``resolve_joint_feature_support``; otherwise the support summary is inferred
    from ``train_params`` (falling back to ``X_train`` features), which keeps old
    metadata without any new field working unchanged.
    """
    feature_domain = applicability_domain(X_train, feature_names, X_query, outside_z_limit=outside_z_limit)
    raw_domain = (
        normalize_raw_param_domain(raw_param_domain)
        if raw_param_domain
        else build_raw_param_domain(train_params if train_params is not None else [])
    )
    raw_check = check_raw_param_domain(raw_domain, query_params, abs_tol=raw_param_abs_tol)
    if joint_feature_support is not None:
        support = normalize_joint_feature_support(joint_feature_support)
        if support is None:
            support = resolve_joint_feature_support(
                meta, train_params, train_features=X_train, feature_names=feature_names
            )
    elif meta is not None:
        support = resolve_joint_feature_support(
            meta, train_params, train_features=X_train, feature_names=feature_names
        )
    else:
        support = build_joint_feature_support(
            train_params, train_features=X_train, feature_names=feature_names
        )
    joint_check = check_joint_feature_support(
        support,
        query_params,
        query_features=X_query,
        feature_names=feature_names,
    )
    return combine_domains(feature_domain, raw_check, joint_check=joint_check)
