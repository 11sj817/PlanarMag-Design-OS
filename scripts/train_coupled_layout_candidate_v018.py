#!/usr/bin/env python3
"""V0.1.8 isolated research candidate for the coupled N=20 layout data.

Reads the read-only VERIFIED 12-layout coupled-barrel FEMM summary
(``artifacts/data_factory/femm_coupled_probe/n20_full/n20_coupled_full_summary.json``),
builds transparent design-only features and evaluates small, fully explicit
models with strict 12-fold LOOCV and 4-fold leave-one-family-out (LOFO).

Boundaries (non-negotiable):
  * research-only candidate; status ``UNVERIFIED_RESEARCH_ONLY``;
  * never registered in ``databases/simulation_factory.sqlite``;
  * never mixed with the v003 fixed-0 V L2 DC surrogate or its data;
  * no promotion/release path, hardware stays ``NOT_RELEASED``;
  * no solver calls, no network, no writes outside the two output paths;
  * model saved as JSON coefficients (no pickle/joblib).

Run:
    python scripts/train_coupled_layout_candidate_v018.py
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.core.io import write_json, write_text  # noqa: E402
from planarmag.experiments.models import regression_metrics  # noqa: E402

# ---------------------------------------------------------------------------
# Constants / schema
# ---------------------------------------------------------------------------

SCHEMA = "coupled_layout_research_candidate_v018"
SCHEMA_VERSION = "1.0"
CANDIDATE_ID = "coupled-layout-research-v018"
MODEL_ID = "coupled-layout-research-v018"
STATUS = "UNVERIFIED_RESEARCH_ONLY"
STATUS_DETAIL = "EXPLORATORY_12_LAYOUT_CROSS_VALIDATED_RESEARCH_CANDIDATE"
HARDWARE_STATUS = "NOT_RELEASED"
TIER_LABEL = "L2_FEMM_2D_COUPLED_INPUT_RESEARCH_MODEL_FIT_ONLY"

SOURCE_SCHEMA = "femm_n20_coupled_full_summary_v1"
SOURCE_REL_PATH = "artifacts/data_factory/femm_coupled_probe/n20_full/n20_coupled_full_summary.json"
# Pinned in V0.1.7 (assess_n20_coupled_temperature_v017.py): canonical LF text
# digest of the 12-layout coupled summary (196,687 bytes raw CRLF file).
EXPECTED_SOURCE_SHA256_CANONICAL_LF = "88b4afdc2ac12dfecc0590becd81a8b36396b54a37a3bbee68bac6c59f381fcc"

DEFAULT_OUT_DIR = ROOT / "artifacts" / "models" / "coupled-layout-research-v018"
DEFAULT_DOC_PATH = ROOT / "docs" / "research" / "coupled_layout_candidate_v018.md"

EXPECTED_COUPON_IDS = tuple(
    f"layout20-r{rows}c{cols}-{pattern}-p{pitch:.1f}"
    for (rows, cols) in ((5, 4), (4, 5))
    for pattern in ("rect", "staggered")
    for pitch in (1.0, 1.2, 1.4)
)
EXPECTED_DESIGN_BY_ID = {
    f"layout20-r{rows}c{cols}-{pattern}-p{pitch:.1f}": (rows, cols, pattern, float(pitch))
    for (rows, cols) in ((5, 4), (4, 5))
    for pattern in ("rect", "staggered")
    for pitch in (1.0, 1.2, 1.4)
}
EXPECTED_FAMILIES = ("r4_rect", "r4_staggered", "r5_rect", "r5_staggered")

DESIGN_NUMERIC_FIELDS = (
    "n_rows",
    "n_cols",
    "n_vias",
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
    "total_current_a",
)
DESIGN_KEYS = ("n_rows", "n_cols", "n_vias", "pattern") + tuple(
    k for k in DESIGN_NUMERIC_FIELDS if k not in ("n_rows", "n_cols", "n_vias")
)
FIXED_RAW_DOMAIN_FIELDS = (
    "n_vias",
    "finished_diameter_mm",
    "plating_um",
    "barrel_length_mm",
    "inlet_length_mm",
    "pad_width_mm",
    "edge_margin_mm",
    "copper_thickness_um",
    "temp_c",
    "total_current_a",
)
COMMON_PARAM_REQUIRED_KEYS = (
    "finished_diameter_mm",
    "plating_um",
    "barrel_length_mm",
    "inlet_length_mm",
    "pad_width_mm",
    "edge_margin_mm",
    "copper_thickness_um",
    "temp_c",
    "total_current_a",
    "n_vias",
)
COUPLED_REQUIRED_FIELDS = (
    "i_total_a",
    "sum_via_current_a",
    "via_current_mean_a",
    "via_current_min_a",
    "via_current_max_a",
    "sharing_factor",
    "p_sheet_w",
    "p_barrel_w",
    "p_total_w",
    "r_sheet_eff_ohm",
    "r_barrel_eff_ohm",
    "r_total_eff_ohm",
    "r_sheet_ideal_ohm",
    "r_barrel_ideal_ohm",
    "r_total_ideal_ohm",
    "geometry_factor_sheet",
    "geometry_factor_total",
    "single_via_r_dc_ohm",
    "via_currents_a",
    "via_current_max_over_mean",
    "via_current_min_over_mean",
)

SOURCE_IDENTITY_TOL_REL = 1e-9
SOURCE_CONST_TOL_REL = 1e-12

FEATURE_NAMES = ["pattern_staggered", "col_row_ratio", "pitch_mm"]
FEATURE_DEFINITIONS = {
    "pattern_staggered": "1.0 if design.pattern == 'staggered' else 0.0 (0.0 for 'rect')",
    "col_row_ratio": "design.n_cols / design.n_rows (0.80 for r5c4, 1.25 for r4c5)",
    "pitch_mm": "design.pitch_x_mm (domain requires pitch_x_mm == pitch_y_mm)",
}
FEATURE_UNITS = {"pattern_staggered": "1", "col_row_ratio": "1", "pitch_mm": "mm"}

TARGETS = [
    "geometry_factor_total",
    "sharing_factor",
    "p_total_w_at_1a_20c",
    "p_barrel_w_at_1a_20c",
]
PRIMARY_TARGET = "geometry_factor_total"
SECONDARY_TARGET = "sharing_factor"
TARGET_METADATA = {
    "geometry_factor_total": {
        "source_field": "layouts[].coupled.geometry_factor_total",
        "unit": "1",
        "role": "primary",
        "description": "K_geom_total = R_total_eff / R_total_ideal = p_total_w / r_total_ideal_ohm at 1 A, 20 degC",
    },
    "sharing_factor": {
        "source_field": "layouts[].coupled.sharing_factor",
        "unit": "1",
        "role": "secondary",
        "description": "S = N * sum(I_k^2) / I_total^2 = r_barrel_eff / r_barrel_ideal (via current non-uniformity)",
    },
    "p_total_w_at_1a_20c": {
        "source_field": "layouts[].coupled.p_total_w",
        "unit": "W",
        "role": "derived_power_total",
        "description": "Total coupled DC loss at 1 A, 20 degC = K_geom_total * r_total_ideal_ohm (exact identity)",
    },
    "p_barrel_w_at_1a_20c": {
        "source_field": "layouts[].coupled.p_barrel_w",
        "unit": "W",
        "role": "derived_power_barrel",
        "description": "Coupled barrel loss at 1 A, 20 degC = S * r_barrel_ideal_ohm (exact identity)",
    },
}

MODEL_SPECS: list[dict[str, Any]] = [
    {
        "name": "physics_ideal_baseline",
        "family": "physics",
        "kind": "physics",
        "alpha": None,
        "n_effective_parameters": 0,
        "description": "Pure analytical baseline without fitting: K=1, S=1, P_total=R_total_ideal, P_barrel=R_barrel_ideal at 1 A/20 degC (ignores current crowding and barrel coupling).",
    },
    {
        "name": "training_mean_baseline",
        "family": "constant",
        "kind": "mean",
        "alpha": None,
        "n_effective_parameters": 1,
        "description": "Constant fold-training mean; 1 fitted parameter.",
    },
    {
        "name": "ols_linear_3factor",
        "family": "linear",
        "kind": "linear",
        "alpha": 0.0,
        "n_effective_parameters": 4,
        "description": "OLS on the 3 standardized design factors (pattern_staggered, col_row_ratio, pitch_mm) + intercept; 4 parameters.",
    },
    {
        "name": "ridge_linear_3factor_alpha1",
        "family": "linear",
        "kind": "linear",
        "alpha": 1.0,
        "n_effective_parameters": 4,
        "description": "Ridge alpha=1.0 on the 3 standardized design factors + unpenalized intercept; 4 effective parameters. Pre-specified simple research candidate.",
    },
    {
        "name": "ridge_linear_3factor_alpha10",
        "family": "linear",
        "kind": "linear",
        "alpha": 10.0,
        "n_effective_parameters": 4,
        "description": "Ridge alpha=10.0 on the same 3 factors; stronger shrinkage sensitivity check.",
    },
    {
        "name": "ridge_interactions_alpha1",
        "family": "nonlinear_interaction",
        "kind": "interactions",
        "alpha": 1.0,
        "n_effective_parameters": 7,
        "description": "Ridge alpha=1.0 on 3 standardized main effects + 3 pairwise products (standardized), 7 parameters: finite-complexity interaction check.",
    },
    {
        "name": "ridge_poly2_alpha1",
        "family": "nonlinear_quadratic",
        "kind": "poly2",
        "alpha": 1.0,
        "n_effective_parameters": 10,
        "description": "Ridge alpha=1.0 on full degree-2 polynomial (3 main + 3 pairwise + 3 squares, standardized), 10 parameters: deliberately higher-capacity complexity probe for n=12.",
    },
]
MODEL_NAMES = [s["name"] for s in MODEL_SPECS]
RECOMMENDED_MODEL_NAME = "ridge_linear_3factor_alpha1"

LIMITATIONS = [
    "Only 12 layouts exist, one FEMM coupled 2-D DC 0 Hz solve per layout; no replicate solves, so pure measurement/mesh/discretisation error cannot be separated from model error.",
    "Only 3 design factors vary (pattern rect/staggered, col_row_ratio 0.80/1.25 via r5c4/r4c5, pitch 1.0/1.2/1.4 mm); this is a single 2x2x3 full factorial with no variation in N (fixed 20), finished diameter, plating, barrel length, inlet, pad width, edge margin, copper thickness, temperature or current.",
    "LOOCV (12 folds) and leave-one-family-out (4 folds) are internal cross-validation on the same 12-point LAYOUT_SCAN-like research grid; there is no independent untouched verification split and no L4 measurement validation.",
    "LOFO holds out one family (shape x pattern) but the training folds still contain the same factor levels; it tests missing-corner interaction extrapolation only, not extrapolation to new N, diameters, plating, barrel length, temperature, unequal pitch_x/pitch_y, or other patterns.",
    "Interactions and degree-2 terms improve LOOCV slightly but degrade LOFO to negative R2 on primary target; with 12 points they are not supported and must not be selected as reliable models.",
    "Input is the coupled-barrel 0 Hz 2-D isothermal lumped-R_b probe (teaching coupon, isothermal 20 degC); no AC skin/proximity/eddy loss, no 3-D barrel/pad effects, no thermal feedback, no core loss.",
    "Coupled K_geom_total/S metrics must never be mixed with the fixed-0 V v003 L2 DC surrogate target; this candidate is isolated and is not registered in databases/simulation_factory.sqlite.",
    "The 12 layouts belong to the LAYOUT_SCAN engineering-study grid; they are used only inside this isolated research artifact and must never enter database training/evaluation splits or the v003 surrogate pipeline.",
    "Mesh refinement was recorded only for layout20-r5c4-rect-p1.0 (fine-vs-coarse |change| 0.011-0.022%, below model residuals); other 11 layouts were not mesh-converged and coupled G is exact only for the extracted FEMM discretisation.",
    "The model is a transparent local linear trend over 3 factors; coefficients are association within this 12-point grid, not a universal physical law or design rule.",
    "Hardware status NOT_RELEASED: not for manufacturing, insulation, thermal qualification, AC loss, coupled-barrel design decisions, or any design release; no promotion/release path is provided by this script.",
]

# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


class SourceDataError(RuntimeError):
    """Raised when the read-only coupled summary is missing, changed or invalid."""


def _reject_constant(value: str) -> Any:
    raise ValueError(f"non-finite JSON constant not allowed: {value}")


def strict_json_loads(text: str) -> Any:
    return json.loads(text, parse_constant=_reject_constant)


def _canonical_text_bytes(raw: bytes) -> bytes:
    """Canonical LF text bytes for cross-platform source hashing/sizing."""
    return raw.replace(b"\r\n", b"\n").replace(b"\r", b"\n")


def _rel_diff(a: float, b: float) -> float:
    a = float(a)
    b = float(b)
    return abs(a - b) / max(abs(a), abs(b), 1e-300)


def _display_path(path: str | Path) -> str:
    """Relative POSIX path inside the repo, otherwise just the basename."""
    p = Path(path)
    try:
        return p.resolve().relative_to(ROOT.resolve()).as_posix()
    except ValueError:
        return p.name


def _finite_number(value: Any, path: str, *, positive: bool = False, nonneg: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise SourceDataError(f"{path} must be a finite number, got {value!r}")
    number = float(value)
    if not math.isfinite(number):
        raise SourceDataError(f"{path} must be a finite number, got {value!r}")
    if positive and not number > 0.0:
        raise SourceDataError(f"{path} must be > 0, got {value!r}")
    if nonneg and number < 0.0:
        raise SourceDataError(f"{path} must be >= 0, got {value!r}")
    return number


def _sanitize_json(obj: Any) -> Any:
    """Convert numpy scalars / containers to JSON-native finite values only."""
    if isinstance(obj, dict):
        return {str(k): _sanitize_json(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_sanitize_json(v) for v in obj]
    if isinstance(obj, np.ndarray):
        return [_sanitize_json(v) for v in obj.tolist()]
    if isinstance(obj, (np.floating, float)):
        v = float(obj)
        if not math.isfinite(v):
            raise ValueError(f"non-finite float in JSON output: {v!r}")
        return v
    if isinstance(obj, (np.integer, int)) and not isinstance(obj, bool):
        return int(obj)
    if isinstance(obj, (np.bool_, bool)):
        return bool(obj)
    if obj is None or isinstance(obj, str):
        return obj
    raise TypeError(f"unsupported JSON value type: {type(obj).__name__}")


def _fmt(value: Any, digits: int = 4) -> str:
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, (int, np.integer)):
        return str(int(value))
    if isinstance(value, (float, np.floating)):
        v = float(value)
        if not math.isfinite(v):
            return "nan"
        av = abs(v)
        if av != 0.0 and (av < 1e-3 or av >= 1e4):
            return f"{v:.{digits}e}"
        return f"{v:.{digits}f}"
    return str(value)


# ---------------------------------------------------------------------------
# Source loading / validation
# ---------------------------------------------------------------------------


def validate_source_summary(data: Any) -> dict[str, Any]:
    """Validate the read-only coupled summary and verify internal identities."""
    checks: dict[str, bool] = {}
    residuals: dict[str, float] = {}

    def req(cond: bool, msg: str) -> None:
        if not cond:
            raise SourceDataError(msg)

    req(isinstance(data, dict), "source summary must be a JSON object")
    for key in ("schema", "status", "verified", "complete", "tier", "benchmark", "common_parameters", "layouts"):
        req(key in data, f"source summary missing field: {key}")
    req(data["schema"] == SOURCE_SCHEMA, f"source schema must be {SOURCE_SCHEMA!r}, got {data['schema']!r}")
    req(data["status"] == "VERIFIED", f"source status must be 'VERIFIED', got {data['status']!r}")
    req(data["verified"] is True, "source verified must be true")
    req(data["complete"] is True, "source complete must be true")
    req(data["tier"] == "L2_FEMM_2D", f"source tier must be 'L2_FEMM_2D', got {data['tier']!r}")
    req(data["benchmark"] == "BENCHMARK-001", f"source benchmark must be 'BENCHMARK-001', got {data['benchmark']!r}")
    checks["top_level_verified"] = True

    common = data["common_parameters"]
    req(isinstance(common, dict), "source common_parameters must be an object")
    for key in COMMON_PARAM_REQUIRED_KEYS:
        req(key in common, f"source common_parameters missing field: {key}")
        _finite_number(common[key], f"common_parameters.{key}", positive=True)

    layouts = data["layouts"]
    req(isinstance(layouts, list), "source layouts must be a list")
    req(len(layouts) == 12, f"source must contain 12 layouts, got {len(layouts)}")
    checks["layout_count_12"] = True
    req(all(isinstance(layout, dict) for layout in layouts), "every source layout must be a JSON object")
    ids = [layout.get("coupon_id") for layout in layouts]
    req(all(isinstance(cid, str) and cid for cid in ids), "every layout must have a non-empty string coupon_id")
    req(len(set(ids)) == 12, "source coupon_id values must be unique")
    req(
        set(ids) == set(EXPECTED_COUPON_IDS),
        "coupon_id set does not match the expected 12 N=20 layouts: "
        f"missing={sorted(set(EXPECTED_COUPON_IDS) - set(ids))}, unexpected={sorted(set(ids) - set(EXPECTED_COUPON_IDS))}",
    )
    checks["expected_coupon_ids"] = True

    first_design: dict[str, float] | None = None
    ideal_ref: dict[str, float] | None = None
    families: dict[str, int] = {}
    unique_designs: set[tuple[Any, ...]] = set()
    identity_errors: list[str] = []
    max_sum = 0.0
    max_sum_reported = 0.0
    max_sharing = 0.0
    max_pbarrel = 0.0
    max_ptotal = 0.0
    max_k_total = 0.0
    max_k_sheet = 0.0
    max_ideal_sum = 0.0
    max_eff_power = 0.0
    max_barrel_ideal = 0.0
    max_barrel_ratio = 0.0
    max_current_stats = 0.0
    max_const_coupled = 0.0

    for idx, layout in enumerate(layouts):
        cid = layout["coupon_id"]
        loc = f"layouts[{idx}] ({cid})"
        req(layout.get("status") == "VERIFIED", f"{loc}.status must be 'VERIFIED'")
        req(layout.get("verified") is True, f"{loc}.verified must be true")
        req(layout.get("failed_checks") == [], f"{loc}.failed_checks must be an empty list")
        design = layout.get("design")
        req(isinstance(design, dict), f"{loc}.design must be an object")
        for key in DESIGN_NUMERIC_FIELDS:
            req(key in design, f"{loc}.design.{key} is missing")
            _finite_number(design[key], f"{loc}.design.{key}", positive=True)
        req("pattern" in design, f"{loc}.design.pattern is missing")
        pattern = design["pattern"]
        req(pattern in ("rect", "staggered"), f"{loc}.design.pattern must be 'rect' or 'staggered', got {pattern!r}")
        rows_i = design["n_rows"]
        cols_i = design["n_cols"]
        vias_i = design["n_vias"]
        for key, val in (("n_rows", rows_i), ("n_cols", cols_i), ("n_vias", vias_i)):
            req(abs(float(val) - round(float(val))) <= 1e-9, f"{loc}.design.{key} must be an integer")
        rows_i, cols_i, vias_i = int(round(rows_i)), int(round(cols_i)), int(round(vias_i))
        req(vias_i == rows_i * cols_i, f"{loc}: n_vias must equal n_rows * n_cols")
        req(vias_i == 20, f"{loc}: n_vias must be 20 for this V0.1.8 N=20 candidate")
        exp_rows, exp_cols, exp_pattern, exp_pitch = EXPECTED_DESIGN_BY_ID[cid]
        req(
            (rows_i, cols_i, pattern) == (exp_rows, exp_cols, exp_pattern)
            and abs(float(design["pitch_x_mm"]) - exp_pitch) <= 1e-9
            and abs(float(design["pitch_y_mm"]) - exp_pitch) <= 1e-9,
            f"{loc}: design factors do not match coupon_id convention",
        )
        req(
            abs(float(design["pitch_x_mm"]) - float(design["pitch_y_mm"])) <= 1e-12,
            f"{loc}: pitch_x_mm must equal pitch_y_mm for the 12-layout coupled grid",
        )
        if first_design is None:
            first_design = {k: float(design[k]) for k in DESIGN_NUMERIC_FIELDS}
        else:
            for key in DESIGN_NUMERIC_FIELDS:
                val = float(design[key])
                if key in ("n_rows", "n_cols", "pitch_x_mm", "pitch_y_mm"):
                    continue
                req(
                    abs(val - first_design[key]) <= 1e-12 * max(1.0, abs(first_design[key])),
                    f"{loc}.design.{key} must be constant across the 12 layouts (got {val!r} vs {first_design[key]!r})",
                )
        for key in COMMON_PARAM_REQUIRED_KEYS:
            req(
                abs(float(design[key]) - float(common[key])) <= 1e-12 * max(1.0, abs(float(common[key]))),
                f"{loc}.design.{key} differs from common_parameters",
            )
        sig = (
            rows_i,
            cols_i,
            vias_i,
            pattern,
            float(design["pitch_x_mm"]),
            float(design["pitch_y_mm"]),
            tuple(float(design[k]) for k in DESIGN_NUMERIC_FIELDS if k not in ("n_rows", "n_cols", "n_vias", "pitch_x_mm", "pitch_y_mm")),
        )
        req(sig not in unique_designs, f"{loc}: duplicate physical design in the 12 layouts")
        unique_designs.add(sig)
        fam = f"r{rows_i}_{pattern}"
        families[fam] = families.get(fam, 0) + 1

        coupled = layout.get("coupled")
        req(isinstance(coupled, dict), f"{loc}.coupled must be an object")
        for key in COUPLED_REQUIRED_FIELDS:
            req(key in coupled, f"{loc}.coupled.{key} is missing")
        for key in COUPLED_REQUIRED_FIELDS:
            if key == "via_currents_a":
                continue
            _finite_number(coupled[key], f"{loc}.coupled.{key}", positive=True)
        currents_raw = coupled["via_currents_a"]
        req(isinstance(currents_raw, list), f"{loc}.coupled.via_currents_a must be a list")
        req(len(currents_raw) == vias_i, f"{loc}.coupled.via_currents_a must have {vias_i} entries")
        currents = np.array(
            [_finite_number(v, f"{loc}.coupled.via_currents_a[{k}]", nonneg=True) for k, v in enumerate(currents_raw)],
            dtype=float,
        )
        c = {k: float(coupled[k]) for k in COUPLED_REQUIRED_FIELDS if k != "via_currents_a"}
        i_tot = c["i_total_a"]
        sum_i = float(currents.sum())
        sum_i2 = float((currents * currents).sum())
        mean_i = float(currents.mean())
        recomputed = {
            "sum_via_currents_vs_i_total": _rel_diff(sum_i, i_tot),
            "sum_via_currents_vs_reported_sum": _rel_diff(sum_i, c["sum_via_current_a"]),
            "sharing_factor_vs_currents": _rel_diff(vias_i * sum_i2 / (i_tot * i_tot), c["sharing_factor"]),
            "p_barrel_vs_Rb_sum_I2": _rel_diff(c["single_via_r_dc_ohm"] * sum_i2, c["p_barrel_w"]),
            "p_total_vs_sheet_plus_barrel": _rel_diff(c["p_sheet_w"] + c["p_barrel_w"], c["p_total_w"]),
            "K_geom_total_vs_power_over_ideal": _rel_diff(c["p_total_w"] / c["r_total_ideal_ohm"], c["geometry_factor_total"]),
            "K_geom_sheet_vs_power_over_ideal": _rel_diff(c["p_sheet_w"] / c["r_sheet_ideal_ohm"], c["geometry_factor_sheet"]),
            "r_total_ideal_vs_sum": _rel_diff(c["r_sheet_ideal_ohm"] + c["r_barrel_ideal_ohm"], c["r_total_ideal_ohm"]),
            "r_sheet_eff_vs_power": _rel_diff(c["p_sheet_w"] / (i_tot * i_tot), c["r_sheet_eff_ohm"]),
            "r_barrel_eff_vs_power": _rel_diff(c["p_barrel_w"] / (i_tot * i_tot), c["r_barrel_eff_ohm"]),
            "r_total_eff_vs_power": _rel_diff(c["p_total_w"] / (i_tot * i_tot), c["r_total_eff_ohm"]),
            "r_barrel_ideal_vs_single_via_over_n": _rel_diff(c["single_via_r_dc_ohm"] / vias_i, c["r_barrel_ideal_ohm"]),
            "sharing_factor_vs_barrel_ratio": _rel_diff(c["r_barrel_eff_ohm"] / c["r_barrel_ideal_ohm"], c["sharing_factor"]),
            "via_current_mean": _rel_diff(mean_i, c["via_current_mean_a"]),
            "via_current_min": _rel_diff(float(currents.min()), c["via_current_min_a"]),
            "via_current_max": _rel_diff(float(currents.max()), c["via_current_max_a"]),
            "via_current_max_over_mean": _rel_diff(float(currents.max()) / mean_i, c["via_current_max_over_mean"]),
            "via_current_min_over_mean": _rel_diff(float(currents.min()) / mean_i, c["via_current_min_over_mean"]),
        }
        for key, val in recomputed.items():
            if val > SOURCE_IDENTITY_TOL_REL:
                identity_errors.append(f"{cid}: {key} rel residual {val:.3e} > {SOURCE_IDENTITY_TOL_REL:.1e}")
        max_sum = max(max_sum, recomputed["sum_via_currents_vs_i_total"])
        max_sum_reported = max(max_sum_reported, recomputed["sum_via_currents_vs_reported_sum"])
        max_sharing = max(max_sharing, recomputed["sharing_factor_vs_currents"])
        max_pbarrel = max(max_pbarrel, recomputed["p_barrel_vs_Rb_sum_I2"])
        max_ptotal = max(max_ptotal, recomputed["p_total_vs_sheet_plus_barrel"])
        max_k_total = max(max_k_total, recomputed["K_geom_total_vs_power_over_ideal"])
        max_k_sheet = max(max_k_sheet, recomputed["K_geom_sheet_vs_power_over_ideal"])
        max_ideal_sum = max(max_ideal_sum, recomputed["r_total_ideal_vs_sum"])
        max_eff_power = max(
            max_eff_power,
            recomputed["r_sheet_eff_vs_power"],
            recomputed["r_barrel_eff_vs_power"],
            recomputed["r_total_eff_vs_power"],
        )
        max_barrel_ideal = max(max_barrel_ideal, recomputed["r_barrel_ideal_vs_single_via_over_n"])
        max_barrel_ratio = max(max_barrel_ratio, recomputed["sharing_factor_vs_barrel_ratio"])
        max_current_stats = max(
            max_current_stats,
            recomputed["via_current_mean"],
            recomputed["via_current_min"],
            recomputed["via_current_max"],
            recomputed["via_current_max_over_mean"],
            recomputed["via_current_min_over_mean"],
        )
        ideal_now = {
            "r_sheet_ideal_ohm": c["r_sheet_ideal_ohm"],
            "r_barrel_ideal_ohm": c["r_barrel_ideal_ohm"],
            "r_total_ideal_ohm": c["r_total_ideal_ohm"],
            "single_via_r_dc_ohm": c["single_via_r_dc_ohm"],
            "i_total_a": c["i_total_a"],
        }
        if ideal_ref is None:
            ideal_ref = ideal_now
        else:
            for key, ref in ideal_ref.items():
                delta = _rel_diff(c[key], ref)
                max_const_coupled = max(max_const_coupled, delta)
                req(delta <= SOURCE_CONST_TOL_REL, f"{loc}.coupled.{key} must be constant across the 12 layouts")

    req(not identity_errors, "source identity check failed: " + "; ".join(identity_errors[:10]))
    checks["coupled_identities"] = True
    req(families == {"r4_rect": 3, "r4_staggered": 3, "r5_rect": 3, "r5_staggered": 3}, f"unexpected family counts: {families}")
    checks["four_families_x_three_pitches"] = True
    req(first_design is not None and ideal_ref is not None, "source layouts must be non-empty")
    checks["fixed_parameters_constant"] = True
    checks["unique_physical_designs"] = True

    residuals = {
        "sum_via_currents_vs_i_total": max_sum,
        "sum_via_currents_vs_reported_sum": max_sum_reported,
        "sharing_factor_vs_currents": max_sharing,
        "p_barrel_vs_Rb_sum_I2": max_pbarrel,
        "p_total_vs_sheet_plus_barrel": max_ptotal,
        "K_geom_total_vs_power_over_ideal": max_k_total,
        "K_geom_sheet_vs_power_over_ideal": max_k_sheet,
        "r_total_ideal_vs_sum": max_ideal_sum,
        "effective_resistance_vs_power": max_eff_power,
        "r_barrel_ideal_vs_single_via_over_n": max_barrel_ideal,
        "sharing_factor_vs_barrel_ratio": max_barrel_ratio,
        "via_current_summary_stats": max_current_stats,
        "ideal_and_current_constants_across_layouts": max_const_coupled,
    }
    common_design = {
        "n_vias": int(round(first_design["n_vias"])),
        "finished_diameter_mm": first_design["finished_diameter_mm"],
        "plating_um": first_design["plating_um"],
        "barrel_length_mm": first_design["barrel_length_mm"],
        "inlet_length_mm": first_design["inlet_length_mm"],
        "pad_width_mm": first_design["pad_width_mm"],
        "edge_margin_mm": first_design["edge_margin_mm"],
        "copper_thickness_um": first_design["copper_thickness_um"],
        "temp_c": first_design["temp_c"],
        "total_current_a": first_design["total_current_a"],
    }
    report = {
        "all_checks_passed": all(checks.values()),
        "checks": checks,
        "tolerance_rel": SOURCE_IDENTITY_TOL_REL,
        "max_rel_residuals": {k: float(v) for k, v in residuals.items()},
        "n_layouts": 12,
        "n_families": len(families),
        "family_counts": dict(sorted(families.items())),
        "common_design_parameters": common_design,
        "ideal_resistances_ohm": {
            "r_sheet_ideal_ohm": ideal_ref["r_sheet_ideal_ohm"],
            "r_barrel_ideal_ohm": ideal_ref["r_barrel_ideal_ohm"],
            "r_total_ideal_ohm": ideal_ref["r_total_ideal_ohm"],
            "single_via_r_dc_ohm": ideal_ref["single_via_r_dc_ohm"],
        },
        "identity_summary": {
            "p_total_w == geometry_factor_total * r_total_ideal_ohm": True,
            "p_barrel_w == sharing_factor * r_barrel_ideal_ohm": True,
            "r_total_ideal_ohm == r_sheet_ideal_ohm + r_barrel_ideal_ohm": True,
        },
    }
    return report


def load_source_summary(
    path: str | Path, expected_sha256: str | None = EXPECTED_SOURCE_SHA256_CANONICAL_LF
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Read, hash, parse and validate the read-only coupled full summary."""
    p = Path(path)
    if not p.exists():
        raise SourceDataError(f"source summary not found: {p.name}")
    if not p.is_file():
        raise SourceDataError(f"source summary path is not a file: {p.name}")
    try:
        raw = p.read_bytes()
    except OSError as exc:
        raise SourceDataError(f"cannot read source summary {p.name}: {exc}") from exc
    canonical = _canonical_text_bytes(raw)
    sha_canonical = hashlib.sha256(canonical).hexdigest()
    if expected_sha256 is not None and sha_canonical != expected_sha256:
        raise SourceDataError(
            f"source summary SHA-256 mismatch (canonical LF): expected {expected_sha256}, got {sha_canonical}"
        )
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise SourceDataError(f"source summary is not valid UTF-8: {exc}") from exc
    try:
        data = strict_json_loads(text)
    except (ValueError, json.JSONDecodeError) as exc:
        raise SourceDataError(f"invalid JSON in source summary {p.name}: {exc}") from exc
    validation = validate_source_summary(data)
    source_meta = {
        "path": _display_path(p),
        "read_only": True,
        "schema": SOURCE_SCHEMA,
        "bytes_raw": len(raw),
        "sha256_raw_bytes": hashlib.sha256(raw).hexdigest(),
        "bytes_canonical_lf": len(canonical),
        "sha256_canonical_lf": sha_canonical,
        "expected_sha256_canonical_lf": expected_sha256,
        "sha256_matches_expected": bool(expected_sha256 is None or sha_canonical == expected_sha256),
        "pinned_default_sha256_canonical_lf": EXPECTED_SOURCE_SHA256_CANONICAL_LF,
        "matches_pinned_default": bool(sha_canonical == EXPECTED_SOURCE_SHA256_CANONICAL_LF),
        "hash_method": "CRLF/CR normalized to LF before SHA-256 (same convention as assess_n20_coupled_temperature_v017.py); raw bytes digest also recorded",
        "source_validation": validation,
    }
    return data, source_meta


