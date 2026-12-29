#!/usr/bin/env python
"""V0.1.7 isothermal temperature sensitivity / loss-budget post-processing for
all 12 coupled N=20 layouts (read-only; no FEMM/AEDT run).

Input (read-only)
-----------------
``artifacts/data_factory/femm_coupled_probe/n20_full/n20_coupled_full_summary.json``
    V0.1.3/V0.1.5 L2 FEMM 2-D DC 0 Hz coupled lumped-Rb probe at 20 degC for all
    12 N=20 layouts. The SHA-256 is pinned below and verified before any number
    is used.

What is computed
----------------
Using ``rho(T) = rho20 * (1 + alpha20 * (T - 20 degC))`` via
``planarmag.analytical.conductor.copper_resistivity`` (rho20 = 1.724e-8 ohm*m,
alpha20 = 3.93e-3 /K), the resistivity factors ``f(T) = rho(T)/rho20`` are
1.0 (20 degC), 1.1572 (60 degC) and 1.3144 (100 degC). Under the explicit
assumption that ALL copper conductors (2-D sheet and every via barrel wall) are
at one uniform isothermal temperature T, geometry/boundary conditions are
unchanged and the lumped barrel resistance scales linearly
``R_b(T) = f(T) R_b(20)`` while ``G(T) = G(20)/f(T)``, the coupled linear system

    (I_N + G_vv diag(R_b)) I = -G_vi V_in
    I_total = G_ii V_in + G_iv diag(R_b) I

has an invariant dimensionless solution: at fixed total current the via currents
``I_k`` (hence ``S = N sum(I_k^2)/I_total^2``, ``K_geom_sheet`` and
``K_geom_total``) are unchanged while terminal voltage and every copper loss
scale by ``f(T)``. For the 66.64 A RMS via-group teaching current and the
0.25 W barrel-loss budget this yields P_sheet(T), P_barrel(T), P_total(T),
budget pass counts and fixed-S N_min at 20/60/100 degC, plus the old fixed-0 V
upper-bound reference scaled with the same factor.

Explicit limits
---------------
Temperature is only a uniform-isothermal model parameter, NOT a prediction of
actual winding temperature rise and NOT a thermal design. Self-heating,
temperature gradients, thermal feedback, AC skin/proximity/eddy effects, 3-D
geometry, core/dielectric/contact losses are NOT modeled. No new solver data
are created. The old fixed-0 V model is an upper-bound reference only and is
not mixed with coupled metrics or the fixed-0 V surrogate target. Hardware
remains NOT_RELEASED.

Outputs (compact, < 150 KB JSON)
--------------------------------
Default: ``artifacts/benchmark-001/n20_coupled_temperature_v017.json`` and
``.md``. Existing summaries, scripts and DB are untouched.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from pathlib import Path
from typing import Any, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.analytical.conductor import copper_resistivity  # noqa: E402
from planarmag.core.constants import (  # noqa: E402
    COPPER_ALPHA_20_PER_K,
    COPPER_RHO_20_OHM_M,
    REFERENCE_TEMP_C,
)
from planarmag.core.io import write_json, write_text  # noqa: E402

SCHEMA = "n20_coupled_temperature_v017"
SCHEMA_VERSION = "1.0"
ASSESSMENT_ID = "n20_coupled_temperature_v017"
STATUS = "VERIFIED_NUMERICAL_POSTPROCESS_OF_L2_DC_PROBE"
STATUS_MEANING = (
    "Read-only deterministic post-processing of the VERIFIED V0.1.3/V0.1.5 12-layout 20 degC "
    "0 Hz 2-D coupled-barrel FEMM summary; source SHA-256 verified. Values at 60/100 degC are "
    "isothermal linear-rho(T) scaling inferences from the 20 degC solution, not new solver runs "
    "and not a prediction of actual winding temperature."
)

SOURCE_SCHEMA = "femm_n20_coupled_full_summary_v1"
# Pinned V0.1.3/V0.1.5 source digest (196,687 bytes). A changed source requires
# an explicit review and re-pin.
EXPECTED_SOURCE_SHA256 = "88b4afdc2ac12dfecc0590becd81a8b36396b54a37a3bbee68bac6c59f381fcc"


def _canonical_text_bytes(raw: bytes) -> bytes:
    """Canonical LF text bytes for cross-platform source hashing/sizing."""
    return raw.replace(b"\r\n", b"\n").replace(b"\r", b"\n")

SOURCE_SUMMARY = (
    ROOT / "artifacts" / "data_factory" / "femm_coupled_probe" / "n20_full" / "n20_coupled_full_summary.json"
)
V015_SUMMARY = ROOT / "artifacts" / "benchmark-001" / "n20_coupled_loss_summary.json"
OUT_JSON = ROOT / "artifacts" / "benchmark-001" / "n20_coupled_temperature_v017.json"
OUT_MD = ROOT / "artifacts" / "benchmark-001" / "n20_coupled_temperature_v017.md"

TEMPERATURES_C = (20.0, 60.0, 100.0)
I_RMS_A = 66.64
P_BUDGET_BARREL_W = 0.25
N_VIAS = 20
EXPECTED_N_LAYOUTS = 12
MAX_JSON_BYTES = 150 * 1024
IDENTITY_TOLERANCE_REL = 1e-9
SCALING_IDENTITY_TOLERANCE_REL = 1e-12
V015_TOLERANCE_REL = 1e-9

EXPECTED_COUPON_IDS = tuple(
    f"layout20-r{rows}c{cols}-{pattern}-p{pitch:.1f}"
    for (rows, cols) in ((5, 4), (4, 5))
    for pattern in ("rect", "staggered")
    for pitch in (1.0, 1.2, 1.4)
)

REQUIRED_DESIGN_FIELDS = (
    "n_rows",
    "n_cols",
    "n_vias",
    "pattern",
    "pitch_x_mm",
    "pitch_y_mm",
    "pad_width_mm",
    "finished_diameter_mm",
    "plating_um",
    "barrel_length_mm",
    "copper_thickness_um",
    "temp_c",
)
REQUIRED_COUPLED_FIELDS = (
    "i_total_a",
    "sum_via_current_a",
    "sharing_factor",
    "geometry_factor_total",
    "geometry_factor_sheet",
    "p_sheet_w",
    "p_barrel_w",
    "p_total_w",
    "r_sheet_eff_ohm",
    "r_barrel_eff_ohm",
    "r_total_eff_ohm",
    "r_sheet_ideal_ohm",
    "r_barrel_ideal_ohm",
    "r_total_ideal_ohm",
    "single_via_r_dc_ohm",
    "v_in_v",
    "via_current_max_over_mean",
    "via_current_min_over_mean",
)
REQUIRED_FIXED0V_FIELDS = (
    "i_total_a",
    "sum_via_current_a",
    "sharing_factor",
    "geometry_factor_total",
    "geometry_factor_sheet",
    "p_sheet_w",
    "p_barrel_w",
    "p_total_w",
    "r_sheet_eff_ohm",
    "r_barrel_eff_ohm",
    "r_total_eff_ohm",
    "r_sheet_ideal_ohm",
    "r_barrel_ideal_ohm",
    "r_total_ideal_ohm",
    "single_via_r_dc_ohm",
    "via_current_max_over_mean",
    "via_current_min_over_mean",
)
IDENTITY_KEYS = (
    "sum_via_currents_equals_i_total",
    "sharing_factor_from_via_currents",
    "p_barrel_from_Rb_sum_I2",
    "p_sheet_equals_r_sheet_eff_times_i_total_squared",
    "p_total_equals_sheet_plus_barrel",
    "v_in_equals_p_total_over_i_total",
    "K_geom_sheet_equals_r_eff_over_r_ideal",
    "K_geom_total_equals_r_eff_over_r_ideal",
    "fixed0v_sum_via_currents_equals_i_total",
    "fixed0v_sharing_factor_from_via_currents",
    "fixed0v_p_barrel_from_Rb_sum_I2",
    "fixed0v_p_sheet_equals_r_sheet_eff_times_i_total_squared",
    "fixed0v_p_total_equals_sheet_plus_barrel",
    "fixed0v_K_geom_sheet_equals_r_eff_over_r_ideal",
    "fixed0v_K_geom_total_equals_r_eff_over_r_ideal",
)


class SourceDataError(ValueError):
    """Raised when a read-only source summary is missing, malformed or inconsistent."""


# ---------------------------------------------------------------------------
# Generic helpers
# ---------------------------------------------------------------------------


def _reject_json_constant(token: str) -> Any:
    raise ValueError(f"non-finite JSON constant {token!r} is not allowed")


def strict_json_loads(text: str) -> Any:
    """Parse JSON while rejecting NaN/Infinity/-Infinity constants."""
    return json.loads(text, parse_constant=_reject_json_constant)


def _is_finite_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _rel_diff(a: float, b: float) -> float:
    return abs(float(a) - float(b)) / max(abs(float(b)), 1e-300)


def _display_path(path: Path) -> str:
    p = Path(path)
    try:
        return p.resolve().relative_to(ROOT.resolve()).as_posix()
    except ValueError:
        return p.as_posix()


def temp_key(temp_c: float) -> str:
    t = float(temp_c)
    if t.is_integer():
        return str(int(t))
    return f"{t:g}"


def rho_factor(temp_c: float) -> float:
    """f(T) = rho(T)/rho20 using repo copper_resistivity (linear alpha model)."""
    return copper_resistivity(float(temp_c)) / COPPER_RHO_20_OHM_M


def linear_rho_factor(temp_c: float) -> float:
    """Explicit linear formula 1 + alpha20 * (T - 20 degC)."""
    return 1.0 + COPPER_ALPHA_20_PER_K * (float(temp_c) - REFERENCE_TEMP_C)


def barrel_budget_pass(p_barrel_w: float, budget_w: float = P_BUDGET_BARREL_W) -> bool:
    """Budget check P_barrel <= budget (inclusive, same convention as V0.1.5)."""
    p = float(p_barrel_w)
    b = float(budget_w)
    if not (math.isfinite(p) and p >= 0.0):
        raise ValueError(f"p_barrel_w must be finite and >= 0, got {p_barrel_w!r}")
    if not (math.isfinite(b) and b > 0.0):
        raise ValueError(f"budget_w must be finite and > 0, got {budget_w!r}")
    return bool(p <= b)


def n_min_fixed_S(
    p_barrel_w: float,
    n_vias: int = N_VIAS,
    budget_w: float = P_BUDGET_BARREL_W,
) -> int:
    """Fixed-S teaching estimate N_min = ceil(N * P_barrel(N) / budget).

    Same convention as ``scripts/assess_n20_coupled_loss.py``: the sharing factor
    S is kept at its N=20 value when N is changed. This is an order-of-magnitude
    teaching sensitivity, not a design rule.
    """
    if not isinstance(n_vias, int) or isinstance(n_vias, bool) or n_vias < 1:
        raise ValueError(f"n_vias must be an integer >= 1, got {n_vias!r}")
    if not (math.isfinite(float(budget_w)) and float(budget_w) > 0.0):
        raise ValueError(f"budget_w must be finite and > 0, got {budget_w!r}")
    p = float(p_barrel_w)
    if not (math.isfinite(p) and p >= 0.0):
        raise ValueError(f"p_barrel_w must be finite and >= 0, got {p_barrel_w!r}")
    return max(1, int(math.ceil(n_vias * p / float(budget_w))))


def _range(values: Sequence[float]) -> list[float]:
    vals = [float(v) for v in values]
    if not vals:
        raise ValueError("cannot compute a range of an empty sequence")
    return [min(vals), max(vals)]


def _min_coupon(pairs: Sequence[tuple[str, float]]) -> str:
    return min(pairs, key=lambda kv: (float(kv[1]), kv[0]))[0]


def _max_coupon(pairs: Sequence[tuple[str, float]]) -> str:
    return max(pairs, key=lambda kv: (float(kv[1]), kv[0]))[0]


# ---------------------------------------------------------------------------
# Read-only source loading and validation
# ---------------------------------------------------------------------------


def _check_number(mapping: Mapping[str, Any], key: str, prefix: str, errors: list[str], *, require_positive: bool = True) -> float | None:
    if not isinstance(mapping, Mapping):
        errors.append(f"{prefix} must be an object")
        return None
    if key not in mapping:
        errors.append(f"{prefix}.{key} is missing")
        return None
    value = mapping[key]
    if not _is_finite_number(value):
        errors.append(f"{prefix}.{key} must be a finite number (got {value!r})")
        return None
    fv = float(value)
    if require_positive and not (fv > 0.0):
        errors.append(f"{prefix}.{key} must be > 0 (got {value!r})")
        return None
    if not require_positive and fv < 0.0:
        errors.append(f"{prefix}.{key} must be >= 0 (got {value!r})")
        return None
    return fv


def _check_current_list(mapping: Mapping[str, Any], prefix: str, n_vias: int, i_total: float | None, errors: list[str]) -> None:
    currents = mapping.get("via_currents_a") if isinstance(mapping, Mapping) else None
    if not isinstance(currents, list):
        errors.append(f"{prefix}.via_currents_a must be a list")
        return
    if len(currents) != n_vias:
        errors.append(f"{prefix}.via_currents_a must have {n_vias} entries (got {len(currents)})")
        return
    total = 0.0
    for idx, value in enumerate(currents):
        if not _is_finite_number(value):
            errors.append(f"{prefix}.via_currents_a[{idx}] must be a finite number (got {value!r})")
            return
        fv = float(value)
        if fv < 0.0:
            errors.append(f"{prefix}.via_currents_a[{idx}] must be >= 0 (got {value!r})")
            return
        total += fv
    if i_total is not None and i_total > 0.0 and not (abs(total - i_total) <= 1e-6 * i_total):
        errors.append(
            f"{prefix}.via_currents_a sum {total!r} differs from i_total_a {i_total!r} by more than 1e-6 relative"
        )


def validate_source_summary(data: Any) -> None:
    """Validate the structure and internal completeness of the full summary.

    Raises ``SourceDataError`` with collected messages instead of returning a
    partially validated object.
    """
    errors: list[str] = []
    if not isinstance(data, dict):
        raise SourceDataError("source summary root must be a JSON object")
    if data.get("schema") != SOURCE_SCHEMA:
        errors.append(f"schema must be {SOURCE_SCHEMA!r} (got {data.get('schema')!r})")
    if data.get("status") != "VERIFIED":
        errors.append(f"status must be 'VERIFIED' (got {data.get('status')!r})")
    if data.get("verified") is not True:
        errors.append(f"verified must be true (got {data.get('verified')!r})")
    if data.get("complete") is not True:
        errors.append(f"complete must be true (got {data.get('complete')!r})")

    common = data.get("common_parameters")
    if not isinstance(common, dict):
        errors.append("common_parameters must be an object")
    else:
        n_common = common.get("n_vias")
        if not (_is_finite_number(n_common) and int(n_common) == N_VIAS and float(n_common) == float(N_VIAS)):
            errors.append(f"common_parameters.n_vias must be {N_VIAS} (got {n_common!r})")
        t_common = _check_number(common, "temp_c", "common_parameters", errors)
        if t_common is not None and t_common != REFERENCE_TEMP_C:
            errors.append(f"common_parameters.temp_c must be {REFERENCE_TEMP_C} (got {t_common!r})")
        i_common = _check_number(common, "total_current_a", "common_parameters", errors)
        if i_common is not None and abs(i_common - 1.0) > 1e-9:
            errors.append(f"common_parameters.total_current_a must be 1.0 (got {i_common!r})")

    layouts = data.get("layouts")
    if not isinstance(layouts, list):
        errors.append("layouts must be a list")
    elif len(layouts) != EXPECTED_N_LAYOUTS:
        errors.append(f"layouts must contain {EXPECTED_N_LAYOUTS} entries (got {len(layouts)})")

    if isinstance(layouts, list) and len(layouts) == EXPECTED_N_LAYOUTS:
        seen_ids: set[str] = set()
        seen_ranks: list[int] = []
        for idx, layout in enumerate(layouts):
            prefix = f"layouts[{idx}]"
            if not isinstance(layout, dict):
                errors.append(f"{prefix} must be an object")
                continue
            cid = layout.get("coupon_id")
            if not isinstance(cid, str) or not cid:
                errors.append(f"{prefix}.coupon_id must be a non-empty string")
            elif cid in seen_ids:
                errors.append(f"{prefix}.coupon_id duplicates {cid!r}")
            else:
                seen_ids.add(cid)
            if layout.get("status") != "VERIFIED":
                errors.append(f"{prefix}.status must be 'VERIFIED' (got {layout.get('status')!r})")
            if layout.get("verified") is not True:
                errors.append(f"{prefix}.verified must be true (got {layout.get('verified')!r})")
            failed = layout.get("failed_checks")
            if failed not in (None, []):
                errors.append(f"{prefix}.failed_checks must be empty (got {failed!r})")
            rank = layout.get("fixed0v_rank")
            if isinstance(rank, int) and not isinstance(rank, bool):
                seen_ranks.append(rank)

            design = layout.get("design")
            n_vias_layout: int | None = None
            if not isinstance(design, dict):
                errors.append(f"{prefix}.design must be an object")
            else:
                for key in REQUIRED_DESIGN_FIELDS:
                    if key not in design:
                        errors.append(f"{prefix}.design.{key} is missing")
                nv = design.get("n_vias")
                if _is_finite_number(nv) and float(nv) == float(N_VIAS):
                    n_vias_layout = N_VIAS
                elif nv is not None:
                    errors.append(f"{prefix}.design.n_vias must be {N_VIAS} (got {nv!r})")
                if not isinstance(design.get("pattern"), str) or not design.get("pattern"):
                    errors.append(f"{prefix}.design.pattern must be a non-empty string")
                for key in ("n_rows", "n_cols", "pitch_x_mm", "pitch_y_mm", "pad_width_mm", "finished_diameter_mm", "plating_um", "barrel_length_mm", "copper_thickness_um"):
                    _check_number(design, key, f"{prefix}.design", errors)
                dt = _check_number(design, "temp_c", f"{prefix}.design", errors)
                if dt is not None and dt != REFERENCE_TEMP_C:
                    errors.append(f"{prefix}.design.temp_c must be {REFERENCE_TEMP_C} (got {dt!r})")

            barrel = layout.get("barrel_resistance")
            if not isinstance(barrel, dict):
                errors.append(f"{prefix}.barrel_resistance must be an object")
            else:
                _check_number(barrel, "rho_effective_ohm_m", f"{prefix}.barrel_resistance", errors)
                _check_number(barrel, "single_via_r_dc_ohm", f"{prefix}.barrel_resistance", errors)
                _check_number(barrel, "via_barrel_area_m2", f"{prefix}.barrel_resistance", errors)
                bt = _check_number(barrel, "temp_c", f"{prefix}.barrel_resistance", errors)
                if bt is not None and bt != REFERENCE_TEMP_C:
                    errors.append(f"{prefix}.barrel_resistance.temp_c must be {REFERENCE_TEMP_C} (got {bt!r})")

            coupled = layout.get("coupled")
            i_total = None
            if not isinstance(coupled, dict):
                errors.append(f"{prefix}.coupled must be an object")
            else:
                for key in REQUIRED_COUPLED_FIELDS:
                    val = _check_number(coupled, key, f"{prefix}.coupled", errors)
                    if key == "i_total_a":
                        i_total = val
                n_for_currents = n_vias_layout if n_vias_layout is not None else N_VIAS
                _check_current_list(coupled, f"{prefix}.coupled", n_for_currents, i_total, errors)
                if isinstance(barrel, dict) and _is_finite_number(barrel.get("single_via_r_dc_ohm")) and _is_finite_number(coupled.get("single_via_r_dc_ohm")):
                    a = float(barrel["single_via_r_dc_ohm"])
                    b = float(coupled["single_via_r_dc_ohm"])
                    if not (abs(a - b) <= 1e-12 * max(abs(a), abs(b))):
                        errors.append(f"{prefix}.barrel_resistance.single_via_r_dc_ohm differs from coupled.single_via_r_dc_ohm")

            fixed = layout.get("fixed_zero_volt_reference")
            fixed_metrics = fixed.get("metrics") if isinstance(fixed, dict) else None
            fixed_total = None
            if not isinstance(fixed_metrics, dict):
                errors.append(f"{prefix}.fixed_zero_volt_reference.metrics must be an object")
            else:
                for key in REQUIRED_FIXED0V_FIELDS:
                    val = _check_number(fixed_metrics, key, f"{prefix}.fixed_zero_volt_reference.metrics", errors)
                    if key == "i_total_a":
                        fixed_total = val
                _check_current_list(fixed, f"{prefix}.fixed_zero_volt_reference", N_VIAS, fixed_total, errors)

        if len(layouts) == EXPECTED_N_LAYOUTS and seen_ids and seen_ids != set(EXPECTED_COUPON_IDS):
            missing = sorted(set(EXPECTED_COUPON_IDS) - seen_ids)
            extra = sorted(seen_ids - set(EXPECTED_COUPON_IDS))
            errors.append(f"coupon_id set mismatch (missing={missing}, extra={extra})")
        if seen_ranks and sorted(seen_ranks) != list(range(1, EXPECTED_N_LAYOUTS + 1)):
            errors.append(f"fixed0v_rank values must be 1..{EXPECTED_N_LAYOUTS} (got {sorted(seen_ranks)})")

    if errors:
        shown = "; ".join(errors[:10])
        more = f" (+{len(errors) - 10} more)" if len(errors) > 10 else ""
        raise SourceDataError(f"invalid source summary: {shown}{more}")


def load_source_summary(path: str | Path, expected_sha256: str | None = EXPECTED_SOURCE_SHA256) -> tuple[dict[str, Any], dict[str, Any]]:
    """Read, hash, parse and validate the read-only full summary.

    Returns ``(data, meta)``. Missing files, hash mismatches, invalid JSON
    (including NaN/Infinity) and structural errors raise ``SourceDataError``.
    """
    p = Path(path)
    if not p.exists():
        raise SourceDataError(f"source summary not found: {p}")
    if not p.is_file():
        raise SourceDataError(f"source summary path is not a file: {p}")
    try:
        raw = p.read_bytes()
    except OSError as exc:
        raise SourceDataError(f"cannot read source summary {p}: {exc}") from exc
    canonical = _canonical_text_bytes(raw)
    sha = hashlib.sha256(canonical).hexdigest()
    if expected_sha256 is not None and sha != expected_sha256:
        raise SourceDataError(f"source summary SHA-256 mismatch: expected {expected_sha256}, got {sha}")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise SourceDataError(f"source summary is not valid UTF-8: {exc}") from exc
    try:
        data = strict_json_loads(text)
    except (ValueError, json.JSONDecodeError) as exc:
        raise SourceDataError(f"invalid JSON in source summary {p}: {exc}") from exc
    validate_source_summary(data)
    meta = {
        "path": _display_path(p),
        "sha256": sha,
        "expected_sha256": expected_sha256,
        "sha256_matches_expected": bool(expected_sha256 is None or sha == expected_sha256),
        "bytes": len(canonical),
        "read_only": True,
    }
    return data, meta


# ---------------------------------------------------------------------------
# Temperature-model / layout / summary computation
# ---------------------------------------------------------------------------


def build_temperature_model(temperatures_c: Sequence[float] = TEMPERATURES_C) -> dict[str, Any]:
    points = []
    max_identity_rel = 0.0
    for temp in temperatures_c:
        t = float(temp)
        rho = copper_resistivity(t)
        factor = rho_factor(t)
        linear = linear_rho_factor(t)
        rel = _rel_diff(factor, linear)
        max_identity_rel = max(max_identity_rel, rel)
        points.append(
            {
                "temp_c": t,
                "rho_ohm_m": rho,
                "rho_factor_vs_20c": factor,
                "rho_factor_linear_formula": linear,
                "rho_factor_identity_rel_diff": rel,
                "rho_factor_matches_linear_formula": bool(rel <= 1e-12),
            }
        )
    return {
        "model": "uniform_isothermal_linear_copper_resistivity",
        "formula": "rho(T) = rho20 * (1 + alpha20_per_k * (T - 20 degC))",
        "factor_formula": "f(T) = rho(T) / rho20 = 1 + alpha20_per_k * (T - 20 degC)",
        "rho20_ohm_m": COPPER_RHO_20_OHM_M,
        "alpha20_per_k": COPPER_ALPHA_20_PER_K,
        "reference_temp_c": REFERENCE_TEMP_C,
        "implementation": "planarmag.analytical.conductor.copper_resistivity",
        "barrel_resistance_formula": "R_b(T) = rho(T) * L_barrel / (pi * t * (d_finished + t)) = f(T) * R_b(20 degC)",
        "sheet_conductance_scaling": "G(T) = G(20 degC) / f(T)",
        "temperature_role": "input_parameter_of_uniform_isothermal_model_not_a_predicted_winding_temperature",
        "temperatures_c": [float(t) for t in temperatures_c],
        "points": points,
        "max_factor_identity_rel_diff": max_identity_rel,
        "all_factors_match_linear_formula": bool(max_identity_rel <= 1e-12),
    }


def analyze_layout(
    layout: Mapping[str, Any],
    temperatures: Sequence[float] = TEMPERATURES_C,
    i_rms: float = I_RMS_A,
    budget_w: float = P_BUDGET_BARREL_W,
    n_vias: int = N_VIAS,
) -> dict[str, Any]:
    """Scale one 20 degC coupled layout to the requested isothermal temperatures.

    Pure function: the source layout mapping is only read. Scaling branch is the
    fixed-total-current branch (P(T) = f(T) * P(20 degC) at 66.64 A RMS).
    """
    c = layout["coupled"]
    design = layout["design"]
    old = layout["fixed_zero_volt_reference"]["metrics"]
    old_block = layout["fixed_zero_volt_reference"]
    i2 = float(i_rms) ** 2

    # --- 20 degC values at the 66.64 A RMS teaching current -----------------
    p_sheet_20 = float(c["p_sheet_w"]) * i2
    p_barrel_20 = float(c["p_barrel_w"]) * i2
    p_total_20 = float(c["p_total_w"]) * i2
    old_p_sheet_20 = float(old["p_sheet_w"]) * i2
    old_p_barrel_20 = float(old["p_barrel_w"]) * i2
    old_p_total_20 = float(old["p_total_w"]) * i2

    # --- 20 degC data identity checks (no temperature dependence) -----------
    i_total = float(c["i_total_a"])
    via_currents = [float(x) for x in c["via_currents_a"]]
    sum_i2 = math.fsum(x * x for x in via_currents)
    sum_i = math.fsum(via_currents)
    s_recomputed = n_vias * sum_i2 / (i_total * i_total)
    p_barrel_recomputed = float(c["single_via_r_dc_ohm"]) * sum_i2
    old_i_total = float(old["i_total_a"])
    old_via_currents = [float(x) for x in old_block["via_currents_a"]]
    old_sum_i2 = math.fsum(x * x for x in old_via_currents)
    old_sum_i = math.fsum(old_via_currents)
    old_s_recomputed = n_vias * old_sum_i2 / (old_i_total * old_i_total)
    old_p_barrel_recomputed = float(old["single_via_r_dc_ohm"]) * old_sum_i2

    identity_rel_diffs = {
        "sum_via_currents_equals_i_total": _rel_diff(sum_i, i_total),
        "sharing_factor_from_via_currents": _rel_diff(s_recomputed, float(c["sharing_factor"])),
        "p_barrel_from_Rb_sum_I2": _rel_diff(p_barrel_recomputed, float(c["p_barrel_w"])),
        "p_sheet_equals_r_sheet_eff_times_i_total_squared": _rel_diff(
            float(c["p_sheet_w"]), float(c["r_sheet_eff_ohm"]) * i_total * i_total
        ),
        "p_total_equals_sheet_plus_barrel": _rel_diff(
            float(c["p_total_w"]), float(c["p_sheet_w"]) + float(c["p_barrel_w"])
        ),
        "v_in_equals_p_total_over_i_total": _rel_diff(float(c["v_in_v"]), float(c["p_total_w"]) / i_total),
        "K_geom_sheet_equals_r_eff_over_r_ideal": _rel_diff(
            float(c["geometry_factor_sheet"]), float(c["r_sheet_eff_ohm"]) / float(c["r_sheet_ideal_ohm"])
        ),
        "K_geom_total_equals_r_eff_over_r_ideal": _rel_diff(
            float(c["geometry_factor_total"]), float(c["r_total_eff_ohm"]) / float(c["r_total_ideal_ohm"])
        ),
        "fixed0v_sum_via_currents_equals_i_total": _rel_diff(old_sum_i, old_i_total),
        "fixed0v_sharing_factor_from_via_currents": _rel_diff(old_s_recomputed, float(old["sharing_factor"])),
        "fixed0v_p_barrel_from_Rb_sum_I2": _rel_diff(old_p_barrel_recomputed, float(old["p_barrel_w"])),
        "fixed0v_p_sheet_equals_r_sheet_eff_times_i_total_squared": _rel_diff(
            float(old["p_sheet_w"]), float(old["r_sheet_eff_ohm"]) * old_i_total * old_i_total
        ),
        "fixed0v_p_total_equals_sheet_plus_barrel": _rel_diff(
            float(old["p_total_w"]), float(old["p_sheet_w"]) + float(old["p_barrel_w"])
        ),
        "fixed0v_K_geom_sheet_equals_r_eff_over_r_ideal": _rel_diff(
            float(old["geometry_factor_sheet"]), float(old["r_sheet_eff_ohm"]) / float(old["r_sheet_ideal_ohm"])
        ),
        "fixed0v_K_geom_total_equals_r_eff_over_r_ideal": _rel_diff(
            float(old["geometry_factor_total"]), float(old["r_total_eff_ohm"]) / float(old["r_total_ideal_ohm"])
        ),
    }

    invariants: dict[str, Any] = {
        "sharing_factor_S": float(c["sharing_factor"]),
        "geometry_factor_total": float(c["geometry_factor_total"]),
        "geometry_factor_sheet": float(c["geometry_factor_sheet"]),
        "via_current_max_over_mean": float(c["via_current_max_over_mean"]),
        "via_current_min_over_mean": float(c["via_current_min_over_mean"]),
        "sharing_factor_recomputed_from_20c_via_currents": s_recomputed,
        "p_barrel_recomputed_from_20c_Rb_sum_I2_w_at_1a": p_barrel_recomputed,
        "fixed0v_upper_bound": {
            "sharing_factor_S": float(old["sharing_factor"]),
            "geometry_factor_total": float(old["geometry_factor_total"]),
            "geometry_factor_sheet": float(old["geometry_factor_sheet"]),
            "via_current_max_over_mean": float(old["via_current_max_over_mean"]),
            "via_current_min_over_mean": float(old["via_current_min_over_mean"]),
            "sharing_factor_recomputed_from_20c_via_currents": old_s_recomputed,
        },
        "temperature_invariance_basis": "uniform_isothermal_all_copper_scaling_f(T)",
        "identity_rel_diffs_20c": identity_rel_diffs,
        "max_identity_rel_diff_20c": max(identity_rel_diffs.values()),
    }

    base_20c = {
        "probe_current_a": i_total,
        "r_sheet_ideal_mohm": float(c["r_sheet_ideal_ohm"]) * 1e3,
        "r_sheet_eff_mohm": float(c["r_sheet_eff_ohm"]) * 1e3,
        "r_barrel_ideal_mohm": float(c["r_barrel_ideal_ohm"]) * 1e3,
        "r_barrel_eff_mohm": float(c["r_barrel_eff_ohm"]) * 1e3,
        "r_total_ideal_mohm": float(c["r_total_ideal_ohm"]) * 1e3,
        "r_total_eff_mohm": float(c["r_total_eff_ohm"]) * 1e3,
        "single_via_r_dc_mohm": float(c["single_via_r_dc_ohm"]) * 1e3,
        "barrel_r_b_over_ideal_ratio": float(c["r_barrel_eff_ohm"]) / float(c["r_barrel_ideal_ohm"]),
        "barrel_loss_share_of_total_at_20c": p_barrel_20 / p_total_20,
        "p_sheet_w": p_sheet_20,
        "p_barrel_w": p_barrel_20,
        "p_total_w": p_total_20,
    }

    base_key = temp_key(REFERENCE_TEMP_C) if any(float(t) == REFERENCE_TEMP_C for t in temperatures) else temp_key(temperatures[0])
    by_temperature: dict[str, Any] = {}
    for temp in temperatures:
        t = float(temp)
        key = temp_key(t)
        f = rho_factor(t)
        p_sheet_t = p_sheet_20 * f
        p_barrel_t = p_barrel_20 * f
        p_total_t = p_total_20 * f
        old_p_sheet_t = old_p_sheet_20 * f
        old_p_barrel_t = old_p_barrel_20 * f
        old_p_total_t = old_p_total_20 * f
        by_temperature[key] = {
            "temp_c": t,
            "rho_factor_vs_20c": f,
            "r_sheet_eff_mohm": float(c["r_sheet_eff_ohm"]) * 1e3 * f,
            "r_barrel_eff_mohm": float(c["r_barrel_eff_ohm"]) * 1e3 * f,
            "r_total_eff_mohm": float(c["r_total_eff_ohm"]) * 1e3 * f,
            "p_sheet_w": p_sheet_t,
            "p_barrel_w": p_barrel_t,
            "p_total_w": p_total_t,
            "barrel_budget_0p25w_pass": barrel_budget_pass(p_barrel_t, budget_w),
            "barrel_budget_margin_w": float(budget_w) - p_barrel_t,
            "n_min_fixed_S_assumption": n_min_fixed_S(p_barrel_t, n_vias, budget_w),
            "fixed0v_upper_bound": {
                "p_sheet_w": old_p_sheet_t,
                "p_barrel_w": old_p_barrel_t,
                "p_total_w": old_p_total_t,
                "barrel_budget_0p25w_pass": barrel_budget_pass(old_p_barrel_t, budget_w),
                "n_min_fixed_S_assumption": n_min_fixed_S(old_p_barrel_t, n_vias, budget_w),
                "barrel_ratio_over_coupled": old_p_barrel_t / p_barrel_t,
                "total_ratio_over_coupled": old_p_total_t / p_total_t,
            },
        }

    # The 20 degC base values must be the base-temperature block (no drift).
    if base_key in by_temperature:
        b = by_temperature[base_key]
        if not (
            _rel_diff(b["p_sheet_w"], p_sheet_20) <= SCALING_IDENTITY_TOLERANCE_REL
            and _rel_diff(b["p_barrel_w"], p_barrel_20) <= SCALING_IDENTITY_TOLERANCE_REL
            and _rel_diff(b["p_total_w"], p_total_20) <= SCALING_IDENTITY_TOLERANCE_REL
        ):
            raise ValueError("internal base-temperature scaling inconsistency")

    return {
        "coupon_id": layout["coupon_id"],
        "label": layout.get("label"),
        "fixed0v_rank": layout.get("fixed0v_rank"),
        "fixed0v_role": layout.get("fixed0v_role"),
        "design": {
            "n_rows": design.get("n_rows"),
            "n_cols": design.get("n_cols"),
            "n_vias": design.get("n_vias"),
            "pattern": design.get("pattern"),
            "pitch_x_mm": design.get("pitch_x_mm"),
            "pitch_y_mm": design.get("pitch_y_mm"),
            "pad_width_mm": design.get("pad_width_mm"),
        },
        "source_20c_values_at_1a": {
            "p_sheet_w": float(c["p_sheet_w"]),
            "p_barrel_w": float(c["p_barrel_w"]),
            "p_total_w": float(c["p_total_w"]),
            "fixed0v_p_sheet_w": float(old["p_sheet_w"]),
            "fixed0v_p_barrel_w": float(old["p_barrel_w"]),
            "fixed0v_p_total_w": float(old["p_total_w"]),
        },
        "invariants": invariants,
        "base_20c_at_target_current": base_20c,
        "by_temperature": by_temperature,
        "temperature_invariance": {
            "sharing_factor_S_changes_with_temp": False,
            "geometry_factor_total_changes_with_temp": False,
            "geometry_factor_sheet_changes_with_temp": False,
            "via_current_distribution_changes_with_temp": False,
            "basis": "theoretical uniform-isothermal scaling; only 20 degC source data exist",
        },
    }


def compute_invariance_checks(
    rows: Sequence[Mapping[str, Any]],
    temperatures: Sequence[float] = TEMPERATURES_C,
) -> dict[str, Any]:
    """Summarize 20 degC data identities and scaling arithmetic across layouts."""
    max_residuals = {key: 0.0 for key in IDENTITY_KEYS}
    max_scaling_err = 0.0
    base_key = temp_key(REFERENCE_TEMP_C) if any(float(t) == REFERENCE_TEMP_C for t in temperatures) else temp_key(temperatures[0])
    for row in rows:
        diffs = row["invariants"]["identity_rel_diffs_20c"]
        for key in IDENTITY_KEYS:
            if key in diffs:
                max_residuals[key] = max(max_residuals[key], float(diffs[key]))
        base = row["by_temperature"][base_key]
        for temp in temperatures:
            t = float(temp)
            key = temp_key(t)
            entry = row["by_temperature"][key]
            f = entry["rho_factor_vs_20c"]
            for field in (
                "p_sheet_w",
                "p_barrel_w",
                "p_total_w",
                "r_sheet_eff_mohm",
                "r_barrel_eff_mohm",
                "r_total_eff_mohm",
            ):
                expected = base[field] * f
                max_scaling_err = max(max_scaling_err, _rel_diff(entry[field], expected))
            for field in ("p_sheet_w", "p_barrel_w", "p_total_w"):
                expected = base["fixed0v_upper_bound"][field] * f
                max_scaling_err = max(max_scaling_err, _rel_diff(entry["fixed0v_upper_bound"][field], expected))
            if float(f) != float(rho_factor(t)):
                max_scaling_err = max(max_scaling_err, 1.0)
    all_identities_ok = all(value <= IDENTITY_TOLERANCE_REL for value in max_residuals.values())
    return {
        "max_rel_residuals_20c": max_residuals,
        "identity_tolerance_rel": IDENTITY_TOLERANCE_REL,
        "all_20c_identities_within_tolerance": bool(all_identities_ok),
        "max_rel_error_linear_scaling_identity": max_scaling_err,
        "scaling_identity_tolerance_rel": SCALING_IDENTITY_TOLERANCE_REL,
        "all_scaled_values_match_factor": bool(max_scaling_err <= SCALING_IDENTITY_TOLERANCE_REL),
    }


def compute_summary(
    rows: Sequence[Mapping[str, Any]],
    temperatures: Sequence[float] = TEMPERATURES_C,
    budget_w: float = P_BUDGET_BARREL_W,
) -> dict[str, Any]:
    """Aggregate ranges, pass counts and fixed-S N_min by temperature."""
    keys = [temp_key(t) for t in temperatures]
    base_key = temp_key(REFERENCE_TEMP_C) if temp_key(REFERENCE_TEMP_C) in keys else keys[0]
    n_rows = len(rows)
    by_temperature: dict[str, Any] = {}
    for temp in temperatures:
        t = float(temp)
        key = temp_key(t)
        entries = [(row["coupon_id"], row["by_temperature"][key]) for row in rows]
        invs = [(row["coupon_id"], row["invariants"]) for row in rows]
        pairs = {
            "p_sheet": [(cid, float(e["p_sheet_w"])) for cid, e in entries],
            "p_barrel": [(cid, float(e["p_barrel_w"])) for cid, e in entries],
            "p_total": [(cid, float(e["p_total_w"])) for cid, e in entries],
            "old_p_sheet": [(cid, float(e["fixed0v_upper_bound"]["p_sheet_w"])) for cid, e in entries],
            "old_p_barrel": [(cid, float(e["fixed0v_upper_bound"]["p_barrel_w"])) for cid, e in entries],
            "old_p_total": [(cid, float(e["fixed0v_upper_bound"]["p_total_w"])) for cid, e in entries],
            "old_barrel_ratio": [(cid, float(e["fixed0v_upper_bound"]["barrel_ratio_over_coupled"])) for cid, e in entries],
            "old_total_ratio": [(cid, float(e["fixed0v_upper_bound"]["total_ratio_over_coupled"])) for cid, e in entries],
            "r_sheet": [(cid, float(e["r_sheet_eff_mohm"])) for cid, e in entries],
            "r_barrel": [(cid, float(e["r_barrel_eff_mohm"])) for cid, e in entries],
            "r_total": [(cid, float(e["r_total_eff_mohm"])) for cid, e in entries],
        }
        pass_by_coupon = {cid: bool(e["barrel_budget_0p25w_pass"]) for cid, e in entries}
        pass_count = sum(1 for ok in pass_by_coupon.values() if ok)
        old_pass_by_coupon = {cid: bool(e["fixed0v_upper_bound"]["barrel_budget_0p25w_pass"]) for cid, e in entries}
        old_pass_count = sum(1 for ok in old_pass_by_coupon.values() if ok)
        n_min_by_coupon = {cid: int(e["n_min_fixed_S_assumption"]) for cid, e in entries}
        old_n_min_by_coupon = {cid: int(e["fixed0v_upper_bound"]["n_min_fixed_S_assumption"]) for cid, e in entries}
        base_n_min = {
            row["coupon_id"]: int(row["by_temperature"][base_key]["n_min_fixed_S_assumption"]) for row in rows
        }
        deltas = [n_min_by_coupon[cid] - base_n_min[cid] for cid in n_min_by_coupon]
        by_temperature[key] = {
            "temp_c": t,
            "rho_ohm_m": copper_resistivity(t),
            "rho_factor_vs_20c": rho_factor(t),
            "coupled": {
                "sharing_factor_S_range": _range([inv["sharing_factor_S"] for _, inv in invs]),
                "geometry_factor_total_range": _range([inv["geometry_factor_total"] for _, inv in invs]),
                "geometry_factor_sheet_range": _range([inv["geometry_factor_sheet"] for _, inv in invs]),
                "r_sheet_eff_mohm_range": _range([v for _, v in pairs["r_sheet"]]),
                "r_barrel_eff_mohm_range": _range([v for _, v in pairs["r_barrel"]]),
                "r_total_eff_mohm_range": _range([v for _, v in pairs["r_total"]]),
                "p_sheet_w_range": _range([v for _, v in pairs["p_sheet"]]),
                "p_barrel_w_range": _range([v for _, v in pairs["p_barrel"]]),
                "p_total_w_range": _range([v for _, v in pairs["p_total"]]),
                "p_sheet_w_min_coupon_id": _min_coupon(pairs["p_sheet"]),
                "p_sheet_w_max_coupon_id": _max_coupon(pairs["p_sheet"]),
                "p_barrel_w_min_coupon_id": _min_coupon(pairs["p_barrel"]),
                "p_barrel_w_max_coupon_id": _max_coupon(pairs["p_barrel"]),
                "p_total_w_min_coupon_id": _min_coupon(pairs["p_total"]),
                "p_total_w_max_coupon_id": _max_coupon(pairs["p_total"]),
                "barrel_budget_0p25w_pass_count": int(pass_count),
                "barrel_budget_0p25w_pass_count_label": f"{pass_count}/{n_rows}",
                "barrel_budget_0p25w_pass_by_coupon": pass_by_coupon,
                "barrel_budget_0p25w_best_margin_w": float(budget_w) - min(v for _, v in pairs["p_barrel"]),
                "barrel_budget_0p25w_worst_margin_w": float(budget_w) - max(v for _, v in pairs["p_barrel"]),
                "n_min_fixed_S_range": [min(n_min_by_coupon.values()), max(n_min_by_coupon.values())],
                "n_min_fixed_S_by_coupon": n_min_by_coupon,
                "n_min_fixed_S_delta_vs_20c_range": [min(deltas), max(deltas)],
            },
            "fixed0v_upper_bound": {
                "p_sheet_w_range": _range([v for _, v in pairs["old_p_sheet"]]),
                "p_barrel_w_range": _range([v for _, v in pairs["old_p_barrel"]]),
                "p_total_w_range": _range([v for _, v in pairs["old_p_total"]]),
                "barrel_budget_0p25w_pass_count": int(old_pass_count),
                "barrel_budget_0p25w_pass_count_label": f"{old_pass_count}/{n_rows}",
                "barrel_budget_0p25w_pass_by_coupon": old_pass_by_coupon,
                "n_min_fixed_S_range": [min(old_n_min_by_coupon.values()), max(old_n_min_by_coupon.values())],
                "n_min_fixed_S_by_coupon": old_n_min_by_coupon,
                "barrel_ratio_over_coupled_range": _range([v for _, v in pairs["old_barrel_ratio"]]),
                "total_ratio_over_coupled_range": _range([v for _, v in pairs["old_total_ratio"]]),
            },
        }
    return {
        "n_layouts": n_rows,
        "temperatures_c": [float(t) for t in temperatures],
        "by_temperature": by_temperature,
    }


def build_theoretical_scaling(invariance_checks: Mapping[str, Any]) -> dict[str, Any]:
    """Theoretical scaling statement plus 20 degC data identity verification."""
    return {
        "status": "ANALYTICAL_L0_INVARIANCE_ON_20C_L2_DC_COUPLED_DATA",
        "assumptions": [
            "All copper conductors (2-D sheet and every via barrel wall) are at the same uniform isothermal temperature T.",
            "Geometry, mesh, terminal/current boundary conditions and dimensionless network topology are unchanged.",
            "Copper resistivity follows the linear model rho(T)=rho20*(1+alpha20*(T-20 degC)); all sheet conductances scale as 1/f(T) and every lumped barrel resistance R_b scales as f(T).",
        ],
        "equations": {
            "resistivity_factor": "f(T) = rho(T)/rho20 = 1 + alpha20_per_k * (T - 20 degC)",
            "sheet_conductance": "G(T) = G(20 degC) / f(T)   (G = sigma * geometry_operator)",
            "barrel_resistance": "R_b(T) = f(T) * R_b(20 degC)   (single lumped R_b per via, identical for all vias)",
            "coupled_system": "(I_N + G_vv diag(R_b)) I = -G_vi V_in ; I_total = G_ii V_in + G_iv diag(R_b) I",
            "normalized_system": "Multiply the first equation by f(T): (f(T) I_N + G_vv(20) diag(R_b(20))) I = -G_vi(20) V_in(T)",
            "fixed_total_current_solution": "If I_total is fixed: V_in(T) = f(T) * V_in(20 degC) and I_k(T) = I_k(20 degC) for every via k.",
            "fixed_current_loss_scaling": "P_sheet(T) = f(T) P_sheet(20 degC); P_barrel(T) = f(T) P_barrel(20 degC); P_total(T) = f(T) P_total(20 degC); R_eff(T) = f(T) R_eff(20 degC)",
            "dimensionless_invariants": "I_k/I_total, S = N*sum(I_k^2)/I_total^2, K_geom_sheet = R_sheet_eff/R_sheet_ideal, K_geom_total = R_total_eff/R_total_ideal, I_max/I_mean, I_min/I_mean are independent of f(T).",
            "fixed_terminal_voltage_branch": "If instead V_in is fixed: I_k(T) = I_k(20 degC)/f(T), all losses scale as 1/f(T), and S/K_geom/current fractions are still unchanged. The 66.64 A budget here uses the fixed-total-current branch.",
            "old_fixed0v_upper_bound": "For the old fixed-0 V model the sheet current distribution is fixed by the 0 V via electrodes; scaling sheet conductivity by 1/f(T) and R_b by f(T) likewise leaves S and K_geom unchanged and scales P_sheet, P_barrel and P_total by f(T).",
        },
        "conclusion": (
            "Under uniform isothermal scaling of ALL copper resistances (sheet and barrel walls) the dimensionless coupled "
            "network solution is temperature-invariant: current sharing, S and K_geom do not change; at fixed total current "
            "(66.64 A RMS) only terminal voltage and copper losses scale linearly by f(T). Therefore the 20 degC coupled FEMM "
            "solution's S/K_geom/via-current fractions can be reused at 60/100 degC without a new FEMM solve, and losses at "
            "60/100 degC are exact consequences of the linear-isothermal model assumption, not independent solver results."
        ),
        "scope_note": (
            "The invariance holds only for a linear DC resistor network in which every copper resistance carries the same "
            "temperature factor. If only R_b or only sheet rho were scaled, S/K_geom and the current distribution would "
            "change; that non-uniform case is not modeled here. Temperature is an input parameter, not a predicted winding "
            "temperature; self-heating, temperature gradients and thermal feedback are not modeled."
        ),
        "data_verification_20c": {
            "what_was_checked": "20 degC coupled and old fixed-0 V source identities (S from via currents, p_barrel = R_b*sum(I_k^2), p_total = p_sheet+p_barrel, v_in = p_total/i_total, K_geom = R_eff/R_ideal) plus arithmetic linear scaling of every scaled field by f(T) in this artifact.",
            **dict(invariance_checks),
        },
    }


# ---------------------------------------------------------------------------
# V0.1.5 cross-check
# ---------------------------------------------------------------------------


def crosscheck_v015(
    v015_path: str | Path | None,
    summary: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Compare V0.1.7 20/60 degC coupled numbers with the read-only V0.1.5 summary.

    Missing or malformed V0.1.5 summary is reported as ``available=False`` with a
    reason (it is an optional cross-check, not the pinned V0.1.7 source).
    """
    base: dict[str, Any] = {
        "available": False,
        "path": _display_path(Path(v015_path)) if v015_path is not None else None,
        "sha256": None,
        "read_only": True,
        "all_consistent": None,
        "comparisons_count": 0,
        "mismatches": [],
        "max_abs_rel_diff": None,
    }
    if v015_path is None:
        base["reason"] = "no V0.1.5 summary path supplied"
        return base
    p = Path(v015_path)
    if not p.is_file():
        base["reason"] = f"V0.1.5 summary not found: {_display_path(p)}"
        return base
    try:
        raw = p.read_bytes()
    except OSError as exc:
        base["reason"] = f"cannot read V0.1.5 summary: {exc}"
        return base
    base["sha256"] = hashlib.sha256(_canonical_text_bytes(raw)).hexdigest()
    try:
        v015 = strict_json_loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, json.JSONDecodeError) as exc:
        base["reason"] = f"invalid JSON in V0.1.5 summary: {exc}"
        return base
    if not isinstance(v015, dict) or not isinstance(v015.get("summary"), dict):
        base["reason"] = "V0.1.5 summary root/summary object missing"
        return base

    comparisons: list[dict[str, Any]] = []
    mismatches: list[str] = []
    max_abs_rel = 0.0

    def record(name: str, recomputed: Any, stored: Any, *, kind: str = "float") -> None:
        nonlocal max_abs_rel
        ok = False
        abs_rel = None
        if kind == "float":
            if _is_finite_number(recomputed) and _is_finite_number(stored):
                diff = abs(float(recomputed) - float(stored))
                abs_rel = diff / max(abs(float(stored)), 1e-300)
                max_abs_rel = max(max_abs_rel, abs_rel, 0.0)
                ok = diff <= V015_TOLERANCE_REL * max(1.0, abs(float(recomputed)), abs(float(stored)))
        elif kind == "int":
            ok = recomputed == stored
        elif kind == "range":
            if (
                isinstance(recomputed, (list, tuple))
                and isinstance(stored, (list, tuple))
                and len(recomputed) == 2
                and len(stored) == 2
                and all(_is_finite_number(x) for x in recomputed)
                and all(_is_finite_number(x) for x in stored)
            ):
                diffs = [abs(float(a) - float(b)) for a, b in zip(recomputed, stored)]
                rels = [d / max(abs(float(b)), 1e-300) for d, b in zip(diffs, stored)]
                max_abs_rel = max(max_abs_rel, max(rels), 0.0)
                ok = all(
                    d <= V015_TOLERANCE_REL * max(1.0, abs(float(a)), abs(float(b)))
                    for d, a, b in zip(diffs, recomputed, stored)
                )
            abs_rel = None
        elif kind == "bool":
            ok = recomputed is stored
        entry = {"name": name, "recomputed": recomputed, "v015_stored": stored, "ok": bool(ok)}
        if abs_rel is not None:
            entry["abs_rel_diff"] = abs_rel
        comparisons.append(entry)
        if not ok:
            mismatches.append(name)

    v015_summary = v015["summary"]
    t20 = summary["by_temperature"][temp_key(20.0)]["coupled"]
    t60 = summary["by_temperature"][temp_key(60.0)]["coupled"]
    record("current_rms_a", I_RMS_A, v015.get("current_rms_a"))
    record("barrel_loss_budget_w", P_BUDGET_BARREL_W, v015.get("barrel_loss_budget_w"))
    record("rho_ratio_60c_over_20c", rho_factor(60.0), v015.get("rho_ratio_60c_over_20c"))
    record("summary.n_layouts", summary["n_layouts"], v015_summary.get("n_layouts"), kind="int")
    record("summary.coupled_sharing_factor_range", t20["sharing_factor_S_range"], v015_summary.get("coupled_sharing_factor_range"), kind="range")
    record(
        "summary.coupled_geometry_factor_total_range",
        t20["geometry_factor_total_range"],
        v015_summary.get("coupled_geometry_factor_total_range"),
        kind="range",
    )
    record("summary.coupled_barrel_loss_20c_w_range", t20["p_barrel_w_range"], v015_summary.get("coupled_barrel_loss_20c_w_range"), kind="range")
    record("summary.coupled_barrel_loss_60c_w_range", t60["p_barrel_w_range"], v015_summary.get("coupled_barrel_loss_60c_w_range"), kind="range")
    record(
        "summary.coupled_barrel_budget_pass_count_20c",
        t20["barrel_budget_0p25w_pass_count"],
        v015_summary.get("coupled_barrel_budget_pass_count_20c"),
        kind="int",
    )
    record(
        "summary.coupled_barrel_budget_pass_count_60c",
        t60["barrel_budget_0p25w_pass_count"],
        v015_summary.get("coupled_barrel_budget_pass_count_60c"),
        kind="int",
    )
    record(
        "summary.n_min_fixed_S_assumption_range_20c",
        t20["n_min_fixed_S_range"],
        v015_summary.get("n_min_fixed_S_assumption_range_20c"),
        kind="range",
    )
    record(
        "summary.n_min_fixed_S_assumption_range_60c",
        t60["n_min_fixed_S_range"],
        v015_summary.get("n_min_fixed_S_assumption_range_60c"),
        kind="range",
    )

    v015_layouts = v015.get("layouts")
    rows_by_id = {row["coupon_id"]: row for row in rows}
    v015_ids: list[str] = []
    if not isinstance(v015_layouts, list):
        mismatches.append("v015.layouts_not_a_list")
    else:
        for entry in v015_layouts:
            if not isinstance(entry, dict):
                mismatches.append("v015.layout_entry_not_object")
                continue
            cid = entry.get("coupon_id")
            if not isinstance(cid, str) or cid not in rows_by_id:
                mismatches.append(f"v015.unknown_coupon_id:{cid!r}")
                continue
            v015_ids.append(cid)
            row = rows_by_id[cid]
            inv = row["invariants"]
            e20 = row["by_temperature"][temp_key(20.0)]
            e60 = row["by_temperature"][temp_key(60.0)]
            old_ref = entry.get("old_fixed0v_reference") if isinstance(entry.get("old_fixed0v_reference"), dict) else {}
            record(f"layout[{cid}].sharing_factor_S", inv["sharing_factor_S"], entry.get("sharing_factor_S"))
            record(f"layout[{cid}].geometry_factor_total", inv["geometry_factor_total"], entry.get("geometry_factor_total"))
            record(f"layout[{cid}].p_sheet_w_at_20c", e20["p_sheet_w"], entry.get("p_sheet_w_at_20c"))
            record(f"layout[{cid}].p_barrel_w_at_20c", e20["p_barrel_w"], entry.get("p_barrel_w_at_20c"))
            record(f"layout[{cid}].p_total_w_at_20c", e20["p_total_w"], entry.get("p_total_w_at_20c"))
            record(f"layout[{cid}].p_barrel_w_at_60c_resistivity_scaled", e60["p_barrel_w"], entry.get("p_barrel_w_at_60c_resistivity_scaled"))
            record(
                f"layout[{cid}].barrel_budget_0p25w_pass_at_20c",
                e20["barrel_budget_0p25w_pass"],
                entry.get("barrel_budget_0p25w_pass_at_20c"),
                kind="bool",
            )
            record(
                f"layout[{cid}].barrel_budget_0p25w_pass_at_60c",
                e60["barrel_budget_0p25w_pass"],
                entry.get("barrel_budget_0p25w_pass_at_60c"),
                kind="bool",
            )
            record(f"layout[{cid}].n_min_fixed_S_assumption_at_20c", e20["n_min_fixed_S_assumption"], entry.get("n_min_fixed_S_assumption_at_20c"), kind="int")
            record(f"layout[{cid}].n_min_fixed_S_assumption_at_60c", e60["n_min_fixed_S_assumption"], entry.get("n_min_fixed_S_assumption_at_60c"), kind="int")
            record(
                f"layout[{cid}].old_fixed0v_reference.sharing_factor_S",
                inv["fixed0v_upper_bound"]["sharing_factor_S"],
                old_ref.get("sharing_factor_S"),
            )
            record(
                f"layout[{cid}].old_fixed0v_reference.geometry_factor_total",
                inv["fixed0v_upper_bound"]["geometry_factor_total"],
                old_ref.get("geometry_factor_total"),
            )
            record(
                f"layout[{cid}].old_fixed0v_reference.p_barrel_w_at_20c",
                e20["fixed0v_upper_bound"]["p_barrel_w"],
                old_ref.get("p_barrel_w_at_20c"),
            )
            record(
                f"layout[{cid}].old_fixed0v_reference.p_total_w_at_20c",
                e20["fixed0v_upper_bound"]["p_total_w"],
                old_ref.get("p_total_w_at_20c"),
            )
        if sorted(v015_ids) != sorted(rows_by_id.keys()):
            mismatches.append("v015.coupon_id_set_mismatch")
        if len(set(v015_ids)) != len(v015_ids):
            mismatches.append("v015.duplicate_coupon_id")

    base.update(
        {
            "available": True,
            "source_status": v015.get("status"),
            "source_mode": v015.get("source_mode"),
            "comparison_scope": (
                "V0.1.5 stored 20/60 degC coupled barrel loss (60 degC scaled by rho_ratio_60c=1.1572), "
                "pass counts, fixed-S N_min and 20 degC old fixed-0 V references; V0.1.7 re-derives these "
                "from the pinned full summary and additionally reports 100 degC, sheet/total copper loss "
                "and the old fixed-0 V upper-bound reference scaled by f(T) at all three temperatures."
            ),
            "comparisons_count": len(comparisons),
            "comparisons_passed": sum(1 for item in comparisons if item["ok"]),
            "mismatches": mismatches,
            "max_abs_rel_diff": max_abs_rel,
            "all_consistent": bool(len(mismatches) == 0 and len(comparisons) > 0),
        }
    )
    return base


