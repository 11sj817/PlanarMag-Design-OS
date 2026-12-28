#!/usr/bin/env python
"""FEMM 2-D AC cross-check of the Maxwell 3-D single-block / two-foil benchmarks.

Purpose
-------
The Maxwell 3-D single copper block (20 x 5 x 0.5 mm, sigma = 58 MS/m) gives
R_ac/R_dc = 1.6933 at 100 kHz and 3.3372 at 400 kHz, +44.9 % / +41.7 % above the
infinite-width two-sided 1-D slab reference.  This script runs real FEMM 4.2 2-D
planar AC magnetics (``newdocument(0)``, time-harmonic eddy currents, via
``FemmSession``'s built-in cross-process lock) on the *same* 5 x 0.5 mm cross
section to test whether finite-width 2-D transverse edge physics explains that
deviation, or whether the Maxwell result is inconsistent with 2-D physics.

Cases (all peak current 1 A, real prescribed series circuit, one extrusion)
--------------------------------------------------------------------------
* 5 x 0.5 mm, depth 20 mm == Maxwell block length, rho = 1/58e6 ohm*m (matches
  Maxwell ``copper_58e6``): 0 Hz DC anchor, 100 kHz fine, 400 kHz fine,
  400 kHz coarse mesh (mesh-noise check).
* 5 x 0.5 mm, depth 1.0 m (50x depth): 400 kHz fine, to confirm the 2-D planar
  linear depth scaling (R_dc, R_ac scale with depth; R_ac/R_dc invariant).
* 10 x 0.5 mm, depth 1.0 m (exact ``ac_probe`` default spec, rho = 1.724e-8):
  0 Hz DC anchor, 100 kHz fine, 400 kHz fine, 400 kHz coarse mesh.  Compared
  read-only with the existing ``ac_magnetics_probe.json`` numbers, and put
  beside (NOT equated to) the Maxwell 3-D two-foil result: the two-foil 3-D
  block is 5 mm wide per foil with a single-sided field (0.2 mm gap, opposite
  currents), whereas the 10 x 0.5 mm FEMM foil is an isolated 10 mm wide foil
  with a two-sided field.  Geometry and field boundary differ.

Outputs
-------
Compact JSON (default ``artifacts/maxwell_v012/ac_crosscheck_femm2d.json``)
and a short Markdown summary.  Raw ``.fem`` / ``.ans`` files are staged under
``D:\\Temp\\19863\\opencode\\femm_ac_crosscheck_tmp``, SHA-256 hashed, then
deleted; only sizes and hashes remain in ``raw_cleanup``.  Existing Maxwell and
``ac_probe`` artifacts are read-only (hashes recorded before/after).

The JSON is an auxiliary cross-check record (``record_type`` contains
``comparison``), not a Maxwell result record and never claims VERIFIED status.
"""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import math
import os
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.core.io import sha256_file, write_json, write_text  # noqa: E402
from planarmag.solvers.femm.ac_probe import (  # noqa: E402
    FemmAcFoilSpec,
    FemmAcProbeError,
    ac_reference_factors,
    simulate_ac_foil_case,
)
from planarmag.solvers.femm.adapter import FemmSession, femm_environment  # noqa: E402

SCHEMA = "femm2d_maxwell3d_ac_crosscheck_v1"
RECORD_TYPE = "auxiliary_crosscheck_comparison"
DEFAULT_OUT = ROOT / "artifacts" / "maxwell_v012" / "ac_crosscheck_femm2d.json"
DEFAULT_MD = ROOT / "artifacts" / "maxwell_v012" / "ac_crosscheck_femm2d.md"
DEFAULT_TMP_DIR = Path(r"D:\Temp\19863\opencode\femm_ac_crosscheck_tmp")
MAXWELL_BLOCK_REL = Path("artifacts/maxwell_v012/maxwell_3d_block_eddy.json")
MAXWELL_TWO_FOILS_REL = Path("artifacts/maxwell_v012/maxwell_3d_two_foils.json")
EXISTING_PROBE_REL = Path("artifacts/data_factory/femm_ac_probe/ac_magnetics_probe.json")
MAXWELL_BLOCK_PATH = ROOT / MAXWELL_BLOCK_REL
MAXWELL_TWO_FOILS_PATH = ROOT / MAXWELL_TWO_FOILS_REL
EXISTING_PROBE_PATH = ROOT / EXISTING_PROBE_REL

SIGMA_MAXWELL_S_PER_M = 58.0e6
RHO_MAXWELL_OHM_M = 1.0 / SIGMA_MAXWELL_S_PER_M
FREQUENCIES_HZ: tuple[float, ...] = (100.0e3, 400.0e3)
STRONG_AGREEMENT_TOL = 0.05
AGREEMENT_TOL = 0.08
MESH_NOISE_TOL = 0.01
DEPTH_INVARIANCE_TOL = 1.0e-3
DC_ANCHOR_TOL = 1.0e-3
CURRENT_TOL = 1.0e-5
POWER_TOL = 1.0e-5
EXISTING_PROBE_REPRO_TOL = 1.0e-3
MAX_JSON_BYTES = 100 * 1024


# ---------------------------------------------------------------------------
# Specs and case plan
# ---------------------------------------------------------------------------


def build_specs() -> dict[str, FemmAcFoilSpec]:
    """Three FEMM foil specs: 5x0.5 mm at 20 mm and 1 m depth, plus 10x0.5 mm."""
    common_5mm = dict(
        width_m=5.0e-3,
        thickness_m=0.5e-3,
        box_half_x_m=15.0e-3,
        box_half_y_m=10.0e-3,
        mesh_copper_m=0.015e-3,
        mesh_copper_coarse_m=0.025e-3,
        mesh_air_m=0.5e-3,
        rho_ohm_m=RHO_MAXWELL_OHM_M,
        mu_r=1.0,
        current_peak_a=1.0,
        ac_frequencies_hz=FREQUENCIES_HZ,
        circuit_name="foil",
    )
    return {
        "w5_d20": FemmAcFoilSpec(
            spec_id="crosscheck_5x0.5_depth20mm_rho_58e6", depth_m=0.02, **common_5mm
        ),
        "w5_d1000": FemmAcFoilSpec(
            spec_id="crosscheck_5x0.5_depth1m_rho_58e6", depth_m=1.0, **common_5mm
        ),
        # Exact ac_probe default (10x0.5 mm, depth 1 m, rho 1.724e-8, same box/mesh).
        "w10_d1000": FemmAcFoilSpec(spec_id="crosscheck_10x0.5_depth1m_probe_default_rho"),
    }


def build_case_plan(
    specs: Mapping[str, FemmAcFoilSpec],
) -> list[tuple[str, str, float, float]]:
    """(spec_key, case_id, frequency_hz, mesh_copper_m) for every live solve."""
    fine = {k: s.mesh_copper_m for k, s in specs.items()}
    coarse = {k: s.mesh_copper_coarse_m for k, s in specs.items()}
    return [
        ("w5_d20", "w5_d20_dc_0hz_fine", 0.0, fine["w5_d20"]),
        ("w5_d20", "w5_d20_ac_100khz_fine", 100.0e3, fine["w5_d20"]),
        ("w5_d20", "w5_d20_ac_400khz_fine", 400.0e3, fine["w5_d20"]),
        ("w5_d20", "w5_d20_ac_400khz_coarse", 400.0e3, coarse["w5_d20"]),
        ("w5_d1000", "w5_d1000_ac_400khz_fine", 400.0e3, fine["w5_d1000"]),
        ("w10_d1000", "w10_d1000_dc_0hz_fine", 0.0, fine["w10_d1000"]),
        ("w10_d1000", "w10_d1000_ac_100khz_fine", 100.0e3, fine["w10_d1000"]),
        ("w10_d1000", "w10_d1000_ac_400khz_fine", 400.0e3, fine["w10_d1000"]),
        ("w10_d1000", "w10_d1000_ac_400khz_coarse", 400.0e3, coarse["w10_d1000"]),
    ]