# ---------------------------------------------------------------------------
# Feature extraction (design parameters only; never targets)
# ---------------------------------------------------------------------------


def design_feature_vector(design: dict[str, Any]) -> list[float]:
    """Transparent design-only feature vector, no target or solver-output inputs."""
    if not isinstance(design, dict):
        raise ValueError("design must be a mapping")
    for key in ("n_rows", "n_cols", "pattern", "pitch_x_mm"):
        if key not in design:
            raise ValueError(f"design missing required feature input: {key}")
    n_rows = int(design["n_rows"])
    n_cols = int(design["n_cols"])
    if n_rows <= 0 or n_cols <= 0:
        raise ValueError("n_rows and n_cols must be positive")
    pattern = str(design["pattern"])
    if pattern not in ("rect", "staggered"):
        raise ValueError(f"unsupported pattern for feature extraction: {pattern!r}")
    pitch_mm = float(design["pitch_x_mm"])
    if not math.isfinite(pitch_mm) or pitch_mm <= 0.0:
        raise ValueError("pitch_x_mm must be finite and > 0")
    return [1.0 if pattern == "staggered" else 0.0, n_cols / n_rows, pitch_mm]


def extract_layout_rows(data: dict[str, Any]) -> list[dict[str, Any]]:
    """Convert validated source data into deterministic sorted modelling rows."""
    rows: list[dict[str, Any]] = []
    for layout in sorted(data["layouts"], key=lambda item: item["coupon_id"]):
        des = layout["design"]
        c = layout["coupled"]
        design = {
            "n_rows": int(des["n_rows"]),
            "n_cols": int(des["n_cols"]),
            "n_vias": int(des["n_vias"]),
            "pattern": str(des["pattern"]),
        }
        for key in DESIGN_NUMERIC_FIELDS:
            if key in ("n_rows", "n_cols", "n_vias"):
                continue
            design[key] = float(des[key])
        rows.append(
            {
                "coupon_id": layout["coupon_id"],
                "family": f"r{int(des['n_rows'])}_{str(des['pattern'])}",
                "design": design,
                "features": design_feature_vector(design),
                "targets": {
                    "geometry_factor_total": float(c["geometry_factor_total"]),
                    "sharing_factor": float(c["sharing_factor"]),
                    "p_total_w_at_1a_20c": float(c["p_total_w"]),
                    "p_barrel_w_at_1a_20c": float(c["p_barrel_w"]),
                },
                "ideal_resistances_ohm": {
                    "r_sheet_ideal_ohm": float(c["r_sheet_ideal_ohm"]),
                    "r_barrel_ideal_ohm": float(c["r_barrel_ideal_ohm"]),
                    "r_total_ideal_ohm": float(c["r_total_ideal_ohm"]),
                    "single_via_r_dc_ohm": float(c["single_via_r_dc_ohm"]),
                },
            }
        )
    return rows