# ---------------------------------------------------------------------------
# Assumptions / warnings / limitations
# ---------------------------------------------------------------------------


def build_assumptions() -> list[str]:
    return [
        "Uniform isothermal copper: the 2-D copper sheet and every via barrel wall are all at one common uniform temperature T; no temperature gradient, hot spot, self-heating, thermal resistance network or thermal feedback is modeled.",
        "Temperature enters only through the linear copper resistivity model rho(T) = rho20 * (1 + alpha20 * (T - 20 degC)) with rho20 = 1.724e-8 ohm*m and alpha20 = 3.93e-3 /K (reused planarmag.analytical.conductor.copper_resistivity); geometry, mesh, dimensionless network topology and terminal/current boundary conditions are unchanged.",
        "All copper resistances carry the same factor f(T) = rho(T)/rho20: sheet conductance scales as G(T) = G(20 degC)/f(T) and each lumped via barrel resistance scales as R_b(T) = f(T) * R_b(20 degC).",
        "Loss-budget convention is fixed total RMS current (66.64 A via-group teaching assumption): at fixed total current the dimensionless current distribution, S and K_geom are invariant and V and P scale by f(T). Under a fixed terminal-voltage condition instead, currents and losses would scale by 1/f(T) with the same S/K invariants; that branch is not used for the 66.64 A budget.",
        "60 degC and 100 degC values are conditional isothermal model inferences obtained from the 20 degC 0 Hz 2-D coupled FEMM solution (S, K_geom, via-current fractions reused); no FEMM/AEDT solve was run at 60/100 degC and no new physical data were generated.",
        "Temperature T is an input parameter of the uniform isothermal model, NOT a result and NOT a prediction of actual winding temperature rise, hot-spot temperature or thermal design.",
        "66.64 A RMS is a via-group teaching assumption (never DC output current and never a manufacturer parameter); 0.25 W is a teaching barrel-loss budget; N_min = ceil(20 * P_barrel(T) / 0.25) keeps S fixed at its N=20 value and is an order-of-magnitude teaching sensitivity, not a design rule.",
        "Old fixed-0 V values stored in the full summary come from read-only layout_n20 references and are used only as a conservative upper-bound comparison; they are never mixed with coupled metrics or the fixed-0 V surrogate target, and scale with the same f(T) under the same all-copper isothermal assumption.",
        "V0.1.7 is deterministic read-only post-processing of the pinned V0.1.3/V0.1.5 source summary; existing summaries, scripts and DB are not modified.",
    ]