# ---------------------------------------------------------------------------
# Pure helpers (unit-testable without FEMM)
# ---------------------------------------------------------------------------


def rel_diff(a: float, b: float) -> float:
    """Signed relative difference (a - b) / b."""
    a = float(a)
    b = float(b)
    if not (math.isfinite(a) and math.isfinite(b)) or b == 0.0:
        return float("nan")
    return (a - b) / b


def _complex_pair(value: Mapping[str, Any]) -> complex:
    return complex(float(value["re"]), float(value["im"]))


def simplify_case(raw: Mapping[str, Any], spec: FemmAcFoilSpec, spec_key: str) -> dict[str, Any]:
    """Distil one ``simulate_ac_foil_case`` record into a compact JSON-safe case."""
    z = raw["impedance"]
    cur = _complex_pair(raw["circuit"]["current"])
    i_set = float(spec.current_peak_a)
    i_block = _complex_pair(raw["losses"]["total_current_block_integral"])
    block_res = abs(i_block - i_set) / abs(i_set)
    return {
        "case_id": raw["case_id"],
        "spec_key": spec_key,
        "frequency_hz": float(raw["frequency_hz"]),
        "geometry_mm": {
            "width_mm": spec.width_m * 1e3,
            "thickness_mm": spec.thickness_m * 1e3,
            "depth_mm": spec.depth_m * 1e3,
        },
        "rho_ohm_m": float(spec.rho_ohm_m),
        "conductivity_ms_per_m": float(spec.sigma_ms_per_m),
        "mesh_copper_mm": float(raw["mesh_copper_mm"]),
        "mesh": {"nodes": int(raw["mesh"]["nodes"]), "elements": int(raw["mesh"]["elements"])},
        "circuit": {
            "current": {"re": cur.real, "im": cur.imag},
            "voltage": {
                "re": float(raw["circuit"]["voltage"]["re"]),
                "im": float(raw["circuit"]["voltage"]["im"]),
            },
        },
        "impedance": {
            "re_ohm": float(z["re_ohm"]),
            "im_ohm": float(z["im_ohm"]),
            "equivalent_inductance_from_X_h": z.get("equivalent_inductance_from_X_h"),
        },
        "losses": {
            "resistive_loss_block_integral_w": float(raw["losses"]["resistive_loss_block_integral_w"]),
            "expected_power_from_circuit_w": float(raw["losses"]["expected_power_from_circuit_w"]),
            "total_current_block_integral": {"re": i_block.real, "im": i_block.imag},
        },
        "r_dc_analytic_ohm": float(spec.r_dc_analytic_ohm),
        "r_ac_over_r_dc": float(z["re_ohm"]) / float(spec.r_dc_analytic_ohm),
        "checks": {
            "circuit_current_residual_rel": float(raw["checks"]["current_residual_rel"]),
            "block_current_residual_rel": float(block_res),
            "power_identity_rel": float(raw["checks"]["power_identity_rel"]),
        },
        "raw_files": dict(raw.get("raw_files") or {}),
        "timings_s": {
            "solve": float(raw["timings_s"]["solve"]),
            "total": float(raw["timings_s"]["total"]),
        },
    }


def _check(name: str, passed: bool, value: Any, limit: Any, note: str) -> dict[str, Any]:
    return {"name": name, "passed": bool(passed), "value": value, "limit": limit, "note": note}


def validate_case_checks(
    cases: Mapping[str, Mapping[str, Any]], specs: Mapping[str, FemmAcFoilSpec]
) -> list[dict[str, Any]]:
    """Derive all FEMM-internal gating checks from simplified live cases."""
    checks: list[dict[str, Any]] = []

    def case(cid: str) -> Mapping[str, Any] | None:
        return cases.get(cid)

    # DC anchors -----------------------------------------------------------
    for cid, spec_key in (("w5_d20_dc_0hz_fine", "w5_d20"), ("w10_d1000_dc_0hz_fine", "w10_d1000")):
        c = case(cid)
        r_dc_ana = float(specs[spec_key].r_dc_analytic_ohm)
        if c is None:
            checks.append(_check(f"{cid}_matches_analytic_rdc", False, None, DC_ANCHOR_TOL, "case missing"))
        else:
            r_dc = float(c["impedance"]["re_ohm"])
            rel = abs(r_dc - r_dc_ana) / r_dc_ana
            checks.append(
                _check(
                    f"{cid}_matches_analytic_rdc",
                    rel <= DC_ANCHOR_TOL,
                    rel,
                    DC_ANCHOR_TOL,
                    f"|R_dc(FEMM 0 Hz)={r_dc:.8g} - rho*depth/(w*t)={r_dc_ana:.8g}| / analytic",
                )
            )

    # Per-case KCL and power identity --------------------------------------
    for cid, c in cases.items():
        cc = c["checks"]
        cur_res = float(cc["circuit_current_residual_rel"])
        blk_res = float(cc["block_current_residual_rel"])
        p_res = float(cc["power_identity_rel"])
        checks.append(
            _check(
                f"{cid}_kcl_circuit_current",
                cur_res <= CURRENT_TOL,
                cur_res,
                CURRENT_TOL,
                "|I_circuit - I_prescribed| / I_prescribed",
            )
        )
        checks.append(
            _check(
                f"{cid}_kcl_block_current",
                blk_res <= CURRENT_TOL,
                blk_res,
                CURRENT_TOL,
                "|I_block_integral - I_prescribed| / I_prescribed (total current conservation in the single series conductor)",
            )
        )
        checks.append(
            _check(
                f"{cid}_power_identity",
                p_res <= POWER_TOL,
                p_res,
                POWER_TOL,
                "|P_block(4) - 0.5*Re(V I*)| / |0.5*Re(V I*)| for f>0; |P_block - Re(V I*)| for 0 Hz",
            )
        )

    # AC > DC and monotonic in frequency -----------------------------------
    for label, dc_id, lo_id, hi_id in (
        ("w5_d20", "w5_d20_dc_0hz_fine", "w5_d20_ac_100khz_fine", "w5_d20_ac_400khz_fine"),
        ("w10_d1000", "w10_d1000_dc_0hz_fine", "w10_d1000_ac_100khz_fine", "w10_d1000_ac_400khz_fine"),
    ):
        dc, lo, hi = case(dc_id), case(lo_id), case(hi_id)
        if dc is None or lo is None or hi is None:
            checks.append(_check(f"{label}_ac_gt_dc_and_monotonic", False, None, None, "case missing"))
            continue
        r_dc = float(dc["impedance"]["re_ohm"])
        r_lo = float(lo["impedance"]["re_ohm"])
        r_hi = float(hi["impedance"]["re_ohm"])
        checks.append(
            _check(f"{label}_ac_100khz_exceeds_dc", r_lo > r_dc * 1.001, r_lo / r_dc, 1.001, "R_ac(100 kHz)/R_dc(0 Hz) > 1.001")
        )
        checks.append(
            _check(f"{label}_ac_400khz_exceeds_dc", r_hi > r_dc * 1.001, r_hi / r_dc, 1.001, "R_ac(400 kHz)/R_dc(0 Hz) > 1.001")
        )
        checks.append(
            _check(f"{label}_r_ac_increases_with_frequency", r_hi > r_lo, r_hi - r_lo, 0.0, "R_ac(400 kHz) - R_ac(100 kHz) > 0")
        )

    # Mesh noise at 400 kHz --------------------------------------------------
    for label, fine_id, coarse_id in (
        ("w5_d20", "w5_d20_ac_400khz_fine", "w5_d20_ac_400khz_coarse"),
        ("w10_d1000", "w10_d1000_ac_400khz_fine", "w10_d1000_ac_400khz_coarse"),
    ):
        fine, coarse = case(fine_id), case(coarse_id)
        if fine is None or coarse is None:
            checks.append(_check(f"{label}_ac_400khz_mesh_noise", False, None, MESH_NOISE_TOL, "case missing"))
            continue
        r_f = float(fine["impedance"]["re_ohm"])
        r_c = float(coarse["impedance"]["re_ohm"])
        rel = abs(r_f - r_c) / abs(r_f)
        checks.append(
            _check(
                f"{label}_ac_400khz_mesh_noise",
                rel <= MESH_NOISE_TOL,
                rel,
                MESH_NOISE_TOL,
                f"|R_ac(mesh {coarse['mesh_copper_mm']:g} mm) - R_ac(mesh {fine['mesh_copper_mm']:g} mm)| / R_ac(fine); nodes {coarse['mesh']['nodes']} vs {fine['mesh']['nodes']}",
            )
        )

    # Depth invariance (2-D planar extrusion is linear in depth) -----------
    c20, c1000 = case("w5_d20_ac_400khz_fine"), case("w5_d1000_ac_400khz_fine")
    if c20 is None or c1000 is None:
        checks.append(_check("w5_depth_scaling_linear_400khz", False, None, DEPTH_INVARIANCE_TOL, "case missing"))
        checks.append(_check("w5_ratio_depth_invariant_400khz", False, None, DEPTH_INVARIANCE_TOL, "case missing"))
    else:
        d20 = float(c20["geometry_mm"]["depth_mm"])
        d1000 = float(c1000["geometry_mm"]["depth_mm"])
        scale = d1000 / d20
        expected = float(c20["impedance"]["re_ohm"]) * scale
        got = float(c1000["impedance"]["re_ohm"])
        rel_scale = abs(got - expected) / abs(expected)
        ratio20 = float(c20["r_ac_over_r_dc"])
        ratio1000 = float(c1000["r_ac_over_r_dc"])
        rel_ratio = abs(ratio1000 - ratio20) / abs(ratio20)
        checks.append(
            _check(
                "w5_depth_scaling_linear_400khz",
                rel_scale <= DEPTH_INVARIANCE_TOL,
                rel_scale,
                DEPTH_INVARIANCE_TOL,
                f"|R_ac(depth 1.0 m) - {scale:g}*R_ac(depth 20 mm)| / expected",
            )
        )
        checks.append(
            _check(
                "w5_ratio_depth_invariant_400khz",
                rel_ratio <= DEPTH_INVARIANCE_TOL,
                rel_ratio,
                DEPTH_INVARIANCE_TOL,
                "|(R_ac/R_dc at 1.0 m) - (R_ac/R_dc at 20 mm)| / (R_ac/R_dc at 20 mm)",
            )
        )
    return checks