def physics_baseline_values(rows: Sequence[dict[str, Any]]) -> dict[str, float]:
    ideal = rows[0]["ideal_resistances_ohm"]
    return {
        "geometry_factor_total": 1.0,
        "sharing_factor": 1.0,
        "p_total_w_at_1a_20c": float(ideal["r_total_ideal_ohm"]),
        "p_barrel_w_at_1a_20c": float(ideal["r_barrel_ideal_ohm"]),
    }


# ---------------------------------------------------------------------------
# Models: closed-form standardized ridge / OLS with explicit feature expansion
# ---------------------------------------------------------------------------


def _standardizer(X: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    X = np.asarray(X, dtype=float)
    mean = X.mean(axis=0)
    scale = X.std(axis=0)
    # Constant columns contribute nothing after centering; use scale 1.0 instead
    # of a zero-variance fallback so no NaNs and coefficients stay interpretable.
    scale = np.where(scale < 1e-12, 1.0, scale)
    return mean, scale


def _expand_features(Z: np.ndarray, kind: str) -> np.ndarray:
    if kind == "linear":
        return Z
    if kind not in ("interactions", "poly2"):
        raise ValueError(f"unknown model kind: {kind!r}")
    cols = [Z[:, i] for i in range(Z.shape[1])]
    for i in range(Z.shape[1]):
        for j in range(i + 1, Z.shape[1]):
            cols.append(Z[:, i] * Z[:, j])
    if kind == "poly2":
        for i in range(Z.shape[1]):
            cols.append(Z[:, i] ** 2)
    return np.column_stack(cols)


def fit_linear_model(X: np.ndarray, y: np.ndarray, kind: str = "linear", alpha: float = 1.0) -> dict[str, Any]:
    """Fit transparent standardized OLS/ridge with optional explicit expansion.

    Standardization statistics and coefficients are estimated from X_train/y_train
    only; intercept is the training mean and is not penalized (same convention as
    sklearn Ridge with fit_intercept=True).
    """
    X = np.asarray(X, dtype=float)
    y = np.asarray(y, dtype=float).ravel()
    if X.ndim != 2:
        raise ValueError("X must be 2-D")
    if len(X) != len(y) or len(y) == 0:
        raise ValueError("X and y must be non-empty and have the same length")
    if len(X) < 2:
        raise ValueError("at least 2 training rows are required")
    base_mean, base_scale = _standardizer(X)
    Z = (X - base_mean) / base_scale
    P = _expand_features(Z, kind)
    if kind == "linear":
        expanded_mean = np.zeros(P.shape[1], dtype=float)
        expanded_scale = np.ones(P.shape[1], dtype=float)
    else:
        expanded_mean, expanded_scale = _standardizer(P)
        P = (P - expanded_mean) / expanded_scale
    y_mean = float(y.mean())
    y_centered = y - y_mean
    if alpha is not None and float(alpha) > 0.0:
        gram = P.T @ P + float(alpha) * np.eye(P.shape[1])
        coef = np.linalg.solve(gram, P.T @ y_centered)
    else:
        coef, *_ = np.linalg.lstsq(P, y_centered, rcond=None)
    return {
        "kind": kind,
        "alpha": float(alpha) if alpha is not None else 0.0,
        "feature_names": list(FEATURE_NAMES),
        "base_mean": base_mean,
        "base_scale": base_scale,
        "expanded_mean": expanded_mean,
        "expanded_scale": expanded_scale,
        "coefficients": coef,
        "intercept": y_mean,
        "expanded_feature_count": int(P.shape[1]),
        "n_effective_parameters": int(P.shape[1] + 1),
    }


def predict_linear_model(fit: dict[str, Any], X: np.ndarray) -> np.ndarray:
    X = np.asarray(X, dtype=float)
    if X.ndim == 1:
        X = X.reshape(1, -1)
    Z = (X - np.asarray(fit["base_mean"], dtype=float)) / np.asarray(fit["base_scale"], dtype=float)
    P = _expand_features(Z, str(fit["kind"]))
    if fit["kind"] != "linear":
        P = (P - np.asarray(fit["expanded_mean"], dtype=float)) / np.asarray(fit["expanded_scale"], dtype=float)
    return float(fit["intercept"]) + P @ np.asarray(fit["coefficients"], dtype=float)


def _fit_predict_fold(
    spec: dict[str, Any],
    X_train: np.ndarray,
    y_train: np.ndarray,
    X_test: np.ndarray,
    physics_value: float,
) -> np.ndarray:
    kind = spec["kind"]
    if kind == "physics":
        return np.full(len(X_test), float(physics_value), dtype=float)
    if kind == "mean":
        return np.full(len(X_test), float(np.mean(y_train)), dtype=float)
    fit = fit_linear_model(X_train, y_train, kind=str(kind), alpha=float(spec["alpha"]))
    return predict_linear_model(fit, X_test)


# ---------------------------------------------------------------------------
# Cross-validation protocol and evaluation
# ---------------------------------------------------------------------------


def fold_definitions(rows: Sequence[dict[str, Any]], scheme: str) -> list[dict[str, Any]]:
    ids = [r["coupon_id"] for r in rows]
    if scheme == "loocv":
        groups = [(cid, [cid]) for cid in ids]
    elif scheme == "lofo":
        groups = [
            (fam, [r["coupon_id"] for r in rows if r["family"] == fam])
            for fam in sorted({r["family"] for r in rows})
        ]
    else:
        raise ValueError(f"unknown scheme: {scheme!r}")
    folds: list[dict[str, Any]] = []
    for k, (group, held_out) in enumerate(groups, start=1):
        train_ids = [cid for cid in ids if cid not in held_out]
        folds.append(
            {
                "fold": k,
                "scheme": scheme,
                "held_out_group": group,
                "held_out_ids": held_out,
                "train_ids": train_ids,
            }
        )
    return folds


def run_scheme(rows: Sequence[dict[str, Any]], target: str, spec: dict[str, Any], scheme: str) -> np.ndarray:
    """Strict fold-wise predictions: scaler and model fit on training rows only."""
    ids = [r["coupon_id"] for r in rows]
    index = {cid: i for i, cid in enumerate(ids)}
    X_all = np.array([r["features"] for r in rows], dtype=float)
    y_all = np.array([float(r["targets"][target]) for r in rows], dtype=float)
    physics_value = physics_baseline_values(rows)[target]
    predictions = np.full(len(rows), np.nan, dtype=float)
    for fold in fold_definitions(rows, scheme):
        train_ids = fold["train_ids"]
        test_ids = fold["held_out_ids"]
        train_idx = [index[cid] for cid in train_ids]
        test_idx = [index[cid] for cid in test_ids]
        pred = _fit_predict_fold(spec, X_all[train_idx], y_all[train_idx], X_all[test_idx], physics_value)
        predictions[test_idx] = pred
    if not np.all(np.isfinite(predictions)):
        raise RuntimeError(f"non-finite fold predictions for {target}/{spec['name']}/{scheme}")
    return predictions


def _held_out_block(actual: np.ndarray, predicted: np.ndarray) -> dict[str, Any]:
    err = predicted - actual
    abs_err = np.abs(err)
    rel_pct = abs_err / np.abs(actual) * 100.0
    return {
        "predicted": [float(v) for v in predicted],
        "abs_error": [float(v) for v in abs_err],
        "signed_error": [float(v) for v in err],
        "rel_error_pct": [float(v) for v in rel_pct],
    }


def _clean_metrics(y_true: np.ndarray, y_pred: np.ndarray) -> dict[str, Any]:
    metrics = regression_metrics(y_true, y_pred)
    out: dict[str, Any] = {}
    for key, value in metrics.items():
        if key == "n":
            out[key] = int(value)
        else:
            fv = float(value)
            if not math.isfinite(fv):
                raise ValueError(f"non-finite metric {key}={fv!r}")
            out[key] = fv
    return out


def evaluate_scheme_target(rows: Sequence[dict[str, Any]], target: str, scheme: str) -> dict[str, Any]:
    actual = np.array([float(r["targets"][target]) for r in rows], dtype=float)
    families = [r["family"] for r in rows]
    physics_pred = run_scheme(rows, target, MODEL_SPECS[0], scheme)
    physics_metrics = _clean_metrics(actual, physics_pred)
    models_out: dict[str, Any] = {}
    for spec in MODEL_SPECS:
        pred = run_scheme(rows, target, spec, scheme)
        metrics = _clean_metrics(actual, pred)
        vs_phys = {
            "mape_reduction_pct": float((physics_metrics["mape_pct"] - metrics["mape_pct"]) / physics_metrics["mape_pct"] * 100.0)
            if physics_metrics["mape_pct"] > 0
            else 0.0,
            "rmse_reduction_pct": float((physics_metrics["rmse"] - metrics["rmse"]) / physics_metrics["rmse"] * 100.0)
            if physics_metrics["rmse"] > 0
            else 0.0,
            "beats_physics_mape": bool(metrics["mape_pct"] < physics_metrics["mape_pct"]),
            "beats_physics_rmse": bool(metrics["rmse"] < physics_metrics["rmse"]),
        }
        entry: dict[str, Any] = {
            "model": spec["name"],
            "family": spec["family"],
            "n_effective_parameters": int(spec["n_effective_parameters"]),
            "metrics": metrics,
            "vs_physics_baseline": vs_phys,
            "held_out": _held_out_block(actual, pred),
        }
        if scheme == "lofo":
            per_family: dict[str, Any] = {}
            for fam in sorted(set(families)):
                idx = [i for i, f in enumerate(families) if f == fam]
                per_family[fam] = {
                    "n": len(idx),
                    "metrics": _clean_metrics(actual[idx], pred[idx]),
                }
            entry["per_family"] = per_family
        models_out[spec["name"]] = entry
    return {
        "target": target,
        "n": len(rows),
        "actual": [float(v) for v in actual],
        "models": models_out,
    }


def evaluate_all(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    results: dict[str, Any] = {}
    for scheme in ("loocv", "lofo"):
        target_blocks: dict[str, Any] = {}
        for target in TARGETS:
            target_blocks[target] = evaluate_scheme_target(rows, target, scheme)
        results[scheme] = {
            "scheme": scheme,
            "folds": len(fold_definitions(rows, scheme)),
            "fold_unit": "single held-out layout" if scheme == "loocv" else "held-out geometry family r{n_rows}_{pattern} (all 3 pitches)",
            "fold_definitions": fold_definitions(rows, scheme),
            "targets": target_blocks,
        }
    return results


def _build_comparisons(results: dict[str, Any]) -> dict[str, Any]:
    comparisons: dict[str, Any] = {}
    for target in TARGETS:
        per_target: dict[str, Any] = {}
        for scheme in ("loocv", "lofo"):
            models = results[scheme]["targets"][target]["models"]
            phys = models["physics_ideal_baseline"]["metrics"]
            mean_m = models["training_mean_baseline"]["metrics"]
            rec = models[RECOMMENDED_MODEL_NAME]["metrics"]
            per_target[scheme] = {
                "physics_baseline_mape_pct": phys["mape_pct"],
                "physics_baseline_max_abs_rel_error_pct": phys["max_abs_rel_error_pct"],
                "physics_baseline_r2": phys["r2"],
                "mean_baseline_mape_pct": mean_m["mape_pct"],
                "mean_baseline_r2": mean_m["r2"],
                "recommended_model": RECOMMENDED_MODEL_NAME,
                "recommended_mape_pct": rec["mape_pct"],
                "recommended_max_abs_rel_error_pct": rec["max_abs_rel_error_pct"],
                "recommended_r2": rec["r2"],
                "recommended_rmse": rec["rmse"],
                "mape_reduction_pct_vs_physics": float((phys["mape_pct"] - rec["mape_pct"]) / phys["mape_pct"] * 100.0)
                if phys["mape_pct"] > 0
                else 0.0,
                "mape_reduction_pct_vs_mean": float((mean_m["mape_pct"] - rec["mape_pct"]) / mean_m["mape_pct"] * 100.0)
                if mean_m["mape_pct"] > 0
                else 0.0,
            }
        comparisons[target] = per_target
    return comparisons


# ---------------------------------------------------------------------------
# Applicability domain
# ---------------------------------------------------------------------------


def build_domain(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    designs = [r["design"] for r in rows]
    first = designs[0]
    fixed = {k: (int(first[k]) if k == "n_vias" else float(first[k])) for k in FIXED_RAW_DOMAIN_FIELDS}
    pitch_levels = sorted({float(d["pitch_x_mm"]) for d in designs})
    ratios = sorted({float(d["n_cols"]) / float(d["n_rows"]) for d in designs})
    shape_pairs = sorted({(int(d["n_rows"]), int(d["n_cols"])) for d in designs})
    X = np.array([r["features"] for r in rows], dtype=float)
    bounds = {
        name: [float(X[:, i].min()), float(X[:, i].max())]
        for i, name in enumerate(FEATURE_NAMES)
    }
    return {
        "domain_id": "coupled_layout_research_v018_observed_factorial_box",
        "fixed_raw_parameters": fixed,
        "raw_parameter_abs_tol": 1e-9,
        "observed_shapes_n_rows_n_cols": [[int(a), int(b)] for a, b in shape_pairs],
        "observed_patterns": sorted({str(d["pattern"]) for d in designs}),
        "observed_pitch_levels_mm": pitch_levels,
        "observed_col_row_ratio_levels": ratios,
        "feature_bounds": bounds,
        "pitch_x_must_equal_pitch_y": True,
        "rule": (
            "In-domain only for the 12 observed factorial combinations: n_vias=20; (n_rows,n_cols) in "
            "{(5,4),(4,5)}; pattern in {rect,staggered}; pitch_x_mm == pitch_y_mm in {1.0,1.2,1.4} mm; all fixed raw "
            "parameters equal to the 20 degC coupled probe values. Anything else is OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION."
        ),
        "observed_design_count": len(rows),
    }


def check_applicability(design: dict[str, Any], domain: dict[str, Any]) -> dict[str, Any]:
    reasons: list[str] = []
    if not isinstance(design, dict):
        return {
            "in_domain": False,
            "decision": "OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION",
            "fallback_to_real_simulation": True,
            "surrogate_prediction_allowed": False,
            "inside_feature_bounds": False,
            "outside_reasons": ["design_not_a_mapping"],
            "features": None,
        }
    tol = float(domain.get("raw_parameter_abs_tol", 1e-9))
    fixed = domain["fixed_raw_parameters"]
    for key, expected in fixed.items():
        if key not in design or design[key] is None:
            reasons.append(f"missing_parameter:{key}")
            continue
        try:
            val = float(design[key])
        except (TypeError, ValueError):
            reasons.append(f"non_numeric_parameter:{key}")
            continue
        if not math.isfinite(val) or abs(val - float(expected)) > tol * max(1.0, abs(float(expected))):
            reasons.append(f"raw_parameter_out_of_domain:{key}")
    for key in ("n_rows", "n_cols"):
        if key not in design or design[key] is None:
            reasons.append(f"missing_parameter:{key}")
            continue
        try:
            val = float(design[key])
        except (TypeError, ValueError):
            reasons.append(f"non_numeric_parameter:{key}")
            continue
        if not math.isfinite(val) or abs(val - round(val)) > 1e-9:
            reasons.append(f"non_integer_parameter:{key}")
    pattern = design.get("pattern")
    if pattern is None:
        reasons.append("missing_parameter:pattern")
    elif str(pattern) not in domain["observed_patterns"]:
        reasons.append(f"unobserved_pattern:{pattern}")
    shape_ok = True
    for key in ("n_rows", "n_cols"):
        if key in design and design[key] is not None:
            try:
                if abs(float(design[key]) - round(float(design[key]))) > 1e-9:
                    shape_ok = False
            except (TypeError, ValueError):
                shape_ok = False
    if shape_ok and "n_rows" in design and "n_cols" in design:
        rows_i, cols_i = int(round(float(design["n_rows"]))), int(round(float(design["n_cols"])))
        if [rows_i, cols_i] not in domain["observed_shapes_n_rows_n_cols"]:
            reasons.append(f"unobserved_shape:n_rows={rows_i},n_cols={cols_i}")
        if "n_vias" in design:
            try:
                if int(round(float(design["n_vias"]))) != rows_i * cols_i:
                    reasons.append("n_vias_not_equal_rows_times_cols")
            except (TypeError, ValueError):
                pass
    for key in ("pitch_x_mm", "pitch_y_mm"):
        if key not in design or design[key] is None:
            reasons.append(f"missing_parameter:{key}")
    pitch_x = pitch_y = None
    if "pitch_x_mm" in design and "pitch_y_mm" in design:
        try:
            pitch_x = float(design["pitch_x_mm"])
            pitch_y = float(design["pitch_y_mm"])
        except (TypeError, ValueError):
            reasons.append("non_numeric_parameter:pitch")
        else:
            if not (math.isfinite(pitch_x) and math.isfinite(pitch_y)):
                reasons.append("non_finite_parameter:pitch")
            else:
                if abs(pitch_x - pitch_y) > tol * max(1.0, abs(pitch_x)):
                    reasons.append("pitch_x_not_equal_pitch_y")
                levels = domain["observed_pitch_levels_mm"]
                if not any(abs(pitch_x - lvl) <= tol * max(1.0, abs(lvl)) for lvl in levels):
                    reasons.append(f"unobserved_pitch_level_mm:{pitch_x:g}")
    features: list[float] | None = None
    inside_bounds = False
    try:
        features = design_feature_vector(design)
        inside_bounds = True
        bounds = domain["feature_bounds"]
        for i, name in enumerate(FEATURE_NAMES):
            lo, hi = bounds[name]
            if features[i] < lo - tol or features[i] > hi + tol:
                inside_bounds = False
                reasons.append(f"feature_outside_box:{name}")
    except Exception:
        features = None
        inside_bounds = False
    # Map feature-box violation to domain reason if shape/pitch alone did not.
    if features is not None:
        ratio = features[1]
        if not any(abs(ratio - r) <= 1e-9 for r in domain["observed_col_row_ratio_levels"]):
            if not any(reason.startswith("unobserved_shape") or reason.startswith("feature_outside_box") for reason in reasons):
                reasons.append(f"unobserved_col_row_ratio:{ratio:g}")
    reasons = list(dict.fromkeys(reasons))
    in_domain = len(reasons) == 0
    return {
        "in_domain": in_domain,
        "decision": "IN_DOMAIN" if in_domain else "OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION",
        "fallback_to_real_simulation": not in_domain,
        "surrogate_prediction_allowed": in_domain,
        "inside_feature_bounds": bool(inside_bounds),
        "outside_reasons": reasons,
        "features": features,
    }


# ---------------------------------------------------------------------------
# Model artifact (JSON coefficients, no pickle)
# ---------------------------------------------------------------------------


def build_model_artifact(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    X = np.array([r["features"] for r in rows], dtype=float)
    fitted = {}
    scaler_mean = None
    scaler_scale = None
    for target in TARGETS:
        y = np.array([float(r["targets"][target]) for r in rows], dtype=float)
        fit = fit_linear_model(X, y, kind="linear", alpha=1.0)
        fitted[target] = fit
        if scaler_mean is None:
            scaler_mean = [float(v) for v in fit["base_mean"]]
            scaler_scale = [float(v) for v in fit["base_scale"]]
        else:
            if not (
                np.allclose(fit["base_mean"], np.asarray(scaler_mean), rtol=0, atol=1e-15)
                and np.allclose(fit["base_scale"], np.asarray(scaler_scale), rtol=0, atol=1e-15)
            ):
                raise RuntimeError("scaler mismatch across targets (features must be target-independent)")
    ideal = rows[0]["ideal_resistances_ohm"]
    model = {
        "schema": SCHEMA + "_model",
        "schema_version": SCHEMA_VERSION,
        "candidate_id": CANDIDATE_ID,
        "model_name": RECOMMENDED_MODEL_NAME,
        "status": STATUS,
        "hardware_status": HARDWARE_STATUS,
        "research_only": True,
        "promotion_eligible": False,
        "db_registered": False,
        "model_format": "json_linear_coefficients_no_pickle",
        "pickle_or_joblib_used": False,
        "model_type": "standardized_ridge_linear",
        "alpha": 1.0,
        "n_effective_parameters": 4,
        "feature_names": list(FEATURE_NAMES),
        "feature_units": dict(FEATURE_UNITS),
        "feature_definitions": dict(FEATURE_DEFINITIONS),
        "target_names": list(TARGETS),
        "scaler": {"mean": scaler_mean, "scale": scaler_scale},
        "intercept": {t: float(fitted[t]["intercept"]) for t in TARGETS},
        "coefficients_scaled": {t: [float(v) for v in fitted[t]["coefficients"]] for t in TARGETS},
        "ideal_resistances_ohm": {
            "r_sheet_ideal_ohm": float(ideal["r_sheet_ideal_ohm"]),
            "r_barrel_ideal_ohm": float(ideal["r_barrel_ideal_ohm"]),
            "r_total_ideal_ohm": float(ideal["r_total_ideal_ohm"]),
            "single_via_r_dc_ohm": float(ideal["single_via_r_dc_ohm"]),
        },
        "prediction_formula": (
            "for each target t: pred_t = intercept[t] + sum_i coefficients_scaled[t][i] * "
            "(feature_i(design) - scaler.mean[i]) / scaler.scale[i]. "
            "Power targets satisfy pred_p_total = pred_K * r_total_ideal_ohm and "
            "pred_p_barrel = pred_S * r_barrel_ideal_ohm by construction of the 12-row fit."
        ),
        "applicability_domain": build_domain(rows),
        "usage_restrictions": [
            "UNVERIFIED_RESEARCH_ONLY exploratory candidate; not validated for engineering use.",
            "No prediction is allowed when check_applicability() returns in_domain=False; fall back to real FEMM simulation.",
            "Never mix with fixed-0 V v003 L2 DC target; never use for AC loss, thermal, 3-D, manufacturing or design release.",
            "Hardware NOT_RELEASED.",
        ],
    }
    return model


def predict_with_model_artifact(model: dict[str, Any], design: dict[str, Any]) -> dict[str, float]:
    if model.get("model_format") != "json_linear_coefficients_no_pickle":
        raise ValueError("unsupported model artifact format")
    if list(model.get("feature_names", [])) != FEATURE_NAMES:
        raise ValueError("model feature names do not match FEATURE_NAMES")
    x = np.array(design_feature_vector(design), dtype=float)
    mean = np.array(model["scaler"]["mean"], dtype=float)
    scale = np.array(model["scaler"]["scale"], dtype=float)
    z = (x - mean) / scale
    out: dict[str, float] = {}
    for target in model["target_names"]:
        coef = np.array(model["coefficients_scaled"][target], dtype=float)
        out[target] = float(model["intercept"][target] + float(z @ coef))
    return out


# ---------------------------------------------------------------------------
# Probes / status / payload builders
# ---------------------------------------------------------------------------


def build_applicability_probes(rows: Sequence[dict[str, Any]], model_artifact: dict[str, Any]) -> list[dict[str, Any]]:
    fills = {t: float(v) for t, v in physics_baseline_values(rows).items()}
    domain = model_artifact["applicability_domain"]
    by_id = {r["coupon_id"]: dict(r["design"]) for r in rows}
    base = dict(by_id["layout20-r5c4-rect-p1.2"])
    specs: list[tuple[str, str, dict[str, Any], str]] = [
        (
            "in_domain_r5c4_rect_p1.2",
            "observed_layout",
            dict(by_id["layout20-r5c4-rect-p1.2"]),
            "Observed training layout used as a domain sanity check only; not an independent validation point.",
        ),
        (
            "in_domain_r4c5_staggered_p1.4",
            "observed_layout",
            dict(by_id["layout20-r4c5-staggered-p1.4"]),
            "Observed training layout used as a domain sanity check only; not an independent validation point.",
        ),
        (
            "ood_intermediate_pitch_1.1mm",
            "out_of_domain_probe",
            {**base, "pitch_x_mm": 1.1, "pitch_y_mm": 1.1},
            "Pitch 1.1 mm lies inside the numeric range but is an unobserved factor level; conservative rule rejects it.",
        ),
        (
            "ood_unseen_shape_r2c10_n20",
            "out_of_domain_probe",
            {**base, "n_rows": 2, "n_cols": 10, "n_vias": 20},
            "Unseen 2x10 shape with same via count; outside observed shape set and col_row_ratio box.",
        ),
        (
            "ood_via_count_25_r5c5",
            "out_of_domain_probe",
            {**base, "n_rows": 5, "n_cols": 5, "n_vias": 25},
            "Different via count N=25; model only covers N=20.",
        ),
        (
            "ood_barrel_length_2.0mm",
            "out_of_domain_probe",
            {**base, "barrel_length_mm": 2.0},
            "Raw barrel-length change; physics of R_b and coupled network changes outside training domain.",
        ),
        (
            "ood_temperature_60c",
            "out_of_domain_probe",
            {**base, "temp_c": 60.0},
            "Temperature is an input parameter, not predicted; 60 degC is outside the 20 degC training point.",
        ),
        (
            "ood_pitch_x_ne_pitch_y",
            "out_of_domain_probe",
            {**base, "pitch_x_mm": 1.2, "pitch_y_mm": 1.4},
            "Anisotropic pitch not present in the 12-layout square-pitch grid.",
        ),
    ]
    probes: list[dict[str, Any]] = []
    for probe_id, role, design, note in specs:
        app = check_applicability(design, domain)
        entry: dict[str, Any] = {
            "probe_id": probe_id,
            "role": role,
            "design_summary": {
                k: design.get(k)
                for k in (
                    "n_rows",
                    "n_cols",
                    "n_vias",
                    "pattern",
                    "pitch_x_mm",
                    "pitch_y_mm",
                    "barrel_length_mm",
                    "temp_c",
                )
                if k in design
            },
            "in_domain": app["in_domain"],
            "decision": app["decision"],
            "fallback_to_real_simulation": app["fallback_to_real_simulation"],
            "outside_reasons": app["outside_reasons"],
            "inside_feature_bounds": app["inside_feature_bounds"],
            "features": app["features"],
            "surrogate_prediction_used": bool(app["in_domain"]),
            "prediction": None,
            "note": note,
        }
        if app["in_domain"]:
            entry["prediction"] = predict_with_model_artifact(model_artifact, design)
        else:
            entry["prediction_withheld"] = True
        probes.append(entry)
    return probes


def build_research_status() -> dict[str, Any]:
    checks = {
        "n_samples_ge_30": {"pass": False, "observed": 12, "required": ">= 30"},
        "replicated_designs_for_pure_error": {"pass": False, "observed": 0, "required": ">= 1 replicate per factor combination"},
        "independent_untouched_verification_split": {
            "pass": False,
            "observed": "no untouched split outside the 12-layout grid; LOOCV/LOFO are internal cross-validation only",
            "required": "independent held-out family/verification designs outside the 12-layout grid",
        },
        "variation_in_raw_geometry_material_parameters": {
            "pass": False,
            "observed": "only pattern, n_rows/n_cols and pitch vary; n_vias, finished_diameter_mm, plating_um, barrel_length_mm, inlet_length_mm, pad_width_mm, edge_margin_mm, copper_thickness_um, temp_c, total_current_a are constant",
            "required": "multi-level variation in raw geometry/material/operating parameters",
        },
        "l4_measurement_validation": {"pass": False, "observed": "none", "required": "independent L4 measurements"},
        "db_registered_and_official_gate": {"pass": False, "observed": "isolated JSON candidate, not registered", "required": "would violate isolation; not applicable"},
    }
    return {
        "status": STATUS,
        "status_detail": STATUS_DETAIL,
        "status_meaning": (
            "Exploratory research-only candidate fitted and cross-validated on 12 L2 coupled-barrel layouts. "
            "Not verified for any engineering decision, not registered in the main database, not promoted."
        ),
        "verdict": "EXPLORATORY_ONLY_INSUFFICIENT_FOR_RELEASE",
        "hardware_status": HARDWARE_STATUS,
        "promotion_eligible": False,
        "release_gate_pass": False,
        "release_gate_checks": checks,
        "sample_size": 12,
        "n_families": 4,
        "varying_factors": 3,
        "replicates": 0,
        "db_registered": False,
        "main_db_modified": False,
        "v003_modified": False,
        "design_release_allowed": False,
        "manufacturing_use_allowed": False,
        "note": (
            "Even though internal cross-validation errors are small on this narrow grid, 12 points without replicates "
            "or an untouched verification split cannot pass any research release gate. Status stays UNVERIFIED_RESEARCH_ONLY; "
            "hardware stays NOT_RELEASED."
        ),
    }


def build_evaluation(rows: Sequence[dict[str, Any]], source_meta: dict[str, Any]) -> dict[str, Any]:
    results = evaluate_all(rows)
    ideal = rows[0]["ideal_resistances_ohm"]
    r_total_ideal = float(ideal["r_total_ideal_ohm"])
    r_barrel_ideal = float(ideal["r_barrel_ideal_ohm"])
    actual_k = np.array([r["targets"]["geometry_factor_total"] for r in rows], dtype=float)
    actual_s = np.array([r["targets"]["sharing_factor"] for r in rows], dtype=float)
    actual_pt = np.array([r["targets"]["p_total_w_at_1a_20c"] for r in rows], dtype=float)
    actual_pb = np.array([r["targets"]["p_barrel_w_at_1a_20c"] for r in rows], dtype=float)
    identity = {
        "p_total_w_at_1a_20c_equals_K_times_r_total_ideal": {
            "max_rel_residual": float(np.max(np.abs(actual_pt - actual_k * r_total_ideal) / actual_pt)),
            "r_total_ideal_ohm": r_total_ideal,
        },
        "p_barrel_w_at_1a_20c_equals_S_times_r_barrel_ideal": {
            "max_rel_residual": float(np.max(np.abs(actual_pb - actual_s * r_barrel_ideal) / actual_pb)),
            "r_barrel_ideal_ohm": r_barrel_ideal,
        },
    }
    # Predicted-target identity consistency across every model and scheme.
    max_pred_rel = 0.0
    for scheme in ("loocv", "lofo"):
        for model_name in MODEL_NAMES:
            pred_k = np.array(results[scheme]["targets"]["geometry_factor_total"]["models"][model_name]["held_out"]["predicted"])
            pred_s = np.array(results[scheme]["targets"]["sharing_factor"]["models"][model_name]["held_out"]["predicted"])
            pred_pt = np.array(results[scheme]["targets"]["p_total_w_at_1a_20c"]["models"][model_name]["held_out"]["predicted"])
            pred_pb = np.array(results[scheme]["targets"]["p_barrel_w_at_1a_20c"]["models"][model_name]["held_out"]["predicted"])
            max_pred_rel = max(
                max_pred_rel,
                float(np.max(np.abs(pred_pt - pred_k * r_total_ideal) / np.abs(pred_pt))),
                float(np.max(np.abs(pred_pb - pred_s * r_barrel_ideal) / np.abs(pred_pb))),
            )
    target_identities = {
        "observations": identity,
        "predicted_models_max_rel_residual": max_pred_rel,
        "note": "P_total and P_barrel are exact constant multiples of K_geom_total and S because R_total_ideal and R_barrel_ideal are identical for all 12 layouts; relative-error metrics therefore coincide by construction.",
    }
    model_definitions = [
        {
            "name": spec["name"],
            "family": spec["family"],
            "kind": spec["kind"],
            "alpha": spec["alpha"],
            "n_effective_parameters": spec["n_effective_parameters"],
            "description": spec["description"],
            "recommended": spec["name"] == RECOMMENDED_MODEL_NAME,
        }
        for spec in MODEL_SPECS
    ]
    probes = build_applicability_probes(rows, build_model_artifact(rows))
    evaluation = {
        "schema": SCHEMA + "_evaluation",
        "schema_version": SCHEMA_VERSION,
        "candidate_id": CANDIDATE_ID,
        "status": STATUS,
        "hardware_status": HARDWARE_STATUS,
        "research_only": True,
        "source": {
            "path": source_meta["path"],
            "sha256_canonical_lf": source_meta["sha256_canonical_lf"],
            "expected_sha256_canonical_lf": source_meta["expected_sha256_canonical_lf"],
            "sha256_matches_expected": source_meta["sha256_matches_expected"],
            "bytes_canonical_lf": source_meta["bytes_canonical_lf"],
            "read_only": True,
        },
        "recommended_model": RECOMMENDED_MODEL_NAME,
        "primary_target": PRIMARY_TARGET,
        "secondary_target": SECONDARY_TARGET,
        "targets": list(TARGETS),
        "target_metadata": TARGET_METADATA,
        "feature_names": list(FEATURE_NAMES),
        "feature_definitions": dict(FEATURE_DEFINITIONS),
        "sample_order": [r["coupon_id"] for r in rows],
        "families_by_sample": [r["family"] for r in rows],
        "observations": [
            {
                "coupon_id": r["coupon_id"],
                "family": r["family"],
                "design": r["design"],
                "features": r["features"],
                "targets": r["targets"],
            }
            for r in rows
        ],
        "protocol": {
            "loocv": {
                "folds": 12,
                "description": "Strict leave-one-layout-out: for each held-out layout, feature standardization, scaling and model coefficients are fit only on the other 11 layouts.",
                "fold_definitions": fold_definitions(rows, "loocv"),
            },
            "lofo": {
                "folds": 4,
                "description": "Strict leave-one-family-out: family = r{n_rows}_{pattern} (4 families x 3 pitches); for each held-out family, standardization and model fit use only the other 3 families (9 layouts) and all 3 layouts of the held-out family are predicted.",
                "fold_definitions": fold_definitions(rows, "lofo"),
            },
            "leakage_guards": [
                "features depend only on design fields (pattern, n_rows, n_cols, pitch_x_mm); targets and solver outputs never enter the feature vector",
                "folds are disjoint: held-out ids never appear in that fold's train_ids (verified in tests)",
                "scaler means/scales and all coefficients are estimated inside each fold from training rows only",
                "no hyperparameter tuning on held-out folds; all alphas are pre-specified constants",
                "no layout appears in both training and held-out sets within any fold",
            ],
        },
        "model_definitions": model_definitions,
        "results": results,
        "comparisons": _build_comparisons(results),
        "target_identities": target_identities,
        "applicability_domain": build_domain(rows),
        "applicability_probes": probes,
        "research_status": build_research_status(),
        "limitations": list(LIMITATIONS),
    }
    return evaluation


def build_metadata(
    rows: Sequence[dict[str, Any]],
    source_meta: dict[str, Any],
    evaluation: dict[str, Any],
    model_artifact: dict[str, Any],
    created_at: str,
    out_display_path: str | None = None,
) -> dict[str, Any]:
    validation = source_meta["source_validation"]
    X = np.array([r["features"] for r in rows], dtype=float)
    obs = evaluation["observations"]
    metadata: dict[str, Any] = {
        "schema": SCHEMA,
        "schema_version": SCHEMA_VERSION,
        "candidate_id": CANDIDATE_ID,
        "model_id": MODEL_ID,
        "status": STATUS,
        "status_detail": STATUS_DETAIL,
        "tier_label": TIER_LABEL,
        "hardware_status": HARDWARE_STATUS,
        "created_at": created_at,
        "scope": (
            "Isolated V0.1.8 research-only candidate on the 12-layout N=20 coupled-barrel 0 Hz 2-D FEMM summary; "
            "transparent 3-factor linear/ridge baseline, strict LOOCV (12 folds) and leave-one-family-out (4 folds); "
            "teaching coupon only; NOT_RELEASED; no AC / 3-D / thermal claim; not for manufacturing or design release."
        ),
        "isolation": {
            "isolated_research_candidate": True,
            "registered_in_main_db": False,
            "main_db_path_touched": "databases/simulation_factory.sqlite (not opened or modified)",
            "v003_model_touched": False,
            "v003_model_id": "via-coupon-kgeom-dc",
            "mixed_with_fixed0v_v003_training_data": False,
            "promotion_or_release_performed": False,
            "design_release_allowed": False,
            "hardware_status": HARDWARE_STATUS,
            "purpose": "research methodology / error-characterisation only; never a design tool",
        },
        "source": {
            "path": source_meta["path"],
            "read_only": True,
            "schema": SOURCE_SCHEMA,
            "sha256_canonical_lf": source_meta["sha256_canonical_lf"],
            "expected_sha256_canonical_lf": source_meta["expected_sha256_canonical_lf"],
            "sha256_matches_expected": source_meta["sha256_matches_expected"],
            "pinned_default_sha256_canonical_lf": source_meta["pinned_default_sha256_canonical_lf"],
            "matches_pinned_default": source_meta["matches_pinned_default"],
            "sha256_raw_bytes": source_meta["sha256_raw_bytes"],
            "bytes_raw": source_meta["bytes_raw"],
            "bytes_canonical_lf": source_meta["bytes_canonical_lf"],
            "hash_method": source_meta["hash_method"],
        },
        "source_validation": validation,
        "dataset": {
            "n_layouts": len(rows),
            "n_families": len(set(r["family"] for r in rows)),
            "families": {
                fam: {
                    "coupon_ids": [r["coupon_id"] for r in rows if r["family"] == fam],
                    "pitches_mm": sorted(float(r["design"]["pitch_x_mm"]) for r in rows if r["family"] == fam),
                }
                for fam in sorted({r["family"] for r in rows})
            },
            "factorial_design": "2 shapes (r5c4, r4c5) x 2 patterns (rect, staggered) x 3 pitches (1.0, 1.2, 1.4 mm) = 12 layouts, 0 replicate layouts",
            "varying_factors": {
                "pattern_staggered": [float(X[:, 0].min()), float(X[:, 0].max())],
                "col_row_ratio": [float(X[:, 1].min()), float(X[:, 1].max())],
                "pitch_mm": [float(X[:, 2].min()), float(X[:, 2].max())],
            },
            "feature_bounds": {
                name: [float(X[:, i].min()), float(X[:, i].max())]
                for i, name in enumerate(FEATURE_NAMES)
            },
            "feature_levels": {
                "pattern_staggered": sorted({float(v) for v in X[:, 0]}),
                "col_row_ratio": sorted({float(v) for v in X[:, 1]}),
                "pitch_mm": sorted({float(v) for v in X[:, 2]}),
            },
            "fixed_design_parameters": validation["common_design_parameters"],
            "ideal_resistances_ohm": validation["ideal_resistances_ohm"],
            "targets": TARGET_METADATA,
            "target_identities": evaluation["target_identities"],
            "sample_order": [r["coupon_id"] for r in rows],
        },
        "features": {
            "model_feature_names": list(FEATURE_NAMES),
            "definitions": dict(FEATURE_DEFINITIONS),
            "units": dict(FEATURE_UNITS),
            "source_of_features": "design parameters only (pattern, n_rows, n_cols, pitch_x_mm); available before any solver run",
            "descriptive_only_not_in_model": [
                "n_vias (constant 20)",
                "n_rows (linearly dependent on col_row_ratio at fixed n_vias=20)",
                "n_cols (linearly dependent on col_row_ratio at fixed n_vias=20)",
                "pitch_x_mm / pitch_y_mm equality (validated in domain; equal in all 12 layouts)",
                "finished_diameter_mm, plating_um, barrel_length_mm, inlet_length_mm, pad_width_mm, edge_margin_mm, copper_thickness_um, temp_c, total_current_a (constant across 12 layouts; kept in applicability domain)",
                "excluded target-derived or post-solve quantities: sharing_factor, K_geom_*, p_sheet/p_barrel/p_total, via currents, mesh counts, solver residuals",
            ],
            "leakage_guard": "design_feature_vector accepts only design parameters; tests confirm target perturbations leave features and held-out predictions unchanged for the held-out fold",
        },
        "recommended_model": {
            "name": RECOMMENDED_MODEL_NAME,
            "model_type": "standardized_ridge_linear",
            "alpha": 1.0,
            "n_effective_parameters": 4,
            "selection_rationale": (
                "Pre-specified simple/regularized linear trend on the 3 design factors; avoids choosing the higher-capacity "
                "interaction/poly2 models whose LOOCV gain does not survive LOFO. Selection is by parsimony and LOFO "
                "robustness, not by cherry-picking the best LOOCV number."
            ),
            "fit_scope": "all 12 layouts for the small saved model; reported LOOCV/LOFO metrics are out-of-fold estimates",
            "fitted_parameters_on_all_12": {
                "feature_names": list(FEATURE_NAMES),
                "scaler_mean": model_artifact["scaler"]["mean"],
                "scaler_scale": model_artifact["scaler"]["scale"],
                "intercept": model_artifact["intercept"],
                "coefficients_scaled": model_artifact["coefficients_scaled"],
                "ideal_resistances_ohm": model_artifact["ideal_resistances_ohm"],
            },
            "prediction_formula": model_artifact["prediction_formula"],
            "artifact_file": "model.json",
        },
        "model_candidates": evaluation["model_definitions"],
        "evaluation_summary": {
            "recommended_loocv": {
                t: evaluation["comparisons"][t]["loocv"] for t in TARGETS
            },
            "recommended_lofo": {
                t: evaluation["comparisons"][t]["lofo"] for t in TARGETS
            },
            "evaluation_file": "evaluation.json",
            "loocv_predictions_csv": "loocv_predictions.csv",
        },
        "applicability_domain": model_artifact["applicability_domain"],
        "research_status": evaluation["research_status"],
        "limitations": list(LIMITATIONS),
        "model_format": "JSON coefficients (no pickle/joblib); plain-text/JSON auditable",
        "pickle_or_joblib_used": False,
        "artifacts": {
            "directory": out_display_path or _display_path(DEFAULT_OUT_DIR),
            "metadata_json": "metadata.json",
            "evaluation_json": "evaluation.json",
            "model_json": "model.json",
            "loocv_predictions_csv": "loocv_predictions.csv",
            "artifact_manifest_json": "artifact_manifest.json",
            "documentation_md": None,
        },
        "software": {
            "python": sys.version.split()[0],
            "numpy": np.__version__,
            "metrics_function": "planarmag.experiments.models.regression_metrics",
            "solver_calls": 0,
        },
        "observation_count_check": len(obs) == 12,
    }
    return metadata


# ---------------------------------------------------------------------------
# CSV / Markdown rendering
# ---------------------------------------------------------------------------


def render_predictions_csv(evaluation: dict[str, Any], target: str = PRIMARY_TARGET) -> str:
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(
        [
            "scheme",
            "target",
            "model",
            "coupon_id",
            "family",
            "actual",
            "predicted",
            "abs_error",
            "rel_error_pct",
            "signed_error",
        ]
    )
    order = evaluation["sample_order"]
    families = evaluation["families_by_sample"]
    for scheme in ("loocv", "lofo"):
        block = evaluation["results"][scheme]["targets"][target]
        actual = block["actual"]
        for spec in evaluation["model_definitions"]:
            model = block["models"][spec["name"]]
            ho = model["held_out"]
            for i, cid in enumerate(order):
                writer.writerow(
                    [
                        scheme,
                        target,
                        spec["name"],
                        cid,
                        families[i],
                        format(actual[i], ".17g"),
                        format(ho["predicted"][i], ".17g"),
                        format(ho["abs_error"][i], ".17g"),
                        format(ho["rel_error_pct"][i], ".17g"),
                        format(ho["signed_error"][i], ".17g"),
                    ]
                )
    return buf.getvalue()


def _md_metrics_table(evaluation: dict[str, Any], scheme: str, target: str) -> list[str]:
    lines = [
        "| 模型 | 参数数 | MAPE % | 最大相对误差 % | R² | RMSE | MAE | 平均偏差（预测−实际） |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    block = evaluation["results"][scheme]["targets"][target]
    for spec in evaluation["model_definitions"]:
        entry = block["models"][spec["name"]]
        m = entry["metrics"]
        name = f"`{spec['name']}`" + (" ★" if spec["recommended"] else "")
        lines.append(
            "| "
            + " | ".join(
                [
                    name,
                    str(spec["n_effective_parameters"]),
                    _fmt(m["mape_pct"]),
                    _fmt(m["max_abs_rel_error_pct"]),
                    _fmt(m["r2"]),
                    _fmt(m["rmse"]),
                    _fmt(m["mae"]),
                    _fmt(m["mean_error_bias"]),
                ]
            )
            + " |"
        )
    return lines


def render_markdown(metadata: dict[str, Any], evaluation: dict[str, Any]) -> str:
    src = metadata["source"]
    rs = evaluation["research_status"]
    rec = evaluation["recommended_model"]
    lines: list[str] = []
    lines.append("# V0.1.8 耦合 N=20 布局独立研究级代理候选（`coupled-layout-research-v018`）")
    lines.append("")
    lines.append(
        f"- 候选 ID：`{CANDIDATE_ID}`；状态：**`{metadata['status']}`**（`{metadata['status_detail']}`）；硬件状态：**`{HARDWARE_STATUS}`**"
    )
    lines.append(f"- 生成时间（UTC）：{metadata['created_at']}")
    lines.append(
        f"- 只读数据源：`{src['path']}`；规范 LF 文本 SHA-256 `{src['sha256_canonical_lf']}`，"
        f"与固定期望 `{src['expected_sha256_canonical_lf']}` 一致：`{src['sha256_matches_expected']}`；"
        f"原始字节 SHA-256 `{src['sha256_raw_bytes']}`（{src['bytes_raw']} 字节）。"
    )
    lines.append(
        "- 隔离边界：**不进入主数据库 `databases/simulation_factory.sqlite`，不修改/不混入 v003 `via-coupon-kgeom-dc` 固定 0 V L2 DC 模型或旧数据集；不晋级、不发布；硬件 `NOT_RELEASED`**。"
    )
    lines.append("")
    lines.append("## 1. 结论摘要")
    lines.append("")
    lines.append(
        f"- 样本：12 个 N=20 耦合布局、4 个几何族（`r5c4`/`r4c5` × `rect`/`staggered`）、3 个 pitch 水平（1.0/1.2/1.4 mm），构成 2×2×3 全因子、**0 个重复点**；仅 3 个设计因子变化。"
    )
    lines.append(
        f"- 目标：主目标 `geometry_factor_total`（K_geom_total）、副目标 `sharing_factor`（S），以及由精确恒等式关联的 `p_total_w_at_1a_20c` 与 `p_barrel_w_at_1a_20c`（相对误差指标与 K/S 完全一致，见 §3）。"
    )
    comp = evaluation["comparisons"]["geometry_factor_total"]
    comp_s = evaluation["comparisons"]["sharing_factor"]
    lines.append(
        f"- 推荐简单候选 `{rec}`（3 个透明设计特征 + 截距，4 个有效参数）："
        f"K_geom_total 的 LOOCV MAPE **{_fmt(comp['loocv']['recommended_mape_pct'])}%**、最大相对误差 **{_fmt(comp['loocv']['recommended_max_abs_rel_error_pct'])}%**、R² **{_fmt(comp['loocv']['recommended_r2'])}**；"
        f"LOFO MAPE **{_fmt(comp['lofo']['recommended_mape_pct'])}%**、最大相对误差 **{_fmt(comp['lofo']['recommended_max_abs_rel_error_pct'])}%**、R² **{_fmt(comp['lofo']['recommended_r2'])}**。"
    )
    lines.append(
        f"- 同一推荐候选对 S：LOOCV MAPE **{_fmt(comp_s['loocv']['recommended_mape_pct'])}%**、R² **{_fmt(comp_s['loocv']['recommended_r2'])}**；"
        f"LOFO MAPE **{_fmt(comp_s['lofo']['recommended_mape_pct'])}%**、R² **{_fmt(comp_s['lofo']['recommended_r2'])}**。"
    )
    lines.append(
        f"- 对比纯物理基线（K=1, S=1, R_ideal）：K 的 LOOCV MAPE 从 **{_fmt(comp['loocv']['physics_baseline_mape_pct'])}%** 降到 **{_fmt(comp['loocv']['recommended_mape_pct'])}%**（降低 {_fmt(comp['loocv']['mape_reduction_pct_vs_physics'], 2)}%）；"
        f"LOFO 从 **{_fmt(comp['lofo']['physics_baseline_mape_pct'])}%** 降到 **{_fmt(comp['lofo']['recommended_mape_pct'])}%**（降低 {_fmt(comp['lofo']['mape_reduction_pct_vs_physics'], 2)}%）；"
        f"S 的 LOOCV 从 **{_fmt(comp_s['loocv']['physics_baseline_mape_pct'])}%** 降到 **{_fmt(comp_s['loocv']['recommended_mape_pct'])}%**。"
    )
    lines.append(
        f"- 高复杂度交互/二次模型（7/10 参数）LOOCV 点估计略好，但 LOFO 明显恶化："
        f"`ridge_interactions_alpha1` K 的 LOFO MAPE {_fmt(evaluation['results']['lofo']['targets']['geometry_factor_total']['models']['ridge_interactions_alpha1']['metrics']['mape_pct'])}%、R² {_fmt(evaluation['results']['lofo']['targets']['geometry_factor_total']['models']['ridge_interactions_alpha1']['metrics']['r2'])}；"
        f"`ridge_poly2_alpha1` K 的 LOFO MAPE {_fmt(evaluation['results']['lofo']['targets']['geometry_factor_total']['models']['ridge_poly2_alpha1']['metrics']['mape_pct'])}%、R² {_fmt(evaluation['results']['lofo']['targets']['geometry_factor_total']['models']['ridge_poly2_alpha1']['metrics']['r2'])}。12 点不足以支持交互/二次项，不采纳。"
    )
    lines.append(
        f"- **状态判定：`{rs['status']}`**（`{rs['verdict']}`），`release_gate_pass={rs['release_gate_pass']}`、`promotion_eligible={rs['promotion_eligible']}`。原因：12 点、无重复、无独立未触碰验证集、原始材料/几何/温度参数几乎全为常数。"
    )
    lines.append("")
    lines.append("## 2. 数据源校验与 12 点观测")
    lines.append("")
    sv = metadata["source_validation"]
    failed = [k for k, v in sv["checks"].items() if not v]
    lines.append(
        f"- 源校验：`{sv['n_layouts']}` 个布局、`{sv['n_families']}` 个几何族、全部布局 `VERIFIED`；校验项 {len(sv['checks'])} 项，失败 {len(failed)} 项；"
        f"身份残差容限 `{sv['tolerance_rel']:.0e}`。"
    )
    resid = sv["max_rel_residuals"]
    lines.append(
        f"- 恒等式最大相对残差：via 电流求和 `{_fmt(resid['sum_via_currents_vs_i_total'])}`，S 重算 `{_fmt(resid['sharing_factor_vs_currents'])}`，"
        f"P_barrel=R_b·ΣI² `{_fmt(resid['p_barrel_vs_Rb_sum_I2'])}`，P_total=P_sheet+P_barrel `{_fmt(resid['p_total_vs_sheet_plus_barrel'])}`，"
        f"K_geom_total `{_fmt(resid['K_geom_total_vs_power_over_ideal'])}`。"
    )
    ideal = sv["ideal_resistances_ohm"]
    lines.append(
        f"- 公共理想电阻（12 点完全相同）：R_sheet_ideal={_fmt(ideal['r_sheet_ideal_ohm'] * 1e3)} mΩ，R_barrel_ideal={_fmt(ideal['r_barrel_ideal_ohm'] * 1e3)} mΩ，"
        f"R_total_ideal={_fmt(ideal['r_total_ideal_ohm'] * 1e3)} mΩ，单孔 R_b={_fmt(ideal['single_via_r_dc_ohm'] * 1e3)} mΩ（1 A, 20 °C）。"
    )
    lines.append("")
    lines.append("| coupon_id | 族 | staggered | col/row | pitch mm | K_geom_total | S | P_total W (1 A) | P_barrel W (1 A) |")
    lines.append("|---|---|---:|---:|---:|---:|---:|---:|---:|")
    for ob in evaluation["observations"]:
        d = ob["design"]
        t = ob["targets"]
        lines.append(
            f"| `{ob['coupon_id']}` | `{ob['family']}` | {d['pattern']} | {_fmt(d['n_cols'] / d['n_rows'], 2)} | {_fmt(d['pitch_x_mm'], 1)} | "
            f"{_fmt(t['geometry_factor_total'], 5)} | {_fmt(t['sharing_factor'], 5)} | {_fmt(t['p_total_w_at_1a_20c'], 4)} | {_fmt(t['p_barrel_w_at_1a_20c'], 4)} |"
        )
    lines.append("")
    lines.append("## 3. 目标、恒等式与透明特征")
    lines.append("")
    lines.append("- `K_geom_total = p_total_w / r_total_ideal_ohm = R_total_eff / R_total_ideal`（主目标）。")
    lines.append("- `S = N·ΣI_k²/I_total² = r_barrel_eff / r_barrel_ideal`（副目标，电流分配不均匀度）。")
    lines.append(
        f"- `p_total_w_at_1a_20c = K_geom_total × R_total_ideal`、`p_barrel_w_at_1a_20c = S × R_barrel_ideal`：源观测最大相对残差分别为 "
        f"`{_fmt(evaluation['target_identities']['observations']['p_total_w_at_1a_20c_equals_K_times_r_total_ideal']['max_rel_residual'])}` 与 "
        f"`{_fmt(evaluation['target_identities']['observations']['p_barrel_w_at_1a_20c_equals_S_times_r_barrel_ideal']['max_rel_residual'])}`；"
        f"所有候选预测的两条恒等式最大相对残差 `{_fmt(evaluation['target_identities']['predicted_models_max_rel_residual'])}`。"
    )
    lines.append("")
    lines.append("| 特征 | 定义（仅使用设计参数，求解前可得） | 12 点取值 |")
    lines.append("|---|---|---|")
    levels = metadata["dataset"]["feature_levels"]
    for name in FEATURE_NAMES:
        lines.append(f"| `{name}` | {FEATURE_DEFINITIONS[name]} | {', '.join(_fmt(v, 2) for v in levels[name])} |")
    lines.append("")
    lines.append(
        "- `n_vias=20`、`n_rows`/`n_cols`（由 `col_row_ratio` 与固定 20 孔线性决定）、`pitch_x==pitch_y` 以及 finished_diameter、plating、barrel_length、inlet_length、pad_width、edge_margin、copper_thickness、temp_c、total_current_a 在 12 点中均为常数：保留在适用域校验中，不放入模型矩阵以避免秩亏。"
    )
    lines.append(
        "- 防泄漏：特征只来自 `design` 的 pattern/n_rows/n_cols/pitch_x_mm；目标、via 电流、网格数、求解残差等求解后量一律排除；测试以目标扰动验证 held-out 预测不变。"
    )
    lines.append("")
    lines.append("## 4. 候选模型与评估协议")
    lines.append("")
    lines.append("| 候选模型 | 类别 | 有效参数 | 说明 |")
    lines.append("|---|---|---:|---|")
    for spec in evaluation["model_definitions"]:
        name = f"`{spec['name']}`" + (" ★推荐" if spec["recommended"] else "")
        lines.append(f"| {name} | {spec['family']} | {spec['n_effective_parameters']} | {spec['description']} |")
    lines.append("")
    lines.append(
        "- 推荐 `ridge_linear_3factor_alpha1` 为**预先指定的简单候选**（alpha=1.0 固定、3 个特征、4 个参数），理由是简约和 LOFO 稳健性；不是从 LOOCV 榜单里挑选最好点估计的结果。"
    )
    lines.append(
        "- LOOCV：12 折，每折留出 1 个布局，标准化统计量与模型系数只用其余 11 个布局拟合；所有目标/候选/折均无超参搜索。"
    )
    lines.append(
        "- LOFO（留一族）：族定义为 `r{n_rows}_{pattern}`，共 4 族（r5_rect、r5_staggered、r4_rect、r4_staggered），每折留出整族 3 个 pitch 点，用其余 3 族 9 点拟合后预测留出族。"
    )
    lines.append(
        "- 说明：LOOCV/LOFO 都是同一 12 点网格上的内部交叉验证，**不是独立未触碰验证集**；LOFO 训练折仍包含相同的因子水平，只检验缺失族组合的交互外推。"
    )
    lines.append("")
    lines.append("## 5. LOOCV 结果（12 折）")
    lines.append("")
    for target in TARGETS:
        lines.append(f"### 目标 `{target}`")
        lines.append("")
        lines.extend(_md_metrics_table(evaluation, "loocv", target))
        lines.append("")
    lines.append("## 6. Leave-one-family-out 结果（4 折）")
    lines.append("")
    for target in TARGETS:
        lines.append(f"### 目标 `{target}`")
        lines.append("")
        lines.extend(_md_metrics_table(evaluation, "lofo", target))
        lines.append("")
    lines.append("### 推荐模型的留一族分族表现")
    lines.append("")
    lines.append("| 目标 | 留出族 | n | MAPE % | 最大相对误差 % | R² | 平均偏差 |")
    lines.append("|---|---|---:|---:|---:|---:|---:|")
    for target in (PRIMARY_TARGET, SECONDARY_TARGET):
        entry = evaluation["results"]["lofo"]["targets"][target]["models"][rec]
        for fam in sorted(entry["per_family"]):
            m = entry["per_family"][fam]["metrics"]
            lines.append(
                f"| `{target}` | `{fam}` | {m['n']} | {_fmt(m['mape_pct'])} | {_fmt(m['max_abs_rel_error_pct'])} | {_fmt(m['r2'])} | {_fmt(m['mean_error_bias'])} |"
            )
    lines.append("")
    lines.append("## 7. 与简单基线对比及复杂度观察")
    lines.append("")
    lines.append("| 目标 | 方案 | 物理基线 MAPE % | 均值基线 MAPE % | 推荐 MAPE % | 较物理基线降低 % | 较均值基线降低 % |")
    lines.append("|---|---|---:|---:|---:|---:|---:|")
    for target in TARGETS:
        for scheme in ("loocv", "lofo"):
            c = evaluation["comparisons"][target][scheme]
            lines.append(
                f"| `{target}` | {scheme.upper()} | {_fmt(c['physics_baseline_mape_pct'])} | {_fmt(c['mean_baseline_mape_pct'])} | "
                f"{_fmt(c['recommended_mape_pct'])} | {_fmt(c['mape_reduction_pct_vs_physics'], 2)} | {_fmt(c['mape_reduction_pct_vs_mean'], 2)} |"
            )
    lines.append("")
    fp = metadata["recommended_model"]["fitted_parameters_on_all_12"]
    lines.append("全 12 点重新拟合的推荐模型标准化系数（截距为标准化特征=0 时的目标均值；`pattern_staggered`、`col_row_ratio`、`pitch_mm` 顺序）：")
    lines.append("")
    lines.append("| 目标 | 截距 | coef(pattern_staggered) | coef(col_row_ratio) | coef(pitch_mm) |")
    lines.append("|---|---:|---:|---:|---:|")
    for target in TARGETS:
        coefs = fp["coefficients_scaled"][target]
        lines.append(
            f"| `{target}` | {_fmt(fp['intercept'][target])} | {_fmt(coefs[0])} | {_fmt(coefs[1])} | {_fmt(coefs[2])} |"
        )
    lines.append("")
    lines.append(
        "- 观察（仅限这 12 点趋势）：三个因子系数均为正，即在该网格内 staggered、较大 `col_row_ratio`（r4c5 相对 r5c4）与较大 pitch 对应更高的 K_geom_total 与 S；这是数据内相关性，不是普适设计规则。"
    )
    lines.append(
        "- 复杂度：OLS、Ridge(alpha=1/10) 的 LOOCV 与 LOFO 均明显优于物理/均值基线；交互项/二次项虽然把 LOOCV 点估计进一步压低，但 LOFO 误差和 R² 显著恶化（见 §1、§6），是 12 点小样本过拟合的典型信号，因此不作为候选模型保存。"
    )
    lines.append("")
    lines.append("## 8. 适用域与域外行为")
    lines.append("")
    dom = evaluation["applicability_domain"]
    lines.append(
        f"- 适用域：仅限 12 个已观测组合——`n_vias=20`，形状 `{dom['observed_shapes_n_rows_n_cols']}`，pattern {dom['observed_patterns']}，"
        f"`pitch_x==pitch_y` 且 pitch ∈ {dom['observed_pitch_levels_mm']} mm，所有固定原始参数与 20 °C 耦合探测一致（容差 {dom['raw_parameter_abs_tol']:.0e}）。"
    )
    lines.append(
        f"- 域外规则：任何不满足条件的输入 → `OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION`；模型不输出可用于决策的点预测（预测被扣留），必须回退真实 FEMM 仿真。"
    )
    lines.append("")
    lines.append("| 探针 | 角色 | 域内 | 决策 | 域外原因 | 代理预测是否使用 | 预测（仅域内） |")
    lines.append("|---|---|---|---|---|---|---|")
    for probe in evaluation["applicability_probes"]:
        reasons = "; ".join(probe["outside_reasons"]) if probe["outside_reasons"] else "—"
        if probe["in_domain"] and probe["prediction"]:
            pred_txt = (
                f"K={_fmt(probe['prediction']['geometry_factor_total'], 5)}, "
                f"S={_fmt(probe['prediction']['sharing_factor'], 5)}"
            )
        else:
            pred_txt = "扣留（回退真实仿真）"
        lines.append(
            f"| `{probe['probe_id']}` | {probe['role']} | {probe['in_domain']} | `{probe['decision']}` | {reasons} | {probe['surrogate_prediction_used']} | {pred_txt} |"
        )
    lines.append("")
    lines.append("## 9. 状态、限制与后续")
    lines.append("")
    lines.append(f"- 状态：**`{rs['status']}`**（`{rs['verdict']}`）；`release_gate_pass={rs['release_gate_pass']}`；`hardware_status={rs['hardware_status']}`；不注册主 DB、不改 v003、不晋级/发布。")
    lines.append("- 未通过的发布前检查：")
    for key, item in rs["release_gate_checks"].items():
        lines.append(f"  - `{key}`：pass={item['pass']}；观测：{item['observed']}；要求：{item['required']}")
    lines.append("")
    lines.append("限制：")
    for item in evaluation["limitations"]:
        lines.append(f"- {item}")
    lines.append("")
    lines.append("后续若要把研究候选升级为可复用的科研模型（仍非制造放行），至少需要：")
    lines.append("")
    lines.append("- 扩展更多几何族（不同 n_rows×n_cols、非方形/非等 pitch）、不同 N（如 12/24/32 孔）与原始材料/几何参数水平（d_finished、plating、barrel_length、pad_width、copper_thickness、温度/电流）；")
    lines.append("- 每个组合至少重复网格/求解设置以估计离散/网格不确定度，并对更多布局做网格收敛（当前仅最佳布局有 mesh sensitivity）；")
    lines.append("- 预留真正未触碰的外部验证族/验证集（不出现在任何 LOOCV/LOFO/选型中），并另行定义研究发布门；")
    lines.append("- 与独立 L4 测量或 3-D/AC 证据交叉核对（当前仅为 2-D DC 0 Hz 等温耦合模型）；")
    lines.append("- 在此之前保持 `UNVERIFIED_RESEARCH_ONLY`、`NOT_RELEASED`，仅作方法学研究记录。")
    lines.append("")
    lines.append("## 10. 产物")
    lines.append("")
    lines.append("- `metadata.json`：数据源/哈希/特征/推荐模型/适用域/状态限制；")
    lines.append("- `evaluation.json`：LOOCV 与 LOFO 的全部逐折预测、误差、指标、基线对比、域探针、状态；")
    lines.append("- `model.json`：纯 JSON 线性系数（无 pickle/joblib），仅研究用，含适用域与禁用说明；")
    lines.append("- `loocv_predictions.csv`：主目标 `geometry_factor_total` 在 LOOCV/LOFO 下全部候选模型的逐点预测/误差表；")
    lines.append("- `artifact_manifest.json`：上述产物（不含自身）字节数与 SHA-256；")
    lines.append(f"- 文档：`{metadata.get('documentation', {}).get('path', 'docs/research/coupled_layout_candidate_v018.md')}`。")
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Orchestration / CLI
# ---------------------------------------------------------------------------


def build_deliverables(
    data: dict[str, Any],
    source_meta: dict[str, Any],
    *,
    created_at: str,
    doc_display_path: str,
    out_display_path: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], str, str]:
    rows = extract_layout_rows(data)
    evaluation = build_evaluation(rows, source_meta)
    model_artifact = build_model_artifact(rows)
    metadata = build_metadata(
        rows,
        source_meta,
        evaluation,
        model_artifact,
        created_at,
        out_display_path=out_display_path,
    )
    metadata["artifacts"]["documentation_md"] = doc_display_path
    doc_text = render_markdown(metadata, evaluation)
    metadata["documentation"] = {
        "path": doc_display_path,
        "bytes": len(doc_text.encode("utf-8")),
        "sha256": hashlib.sha256(doc_text.encode("utf-8")).hexdigest(),
    }
    csv_text = render_predictions_csv(evaluation)
    # sanitize/validate all JSON-native outputs (also verifies finiteness)
    metadata = _sanitize_json(metadata)
    evaluation = _sanitize_json(evaluation)
    model_artifact = _sanitize_json(model_artifact)
    return metadata, evaluation, model_artifact, csv_text, doc_text


def write_deliverables(
    out_dir: str | Path,
    doc_path: str | Path,
    metadata: dict[str, Any],
    evaluation: dict[str, Any],
    model_artifact: dict[str, Any],
    csv_text: str,
    doc_text: str,
) -> dict[str, Any]:
    out = Path(out_dir)
    doc = Path(doc_path)
    out.mkdir(parents=True, exist_ok=True)
    write_text(doc, doc_text)
    write_text(out / "loocv_predictions.csv", csv_text)
    write_json(out / "model.json", model_artifact, indent=2)
    write_text(
        out / "evaluation.json",
        json.dumps(_sanitize_json(evaluation), ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n",
    )
    write_json(out / "metadata.json", metadata, indent=2)
    files: dict[str, dict[str, Any]] = {}
    for name in ("metadata.json", "evaluation.json", "model.json", "loocv_predictions.csv"):
        p = out / name
        raw = p.read_bytes()
        files[name] = {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
    manifest = {
        "schema": SCHEMA + "_artifact_manifest",
        "schema_version": SCHEMA_VERSION,
        "candidate_id": CANDIDATE_ID,
        "status": STATUS,
        "hardware_status": HARDWARE_STATUS,
        "research_only": True,
        "pickle_or_joblib_used": False,
        "files": files,
        "documentation": {
            "path": metadata.get("documentation", {}).get("path", _display_path(doc)),
            "bytes": metadata.get("documentation", {}).get("bytes"),
            "sha256": metadata.get("documentation", {}).get("sha256"),
        },
        "manifest_excludes_self": True,
    }
    write_json(out / "artifact_manifest.json", manifest, indent=2)
    return manifest


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Train/evaluate isolated V0.1.8 coupled-layout research candidate (no DB/solver).")
    parser.add_argument("--source", default=str(ROOT / SOURCE_REL_PATH), help="Read-only coupled full summary JSON path.")
    parser.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR), help="Artifact output directory.")
    parser.add_argument("--doc", default=str(DEFAULT_DOC_PATH), help="Markdown research note output path.")
    parser.add_argument(
        "--expected-sha256",
        default=EXPECTED_SOURCE_SHA256_CANONICAL_LF,
        help="Expected canonical-LF SHA-256 of the source summary (pinned by default).",
    )
    parser.add_argument("--created-at", default=None, help="Optional ISO timestamp override for deterministic regeneration tests.")
    args = parser.parse_args(argv)
    try:
        data, source_meta = load_source_summary(args.source, args.expected_sha256)
    except SourceDataError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    created_at = args.created_at or datetime.now(timezone.utc).isoformat(timespec="seconds")
    doc_path = Path(args.doc)
    metadata, evaluation, model_artifact, csv_text, doc_text = build_deliverables(
        data,
        source_meta,
        created_at=created_at,
        doc_display_path=_display_path(doc_path),
        out_display_path=_display_path(args.out_dir),
    )
    manifest = write_deliverables(args.out_dir, doc_path, metadata, evaluation, model_artifact, csv_text, doc_text)
    comp = evaluation["comparisons"]["geometry_factor_total"]
    print(f"source: {source_meta['path']} sha256_canonical_lf={source_meta['sha256_canonical_lf']} (verified)")
    print(f"status: {metadata['status']} | hardware: {HARDWARE_STATUS} | isolated research-only")
    print(
        "K_geom_total recommended "
        f"LOOCV MAPE={comp['loocv']['recommended_mape_pct']:.4f}% R2={comp['loocv']['recommended_r2']:.4f} | "
        f"LOFO MAPE={comp['lofo']['recommended_mape_pct']:.4f}% R2={comp['lofo']['recommended_r2']:.4f} | "
        f"physics LOOCV MAPE={comp['loocv']['physics_baseline_mape_pct']:.4f}%"
    )
    print(f"artifacts: {_display_path(args.out_dir)} ({len(manifest['files'])} files + manifest); doc: {metadata['documentation']['path']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