def build_warnings(
    v015_check: Mapping[str, Any],
    invariance_checks: Mapping[str, Any],
    source_consistency: Mapping[str, Any],
) -> list[str]:
    warnings = [
        "Isothermal inference only: 60/100 degC numbers are f(T)-scaled consequences of the 20 degC 0 Hz 2-D coupled FEMM data under a uniform all-copper temperature assumption; no FEMM/AEDT solve was performed at 60/100 degC.",
        "Temperature is an input parameter, not a predicted winding temperature: self-heating, spatial temperature gradients, hot spots, thermal resistance/network and thermal feedback are NOT modeled.",
        "No AC or 3-D effects: skin/proximity/eddy-current, core/dielectric loss, 3-D barrel/pad geometry, contact/solder resistance and current crowding in the barrel are NOT included.",
        "Fixed-current scaling branch: P(T) = f(T) * P(20 degC) at 66.64 A RMS. At fixed terminal voltage, currents and losses would instead scale as 1/f(T) while S/K_geom remain invariant.",
        "Scaling invariance requires ALL copper resistances (sheet and every barrel) to share the same f(T); scaling only R_b or only sheet resistivity would change current sharing/S/K_geom and is not modeled.",
        "66.64 A RMS is a teaching assumption, never DC output current or a manufacturer parameter; 0.25 W budget and fixed-S N_min are teaching sensitivities, not design rules.",
        "The linear rho(T) model is an engineering approximation for normal temperature range (~0-200 degC); thermal cycling, material texture/impurity, plating voids and solder fill are not represented.",
        "Old fixed-0 V values are a conservative upper-bound reference only and must not be mixed with coupled metrics or used as the fixed-0 V surrogate target.",
        "Hardware status NOT_RELEASED: not fabrication-ready and not insulation-, thermal- or safety-qualified; temperature here is not a thermal design or qualification result.",
    ]
    if not v015_check.get("available"):
        warnings.append(f"V0.1.5 cross-check summary unavailable ({v015_check.get('reason')}); V0.1.7 values still come from the pinned full summary.")
    elif not v015_check.get("all_consistent"):
        warnings.append(
            "V0.1.5 cross-check found mismatches: " + ", ".join(str(m) for m in v015_check.get("mismatches", [])[:8])
        )
    if not invariance_checks.get("all_20c_identities_within_tolerance", False):
        warnings.append("20 degC source identity residuals exceed the 1e-9 tolerance; inspect source data before using the scaled numbers.")
    if not invariance_checks.get("all_scaled_values_match_factor", False):
        warnings.append("Scaled values do not match the linear factor f(T) within 1e-12 tolerance; inspect internal computation.")
    if not source_consistency.get("source_rho_matches_copper_rho20", False):
        warnings.append("Source barrel_resistance.rho_effective_ohm_m differs from copper_resistivity(20 degC); factors are ratios and still apply, but provenance should be reviewed.")
    if not source_consistency.get("all_12_layouts_verified", False):
        warnings.append("Not all 12 layouts are VERIFIED in the source summary.")
    return warnings