def extract_maxwell_block(doc: Mapping[str, Any]) -> dict[str, Any]:
    """Read-only extraction of the Maxwell 3-D single-block numbers."""
    rows: dict[float, dict[str, Any]] = {}
    for r in doc["results"]:
        f = float(r["frequency_hz"])
        rows[f] = {
            "r_ac_ohm": float(r["r_ac_total_ohm"]),
            "r_ac_over_r_dc": float(r["r_ac_over_r_dc_total"]),
            "solid_loss_w": float(r["raw_solid_loss_w"]),
            "analytic_two_sided_factor": float(r["analytic_matching"]["field_factor_r_ac_over_r_dc"]),
            "analytic_one_sided_factor": float(r["analytic_alternative_other_field_boundary"]["field_factor_r_ac_over_r_dc"]),
            "reported_error_vs_two_sided_1d_pct": float(r["error_vs_matching_analytic_pct"]),
            "reported_error_vs_one_sided_1d_pct": float(r["error_vs_alternative_analytic_pct"]),
        }
    return {
        "r_dc_ohm": float(doc["r_dc_uniform_single_conductor_ohm"]),
        "current_a": float(doc["current_a"]),
        "amplitude_convention": str(doc["excitation"]["amplitude_convention"]),
        "loss_convention": str(doc["excitation"]["loss_convention"]),
        "record_status": str(doc.get("status")),
        "by_frequency": rows,
    }


def extract_maxwell_two_foils(doc: Mapping[str, Any]) -> dict[str, Any]:
    """Read-only extraction of per-foil Maxwell 3-D two-foil numbers."""
    rows: dict[float, dict[str, Any]] = {}
    for r in doc["results"]:
        f = float(r["frequency_hz"])
        rows[f] = {
            "r_ac_per_foil_ohm": float(r["r_ac_per_foil_ohm"]),
            "r_ac_over_r_dc_per_foil": float(r["r_ac_over_r_dc_per_foil"]),
            "total_solid_loss_w": float(r["raw_solid_loss_w"]),
            "analytic_one_sided_factor": float(r["analytic_matching"]["field_factor_r_ac_over_r_dc"]),
            "analytic_two_sided_factor": float(r["analytic_alternative_other_field_boundary"]["field_factor_r_ac_over_r_dc"]),
            "reported_error_vs_one_sided_1d_pct": float(r["error_vs_matching_analytic_pct"]),
        }
    return {
        "r_dc_per_foil_ohm": float(doc["r_dc_uniform_single_conductor_ohm"]),
        "r_dc_total_ohm": float(doc["results"][0]["r_dc_uniform_total_ohm"]),
        "current_a_per_foil": float(doc["current_a"]),
        "amplitude_convention": str(doc["excitation"]["amplitude_convention"]),
        "per_foil_convention": "two identical 20 x 5 x 0.5 mm foils, 0.2 mm vacuum gap, opposite 1 A peak currents; total SolidLoss split equally, per-foil R_ac/R_dc equals total ratio",
        "by_frequency": rows,
    }


def _case_or_none(cases: Mapping[str, Mapping[str, Any]], cid: str) -> Mapping[str, Any] | None:
    return cases.get(cid)


