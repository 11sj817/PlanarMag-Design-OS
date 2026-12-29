"""Combined applicability-domain checks: 8-D feature box + raw parameter box
+ general joint-feature support.

``planarmag.experiments.models.applicability_domain`` only sees the 8-D feature
vector, which collapses or drops raw inputs such as ``plating_um``,
``barrel_length_mm`` and ``copper_thickness_um``.  This module keeps that
suite-independent feature check intact and adds an explicit raw-parameter
min/max domain over ``RAW_DOMAIN_PARAMS`` (``1e-9`` absolute float tolerance).
A query is in domain only when the feature check, the raw-parameter check AND
the joint-feature support check all pass.

V0.1.7 (KI-14 gate hardening) added a single special-case rule: reject the
unobserved degenerate combination ``staggered=1`` with ``n_rows<=1`` because
n_rows=1 has only row 0 and the odd-row lateral shift is a no-op (the hole
layout equals ``rect``), while v003's marginal boxes admitted it as in-domain.

V0.1.8 generalizes that rejection into a transparent joint-feature support
framework extracted from the training/validation rows:

1. **Discrete pattern support** (``unobserved_discrete_pattern``): a query
   ``pattern`` must have been observed in at least one parsed training row.
2. **Degenerate interaction support** (``degenerate_staggered_joint_feature``,
   legacy v017 reason code and detail payload): an interaction-sensitive
   pattern in its degenerate/inactive n_rows regime (``staggered`` with
   ``n_rows<=1``) requires an exact observed joint cell from that regime;
   heuristically prolonging the active regime (``staggered, n_rows>=2``) into
   ``n_rows<=1`` is forbidden because the geometric interaction switches off.
3. **Active interaction regime support** (``unobserved_interaction_regime``):
   for an interaction-sensitive pattern, a non-degenerate query
   (``staggered`` with ``n_rows>max_n_rows_degenerate``) requires at least one
   observed training cell in that active regime.  The regime is structurally
   continuous inside itself, so an unobserved cell such as
   ``(staggered, n_rows=3)`` is accepted when ``(staggered, n_rows=2)`` was
   observed, while marginal feature/raw boxes still bound its numeric ranges.
4. **Optional exact discrete cell support**
   (``unobserved_pattern_n_rows_combination``): the configurable constraint
   ``require_exact_pattern_n_rows=True`` additionally requires the exact
   ``(pattern, n_rows)`` cell to be observed.  It is off by default because it
   is stricter than the v003 release gate (which never observed
   ``(staggered, 3)`` in training yet evaluated the r3_staggered TEST/VERIFY2
   splits at 100% domain coverage).
5. **Unavailable support** (``joint_feature_support_unavailable``): when no
   support summary can be established, degenerate interaction queries are
   rejected conservatively; non-degenerate queries are not rejected by this
   layer (the feature/raw boxes still apply), preserving legacy behavior.

Old metadata without ``joint_feature_support`` (e.g. v003) is resolved by
inferring support from the ``training_sample_ids`` rows (raw params primary,
8-D training features fallback).  Configurable constraints are carried in the
support block and can be overridden through the ``constraints`` /
``joint_support_constraints`` arguments.  All v017 result keys, reason codes
and the P1/P2 rejection payload are preserved.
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

# --- Legacy V0.1.7 constants (preserved verbatim for metadata/artifact compatibility) ---
DEGENERATE_STAGGERED_MAX_N_ROWS = 1
DEGENERATE_STAGGERED_REASON = "degenerate_staggered_joint_feature"
JOINT_SUPPORT_UNAVAILABLE_REASON = "joint_feature_support_unavailable"
LEGACY_DEGENERATE_STAGGERED_RULE = "degenerate_staggered_n_rows_le_1_requires_joint_training_support"

# --- V0.1.8 generalized joint-feature support framework ---
JOINT_FEATURE_SUPPORT_RULE = "joint_feature_support_general_discrete_plus_interaction_v018"
JOINT_FEATURE_SUPPORT_SCHEMA_VERSION = "2.0"
UNOBSERVED_PATTERN_REASON = "unobserved_discrete_pattern"
UNOBSERVED_INTERACTION_REGIME_REASON = "unobserved_interaction_regime"
UNOBSERVED_PATTERN_N_ROWS_REASON = "unobserved_pattern_n_rows_combination"
JOINT_FEATURE_REASON_CODES = (
    DEGENERATE_STAGGERED_REASON,
    UNOBSERVED_PATTERN_REASON,
    UNOBSERVED_INTERACTION_REGIME_REASON,
    UNOBSERVED_PATTERN_N_ROWS_REASON,
    JOINT_SUPPORT_UNAVAILABLE_REASON,
)

# Patterns whose geometric effect switches off in a degenerate n_rows regime.
# ``staggered`` shifts odd rows laterally by px/2; with n_rows<=1 only row 0
# exists, the shift is zero and the hole layout equals ``rect``.
INTERACTION_PATTERNS: dict[str, dict[str, Any]] = {
    "staggered": {
        "inactive_max_n_rows": DEGENERATE_STAGGERED_MAX_N_ROWS,
        "effect": (
            "odd-row lateral shift px/2 is only applied for rows >= 1; with n_rows<=1 only "
            "row 0 exists, so the shift is a no-op and the hole layout equals rect"
        ),
    },
}

DEFAULT_JOINT_SUPPORT_CONSTRAINTS: dict[str, Any] = {
    "require_observed_pattern": True,
    "require_active_interaction_regime": True,
    "require_exact_pattern_n_rows": False,
    "max_n_rows_degenerate_staggered": DEGENERATE_STAGGERED_MAX_N_ROWS,
}
ACTIVE_JOINT_SUPPORT_RULES = [
    "discrete_pattern_support",
    "degenerate_interaction_exact_cell_support",
    "interaction_active_regime_support",
    "optional_exact_pattern_n_rows_support",
]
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


def normalize_joint_support_constraints(
    constraints: dict[str, Any] | None = None,
    *,
    base: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Merge configurable joint-support constraints over defaults and ``base``.

    Recognized keys:
      * ``require_observed_pattern`` (bool, default True): reject query patterns
        absent from training/validation rows.
      * ``require_active_interaction_regime`` (bool, default True): reject an
        interaction-sensitive pattern (e.g. ``staggered``) queried in its active
        regime when only the degenerate/inactive regime was observed.
      * ``require_exact_pattern_n_rows`` (bool, default False): opt-in strict
        rule requiring the exact ``(pattern, n_rows)`` cell to be observed.
      * ``max_n_rows_degenerate_staggered`` (int/float, default 1; legacy alias
        ``max_n_rows_degenerate``): upper n_rows bound of the degenerate
        staggered regime.
    Unknown keys are ignored so stored metadata stays forward-compatible.
    """
    out = dict(DEFAULT_JOINT_SUPPORT_CONSTRAINTS)
    for source in (base, constraints):
        if not isinstance(source, dict):
            continue
        if "require_observed_pattern" in source:
            out["require_observed_pattern"] = bool(source["require_observed_pattern"])
        if "require_active_interaction_regime" in source:
            out["require_active_interaction_regime"] = bool(source["require_active_interaction_regime"])
        if "require_exact_pattern_n_rows" in source:
            out["require_exact_pattern_n_rows"] = bool(source["require_exact_pattern_n_rows"])
        raw_max = source.get("max_n_rows_degenerate_staggered", source.get("max_n_rows_degenerate"))
        if raw_max is not None:
            value = float(raw_max)
            if not math.isfinite(value):
                raise ValueError("max_n_rows_degenerate_staggered must be finite")
            out["max_n_rows_degenerate_staggered"] = int(round(value))
    return out


