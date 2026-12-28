"""Combined applicability-domain checks: 8-D feature box + raw parameter box.

``planarmag.experiments.models.applicability_domain`` only sees the 8-D feature
vector, which collapses or drops raw inputs such as ``plating_um``,
``barrel_length_mm`` and ``copper_thickness_um``.  This module keeps that
suite-independent feature check intact and adds an explicit raw-parameter
min/max domain over ``RAW_DOMAIN_PARAMS`` (``1e-9`` absolute float tolerance).
A query is in domain only when BOTH checks pass.
"""

from __future__ import annotations

from typing import Any, Iterable

from planarmag.experiments.features import (
    RAW_DOMAIN_PARAMS,
    RAW_PARAM_ABS_TOL,
    normalize_raw_param_value,
    raw_param_value,
)
from planarmag.experiments.models import applicability_domain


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


def combine_domains(feature_domain: dict[str, Any], raw_check: dict[str, Any]) -> dict[str, Any]:
    """Merge the 8-D feature domain result with the raw-parameter check.

    All old ``applicability_domain`` keys are preserved.  ``in_domain`` becomes
    the conjunction of feature and raw-parameter membership; the feature-only
    result is kept as ``feature_in_domain`` and the raw result is exposed as
    ``raw_param_in_domain`` / ``raw_param_outside`` / ``raw_param_domain``.
    """
    feature_in = [bool(x) for x in feature_domain["in_domain"]]
    raw_in = [bool(x) for x in raw_check["raw_param_in_domain"]]
    if len(feature_in) != len(raw_in):
        raise ValueError("feature and raw-parameter domain checks have different query counts")
    combined = dict(feature_domain)
    combined["feature_in_domain"] = feature_in
    combined["raw_param_in_domain"] = raw_in
    combined["raw_param_outside"] = [list(x) for x in raw_check["raw_param_outside"]]
    combined["raw_param_domain"] = raw_check["raw_param_domain"]
    combined["raw_param_abs_tol"] = raw_check.get("raw_param_abs_tol", RAW_PARAM_ABS_TOL)
    if "raw_param_details" in raw_check:
        combined["raw_param_details"] = raw_check["raw_param_details"]
    combined["in_domain"] = [bool(f and r) for f, r in zip(feature_in, raw_in)]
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
) -> dict[str, Any]:
    """Full applicability check: feature domain AND raw parameter domain."""
    feature_domain = applicability_domain(X_train, feature_names, X_query, outside_z_limit=outside_z_limit)
    raw_domain = (
        normalize_raw_param_domain(raw_param_domain)
        if raw_param_domain
        else build_raw_param_domain(train_params if train_params is not None else [])
    )
    raw_check = check_raw_param_domain(raw_domain, query_params, abs_tol=raw_param_abs_tol)
    return combine_domains(feature_domain, raw_check)