def compare_5mm_vs_maxwell_block(
    cases: Mapping[str, Mapping[str, Any]],
    spec_w5: FemmAcFoilSpec,
    block: Mapping[str, Any],
) -> dict[str, Any]:
    """Per-frequency comparison of FEMM 5x0.5 mm (depth 20 mm) vs Maxwell 3D block."""
    rows: list[dict[str, Any]] = []
    for f in FREQUENCIES_HZ:
        khz = int(round(f / 1e3))
        c = _case_or_none(cases, f"w5_d20_ac_{khz}khz_fine")
        mw = block["by_frequency"].get(float(f))
        ref = ac_reference_factors(spec_w5, float(f))
        if c is None or mw is None:
            rows.append({"frequency_hz": float(f), "available": False})
            continue
        fr = float(c["r_ac_over_r_dc"])
        mr = float(mw["r_ac_over_r_dc"])
        fr_ac = float(c["impedance"]["re_ohm"])
        mw_ac = float(mw["r_ac_ohm"])
        ratio_rel = rel_diff(fr, mr)
        rac_rel = rel_diff(fr_ac, mw_ac)
        frd = float(c["r_dc_analytic_ohm"])
        mrd = float(block["r_dc_ohm"])
        sym = float(ref["f_r_symmetric_slab"])
        dow = float(ref["f_r_dowell_m1"])
        rows.append(
            {
                "frequency_hz": float(f),
                "available": True,
                "femm_case_id": c["case_id"],
                "femm_r_dc_ohm": frd,
                "maxwell_r_dc_ohm": mrd,
                "r_dc_rel_diff": rel_diff(frd, mrd),
                "femm_r_ac_ohm": fr_ac,
                "maxwell_r_ac_ohm": mw_ac,
                "r_ac_abs_diff_ohm": fr_ac - mw_ac,
                "r_ac_rel_diff": rac_rel,
                "femm_r_ac_over_r_dc": fr,
                "maxwell_r_ac_over_r_dc": mr,
                "ratio_abs_diff": fr - mr,
                "ratio_rel_diff": ratio_rel,
                "ratio_abs_rel_diff": abs(ratio_rel),
                "within_5pct": abs(ratio_rel) <= STRONG_AGREEMENT_TOL,
                "within_8pct": abs(ratio_rel) <= AGREEMENT_TOL,
                "one_d_references": {
                    "skin_depth_m": float(ref["skin_depth_m"]),
                    "penetration_ratio_t_over_delta": float(ref["penetration_ratio_delta"]),
                    "two_sided_symmetric_slab_f_r": sym,
                    "two_sided_layer_solver_f_r": float(ref["f_r_symmetric_slab_layer_solver"]),
                    "one_sided_dowell_m1_f_r": dow,
                    "femm_vs_two_sided_1d_rel_diff": rel_diff(fr, sym),
                    "femm_vs_one_sided_dowell_m1_rel_diff": rel_diff(fr, dow),
                    "maxwell_recomputed_vs_two_sided_1d_rel_diff": rel_diff(mr, sym),
                    "maxwell_recomputed_vs_one_sided_dowell_m1_rel_diff": rel_diff(mr, dow),
                    "maxwell_reported_vs_two_sided_1d_pct": float(mw["reported_error_vs_two_sided_1d_pct"]),
                    "maxwell_reported_vs_one_sided_dowell_m1_pct": float(mw["reported_error_vs_one_sided_1d_pct"]),
                    "femm_minus_maxwell_vs_two_sided_1d_rel_diff": rel_diff(fr, sym) - rel_diff(mr, sym),
                },
            }
        )
    available = [r for r in rows if r.get("available")]
    both_ok = len(available) == len(FREQUENCIES_HZ)
    max_abs_ratio_rel = max((r["ratio_abs_rel_diff"] for r in available), default=None)
    summary = {
        "both_frequencies_available": both_ok,
        "max_abs_ratio_rel_diff": max_abs_ratio_rel,
        "within_5pct_both_frequencies": bool(both_ok and all(r["within_5pct"] for r in available)),
        "within_8pct_both_frequencies": bool(both_ok and all(r["within_8pct"] for r in available)),
        "tolerance_strong": STRONG_AGREEMENT_TOL,
        "tolerance_accept": AGREEMENT_TOL,
    }
    return {
        "model_pair": "FEMM 2-D planar 5x0.5 mm (depth 20 mm, sigma 58 MS/m) vs Maxwell 3-D block 20x5x0.5 mm (sigma 58 MS/m)",
        "notes": [
            "Both use peak 1 A, sigma = 58 MS/m, 0.5 mm thickness and 5 mm width; FEMM depth 20 mm equals the Maxwell block length so R_dc and R_ac are directly comparable in ohm.",
            "FEMM 2-D has no end faces/terminals and no x-variation; Maxwell 3-D has current terminals on the two 5 x 0.5 mm end faces at the region boundary.",
            "R_ac/R_dc is the primary comparison quantity (independent of depth/conductivity scale); R_ac in ohm is secondary and assumes 20 mm effective length.",
        ],
        "rows": rows,
        "summary": summary,
    }