def _derive_pattern_support(
    observed_cells: dict[tuple[str, int], int],
    max_n_rows_degenerate: float,
) -> tuple[list[str], dict[str, dict[str, Any]]]:
    """Build per-pattern discrete/regime summaries from observed (pattern, n_rows) counts."""
    patterns = sorted({pattern for pattern, _ in observed_cells})
    out: dict[str, dict[str, Any]] = {}
    for pattern in patterns:
        nrs = sorted(n_rows for (pat, n_rows) in observed_cells if pat == pattern)
        count = int(sum(int(observed_cells[(pattern, n_rows)]) for n_rows in nrs))
        interaction_sensitive = pattern in INTERACTION_PATTERNS
        out[pattern] = {
            "count": count,
            "observed_n_rows": nrs,
            "interaction_sensitive": bool(interaction_sensitive),
            "active_region_n_rows": (
                [n_rows for n_rows in nrs if n_rows > max_n_rows_degenerate] if interaction_sensitive else list(nrs)
            ),
            "inactive_region_n_rows": (
                [n_rows for n_rows in nrs if n_rows <= max_n_rows_degenerate] if interaction_sensitive else []
            ),
        }
    return patterns, out


def build_joint_feature_support(
    train_params: Iterable[dict[str, Any]] | dict[str, Any] | None = None,
    *,
    train_features: Any = None,
    feature_names: list[str] | None = None,
    constraints: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Extract discrete/structured joint support from training or validation rows.

    ``train_params`` is the primary source (raw ``pattern``/``n_rows``); if a row
    lacks them, the 8-D training feature matrix (``staggered``, ``n_rows``) is
    used as a fallback.  The summary records the observed ``(pattern, n_rows)``
    cells, per-pattern support/regime summaries, the degenerate staggered cell
    support flag (kept for V0.1.7 metadata compatibility) and the effective
    constraint configuration consumed by :func:`check_joint_feature_support`.
    """
    cfg = normalize_joint_support_constraints(constraints)
    max_rows = float(cfg["max_n_rows_degenerate_staggered"])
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
        pattern == "staggered" and n_rows <= max_rows
        for pattern, n_rows in pairs
    )
    degenerate_count = sum(
        count
        for (pattern, n_rows), count in pairs.items()
        if pattern == "staggered" and n_rows <= max_rows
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
    observed_patterns, pattern_support = _derive_pattern_support(pairs, max_rows)
    return {
        "schema_version": JOINT_FEATURE_SUPPORT_SCHEMA_VERSION,
        "rule": JOINT_FEATURE_SUPPORT_RULE,
        "max_n_rows_degenerate": int(round(max_rows)),
        "support_available": bool(parsed_rows > 0),
        "discrete_support_available": bool(parsed_rows > 0),
        "n_training_rows": int(n_rows_total),
        "n_parsed_rows": int(parsed_rows),
        "n_unparsed_rows": int(unparsed_rows),
        "observed_pattern_n_rows": observed,
        "observed_patterns": observed_patterns,
        "pattern_support": pattern_support,
        "degenerate_staggered_joint_supported": bool(degenerate_supported),
        "degenerate_staggered_training_row_count": int(degenerate_count),
        "constraints": cfg,
        "active_rules": list(ACTIVE_JOINT_SUPPORT_RULES),
        "source": "inferred_from_training_rows",
    }


def normalize_joint_feature_support(support: dict[str, Any] | None) -> dict[str, Any] | None:
    """Validate/normalize a stored ``joint_feature_support`` metadata block.

    Accepts legacy V0.1.7 blocks (schema 1.0, only ``degenerate_staggered_joint_supported``
    plus optional observed cells) and new schema 2.0 blocks.
    """
    if not isinstance(support, dict) or "degenerate_staggered_joint_supported" not in support:
        return None
    out = dict(support)
    out["schema_version"] = str(out.get("schema_version", "1.0"))
    out["rule"] = str(out.get("rule", JOINT_FEATURE_SUPPORT_RULE))
    raw_top_max = out.get("max_n_rows_degenerate", DEGENERATE_STAGGERED_MAX_N_ROWS)
    out["max_n_rows_degenerate"] = int(round(float(raw_top_max)))
    out["degenerate_staggered_joint_supported"] = bool(out["degenerate_staggered_joint_supported"])
    out["support_available"] = bool(out.get("support_available", True))
    out["n_training_rows"] = int(out.get("n_training_rows", 0))
    out["n_parsed_rows"] = int(out.get("n_parsed_rows", 0))
    out["n_unparsed_rows"] = int(out.get("n_unparsed_rows", 0))

    # Constraints: prefer stored constraints; legacy blocks inherit top-level max_n_rows_degenerate.
    stored_constraints = out.get("constraints") if isinstance(out.get("constraints"), dict) else None
    cfg = normalize_joint_support_constraints(stored_constraints)
    if stored_constraints is None or not (
        "max_n_rows_degenerate_staggered" in stored_constraints or "max_n_rows_degenerate" in stored_constraints
    ):
        cfg["max_n_rows_degenerate_staggered"] = int(out["max_n_rows_degenerate"])
    out["constraints"] = cfg

    clean_observed: list[dict[str, Any]] = []
    raw_observed = out.get("observed_pattern_n_rows")
    if isinstance(raw_observed, list):
        for row in raw_observed:
            if not isinstance(row, dict) or "pattern" not in row or "n_rows" not in row:
                continue
            try:
                pattern = str(row["pattern"]).strip().lower()
                n_rows = int(round(float(row["n_rows"])))
                count = int(row.get("count", 1))
            except (TypeError, ValueError):
                continue
            entry = dict(row)
            entry["pattern"] = pattern
            entry["n_rows"] = n_rows
            entry["n_rows_le_1"] = bool(n_rows <= DEGENERATE_STAGGERED_MAX_N_ROWS)
            entry["count"] = count
            clean_observed.append(entry)
    out["observed_pattern_n_rows"] = clean_observed

    cells: dict[tuple[str, int], int] = {}
    for row in clean_observed:
        key = (str(row["pattern"]), int(row["n_rows"]))
        cells[key] = max(cells.get(key, 0), int(row["count"]))
    derived_patterns, derived_pattern_support = _derive_pattern_support(
        cells, float(cfg["max_n_rows_degenerate_staggered"])
    )

    raw_patterns = out.get("observed_patterns")
    if isinstance(raw_patterns, list):
        patterns = sorted({str(p).strip().lower() for p in raw_patterns if str(p).strip()} | set(derived_patterns))
    else:
        patterns = derived_patterns
    out["observed_patterns"] = patterns

    raw_pattern_support = out.get("pattern_support")
    if isinstance(raw_pattern_support, dict) and raw_pattern_support:
        pattern_support: dict[str, Any] = {}
        for pattern in patterns:
            entry = raw_pattern_support.get(pattern)
            if isinstance(entry, dict):
                filled = dict(entry)
                if "observed_n_rows" not in filled or "active_region_n_rows" not in filled:
                    fallback = derived_pattern_support.get(pattern, {})
                    for key in ("count", "observed_n_rows", "interaction_sensitive", "active_region_n_rows", "inactive_region_n_rows"):
                        filled.setdefault(key, fallback.get(key))
                pattern_support[pattern] = filled
            elif pattern in derived_pattern_support:
                pattern_support[pattern] = derived_pattern_support[pattern]
        out["pattern_support"] = pattern_support
    else:
        out["pattern_support"] = derived_pattern_support
        for pattern in patterns:
            if pattern not in out["pattern_support"]:
                out["pattern_support"][pattern] = {
                    "count": 0,
                    "observed_n_rows": [],
                    "interaction_sensitive": bool(pattern in INTERACTION_PATTERNS),
                    "active_region_n_rows": [],
                    "inactive_region_n_rows": [],
                }

    out["discrete_support_available"] = bool(
        out.get(
            "discrete_support_available",
            bool(out["support_available"] and (clean_observed or patterns)),
        )
    )
    out["degenerate_staggered_training_row_count"] = int(
        out.get(
            "degenerate_staggered_training_row_count",
            0 if not out["degenerate_staggered_joint_supported"] else 1,
        )
    )
    out["active_rules"] = list(out.get("active_rules") or ACTIVE_JOINT_SUPPORT_RULES)
    out.setdefault("source", "metadata")
    return out


def resolve_joint_feature_support(
    meta: dict[str, Any] | None,
    train_params: Iterable[dict[str, Any]] | dict[str, Any] | None,
    *,
    train_features: Any = None,
    feature_names: list[str] | None = None,
    constraints: dict[str, Any] | None = None,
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
        if constraints is not None:
            cfg = normalize_joint_support_constraints(constraints, base=normalized.get("constraints"))
            normalized["constraints"] = cfg
            normalized["max_n_rows_degenerate"] = int(cfg["max_n_rows_degenerate_staggered"])
        return normalized
    return build_joint_feature_support(
        train_params,
        train_features=train_features,
        feature_names=feature_names,
        constraints=constraints,
    )


JOINT_FEATURE_DECISION_RULE = (
    "joint_feature_in_domain=False when a query violates any active joint-feature support rule: "
    "(1) degenerate_interaction_exact_cell_support: pattern='staggered' (or feature staggered>=0.5) "
    "with n_rows<=max_n_rows_degenerate and no observed training/validation staggered cell in that "
    "degenerate regime (legacy reason degenerate_staggered_joint_feature); "
    "(2) discrete_pattern_support: query pattern absent from training/validation observed patterns "
    "(unobserved_discrete_pattern); "
    "(3) interaction_active_regime_support: interaction-sensitive pattern queried with "
    "n_rows>max_n_rows_degenerate while no observed training/validation cell of that pattern exists in "
    "the active regime (unobserved_interaction_regime); "
    "(4) optional_exact_pattern_n_rows_support: constraints.require_exact_pattern_n_rows=True and the "
    "exact (pattern, n_rows) cell was not observed (unobserved_pattern_n_rows_combination); "
    "or (5) joint feature support unavailable for a degenerate interaction query "
    "(joint_feature_support_unavailable). Marginal feature/raw boxes alone never certify these "
    "rejected joint combinations; rejected queries must fall back to real simulation."
)


def _unavailable_support_template() -> dict[str, Any]:
    cfg = normalize_joint_support_constraints()
    return {
        "schema_version": JOINT_FEATURE_SUPPORT_SCHEMA_VERSION,
        "rule": JOINT_FEATURE_SUPPORT_RULE,
        "max_n_rows_degenerate": DEGENERATE_STAGGERED_MAX_N_ROWS,
        "support_available": False,
        "discrete_support_available": False,
        "n_training_rows": 0,
        "n_parsed_rows": 0,
        "n_unparsed_rows": 0,
        "observed_pattern_n_rows": [],
        "observed_patterns": [],
        "pattern_support": {},
        "degenerate_staggered_joint_supported": False,
        "degenerate_staggered_training_row_count": 0,
        "constraints": cfg,
        "active_rules": list(ACTIVE_JOINT_SUPPORT_RULES),
        "source": "unavailable",
    }


def check_joint_feature_support(
    support: dict[str, Any] | None,
    params_list: Iterable[dict[str, Any]] | dict[str, Any],
    *,
    query_features: Any = None,
    feature_names: list[str] | None = None,
    abs_tol: float = RAW_PARAM_ABS_TOL,
    constraints: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Reject joint feature combinations that are not supported by training/validation rows.

    The default configuration enforces the V0.1.7 degenerate-staggered rule
    (with its exact legacy detail/warning payload), generic discrete pattern
    support, and active interaction-regime support.  ``constraints`` may
    override configuration per call (e.g. ``require_exact_pattern_n_rows=True``
    for strict exact-cell support).
    """
    normalized = normalize_joint_feature_support(support)
    if normalized is None:
        normalized = _unavailable_support_template()
    if constraints is not None:
        cfg = normalize_joint_support_constraints(constraints, base=normalized.get("constraints"))
        normalized = dict(normalized)
        normalized["constraints"] = cfg
        normalized["max_n_rows_degenerate"] = int(cfg["max_n_rows_degenerate_staggered"])
    cfg = normalize_joint_support_constraints(normalized.get("constraints"))
    normalized = dict(normalized)
    normalized["constraints"] = cfg
    normalized["max_n_rows_degenerate"] = int(cfg["max_n_rows_degenerate_staggered"])

    if isinstance(params_list, dict):
        rows = [params_list]
    else:
        rows = [p if isinstance(p, dict) else {} for p in params_list]
    feat_arr, names = _as_feature_matrix(query_features, feature_names)
    supported = bool(normalized.get("degenerate_staggered_joint_supported", False))
    support_available = bool(normalized.get("support_available", supported))
    discrete_available = bool(normalized.get("discrete_support_available", False))
    max_rows = float(cfg["max_n_rows_degenerate_staggered"])
    require_pattern = bool(cfg["require_observed_pattern"])
    require_active = bool(cfg["require_active_interaction_regime"])
    require_exact = bool(cfg["require_exact_pattern_n_rows"])
    observed_patterns = {str(p).strip().lower() for p in (normalized.get("observed_patterns") or [])}
    observed_cells: dict[tuple[str, int], int] = {}
    for row in normalized.get("observed_pattern_n_rows") or []:
        if not isinstance(row, dict):
            continue
        try:
            key = (str(row["pattern"]).strip().lower(), int(round(float(row["n_rows"]))))
        except (KeyError, TypeError, ValueError):
            continue
        observed_cells[key] = max(observed_cells.get(key, 0), int(row.get("count", 1)))
    cells_by_pattern: dict[str, list[int]] = {}
    for (pat, nr) in observed_cells:
        cells_by_pattern.setdefault(pat, []).append(nr)
    for pat in cells_by_pattern:
        cells_by_pattern[pat] = sorted(cells_by_pattern[pat])
    pattern_support = normalized.get("pattern_support") if isinstance(normalized.get("pattern_support"), dict) else {}

    joint_in: list[bool] = []
    outside: list[list[str]] = []
    details: list[dict[str, Any]] = []
    warnings_per_query: list[list[str]] = []
    for i, params in enumerate(rows):
        frow = feat_arr[i] if feat_arr is not None and i < feat_arr.shape[0] else None
        state = _joint_row_state(params, frow, names)
        pattern = state["pattern"]
        n_rows = state["n_rows"]
        is_staggered = bool(state["staggered"])
        is_degenerate = is_staggered and n_rows is not None and float(n_rows) <= max_rows + abs_tol
        reasons: list[str] = []
        det: dict[str, Any] = {}
        warns: list[str] = []
        generic_warning = False
        if is_degenerate and not (support_available and supported):
            # V0.1.7 legacy payload: exact reason order, detail dict and warning text must stay stable.
            if not support_available:
                reasons.append(JOINT_SUPPORT_UNAVAILABLE_REASON)
            reasons.append(DEGENERATE_STAGGERED_REASON)
            det[DEGENERATE_STAGGERED_REASON] = {
                "pattern": state["pattern"] or "staggered",
                "staggered": 1.0,
                "n_rows": float(n_rows),
                "rule": LEGACY_DEGENERATE_STAGGERED_RULE,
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
        elif support_available and discrete_available and pattern is not None and n_rows is not None:
            pat = str(pattern).strip().lower()
            nr_float = float(n_rows)
            nr_int = int(round(nr_float))
            exact = (pat, nr_int) in observed_cells
            nrs = cells_by_pattern.get(pat, [])
            if require_pattern and pat not in observed_patterns:
                reasons.append(UNOBSERVED_PATTERN_REASON)
                det[UNOBSERVED_PATTERN_REASON] = {
                    "pattern": pat,
                    "n_rows": nr_float,
                    "observed_patterns": sorted(observed_patterns),
                    "rule": JOINT_FEATURE_SUPPORT_RULE,
                    "constraint": "require_observed_pattern",
                    "joint_supported_in_training": False,
                    "support_available": True,
                    "reason_codes": [UNOBSERVED_PATTERN_REASON],
                    "note": (
                        "query pattern is a discrete joint category that was not observed in "
                        "training/validation rows; marginal feature/raw boxes must not certify it. "
                        "Fall back to real simulation."
                    ),
                }
                generic_warning = True
            elif not exact:
                if require_exact:
                    reasons.append(UNOBSERVED_PATTERN_N_ROWS_REASON)
                    det[UNOBSERVED_PATTERN_N_ROWS_REASON] = {
                        "pattern": pat,
                        "n_rows": nr_float,
                        "observed_n_rows": nrs,
                        "rule": JOINT_FEATURE_SUPPORT_RULE,
                        "constraint": "require_exact_pattern_n_rows",
                        "joint_supported_in_training": False,
                        "support_available": True,
                        "reason_codes": [UNOBSERVED_PATTERN_N_ROWS_REASON],
                        "note": (
                            "the exact (pattern, n_rows) discrete cell was not observed in "
                            "training/validation and the optional strict exact-cell constraint "
                            "require_exact_pattern_n_rows=True is enabled. Fall back to real simulation."
                        ),
                    }
                    generic_warning = True
                elif pat in INTERACTION_PATTERNS and require_active and nr_float > max_rows + abs_tol:
                    active_rows = [nr for nr in nrs if nr > max_rows + abs_tol]
                    if not active_rows:
                        reasons.append(UNOBSERVED_INTERACTION_REGIME_REASON)
                        det[UNOBSERVED_INTERACTION_REGIME_REASON] = {
                            "pattern": pat,
                            "n_rows": nr_float,
                            "max_n_rows_degenerate": max_rows,
                            "observed_n_rows": nrs,
                            "rule": JOINT_FEATURE_SUPPORT_RULE,
                            "constraint": "require_active_interaction_regime",
                            "joint_supported_in_training": False,
                            "support_available": True,
                            "reason_codes": [UNOBSERVED_INTERACTION_REGIME_REASON],
                            "note": (
                                f"pattern {pat!r} is interaction-sensitive for n_rows>{int(max_rows)}, "
                                f"but training/validation only observed its inactive/degenerate regime "
                                f"n_rows<={int(max_rows)} (observed n_rows={nrs}); the active interaction "
                                "regime has no joint support. Fall back to real simulation."
                            ),
                        }
                        generic_warning = True
                # Non-interaction patterns (e.g. rect) and observed active interaction
                # regimes are covered by pattern-level discrete support; marginal boxes
                # still bound their n_rows range.
        if reasons:
            if generic_warning:
                warns.append(
                    f"query[{i}]: joint_feature_outside={reasons} -> out of domain, "
                    "fallback_to_real_simulation=True (unsupported joint feature combination)"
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
        "joint_feature_decision_rule": JOINT_FEATURE_DECISION_RULE,
        "joint_feature_active_rules": list(ACTIVE_JOINT_SUPPORT_RULES),
        "joint_feature_constraints": dict(cfg),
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
    ``joint_feature_details`` / ``joint_feature_support`` / ``joint_feature_rule``
    plus ``joint_feature_active_rules`` / ``joint_feature_constraints``.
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
            "schema_version": JOINT_FEATURE_SUPPORT_SCHEMA_VERSION,
            "rule": JOINT_FEATURE_SUPPORT_RULE,
            "max_n_rows_degenerate": DEGENERATE_STAGGERED_MAX_N_ROWS,
            "support_available": False,
            "discrete_support_available": False,
            "n_training_rows": 0,
            "n_parsed_rows": 0,
            "n_unparsed_rows": 0,
            "observed_pattern_n_rows": [],
            "observed_patterns": [],
            "pattern_support": {},
            "degenerate_staggered_joint_supported": False,
            "degenerate_staggered_training_row_count": 0,
            "constraints": normalize_joint_support_constraints(),
            "active_rules": list(ACTIVE_JOINT_SUPPORT_RULES),
            "source": "not_checked",
            "note": "combine_domains called without a joint-feature check; use evaluate_domain for the full gate",
        }
        joint_rule = JOINT_FEATURE_SUPPORT_RULE
        joint_active_rules = list(ACTIVE_JOINT_SUPPORT_RULES)
        joint_constraints = normalize_joint_support_constraints()
    else:
        joint_in = [bool(x) for x in joint_check["joint_feature_in_domain"]]
        if len(joint_in) != len(feature_in):
            raise ValueError("joint, feature and raw-parameter domain checks have different query counts")
        joint_outside = [list(x) for x in joint_check.get("joint_feature_outside", [[] for _ in joint_in])]
        joint_details = [dict(x) for x in joint_check.get("joint_feature_details", [{} for _ in joint_in])]
        joint_warnings = [list(x) for x in joint_check.get("joint_feature_warnings", [[] for _ in joint_in])]
        joint_support = dict(joint_check.get("joint_feature_support") or {})
        joint_rule = str(joint_check.get("joint_feature_rule", JOINT_FEATURE_SUPPORT_RULE))
        joint_active_rules = list(
            joint_check.get("joint_feature_active_rules") or joint_support.get("active_rules") or ACTIVE_JOINT_SUPPORT_RULES
        )
        joint_constraints = normalize_joint_support_constraints(
            joint_check.get("joint_feature_constraints") or joint_support.get("constraints")
        )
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
    combined["joint_feature_active_rules"] = joint_active_rules
    combined["joint_feature_constraints"] = joint_constraints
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
    joint_support_constraints: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Full applicability check: feature domain AND raw parameter domain AND joint support.

    ``joint_feature_support`` may be supplied explicitly (e.g. from stored model
    metadata).  If omitted, ``meta`` (if given) is consulted first via
    ``resolve_joint_feature_support``; otherwise the support summary is inferred
    from ``train_params`` (falling back to ``X_train`` features), which keeps old
    metadata without any new field working unchanged.  ``joint_support_constraints``
    optionally overrides configurable joint-support constraints for this check.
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
                meta,
                train_params,
                train_features=X_train,
                feature_names=feature_names,
                constraints=joint_support_constraints,
            )
        elif joint_support_constraints is not None:
            support = dict(support)
            cfg = normalize_joint_support_constraints(
                joint_support_constraints, base=support.get("constraints")
            )
            support["constraints"] = cfg
            support["max_n_rows_degenerate"] = int(cfg["max_n_rows_degenerate_staggered"])
    elif meta is not None:
        support = resolve_joint_feature_support(
            meta,
            train_params,
            train_features=X_train,
            feature_names=feature_names,
            constraints=joint_support_constraints,
        )
    else:
        support = build_joint_feature_support(
            train_params,
            train_features=X_train,
            feature_names=feature_names,
            constraints=joint_support_constraints,
        )
    joint_check = check_joint_feature_support(
        support,
        query_params,
        query_features=X_query,
        feature_names=feature_names,
        constraints=joint_support_constraints,
    )
    return combine_domains(feature_domain, raw_check, joint_check=joint_check)