def build_limitations() -> list[str]:
    return [
        "DC conduction only (0 Hz): no skin/proximity/eddy-current AC copper loss, no frequency dependence, no core/dielectric loss.",
        "2-D planar sheet only: barrel resistance is a lumped constant R_b per via; no 3-D barrel/pad/antipad geometry, via current crowding, dielectric loss or magnetic/core effects.",
        "Uniform isothermal temperature only: no self-heating, temperature gradients, hot spots, thermal resistance network, cooling boundary conditions or thermal feedback; T is an input parameter, not an output or prediction of actual winding temperature.",
        "Linear scaling is exact only for a linear resistor network with every copper resistance scaled by the same f(T); non-uniform temperature or partial scaling (e.g., only R_b scaled) would change current sharing/S/K_geom and is not modeled.",
        "60/100 degC values are model inferences from the single 20 degC solution, not independent FEMM/AEDT solves and not measured data; source 20 degC coupled data are isothermal lumped-Rb L2 2-D results.",
        "All 12 layouts use a single mesh (0.15 mm block mesh, 12 deg arc segments); mesh sensitivity exists only for the best layout (n20_mesh_sensitivity.json, coarse 0.15 mm/12 deg vs fine 0.10 mm/6 deg: S and K_geom_total change 0.011%/0.017%, all recorded metrics within 2%), not a full convergence extrapolation.",
        "N_min = ceil(20 * P_barrel(T) / 0.25) assumes the sharing factor S stays fixed at its N=20 value when N changes; actual S varies with N and layout. Order-of-magnitude teaching sensitivity only, not a design rule.",
        "The 66.64 A RMS via-group current and 0.25 W budget are teaching assumptions, never DC output current or a manufacturer parameter; old fixed-0 V references are upper-bound only.",
        "Teaching coupon geometry; hardware remains NOT_RELEASED, not fabrication-ready, not insulation/thermal/safety qualified.",
    ]


