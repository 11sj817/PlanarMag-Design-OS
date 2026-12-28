#!/usr/bin/env python
"""Independent, read-only delivery audit for PlanarMag Design OS (PM-DOS).

The audit is intentionally separate from the production code path: it opens the
SQLite database with ``mode=ro`` + ``PRAGMA query_only=ON`` and never writes to
the database or to model artifact directories.  The only file it writes is the
JSON report selected by ``--output`` (default:
``artifacts/validation/independent_audit.json``).

Audit items (all required):
  * db_integrity            PRAGMA integrity_check / foreign_key_check, counts, failed runs
  * cross_split_duplicates  physical design duplicates across different splits
  * femm_l2_recompute       FEMM L2 raw JSON: KCL/k_geom recompute from via currents,
                            DB target_value consistency, .fec/.anc SHA-256
  * model_release_evaluation RELEASED_RESEARCH models: TEST + VERIFY2 domain coverage
                            and metric recomputation from predictions
  * delivery_manifest       artifacts/DELIVERY_MANIFEST.json per-file existence + SHA-256
                            and local image references in the run report
  * kicad_drc_consistency   reported drc_clean / counts vs raw KiCad DRC JSON lengths

Every item reports ``{id, title, required, status, evidence, observed, problems}``
with ``status`` in VERIFIED | FAILED | UNVERIFIED.  The overall status is
VERIFIED only when every required item is VERIFIED.

Exit codes: 0 = VERIFIED, 1 = FAILED, 2 = UNVERIFIED.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sqlite3
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import unquote

SCHEMA_VERSION = 1
AUDIT_NAME = "independent_delivery_audit"

DEFAULT_OUTPUT_REL = Path("artifacts") / "validation" / "independent_audit.json"
DEFAULT_DB_REL = Path("databases") / "simulation_factory.sqlite"
DEFAULT_MANIFEST_REL = Path("artifacts") / "DELIVERY_MANIFEST.json"
DEFAULT_REPORT_RELS = (Path("artifacts") / "V0_1_RUN_REPORT.md",)
DEFAULT_CAPABILITY_REPORT_REL = Path("artifacts") / "capability" / "capability_report.json"
DEFAULT_KICAD_DRC_REL = Path("artifacts") / "capability" / "kicad_via_coupon_drc.json"

ABS_METRIC_TOL = 1e-9
REL_METRIC_TOL = 1e-6
KCL_RESIDUAL_TOL = 1e-5

METRIC_KEYS = (
    "n",
    "mae",
    "rmse",
    "r2",
    "mape_pct",
    "max_abs_error",
    "max_abs_rel_error_pct",
    "mean_error_bias",
)

FEMM_FEATURE_NAMES = (
    "inv_sqrt_n",
    "log_n",
    "staggered",
    "n_rows",
    "d_over_px",
    "d_over_py",
    "px_over_py",
    "inlet_over_width",
)

# Full raw geometry / material / temperature parameters of the FEMM coupon.
RAW_DOMAIN_PARAMS = (
    "n_rows",
    "n_cols",
    "pitch_x_mm",
    "pitch_y_mm",
    "finished_diameter_mm",
    "plating_um",
    "barrel_length_mm",
    "inlet_length_mm",
    "pad_width_mm",
    "edge_margin_mm",
    "copper_thickness_um",
    "temp_c",
)
RAW_DOMAIN_INT_PARAMS = ("n_rows", "n_cols")
DEFAULT_RAW_PARAMS: dict[str, float] = {"temp_c": 20.0}

# Bookkeeping / derived fields that are not physical design parameters.
IGNORED_DESIGN_KEYS = frozenset(
    {
        "sample_id",
        "run_id",
        "created_at",
        "coupon_id",
        "family",
        "split",
        "group_id",
        "source",
        "notes",
        "design_id",
        "project_id",
        "target_name",
        "target_unit",
        "n_vias",  # derived from n_rows * n_cols
        "features",
        "feature_vector",
        # derived 8-D model features (n_rows is a real raw parameter, not ignored)
        "inv_sqrt_n",
        "log_n",
        "staggered",
        "d_over_px",
        "d_over_py",
        "px_over_py",
        "inlet_over_width",
    }
)

COUPON_TO_PARAM = (
    ("n_rows", "n_rows", 1.0),
    ("n_cols", "n_cols", 1.0),
    ("pattern", "pattern", None),
    ("pitch_x_m", "pitch_x_mm", 1e3),
    ("pitch_y_m", "pitch_y_mm", 1e3),
    ("finished_diameter_m", "finished_diameter_mm", 1e3),
    ("plating_thickness_m", "plating_um", 1e6),
    ("barrel_length_m", "barrel_length_mm", 1e3),
    ("inlet_length_m", "inlet_length_mm", 1e3),
    ("pad_width_m", "pad_width_mm", 1e3),
    ("edge_margin_m", "edge_margin_mm", 1e3),
    ("copper_thickness_m", "copper_thickness_um", 1e6),
    ("temp_c", "temp_c", 1.0),
)

FEMM_METRIC_COMPARE_KEYS = (
    "sum_via_current_a",
    "kcl_via_residual_rel",
    "i_in_residual_rel",
    "via_current_mean_a",
    "via_current_min_a",
    "via_current_max_a",
    "via_current_std_a",
    "via_current_max_over_mean",
    "via_current_min_over_mean",
    "sharing_factor",
    "r_sheet_eff_ohm",
    "r_barrel_eff_ohm",
    "r_total_eff_ohm",
    "geometry_factor_total",
    "geometry_factor_sheet",
    "single_via_r_dc_ohm",
    "r_total_ideal_ohm",
)

IMAGE_REF_RE = re.compile(r"!\[[^\]]*\]\(\s*(<[^>]+>|[^)\s]+)(?:\s+[\"'][^)]*[\"'])?\s*\)")


# ---------------------------------------------------------------------------
# Generic helpers
# ---------------------------------------------------------------------------
def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def values_close(a: Any, b: Any, abs_tol: float = ABS_METRIC_TOL, rel_tol: float = REL_METRIC_TOL) -> bool:
    """True when both values are finite and within abs_tol or rel_tol."""
    if not (_is_number(a) and _is_number(b)):
        return False
    fa, fb = float(a), float(b)
    if not (math.isfinite(fa) and math.isfinite(fb)):
        return False
    diff = abs(fa - fb)
    if diff <= abs_tol:
        return True
    scale = max(abs(fa), abs(fb))
    return scale > 0.0 and diff <= rel_tol * scale


def _canonical_number(value: Any, name: str | None = None) -> float:
    """Canonical finite float: 12 significant digits, -0 -> 0, integral check for rows/cols."""
    if isinstance(value, bool) or value is None:
        raise ValueError(f"parameter {name!r} is not numeric: {value!r}")
    num = float(value)
    if not math.isfinite(num):
        raise ValueError(f"parameter {name!r} is not finite: {value!r}")
    if name in RAW_DOMAIN_INT_PARAMS:
        rounded = round(num)
        if abs(num - rounded) > 1e-9:
            raise ValueError(f"parameter {name!r} must be integral: {value!r}")
        return float(int(rounded))
    canon = float(f"{num:.12g}")
    return 0.0 if canon == 0.0 else canon


def _canonical_value(value: Any) -> Any:
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return value
    if isinstance(value, (int, float)):
        return _canonical_number(value)
    if isinstance(value, (list, tuple)):
        return [_canonical_value(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _canonical_value(v) for k, v in sorted(value.items(), key=lambda kv: str(kv[0]))}
    return str(value)


def _json_safe(value: Any) -> Any:
    """Recursively convert non-finite floats and non-JSON types for strict JSON output."""
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    return value


def problem(code: str, severity: str = "FAILED", **fields: Any) -> dict[str, Any]:
    if severity not in ("FAILED", "UNVERIFIED"):
        raise ValueError(f"invalid problem severity {severity!r}")
    detail = fields.pop("detail", None)
    out: dict[str, Any] = {"code": code, "severity": severity}
    if detail is not None:
        out["detail"] = detail
    out.update(fields)
    return out


def status_from_problems(problems: Iterable[dict[str, Any]]) -> str:
    sevs = {p.get("severity", "FAILED") for p in problems}
    if "FAILED" in sevs:
        return "FAILED"
    if "UNVERIFIED" in sevs:
        return "UNVERIFIED"
    return "VERIFIED"


def make_item(
    item_id: str,
    title: str,
    problems: list[dict[str, Any]],
    observed: dict[str, Any],
    evidence: str,
    *,
    required: bool = True,
) -> dict[str, Any]:
    return {
        "id": item_id,
        "title": title,
        "required": bool(required),
        "status": status_from_problems(problems),
        "evidence": evidence,
        "observed": observed,
        "problems": problems,
    }


def load_json(path: str | Path) -> Any:
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _parse_json_text(text: Any) -> tuple[Any, str | None]:
    try:
        return json.loads(text), None
    except Exception as exc:  # pragma: no cover - depends on corrupt input
        return None, f"{type(exc).__name__}: {exc}"


# ---------------------------------------------------------------------------
# Physical-design duplicate detection
# ---------------------------------------------------------------------------
def canonical_physical_params(params: dict[str, Any]) -> dict[str, Any]:
    """Return canonical physical parameters, dropping identity/bookkeeping keys.

    The complete remaining geometry + material + temperature parameter set is
    kept (not just the 8-D model feature vector).  Floats are rounded to 12
    significant digits so float representation noise does not hide a duplicate.
    """
    if not isinstance(params, dict):
        raise TypeError("params must be a dict")
    clean: dict[str, Any] = {}
    for key, value in params.items():
        if str(key) in IGNORED_DESIGN_KEYS:
            continue
        clean[str(key)] = _canonical_value(value)
    return clean


def physical_design_key(params: dict[str, Any]) -> str:
    """Stable JSON string key for the physical design described by ``params``."""
    clean = canonical_physical_params(params)
    return json.dumps(clean, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def find_cross_split_duplicates(samples: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Group samples by physical design and report groups spanning >1 split.

    ``samples`` items need ``sample_id``, ``split`` and either ``params`` (dict)
    or ``params_json`` (JSON string).  ``sample_id`` / ``run_id`` / ``created_at``
    inside params are ignored, as are clearly derived labels such as family,
    coupon_id and n_vias.  Only groups with more than one distinct split are
    returned as cross-split duplicates.
    """
    groups: dict[str, list[dict[str, Any]]] = {}
    parse_errors: list[dict[str, Any]] = []
    checked = 0
    for s in samples:
        sid = s.get("sample_id")
        try:
            if isinstance(s.get("params"), dict):
                params = s["params"]
            elif isinstance(s.get("params_json"), str):
                params = json.loads(s["params_json"])
                if not isinstance(params, dict):
                    raise ValueError("params_json is not an object")
            elif isinstance(s.get("params_json"), dict):
                params = s["params_json"]
            else:
                raise ValueError("missing params/params_json")
            key = physical_design_key(params)
        except Exception as exc:
            parse_errors.append({"sample_id": sid, "split": s.get("split"), "error": f"{type(exc).__name__}: {exc}"})
            continue
        checked += 1
        groups.setdefault(key, []).append(
            {
                "sample_id": sid,
                "split": s.get("split"),
                "run_id": s.get("run_id"),
                "group_id": s.get("group_id"),
                "target_name": s.get("target_name"),
                "params": canonical_physical_params(params),
            }
        )

    duplicates: list[dict[str, Any]] = []
    same_split_only: list[dict[str, Any]] = []
    for key, entries in groups.items():
        if len(entries) < 2:
            continue
        splits = sorted({str(e["split"]) for e in entries})
        if len(splits) > 1:
            duplicates.append(
                {
                    "key": key,
                    "splits": splits,
                    "params": entries[0]["params"],
                    "samples": [
                        {
                            "sample_id": e["sample_id"],
                            "split": e["split"],
                            "run_id": e["run_id"],
                            "group_id": e["group_id"],
                            "target_name": e["target_name"],
                        }
                        for e in entries
                    ],
                }
            )
        else:
            same_split_only.append(
                {
                    "key": key,
                    "splits": splits,
                    "sample_ids": [e["sample_id"] for e in entries],
                }
            )

    duplicates.sort(key=lambda g: (g["splits"], [str(x["sample_id"]) for x in g["samples"]]))
    flat_duplicate_samples = [
        {
            "sample_id": s["sample_id"],
            "split": s["split"],
            "run_id": s["run_id"],
            "group_id": s["group_id"],
            "splits_in_group": g["splits"],
        }
        for g in duplicates
        for s in g["samples"]
    ]
    return {
        "checked_samples": checked,
        "cross_split_group_count": len(duplicates),
        "involved_sample_count": sum(len(g["samples"]) for g in duplicates),
        "same_split_duplicate_group_count": len(same_split_only),
        "duplicate_groups": duplicates,
        "duplicate_samples": flat_duplicate_samples,
        "same_split_duplicate_groups": same_split_only,
        "parse_errors": parse_errors,
    }