def compare_10mm_context(
    cases: Mapping[str, Mapping[str, Any]],
    spec_w10: FemmAcFoilSpec,
    two_foils: Mapping[str, Any],
    probe_doc: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """10x0.5 mm FEMM results vs existing probe and (context only) Maxwell two foils."""
    rows: list[dict[str, Any]] = []
    probe_refs = (probe_doc or {}).get("one_d_references", {})
    for f in FREQUENCIES_HZ:
        khz = int(round(f / 1e3))
        c = _case_or_none(cases, f"w10_d1000_ac_{khz}khz_fine")
        mw = two_foils["by_frequency"].get(float(f))
        ref = ac_reference_factors(spec_w10, float(f))
        if c is None:
            rows.append({"frequency_hz": float(f), "available": False})
            continue
        fr = float(c["r_ac_over_r_dc"])
        probe_key = f"{khz}_khz"
        pref = probe_refs.get(probe_key) if isinstance(probe_refs, Mapping) else None
        row: dict[str, Any] = {
            "frequency_hz": float(f),
            "available": True,
            "femm_case_id": c["case_id"],
            "femm_r_dc_ohm": float(c["r_dc_analytic_ohm"]),
            "femm_r_ac_ohm": float(c["impedance"]["re_ohm"]),
            "femm_r_ac_over_r_dc": fr,
            "one_d_references": {
                "skin_depth_m": float(ref["skin_depth_m"]),
                "penetration_ratio_t_over_delta": float(ref["penetration_ratio_delta"]),
                "two_sided_symmetric_slab_f_r": float(ref["f_r_symmetric_slab"]),
                "one_sided_dowell_m1_f_r": float(ref["f_r_dowell_m1"]),
                "femm_vs_two_sided_1d_rel_diff": rel_diff(fr, float(ref["f_r_symmetric_slab"])),
                "femm_vs_one_sided_dowell_m1_rel_diff": rel_diff(fr, float(ref["f_r_dowell_m1"])),
            },
        }
        if pref is not None:
            row["existing_probe"] = {
                "probe_r_ac_ohm": float(pref["r_ac_femm_ohm"]),
                "probe_r_ac_over_r_dc": float(pref["f_r_femm_2d"]),
                "r_ac_rel_diff": rel_diff(float(c["impedance"]["re_ohm"]), float(pref["r_ac_femm_ohm"])),
                "ratio_rel_diff": rel_diff(fr, float(pref["f_r_femm_2d"])),
                "reproduced_within_tolerance": abs(
                    rel_diff(float(c["impedance"]["re_ohm"]), float(pref["r_ac_femm_ohm"]))
                )
                <= EXISTING_PROBE_REPRO_TOL,
            }
        if mw is not None:
            mr = float(mw["r_ac_over_r_dc_per_foil"])
            row["maxwell_two_foils_context"] = {
                "physically_equivalent_to_femm_10x0.5": False,
                "why_not_equivalent": (
                    "Maxwell two-foil model: two 5 mm wide x 0.5 mm thick foils separated by 0.2 mm vacuum, opposite currents -> "
                    "single-sided field per foil (Dowell m=1-like boundary), 3-D with end terminals. "
                    "FEMM 10x0.5 mm model: one isolated 10 mm wide x 0.5 mm foil -> two-sided field, 2-D extrusion. "
                    "Both width and field boundary differ; this row is context only and is not an agreement test."
                ),
                "maxwell_r_ac_over_r_dc_per_foil": mr,
                "maxwell_one_sided_dowell_m1_f_r": float(mw["analytic_one_sided_factor"]),
                "maxwell_two_sided_slab_f_r": float(mw["analytic_two_sided_factor"]),
                "ratio_abs_diff_femm_minus_maxwell": fr - mr,
                "ratio_rel_diff": rel_diff(fr, mr),
                "within_8pct": abs(rel_diff(fr, mr)) <= AGREEMENT_TOL,
            }
        rows.append(row)
    return {
        "model": "FEMM 2-D planar 10x0.5 mm isolated foil (depth 1 m, rho 1.724e-8 ohm*m, ac_probe default spec)",
        "notes": [
            "Existing ac_magnetics_probe.json is read only and re-derived live at 100/400 kHz as a reproducibility check.",
            "Maxwell 3-D two-foil numbers are per-foil values (equal loss split between two identical foils carrying equal |I|).",
            "No direct equivalence is claimed between FEMM 10x0.5 mm and Maxwell two foils; see why_not_equivalent.",
        ],
        "rows": rows,
    }


def evaluate_crosscheck(
    cases: Mapping[str, Mapping[str, Any]],
    specs: Mapping[str, FemmAcFoilSpec],
    block: Mapping[str, Any],
    two_foils: Mapping[str, Any],
    probe_doc: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Pure evaluation: FEMM checks, comparisons, verdict text."""
    case_checks = validate_case_checks(cases, specs)
    block_cmp = compare_5mm_vs_maxwell_block(cases, specs["w5_d20"], block)
    ten_mm = compare_10mm_context(cases, specs["w10_d1000"], two_foils, probe_doc)

    probe_repro = []
    for f in FREQUENCIES_HZ:
        khz = int(round(f / 1e3))
        c = cases.get(f"w10_d1000_ac_{khz}khz_fine")
        pref = ((probe_doc or {}).get("one_d_references") or {}).get(f"{khz}_khz")
        if c is not None and pref is not None:
            probe_repro.append(abs(rel_diff(float(c["impedance"]["re_ohm"]), float(pref["r_ac_femm_ohm"]))))
    probe_repro_ok = bool(probe_repro) and all(v <= EXISTING_PROBE_REPRO_TOL for v in probe_repro)
    if len(probe_repro) != len(FREQUENCIES_HZ):
        probe_repro_ok = False
    case_checks.append(
        _check(
            "w10_rerun_reproduces_existing_probe",
            probe_repro_ok,
            max(probe_repro) if probe_repro else None,
            EXISTING_PROBE_REPRO_TOL,
            "max |R_ac(rerun) - R_ac(ac_magnetics_probe.json)| / R_ac(existing) at 100/400 kHz",
        )
    )

    bsum = block_cmp["summary"]
    rows_ok = [r for r in block_cmp["rows"] if r.get("available")]
    both_dev_1d = bool(
        bsum["both_frequencies_available"]
        and all(abs(r["one_d_references"]["maxwell_recomputed_vs_two_sided_1d_rel_diff"]) >= 0.20 for r in rows_ok)
    )
    femm_close = bool(bsum["within_8pct_both_frequencies"])
    edge_supported = bool(both_dev_1d and femm_close)
    block_cmp["summary"].update(
        {
            "maxwell_block_deviates_from_two_sided_1d_by_ge_20pct_both_frequencies": both_dev_1d,
            "finite_width_2d_edge_effect_explanation_supported": edge_supported,
        }
    )

    if not rows_ok or len(rows_ok) != len(FREQUENCIES_HZ):
        interpretation = "Incomplete FEMM-vs-Maxwell comparison; no claim made."
    else:
        parts = []
        for r in rows_ok:
            parts.append(
                f"{int(round(r['frequency_hz'] / 1e3))} kHz: FEMM {r['femm_r_ac_over_r_dc']:.4f} vs Maxwell {r['maxwell_r_ac_over_r_dc']:.4f} "
                f"({r['ratio_rel_diff'] * 100:+.2f}%)"
            )
        dev_text = "; ".join(
            f"{int(round(r['frequency_hz'] / 1e3))} kHz FEMM {r['one_d_references']['femm_vs_two_sided_1d_rel_diff'] * 100:+.1f}% / "
            f"Maxwell {r['one_d_references']['maxwell_recomputed_vs_two_sided_1d_rel_diff'] * 100:+.1f}% vs two-sided 1-D"
            for r in rows_ok
        )
        if edge_supported:
            interpretation = (
                "Finite-width 2-D transverse edge effect supported: FEMM 2-D on the same 5x0.5 mm cross-section agrees with the "
                f"Maxwell 3-D block within {AGREEMENT_TOL * 100:g}% at both frequencies ({'; '.join(parts)}), while both sit far above "
                f"the infinite-width two-sided 1-D slab ({dev_text}). The 42-45% 1-D deviation is therefore reproduced by finite-width "
                "2-D physics and is not evidence of a Maxwell solver error. The residual FEMM-Maxwell gap is consistent with 3-D "
                "end/terminal and discretisation differences (not separately quantified here)."
            )
        elif femm_close and not both_dev_1d:
            interpretation = (
                f"FEMM 2-D agrees with the Maxwell 3-D block within {AGREEMENT_TOL * 100:g}% ({'; '.join(parts)}), but the Maxwell "
                "deviation from the two-sided 1-D slab is not >= 20% at both frequencies; the edge-effect attribution is only partial."
            )
        else:
            interpretation = (
                "FEMM 2-D 5x0.5 mm does NOT agree with the Maxwell 3-D block within "
                f"{AGREEMENT_TOL * 100:g}% at both frequencies ({'; '.join(parts)}); the 1-D deviation cannot be attributed solely to "
                f"finite-width 2-D edge physics on this comparison ({dev_text}). Investigate discretisation, terminal/end effects or boundary differences."
            )

    fe_total = float(specs["w5_d20"].r_dc_analytic_ohm)
    return {
        "femm_validation_checks": case_checks,
        "femm_validation_all_passed": bool(case_checks) and all(c["passed"] for c in case_checks),
        "comparison_5mm_vs_maxwell_block": block_cmp,
        "comparison_10mm_context": ten_mm,
        "verdict": {
            "femm_2d_dc_anchor_ohm_w5_d20": fe_total,
            "femm_2d_vs_maxwell_block_within_5pct_both": bsum["within_5pct_both_frequencies"],
            "femm_2d_vs_maxwell_block_within_8pct_both": bsum["within_8pct_both_frequencies"],
            "max_abs_ratio_rel_diff": bsum["max_abs_ratio_rel_diff"],
            "finite_width_2d_edge_effect_explanation_supported": edge_supported,
            "interpretation": interpretation,
        },
    }


# ---------------------------------------------------------------------------
# Raw artifact handling
# ---------------------------------------------------------------------------


def collect_raw_manifest(run_dir: Path) -> list[dict[str, Any]]:
    files: list[dict[str, Any]] = []
    if not run_dir.exists():
        return files
    for p in sorted(run_dir.rglob("*")):
        if p.is_file():
            files.append(
                {
                    "relative_path": p.relative_to(run_dir).as_posix(),
                    "bytes": int(p.stat().st_size),
                    "sha256": sha256_file(p),
                }
            )
    return files


def cleanup_raw_dir(tmp_root: Path, run_dir: Path, files: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    errors: list[str] = []
    removed = False
    try:
        if run_dir.exists():
            shutil.rmtree(run_dir)
        removed = not run_dir.exists()
    except Exception as exc:  # pragma: no cover - filesystem failure
        errors.append(f"rmtree {run_dir}: {exc!r}")
    tmp_dir_removed = False
    if tmp_root.exists() and not any(tmp_root.iterdir()):
        try:
            tmp_root.rmdir()
            tmp_dir_removed = True
        except Exception as exc:  # pragma: no cover
            errors.append(f"rmdir {tmp_root}: {exc!r}")
    leftovers = sorted(p.relative_to(tmp_root).as_posix() for p in tmp_root.rglob("*")) if tmp_root.exists() else []
    entries = [dict(f) for f in files]
    all_deleted = bool(removed and not leftovers and all(not (run_dir / e["relative_path"]).exists() for e in entries))
    return {
        "temp_root": str(tmp_root),
        "run_dir": str(run_dir),
        "files": entries,
        "file_count": len(entries),
        "total_bytes": int(sum(int(e["bytes"]) for e in entries)),
        "run_dir_removed": removed,
        "tmp_dir_removed": tmp_dir_removed,
        "tmp_dir_exists_after_cleanup": tmp_root.exists(),
        "leftover_paths": leftovers,
        "all_deleted": all_deleted,
        "errors": errors,
        "status": "deleted_after_hash_manifest" if all_deleted and not errors else "cleanup_incomplete",
    }


# ---------------------------------------------------------------------------
# Main runner
# ---------------------------------------------------------------------------


def _source_snapshot(rel: Path, path: Path) -> dict[str, Any]:
    return {
        "path": rel.as_posix(),
        "exists": path.exists(),
        "sha256_before": sha256_file(path) if path.exists() else None,
    }


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def run_crosscheck(
    out_path: str | Path = DEFAULT_OUT,
    *,
    md_path: str | Path | None = DEFAULT_MD,
    tmp_dir: str | Path = DEFAULT_TMP_DIR,
    write_outputs: bool = True,
) -> dict[str, Any]:
    """Run the real FEMM 2-D AC cross-check and write compact JSON (+ optional MD)."""
    started = datetime.now(timezone.utc)
    t_start = time.perf_counter()
    tmp_root = Path(tmp_dir)
    if not str(tmp_root).isascii():
        raise ValueError(f"tmp_dir must be an ASCII path for FEMM, got {tmp_root}")
    specs = build_specs()
    plan = build_case_plan(specs)
    env = femm_environment()

    sources = {
        "maxwell_block": _source_snapshot(MAXWELL_BLOCK_REL, MAXWELL_BLOCK_PATH),
        "maxwell_two_foils": _source_snapshot(MAXWELL_TWO_FOILS_REL, MAXWELL_TWO_FOILS_PATH),
        "existing_femm_probe": _source_snapshot(EXISTING_PROBE_REL, EXISTING_PROBE_PATH),
    }
    block_doc: dict[str, Any] | None = None
    two_foil_doc: dict[str, Any] | None = None
    probe_doc: dict[str, Any] | None = None
    errors: list[dict[str, Any]] = []
    try:
        block_doc = _read_json(MAXWELL_BLOCK_PATH)
    except Exception as exc:
        errors.append({"stage": "read_maxwell_block", "case_id": None, "message": repr(exc)})
    try:
        two_foil_doc = _read_json(MAXWELL_TWO_FOILS_PATH)
    except Exception as exc:
        errors.append({"stage": "read_maxwell_two_foils", "case_id": None, "message": repr(exc)})
    try:
        probe_doc = _read_json(EXISTING_PROBE_PATH) if EXISTING_PROBE_PATH.exists() else None
    except Exception as exc:
        errors.append({"stage": "read_existing_probe", "case_id": None, "message": repr(exc)})

    result: dict[str, Any] = {
        "schema": SCHEMA,
        "record_type": RECORD_TYPE,
        "kind": "femm_2d_vs_maxwell_3d_ac_crosscheck",
        "status": "INCOMPLETE",
        "tier_tags": ["L2_FEMM_2D_AC", "L3_MAXWELL_3D_COMPARISON"],
        "hardware_release_status": "NOT_RELEASED",
        "timestamp_utc": started.isoformat(),
        "scope": (
            "Auxiliary cross-check: real FEMM 4.2 2-D planar AC magnetics on a 5x0.5 mm foil cross-section compared with the "
            "existing Maxwell 3-D single-block benchmark; optional 10x0.5 mm FEMM context vs Maxwell two foils. "
            "NOT a production AC adapter, NOT a Maxwell result record, NOT a hardware design release."
        ),
        "solver": {
            "name": "FEMM 4.2 22Oct2023 (fkern magnetics, time-harmonic planar)",
            "interface": "pyfemm mi_*/mo_* via planarmag.solvers.femm.adapter.FemmSession (built-in cross-process lock + ASCII staging); all cases reuse one session",
            "femm_environment": env,
            "pyfemm_version": None,
        },
        "source_artifacts_read_only": sources,
        "specs": {
            key: {
                "spec_id": s.spec_id,
                "width_mm": s.width_m * 1e3,
                "thickness_mm": s.thickness_m * 1e3,
                "depth_m": s.depth_m,
                "box_half_x_mm": s.box_half_x_m * 1e3,
                "box_half_y_mm": s.box_half_y_m * 1e3,
                "rho_ohm_m": s.rho_ohm_m,
                "sigma_ms_per_m": s.sigma_ms_per_m,
                "r_dc_analytic_ohm": s.r_dc_analytic_ohm,
                "mesh_copper_mm": s.mesh_copper_m * 1e3,
                "mesh_copper_coarse_mm": s.mesh_copper_coarse_m * 1e3,
                "mesh_air_mm": s.mesh_air_m * 1e3,
                "current_peak_a": s.current_peak_a,
                "ac_frequencies_hz": list(s.ac_frequencies_hz),
                "precision": s.precision,
                "min_angle_deg": s.min_angle_deg,
                "acsolver": s.acsolver,
                "circuit_name": s.circuit_name,
                "outer_boundary": "A = 0 on all four air-box sides (Prescribed A, A0=0)",
            }
            for key, s in specs.items()
        },
        "case_plan": [
            {"spec_key": k, "case_id": cid, "frequency_hz": f, "mesh_copper_m": m} for k, cid, f, m in plan
        ],
        "femm_cases": [],
        "evaluation": None,
        "comparison_5mm_vs_maxwell_block_extracted": None,
        "comparison_10mm_context_extracted": None,
        "raw_cleanup": {"status": "not_started", "files": [], "file_count": 0, "total_bytes": 0, "all_deleted": None},
        "errors": errors,
        "limitations": [
            "FEMM 2-D planar extrusion has no 3-D end faces, terminals or lead effects; the Maxwell 3-D block has 1 A current terminals on both 20 mm end faces, so an exact match is not expected.",
            "FEMM air box is 30 x 20 mm with A=0 outer boundary; Maxwell air region pads are 6 mm in y/z and 0 mm in x. Outer-boundary placement differs and is not swept here.",
            "FEMM 2-D uses one series circuit with prescribed peak current (single solid conductor); Maxwell 3-D uses solid current terminals with eddy effects enabled. Both conventions are peak 1 A, time-average loss, so R_ac = Re(V/I) in FEMM equals 2*P/I_peak^2 in Maxwell.",
            "Two-mesh noise check (0.015 vs 0.025 mm copper mesh at 400 kHz) is a coarse/fine indicator, not a full convergence or Richardson-extrapolation study.",
            "Depth check (20 mm vs 1.0 m) only verifies the exact linear depth scaling of the 2-D planar formulation; it does not validate 3-D physics.",
            "10x0.5 mm FEMM vs Maxwell 3-D two foils is context only: width (10 vs 5 mm), field boundary (two-sided vs single-sided) and dimensionality differ; no equivalence is claimed.",
            "The Maxwell 3-D block record remains UNVERIFIED_LIVE for its original 1-D postcheck; this cross-check does not change, overwrite or re-grade any Maxwell artifact or validation summary.",
            "Raw .fem/.ans files are hashed and deleted; only hashes/sizes are retained, so they cannot be re-inspected from the JSON later (re-run the script to regenerate).",
            "Research coupon comparison only; NOT_RELEASED.",
        ],
    }
    try:
        result["solver"]["pyfemm_version"] = importlib.metadata.version("pyfemm")
    except Exception:
        pass

    # ---- real FEMM run ----------------------------------------------------
    live_cases: dict[str, dict[str, Any]] = {}
    case_errors = 0
    if not env.get("available"):
        errors.append({"stage": "environment", "case_id": None, "message": f"FEMM/pyfemm unavailable: {env.get('error')}"})
        result["raw_cleanup"] = {"status": "not_started", "files": [], "file_count": 0, "total_bytes": 0, "all_deleted": None}
    else:
        tmp_root.mkdir(parents=True, exist_ok=True)
        run_dir = tmp_root / f"run_{started.strftime('%Y%m%dT%H%M%SZ')}_p{os.getpid()}"
        run_dir.mkdir(parents=True, exist_ok=False)
        result["raw_cleanup"] = {"status": "in_progress", "temp_root": str(tmp_root), "run_dir": str(run_dir), "files": []}
        try:
            with FemmSession() as session:
                for spec_key, case_id, freq, mesh in plan:
                    try:
                        raw = simulate_ac_foil_case(
                            specs[spec_key],
                            freq,
                            run_dir,
                            session=session,
                            case_id=case_id,
                            mesh_copper_m=mesh,
                        )
                    except FemmAcProbeError as exc:
                        case_errors += 1
                        errors.append({"stage": exc.stage, "case_id": exc.case_id, "message": str(exc)})
                        continue
                    except Exception as exc:  # pragma: no cover - session/API failure
                        case_errors += 1
                        errors.append({"stage": "unexpected", "case_id": case_id, "message": f"{type(exc).__name__}: {exc}"})
                        continue
                    live_cases[case_id] = simplify_case(raw, specs[spec_key], spec_key)
                    result["femm_cases"].append(live_cases[case_id])
        except Exception as exc:
            errors.append({"stage": "session", "case_id": None, "message": f"FemmSession failure: {type(exc).__name__}: {exc}"})
        finally:
            manifest = collect_raw_manifest(run_dir)
            result["raw_cleanup"] = cleanup_raw_dir(tmp_root, run_dir, manifest)

    # ---- evaluation -------------------------------------------------------
    if (
        block_doc is not None
        and two_foil_doc is not None
        and len(live_cases) == len(plan)
        and case_errors == 0
    ):
        block = extract_maxwell_block(block_doc)
        two_foils = extract_maxwell_two_foils(two_foil_doc)
        result["comparison_5mm_vs_maxwell_block_extracted"] = block
        result["comparison_10mm_context_extracted"] = two_foils
        ev = evaluate_crosscheck(live_cases, specs, block, two_foils, probe_doc)
        result["evaluation"] = ev
        result["status"] = "CROSSCHECK_COMPLETE" if ev["femm_validation_all_passed"] else "CHECKS_FAILED"
    elif live_cases:
        result["status"] = "PARTIAL"
    else:
        result["status"] = "INCOMPLETE"

    # ---- read-only source hash after -------------------------------------
    for key, rel, path in (
        ("maxwell_block", MAXWELL_BLOCK_REL, MAXWELL_BLOCK_PATH),
        ("maxwell_two_foils", MAXWELL_TWO_FOILS_REL, MAXWELL_TWO_FOILS_PATH),
        ("existing_femm_probe", EXISTING_PROBE_REL, EXISTING_PROBE_PATH),
    ):
        after = sha256_file(path) if path.exists() else None
        sources[key]["sha256_after"] = after
        sources[key]["unchanged"] = bool(sources[key]["sha256_before"] is not None and sources[key]["sha256_before"] == after)

    result["timings_s"] = {"total": time.perf_counter() - t_start}
    result["timestamp_completed_utc"] = datetime.now(timezone.utc).isoformat()

    if write_outputs:
        out = Path(out_path)
        write_json(out, result)
        if md_path is not None:
            write_text(Path(md_path), render_markdown(result))
        result["artifacts_written"] = {
            "json": str(out),
            "md": str(md_path) if md_path is not None else None,
        }
    return result


# ---------------------------------------------------------------------------
# Markdown summary
# ---------------------------------------------------------------------------


def _fmt_pct(x: Any, digits: int = 2) -> str:
    if x is None or not isinstance(x, (int, float)) or not math.isfinite(float(x)):
        return "—"
    return f"{float(x) * 100:+.{digits}f}%"


def _fmt_num(x: Any, digits: int = 6) -> str:
    if x is None or not isinstance(x, (int, float)) or not math.isfinite(float(x)):
        return "—"
    return f"{float(x):.{digits}g}"


def render_markdown(result: Mapping[str, Any]) -> str:
    lines: list[str] = []
    lines.append("# FEMM 2-D AC × Maxwell 3-D 单铜板/双箔交叉核对（5×0.5 mm）")
    lines.append("")
    ev = result.get("evaluation")
    lines.append(f"- 状态：`{result.get('status')}`；记录类型：`{result.get('record_type')}`；硬件：`NOT_RELEASED`")
    lines.append(f"- 生成时间（UTC）：`{result.get('timestamp_completed_utc')}`")
    lines.append(f"- 求解器：{result.get('solver', {}).get('name')}；pyfemm `{result.get('solver', {}).get('pyfemm_version')}`；全部算例复用同一 `FemmSession`（内置跨进程锁）")
    lines.append("- 数据：`ac_crosscheck_femm2d.json`（同目录），本文件由其自动生成；是辅助交叉核对记录，不是 Maxwell 结果记录")
    lines.append("")
    lines.append("## FEMM 真实算例")
    lines.append("")
    if result.get("femm_cases"):
        lines.append("| case | 截面 (mm) | 深度 (mm) | f (kHz) | 铜网格 (mm) | 节点/单元 | R_dc 解析 (Ω) | R_ac (Ω) | R_ac/R_dc | KCL 电流残差 | 块电流残差 | 功率恒等残差 |")
        lines.append("|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
        for c in result["femm_cases"]:
            g = c["geometry_mm"]
            ch = c["checks"]
            lines.append(
                f"| {c['case_id']} | {g['width_mm']:g}×{g['thickness_mm']:g} | {g['depth_mm']:g} | {c['frequency_hz'] / 1e3:g} | "
                f"{c['mesh_copper_mm']:g} | {c['mesh']['nodes']}/{c['mesh']['elements']} | {_fmt_num(c['r_dc_analytic_ohm'])} | "
                f"{_fmt_num(c['impedance']['re_ohm'])} | {c['r_ac_over_r_dc']:.4f} | {ch['circuit_current_residual_rel']:.2e} | "
                f"{ch['block_current_residual_rel']:.2e} | {ch['power_identity_rel']:.2e} |"
            )
        lines.append("")
    else:
        lines.append("本次没有获得真实 FEMM 结果；未编造任何数值。")
        lines.append("")
    if ev:
        b = ev["comparison_5mm_vs_maxwell_block"]
        s = b["summary"]
        lines.append("## 5×0.5 mm：FEMM 2-D（深度 20 mm）vs Maxwell 3-D 单铜板（20×5×0.5 mm，σ=58 MS/m）")
        lines.append("")
        lines.append("| f (kHz) | FEMM R_ac/R_dc | Maxwell R_ac/R_dc | 比值相对差 | FEMM R_ac (Ω) | Maxwell R_ac (Ω) | R_ac 相对差 | 双面 1-D 对称板 | 单面 1-D Dowell m=1 | FEMM vs 双面 1-D | Maxwell vs 双面 1-D | ≤5% | ≤8% |")
        lines.append("|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|")
        for r in b["rows"]:
            if not r.get("available"):
                continue
            ref = r["one_d_references"]
            lines.append(
                f"| {r['frequency_hz'] / 1e3:g} | {r['femm_r_ac_over_r_dc']:.4f} | {r['maxwell_r_ac_over_r_dc']:.4f} | "
                f"{_fmt_pct(r['ratio_rel_diff'])} | {_fmt_num(r['femm_r_ac_ohm'])} | {_fmt_num(r['maxwell_r_ac_ohm'])} | "
                f"{_fmt_pct(r['r_ac_rel_diff'])} | {ref['two_sided_symmetric_slab_f_r']:.4f} | {ref['one_sided_dowell_m1_f_r']:.4f} | "
                f"{_fmt_pct(ref['femm_vs_two_sided_1d_rel_diff'], 1)} | {_fmt_pct(ref['maxwell_recomputed_vs_two_sided_1d_rel_diff'], 1)} | "
                f"{r['within_5pct']} | {r['within_8pct']} |"
            )
        lines.append("")
        lines.append(f"- 结论：{ev['verdict']['interpretation']}")
        lines.append("")
        t = ev["comparison_10mm_context"]
        lines.append("## 10×0.5 mm：FEMM 2-D（ac_probe 默认规格）复现与 Maxwell 3-D 双箔（仅背景，不等同）")
        lines.append("")
        lines.append("| f (kHz) | FEMM R_ac/R_dc | 现有探针 R_ac/R_dc | 复现相对差 | 双面 1-D | 单面 1-D Dowell m=1 | Maxwell 双箔每片 R_ac/R_dc | 相对差（仅背景） |")
        lines.append("|---:|---:|---:|---:|---:|---:|---:|---:|")
        for r in t["rows"]:
            if not r.get("available"):
                continue
            ref = r["one_d_references"]
            ep = r.get("existing_probe", {})
            mc = r.get("maxwell_two_foils_context", {})
            lines.append(
                f"| {r['frequency_hz'] / 1e3:g} | {r['femm_r_ac_over_r_dc']:.4f} | {ep.get('probe_r_ac_over_r_dc', float('nan')):.4f} | "
                f"{_fmt_pct(ep.get('ratio_rel_diff'))} | {ref['two_sided_symmetric_slab_f_r']:.4f} | {ref['one_sided_dowell_m1_f_r']:.4f} | "
                f"{mc.get('maxwell_r_ac_over_r_dc_per_foil', float('nan')):.4f} | {_fmt_pct(mc.get('ratio_rel_diff'))} |"
            )
        lines.append("")
        lines.append("- 说明：10×0.5 mm FEMM 是孤立 10 mm 宽铜箔、双面场；Maxwell 双箔每片 5 mm 宽、反向电流、单面场，宽度与边界均不同，不能直接等同。")
        lines.append("")
        lines.append("## FEMM 内部校验")
        lines.append("")
        lines.append("| 检查 | 通过 | 数值 | 限值 |")
        lines.append("|---|---|---:|---:|")
        for c in ev["femm_validation_checks"]:
            v = "—" if c["value"] is None else (f"{c['value']:.3e}" if isinstance(c["value"], (int, float)) else str(c["value"]))
            lim = "—" if c["limit"] is None else f"{c['limit']:g}"
            lines.append(f"| {c['name']} | {c['passed']} | {v} | {lim} |")
        lines.append("")
    else:
        lines.append("## 评估")
        lines.append("")
        lines.append("FEMM 或输入不完整，未形成完整核对结论。")
        lines.append("")
    raw = result.get("raw_cleanup", {})
    lines.append("## 原始文件哈希与清理")
    lines.append("")
    lines.append(
        f"- 临时目录 `{raw.get('temp_root', '—')}`；运行子目录 `{raw.get('run_dir', '—')}`；文件数 {raw.get('file_count', 0)}，总字节 {raw.get('total_bytes', 0)}；"
        f"全部删除：`{raw.get('all_deleted')}`；状态：`{raw.get('status')}`"
    )
    for f in raw.get("files", []):
        lines.append(f"- `{f['relative_path']}` — {f['bytes']} B — `{f['sha256']}`")
    lines.append("")
    lines.append("## 局限")
    lines.append("")
    for lim in result.get("limitations", []):
        lines.append(f"- {lim}")
    lines.append("")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run FEMM 2-D AC cross-check against Maxwell 3-D 5x0.5 mm block.")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="compact JSON output path")
    parser.add_argument("--md", default=str(DEFAULT_MD), help="short Markdown output path ('' to skip)")
    parser.add_argument("--tmp-dir", default=str(DEFAULT_TMP_DIR), help="ASCII temp directory for raw .fem/.ans (hashed then deleted)")
    args = parser.parse_args(argv)
    md = args.md if args.md else None
    res = run_crosscheck(args.out, md_path=md, tmp_dir=args.tmp_dir)
    ev = res.get("evaluation") or {}
    verdict = ev.get("verdict") or {}
    b = (ev.get("comparison_5mm_vs_maxwell_block") or {}).get("rows", [])
    summary = {
        "status": res["status"],
        "cases": len(res["femm_cases"]),
        "errors": res["errors"],
        "femm_checks_all_passed": ev.get("femm_validation_all_passed"),
        "comparison_5mm": [
            {
                "frequency_hz": r["frequency_hz"],
                "femm_r_ac_over_r_dc": r["femm_r_ac_over_r_dc"],
                "maxwell_r_ac_over_r_dc": r["maxwell_r_ac_over_r_dc"],
                "ratio_rel_diff": r["ratio_rel_diff"],
            }
            for r in b
            if r.get("available")
        ],
        "finite_width_2d_edge_effect_explanation_supported": verdict.get("finite_width_2d_edge_effect_explanation_supported"),
        "raw_all_deleted": res.get("raw_cleanup", {}).get("all_deleted"),
        "raw_total_bytes": res.get("raw_cleanup", {}).get("total_bytes"),
        "json": str(args.out),
    }
    print(json.dumps(summary, ensure_ascii=False))
    ok = res["status"] == "CROSSCHECK_COMPLETE" and bool(ev.get("femm_validation_all_passed"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