# ---------------------------------------------------------------------------
# Payload and markdown assembly
# ---------------------------------------------------------------------------


def _source_consistency(data: Mapping[str, Any]) -> dict[str, Any]:
    layouts = data.get("layouts", [])
    rho_20 = copper_resistivity(REFERENCE_TEMP_C)
    max_rho_rel = 0.0
    for layout in layouts:
        barrel = layout.get("barrel_resistance", {}) if isinstance(layout, Mapping) else {}
        rho = barrel.get("rho_effective_ohm_m")
        if _is_finite_number(rho):
            max_rho_rel = max(max_rho_rel, _rel_diff(float(rho), rho_20))
        else:
            max_rho_rel = float("inf")
    ranks = sorted(
        int(layout["fixed0v_rank"])
        for layout in layouts
        if isinstance(layout, Mapping) and isinstance(layout.get("fixed0v_rank"), int)
    )
    all_verified = bool(
        len(layouts) == EXPECTED_N_LAYOUTS
        and all(isinstance(l, Mapping) and l.get("status") == "VERIFIED" and l.get("verified") is True for l in layouts)
    )
    return {
        "all_12_layouts_verified": all_verified,
        "fixed0v_ranks_complete_1_to_12": bool(ranks == list(range(1, EXPECTED_N_LAYOUTS + 1))),
        "source_rho_effective_ohm_m_max_abs_rel_diff_vs_copper_resistivity_20c": max_rho_rel,
        "source_rho_matches_copper_rho20": bool(max_rho_rel <= 1e-9),
        "copper_resistivity_20c_ohm_m": rho_20,
    }