# ---------------------------------------------------------------------------
# Metrics recomputation
# ---------------------------------------------------------------------------
def metrics_from_predictions(predictions: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Recompute regression metrics from prediction records (actual/predicted)."""
    pairs: list[tuple[float, float]] = []
    for idx, p in enumerate(predictions):
        if not isinstance(p, dict) or "actual" not in p or "predicted" not in p:
            raise ValueError(f"prediction #{idx} lacks actual/predicted")
        yt, yp = float(p["actual"]), float(p["predicted"])
        if not (math.isfinite(yt) and math.isfinite(yp)):
            raise ValueError(f"prediction #{idx} has non-finite actual/predicted")
        pairs.append((yt, yp))
    n = len(pairs)
    if n == 0:
        return {k: (0 if k == "n" else None) for k in METRIC_KEYS}
    y_true = [a for a, _ in pairs]
    y_pred = [b for _, b in pairs]
    err = [b - a for a, b in pairs]
    abs_err = [abs(e) for e in err]
    mae = sum(abs_err) / n
    rmse = math.sqrt(sum(e * e for e in err) / n)
    ss_res = sum(e * e for e in err)
    mean_true = sum(y_true) / n
    ss_tot = sum((y - mean_true) ** 2 for y in y_true)
    r2 = 1.0 - ss_res / ss_tot if ss_tot > 0 else float("nan")
    rel = [abs(e) / max(abs(y), 1e-15) for e, y in zip(err, y_true)]
    return {
        "n": int(n),
        "mae": mae,
        "rmse": rmse,
        "r2": r2,
        "mape_pct": (sum(rel) / n) * 100.0,
        "max_abs_error": max(abs_err),
        "max_abs_rel_error_pct": max(rel) * 100.0,
        "mean_error_bias": sum(err) / n,
    }


def compare_metrics(
    reported: dict[str, Any],
    recomputed: dict[str, Any],
    *,
    abs_tol: float = ABS_METRIC_TOL,
    rel_tol: float = REL_METRIC_TOL,
) -> list[dict[str, Any]]:
    """Compare reported metrics with recomputed ones; return list of mismatches."""
    mismatches: list[dict[str, Any]] = []
    if not isinstance(reported, dict):
        return [{"metric": "*", "reason": "reported metrics is not an object"}]
    for key in METRIC_KEYS:
        if key not in reported:
            mismatches.append({"metric": key, "reason": "missing_in_reported"})
            continue
        rep = reported[key]
        rec = recomputed.get(key)
        if key == "n":
            if not (_is_number(rep) and _is_number(rec) and int(rep) == int(rec) and float(rep) == float(int(rep))):
                mismatches.append({"metric": key, "reported": rep, "recomputed": rec, "reason": "n_mismatch"})
            continue
        if rec is None:
            mismatches.append({"metric": key, "reported": rep, "recomputed": rec, "reason": "recomputed_missing"})
            continue
        rep_f, rec_f = (float(rep) if _is_number(rep) else float("nan")), float(rec)
        if math.isnan(rep_f) and math.isnan(rec_f):
            continue
        if values_close(rep_f, rec_f, abs_tol=abs_tol, rel_tol=rel_tol):
            continue
        diff = abs(rep_f - rec_f) if (math.isfinite(rep_f) and math.isfinite(rec_f)) else float("inf")
        scale = max(abs(rep_f), abs(rec_f)) if (math.isfinite(rep_f) and math.isfinite(rec_f)) else float("inf")
        mismatches.append(
            {
                "metric": key,
                "reported": rep,
                "recomputed": rec,
                "abs_diff": diff if math.isfinite(diff) else None,
                "rel_diff": (diff / scale) if (math.isfinite(diff) and scale > 0) else None,
                "abs_tol": abs_tol,
                "rel_tol": rel_tol,
            }
        )
    return mismatches


# ---------------------------------------------------------------------------
# Applicability-domain recomputation (independent of planarmag imports)
# ---------------------------------------------------------------------------
def features_from_params(params: dict[str, Any]) -> dict[str, float]:
    """Recompute the 8 FEMM coupon features from stored engineering-unit params."""
    if not isinstance(params, dict):
        raise TypeError("params must be a dict")
    if "n_vias" in params and params["n_vias"] is not None:
        n = float(params["n_vias"])
    else:
        n = float(params["n_rows"]) * float(params["n_cols"])
    px = float(params["pitch_x_mm"])
    py = float(params["pitch_y_mm"])
    d = float(params["finished_diameter_mm"])
    feats = {
        "inv_sqrt_n": 1.0 / math.sqrt(n),
        "log_n": math.log(n),
        "staggered": 1.0 if params["pattern"] == "staggered" else 0.0,
        "n_rows": float(params["n_rows"]),
        "d_over_px": d / px,
        "d_over_py": d / py,
        "px_over_py": px / py,
        "inlet_over_width": float(params["inlet_length_mm"]) / float(params["pad_width_mm"]),
    }
    if not all(math.isfinite(float(v)) for v in feats.values()):
        raise ValueError("non-finite feature value")
    return feats


def feature_domain_stats(params_list: Iterable[dict[str, Any]], feature_names: Iterable[str]) -> dict[str, dict[str, float]]:
    names = list(feature_names)
    rows = [features_from_params(p) for p in params_list]
    if not rows:
        raise ValueError("no training parameter rows")
    out = {"feature_min": {}, "feature_max": {}, "feature_mean": {}, "feature_std": {}}
    for name in names:
        vals = [float(r[name]) for r in rows]
        mean = sum(vals) / len(vals)
        std = math.sqrt(sum((v - mean) ** 2 for v in vals) / len(vals))
        out["feature_min"][name] = min(vals)
        out["feature_max"][name] = max(vals)
        out["feature_mean"][name] = mean
        out["feature_std"][name] = std
    return out


def compute_feature_domain(
    meta_domain: dict[str, Any],
    feature_names: Iterable[str],
    params_list: Iterable[dict[str, Any]],
) -> dict[str, Any]:
    """Recompute the feature-box applicability result for each query params dict.

    Mirrors planarmag.experiments.models.applicability_domain: z score is the
    max positive outside-range displacement divided by the training std; for a
    feature constant in training (std < 1e-12) the scale floor is
    0.05 * max(|min|, |max|, 1e-6).
    """
    names = list(feature_names)
    if not all(isinstance(n, str) for n in names) or not names:
        raise ValueError("feature_names must be a non-empty list of strings")
    unknown = [n for n in names if n not in FEMM_FEATURE_NAMES]
    if unknown:
        raise ValueError(f"unsupported feature names: {unknown}")
    for key in ("feature_min", "feature_max", "feature_std"):
        if not isinstance(meta_domain.get(key), dict):
            raise ValueError(f"metadata applicability_domain missing {key}")
        for n in names:
            if n not in meta_domain[key]:
                raise ValueError(f"metadata applicability_domain[{key!r}] missing feature {n!r}")
    lo = {n: float(meta_domain["feature_min"][n]) for n in names}
    hi = {n: float(meta_domain["feature_max"][n]) for n in names}
    std = {n: float(meta_domain["feature_std"][n]) for n in names}
    limit = float(meta_domain.get("outside_z_limit", 1.0))
    effective = {n: (0.05 * max(abs(lo[n]), abs(hi[n]), 1e-6) if std[n] < 1e-12 else std[n]) for n in names}
    results: list[dict[str, Any]] = []
    for params in params_list:
        feats = features_from_params(params)
        outside_z = 0.0
        outside_features: list[str] = []
        for n in names:
            above = max(feats[n] - hi[n], 0.0) / effective[n]
            below = max(lo[n] - feats[n], 0.0) / effective[n]
            dz = max(above, below)
            if dz > 0.0:
                outside_features.append(n)
            if dz > outside_z:
                outside_z = dz
        results.append(
            {
                "outside_z": outside_z,
                "in_domain": bool(outside_z <= limit + 1e-12),
                "outside_features": outside_features,
            }
        )
    return {
        "results": results,
        "feature_scale_effective": effective,
        "outside_z_limit": limit,
    }


def raw_param_domain_from_training(params_list: Iterable[dict[str, Any]]) -> dict[str, dict[str, float]]:
    out: dict[str, dict[str, float]] = {}
    rows = [p for p in params_list if isinstance(p, dict)]
    for name in RAW_DOMAIN_PARAMS:
        vals: list[float] = []
        for params in rows:
            if name in params and params[name] is not None:
                try:
                    vals.append(_canonical_number(params[name], name))
                except (TypeError, ValueError):
                    continue
        if vals:
            out[name] = {"min": float(min(vals)), "max": float(max(vals))}
    return out


def extract_raw_domain(meta: dict[str, Any]) -> tuple[dict[str, dict[str, float]] | None, float]:
    """Read raw_param_domain / raw_param_abs_tol from metadata (nested or top-level)."""
    ad = meta.get("applicability_domain") if isinstance(meta.get("applicability_domain"), dict) else {}
    stored = meta.get("raw_param_domain")
    if not stored and isinstance(ad, dict):
        stored = ad.get("raw_param_domain")
    tol = meta.get("raw_param_abs_tol")
    if tol is None and isinstance(ad, dict):
        tol = ad.get("raw_param_abs_tol")
    tol_f = float(1e-9 if tol is None else tol)
    if stored:
        if not isinstance(stored, dict):
            raise ValueError("raw_param_domain is not an object")
        norm: dict[str, dict[str, float]] = {}
        for name, bounds in stored.items():
            if not isinstance(bounds, dict) or "min" not in bounds or "max" not in bounds:
                raise ValueError(f"raw_param_domain[{name!r}] must have min/max")
            lo = _canonical_number(bounds["min"], name)
            hi = _canonical_number(bounds["max"], name)
            if lo > hi:
                raise ValueError(f"raw_param_domain[{name!r}] has min > max")
            norm[str(name)] = {"min": float(lo), "max": float(hi)}
        return norm, tol_f
    return None, tol_f


def compute_raw_domain_check(
    raw_domain: dict[str, dict[str, float]] | None,
    params_list: Iterable[dict[str, Any]],
    *,
    abs_tol: float = 1e-9,
) -> list[dict[str, Any]]:
    """Check each query params dict against the raw geometry/material/temperature box."""
    domain = raw_domain or {}
    results: list[dict[str, Any]] = []
    for params in params_list:
        params = params if isinstance(params, dict) else {}
        outside: list[str] = []
        details: dict[str, dict[str, Any]] = {}
        if not domain:
            outside.append("raw_param_domain_unavailable")
        for name, bounds in domain.items():
            lo, hi = float(bounds["min"]), float(bounds["max"])
            raw_val = params.get(name) if isinstance(params, dict) else None
            if raw_val is None and name in DEFAULT_RAW_PARAMS:
                raw_val = DEFAULT_RAW_PARAMS[name]
            if raw_val is None:
                outside.append(name)
                details[name] = {"value": None, "min": lo, "max": hi, "reason": "missing_or_invalid"}
                continue
            try:
                value = _canonical_number(raw_val, name)
            except (TypeError, ValueError):
                outside.append(name)
                details[name] = {"value": None, "min": lo, "max": hi, "reason": "missing_or_invalid"}
                continue
            if value < lo - abs_tol or value > hi + abs_tol:
                outside.append(name)
                details[name] = {"value": value, "min": lo, "max": hi, "reason": "out_of_range"}
        results.append({"in_domain": not outside, "outside": outside, "details": details})
    return results


# ---------------------------------------------------------------------------
# FEMM raw recompute
# ---------------------------------------------------------------------------
def recompute_femm_metrics(raw: dict[str, Any]) -> dict[str, float]:
    """Recompute FEMM L2 DC current-flow metrics from raw per-via currents.

    KCL: (i_in - sum(via currents)) / i_total.
    K_geom: (R_sheet_eff + R_barrel_single * sharing_factor / N) / R_total_ideal,
    where R_sheet_eff = p_sheet / i_in^2 and sharing_factor = N*sum(I_i^2)/(sum I_i)^2.
    """
    if not isinstance(raw, dict):
        raise ValueError("raw JSON is not an object")
    metrics = raw.get("metrics")
    analytical = raw.get("analytical") or {}
    if not isinstance(metrics, dict):
        raise ValueError("raw JSON missing metrics")
    currents_raw = raw.get("via_currents_a")
    if not isinstance(currents_raw, list) or not currents_raw:
        raise ValueError("raw JSON missing non-empty via_currents_a")
    currents = [float(x) for x in currents_raw]
    if not all(math.isfinite(x) for x in currents):
        raise ValueError("non-finite via current")
    n = len(currents)
    sum_via = math.fsum(currents)
    sum_i2 = math.fsum(x * x for x in currents)
    i_total = float(metrics["i_total_a"])
    i_in = float(metrics["i_in_a"])
    p_sheet = float(metrics["p_sheet_w"])
    if not all(math.isfinite(x) for x in (i_total, i_in, p_sheet)):
        raise ValueError("non-finite i_total/i_in/p_sheet")
    r_via_single = float(analytical.get("single_via_r_dc_ohm", metrics.get("single_via_r_dc_ohm")))
    r_total_ideal = float(analytical.get("r_total_ideal_equal_share_ohm", metrics.get("r_total_ideal_ohm")))
    r_sheet_ideal = analytical.get("r_sheet_ideal_ohm")
    if not (math.isfinite(r_via_single) and math.isfinite(r_total_ideal) and r_via_single > 0 and r_total_ideal > 0):
        raise ValueError("invalid analytical resistances")
    kcl_res = abs(i_in - sum_via) / abs(i_total) if i_total != 0 else float("inf")
    i_in_res = abs(i_in - i_total) / abs(i_total) if i_total != 0 else float("inf")
    sharing = n * sum_i2 / (sum_via * sum_via) if sum_via != 0 else float("inf")
    r_sheet_eff = p_sheet / (i_in * i_in) if i_in != 0 else float("inf")
    r_barrel_eff = r_via_single * sharing / n
    r_total_eff = r_sheet_eff + r_barrel_eff
    k_geom = r_total_eff / r_total_ideal
    mean_via = sum_via / n
    std_via = math.sqrt(math.fsum((x - mean_via) ** 2 for x in currents) / n)
    out: dict[str, float] = {
        "n_vias": float(n),
        "sum_via_current_a": sum_via,
        "kcl_via_residual_rel": kcl_res,
        "i_in_residual_rel": i_in_res,
        "via_current_mean_a": mean_via,
        "via_current_min_a": min(currents),
        "via_current_max_a": max(currents),
        "via_current_std_a": std_via,
        "via_current_max_over_mean": max(currents) / mean_via if mean_via else float("inf"),
        "via_current_min_over_mean": min(currents) / mean_via if mean_via else float("inf"),
        "sharing_factor": sharing,
        "r_sheet_eff_ohm": r_sheet_eff,
        "r_barrel_eff_ohm": r_barrel_eff,
        "r_total_eff_ohm": r_total_eff,
        "geometry_factor_total": k_geom,
        "single_via_r_dc_ohm": r_via_single,
        "r_total_ideal_ohm": r_total_ideal,
    }
    if _is_number(r_sheet_ideal) and float(r_sheet_ideal) != 0:
        out["geometry_factor_sheet"] = r_sheet_eff / float(r_sheet_ideal)
    return out


# ---------------------------------------------------------------------------
# Path helpers
# ---------------------------------------------------------------------------
def resolve_recorded_path(recorded: str | Path | None, root: Path, base_dir: Path | None = None) -> Path | None:
    """Resolve a recorded (possibly absolute/old-root) path to a local existing path.

    Order: recorded path as-is, root-relative, re-rooted under root at the
    ``artifacts``/``databases`` component, then basename next to ``base_dir``.
    Returns the best candidate Path even if nothing exists (callers check .exists()).
    """
    if not recorded:
        return None
    p = Path(str(recorded))
    if p.exists():
        return p
    if not p.is_absolute():
        cand = root / p
        if cand.exists():
            return cand
    parts = p.parts
    for anchor in ("artifacts", "databases"):
        if anchor in parts:
            idx = len(parts) - 1 - parts[::-1].index(anchor)
            cand = root.joinpath(*parts[idx:])
            if cand.exists():
                return cand
    if base_dir is not None:
        cand = Path(base_dir) / p.name
        if cand.exists():
            return cand
    # return re-rooted candidate if we can build one, else original
    for anchor in ("artifacts", "databases"):
        if anchor in parts:
            idx = len(parts) - 1 - parts[::-1].index(anchor)
            return root.joinpath(*parts[idx:])
    if not p.is_absolute():
        return root / p
    return p


# ---------------------------------------------------------------------------
# SQLite read-only access
# ---------------------------------------------------------------------------
def connect_readonly(db_path: str | Path) -> sqlite3.Connection:
    """Open SQLite strictly read-only; raises on missing file."""
    path = Path(db_path)
    if not path.exists():
        raise FileNotFoundError(str(path))
    uri = path.resolve().as_uri() + "?mode=ro"
    con = sqlite3.connect(uri, uri=True, timeout=10.0)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA query_only = ON")
    return con


def load_samples(con: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = con.execute(
        "SELECT sample_id, run_id, tier, solver, target_name, target_value, target_unit, "
        "features_json, params_json, group_id, split, source, created_at FROM samples ORDER BY sample_id"
    ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        params, perr = _parse_json_text(d.get("params_json"))
        features, ferr = _parse_json_text(d.get("features_json"))
        d["params"] = params if isinstance(params, dict) else None
        d["features"] = features if isinstance(features, dict) else None
        d["params_error"] = perr if not isinstance(params, dict) else None
        d["features_error"] = ferr if not isinstance(features, dict) else None
        out.append(d)
    return out


def load_runs(con: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    rows = con.execute(
        "SELECT run_id, project_id, tier, solver, solver_version, physics, status, converged, "
        "geometry_version, material_version, operating_point_version, geometry_hash, settings_json, "
        "mesh_json, source, artifact_dir, created_at FROM runs"
    ).fetchall()
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        d = dict(r)
        for key in ("settings_json", "mesh_json"):
            text = d.get(key)
            if isinstance(text, str):
                parsed, err = _parse_json_text(text)
                d[key[:-5] if key.endswith("_json") else key] = parsed
                if err:
                    d[key + "_error"] = err
        out[d["run_id"]] = d
    return out


def load_models(con: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = con.execute(
        "SELECT model_id, version, target_name, model_type, status, metrics_json, validation_json, "
        "data_hash, artifact_dir, notes, created_at, updated_at FROM models "
        "ORDER BY model_id, version"
    ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        m, merr = _parse_json_text(d.get("metrics_json"))
        v, verr = _parse_json_text(d.get("validation_json"))
        d["metrics"] = m if isinstance(m, dict) else None
        d["validation"] = v if isinstance(v, dict) else None
        d["metrics_error"] = merr if not isinstance(m, dict) else None
        d["validation_error"] = verr if not isinstance(v, dict) else None
        out.append(d)
    return out


def _db_unavailable_item(item_id: str, title: str, db_error: str) -> dict[str, Any]:
    prob = problem("db_unavailable", "UNVERIFIED", detail=db_error)
    return make_item(item_id, title, [prob], {"db_error": db_error}, f"database unavailable: {db_error}")


def audit_database(con: sqlite3.Connection, db_path: Path, db_error: str | None) -> dict[str, Any]:
    title = "SQLite integrity, foreign keys, run/sample counts and failed runs"
    if con is None:
        if db_error and "FileNotFoundError" in db_error:
            prob = problem("db_missing", "FAILED", detail=db_error, db_path=str(db_path))
            return make_item("db_integrity", title, [prob], {"db_path": str(db_path), "exists": False}, f"database missing: {db_path}")
        return _db_unavailable_item("db_integrity", title, db_error or "unknown error")

    problems: list[dict[str, Any]] = []
    observed: dict[str, Any] = {"db_path": str(db_path), "read_only": True}
    try:
        tables = {str(r[0]) for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        observed["tables"] = sorted(tables)
        required_tables = {"runs", "samples", "models"}
        missing_tables = sorted(required_tables - tables)
        if missing_tables:
            problems.append(problem("schema_tables_missing", "FAILED", missing_tables=missing_tables))

        integrity_rows = [list(r) for r in con.execute("PRAGMA integrity_check").fetchall()]
        integrity = [str(r[0]) if r else "" for r in integrity_rows]
        observed["integrity_check"] = integrity
        if integrity != ["ok"]:
            problems.append(problem("sqlite_integrity_failed", "FAILED", result=integrity))

        fk_rows = [list(r) for r in con.execute("PRAGMA foreign_key_check").fetchall()]
        observed["foreign_key_check"] = {"violations": len(fk_rows), "rows": [list(map(str, r)) for r in fk_rows[:50]]}
        if fk_rows:
            problems.append(problem("foreign_key_violations", "FAILED", count=len(fk_rows), sample=fk_rows[:5]))

        if not missing_tables:
            runs_count = int(con.execute("SELECT COUNT(*) FROM runs").fetchone()[0])
            samples_count = int(con.execute("SELECT COUNT(*) FROM samples").fetchone()[0])
            observed["runs_count"] = runs_count
            observed["samples_count"] = samples_count
            observed["runs_by_status"] = {
                str(r[0]): int(r[1]) for r in con.execute("SELECT status, COUNT(*) FROM runs GROUP BY status ORDER BY status")
            }
            observed["runs_by_tier"] = {
                str(r[0]): int(r[1]) for r in con.execute("SELECT tier, COUNT(*) FROM runs GROUP BY tier ORDER BY tier")
            }
            observed["samples_by_split"] = {
                str(r[0]): int(r[1]) for r in con.execute("SELECT split, COUNT(*) FROM samples GROUP BY split ORDER BY split")
            }
            observed["samples_by_target"] = {
                str(r[0]): int(r[1]) for r in con.execute("SELECT target_name, COUNT(*) FROM samples GROUP BY target_name ORDER BY target_name")
            }
            observed["models_by_status"] = {
                str(r[0]): int(r[1]) for r in con.execute("SELECT status, COUNT(*) FROM models GROUP BY status ORDER BY status")
            }
            if runs_count == 0 or samples_count == 0:
                problems.append(problem("empty_database", "FAILED", runs=runs_count, samples=samples_count))

            failed_rows = con.execute(
                "SELECT run_id, status, CAST(COALESCE(converged, 0) AS INTEGER) AS converged, tier, solver "
                "FROM runs WHERE status != 'PASSED' OR CAST(COALESCE(converged, 0) AS INTEGER) != 1 "
                "ORDER BY run_id"
            ).fetchall()
            failed_runs = [dict(r) for r in failed_rows]
            observed["failed_runs_count"] = len(failed_runs)
            observed["failed_runs"] = failed_runs[:100]
            if failed_runs:
                problems.append(
                    problem(
                        "failed_runs_present",
                        "FAILED",
                        count=len(failed_runs),
                        run_ids=[r["run_id"] for r in failed_runs[:25]],
                    )
                )

            orphans = con.execute(
                "SELECT s.sample_id, s.run_id FROM samples s LEFT JOIN runs r ON r.run_id = s.run_id "
                "WHERE r.run_id IS NULL ORDER BY s.sample_id"
            ).fetchall()
            observed["orphan_samples"] = [dict(r) for r in orphans[:100]]
            if orphans:
                problems.append(problem("orphan_samples", "FAILED", count=len(orphans), sample_ids=[r[0] for r in orphans[:25]]))
        else:
            runs_count = samples_count = 0
    except Exception as exc:
        prob = problem("db_audit_exception", "UNVERIFIED", detail=f"{type(exc).__name__}: {exc}")
        return make_item("db_integrity", title, [prob], observed, f"exception while auditing database: {exc}")

    evidence = (
        f"integrity_check={observed.get('integrity_check')}; "
        f"foreign_key_violations={observed.get('foreign_key_check', {}).get('violations', 'n/a')}; "
        f"runs={observed.get('runs_count', 'n/a')}; samples={observed.get('samples_count', 'n/a')}; "
        f"failed_runs={observed.get('failed_runs_count', 'n/a')}"
    )
    return make_item("db_integrity", title, problems, observed, evidence)


def audit_duplicates(samples: list[dict[str, Any]] | None, db_error: str | None) -> dict[str, Any]:
    title = "Cross-split duplicate physical designs"
    if samples is None:
        return _db_unavailable_item("cross_split_duplicates", title, db_error or "database unavailable")
    problems: list[dict[str, Any]] = []
    result = find_cross_split_duplicates(samples)
    for err in result["parse_errors"]:
        problems.append(
            problem(
                "invalid_params_json",
                "FAILED",
                detail=f"sample {err.get('sample_id')} params could not be parsed",
                **err,
            )
        )
    for group in result["duplicate_groups"]:
        problems.append(
            problem(
                "cross_split_duplicate_design",
                "FAILED",
                detail="; ".join(f"{s['sample_id']} ({s['split']})" for s in group["samples"]),
                splits=group["splits"],
                samples=[{"sample_id": s["sample_id"], "split": s["split"], "run_id": s["run_id"]} for s in group["samples"]],
            )
        )
    observed = {
        "checked_samples": result["checked_samples"],
        "cross_split_group_count": result["cross_split_group_count"],
        "involved_sample_count": result["involved_sample_count"],
        "same_split_duplicate_group_count": result["same_split_duplicate_group_count"],
        "duplicate_groups": result["duplicate_groups"],
        "duplicate_samples": result["duplicate_samples"],
        "parse_errors": result["parse_errors"],
    }
    if result["duplicate_groups"]:
        detail_parts = [
            f"{g['splits']}: " + ", ".join(f"{s['sample_id']}@{s['split']}" for s in g["samples"])
            for g in result["duplicate_groups"]
        ]
        evidence = (
            f"checked {result['checked_samples']} samples; cross-split duplicate groups="
            f"{result['cross_split_group_count']} ({result['involved_sample_count']} samples): "
            + " | ".join(detail_parts)
        )
    else:
        evidence = (
            f"checked {result['checked_samples']} samples; cross-split duplicate groups=0 "
            f"(same-split duplicate groups={result['same_split_duplicate_group_count']})"
        )
    return make_item("cross_split_duplicates", title, problems, observed, evidence)


# ---------------------------------------------------------------------------
# FEMM L2 raw artifact audit
# ---------------------------------------------------------------------------
def _locate_raw_json(artifact_dir: Path, run_id: str) -> tuple[Path | None, str | None]:
    if not artifact_dir.exists() or not artifact_dir.is_dir():
        return None, "artifact_dir_missing"
    preferred = artifact_dir / f"{artifact_dir.name}.json"
    if preferred.exists():
        return preferred, None
    candidates = sorted(artifact_dir.glob("*.json"))
    if len(candidates) == 1:
        return candidates[0], None
    if not candidates:
        return None, "raw_json_missing"
    # last chance: run_id based name
    for cand in candidates:
        if cand.stem in run_id or run_id.endswith(cand.stem):
            return cand, None
    return None, "raw_json_ambiguous"


def _check_one_femm_sample(
    root: Path,
    sample: dict[str, Any],
    run: dict[str, Any] | None,
    problems: list[dict[str, Any]],
) -> dict[str, Any]:
    sid = str(sample.get("sample_id"))
    info: dict[str, Any] = {
        "sample_id": sid,
        "run_id": sample.get("run_id"),
        "split": sample.get("split"),
        "verified": False,
    }
    start_problem_count = len(problems)

    def add(code: str, severity: str = "FAILED", **fields: Any) -> None:
        problems.append(problem(code, severity, sample_id=sid, **fields))

    if run is None:
        add("run_missing", "FAILED", detail=f"sample {sid} references missing run {sample.get('run_id')}")
        return info
    if str(run.get("status")) != "PASSED" or int(run.get("converged") or 0) != 1:
        add("run_not_passed", "FAILED", run_id=run.get("run_id"), status=run.get("status"), converged=run.get("converged"))

    recorded_dir = run.get("artifact_dir")
    artifact_dir = resolve_recorded_path(recorded_dir, root)
    if artifact_dir is None or not artifact_dir.exists():
        add("artifact_dir_missing", "UNVERIFIED", recorded_artifact_dir=recorded_dir)
        return info
    info["raw_json_dir"] = str(artifact_dir)

    raw_path, loc_err = _locate_raw_json(artifact_dir, str(run.get("run_id")))
    if raw_path is None:
        add(loc_err or "raw_json_missing", "UNVERIFIED", artifact_dir=str(artifact_dir))
        return info
    info["raw_json"] = str(raw_path)
    try:
        raw = load_json(raw_path)
        if not isinstance(raw, dict):
            raise ValueError("raw JSON top-level is not an object")
    except Exception as exc:
        add("raw_json_invalid", "FAILED", path=str(raw_path), detail=f"{type(exc).__name__}: {exc}")
        return info

    info["raw_status"] = raw.get("status")
    if str(raw.get("status")) != "PASSED" or raw.get("converged") is not True:
        add("raw_not_passed", "FAILED", raw_status=raw.get("status"), raw_converged=raw.get("converged"))

    required_sections = ("coupon", "metrics", "analytical", "via_currents_a", "artifacts")
    missing_sections = [k for k in required_sections if k not in raw]
    if missing_sections:
        add("raw_json_incomplete", "UNVERIFIED", missing_fields=missing_sections)
        return info

    try:
        rec = recompute_femm_metrics(raw)
    except Exception as exc:
        add("femm_recompute_error", "FAILED", detail=f"{type(exc).__name__}: {exc}")
        return info

    info["k_geom_recomputed"] = rec["geometry_factor_total"]
    info["kcl_via_residual_recomputed"] = rec["kcl_via_residual_rel"]
    raw_metrics = raw.get("metrics") or {}
    coupon = raw.get("coupon") or {}

    # via count must match coupon rows*cols and holes
    n_vias_expected = None
    if _is_number(coupon.get("n_rows")) and _is_number(coupon.get("n_cols")):
        n_vias_expected = int(round(float(coupon["n_rows"]) * float(coupon["n_cols"])))
    if n_vias_expected is not None and int(round(rec["n_vias"])) != n_vias_expected:
        add(
            "via_count_mismatch",
            "FAILED",
            via_currents_count=int(round(rec["n_vias"])),
            coupon_n_vias=n_vias_expected,
        )
    if isinstance(raw.get("holes"), list) and len(raw["holes"]) > 0 and len(raw["holes"]) != int(round(rec["n_vias"])):
        add("holes_count_mismatch", "FAILED", holes_count=len(raw["holes"]), via_currents_count=int(round(rec["n_vias"])))

    # KCL / current residuals must be small and match recorded values
    if not (rec["kcl_via_residual_rel"] <= KCL_RESIDUAL_TOL):
        add(
            "kcl_residual_exceeds_tolerance",
            "FAILED",
            kcl_via_residual_recomputed=rec["kcl_via_residual_rel"],
            tolerance=KCL_RESIDUAL_TOL,
        )
    if not (rec["i_in_residual_rel"] <= KCL_RESIDUAL_TOL):
        add(
            "i_in_residual_exceeds_tolerance",
            "FAILED",
            i_in_residual_recomputed=rec["i_in_residual_rel"],
            tolerance=KCL_RESIDUAL_TOL,
        )

    essential = ("sum_via_current_a", "kcl_via_residual_rel", "geometry_factor_total")
    for key in essential:
        if key not in raw_metrics:
            add("femm_metric_missing", "UNVERIFIED", metric=key)
    for key in FEMM_METRIC_COMPARE_KEYS:
        if key not in raw_metrics:
            continue
        if key not in rec:
            continue
        recorded_val = raw_metrics.get(key)
        if not values_close(recorded_val, rec[key]):
            add(
                "femm_metric_mismatch",
                "FAILED",
                metric=key,
                recorded=recorded_val,
                recomputed=rec[key],
                abs_diff=(abs(float(recorded_val) - float(rec[key])) if (_is_number(recorded_val) and math.isfinite(float(recorded_val)) and math.isfinite(float(rec[key]))) else None),
            )

    # DB target_value consistency with raw metrics and with per-via KCL recompute
    try:
        db_target = float(sample.get("target_value"))
    except (TypeError, ValueError):
        db_target = float("nan")
    raw_k = raw_metrics.get("geometry_factor_total")
    k_from_raw = float(raw_k) if _is_number(raw_k) else float("nan")
    info["target_value_db"] = db_target if math.isfinite(db_target) else None
    info["k_geom_raw_metric"] = k_from_raw if math.isfinite(k_from_raw) else None
    info["target_abs_diff"] = abs(db_target - rec["geometry_factor_total"]) if math.isfinite(db_target) else None
    if not values_close(db_target, rec["geometry_factor_total"]):
        add(
            "target_value_mismatch",
            "FAILED",
            target_value=db_target if math.isfinite(db_target) else None,
            recomputed_k_geom=rec["geometry_factor_total"],
            raw_k_geom=k_from_raw if math.isfinite(k_from_raw) else None,
        )
    if math.isfinite(k_from_raw) and not values_close(k_from_raw, rec["geometry_factor_total"]):
        add("raw_k_geom_mismatch", "FAILED", raw_k_geom=k_from_raw, recomputed_k_geom=rec["geometry_factor_total"])

    # raw coupon params vs sample params stored in DB
    params = sample.get("params")
    if isinstance(params, dict):
        param_mismatches = []
        for coupon_key, param_key, scale in COUPON_TO_PARAM:
            if coupon_key not in coupon or param_key not in params or params.get(param_key) is None:
                continue
            cv, pv = coupon.get(coupon_key), params.get(param_key)
            if scale is None:
                if str(cv) != str(pv):
                    param_mismatches.append({"param": param_key, "coupon": cv, "sample": pv})
            else:
                try:
                    if not values_close(float(cv) * scale, float(pv)):
                        param_mismatches.append({"param": param_key, "coupon": cv, "sample": pv, "scale": scale})
                except (TypeError, ValueError):
                    param_mismatches.append({"param": param_key, "coupon": cv, "sample": pv, "reason": "non_numeric"})
        if param_mismatches:
            add("coupon_params_mismatch", "FAILED", mismatches=param_mismatches)
    else:
        add("sample_params_invalid", "UNVERIFIED")

    # original .fec / .anc hashes
    artifacts = raw.get("artifacts") or {}
    info["artifacts_hashed"] = 0
    for label, path_key, hash_key in (
        ("fec", "femm_input", "femm_input_sha256"),
        ("anc", "femm_solution", "femm_solution_sha256"),
    ):
        recorded_path = artifacts.get(path_key)
        recorded_hash = artifacts.get(hash_key)
        if not recorded_hash:
            add("artifact_hash_missing", "UNVERIFIED", artifact=label, path=recorded_path)
            continue
        file_path = resolve_recorded_path(recorded_path, root, base_dir=raw_path.parent)
        if file_path is None or not file_path.exists() or not file_path.is_file():
            add("artifact_file_missing", "UNVERIFIED", artifact=label, recorded_path=recorded_path)
            continue
        if file_path.stat().st_size <= 0:
            add("artifact_file_empty", "FAILED", artifact=label, path=str(file_path))
        try:
            actual_hash = sha256_file(file_path)
        except Exception as exc:
            add("artifact_hash_read_error", "UNVERIFIED", artifact=label, path=str(file_path), detail=repr(exc))
            continue
        info["artifacts_hashed"] += 1
        if str(recorded_hash).lower() != actual_hash.lower():
            add(
                "artifact_sha256_mismatch",
                "FAILED",
                artifact=label,
                path=str(file_path),
                recorded_sha256=recorded_hash,
                actual_sha256=actual_hash,
            )

    info["verified"] = len(problems) == start_problem_count
    return info


def audit_femm(root: Path, samples: list[dict[str, Any]] | None, runs: dict[str, dict[str, Any]] | None, db_error: str | None) -> dict[str, Any]:
    title = "FEMM L2 raw artifact recompute (KCL/k_geom/target_value) and .fec/.anc SHA-256"
    if samples is None or runs is None:
        return _db_unavailable_item("femm_l2_recompute", title, db_error or "database unavailable")

    problems: list[dict[str, Any]] = []
    femm_samples = [s for s in samples if str(s.get("tier")) == "L2_FEMM_2D"]
    per_sample: list[dict[str, Any]] = []
    max_kcl = 0.0
    max_target_diff = 0.0
    target_diff_known = True
    total_hashed = 0
    hash_mismatches = 0
    for sample in femm_samples:
        run = runs.get(str(sample.get("run_id")))
        info = _check_one_femm_sample(root, sample, run, problems)
        per_sample.append(info)
        if info.get("kcl_via_residual_recomputed") is not None:
            max_kcl = max(max_kcl, float(info["kcl_via_residual_recomputed"]))
        if info.get("target_abs_diff") is not None:
            max_target_diff = max(max_target_diff, float(info["target_abs_diff"]))
        else:
            target_diff_known = False
        total_hashed += int(info.get("artifacts_hashed", 0))
    hash_mismatches = sum(1 for p in problems if p.get("code") == "artifact_sha256_mismatch")
    failed_samples = [p["sample_id"] for p in per_sample if not p.get("verified")]
    verified_count = sum(1 for p in per_sample if p.get("verified"))

    if not femm_samples:
        problems.append(problem("no_femm_l2_samples", "UNVERIFIED", detail="no samples with tier=L2_FEMM_2D found"))

    failed_problem_count = sum(1 for p in problems if p["severity"] == "FAILED")
    unverified_problem_count = sum(1 for p in problems if p["severity"] == "UNVERIFIED")
    observed = {
        "femm_l2_sample_count": len(femm_samples),
        "verified_sample_count": verified_count,
        "problem_sample_count": len(set(failed_samples)),
        "max_kcl_via_residual_recomputed": max_kcl if femm_samples else None,
        "max_abs_target_value_diff": (max_target_diff if target_diff_known and femm_samples else None),
        "artifact_files_hashed": total_hashed,
        "artifact_hash_mismatches": hash_mismatches,
        "failed_samples": sorted({str(x) for x in failed_samples}),
        "samples": per_sample,
    }
    evidence = (
        f"L2 FEMM samples={len(femm_samples)}; verified={verified_count}; "
        f"problems={failed_problem_count} FAILED/{unverified_problem_count} UNVERIFIED; "
        f"max_recomputed_kcl_residual={max_kcl:.3e}; "
        f"max_abs_target_diff={max_target_diff:.3e}; "
        f"artifact_files_hashed={total_hashed}; hash_mismatches={hash_mismatches}"
    )
    return make_item("femm_l2_recompute", title, problems, observed, evidence)


# ---------------------------------------------------------------------------
# Model release status / evaluation recomputation
# ---------------------------------------------------------------------------
def _check_model_split(
    *,
    artifact_dir: Path,
    model: dict[str, Any],
    meta: dict[str, Any] | None,
    meta_domain: dict[str, Any] | None,
    feature_names: list[str] | None,
    raw_domain: dict[str, dict[str, float]] | None,
    raw_tol: float,
    split: str,
    filename: str,
    metrics_key: str,
    preds_key: str,
    app_key: str,
    coverage_required_fields: bool,
    samples_by_id: dict[str, dict[str, Any]],
    samples_by_split_ids: set[str],
    problems: list[dict[str, Any]],
) -> dict[str, Any]:
    """Audit one evaluation artifact (TEST or VERIFY2) for one released model."""
    prefix = split.lower()
    obs: dict[str, Any] = {"split": split, "file": filename, "present": False}
    path = artifact_dir / filename
    if not path.exists():
        problems.append(
            problem(
                f"{prefix}_evaluation_missing",
                "UNVERIFIED",
                split=split,
                path=str(path),
                detail=f"missing {filename}",
            )
        )
        return obs
    obs["present"] = True
    obs["path"] = str(path)
    try:
        ev = load_json(path)
        if not isinstance(ev, dict):
            raise ValueError("top-level JSON is not an object")
    except Exception as exc:
        problems.append(problem(f"{prefix}_evaluation_invalid", "FAILED", split=split, path=str(path), detail=repr(exc)))
        return obs

    # identity fields
    for key in ("model_id", "version"):
        if key in ev and str(ev[key]) != str(model.get(key)):
            problems.append(
                problem(
                    f"{prefix}_evaluation_identity_mismatch",
                    "FAILED",
                    split=split,
                    field=key,
                    evaluation_value=ev[key],
                    db_value=model.get(key),
                )
            )
    if "model_id" not in ev or "version" not in ev:
        missing_id = [k for k in ("model_id", "version") if k not in ev]
        problems.append(problem(f"{prefix}_evaluation_identity_missing", "UNVERIFIED", split=split, missing=missing_id))
    if split == "VERIFY2":
        if ev.get("split") != "VERIFY2":
            problems.append(
                problem(
                    "verify2_split_field_mismatch",
                    "FAILED",
                    recorded_split=ev.get("split"),
                )
            )

    preds = ev.get(preds_key)
    if not isinstance(preds, list) or not preds:
        problems.append(
            problem(
                f"{prefix}_predictions_missing",
                "UNVERIFIED",
                split=split,
                field=preds_key,
                detail="predictions list missing or empty",
            )
        )
        preds = None
    else:
        obs["prediction_count"] = len(preds)

    # ---- metrics recomputation from predictions ----
    stored_metrics = ev.get(metrics_key)
    if not isinstance(stored_metrics, dict):
        problems.append(
            problem(f"{prefix}_metrics_missing", "UNVERIFIED", split=split, field=metrics_key, detail="metrics dict missing")
        )
    if preds is not None:
        try:
            recomputed = metrics_from_predictions(preds)
        except Exception as exc:
            problems.append(problem(f"{prefix}_predictions_invalid", "FAILED", split=split, detail=repr(exc)))
        else:
            obs["metrics_recomputed"] = recomputed
            if isinstance(stored_metrics, dict):
                mism = compare_metrics(stored_metrics, recomputed)
                if mism:
                    problems.append(
                        problem(
                            f"{prefix}_metrics_mismatch",
                            "FAILED",
                            split=split,
                            tolerances={"abs": ABS_METRIC_TOL, "rel": REL_METRIC_TOL},
                            mismatches=mism,
                        )
                    )
                obs["metrics_match"] = not mism
                obs["metrics_mismatches"] = mism
                if not mism:
                    max_abs = max(
                        (
                            abs(float(stored_metrics[k]) - float(recomputed[k]))
                            for k in METRIC_KEYS
                            if k != "n" and _is_number(stored_metrics.get(k)) and math.isfinite(float(stored_metrics[k])) and recomputed.get(k) is not None and math.isfinite(float(recomputed[k]))
                        ),
                        default=0.0,
                    )
                    obs["max_metric_abs_diff"] = max_abs

    # ---- per-prediction checks vs DB samples ----
    app = ev.get(app_key)
    if not isinstance(app, dict):
        problems.append(
            problem(f"{prefix}_applicability_missing", "UNVERIFIED", split=split, field=app_key, detail="applicability dict missing")
        )
        app = {}
    stored_in = app.get("in_domain") if isinstance(app.get("in_domain"), list) else None
    if stored_in is None:
        problems.append(problem(f"{prefix}_applicability_in_domain_missing", "UNVERIFIED", split=split))

    if preds is not None:
        sid_list = [str(p.get("sample_id")) if isinstance(p, dict) else "" for p in preds]
        obs["prediction_sample_ids"] = sid_list
        if stored_in is not None and len(stored_in) != len(preds):
            problems.append(
                problem(
                    f"{prefix}_in_domain_length_mismatch",
                    "FAILED",
                    split=split,
                    in_domain_length=len(stored_in),
                    prediction_count=len(preds),
                )
            )
        db_sample_errors: list[str] = []
        for p in preds:
            if not isinstance(p, dict):
                problems.append(problem(f"{prefix}_prediction_invalid", "FAILED", split=split, detail="prediction entry is not an object"))
                continue
            sid = str(p.get("sample_id"))
            sample = samples_by_id.get(sid)
            if sample is None:
                problems.append(
                    problem(f"{prefix}_prediction_sample_missing", "FAILED", split=split, sample_id=sid, detail="sample_id not found in SQLite samples")
                )
                db_sample_errors.append(sid)
                continue
            if str(sample.get("split")) != split:
                problems.append(
                    problem(
                        f"{prefix}_prediction_split_mismatch",
                        "FAILED",
                        sample_id=sid,
                        expected_split=split,
                        db_split=sample.get("split"),
                    )
                )
            if sample.get("target_name") != model.get("target_name"):
                problems.append(
                    problem(
                        f"{prefix}_prediction_target_mismatch",
                        "FAILED",
                        sample_id=sid,
                        model_target=model.get("target_name"),
                        sample_target=sample.get("target_name"),
                    )
                )
            actual = p.get("actual")
            target = sample.get("target_value")
            if not values_close(actual, target):
                problems.append(
                    problem(
                        f"{prefix}_prediction_actual_mismatch",
                        "FAILED",
                        sample_id=sid,
                        prediction_actual=actual,
                        db_target_value=target,
                    )
                )
            predicted = p.get("predicted")
            if _is_number(actual) and _is_number(predicted):
                abs_err = abs(float(predicted) - float(actual))
                rel_err = abs_err / max(abs(float(actual)), 1e-15) * 100.0
                if "abs_error" in p and not values_close(p["abs_error"], abs_err):
                    problems.append(
                        problem(
                            f"{prefix}_prediction_error_mismatch",
                            "FAILED",
                            sample_id=sid,
                            field="abs_error",
                            recorded=p["abs_error"],
                            recomputed=abs_err,
                        )
                    )
                if "rel_error_pct" in p and not values_close(p["rel_error_pct"], rel_err):
                    problems.append(
                        problem(
                            f"{prefix}_prediction_error_mismatch",
                            "FAILED",
                            sample_id=sid,
                            field="rel_error_pct",
                            recorded=p["rel_error_pct"],
                            recomputed=rel_err,
                        )
                    )
            else:
                problems.append(
                    problem(f"{prefix}_prediction_values_invalid", "FAILED", sample_id=sid, actual=actual, predicted=predicted)
                )
            design = p.get("design")
            if isinstance(design, dict):
                sample_params = sample.get("params")
                if not isinstance(sample_params, dict):
                    problems.append(problem(f"{prefix}_prediction_sample_params_invalid", "UNVERIFIED", sample_id=sid))
                else:
                    design_mismatch = []
                    for key, val in design.items():
                        if key not in sample_params:
                            continue
                        db_val = sample_params[key]
                        if _is_number(val) and _is_number(db_val):
                            ok = values_close(val, db_val, abs_tol=1e-9, rel_tol=1e-6)
                        else:
                            ok = val == db_val
                        if not ok:
                            design_mismatch.append({"field": key, "prediction": val, "db": db_val})
                    if design_mismatch:
                        problems.append(
                            problem(f"{prefix}_prediction_design_mismatch", "FAILED", sample_id=sid, mismatches=design_mismatch)
                        )
        obs["prediction_db_sample_errors"] = db_sample_errors

        # expected sample set for this split (all DB samples of the model target)
        expected_ids = samples_by_split_ids
        pred_ids = set(sid_list)
        missing_ids = sorted(expected_ids - pred_ids)
        extra_ids = sorted(pred_ids - expected_ids)
        obs["db_split_sample_ids"] = sorted(expected_ids)
        if missing_ids:
            problems.append(
                problem(
                    f"{prefix}_sample_set_incomplete",
                    "FAILED",
                    split=split,
                    missing_sample_ids=missing_ids,
                    detail="DB samples in this split are not covered by the evaluation artifact",
                )
            )
        if extra_ids:
            problems.append(
                problem(
                    f"{prefix}_sample_set_unexpected",
                    "FAILED",
                    split=split,
                    extra_sample_ids=extra_ids,
                    detail="evaluation predictions contain samples not in this DB split",
                )
            )

    # ---- domain coverage: stored fields + independent recomputation ----
    n_pred = len(preds) if preds is not None else 0
    stored_in_list = [bool(x) for x in stored_in] if stored_in is not None else None
    if stored_in_list is not None:
        stored_coverage_from_list = (sum(1 for x in stored_in_list if x) / len(stored_in_list)) if stored_in_list else 0.0
        obs["domain_coverage_from_in_domain"] = stored_coverage_from_list
        if n_pred == 0 or not all(stored_in_list) or stored_coverage_from_list < 1.0 - 1e-12:
            problems.append(
                problem(
                    f"{prefix}_domain_coverage_incomplete",
                    "FAILED",
                    split=split,
                    source="stored_in_domain",
                    domain_coverage=stored_coverage_from_list,
                    out_of_domain_sample_ids=[sid for sid, ok in zip(obs.get("prediction_sample_ids", []), stored_in_list) if not ok],
                )
            )

    if coverage_required_fields:
        for field, expected in (
            ("all_in_domain", True),
            ("domain_coverage", 1.0),
            ("n_in_domain", n_pred),
            ("n_out_of_domain", 0),
        ):
            if field not in ev:
                problems.append(problem(f"{prefix}_coverage_field_missing", "UNVERIFIED", split=split, field=field))
                continue
            val = ev.get(field)
            if field == "domain_coverage":
                ok = _is_number(val) and values_close(val, expected, abs_tol=1e-9, rel_tol=1e-6)
            elif field == "all_in_domain":
                ok = val is True
            else:
                ok = _is_number(val) and int(val) == int(expected)
            if not ok:
                problems.append(
                    problem(
                        f"{prefix}_coverage_field_inconsistent",
                        "FAILED",
                        split=split,
                        field=field,
                        recorded=val,
                        expected=expected,
                    )
                )
        obs["stored_domain_coverage"] = ev.get("domain_coverage")
        obs["stored_all_in_domain"] = ev.get("all_in_domain")
        obs["stored_n_in_domain"] = ev.get("n_in_domain")
        obs["stored_n_out_of_domain"] = ev.get("n_out_of_domain")
        if "domain_coverage" in ev and "n_in_domain" in ev and n_pred:
            if _is_number(ev.get("domain_coverage")) and _is_number(ev.get("n_in_domain")):
                if not values_close(ev["domain_coverage"], int(ev["n_in_domain"]) / n_pred, abs_tol=1e-9, rel_tol=1e-6):
                    problems.append(
                        problem(
                            f"{prefix}_coverage_count_inconsistent",
                            "FAILED",
                            split=split,
                            domain_coverage=ev.get("domain_coverage"),
                            n_in_domain=ev.get("n_in_domain"),
                            n_predictions=n_pred,
                        )
                    )

    recompute_possible = (
        preds is not None
        and isinstance(meta_domain, dict)
        and feature_names is not None
        and raw_domain
    )
    if not recompute_possible:
        missing_bits = []
        if not isinstance(meta_domain, dict):
            missing_bits.append("metadata applicability_domain")
        if feature_names is None:
            missing_bits.append("feature_names")
        if not raw_domain:
            missing_bits.append("raw_param_domain")
        problems.append(
            problem(
                f"{prefix}_domain_recompute_unavailable",
                "UNVERIFIED",
                split=split,
                missing=missing_bits,
            )
        )
        return obs

    try:
        query_params: list[dict[str, Any]] = []
        query_sids: list[str] = []
        missing_db_params = False
        for p in preds:
            sid = str(p.get("sample_id")) if isinstance(p, dict) else ""
            sample = samples_by_id.get(sid)
            if sample is None or not isinstance(sample.get("params"), dict):
                missing_db_params = True
                continue
            query_params.append(sample["params"])
            query_sids.append(sid)
        if missing_db_params:
            problems.append(
                problem(
                    f"{prefix}_domain_recompute_incomplete",
                    "UNVERIFIED",
                    split=split,
                    detail="some predictions lack DB sample params for domain recomputation",
                )
            )
        if not query_params:
            return obs
        feat_res = compute_feature_domain(meta_domain, feature_names, query_params)
        raw_res = compute_raw_domain_check(raw_domain, query_params, abs_tol=raw_tol)
    except Exception as exc:
        problems.append(problem(f"{prefix}_domain_recompute_error", "FAILED", split=split, detail=f"{type(exc).__name__}: {exc}"))
        return obs

    feature_in_re = [r["in_domain"] for r in feat_res["results"]]
    feature_z_re = [r["outside_z"] for r in feat_res["results"]]
    feature_outside_re = [r["outside_features"] for r in feat_res["results"]]
    raw_in_re = [r["in_domain"] for r in raw_res]
    raw_outside_re = [r["outside"] for r in raw_res]
    combined_in_re = [bool(f and r) for f, r in zip(feature_in_re, raw_in_re)]
    coverage_re = sum(1 for x in combined_in_re if x) / len(combined_in_re)
    obs["domain_recomputed"] = {
        "n": len(query_sids),
        "sample_ids": query_sids,
        "feature_in_domain": feature_in_re,
        "feature_outside_z": feature_z_re,
        "feature_outside_features": feature_outside_re,
        "raw_param_in_domain": raw_in_re,
        "raw_param_outside": raw_outside_re,
        "combined_in_domain": combined_in_re,
        "domain_coverage": coverage_re,
        "out_of_domain_sample_ids": [sid for sid, ok in zip(query_sids, combined_in_re) if not ok],
    }

    # compare stored feature-domain fields with recomputation
    if "outside_z" in app and isinstance(app.get("outside_z"), list) and len(app["outside_z"]) == len(query_sids):
        z_mismatch = []
        for sid, stored_z, rec_z in zip(query_sids, app["outside_z"], feature_z_re):
            if not values_close(stored_z, rec_z, abs_tol=1e-9, rel_tol=1e-6):
                z_mismatch.append({"sample_id": sid, "recorded": stored_z, "recomputed": rec_z})
        if z_mismatch:
            problems.append(problem(f"{prefix}_feature_outside_z_recompute_mismatch", "FAILED", split=split, mismatches=z_mismatch))
    if "outside_features" in app and isinstance(app.get("outside_features"), list) and len(app["outside_features"]) == len(query_sids):
        of_mismatch = []
        for sid, stored_of, rec_of in zip(query_sids, app["outside_features"], feature_outside_re):
            if sorted(map(str, stored_of)) != sorted(map(str, rec_of)):
                of_mismatch.append({"sample_id": sid, "recorded": stored_of, "recomputed": rec_of})
        if of_mismatch:
            problems.append(problem(f"{prefix}_feature_outside_features_recompute_mismatch", "FAILED", split=split, mismatches=of_mismatch))

    stored_feature_in = app.get("feature_in_domain")
    stored_raw_in = app.get("raw_param_in_domain")
    new_format = stored_feature_in is not None or stored_raw_in is not None
    if stored_feature_in is not None and isinstance(stored_feature_in, list) and len(stored_feature_in) == len(query_sids):
        mism = [
            {"sample_id": sid, "recorded": bool(a), "recomputed": bool(b)}
            for sid, a, b in zip(query_sids, stored_feature_in, feature_in_re)
            if bool(a) != bool(b)
        ]
        if mism:
            problems.append(problem(f"{prefix}_feature_domain_recompute_mismatch", "FAILED", split=split, mismatches=mism))
    if stored_raw_in is not None and isinstance(stored_raw_in, list) and len(stored_raw_in) == len(query_sids):
        mism = [
            {"sample_id": sid, "recorded": bool(a), "recomputed": bool(b)}
            for sid, a, b in zip(query_sids, stored_raw_in, raw_in_re)
            if bool(a) != bool(b)
        ]
        if mism:
            problems.append(problem(f"{prefix}_raw_domain_recompute_mismatch", "FAILED", split=split, mismatches=mism))
    if "raw_param_outside" in app and isinstance(app.get("raw_param_outside"), list) and len(app["raw_param_outside"]) == len(query_sids):
        mism = [
            {"sample_id": sid, "recorded": stored_o, "recomputed": rec_o}
            for sid, stored_o, rec_o in zip(query_sids, app["raw_param_outside"], raw_outside_re)
            if sorted(map(str, stored_o)) != sorted(map(str, rec_o))
        ]
        if mism:
            problems.append(problem(f"{prefix}_raw_outside_recompute_mismatch", "FAILED", split=split, mismatches=mism))

    # compare stored in_domain with recomputed (feature-only for legacy format, combined for new)
    if stored_in_list is not None and len(stored_in_list) == len(query_sids):
        target_in = combined_in_re if new_format else feature_in_re
        mism = [
            {"sample_id": sid, "recorded": bool(a), "recomputed": bool(b)}
            for sid, a, b in zip(query_sids, stored_in_list, target_in)
            if bool(a) != bool(b)
        ]
        if mism:
            code = f"{prefix}_in_domain_recompute_mismatch"
            problems.append(problem(code, "FAILED", split=split, compared_to=("combined" if new_format else "feature_only"), mismatches=mism))

    # effective feature scale consistency
    if "feature_scale_effective" in app and isinstance(app["feature_scale_effective"], dict):
        scale_mismatch = []
        for name, rec_scale in feat_res["feature_scale_effective"].items():
            if name in app["feature_scale_effective"] and not values_close(app["feature_scale_effective"][name], rec_scale, abs_tol=1e-9, rel_tol=1e-6):
                scale_mismatch.append({"feature": name, "recorded": app["feature_scale_effective"][name], "recomputed": rec_scale})
        if scale_mismatch:
            problems.append(problem(f"{prefix}_feature_scale_recompute_mismatch", "FAILED", split=split, mismatches=scale_mismatch))

    # recomputed coverage must be 100%
    if combined_in_re and not all(combined_in_re):
        problems.append(
            problem(
                f"{prefix}_domain_coverage_incomplete",
                "FAILED",
                split=split,
                source="independent_recompute",
                domain_coverage=coverage_re,
                out_of_domain=[
                    {
                        "sample_id": sid,
                        "feature_in_domain": fi,
                        "raw_param_in_domain": ri,
                        "feature_outside_features": fo,
                        "raw_param_outside": ro,
                    }
                    for sid, fi, ri, fo, ro in zip(query_sids, feature_in_re, raw_in_re, feature_outside_re, raw_outside_re)
                    if not (fi and ri)
                ],
            )
        )
    if stored_in_list is not None and len(stored_in_list) == len(query_sids):
        stored_cov = sum(1 for x in stored_in_list if x) / len(stored_in_list)
        if not values_close(stored_cov, coverage_re, abs_tol=1e-9, rel_tol=1e-6):
            problems.append(
                problem(
                    f"{prefix}_domain_coverage_recompute_mismatch",
                    "FAILED",
                    split=split,
                    recorded_coverage=stored_cov,
                    recomputed_coverage=coverage_re,
                )
            )
    return obs


def _check_model_artifact_dir(recorded: str | None, root: Path, model: dict[str, Any]) -> Path:
    fallback = root / "artifacts" / "models" / str(model.get("model_id")) / str(model.get("version"))
    resolved = resolve_recorded_path(recorded, root, base_dir=fallback)
    if resolved is None:
        return fallback
    return resolved


def audit_models(
    root: Path,
    models: list[dict[str, Any]] | None,
    samples: list[dict[str, Any]] | None,
    db_error: str | None,
) -> dict[str, Any]:
    title = "RELEASED_RESEARCH models: status, TEST/VERIFY2 domain coverage and metric recomputation"
    if models is None or samples is None:
        return _db_unavailable_item("model_release_evaluation", title, db_error or "database unavailable")

    problems: list[dict[str, Any]] = []
    released = [m for m in models if str(m.get("status")) == "RELEASED_RESEARCH"]
    observed: dict[str, Any] = {
        "model_count": len(models),
        "model_statuses": {str(m.get("status")): sum(1 for x in models if str(x.get("status")) == str(m.get("status"))) for m in models},
        "released_model_count": len(released),
        "checked_models": [],
    }
    if not released:
        problems.append(problem("no_released_research_model", "UNVERIFIED", detail="no models with status RELEASED_RESEARCH"))

    samples_by_id = {str(s["sample_id"]): s for s in samples}
    # expected split sample sets per target
    samples_by_target_split: dict[tuple[str, str], set[str]] = {}
    for s in samples:
        samples_by_target_split.setdefault((str(s.get("target_name")), str(s.get("split"))), set()).add(str(s["sample_id"]))

    for model in released:
        mref = f"{model.get('model_id')}:{model.get('version')}"
        model_problems: list[dict[str, Any]] = []
        mobs: dict[str, Any] = {
            "model": mref,
            "model_id": model.get("model_id"),
            "version": model.get("version"),
            "status": model.get("status"),
            "target_name": model.get("target_name"),
            "model_type": model.get("model_type"),
            "artifact_dir": None,
            "splits": {},
        }
        artifact_dir = _check_model_artifact_dir(model.get("artifact_dir"), root, model)
        mobs["artifact_dir"] = str(artifact_dir)
        if not artifact_dir.exists() or not artifact_dir.is_dir():
            model_problems.append(
                problem(
                    "model_artifact_dir_missing",
                    "UNVERIFIED",
                    model=mref,
                    artifact_dir=str(artifact_dir),
                )
            )
            problems.extend(model_problems)
            mobs["status"] = status_from_problems(model_problems)
            mobs["problems"] = model_problems
            observed["checked_models"].append(mobs)
            continue

        meta: dict[str, Any] | None = None
        meta_path = artifact_dir / "metadata.json"
        if not meta_path.exists():
            model_problems.append(problem("metadata_missing", "UNVERIFIED", model=mref, path=str(meta_path)))
        else:
            try:
                loaded_meta = load_json(meta_path)
                if not isinstance(loaded_meta, dict):
                    raise ValueError("metadata top-level is not an object")
                meta = loaded_meta
            except Exception as exc:
                model_problems.append(problem("metadata_invalid", "FAILED", model=mref, path=str(meta_path), detail=repr(exc)))
                meta = None

        feature_names: list[str] | None = None
        meta_domain: dict[str, Any] | None = None
        raw_domain: dict[str, dict[str, float]] | None = None
        raw_tol = 1e-9
        if meta is not None:
            mobs["metadata_path"] = str(meta_path)
            for key in ("model_id", "version", "target_name", "model_type", "data_hash"):
                if key in meta and str(meta[key]) != str(model.get(key)):
                    model_problems.append(
                        problem(
                            "metadata_db_mismatch",
                            "FAILED",
                            model=mref,
                            field=key,
                            metadata_value=meta[key],
                            db_value=model.get(key),
                        )
                    )
            fn = meta.get("feature_names")
            if isinstance(fn, list) and fn and all(isinstance(x, str) for x in fn):
                feature_names = list(fn)
            else:
                model_problems.append(problem("metadata_feature_names_missing", "UNVERIFIED", model=mref))
            ad = meta.get("applicability_domain")
            if isinstance(ad, dict) and isinstance(ad.get("feature_min"), dict) and isinstance(ad.get("feature_max"), dict) and isinstance(ad.get("feature_std"), dict):
                meta_domain = ad
            else:
                model_problems.append(problem("metadata_applicability_domain_missing", "UNVERIFIED", model=mref))

            # derive feature stats + raw domain from training rows stored in DB
            train_ids = meta.get("training_sample_ids")
            if not isinstance(train_ids, list) or not train_ids:
                model_problems.append(problem("metadata_training_sample_ids_missing", "UNVERIFIED", model=mref))
                train_samples = []
            else:
                train_samples = [samples_by_id.get(str(sid)) for sid in train_ids]
                missing_train = [str(sid) for sid, s in zip(train_ids, train_samples) if s is None or not isinstance(s.get("params"), dict)]
                if missing_train:
                    model_problems.append(
                        problem(
                            "training_samples_missing_in_db",
                            "UNVERIFIED",
                            model=mref,
                            missing_sample_ids=missing_train,
                        )
                    )
            valid_train_params = [s["params"] for s in train_samples if s is not None and isinstance(s.get("params"), dict)]
            if meta_domain is not None and feature_names is not None and valid_train_params:
                try:
                    derived = feature_domain_stats(valid_train_params, feature_names)
                except Exception as exc:
                    model_problems.append(problem("feature_domain_derivation_error", "FAILED", model=mref, detail=repr(exc)))
                else:
                    mism = []
                    for stat in ("feature_min", "feature_max", "feature_mean", "feature_std"):
                        for name in feature_names:
                            mv = meta_domain.get(stat, {}).get(name) if isinstance(meta_domain.get(stat), dict) else None
                            dv = derived[stat].get(name)
                            if not values_close(mv, dv):
                                mism.append({"stat": stat, "feature": name, "metadata": mv, "derived_from_training": dv})
                    if mism:
                        model_problems.append(
                            problem(
                                "domain_bounds_metadata_mismatch",
                                "FAILED",
                                model=mref,
                                detail="metadata feature bounds do not match training samples in SQLite",
                                mismatches=mism[:20],
                            )
                        )
                    mobs["feature_domain_from_training"] = derived

            # raw parameter domain metadata / training derivation
            try:
                stored_raw, raw_tol = extract_raw_domain(meta)
            except Exception as exc:
                model_problems.append(problem("raw_domain_metadata_invalid", "FAILED", model=mref, detail=repr(exc)))
                stored_raw = None
            derived_raw = raw_param_domain_from_training(valid_train_params) if valid_train_params else None
            if stored_raw and derived_raw:
                mism = []
                for name in sorted(set(stored_raw) | set(derived_raw)):
                    sb = stored_raw.get(name)
                    db_ = derived_raw.get(name)
                    if sb is None or db_ is None:
                        mism.append({"param": name, "metadata": sb, "derived_from_training": db_})
                    elif not (values_close(sb.get("min"), db_.get("min"), abs_tol=1e-9, rel_tol=1e-6) and values_close(sb.get("max"), db_.get("max"), abs_tol=1e-9, rel_tol=1e-6)):
                        mism.append({"param": name, "metadata": sb, "derived_from_training": db_})
                if mism:
                    model_problems.append(problem("raw_domain_metadata_mismatch", "FAILED", model=mref, mismatches=mism))
            raw_domain = stored_raw or derived_raw
            if not raw_domain and meta is not None:
                model_problems.append(problem("raw_param_domain_unavailable", "UNVERIFIED", model=mref))
            mobs["raw_param_domain"] = raw_domain
            mobs["raw_param_domain_source"] = (
                "metadata" if stored_raw else ("derived_from_training_samples" if derived_raw else None)
            )
            mobs["raw_param_abs_tol"] = raw_tol

        split_specs = (
            ("TEST", "evaluation.json", "test_metrics_independent", "test_predictions", "test_applicability", "test", False),
            ("VERIFY2", "evaluation_verify2.json", "metrics", "predictions", "applicability", "verify2", True),
        )
        for split, fname, metrics_key, preds_key, app_key, db_metrics_key, cov_fields in split_specs:
            split_obs = _check_model_split(
                artifact_dir=artifact_dir,
                model=model,
                meta=meta,
                meta_domain=meta_domain,
                feature_names=feature_names,
                raw_domain=raw_domain,
                raw_tol=raw_tol,
                split=split,
                filename=fname,
                metrics_key=metrics_key,
                preds_key=preds_key,
                app_key=app_key,
                coverage_required_fields=cov_fields,
                samples_by_id=samples_by_id,
                samples_by_split_ids=set(samples_by_target_split.get((str(model.get("target_name")), split), set())),
                problems=model_problems,
            )
            mobs["splits"][split] = split_obs

            # DB-side mirror metrics consistency
            if model.get("metrics_error"):
                model_problems.append(problem("db_metrics_json_invalid", "FAILED", model=mref, detail=model["metrics_error"]))
            elif isinstance(model.get("metrics"), dict):
                db_m = model["metrics"].get(db_metrics_key)
                eval_path = artifact_dir / fname
                if not isinstance(db_m, dict):
                    model_problems.append(
                        problem(
                            f"db_{db_metrics_key}_metrics_missing",
                            "UNVERIFIED",
                            model=mref,
                            metrics_key=db_metrics_key,
                        )
                    )
                elif eval_path.exists():
                    try:
                        ev = load_json(eval_path)
                        eval_m = ev.get(metrics_key) if isinstance(ev, dict) else None
                    except Exception:
                        eval_m = None
                    if isinstance(eval_m, dict):
                        mism = compare_metrics(db_m, eval_m)
                        if mism:
                            model_problems.append(
                                problem(
                                    f"db_{db_metrics_key}_metrics_mismatch",
                                    "FAILED",
                                    model=mref,
                                    detail="SQLite models.metrics_json mirrors a different metric set than the evaluation artifact",
                                    mismatches=mism,
                                )
                            )
                    else:
                        model_problems.append(
                            problem(f"db_{db_metrics_key}_metrics_uncomparable", "UNVERIFIED", model=mref)
                        )

        model_status = status_from_problems(model_problems)
        mobs["status"] = model_status
        mobs["problems"] = model_problems
        problems.extend(model_problems)
        observed["checked_models"].append(mobs)

    released_statuses = [m.get("status", "UNVERIFIED") for m in observed["checked_models"]]
    observed["released_model_statuses"] = {m["model"]: m.get("status") for m in observed["checked_models"]}
    if released:
        split_summaries = []
        for m in observed["checked_models"]:
            for split, sp in (m.get("splits") or {}).items():
                rec_cov = (sp.get("domain_recomputed") or {}).get("domain_coverage")
                split_summaries.append(f"{m['model']} {split}: coverage={rec_cov}")
        evidence = (
            f"released_models={len(released)}; statuses={observed['released_model_statuses']}; "
            + ("; ".join(split_summaries) if split_summaries else "no split evaluation available")
        )
    else:
        evidence = f"released_models=0 (models={len(models)}); nothing to verify"
    return make_item("model_release_evaluation", title, problems, observed, evidence)


# ---------------------------------------------------------------------------
# Delivery manifest + report image references
# ---------------------------------------------------------------------------
def extract_markdown_image_refs(text: str) -> list[str]:
    refs: list[str] = []
    for m in IMAGE_REF_RE.finditer(text):
        ref = m.group(1).strip()
        if ref.startswith("<") and ref.endswith(">"):
            ref = ref[1:-1].strip()
        if ref:
            refs.append(ref)
    return refs


def _is_external_ref(ref: str) -> bool:
    low = ref.lower()
    return low.startswith(("http://", "https://", "data:", "mailto:", "//", "#"))


def audit_manifest(
    root: Path,
    manifest_path: Path | None = None,
    report_paths: list[Path] | None = None,
) -> dict[str, Any]:
    title = "Delivery manifest file existence/SHA-256 and local report image references"
    manifest_path = Path(manifest_path) if manifest_path is not None else root / DEFAULT_MANIFEST_REL
    report_paths = list(report_paths) if report_paths is not None else [root / p for p in DEFAULT_REPORT_RELS]
    problems: list[dict[str, Any]] = []
    observed: dict[str, Any] = {
        "manifest_path": str(manifest_path),
        "manifest_exists": manifest_path.exists(),
        "manifest_entry_count": 0,
        "manifest_checked": 0,
        "manifest_missing": [],
        "manifest_mismatched": [],
        "manifest_size_mismatched": [],
        "report_images": [],
        "missing_report_images": [],
        "missing_reports": [],
    }
    manifest_files: dict[str, Any] | None = None
    if not manifest_path.exists():
        problems.append(problem("manifest_missing", "FAILED", path=str(manifest_path)))
    else:
        try:
            manifest = load_json(manifest_path)
            if not isinstance(manifest, dict) or not isinstance(manifest.get("files"), dict) or not manifest["files"]:
                raise ValueError("manifest must be an object with a non-empty 'files' mapping")
            manifest_files = manifest["files"]
            observed["manifest_generated_at"] = manifest.get("generated_at")
            observed["manifest_version"] = manifest.get("version")
            observed["manifest_entry_count"] = len(manifest_files)
        except Exception as exc:
            problems.append(problem("manifest_invalid", "FAILED", path=str(manifest_path), detail=f"{type(exc).__name__}: {exc}"))

    if manifest_files is not None:
        root_resolved = root.resolve()
        for rel, meta in manifest_files.items():
            if not isinstance(meta, dict):
                problems.append(problem("manifest_entry_invalid", "FAILED", path=str(rel), detail="entry is not an object"))
                continue
            rel_resolved = (root / str(rel)).resolve()
            try:
                rel_resolved.relative_to(root_resolved)
            except ValueError:
                problems.append(problem("manifest_path_escape", "FAILED", path=str(rel), detail="manifest entry escapes project root"))
                continue
            if not rel_resolved.exists() or not rel_resolved.is_file():
                observed["manifest_missing"].append(str(rel))
                continue
            observed["manifest_checked"] += 1
            actual_sha = sha256_file(rel_resolved)
            actual_size = rel_resolved.stat().st_size
            expected_sha = meta.get("sha256")
            if expected_sha is None or str(expected_sha).lower() != actual_sha:
                observed["manifest_mismatched"].append(
                    {"path": str(rel), "expected_sha256": expected_sha, "actual_sha256": actual_sha}
                )
            if "size_bytes" in meta and meta.get("size_bytes") is not None:
                try:
                    if int(meta["size_bytes"]) != actual_size:
                        observed["manifest_size_mismatched"].append(
                            {"path": str(rel), "expected_size_bytes": meta.get("size_bytes"), "actual_size_bytes": actual_size}
                        )
                except (TypeError, ValueError):
                    observed["manifest_size_mismatched"].append(
                        {"path": str(rel), "expected_size_bytes": meta.get("size_bytes"), "actual_size_bytes": actual_size}
                    )
        if observed["manifest_missing"]:
            problems.append(
                problem(
                    "manifest_files_missing",
                    "FAILED",
                    count=len(observed["manifest_missing"]),
                    paths=observed["manifest_missing"],
                )
            )
        if observed["manifest_mismatched"]:
            problems.append(
                problem(
                    "manifest_sha256_mismatch",
                    "FAILED",
                    count=len(observed["manifest_mismatched"]),
                    entries=observed["manifest_mismatched"],
                )
            )
        if observed["manifest_size_mismatched"]:
            problems.append(
                problem(
                    "manifest_size_mismatch",
                    "FAILED",
                    count=len(observed["manifest_size_mismatched"]),
                    entries=observed["manifest_size_mismatched"],
                )
            )

    # local image references in the report markdown
    for report_path in report_paths:
        report_path = Path(report_path)
        robj = {"report": str(report_path), "exists": report_path.exists(), "refs": []}
        if not report_path.exists() or not report_path.is_file():
            observed["missing_reports"].append(str(report_path))
            problems.append(problem("report_missing", "UNVERIFIED", path=str(report_path)))
            observed["report_images"].append(robj)
            continue
        try:
            text = report_path.read_text(encoding="utf-8")
        except Exception as exc:
            problems.append(problem("report_unreadable", "UNVERIFIED", path=str(report_path), detail=repr(exc)))
            observed["report_images"].append(robj)
            continue
        for ref in extract_markdown_image_refs(text):
            if _is_external_ref(ref):
                robj["refs"].append({"ref": ref, "external": True})
                continue
            clean_ref = unquote(ref.split("#", 1)[0].split("?", 1)[0])
            target = Path(clean_ref)
            resolved = target if target.is_absolute() else (report_path.parent / target)
            exists = resolved.exists() and resolved.is_file() and resolved.stat().st_size > 0
            entry = {
                "ref": ref,
                "external": False,
                "resolved": str(resolved.resolve()) if resolved.exists() else str(resolved),
                "exists": bool(exists),
            }
            robj["refs"].append(entry)
            if not exists:
                observed["missing_report_images"].append(entry)
        observed["report_images"].append(robj)
    if observed["missing_report_images"]:
        problems.append(
            problem(
                "report_image_missing",
                "FAILED",
                count=len(observed["missing_report_images"]),
                references=observed["missing_report_images"],
            )
        )

    checked_refs = [r for ro in observed["report_images"] for r in ro["refs"] if not r.get("external")]
    evidence = (
        f"manifest={manifest_path}: checked={observed['manifest_checked']}/{observed['manifest_entry_count']}, "
        f"missing={len(observed['manifest_missing'])}, sha256_mismatches={len(observed['manifest_mismatched'])}, "
        f"size_mismatches={len(observed['manifest_size_mismatched'])}; "
        f"report_local_images={len(checked_refs)}, missing_images={len(observed['missing_report_images'])}"
    )
    return make_item("delivery_manifest", title, problems, observed, evidence)


# ---------------------------------------------------------------------------
# KiCad DRC consistency
# ---------------------------------------------------------------------------
def audit_kicad_drc(
    root: Path,
    capability_report_path: Path | None = None,
    drc_json_path: Path | None = None,
) -> dict[str, Any]:
    title = "KiCad DRC JSON drc_clean and counts vs actual violations/unconnected lengths"
    cap_path = Path(capability_report_path) if capability_report_path is not None else root / DEFAULT_CAPABILITY_REPORT_REL
    drc_path = Path(drc_json_path) if drc_json_path is not None else root / DEFAULT_KICAD_DRC_REL
    problems: list[dict[str, Any]] = []
    observed: dict[str, Any] = {
        "capability_report_path": str(cap_path),
        "drc_json_path": str(drc_path),
        "capability_report_exists": cap_path.exists(),
        "drc_json_exists": drc_path.exists(),
    }
    cap = drc = None
    if not cap_path.exists():
        problems.append(problem("capability_report_missing", "UNVERIFIED", path=str(cap_path)))
    else:
        try:
            cap = load_json(cap_path)
            if not isinstance(cap, dict):
                raise ValueError("top-level is not an object")
        except Exception as exc:
            problems.append(problem("capability_report_invalid", "FAILED", path=str(cap_path), detail=repr(exc)))
    if not drc_path.exists():
        problems.append(problem("drc_json_missing", "UNVERIFIED", path=str(drc_path)))
    else:
        try:
            drc = load_json(drc_path)
            if not isinstance(drc, dict):
                raise ValueError("top-level is not an object")
        except Exception as exc:
            problems.append(problem("drc_json_invalid", "FAILED", path=str(drc_path), detail=repr(exc)))

    if isinstance(drc, dict):
        violations = drc.get("violations")
        unconnected = drc.get("unconnected_items")
        if not isinstance(violations, list) or not isinstance(unconnected, list):
            problems.append(
                problem(
                    "drc_json_schema_unexpected",
                    "FAILED",
                    detail="violations and unconnected_items must both be lists",
                    violations_type=type(violations).__name__,
                    unconnected_type=type(unconnected).__name__,
                )
            )
        else:
            vcount, ucount = len(violations), len(unconnected)
            actual_clean = bool(vcount == 0 and ucount == 0)
            observed.update(
                {
                    "violations_count": vcount,
                    "unconnected_items_count": ucount,
                    "expected_drc_clean_from_raw_lists": actual_clean,
                }
            )
            raw_clean = drc.get("drc_clean")
            if "drc_clean" in drc:
                observed["raw_drc_clean"] = raw_clean
                if bool(raw_clean) != actual_clean:
                    problems.append(
                        problem(
                            "raw_drc_clean_mismatch",
                            "FAILED",
                            recorded=raw_clean,
                            expected=actual_clean,
                            violations_count=vcount,
                            unconnected_items_count=ucount,
                        )
                    )
            if isinstance(cap, dict):
                kicad = cap.get("kicad")
                if not isinstance(kicad, dict):
                    problems.append(problem("capability_kicad_section_missing", "UNVERIFIED", detail="capability_report has no kicad object"))
                else:
                    drc_summary = kicad.get("drc") if isinstance(kicad.get("drc"), dict) else {}
                    observed["capability_drc_clean"] = kicad.get("drc_clean")
                    observed["capability_drc_summary"] = {
                        k: drc_summary.get(k)
                        for k in ("drc_clean", "violation_count", "unconnected_count", "report_exists", "other_report_items_count")
                        if k in drc_summary
                    }
                    clean_sources: list[tuple[str, Any]] = []
                    if "drc_clean" in kicad:
                        clean_sources.append(("kicad.drc_clean", kicad.get("drc_clean")))
                    if "drc_clean" in drc_summary:
                        clean_sources.append(("kicad.drc.drc_clean", drc_summary.get("drc_clean")))
                    if not clean_sources:
                        problems.append(problem("capability_drc_clean_missing", "UNVERIFIED", detail="kicad.drc_clean / kicad.drc.drc_clean missing"))
                    for label, recorded_clean in clean_sources:
                        if bool(recorded_clean) != actual_clean:
                            problems.append(
                                problem(
                                    "drc_clean_mismatch" if label == "kicad.drc_clean" else "drc_summary_clean_mismatch",
                                    "FAILED",
                                    source=label,
                                    recorded=recorded_clean,
                                    expected=actual_clean,
                                    violations_count=vcount,
                                    unconnected_items_count=ucount,
                                )
                            )
                    for field, expected_val in (("violation_count", vcount), ("unconnected_count", ucount)):
                        if field not in drc_summary:
                            problems.append(problem(f"capability_{field}_missing", "UNVERIFIED", field=field))
                        else:
                            val = drc_summary.get(field)
                            if not (_is_number(val) and int(val) == int(expected_val)):
                                problems.append(
                                    problem(
                                        f"{field}_mismatch",
                                        "FAILED",
                                        field=field,
                                        recorded=val,
                                        actual=expected_val,
                                    )
                                )
    elif isinstance(cap, dict):
        # raw DRC missing: still expose what capability report claims
        kicad = cap.get("kicad") if isinstance(cap.get("kicad"), dict) else {}
        observed["capability_drc_clean"] = kicad.get("drc_clean")
        observed["capability_drc_summary"] = kicad.get("drc") if isinstance(kicad.get("drc"), dict) else None

    if "violations_count" in observed:
        evidence = (
            f"raw DRC: violations={observed['violations_count']}, unconnected={observed['unconnected_items_count']}, "
            f"expected drc_clean={observed['expected_drc_clean_from_raw_lists']}; "
            f"capability report: drc_clean={observed.get('capability_drc_clean')}, "
            f"violation_count={observed.get('capability_drc_summary', {}).get('violation_count')}, "
            f"unconnected_count={observed.get('capability_drc_summary', {}).get('unconnected_count')}"
        )
    else:
        evidence = (
            f"raw DRC unavailable/unevaluated; capability_report_exists={cap_path.exists()}, drc_json_exists={drc_path.exists()}"
        )
    return make_item("kicad_drc_consistency", title, problems, observed, evidence)


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------
def run_audit(
    root: str | Path | None = None,
    *,
    db_path: str | Path | None = None,
    manifest_path: str | Path | None = None,
    report_paths: Iterable[str | Path] | None = None,
    capability_report_path: str | Path | None = None,
    drc_json_path: str | Path | None = None,
) -> dict[str, Any]:
    """Run the full read-only audit and return the JSON-serializable report."""
    root_p = Path(root).resolve() if root is not None else Path(__file__).resolve().parents[1]
    db_p = Path(db_path) if db_path is not None else root_p / DEFAULT_DB_REL
    if not db_p.is_absolute():
        db_p = root_p / db_p
    manifest_p = Path(manifest_path) if manifest_path is not None else None
    if manifest_p is not None and not manifest_p.is_absolute():
        manifest_p = root_p / manifest_p
    report_ps = None
    if report_paths is not None:
        report_ps = [Path(p) if Path(p).is_absolute() else root_p / p for p in report_paths]
    cap_p = Path(capability_report_path) if capability_report_path is not None else None
    if cap_p is not None and not cap_p.is_absolute():
        cap_p = root_p / cap_p
    drc_p = Path(drc_json_path) if drc_json_path is not None else None
    if drc_p is not None and not drc_p.is_absolute():
        drc_p = root_p / drc_p

    con: sqlite3.Connection | None = None
    db_error: str | None = None
    try:
        con = connect_readonly(db_p)
    except Exception as exc:
        db_error = f"{type(exc).__name__}: {exc}"

    samples: list[dict[str, Any]] | None = None
    runs: dict[str, dict[str, Any]] | None = None
    models: list[dict[str, Any]] | None = None
    if con is not None:
        try:
            samples = load_samples(con)
            runs = load_runs(con)
            models = load_models(con)
        except Exception as exc:
            db_error = f"{type(exc).__name__}: {exc}"
            samples = runs = models = None

    def safe(item_id: str, title: str, fn) -> dict[str, Any]:
        try:
            return fn()
        except Exception as exc:  # keep one broken audit item from aborting the rest
            prob = problem("audit_item_exception", "UNVERIFIED", detail=f"{type(exc).__name__}: {exc}")
            return make_item(item_id, title, [prob], {"exception": repr(exc)}, f"exception during audit item: {exc}")

    items = [
        safe(
            "db_integrity",
            "SQLite integrity, foreign keys, run/sample counts and failed runs",
            lambda: audit_database(con, db_p, db_error),
        ),
        safe(
            "cross_split_duplicates",
            "Cross-split duplicate physical designs",
            lambda: audit_duplicates(samples, db_error),
        ),
        safe(
            "femm_l2_recompute",
            "FEMM L2 raw artifact recompute (KCL/k_geom/target_value) and .fec/.anc SHA-256",
            lambda: audit_femm(root_p, samples, runs, db_error),
        ),
        safe(
            "model_release_evaluation",
            "RELEASED_RESEARCH models: status, TEST/VERIFY2 domain coverage and metric recomputation",
            lambda: audit_models(root_p, models, samples, db_error),
        ),
        safe(
            "delivery_manifest",
            "Delivery manifest file existence/SHA-256 and local report image references",
            lambda: audit_manifest(root_p, manifest_p, report_ps),
        ),
        safe(
            "kicad_drc_consistency",
            "KiCad DRC JSON drc_clean and counts vs actual violations/unconnected lengths",
            lambda: audit_kicad_drc(root_p, cap_p, drc_p),
        ),
    ]
    if con is not None:
        try:
            con.close()
        except Exception:
            pass

    counts = {"VERIFIED": 0, "FAILED": 0, "UNVERIFIED": 0}
    for item in items:
        counts[item["status"]] = counts.get(item["status"], 0) + 1
    required_items = [i for i in items if i.get("required", True)]
    if all(i["status"] == "VERIFIED" for i in required_items):
        overall = "VERIFIED"
    elif any(i["status"] == "FAILED" for i in required_items):
        overall = "FAILED"
    else:
        overall = "UNVERIFIED"
    all_problems = [p for i in items for p in i.get("problems", [])]
    report = {
        "schema_version": SCHEMA_VERSION,
        "audit": AUDIT_NAME,
        "generated_at": utc_now_iso(),
        "root": str(root_p),
        "db_path": str(db_p),
        "overall_status": overall,
        "all_required_verified": bool(overall == "VERIFIED"),
        "required_item_count": len(required_items),
        "item_status_counts": counts,
        "problem_count": len(all_problems),
        "failed_problem_count": sum(1 for p in all_problems if p.get("severity") == "FAILED"),
        "unverified_problem_count": sum(1 for p in all_problems if p.get("severity") == "UNVERIFIED"),
        "items": items,
    }
    return _json_safe(report)


def format_summary(report: dict[str, Any]) -> str:
    lines = [
        f"Independent delivery audit: {report.get('overall_status')}",
        f"  generated_at: {report.get('generated_at')}",
        f"  problems: {report.get('problem_count')} "
        f"(FAILED={report.get('failed_problem_count')}, UNVERIFIED={report.get('unverified_problem_count')})",
    ]
    for item in report.get("items", []):
        lines.append(f"[{item.get('status')}] {item.get('id')}: {item.get('evidence')}")
        for prob in item.get("problems", [])[:8]:
            detail = prob.get("detail") or prob.get("code")
            lines.append(f"    - {prob.get('code')} ({prob.get('severity')}): {detail}")
        if len(item.get("problems", [])) > 8:
            lines.append(f"    ... {len(item['problems']) - 8} more problem(s) in JSON")
    return "\n".join(lines)


def write_json_atomic(path: str | Path, payload: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(_json_safe(payload), fh, ensure_ascii=False, indent=2, allow_nan=False)
            fh.write("\n")
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Independent read-only delivery audit for PlanarMag Design OS (PM-DOS).")
    parser.add_argument("--root", default=None, help="Project root (default: parent of scripts/).")
    parser.add_argument("--db", default=None, help="SQLite path (default: <root>/databases/simulation_factory.sqlite; opened read-only).")
    parser.add_argument(
        "--output",
        default=None,
        help="JSON output path (default: <root>/artifacts/validation/independent_audit.json).",
    )
    parser.add_argument("--manifest", default=None, help="Override delivery manifest path.")
    parser.add_argument(
        "--report",
        action="append",
        default=None,
        help="Report markdown path whose local image references are checked (repeatable; default artifacts/V0_1_RUN_REPORT.md).",
    )
    parser.add_argument("--capability-report", default=None, help="Override capability_report.json path.")
    parser.add_argument("--drc-json", default=None, help="Override raw KiCad DRC JSON path.")
    parser.add_argument("--quiet", action="store_true", help="Suppress the human-readable summary on stdout.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    root = Path(args.root).resolve() if args.root else Path(__file__).resolve().parents[1]
    output = Path(args.output) if args.output else root / DEFAULT_OUTPUT_REL
    try:
        report = run_audit(
            root=root,
            db_path=args.db,
            manifest_path=args.manifest,
            report_paths=args.report,
            capability_report_path=args.capability_report,
            drc_json_path=args.drc_json,
        )
    except Exception as exc:  # defensive: still emit a schema-valid report; never touch DB/models
        prob = problem("audit_exception", "UNVERIFIED", detail=f"{type(exc).__name__}: {exc}")
        report = {
            "schema_version": SCHEMA_VERSION,
            "audit": AUDIT_NAME,
            "generated_at": utc_now_iso(),
            "root": str(root),
            "overall_status": "UNVERIFIED",
            "all_required_verified": False,
            "required_item_count": 1,
            "item_status_counts": {"VERIFIED": 0, "FAILED": 0, "UNVERIFIED": 1},
            "problem_count": 1,
            "failed_problem_count": 0,
            "unverified_problem_count": 1,
            "items": [make_item("audit", "Audit execution", [prob], {"exception": repr(exc)}, f"audit failed to run: {exc}")],
        }
        report = _json_safe(report)
    write_json_atomic(output, report)
    if not args.quiet:
        print(format_summary(report))
        print(f"JSON written to {output}")
    status = report.get("overall_status")
    if status == "VERIFIED":
        return 0
    if status == "FAILED":
        return 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