def _select_common_parameters(data: Mapping[str, Any]) -> dict[str, Any]:
    common = data.get("common_parameters", {})
    if not isinstance(common, Mapping):
        return {}
    keys = (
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
        "mesh_size_mm",
        "arc_max_deg",
        "precision",
        "min_angle_deg",
    )
    return {key: common[key] for key in keys if key in common}


def build_payload(
    source_path: str | Path = SOURCE_SUMMARY,
    expected_sha256: str | None = EXPECTED_SOURCE_SHA256,
    v015_path: str | Path | None = V015_SUMMARY,
    temperatures_c: Sequence[float] = TEMPERATURES_C,
) -> dict[str, Any]:
    """Build the deterministic V0.1.7 payload from read-only inputs.

    Raises ``SourceDataError`` for missing/malformed/invalid pinned source.
    Missing or malformed V0.1.5 cross-check summary degrades gracefully with a
    warning. Neither input file is written.
    """
    data, source_meta = load_source_summary(source_path, expected_sha256)
    source_consistency = _source_consistency(data)
    temperature_model = build_temperature_model(temperatures_c)
    rows = [analyze_layout(layout, temperatures=temperatures_c) for layout in data["layouts"]]
    invariance_checks = compute_invariance_checks(rows, temperatures_c)
    summary = compute_summary(rows, temperatures_c)
    v015_check = crosscheck_v015(v015_path, summary, rows)
    theoretical = build_theoretical_scaling(invariance_checks)
    assumptions = build_assumptions()
    warnings = build_warnings(v015_check, invariance_checks, source_consistency)
    limitations = build_limitations()

    source_block = {
        **source_meta,
        "schema": data.get("schema"),
        "source_status": data.get("status"),
        "source_verified": data.get("verified"),
        "source_complete": data.get("complete"),
        "tier": data.get("tier"),
        "source_timestamp_utc": data.get("timestamp_utc"),
        "benchmark": data.get("benchmark"),
        "scope": data.get("scope"),
        "common_parameters": _select_common_parameters(data),
        "layout_count": len(data["layouts"]),
        "source_limitations": list(data.get("limitations", [])),
        "modified": False,
    }

    payload: dict[str, Any] = {
        "schema": SCHEMA,
        "schema_version": SCHEMA_VERSION,
        "assessment_id": ASSESSMENT_ID,
        "status": STATUS,
        "status_meaning": STATUS_MEANING,
        "scope": (
            "BENCHMARK-001 N=20 all 12 layouts: isothermal temperature sensitivity and 66.64 A RMS / 0.25 W barrel-loss "
            "budget at 20/60/100 degC inferred from the read-only V0.1.3/V0.1.5 20 degC DC 0 Hz 2-D coupled-barrel FEMM "
            "summary; NOT_RELEASED; no AC/3-D/thermal-feedback claim; T is an input parameter, not a predicted temperature."
        ),
        "evidence_tier": "L0_LINEAR_ISOTHERMAL_SCALING_OF_L2_DC_20C_COUPLED_PROBE",
        "temperature_model_status": "ISOTHERMAL_LINEAR_RHO_SCALING_INFERENCE_ONLY",
        "temperature_is_input_not_prediction": True,
        "new_solver_runs": 0,
        "femm_or_aedt_run": False,
        "deterministic": True,
        "source": source_block,
        "source_consistency": source_consistency,
        "benchmark": {
            "benchmark_id": "BENCHMARK-001",
            "i_target_a_rms": I_RMS_A,
            "i_target_note": "66.64 A RMS via-group teaching assumption; never DC output current and never a manufacturer parameter",
            "barrel_loss_budget_w": P_BUDGET_BARREL_W,
            "budget_rule": "barrel_budget_0p25w_pass = (P_barrel(T) <= 0.25 W)",
            "n_vias": N_VIAS,
            "n_layouts": EXPECTED_N_LAYOUTS,
            "temperatures_c": [float(t) for t in temperatures_c],
            "budget_loss_scaling_rule": "P_sheet(T), P_barrel(T), P_total(T) = f(T) * P(20 degC) at fixed total current 66.64 A RMS, where f(T) = rho(T)/rho20",
            "n_min_fixed_S_rule": "N_min(T) = max(1, ceil(N_vias * P_barrel(T) / 0.25)) with N_vias = 20 and S held fixed at its N=20 value (V0.1.5 convention)",
            "source_probe_temp_c": REFERENCE_TEMP_C,
            "source_probe_current_a": 1.0,
        },
        "temperature_model": temperature_model,
        "theoretical_scaling": theoretical,
        "layouts": rows,
        "summary": {
            **summary,
            "temperature_invariance_checks": invariance_checks,
            "v015_crosscheck": v015_check,
        },
        "assumptions": assumptions,
        "warnings": warnings,
        "limitations": limitations,
    }
    return payload


def _fmt_range(values: Sequence[float], nd: int = 4) -> str:
    return f"{float(values[0]):.{nd}f}–{float(values[1]):.{nd}f}"


def _fmt_pct(value: float) -> str:
    return f"{float(value) * 100.0:+.2f}%"


def render_markdown(payload: Mapping[str, Any]) -> str:
    """Deterministic markdown summary/table/formula/assumptions/limitations/source hash."""
    tm = payload["temperature_model"]
    src = payload["source"]
    summary = payload["summary"]
    by_t = summary["by_temperature"]
    t_keys = [temp_key(t) for t in payload["benchmark"]["temperatures_c"]]
    t20 = by_t[temp_key(20.0)]
    t60 = by_t[temp_key(60.0)]
    t100 = by_t[temp_key(100.0)]
    v015 = summary["v015_crosscheck"]
    inv = summary["temperature_invariance_checks"]

    lines: list[str] = []
    lines.append("# N=20 耦合孔壁电阻模型等温温度敏感性与损耗预算（V0.1.7，只读后处理）")
    lines.append("")
    lines.append(f"- **状态：`{payload['status']}`** — {payload['status_meaning']}")
    lines.append(
        "- **口径：** 基于 V0.1.3/V0.1.5 全部 12 个 N=20 布局的 20°C、DC 0 Hz、2-D 平面耦合集总孔壁电阻 FEMM 数据（只读）；"
        "在其上做 L0 均匀等温线性电阻率缩放推断。**未运行 FEMM/AEDT，未修改旧 summary、脚本或 DB。** 证据层级：`"
        + str(payload["evidence_tier"])
        + "`。"
    )
    lines.append(
        f"- **来源（只读）：** `{src['path']}`；SHA-256 `{src['sha256']}`（与固定值 `{src['expected_sha256']}` 一致："
        f"`{src['sha256_matches_expected']}`）；源状态 `{src['source_status']}`，布局数 {src['layout_count']}，"
        f"源时间戳 `{src['source_timestamp_utc']}`。"
    )
    if v015.get("available"):
        consistency_text = "全部一致" if v015.get("all_consistent") else "存在不一致（见警告）"
        lines.append(
            f"- **V0.1.5 对照（只读）：** `{v015['path']}`；SHA-256 `{v015['sha256']}`；对照 {v015['comparisons_count']} 项，"
            f"最大相对差 {v015['max_abs_rel_diff']:.3e}；{consistency_text}。"
        )
    else:
        lines.append(f"- **V0.1.5 对照（只读）：** 不可用（{v015.get('reason')}）。")
    lines.append(
        "- **温度角色：** T 是**均匀等温集总模型的输入参数**，**不是**实际绕组温升、热点温度或热设计的预测；"
        "自热、温度梯度、热反馈均未建模。"
    )
    lines.append(
        "- **电流/预算：** 66.64 A RMS 是通过组教学假设（绝非 DC 输出电流或厂商参数）；0.25 W 为孔壁损耗教学预算。"
    )
    lines.append("")
    lines.append("## 1. 温度因子")
    lines.append("")
    lines.append(f"`{tm['formula']}`，`{tm['factor_formula']}`")
    lines.append("")
    lines.append(
        f"- ρ20 = {tm['rho20_ohm_m']:.6e} Ω·m（20°C），α20 = {tm['alpha20_per_k']} /K；实现复用 `{tm['implementation']}`；"
        f"与显式线性公式最大相对差 {tm['max_factor_identity_rel_diff']:.3e}（一致：`{tm['all_factors_match_linear_formula']}`）。"
    )
    lines.append(f"- 孔壁电阻：`{tm['barrel_resistance_formula']}`；片层导纳：`{tm['sheet_conductance_scaling']}`。")
    lines.append("")
    lines.append("| T (°C) | ρ(T) (Ω·m) | f(T)=ρ(T)/ρ20 | 线性公式 1+α20(T−20) |")
    lines.append("|---:|---:|---:|---:|")
    for point in tm["points"]:
        lines.append(
            f"| {point['temp_c']:.0f} | {point['rho_ohm_m']:.6e} | {point['rho_factor_vs_20c']:.6f} | {point['rho_factor_linear_formula']:.6f} |"
        )
    lines.append("")
    lines.append("## 2. 关键结果摘要（66.64 A RMS，0 Hz 2-D 等温集总模型推断）")
    lines.append("")
    c20, c60, c100 = t20["coupled"], t60["coupled"], t100["coupled"]
    lines.append(
        f"- **温度因子 f(T)：** 20°C = {t20['rho_factor_vs_20c']:.4f}；60°C = {t60['rho_factor_vs_20c']:.6f}；"
        f"100°C = {t100['rho_factor_vs_20c']:.6f}（与现有 `copper_resistivity` 一致）。"
    )
    lines.append(
        f"- **孔壁损耗 P_barrel(T)（12 布局范围）：** 20°C {_fmt_range(c20['p_barrel_w_range'])} W；"
        f"60°C {_fmt_range(c60['p_barrel_w_range'])} W；100°C {_fmt_range(c100['p_barrel_w_range'])} W。"
    )
    lines.append(
        f"- **片层损耗 P_sheet(T)（12 布局范围）：** 20°C {_fmt_range(c20['p_sheet_w_range'])} W；"
        f"60°C {_fmt_range(c60['p_sheet_w_range'])} W；100°C {_fmt_range(c100['p_sheet_w_range'])} W。"
    )
    lines.append(
        f"- **总铜损 P_total = P_sheet + P_barrel（12 布局范围）：** 20°C {_fmt_range(c20['p_total_w_range'])} W；"
        f"60°C {_fmt_range(c60['p_total_w_range'])} W；100°C {_fmt_range(c100['p_total_w_range'])} W。"
    )
    lines.append(
        f"- **0.25 W 孔壁预算通过数：** 20°C {c20['barrel_budget_0p25w_pass_count_label']}；60°C {c60['barrel_budget_0p25w_pass_count_label']}；"
        f"100°C {c100['barrel_budget_0p25w_pass_count_label']}（三档均仍为 0/12）。"
    )
    best_20 = c20["p_barrel_w_range"][0]
    best_100 = c100["p_barrel_w_range"][0]
    lines.append(
        f"  - 最接近预算的布局（20°C 最优 {c20['p_barrel_w_min_coupon_id']}）：20°C 已超预算 {best_20 - 0.25:.4f} W（{_fmt_pct((best_20 - 0.25) / 0.25)}）；"
        f"100°C 超预算 {best_100 - 0.25:.4f} W（{_fmt_pct((best_100 - 0.25) / 0.25)}）。"
    )
    lines.append(
        f"- **固定 S 的 N_min：** 20°C {c20['n_min_fixed_S_range'][0]}–{c20['n_min_fixed_S_range'][1]}；"
        f"60°C {c60['n_min_fixed_S_range'][0]}–{c60['n_min_fixed_S_range'][1]}（较 20°C 逐布局增量 "
        f"+{c60['n_min_fixed_S_delta_vs_20c_range'][0]}..+{c60['n_min_fixed_S_delta_vs_20c_range'][1]}）；"
        f"100°C {c100['n_min_fixed_S_range'][0]}–{c100['n_min_fixed_S_range'][1]}（逐布局增量 +{c100['n_min_fixed_S_delta_vs_20c_range'][0]}..+{c100['n_min_fixed_S_delta_vs_20c_range'][1]}）。"
    )
    o20, o60, o100 = t20["fixed0v_upper_bound"], t60["fixed0v_upper_bound"], t100["fixed0v_upper_bound"]
    lines.append(
        f"- **旧固定 0 V 上界（同一 f(T) 缩放，仅参考）：** 孔壁 {_fmt_range(o20['p_barrel_w_range'])} W（20°C）→ "
        f"{_fmt_range(o60['p_barrel_w_range'])} W（60°C）→ {_fmt_range(o100['p_barrel_w_range'])} W（100°C）；"
        f"总铜损 {_fmt_range(o20['p_total_w_range'])} W → {_fmt_range(o60['p_total_w_range'])} W → {_fmt_range(o100['p_total_w_range'])} W；"
        f"通过数 20°C {o20['barrel_budget_0p25w_pass_count_label']}、60°C {o60['barrel_budget_0p25w_pass_count_label']}、"
        f"100°C {o100['barrel_budget_0p25w_pass_count_label']}。"
    )
    lines.append(
        f"  - 旧固定 0 V / 耦合比值（与温度无关）：孔壁 {_fmt_range(o20['barrel_ratio_over_coupled_range'], 3)}×；"
        f"总铜损 {_fmt_range(o20['total_ratio_over_coupled_range'], 3)}×——三档温度下旧模型仍是保守上界，排序与相对差距不变。"
    )
    lines.append("")
    lines.append("## 3. 汇总表（按温度）")
    lines.append("")
    lines.append(
        "| T (°C) | f(T) | S | K_geom,total | 孔壁 P (W) | 片层 P (W) | 总铜损 P (W) | 0.25 W 通过 | N_min (固定 S) | 旧固定0V 孔壁 (W) | 旧固定0V 总铜损 (W) |"
    )
    lines.append("|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for key in t_keys:
        block = by_t[key]
        c = block["coupled"]
        old = block["fixed0v_upper_bound"]
        lines.append(
            f"| {block['temp_c']:.0f} | {block['rho_factor_vs_20c']:.6f} | {_fmt_range(c['sharing_factor_S_range'])} | "
            f"{_fmt_range(c['geometry_factor_total_range'])} | {_fmt_range(c['p_barrel_w_range'])} | "
            f"{_fmt_range(c['p_sheet_w_range'])} | {_fmt_range(c['p_total_w_range'])} | "
            f"{c['barrel_budget_0p25w_pass_count_label']} | {c['n_min_fixed_S_range'][0]}–{c['n_min_fixed_S_range'][1]} | "
            f"{_fmt_range(old['p_barrel_w_range'])} | {_fmt_range(old['p_total_w_range'])} |"
        )
    lines.append("")
    lines.append("## 4. 理论缩放说明（为什么电流分配 / S / K_geom 不随均匀等温温度变化）")
    lines.append("")
    lines.append("耦合网络方程（`solvers/femm/coupled.py`，20°C 提取导纳矩阵 G）：")
    lines.append("")
    lines.append("```")
    lines.append("(I_N + G_vv diag(R_b)) I = -G_vi V_in")
    lines.append("I_total = G_ii V_in + G_iv diag(R_b) I")
    lines.append("```")
    lines.append("")
    lines.append(
        "均匀等温假设下所有铜导体（片层与每个孔壁）同为温度 T：片层电导矩阵 `G(T) = G(20)/f(T)`（因 G = σ·几何算子，σ=1/ρ），"
        "每个集总孔壁电阻 `R_b(T) = f(T)·R_b(20)`。将其代入并把第一式乘以 `f(T)`："
    )
    lines.append("")
    lines.append("```")
    lines.append("(f(T) I_N + G_vv(20) diag(R_b(20))) I = -G_vi(20) V_in(T)")
    lines.append("```")
    lines.append("")
    lines.append(
        "- **固定总电流分支（本报告 66.64 A RMS 预算采用）：** 若 `I_total` 不变，则 `V_in(T) = f(T)·V_in(20)`、"
        "`I_k(T) = I_k(20)`（每个孔电流不变）。因此电流分数 `I_k/I_total`、`S = N·ΣI_k²/I_total²`、"
        "`K_geom_sheet = R_sheet_eff/R_sheet_ideal`、`K_geom_total = R_total_eff/R_total_ideal`、`I_max/I_mean`、`I_min/I_mean` "
        "全部与 f(T) 无关；`P_sheet(T)=f·P_sheet(20)`、`P_barrel(T)=f·P_barrel(20)`、`P_total(T)=f·P_total(20)`，"
        "`R_eff(T)=f·R_eff(20)`（`R_ideal` 同为铜电阻，同比缩放，故 K_geom 不变）。"
    )
    lines.append(
        "- **固定端电压分支（对照，不用于本预算）：** 若 `V_in` 固定，则 `I_k(T) = I_k(20)/f(T)`，各损耗按 `1/f(T)` 缩放，"
        "`S` 与 `K_geom` 仍不变。"
    )
    lines.append(
        "- **旧固定 0 V 模型：** 孔电极固定 0 V，片层电流分布由几何/边界决定；片层电导按 `1/f(T)`、`R_b` 按 `f(T)` 缩放时，"
        "电流分数与 S/K_geom 同样不变，`P_sheet/P_barrel/P_total` 同比按 `f(T)` 缩放。因此旧固定 0 V 上界与耦合结果在 20/60/100°C "
        "共享同一温度因子，二者比值与排序不随温度变化。"
    )
    lines.append(
        "- **适用边界：** 上述不变性仅对“所有铜电阻同乘同一 f(T)”的线性 DC 电阻网络成立；若只缩放 R_b 或只缩放片层 ρ，"
        "电流分配、S 与 K_geom 会改变（本报告未建模该非均匀情形）。这是模型假设下的解析结论，不是 60/100°C 的新 FEMM 求解或实测。"
    )
    lines.append("")
    lines.append("### 20°C 数据验证（源数据恒等式 + 缩放算术）")
    lines.append("")
    lines.append(
        f"- 全部 12 布局 20°C 恒等式最大相对残差（容差 {inv['identity_tolerance_rel']:.0e}）："
        f"`all_20c_identities_within_tolerance = {inv['all_20c_identities_within_tolerance']}`；"
        f"最大残差 {max(inv['max_rel_residuals_20c'].values()):.3e}。"
    )
    lines.append("")
    lines.append("| 20°C 恒等式（12 布局最大相对残差） | 值 |")
    lines.append("|---|---:|")
    for name, value in inv["max_rel_residuals_20c"].items():
        lines.append(f"| `{name}` | {value:.3e} |")
    lines.append("")
    lines.append(
        f"- 本报告缩放值与 `P(T)=f(T)·P(20)` 的最大相对误差 {inv['max_rel_error_linear_scaling_identity']:.3e}"
        f"（`all_scaled_values_match_factor = {inv['all_scaled_values_match_factor']}`）。"
    )
    lines.append(
        "- 现有 20°C 耦合结果引用：`n20_coupled_full_summary.json`（12/12 VERIFIED，S=1.2145–1.5036，"
        "K_geom,total=1.1468–1.3287，20°C 孔壁 0.2914–0.3608 W，0/12 通过，N_min 24–29）；"
        "`n20_mesh_sensitivity.json` 仅验证最佳布局两档网格（S/K_geom 变化 0.011%–0.019%，≤2%）。"
    )
    lines.append("")
    lines.append("## 5. 各布局结果（66.64 A RMS，固定总电流分支）")
    lines.append("")
    lines.append("### 5.1 耦合模型（片层 + 孔壁）")
    lines.append("")
    lines.append(
        "| coupon_id | S | K_geom,total | 孔壁 20°C (W) | 孔壁 60°C (W) | 孔壁 100°C (W) | 片层 20°C (W) | 片层 60°C (W) | 片层 100°C (W) | 总铜损 20°C (W) | 总铜损 60°C (W) | 总铜损 100°C (W) | N_min 20/60/100°C | 0.25 W 通过 20/60/100°C |"
    )
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|:---:|:---:|")
    for row in payload["layouts"]:
        b = row["by_temperature"]
        e20, e60, e100 = b[temp_key(20.0)], b[temp_key(60.0)], b[temp_key(100.0)]
        p = ["是" if b[temp_key(t)]["barrel_budget_0p25w_pass"] else "否" for t in (20.0, 60.0, 100.0)]
        lines.append(
            f"| `{row['coupon_id']}` | {row['invariants']['sharing_factor_S']:.4f} | {row['invariants']['geometry_factor_total']:.4f} | "
            f"{e20['p_barrel_w']:.4f} | {e60['p_barrel_w']:.4f} | {e100['p_barrel_w']:.4f} | "
            f"{e20['p_sheet_w']:.4f} | {e60['p_sheet_w']:.4f} | {e100['p_sheet_w']:.4f} | "
            f"{e20['p_total_w']:.4f} | {e60['p_total_w']:.4f} | {e100['p_total_w']:.4f} | "
            f"{e20['n_min_fixed_S_assumption']}/{e60['n_min_fixed_S_assumption']}/{e100['n_min_fixed_S_assumption']} | {'/'.join(p)} |"
        )
    lines.append("")
    lines.append("### 5.2 旧固定 0 V 上界参考（仅对比，不混入耦合指标/代理目标）")
    lines.append("")
    lines.append(
        "| coupon_id | S_fixed0V | K_geom,total_fixed0V | 孔壁 20°C (W) | 孔壁 60°C (W) | 孔壁 100°C (W) | 总铜损 20°C (W) | 总铜损 60°C (W) | 总铜损 100°C (W) | N_min 20/60/100°C |"
    )
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for row in payload["layouts"]:
        b = row["by_temperature"]
        e20, e60, e100 = b[temp_key(20.0)]["fixed0v_upper_bound"], b[temp_key(60.0)]["fixed0v_upper_bound"], b[temp_key(100.0)]["fixed0v_upper_bound"]
        old_inv = row["invariants"]["fixed0v_upper_bound"]
        lines.append(
            f"| `{row['coupon_id']}` | {old_inv['sharing_factor_S']:.4f} | {old_inv['geometry_factor_total']:.4f} | "
            f"{e20['p_barrel_w']:.4f} | {e60['p_barrel_w']:.4f} | {e100['p_barrel_w']:.4f} | "
            f"{e20['p_total_w']:.4f} | {e60['p_total_w']:.4f} | {e100['p_total_w']:.4f} | "
            f"{e20['n_min_fixed_S_assumption']}/{e60['n_min_fixed_S_assumption']}/{e100['n_min_fixed_S_assumption']} |"
        )
    lines.append("")
    lines.append("## 6. 与 V0.1.5 口径对比")
    lines.append("")
    if v015.get("available"):
        lines.append(
            f"- V0.1.5 `n20_coupled_loss_summary.json` 只给出 20/60°C 的**耦合孔壁损耗**（60°C 用 `rho_ratio_60c_over_20c=1.1572` 对孔壁线性缩放）、"
            f"0.25 W 通过数（20°C 0/12、60°C 0/12）和固定 S 的 N_min 范围（20°C 24–29、60°C 27–34），旧固定 0 V 只记录 20°C 参考值。"
        )
        lines.append(
            f"- V0.1.7 从固定 SHA-256 的完整摘要重新推导 20/60°C 对应值，{v015['comparisons_count']} 项对照全部一致：`{v015['all_consistent']}`，"
            f"最大相对差 {v015['max_abs_rel_diff']:.3e}；同时扩展到 100°C、片层/总铜损、全部 12 布局逐项温度缩放以及旧固定 0 V 的 20/60/100°C 缩放上界参考。"
        )
        lines.append(
            "- 两版共享同一温度缩放口径：均匀等温、所有铜电阻同乘 f(T)、固定总电流下损耗按 f(T) 线性缩放、无量纲电流分配/S/K_geom 不变。"
        )
    else:
        lines.append(f"- V0.1.5 摘要不可用（{v015.get('reason')}），无法做对照；本报告数值仍来自固定哈希的完整摘要。")
    lines.append("")
    lines.append("## 7. 显式假设")
    lines.append("")
    for idx, item in enumerate(payload["assumptions"], start=1):
        lines.append(f"{idx}. {item}")
    lines.append("")
    lines.append("## 8. 警告")
    lines.append("")
    for item in payload["warnings"]:
        lines.append(f"- {item}")
    lines.append("")
    lines.append("## 9. 限制")
    lines.append("")
    for item in payload["limitations"]:
        lines.append(f"- {item}")
    lines.append("")
    lines.append("## 10. 只读来源与复现")
    lines.append("")
    lines.append(f"- 只读源：`{src['path']}`（{src['bytes']} 字节），SHA-256 `{src['sha256']}`；固定期望 `{src['expected_sha256']}`；只读标记 `{src['read_only']}`，未修改 `{src['modified']}`。")
    if v015.get("available"):
        lines.append(f"- 只读 V0.1.5 对照源：`{v015['path']}`，SHA-256 `{v015['sha256']}`。")
    lines.append(
        "- 复现：`python scripts/assess_n20_coupled_temperature_v017.py`（默认读取只读源、校验 SHA-256、写出 `n20_coupled_temperature_v017.json` 与本文件；不调用 FEMM/AEDT、不写 DB、不修改旧文件）。"
    )
    lines.append(
        "- 数据层级：源数据为 L2 FEMM 2-D DC 0 Hz 20°C 耦合孔壁电阻探针（12 布局，lumped R_b）；60/100°C 为本报告在其上的 L0 线性等温缩放推断，不是独立求解器结果或实测。"
    )
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="V0.1.7 read-only isothermal temperature sensitivity / loss-budget analysis of all 12 coupled N=20 layouts."
    )
    parser.add_argument("--source", type=Path, default=SOURCE_SUMMARY, help="read-only full summary JSON (default: %(default)s)")
    parser.add_argument(
        "--expected-source-sha256",
        default=EXPECTED_SOURCE_SHA256,
        help="pinned SHA-256 of the source summary (default: V0.1.3/V0.1.5 pin)",
    )
    parser.add_argument("--v015-summary", type=Path, default=V015_SUMMARY, help="optional read-only V0.1.5 summary for cross-check")
    parser.add_argument("--out", type=Path, default=OUT_JSON, help="output JSON path (default: %(default)s)")
    parser.add_argument("--md", type=Path, default=OUT_MD, help="output markdown path (default: %(default)s)")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        payload = build_payload(args.source, args.expected_source_sha256, args.v015_summary)
    except SourceDataError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    markdown = render_markdown(payload)
    json_text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    json_bytes = len(json_text.encode("utf-8"))
    if json_bytes > MAX_JSON_BYTES:
        print(f"ERROR: output JSON would be {json_bytes} bytes (> {MAX_JSON_BYTES} byte limit); refusing to write", file=sys.stderr)
        return 1
    try:
        write_json(args.out, payload)
        write_text(args.md, markdown)
    except OSError as exc:
        print(f"ERROR: cannot write outputs: {exc}", file=sys.stderr)
        return 1
    s = payload["summary"]["by_temperature"]
    print(f"source: {payload['source']['path']} sha256={payload['source']['sha256']} (verified)")
    for key in (temp_key(t) for t in payload["temperature_model"]["temperatures_c"]):
        block = s[key]
        c = block["coupled"]
        print(
            f"T={block['temp_c']:.0f}C f={block['rho_factor_vs_20c']:.4f}: "
            f"P_barrel={_fmt_range(c['p_barrel_w_range'])} W, P_sheet={_fmt_range(c['p_sheet_w_range'])} W, "
            f"P_total={_fmt_range(c['p_total_w_range'])} W, pass={c['barrel_budget_0p25w_pass_count_label']}, "
            f"N_min={c['n_min_fixed_S_range'][0]}..{c['n_min_fixed_S_range'][1]}"
        )
    v015 = payload["summary"]["v015_crosscheck"]
    print(f"v015 crosscheck: available={v015['available']} all_consistent={v015['all_consistent']}")
    print(f"wrote: {args.out} ({json_bytes} bytes) and {args.md}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
