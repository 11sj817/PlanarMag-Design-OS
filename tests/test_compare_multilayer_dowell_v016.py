"""Offline tests for the V0.1.6 Dowell 1-D layer-resolved vs FEMM 2-D four-layer
AC scan comparison (``scripts/compare_multilayer_dowell_v016.py``).

Default tests never run FEMM/AEDT and never write the repository's main data:
  * pure Dowell layer-model recomputation tests (FoilLayer/foil_layer_sequence_loss
    against closed-form dowell_foil_factor with equivalent m = 2 / m = 1, P_dc
    0.001724 W alignment, block inner>outer layer profile, interleaved uniform);
  * synthetic 6-case source fixtures in temporary directories: validation,
    independent recomputation, block-loss vs terminal-power distinction,
    synthetic perturbations (scale one case / change terminal skew only),
    aggregates, trends, observations, malformed/inconsistent source rejection,
    output-path safety, JSON size cap, CLI success/failure paths, markdown caveats;
  * read-only re-derivation of the delivered
    ``artifacts/validation/dowell_vs_femm_multilayer_v016.json`` / ``.md`` from the
    real V0.1.5 ``multilayer_scan_v015.json`` (skipped if artifacts are missing):
    pinned source SHA-256, whole-record recomputation consistency, numeric ranges,
    per-case/per-layer values from direct engine calls, trends/observations,
    no absolute host paths, source data untouched.
"""

from __future__ import annotations

import contextlib
import copy
import hashlib
import importlib.util
import io
import json
import math
import statistics
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.analytical.eddy import slab_ac_resistance_factor  # noqa: E402
from planarmag.core.constants import COPPER_RHO_20_OHM_M  # noqa: E402
from planarmag.solvers.dowell.engine import (  # noqa: E402
    FoilLayer,
    dowell_foil_factor,
    foil_layer_sequence_loss,
)

_MOD_NAME = "pmdos_compare_multilayer_dowell_v016"
_SPEC = importlib.util.spec_from_file_location(
    _MOD_NAME, ROOT / "scripts" / "compare_multilayer_dowell_v016.py"
)
assert _SPEC is not None and _SPEC.loader is not None
compare = importlib.util.module_from_spec(_SPEC)
sys.modules[_MOD_NAME] = compare
_SPEC.loader.exec_module(compare)

SCAN_JSON = ROOT / "artifacts" / "data_factory" / "femm_ac_probe" / "multilayer_scan_v015.json"
COMPARISON_JSON = ROOT / "artifacts" / "validation" / "dowell_vs_femm_multilayer_v016.json"
COMPARISON_MD = ROOT / "artifacts" / "validation" / "dowell_vs_femm_multilayer_v016.md"

RHO = COPPER_RHO_20_OHM_M  # 1.724e-8
MU_R = 1.0
W_MM = 10.0
T_MM = 0.5
GAP_MM = 0.2
DEPTH_M = 1.0
N_LAYERS = 4
I_PEAK = 0.5
I_RMS = I_PEAK / math.sqrt(2.0)
W_M = W_MM * 1e-3
T_M = T_MM * 1e-3
R_DC_LAYER = RHO * DEPTH_M / (W_M * T_M)
P_DC = N_LAYERS * I_RMS**2 * R_DC_LAYER
P_DC_LAYER = 0.5 * I_PEAK**2 * R_DC_LAYER

SIGN_PATTERNS = {"block": (1, 1, -1, -1), "interleaved": (1, -1, 1, -1)}
CASE_SPEC = {
    "block_t0p5mm_f100khz_fine": ("block", 100.0, "fine", "primary"),
    "interleaved_t0p5mm_f100khz_fine": ("interleaved", 100.0, "fine", "primary"),
    "block_t0p5mm_f100khz_coarse": ("block", 100.0, "coarse", "mesh_check"),
    "interleaved_t0p5mm_f100khz_coarse": ("interleaved", 100.0, "coarse", "mesh_check"),
    "block_t0p5mm_f400khz_fine": ("block", 400.0, "fine", "secondary_frequency"),
    "interleaved_t0p5mm_f400khz_fine": ("interleaved", 400.0, "fine", "secondary_frequency"),
}
# Synthetic FEMM multipliers relative to the Dowell per-layer F_R: (base, relative outer/inner split).
BASE_FACTORS = {
    "block_t0p5mm_f100khz_fine": (0.700, 0.010),
    "interleaved_t0p5mm_f100khz_fine": (0.800, 0.020),
    "block_t0p5mm_f100khz_coarse": (0.702, 0.010),
    "interleaved_t0p5mm_f100khz_coarse": (0.798, 0.020),
    "block_t0p5mm_f400khz_fine": (0.780, 0.010),
    "interleaved_t0p5mm_f400khz_fine": (0.840, 0.020),
}
FINITE_ORDER = {
    "block_t0p5mm_f100khz_fine": 0,
    "interleaved_t0p5mm_f100khz_fine": 1,
    "block_t0p5mm_f100khz_coarse": 2,
    "interleaved_t0p5mm_f100khz_coarse": 3,
    "block_t0p5mm_f400khz_fine": 4,
    "interleaved_t0p5mm_f400khz_fine": 5,
}


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    return _sha256_bytes(path.read_bytes())


def _engine_dowell(
    topology: str,
    frequency_hz: float,
    *,
    thickness_m: float = T_M,
    width_m: float = W_M,
    rho: float = RHO,
    mu_r: float = MU_R,
    i_peak: float = I_PEAK,
) -> tuple[dict, float]:
    """Direct engine call (independent from the script's helper)."""
    signs = SIGN_PATTERNS[topology]
    irms = i_peak / math.sqrt(2.0)
    layers = [FoilLayer(f"L{i + 1}", thickness_m, width_m, signs[i] * irms) for i in range(N_LAYERS)]
    res = foil_layer_sequence_loss(layers, frequency_hz, rho_ohm_m=rho, mu_r=mu_r)
    return res, irms


def _synthetic_constants() -> dict:
    return {
        "thickness_m": T_M,
        "width_m": W_M,
        "depth_m": DEPTH_M,
        "i_rms_a": I_RMS,
        "rho_ohm_m": RHO,
        "mu_r": MU_R,
        "sign_patterns": SIGN_PATTERNS,
        "r_dc_layer_ohm": R_DC_LAYER,
        "n_layers": N_LAYERS,
    }


def _make_case(case_id: str, *, factor_scale: float, terminal_skew: float) -> dict:
    topology, freq_khz, mesh_tag, role = CASE_SPEC[case_id]
    frequency_hz = freq_khz * 1e3
    signs = SIGN_PATTERNS[topology]
    res, irms = _engine_dowell(topology, frequency_hz)
    dow_f_r = [float(row["f_r"]) for row in res["layers"]]

    # Synthetic FEMM per-layer F_R = Dowell * factor, with outer (+) / inner (-) split.
    base, rel = BASE_FACTORS[case_id]
    base *= factor_scale
    factors = [base * (1.0 + rel * a) for a in (1.0, -1.0, -1.0, 1.0)]
    femm_f_r = [dow_f_r[i] * factors[i] for i in range(N_LAYERS)]
    p_block = [femm_f_r[i] * P_DC_LAYER for i in range(N_LAYERS)]
    p_block_total = sum(p_block)
    # Terminal power differs layer by layer (mutual-field power transfer) but sums to total loss.
    d = terminal_skew * (p_block_total / N_LAYERS)
    delta = [d, -d, -d, d]
    p_term = [p_block[i] + delta[i] for i in range(N_LAYERS)]

    y_centers = [-1.05, -0.35, 0.35, 1.05]
    layers = []
    for i in range(N_LAYERS):
        i_set = signs[i] * I_PEAK
        v_re = 2.0 * p_term[i] / i_set
        v_im = 0.01
        v_ph = complex(v_re, v_im)
        z = v_ph / i_set
        r_ac = p_block[i] / (0.5 * i_set**2)
        f_r = p_block[i] / (0.5 * i_set**2 * R_DC_LAYER)
        p_term_expected = 0.5 * (v_re * i_set)
        layers.append(
            {
                "layer_index": i + 1,
                "circuit_name": f"L{i + 1}",
                "y_center_mm": y_centers[i],
                "current_set_peak_a": i_set,
                "current_femm": {"re": i_set, "im": 0.0},
                "voltage_femm": {"re": v_re, "im": v_im},
                "flux_linkage": {"re": 0.0, "im": 0.0},
                "z_terminal_ohm": {
                    "re": z.real,
                    "im": z.imag,
                    "magnitude": abs(z),
                    "phase_deg": math.degrees(math.atan2(z.imag, z.real)),
                },
                "terminal_real_power_w": p_term_expected,
                "terminal_reactive_power_var": 0.5 * (v_im * i_set),
                "block_resistive_loss_w": p_block[i],
                "block_total_loss_w": p_block[i],
                "block_copper_area_m2": W_M * T_M,
                "block_current": {"re": i_set, "im": 0.0},
                "r_dc_layer_ohm": R_DC_LAYER,
                "r_ac_from_loss_ohm": r_ac,
                "f_r_from_loss": f_r,
                "x_terminal_ohm": z.imag,
            }
        )

    p_term_total = sum(lay["terminal_real_power_w"] for lay in layers)
    f_r_total = p_block_total / P_DC
    r_ac_total = sum(lay["r_ac_from_loss_ohm"] for lay in layers)
    r_dc_total = N_LAYERS * R_DC_LAYER
    power_identity = abs(p_block_total - p_term_total) / max(abs(p_block_total), abs(p_term_total))
    per_layer_terminal_rel = [
        abs(lay["terminal_real_power_w"] - lay["block_resistive_loss_w"]) / lay["block_resistive_loss_w"]
        for lay in layers
    ]

    stored_dowell = {
        "method": "planarmag.solvers.dowell.engine.foil_layer_sequence_loss (1-D layer-resolved Dowell foil diffusion)",
        "current_rms_per_layer_a": irms,
        "r_dc_layer_ohm": R_DC_LAYER,
        "r_dc_total_series_equiv_ohm": r_dc_total,
        "total_p_dc_w": float(res["total_p_dc_w_per_m"]) * DEPTH_M,
        "total_p_ac_w": float(res["total_p_ac_w_per_m"]) * DEPTH_M,
        "f_r_total": float(res["f_r_total"]),
        "r_ac_total_series_equiv_ohm": float(res["f_r_total"]) * r_dc_total,
        "per_layer_f_r": dow_f_r,
        "per_layer_p_ac_w": [float(row["p_ac_w_per_m"]) * DEPTH_M for row in res["layers"]],
        "per_layer_h_bottom_a_per_m": [float(row["h_bottom_a_per_m"]) for row in res["layers"]],
        "per_layer_h_top_a_per_m": [float(row["h_top_a_per_m"]) for row in res["layers"]],
        "r_ac_over_femm_r_ac_total": float(res["f_r_total"]) / f_r_total,
    }

    nodes, elements = (76344, 152289) if mesh_tag == "fine" else (33252, 66104)
    case = {
        "case_id": case_id,
        "topology": topology,
        "role": role,
        "required": True,
        "thickness_mm": T_MM,
        "frequency_khz": freq_khz,
        "frequency_hz": frequency_hz,
        "mesh_tag": mesh_tag,
        "mesh_copper_mm": 0.02 if mesh_tag == "fine" else 0.035,
        "mesh_air_mm": 0.25,
        "depth_m": DEPTH_M,
        "solved": True,
        "femm_problem_info": [0, frequency_hz, 1, 0.001],
        "mesh": {"nodes": nodes, "elements": elements},
        "skin_depth_m": T_M / float(compare.penetration_ratio(T_M, frequency_hz, RHO, MU_R)),
        "penetration_ratio_delta": float(compare.penetration_ratio(T_M, frequency_hz, RHO, MU_R)),
        "layer_centers_mm": y_centers,
        "current_distribution_set_peak_a": [signs[i] * I_PEAK for i in range(N_LAYERS)],
        "r_dc_layer_ohm": R_DC_LAYER,
        "layers": layers,
        "totals": {
            "p_dc_w": P_DC,
            "p_total_block_loss_w": p_block_total,
            "p_total_terminal_w": p_term_total,
            "q_total_terminal_var": sum(lay["terminal_reactive_power_var"] for lay in layers),
            "r_dc_layer_ohm": R_DC_LAYER,
            "r_dc_total_series_equiv_ohm": r_dc_total,
            "r_ac_total_series_equiv_ohm": r_ac_total,
            "f_r_total": f_r_total,
            "sum_current_a": {"re": 0.0, "im": 0.0},
            "sum_block_current_a": {"re": 0.0, "im": 0.0},
            "current_rms_set_a": [irms] * N_LAYERS,
        },
        "dowell_1d": stored_dowell,
        "checks": {
            "finite": True,
            "current_ok": True,
            "net_ampturn_ok": True,
            "block_current_ok": True,
            "net_block_current_ok": True,
            "power_identity_total_ok": True,
            "per_layer_nonnegative_ok": True,
            "f_r_ge_one_ok": True,
            "kcl_limit": 1e-5,
            "block_kcl_limit": 1e-5,
            "power_limit": 1e-5,
            "fr_ge_one_tol": 1e-6,
            "passed": True,
            "current_residual_rel": 0.0,
            "net_ampturn_residual_rel": 0.0,
            "block_current_residual_rel": 1e-12,
            "net_block_current_residual_rel": 1e-12,
            "power_identity_total_rel": power_identity,
            "block_resistive_loss_total_w": p_block_total,
            "expected_power_from_circuits_w": p_term_total,
            "max_per_layer_terminal_vs_loss_rel": max(per_layer_terminal_rel),
            "per_layer_terminal_vs_loss_rel": per_layer_terminal_rel,
            "terminal_vs_loss_note": "diagnostic only: sum over circuits equals total block loss",
        },
        "raw_files": [],
        "timings_s": {"total": 0.0},
        "error": None,
    }
    return case


def _build_summary(scan: dict) -> dict:
    by_id = {c["case_id"]: c for c in scan["cases"]}

    def _fine_entry(case_id: str) -> dict:
        case = by_id[case_id]
        totals = case["totals"]
        return {
            "case_id": case_id,
            "r_ac_total_ohm": totals["r_ac_total_series_equiv_ohm"],
            "r_dc_total_ohm": totals["r_dc_total_series_equiv_ohm"],
            "f_r_total": totals["f_r_total"],
            "p_total_w": totals["p_total_block_loss_w"],
            "p_dc_w": totals["p_dc_w"],
            "per_layer_f_r": [lay["f_r_from_loss"] for lay in case["layers"]],
            "per_layer_p_block_w": [lay["block_resistive_loss_w"] for lay in case["layers"]],
            "per_layer_z_terminal_ohm": [
                {"re": lay["z_terminal_ohm"]["re"], "im": lay["z_terminal_ohm"]["im"]} for lay in case["layers"]
            ],
            "dowell_f_r_total": case["dowell_1d"]["f_r_total"],
        }

    pairs = []
    for topology in ("block", "interleaved"):
        fine = by_id[f"{topology}_t0p5mm_f100khz_fine"]
        coarse = by_id[f"{topology}_t0p5mm_f100khz_coarse"]
        r_fine = fine["totals"]["r_ac_total_series_equiv_ohm"]
        r_coarse = coarse["totals"]["r_ac_total_series_equiv_ohm"]
        rel_total = (r_coarse - r_fine) / r_fine
        per_layer = [
            (cl["r_ac_from_loss_ohm"] - fl["r_ac_from_loss_ohm"]) / fl["r_ac_from_loss_ohm"]
            for fl, cl in zip(fine["layers"], coarse["layers"])
        ]
        tolerance = 0.03
        pairs.append(
            {
                "topology": topology,
                "frequency_khz": 100.0,
                "fine_case_id": fine["case_id"],
                "coarse_case_id": coarse["case_id"],
                "fine_mesh_copper_mm": 0.02,
                "coarse_mesh_copper_mm": 0.035,
                "fine_nodes": fine["mesh"]["nodes"],
                "fine_elements": fine["mesh"]["elements"],
                "coarse_nodes": coarse["mesh"]["nodes"],
                "coarse_elements": coarse["mesh"]["elements"],
                "f_r_total_fine": fine["totals"]["f_r_total"],
                "f_r_total_coarse": coarse["totals"]["f_r_total"],
                "r_ac_total_fine_ohm": r_fine,
                "r_ac_total_coarse_ohm": r_coarse,
                "rel_diff_r_ac_total_coarse_vs_fine": rel_total,
                "max_abs_rel_diff_per_layer_r_ac": max(abs(v) for v in per_layer),
                "per_layer_rel_diff": per_layer,
                "tolerance": tolerance,
                "within_limit": abs(rel_total) <= tolerance,
                "available": True,
            }
        )
    return {
        "cases_recorded": len(scan["cases"]),
        "cases_solved": sum(1 for c in scan["cases"] if c["solved"] is True),
        "cases_passed_checks": sum(1 for c in scan["cases"] if c["checks"]["passed"] is True),
        "femm_by_frequency_khz": {
            "100": {"block": _fine_entry("block_t0p5mm_f100khz_fine"), "interleaved": _fine_entry("interleaved_t0p5mm_f100khz_fine")},
            "400": {"block": _fine_entry("block_t0p5mm_f400khz_fine"), "interleaved": _fine_entry("interleaved_t0p5mm_f400khz_fine")},
        },
        "mesh_check": {
            "frequency_khz": 100.0,
            "tolerance": 0.03,
            "available": True,
            "all_within_limit": all(p["within_limit"] for p in pairs),
            "pairs": pairs,
        },
    }


def _build_metadata_reference(scan: dict) -> dict:
    by_id = {c["case_id"]: c for c in scan["cases"]}
    out = {}
    for key, case_id in (
        ("block@100khz", "block_t0p5mm_f100khz_fine"),
        ("interleaved@100khz", "interleaved_t0p5mm_f100khz_fine"),
        ("block@400khz", "block_t0p5mm_f400khz_fine"),
        ("interleaved@400khz", "interleaved_t0p5mm_f400khz_fine"),
    ):
        case = by_id[case_id]
        topology = case["topology"]
        res, irms = _engine_dowell(topology, case["frequency_hz"])
        signs = SIGN_PATTERNS[topology]
        stored = case["dowell_1d"]
        out[key] = {
            "method": "planarmag.solvers.dowell.engine.foil_layer_sequence_loss (1-D layer-resolved Dowell foil diffusion)",
            "topology": topology,
            "frequency_hz": case["frequency_hz"],
            "thickness_mm": T_MM,
            "width_mm": W_MM,
            "current_peak_per_layer_a": I_PEAK,
            "current_rms_per_layer_a": irms,
            "current_signs_bottom_to_top": list(signs),
            "total_p_dc_w": stored["total_p_dc_w"],
            "total_p_ac_w": stored["total_p_ac_w"],
            "f_r_total": stored["f_r_total"],
            "r_ac_total_series_equiv_ohm": stored["r_ac_total_series_equiv_ohm"],
            "layers": [
                {
                    "layer_id": f"L{i + 1}",
                    "i_rms_a": float(res["layers"][i]["i_rms_a"]),
                    "h_bottom_a_per_m": float(res["layers"][i]["h_bottom_a_per_m"]),
                    "h_top_a_per_m": float(res["layers"][i]["h_top_a_per_m"]),
                    "p_dc_w_per_m": float(res["layers"][i]["p_dc_w_per_m"]),
                    "p_ac_w_per_m": float(res["layers"][i]["p_ac_w_per_m"]),
                    "f_r": float(res["layers"][i]["f_r"]),
                }
                for i in range(N_LAYERS)
            ],
        }
    return out


def _synthetic_scan(
    *,
    with_summary: bool = True,
    with_metadata_reference: bool = True,
    factor_scale: dict[str, float] | None = None,
    terminal_skew: float = 0.3,
) -> dict:
    """6-case synthetic source scan mirroring the V0.1.5 schema (not real solver data)."""
    factor_scale = factor_scale or {}
    cases = [
        _make_case(
            case_id,
            factor_scale=factor_scale.get(case_id, 1.0),
            terminal_skew=terminal_skew,
        )
        for case_id in sorted(CASE_SPEC, key=lambda cid: FINITE_ORDER[cid])
    ]
    scan: dict = {
        "schema_version": "1.0",
        "scan_id": "femm_ac_multilayer_scan_v015",
        "kind": "synthetic_test_fixture",
        "status": "VERIFIED_LIVE_AC",
        "metadata": {
            "model": {
                "settings": {
                    "width_mm": W_MM,
                    "thickness_mm": T_MM,
                    "layer_gap_mm": GAP_MM,
                    "n_layers": N_LAYERS,
                    "depth_m": DEPTH_M,
                    "current_per_layer_peak_a": I_PEAK,
                    "rho_ohm_m": RHO,
                    "temperature_c": 20.0,
                    "mu_r": MU_R,
                    "mesh_copper_mm": 0.02,
                    "mesh_copper_coarse_mm": 0.035,
                    "mesh_air_mm": 0.25,
                },
                "material": {
                    "copper": {
                        "rho_ohm_m": RHO,
                        "sigma_s_per_m": 1.0 / RHO,
                        "mu_r": MU_R,
                        "temperature_c": 20.0,
                    }
                },
                "circuits": {
                    "names_bottom_to_top": ["L1", "L2", "L3", "L4"],
                    "sign_patterns_bottom_to_top": {
                        "block": list(SIGN_PATTERNS["block"]),
                        "interleaved": list(SIGN_PATTERNS["interleaved"]),
                    },
                    "r_dc_layer_ohm": R_DC_LAYER,
                    "r_dc_total_series_equiv_ohm": N_LAYERS * R_DC_LAYER,
                    "p_dc_total_w": P_DC,
                },
            },
            "comparison_definitions": {"f_r_total": "synthetic fixture"},
        },
        "cases": cases,
        "errors": [],
    }
    if with_summary:
        scan["summary"] = _build_summary(scan)
    if with_metadata_reference:
        scan["metadata"]["dowell_1d_reference"] = _build_metadata_reference(scan)
    return scan


def _recursive_close(test: unittest.TestCase, a, b, path: str = "root") -> None:
    if isinstance(a, float) and isinstance(b, float):
        test.assertTrue(
            math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-12),
            f"{path}: {a!r} != {b!r}",
        )
    elif isinstance(a, dict) and isinstance(b, dict):
        test.assertEqual(set(a), set(b), f"{path}: key mismatch")
        for key in a:
            _recursive_close(test, a[key], b[key], f"{path}.{key}")
    elif isinstance(a, list) and isinstance(b, list):
        test.assertEqual(len(a), len(b), f"{path}: length mismatch")
        for i, (x, y) in enumerate(zip(a, b)):
            _recursive_close(test, x, y, f"{path}[{i}]")
    else:
        test.assertEqual(a, b, path)


class TestLayerModelRecomputation(unittest.TestCase):
    def test_equivalent_classical_m_layers(self):
        self.assertEqual(compare.equivalent_classical_m_layers([1, 1, -1, -1]), 2)
        self.assertEqual(compare.equivalent_classical_m_layers([1, -1, 1, -1]), 1)
        self.assertEqual(compare.equivalent_classical_m_layers([1, 1, 1, -1, -1, -1]), 3)
        self.assertEqual(compare.equivalent_classical_m_layers([-1, 1]), 1)
        for bad in ([], [1, 1, 1, -1], [1, 0, -1], [1, 2, -3]):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    compare.equivalent_classical_m_layers(bad)

    def test_layer_reference_matches_closed_form_and_pdc_alignment(self):
        consts = _synthetic_constants()
        self.assertAlmostEqual(P_DC, 0.001724, places=15)
        self.assertAlmostEqual(R_DC_LAYER, 0.003448, places=12)
        self.assertAlmostEqual(I_RMS, 0.35355339059327373, places=14)
        for topology in ("block", "interleaved"):
            m_eff = 2 if topology == "block" else 1
            for freq_khz in (100.0, 400.0):
                with self.subTest(topology=topology, freq_khz=freq_khz):
                    out = compare.dowell_layer_reference(consts, topology, freq_khz * 1e3)
                    classical = dowell_foil_factor(T_M, freq_khz * 1e3, m_layers=m_eff, rho_ohm_m=RHO, mu_r=MU_R)
                    self.assertEqual(out["equivalent_classical_m_layers"], m_eff)
                    self.assertAlmostEqual(out["f_r_classical_closed_form"], classical, places=12)
                    self.assertAlmostEqual(out["f_r_total"], classical, places=9)
                    self.assertLess(abs(out["classical_rel_diff"]), 1e-10)
                    self.assertAlmostEqual(out["total_p_dc_w"], P_DC, places=15)
                    self.assertAlmostEqual(out["total_p_ac_w"], out["f_r_total"] * P_DC, places=12)
                    self.assertEqual(len(out["per_layer"]), 4)
                    self.assertAlmostEqual(sum(l["p_ac_w"] for l in out["per_layer"]), out["total_p_ac_w"], places=15)
                    self.assertAlmostEqual(sum(l["loss_share"] for l in out["per_layer"]), 1.0, places=14)
                    self.assertAlmostEqual(
                        sum(l["r_ac_ohm"] for l in out["per_layer"]), out["r_ac_total_series_equiv_ohm"], places=14
                    )
                    for i, lay in enumerate(out["per_layer"]):
                        self.assertEqual(lay["layer_id"], f"L{i + 1}")
                        self.assertGreaterEqual(lay["f_r"], 1.0)
                        self.assertAlmostEqual(lay["p_dc_w"], P_DC_LAYER, places=15)
                        self.assertAlmostEqual(lay["f_r"], lay["p_ac_w"] / lay["p_dc_w"], places=12)
                        self.assertAlmostEqual(
                            lay["i_rms_a"], SIGN_PATTERNS[topology][i] * I_RMS, places=14
                        )
                        self.assertAlmostEqual(
                            lay["h_top_a_per_m"] - lay["h_bottom_a_per_m"],
                            SIGN_PATTERNS[topology][i] * I_RMS / W_M,
                            places=9,
                        )
                    f_r_layers = [l["f_r"] for l in out["per_layer"]]
                    if topology == "block":
                        # Inner layers see the doubled MMF; outer layers see one-sided m=1 field.
                        self.assertGreater(f_r_layers[1], f_r_layers[0])
                        self.assertGreater(f_r_layers[2], f_r_layers[3])
                        self.assertAlmostEqual(f_r_layers[0], f_r_layers[3], places=12)
                        self.assertAlmostEqual(f_r_layers[1], f_r_layers[2], places=12)
                        self.assertAlmostEqual(
                            f_r_layers[0],
                            slab_ac_resistance_factor(T_M, freq_khz * 1e3, RHO, MU_R),
                            places=9,
                        )
                        # Naive m = 4 unidirectional value is much larger and must not be used.
                        m4 = dowell_foil_factor(T_M, freq_khz * 1e3, 4, RHO, MU_R)
                        self.assertGreater(m4, 3.0 * out["f_r_total"])
                    else:
                        self.assertAlmostEqual(f_r_layers[0], f_r_layers[1], places=12)
                        self.assertAlmostEqual(f_r_layers[1], f_r_layers[2], places=12)
                        self.assertAlmostEqual(f_r_layers[2], f_r_layers[3], places=12)
                        self.assertAlmostEqual(
                            f_r_layers[0],
                            slab_ac_resistance_factor(T_M, freq_khz * 1e3, RHO, MU_R),
                            places=9,
                        )
                        self.assertAlmostEqual(out["f_r_total"], f_r_layers[0], places=12)

    def test_layer_reference_rejects_unknown_topology(self):
        with self.assertRaises(ValueError):
            compare.dowell_layer_reference(_synthetic_constants(), "staggered", 100e3)


class TestSyntheticComparisonAndIO(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base_scan = _synthetic_scan()
        cls.base = compare.build_comparison(
            copy.deepcopy(cls.base_scan),
            expected_source_sha256=None,
            generated_utc="2026-01-01T00:00:00+00:00",
        )

    def test_build_comparison_structure_and_per_case_recomputation(self):
        result = self.base
        self.assertEqual(result["comparison_id"], compare.COMPARISON_ID)
        self.assertEqual(result["schema_version"], "1.0")
        self.assertEqual(result["status"], "COMPLETED")
        self.assertEqual(result["hardware_status"], "NOT_RELEASED")
        self.assertEqual(result["provenance"]["source_scan_json"], "<in-memory>")
        self.assertIsNone(result["provenance"]["source_scan_sha256"])
        self.assertIsNone(result["provenance"]["source_scan_sha256_expected"])
        self.assertFalse(result["provenance"]["source_sha_pin_enforced"])
        self.assertIsNone(result["provenance"]["source_scan_sha256_match"])
        self.assertEqual(len(result["cases"]), 6)
        self.assertEqual([c["case_id"] for c in result["cases"]], list(CASE_SPEC))
        val = result["source_validation"]
        self.assertEqual(val["cases_in_source"], 6)
        self.assertEqual(val["cases_validated"], 6)
        self.assertTrue(val["all_solved"] and val["all_checks_passed"] and val["all_error_null"])
        self.assertTrue(val["summary_checked"])
        self.assertEqual(val["summary_fine_entries_checked"], 4)
        self.assertEqual(val["summary_mesh_check_pairs_checked"], 2)
        self.assertTrue(val["metadata_dowell_reference_checked"])
        self.assertEqual(val["metadata_dowell_reference_entries_checked"], 4)
        self.assertLess(val["max_abs_closed_form_rel_diff_layer_model_vs_classical_equivalent_m"], 1e-10)
        self.assertLess(val["max_rel_diff_stored_dowell_f_r_total"], 1e-12)
        self.assertLess(val["max_rel_diff_recomputed_vs_stored_femm_f_r_total"], 1e-12)

        for rec in result["cases"]:
            src = next(c for c in self.base_scan["cases"] if c["case_id"] == rec["case_id"])
            topology, freq_khz, mesh_tag, role = CASE_SPEC[rec["case_id"]]
            self.assertEqual(rec["topology"], topology)
            self.assertEqual(rec["mesh_tag"], mesh_tag)
            self.assertEqual(rec["role"], role)
            self.assertEqual(rec["frequency_khz"], freq_khz)
            # Independent Dowell engine call.
            eng, _ = _engine_dowell(topology, rec["frequency_hz"])
            self.assertAlmostEqual(rec["dowell"]["f_r_total"], eng["f_r_total"], places=11)
            self.assertAlmostEqual(rec["dowell"]["total_p_ac_w"], eng["total_p_ac_w_per_m"] * DEPTH_M, places=12)
            self.assertAlmostEqual(rec["dowell"]["total_p_dc_w"], P_DC, places=15)
            for i, lay in enumerate(rec["dowell"]["per_layer"]):
                self.assertAlmostEqual(lay["f_r"], eng["layers"][i]["f_r"], places=11)
                self.assertAlmostEqual(lay["p_ac_w"], eng["layers"][i]["p_ac_w_per_m"] * DEPTH_M, places=12)
                self.assertAlmostEqual(lay["h_top_a_per_m"], eng["layers"][i]["h_top_a_per_m"], places=9)
            self.assertEqual(rec["dowell"]["equivalent_classical_m_layers"], 2 if topology == "block" else 1)

            # FEMM recomputed from source block loss (never from terminal power).
            femm_frs = []
            for i, lay in enumerate(rec["femm"]["per_layer"]):
                src_lay = src["layers"][i]
                expected_fr = src_lay["block_resistive_loss_w"] / (0.5 * src_lay["current_set_peak_a"] ** 2 * R_DC_LAYER)
                femm_frs.append(expected_fr)
                self.assertAlmostEqual(lay["f_r"], expected_fr, places=12)
                self.assertAlmostEqual(lay["p_block_loss_w"], src_lay["block_resistive_loss_w"], places=15)
                self.assertAlmostEqual(lay["p_terminal_real_w"], src_lay["terminal_real_power_w"], places=15)
                self.assertAlmostEqual(
                    lay["terminal_over_block_loss"],
                    src_lay["terminal_real_power_w"] / src_lay["block_resistive_loss_w"],
                    places=12,
                )
                terminal_fr = src_lay["terminal_real_power_w"] / (0.5 * src_lay["current_set_peak_a"] ** 2 * R_DC_LAYER)
                self.assertNotAlmostEqual(lay["f_r"], terminal_fr, places=3)
            self.assertAlmostEqual(rec["femm"]["f_r_total"], sum(femm_frs) / N_LAYERS, places=11)
            self.assertAlmostEqual(rec["femm"]["f_r_total"], rec["femm"]["p_ac_total_block_loss_w"] / P_DC, places=12)
            self.assertAlmostEqual(
                rec["femm"]["terminal_vs_block_rel_diff"],
                (rec["femm"]["p_ac_total_terminal_w"] - rec["femm"]["p_ac_total_block_loss_w"])
                / rec["femm"]["p_ac_total_block_loss_w"],
                places=11,
            )
            self.assertAlmostEqual(sum(l["loss_share"] for l in rec["femm"]["per_layer"]), 1.0, places=14)
            self.assertAlmostEqual(sum(l["loss_share"] for l in rec["dowell"]["per_layer"]), 1.0, places=14)
            comp = rec["comparison"]
            self.assertAlmostEqual(
                comp["total_signed_rel_err"],
                (rec["femm"]["f_r_total"] - rec["dowell"]["f_r_total"]) / rec["dowell"]["f_r_total"],
                places=12,
            )
            self.assertAlmostEqual(comp["total_abs_rel_err"], abs(comp["total_signed_rel_err"]), places=15)
            self.assertAlmostEqual(comp["dowell_over_femm_f_r_ratio"], 1.0 / (1.0 + comp["total_signed_rel_err"]), places=12)
            for i in range(N_LAYERS):
                signed = (femm_frs[i] - rec["dowell"]["per_layer"][i]["f_r"]) / rec["dowell"]["per_layer"][i]["f_r"]
                self.assertAlmostEqual(comp["per_layer_signed_rel_err"][i], signed, places=12)
                self.assertAlmostEqual(comp["per_layer_abs_rel_err"][i], abs(signed), places=15)
            self.assertLess(comp["total_signed_rel_err"], 0.0)
            self.assertLess(comp["max_abs_per_layer_rel_err"], 0.4)
            self.assertGreater(comp["max_abs_per_layer_rel_err"], 0.15)

    def test_source_sha_pin_enforced(self):
        scan = copy.deepcopy(self.base_scan)
        with self.assertRaises(compare.SourceIntegrityError):
            compare.build_comparison(scan, source_sha256="0" * 64, expected_source_sha256="1" * 64)
        with self.assertRaises(compare.SourceIntegrityError):
            compare.build_comparison(scan, source_sha256=None, expected_source_sha256=compare.EXPECTED_SOURCE_SHA256)
        ok = compare.build_comparison(
            scan,
            source_sha256=compare.EXPECTED_SOURCE_SHA256,
            expected_source_sha256=compare.EXPECTED_SOURCE_SHA256,
            generated_utc="2026-01-01T00:00:00+00:00",
        )
        self.assertTrue(ok["provenance"]["source_sha_pin_enforced"])
        self.assertTrue(ok["provenance"]["source_scan_sha256_match"])
        self.assertTrue(ok["source_validation"]["source_sha256_matches_pin"])

    def test_optional_summary_and_metadata_reference_can_be_absent(self):
        scan = _synthetic_scan(with_summary=False, with_metadata_reference=False)
        result = compare.build_comparison(scan, expected_source_sha256=None)
        val = result["source_validation"]
        self.assertFalse(val["summary_checked"])
        self.assertEqual(val["summary_fine_entries_checked"], 0)
        self.assertEqual(val["summary_mesh_check_pairs_checked"], 0)
        self.assertFalse(val["metadata_dowell_reference_checked"])
        self.assertEqual(val["metadata_dowell_reference_entries_checked"], 0)
        self.assertEqual(len(result["cases"]), 6)

    def test_terminal_power_is_diagnostic_only(self):
        """Changing per-layer terminal power (same sum) must not change F_R/comparison."""
        alt_scan = _synthetic_scan(terminal_skew=0.55)
        alt = compare.build_comparison(
            alt_scan, expected_source_sha256=None, generated_utc="2026-01-01T00:00:00+00:00"
        )
        for a, b in zip(self.base["cases"], alt["cases"]):
            self.assertEqual(a["case_id"], b["case_id"])
            self.assertEqual(a["comparison"], b["comparison"])
            self.assertAlmostEqual(a["femm"]["f_r_total"], b["femm"]["f_r_total"], places=15)
            for la, lb in zip(a["femm"]["per_layer"], b["femm"]["per_layer"]):
                self.assertEqual(la["f_r"], lb["f_r"])
                self.assertEqual(la["p_block_loss_w"], lb["p_block_loss_w"])
                self.assertEqual(la["loss_share"], lb["loss_share"])
                # Per-layer terminal power changes while the sum (total loss identity) stays equal.
                self.assertNotAlmostEqual(la["p_terminal_real_w"], lb["p_terminal_real_w"], places=6)
                self.assertNotAlmostEqual(la["terminal_over_block_loss"], lb["terminal_over_block_loss"], places=3)
            self.assertAlmostEqual(
                a["femm"]["p_ac_total_terminal_w"], b["femm"]["p_ac_total_terminal_w"], places=12
            )
        # But terminal power really differs layer by layer in the baseline synthetic fixture.
        rec = self.base["cases"][0]
        ratios = [lay["terminal_over_block_loss"] for lay in rec["femm"]["per_layer"]]
        self.assertNotAlmostEqual(ratios[0], ratios[1], places=2)

    def test_synthetic_perturbation_scales_error_as_expected(self):
        scale = {"block_t0p5mm_f100khz_fine": 0.9}
        perturbed = compare.build_comparison(
            _synthetic_scan(factor_scale=scale),
            expected_source_sha256=None,
            generated_utc="2026-01-01T00:00:00+00:00",
        )
        base_rec = self.base["cases"][0]
        pert_rec = perturbed["cases"][0]
        self.assertAlmostEqual(pert_rec["femm"]["f_r_total"], 0.9 * base_rec["femm"]["f_r_total"], places=12)
        self.assertEqual(pert_rec["dowell"]["f_r_total"], base_rec["dowell"]["f_r_total"])
        f_dow = base_rec["dowell"]["f_r_total"]
        expected_signed = (0.9 * base_rec["femm"]["f_r_total"] - f_dow) / f_dow
        self.assertAlmostEqual(pert_rec["comparison"]["total_signed_rel_err"], expected_signed, places=12)
        self.assertLess(pert_rec["comparison"]["total_signed_rel_err"], base_rec["comparison"]["total_signed_rel_err"])
        self.assertAlmostEqual(
            base_rec["comparison"]["total_signed_rel_err"],
            (base_rec["femm"]["f_r_total"] - f_dow) / f_dow,
            places=12,
        )
        # Other cases are unchanged.
        for a, b in zip(self.base["cases"][1:], perturbed["cases"][1:]):
            self.assertEqual(a["comparison"], b["comparison"])
        # Overall aggregate moves in the expected direction.
        self.assertLess(
            perturbed["aggregates"]["overall"]["total_vs_dowell"]["mean_signed_rel_err"],
            self.base["aggregates"]["overall"]["total_vs_dowell"]["mean_signed_rel_err"],
        )
        # Dowell stored values remain self-consistent; independent recomputation still matches.
        self.assertEqual(perturbed["source_validation"]["max_rel_diff_stored_dowell_f_r_total"], 0.0)

    def test_aggregates_trends_observations_and_markdown(self):
        result = self.base
        agg = result["aggregates"]
        overall = agg["overall"]
        self.assertEqual(overall["n_cases"], 6)
        self.assertEqual(overall["n_layers"], 24)
        self.assertEqual(overall["femm_below_dowell_total_count"], 6)
        self.assertEqual(overall["per_layer_vs_dowell"]["negative_count"], 24)
        self.assertAlmostEqual(overall["p_dc_w"], 0.001724, places=15)
        self.assertEqual(set(agg["by_frequency_khz"]), {"100", "400"})
        self.assertEqual([g["n_cases"] for g in agg["by_frequency_khz"].values()], [4, 2])
        self.assertEqual([g["n_cases"] for g in agg["by_frequency_khz_fine"].values()], [2, 2])
        self.assertEqual(set(agg["by_topology"]), {"block", "interleaved"})
        self.assertEqual([g["n_cases"] for g in agg["by_topology"].values()], [3, 3])
        self.assertEqual(set(agg["by_mesh_tag"]), {"fine", "coarse"})
        self.assertEqual(agg["by_mesh_tag"]["fine"]["n_cases"], 4)
        self.assertEqual(agg["by_mesh_tag"]["coarse"]["n_cases"], 2)
        self.assertEqual(agg["by_layer_position"]["outer_L1_L4"]["n_layers"], 12)
        self.assertEqual(agg["by_layer_position"]["inner_L2_L3"]["n_layers"], 12)
        self.assertEqual(set(agg["by_layer_index"]), {"L1", "L2", "L3", "L4"})
        for g in agg["by_layer_index"].values():
            self.assertEqual(g["n_layers"], 6)
        self.assertEqual(
            set(agg["by_frequency_topology_fine"]), {"100_block", "100_interleaved", "400_block", "400_interleaved"}
        )

        ordering = agg["topology_ordering"]
        self.assertEqual(set(ordering), {"100_fine", "400_fine", "100_coarse"})
        for ent in ordering.values():
            self.assertTrue(ent["both_models_interleaved_lower"])
            self.assertTrue(ent["agrees"])
            self.assertLess(ent["femm_interleaved_over_block_ratio"], 1.0)
            self.assertLess(ent["dowell_interleaved_over_block_ratio"], 1.0)
            self.assertAlmostEqual(ent["femm_interleaved_reduction_pct"], 100.0 * (1.0 - ent["femm_interleaved_over_block_ratio"]), places=12)
            self.assertAlmostEqual(
                ent["reduction_pct_femm_minus_dowell"],
                ent["femm_interleaved_reduction_pct"] - ent["dowell_interleaved_reduction_pct"],
                places=12,
            )
            self.assertLess(ent["reduction_pct_femm_minus_dowell"], 0.0)  # FEMM benefit smaller than Dowell

        mn = agg["mesh_noise"]
        self.assertEqual(set(mn), {"block_100khz", "interleaved_100khz"})
        for ent in mn.values():
            self.assertTrue(ent["within_3pct_two_mesh_noise_tolerance"])
            self.assertLess(abs(ent["f_r_total_rel_change_coarse_vs_fine"]), 0.01)
            self.assertEqual(len(ent["per_layer_f_r_rel_change_coarse_vs_fine"]), 4)
            self.assertLess(ent["mesh_noise_over_femm_dowell_gap"], 0.05)

        trends = result["trends"]
        fm = trends["frequency_monotonic"]
        self.assertEqual(fm["pairs_checked"], 2)
        self.assertEqual(fm["pairs_consistent_up"], 2)
        self.assertTrue(fm["block"]["both_increase"] and fm["interleaved"]["both_increase"])
        errf = trends["error_vs_frequency"]
        self.assertEqual(errf["pairs_checked"], 2)
        self.assertEqual(errf["abs_err_decreases_pairs"], 2)
        lp = trends["layer_profile"]
        self.assertEqual(lp["block_inner_gt_outer_counts"], {"femm": 3, "dowell": 3, "n": 3})
        self.assertEqual(lp["interleaved_counts"], {"dowell_uniform": 3, "femm_outer_gt_inner": 3, "n": 3})
        self.assertTrue(trends["layer_order_symmetry"]["dowell_mirror_rel_diff_all_zero"])
        cs = trends["consistency_summary"]
        self.assertEqual(cs["topology_ordering_fine_frequencies_agrees"], 2)
        self.assertTrue(cs["topology_ordering_coarse_100khz_agrees"])
        self.assertEqual(cs["frequency_monotonic_pairs_agrees"], 2)
        self.assertEqual(cs["femm_below_dowell_total_cases"], 6)
        self.assertEqual(cs["total_cases"], 6)

        obs = result["observations"]
        obs_ids = [o["id"] for o in obs]
        self.assertEqual(len(obs_ids), len(set(obs_ids)))
        for expected_id in (
            "femm_below_dowell_total_all_cases",
            "per_layer_deviations",
            "topology_ordering_and_reduction",
            "frequency_trend",
            "error_magnitude_vs_frequency_descriptive",
            "layer_distribution_shape",
            "terminal_power_is_not_layer_joule_loss",
            "mesh_noise_small_vs_model_gap",
            "empirical_only_not_design_rule",
        ):
            self.assertIn(expected_id, obs_ids)
        for ob in obs:
            self.assertNotIn("nan", ob["text"].lower())

        considered = result["considered_not_applied"]
        self.assertEqual(len(considered), 4)
        self.assertTrue(all(item["applied"] is False for item in considered))
        joined_considered = " ".join(item["model"] + " " + item["reason"] for item in considered)
        self.assertIn("Oblique", joined_considered)
        self.assertIn("m = 4", joined_considered)
        self.assertIn("terminal real power", joined_considered.lower())
        self.assertGreaterEqual(len(result["limitations"]), 6)
        joined_lim = " ".join(result["limitations"]).lower()
        self.assertIn("infinite-width", joined_lim)
        self.assertIn("not_released", joined_lim)
        self.assertIn("not transformer design rules", joined_lim)
        self.assertIn("block_resistive_loss_w", joined_lim)

        json_text = json.dumps(compare.to_jsonable(result), ensure_ascii=False, allow_nan=False)
        self.assertEqual(json.loads(json_text), compare.to_jsonable(result))

        md = compare.build_markdown(result)
        self.assertIn("# V0.1.6 Dowell 1-D 层解析 vs FEMM 2-D 四层箔 AC 扫描对照", md)
        self.assertIn("`COMPLETED`", md)
        self.assertIn("`NOT_RELEASED`", md)
        self.assertIn("不是变压器设计规则", md)
        self.assertIn("闭合磁窗口", md)
        self.assertIn("开放边界", md)
        self.assertIn("没有硬套 m=4", md)
        self.assertIn("斜入射", md)
        self.assertIn("端口有功", md)
        self.assertIn("## 限制", md)
        self.assertIn("## 复现", md)
        self.assertIn("| case | 拓扑 | f(kHz) |", md)
        self.assertIn("| case | 层 | FEMM F_R,k |", md)
        for rec in result["cases"]:
            self.assertEqual(md.count(f"| {rec['case_id']} |"), 5)  # 1 case row + 4 layer rows
        for ob in obs:
            self.assertIn(ob["text"], md)

    def test_output_path_safety(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            inp = tmp / "scan.json"
            inp.write_text(json.dumps(_synthetic_scan()), encoding="utf-8")
            before = _sha256_file(inp)
            out_json = tmp / "out.json"
            out_md = tmp / "out.md"
            with self.assertRaises(ValueError):
                compare.run_comparison(inp, inp, out_md, expected_source_sha256=None)
            with self.assertRaises(ValueError):
                compare.run_comparison(inp, out_json, inp, expected_source_sha256=None)
            with self.assertRaises(ValueError):
                compare.run_comparison(inp, out_json, out_json, expected_source_sha256=None)
            self.assertFalse(out_json.exists())
            self.assertFalse(out_md.exists())
            self.assertEqual(_sha256_file(inp), before)

    def test_missing_input_file_handling(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            missing = tmp / "does_not_exist.json"
            out_json = tmp / "out.json"
            out_md = tmp / "out.md"
            with self.assertRaises(FileNotFoundError):
                compare.run_comparison(missing, out_json, out_md)
            self.assertFalse(out_json.exists())
            self.assertFalse(out_md.exists())
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                rc = compare.main(["--input", str(missing), "--out", str(out_json), "--md", str(out_md)])
            self.assertEqual(rc, 2)
            self.assertIn("source multilayer scan JSON not found", err.getvalue())
            self.assertFalse(out_json.exists())
            self.assertFalse(out_md.exists())

    def test_malformed_json_sha_and_utf8_handling(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            out_json = tmp / "out.json"
            out_md = tmp / "out.md"

            bad = tmp / "bad.json"
            bad.write_text("{not valid json", encoding="utf-8")
            # With pin disabled the JSON decode error surfaces directly; with a matching pin too.
            with self.assertRaises(json.JSONDecodeError):
                compare.run_comparison(bad, out_json, out_md, expected_source_sha256=None)
            bad_sha = _sha256_file(bad)
            with self.assertRaises(json.JSONDecodeError):
                compare.run_comparison(bad, out_json, out_md, expected_source_sha256=bad_sha)
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                rc = compare.main(
                    ["--input", str(bad), "--out", str(out_json), "--md", str(out_md), "--expected-sha256", bad_sha]
                )
            self.assertEqual(rc, 2)
            self.assertIn("error:", err.getvalue())
            self.assertFalse(out_json.exists())

            binary = tmp / "binary.json"
            binary.write_bytes(b"\xff\xfe\x00")
            with self.assertRaises(compare.ScanDataError):
                compare.run_comparison(binary, out_json, out_md, expected_source_sha256=None)
            self.assertFalse(out_json.exists())

            good = tmp / "good.json"
            good.write_text(json.dumps(_synthetic_scan()), encoding="utf-8")
            # Default pinned digest must reject the synthetic source before writing anything.
            with self.assertRaises(compare.SourceIntegrityError):
                compare.run_comparison(good, out_json, out_md)
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                rc = compare.main(["--input", str(good), "--out", str(out_json), "--md", str(out_md)])
            self.assertEqual(rc, 2)
            self.assertIn("SHA-256 mismatch", err.getvalue())
            self.assertFalse(out_json.exists())
            self.assertFalse(out_md.exists())

    def test_malformed_and_inconsistent_inputs_rejected(self):
        base = _synthetic_scan()

        def mutated(fn):
            scan = copy.deepcopy(base)
            fn(scan)
            return scan

        def set_path(scan, *keys, value):
            cur = scan
            for key in keys[:-1]:
                cur = cur[key]
            cur[keys[-1]] = value

        def scale_path(scan, *keys, factor):
            cur = scan
            for key in keys[:-1]:
                cur = cur[key]
            cur[keys[-1]] *= factor

        mutations = {
            "empty_cases": lambda s: s.__setitem__("cases", []),
            "cases_not_list": lambda s: s.__setitem__("cases", "nope"),
            "missing_case": lambda s: s["cases"].pop(),
            "duplicate_case": lambda s: s["cases"].__setitem__(1, copy.deepcopy(s["cases"][0])),
            "wrong_scan_id": lambda s: s.__setitem__("scan_id", "other_scan"),
            "wrong_status": lambda s: s.__setitem__("status", "FAILED"),
            "wrong_schema_version": lambda s: s.__setitem__("schema_version", "2.0"),
            "missing_metadata": lambda s: s.pop("metadata"),
            "wrong_n_layers": lambda s: set_path(s, "metadata", "model", "settings", "n_layers", value=3),
            "missing_rho": lambda s: s["metadata"]["model"]["material"]["copper"].pop("rho_ohm_m"),
            "negative_rho": lambda s: set_path(s, "metadata", "model", "settings", "rho_ohm_m", value=-1.0),
            "copper_rho_mismatch": lambda s: scale_path(s, "metadata", "model", "material", "copper", "rho_ohm_m", factor=1.01),
            "wrong_sign_pattern": lambda s: set_path(s, "metadata", "model", "circuits", "sign_patterns_bottom_to_top", "block", value=[1, 1, 1, -1]),
            "wrong_sign_length": lambda s: set_path(s, "metadata", "model", "circuits", "sign_patterns_bottom_to_top", "interleaved", value=[1, -1, 1]),
            "wrong_r_dc": lambda s: scale_path(s, "metadata", "model", "circuits", "r_dc_layer_ohm", factor=1.01),
            "wrong_p_dc": lambda s: scale_path(s, "metadata", "model", "circuits", "p_dc_total_w", factor=1.01),
            "unsolved": lambda s: s["cases"][0].__setitem__("solved", False),
            "failed_checks": lambda s: s["cases"][0]["checks"].__setitem__("passed", False),
            "error_not_null": lambda s: s["cases"][0].__setitem__("error", "boom"),
            "missing_error_key": lambda s: s["cases"][0].pop("error"),
            "missing_checks": lambda s: s["cases"][0].pop("checks"),
            "negative_residual": lambda s: s["cases"][0]["checks"].__setitem__("power_identity_total_rel", -1e-12),
            "large_residual": lambda s: s["cases"][0]["checks"].__setitem__("power_identity_total_rel", 1e-3),
            "missing_mesh": lambda s: s["cases"][0].pop("mesh"),
            "zero_nodes": lambda s: s["cases"][0]["mesh"].__setitem__("nodes", 0),
            "bool_nodes": lambda s: s["cases"][0]["mesh"].__setitem__("nodes", True),
            "wrong_mesh_copper": lambda s: s["cases"][0].__setitem__("mesh_copper_mm", 0.03),
            "wrong_mesh_air": lambda s: s["cases"][0].__setitem__("mesh_air_mm", 0.5),
            "coarse_nodes_gt_fine": lambda s: s["cases"][2]["mesh"].__setitem__("nodes", s["cases"][0]["mesh"]["nodes"] + 1),
            "missing_case_id": lambda s: s["cases"][0].pop("case_id"),
            "unexpected_case_id": lambda s: s["cases"][0].__setitem__("case_id", "weird_case"),
            "wrong_topology": lambda s: s["cases"][0].__setitem__("topology", "interleaved"),
            "wrong_role": lambda s: s["cases"][0].__setitem__("role", "mesh_check"),
            "wrong_mesh_tag": lambda s: s["cases"][0].__setitem__("mesh_tag", "coarse"),
            "wrong_frequency_khz": lambda s: (s["cases"][0].__setitem__("frequency_khz", 200.0), s["cases"][0].__setitem__("frequency_hz", 200000.0)),
            "frequency_unit_mismatch": lambda s: s["cases"][0].__setitem__("frequency_hz", 200000.0),
            "wrong_thickness": lambda s: s["cases"][0].__setitem__("thickness_mm", 0.4),
            "wrong_depth": lambda s: s["cases"][0].__setitem__("depth_m", 2.0),
            "layer_count": lambda s: s["cases"][0]["layers"].pop(),
            "wrong_layer_index": lambda s: s["cases"][0]["layers"][0].__setitem__("layer_index", 2),
            "wrong_circuit_name": lambda s: s["cases"][0]["layers"][0].__setitem__("circuit_name", "L2"),
            "wrong_sign_current": lambda s: s["cases"][0]["layers"][0].__setitem__("current_set_peak_a", 0.25),
            "wrong_current_femm": lambda s: s["cases"][0]["layers"][0]["current_femm"].__setitem__("re", 0.6),
            "wrong_voltage_femm": lambda s: scale_path(s, "cases", 0, "layers", 0, "voltage_femm", "re", factor=1.01),
            "wrong_terminal_power": lambda s: scale_path(s, "cases", 0, "layers", 0, "terminal_real_power_w", factor=1.01),
            "negative_block_loss": lambda s: s["cases"][0]["layers"][0].__setitem__("block_resistive_loss_w", -1.0),
            "zero_block_loss": lambda s: s["cases"][0]["layers"][0].__setitem__("block_resistive_loss_w", 0.0),
            "block_total_mismatch": lambda s: scale_path(s, "cases", 0, "layers", 0, "block_total_loss_w", factor=1.01),
            "wrong_area": lambda s: scale_path(s, "cases", 0, "layers", 0, "block_copper_area_m2", factor=1.1),
            "wrong_block_current": lambda s: s["cases"][0]["layers"][0]["block_current"].__setitem__("re", 0.4),
            "wrong_layer_f_r": lambda s: scale_path(s, "cases", 0, "layers", 0, "f_r_from_loss", factor=1.001),
            "wrong_layer_r_ac": lambda s: scale_path(s, "cases", 0, "layers", 0, "r_ac_from_loss_ohm", factor=1.001),
            "wrong_layer_r_dc": lambda s: scale_path(s, "cases", 0, "layers", 0, "r_dc_layer_ohm", factor=1.01),
            "f_r_below_one": lambda s: (
                lambda lay: [
                    lay.__setitem__("block_resistive_loss_w", lay["block_resistive_loss_w"] * 0.5),
                    lay.__setitem__("block_total_loss_w", lay["block_total_loss_w"] * 0.5),
                    lay.__setitem__("r_ac_from_loss_ohm", lay["r_ac_from_loss_ohm"] * 0.5),
                    lay.__setitem__("f_r_from_loss", lay["f_r_from_loss"] * 0.5),
                ]
            )(s["cases"][0]["layers"][0]),
            "nonfinite_loss": lambda s: s["cases"][0]["layers"][0].__setitem__("block_resistive_loss_w", float("nan")),
            "wrong_totals_p_block": lambda s: scale_path(s, "cases", 0, "totals", "p_total_block_loss_w", factor=1.01),
            "wrong_totals_p_term": lambda s: scale_path(s, "cases", 0, "totals", "p_total_terminal_w", factor=1.01),
            "wrong_totals_f_r": lambda s: scale_path(s, "cases", 0, "totals", "f_r_total", factor=1.01),
            "wrong_sum_current": lambda s: s["cases"][0]["totals"]["sum_current_a"].__setitem__("re", 0.1),
            "wrong_sum_block_current": lambda s: s["cases"][0]["totals"]["sum_block_current_a"].__setitem__("re", 0.1),
            "wrong_rms_list": lambda s: s["cases"][0]["totals"]["current_rms_set_a"].__setitem__(0, I_RMS * 1.01),
            "wrong_dowell_method": lambda s: s["cases"][0]["dowell_1d"].__setitem__("method", "closed form only"),
            "stored_dowell_f_r_mismatch": lambda s: scale_path(s, "cases", 0, "dowell_1d", "f_r_total", factor=1.0001),
            "stored_dowell_per_layer_f_r_mismatch": lambda s: s["cases"][0]["dowell_1d"]["per_layer_f_r"].__setitem__(0, s["cases"][0]["dowell_1d"]["per_layer_f_r"][0] * 1.01),
            "stored_dowell_total_p_ac_mismatch": lambda s: scale_path(s, "cases", 0, "dowell_1d", "total_p_ac_w", factor=1.01),
            "stored_dowell_h_mismatch": lambda s: s["cases"][0]["dowell_1d"]["per_layer_h_bottom_a_per_m"].__setitem__(1, s["cases"][0]["dowell_1d"]["per_layer_h_bottom_a_per_m"][1] + 1.0),
            "stored_dowell_over_femm_mismatch": lambda s: scale_path(s, "cases", 0, "dowell_1d", "r_ac_over_femm_r_ac_total", factor=1.01),
            "stored_dowell_p_dc_mismatch": lambda s: scale_path(s, "cases", 0, "dowell_1d", "total_p_dc_w", factor=1.01),
            "skin_depth_mismatch": lambda s: scale_path(s, "cases", 0, "skin_depth_m", factor=1.01),
            "delta_mismatch": lambda s: scale_path(s, "cases", 0, "penetration_ratio_delta", factor=1.01),
            "summary_recorded_mismatch": lambda s: s["summary"].__setitem__("cases_recorded", 5),
            "summary_solved_mismatch": lambda s: s["summary"].__setitem__("cases_solved", 5),
            "summary_f_r_mismatch": lambda s: scale_path(s, "summary", "femm_by_frequency_khz", "100", "block", "f_r_total", factor=1.01),
            "summary_per_layer_mismatch": lambda s: s["summary"]["femm_by_frequency_khz"]["100"]["block"]["per_layer_f_r"].__setitem__(0, s["summary"]["femm_by_frequency_khz"]["100"]["block"]["per_layer_f_r"][0] * 1.01),
            "summary_mesh_pair_mismatch": lambda s: s["summary"]["mesh_check"]["pairs"][0].__setitem__("rel_diff_r_ac_total_coarse_vs_fine", s["summary"]["mesh_check"]["pairs"][0]["rel_diff_r_ac_total_coarse_vs_fine"] + 0.001),
            "summary_mesh_within_flipped": lambda s: s["summary"]["mesh_check"]["pairs"][0].__setitem__("within_limit", False),
            "summary_mesh_all_flipped": lambda s: s["summary"]["mesh_check"].__setitem__("all_within_limit", False),
            "metadata_ref_f_r_mismatch": lambda s: scale_path(s, "metadata", "dowell_1d_reference", "block@100khz", "f_r_total", factor=1.01),
            "metadata_ref_layer_f_r_mismatch": lambda s: s["metadata"]["dowell_1d_reference"]["block@100khz"]["layers"][0].__setitem__("f_r", s["metadata"]["dowell_1d_reference"]["block@100khz"]["layers"][0]["f_r"] * 1.01),
            "metadata_ref_h_mismatch": lambda s: s["metadata"]["dowell_1d_reference"]["interleaved@100khz"]["layers"][0].__setitem__("p_ac_w_per_m", s["metadata"]["dowell_1d_reference"]["interleaved@100khz"]["layers"][0]["p_ac_w_per_m"] * 1.01),
        }
        for name, fn in mutations.items():
            with self.subTest(mutation=name):
                with self.assertRaises(compare.ScanDataError):
                    compare.build_comparison(mutated(fn), expected_source_sha256=None)

        # Untouched synthetic fixture remains valid.
        result = compare.build_comparison(copy.deepcopy(base), expected_source_sha256=None)
        self.assertEqual(len(result["cases"]), 6)

    def test_write_outputs_size_cap_prevents_writing(self):
        result = self.base
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            out_json = tmp / "out.json"
            out_md = tmp / "out.md"
            with self.assertRaises(ValueError):
                compare.write_outputs(result, "# md", out_json, out_md, max_json_bytes=64)
            self.assertFalse(out_json.exists())
            self.assertFalse(out_md.exists())
            inp = tmp / "scan.json"
            inp.write_text(json.dumps(_synthetic_scan()), encoding="utf-8")
            with self.assertRaises(ValueError):
                compare.run_comparison(inp, out_json, out_md, expected_source_sha256=None, max_json_bytes=64)
            self.assertFalse(out_json.exists())
            self.assertFalse(out_md.exists())

    def test_run_comparison_and_cli_write_only_requested_temp_outputs(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            inp = tmp / "scan.json"
            inp.write_text(json.dumps(_synthetic_scan()), encoding="utf-8")
            inp_sha = _sha256_file(inp)
            out_json = tmp / "nested" / "comparison.json"
            out_md = tmp / "nested" / "comparison.md"
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                rc = compare.main(
                    [
                        "--input", str(inp),
                        "--out", str(out_json),
                        "--md", str(out_md),
                        "--expected-sha256", inp_sha,
                    ]
                )
            self.assertEqual(rc, 0)
            self.assertIn("compared 6 cases", stdout.getvalue())
            self.assertIn("FEMM below Dowell 6/6", stdout.getvalue())
            self.assertTrue(out_json.exists())
            self.assertTrue(out_md.exists())
            self.assertLessEqual(out_json.stat().st_size, compare.MAX_JSON_BYTES)
            self.assertEqual(_sha256_file(inp), inp_sha)
            data = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual(data["provenance"]["source_scan_sha256"], inp_sha)
            self.assertEqual(data["provenance"]["source_scan_sha256_expected"], inp_sha)
            self.assertTrue(data["provenance"]["source_scan_sha256_match"])
            self.assertEqual(data["provenance"]["source_scan_json"], "scan.json")
            self.assertEqual(data["aggregates"]["overall"]["n_cases"], 6)
            self.assertEqual(len(data["cases"]), 6)
            md = out_md.read_text(encoding="utf-8")
            self.assertIn("## 限制", md)
            self.assertIn("## 复现", md)

            # Fixed timestamp through the library API gives deterministic JSON apart from inputs.
            result_a = compare.build_comparison(
                _synthetic_scan(), expected_source_sha256=None, generated_utc="2026-01-01T00:00:00+00:00"
            )
            result_b = compare.build_comparison(
                _synthetic_scan(), expected_source_sha256=None, generated_utc="2026-01-01T00:00:00+00:00"
            )
            self.assertEqual(result_a, result_b)


class TestDeliveredArtifactReadOnly(unittest.TestCase):
    """Re-derive the saved V0.1.6 comparison from the real V0.1.5 scan (no FEMM, no repo writes)."""

    @classmethod
    def setUpClass(cls):
        if not COMPARISON_JSON.exists() or not COMPARISON_MD.exists():
            raise unittest.SkipTest(
                f"comparison artifacts not generated yet: {COMPARISON_JSON} / {COMPARISON_MD}"
            )
        if not SCAN_JSON.exists():
            raise unittest.SkipTest(f"source multilayer scan artifact not found: {SCAN_JSON}")
        cls.artifact = json.loads(COMPARISON_JSON.read_text(encoding="utf-8"))
        cls.md = COMPARISON_MD.read_text(encoding="utf-8")
        cls.scan = json.loads(SCAN_JSON.read_text(encoding="utf-8"))
        cls.source_sha = _sha256_file(SCAN_JSON)

    def test_artifact_shape_compact_and_no_absolute_host_paths(self):
        self.assertLessEqual(COMPARISON_JSON.stat().st_size, 200 * 1024)
        self.assertGreater(COMPARISON_JSON.stat().st_size, 20000)
        self.assertGreater(COMPARISON_MD.stat().st_size, 3000)
        d = self.artifact
        self.assertEqual(d["schema_version"], "1.0")
        self.assertEqual(d["comparison_id"], "dowell_vs_femm_multilayer_v016")
        self.assertEqual(d["status"], "COMPLETED")
        self.assertEqual(d["hardware_status"], "NOT_RELEASED")
        self.assertTrue(d["generated_utc"].endswith("+00:00"))
        self.assertEqual(
            set(d),
            {
                "schema_version",
                "comparison_id",
                "kind",
                "status",
                "status_meaning",
                "hardware_status",
                "generated_utc",
                "provenance",
                "definitions",
                "source_validation",
                "cases",
                "aggregates",
                "trends",
                "considered_not_applied",
                "limitations",
                "observations",
            },
        )
        raw = COMPARISON_JSON.read_text(encoding="utf-8")
        self.assertNotIn(str(ROOT), raw)
        self.assertNotIn("C:\\\\", raw)
        self.assertNotIn("D:\\\\", raw)
        self.assertNotIn("19863", raw)
        self.assertNotIn(str(ROOT), self.md)
        self.assertNotIn("C:\\Users", self.md)
        self.assertNotIn("D:\\Temp", self.md)
        json.loads(raw, parse_constant=lambda token: self.fail(f"non-finite JSON constant {token}"))

    def test_provenance_matches_source_and_pinned_sha(self):
        self.assertEqual(self.source_sha, compare.EXPECTED_SOURCE_SHA256)
        prov = self.artifact["provenance"]
        self.assertEqual(prov["source_scan_json"], "artifacts/data_factory/femm_ac_probe/multilayer_scan_v015.json")
        self.assertEqual(prov["source_scan_sha256"], self.source_sha)
        self.assertEqual(prov["source_scan_sha256_expected"], compare.EXPECTED_SOURCE_SHA256)
        self.assertTrue(prov["source_sha_pin_enforced"])
        self.assertTrue(prov["source_scan_sha256_match"])
        self.assertEqual(prov["source_scan_id"], "femm_ac_multilayer_scan_v015")
        self.assertEqual(prov["source_scan_status"], "VERIFIED_LIVE_AC")
        self.assertEqual(prov["source_scan_schema_version"], "1.0")
        self.assertEqual(prov["source_cases_used"], 6)
        self.assertEqual(prov["script"], "scripts/compare_multilayer_dowell_v016.py")
        self.assertEqual(prov["analysis_type"], "offline_deterministic_reanalysis")
        self.assertIn("none", prov["solver_invocation"])
        c = prov["constants"]
        self.assertEqual(c["rho_ohm_m"], RHO)
        self.assertEqual(c["mu_r"], MU_R)
        self.assertEqual(c["width_mm"], W_MM)
        self.assertEqual(c["thickness_mm"], T_MM)
        self.assertEqual(c["layer_gap_mm"], GAP_MM)
        self.assertEqual(c["n_layers"], N_LAYERS)
        self.assertEqual(c["depth_m"], DEPTH_M)
        self.assertEqual(c["current_peak_per_layer_a"], I_PEAK)
        self.assertAlmostEqual(c["current_rms_per_layer_a"], I_RMS, places=14)
        self.assertAlmostEqual(c["r_dc_layer_ohm"], R_DC_LAYER, places=12)
        self.assertAlmostEqual(c["p_dc_w"], 0.001724, places=15)
        self.assertEqual(c["p_dc_alignment_w"], 0.001724)
        self.assertEqual(c["sign_patterns_bottom_to_top"], {"block": [1, 1, -1, -1], "interleaved": [1, -1, 1, -1]})
        defs = self.artifact["definitions"]
        self.assertIn("CLOSED magnetic window", defs["scope_warning"])
        self.assertIn("not a transformer design rule", defs["scope_warning"])
        self.assertIn("MUST NOT be used as layer-k Joule loss", defs["femm_block_loss_vs_terminal_power"])
        self.assertIn("m=2 for block", defs["closed_form_crosscheck"])

    def test_whole_record_matches_independent_recomputation(self):
        fresh = compare.build_comparison(
            self.scan,
            source_sha256=self.source_sha,
            expected_source_sha256=self.source_sha,
            source_rel_path="artifacts/data_factory/femm_ac_probe/multilayer_scan_v015.json",
            generated_utc=self.artifact["generated_utc"],
        )
        _recursive_close(self, fresh, self.artifact)

    def test_cases_match_source_scan_and_direct_engine_calls(self):
        cases = self.artifact["cases"]
        self.assertEqual(len(cases), 6)
        self.assertEqual([c["case_id"] for c in cases], [c["case_id"] for c in self.scan["cases"]])
        source_by_id = {c["case_id"]: c for c in self.scan["cases"]}
        for rec in cases:
            src = source_by_id[rec["case_id"]]
            self.assertEqual(rec["topology"], src["topology"])
            self.assertEqual(rec["mesh_tag"], src["mesh_tag"])
            self.assertEqual(rec["role"], src["role"])
            self.assertEqual(rec["frequency_khz"], src["frequency_khz"])
            self.assertEqual(rec["frequency_hz"], src["frequency_hz"])
            self.assertEqual(rec["thickness_mm"], src["thickness_mm"])
            self.assertEqual(rec["width_mm"], 10.0)
            self.assertEqual(rec["layer_gap_mm"], 0.2)
            self.assertEqual(rec["n_layers"], 4)
            self.assertEqual(rec["mesh"]["nodes"], src["mesh"]["nodes"])
            self.assertEqual(rec["mesh"]["elements"], src["mesh"]["elements"])
            self.assertEqual(rec["mesh"]["copper_mm"], src["mesh_copper_mm"])
            self.assertEqual(rec["mesh"]["air_mm"], src["mesh_air_mm"])
            self.assertAlmostEqual(rec["p_dc_w"], 0.001724, places=15)
            self.assertAlmostEqual(rec["r_dc_layer_ohm"], R_DC_LAYER, places=12)
            self.assertAlmostEqual(rec["skin_depth_m"], src["skin_depth_m"], places=15)
            self.assertAlmostEqual(rec["penetration_ratio_delta"], src["penetration_ratio_delta"], places=12)

            # Direct engine call independent of the script.
            res, irms = _engine_dowell(rec["topology"], rec["frequency_hz"])
            self.assertAlmostEqual(rec["dowell"]["f_r_total"], res["f_r_total"], places=10)
            self.assertAlmostEqual(rec["dowell"]["total_p_dc_w"], P_DC, places=15)
            self.assertAlmostEqual(rec["dowell"]["total_p_ac_w"], res["total_p_ac_w_per_m"], places=12)
            self.assertAlmostEqual(rec["dowell"]["equivalent_classical_m_layers"], 2 if rec["topology"] == "block" else 1)
            self.assertLess(abs(rec["dowell"]["classical_rel_diff"]), 1e-10)
            for i, lay in enumerate(rec["dowell"]["per_layer"]):
                self.assertAlmostEqual(lay["f_r"], res["layers"][i]["f_r"], places=10)
                self.assertAlmostEqual(lay["p_ac_w"], res["layers"][i]["p_ac_w_per_m"], places=12)
                self.assertAlmostEqual(lay["i_rms_a"], res["layers"][i]["i_rms_a"], places=14)
                self.assertAlmostEqual(lay["h_bottom_a_per_m"], res["layers"][i]["h_bottom_a_per_m"], places=9)
                self.assertAlmostEqual(lay["h_top_a_per_m"], res["layers"][i]["h_top_a_per_m"], places=9)

            # FEMM values must come from per-layer block loss, NOT terminal real power.
            femm_frs = []
            for i, lay in enumerate(rec["femm"]["per_layer"]):
                src_lay = src["layers"][i]
                expected_fr = src_lay["block_resistive_loss_w"] / (0.5 * src_lay["current_set_peak_a"] ** 2 * R_DC_LAYER)
                femm_frs.append(expected_fr)
                self.assertAlmostEqual(lay["f_r"], expected_fr, places=12)
                self.assertAlmostEqual(lay["f_r"], src_lay["f_r_from_loss"], places=12)
                self.assertAlmostEqual(lay["p_block_loss_w"], src_lay["block_resistive_loss_w"], places=15)
                self.assertAlmostEqual(lay["p_terminal_real_w"], src_lay["terminal_real_power_w"], places=15)
                self.assertAlmostEqual(
                    lay["terminal_over_block_loss"],
                    src_lay["terminal_real_power_w"] / src_lay["block_resistive_loss_w"],
                    places=12,
                )
                terminal_fr = src_lay["terminal_real_power_w"] / (0.5 * src_lay["current_set_peak_a"] ** 2 * R_DC_LAYER)
                self.assertNotAlmostEqual(lay["f_r"], terminal_fr, places=2)
            self.assertAlmostEqual(rec["femm"]["f_r_total"], src["totals"]["f_r_total"], places=12)
            self.assertAlmostEqual(rec["femm"]["f_r_total"], sum(femm_frs) / 4.0, places=11)
            self.assertAlmostEqual(rec["femm"]["p_ac_total_block_loss_w"], src["totals"]["p_total_block_loss_w"], places=15)
            self.assertAlmostEqual(rec["femm"]["p_ac_total_terminal_w"], src["totals"]["p_total_terminal_w"], places=15)
            self.assertAlmostEqual(sum(l["loss_share"] for l in rec["femm"]["per_layer"]), 1.0, places=14)
            self.assertAlmostEqual(sum(l["loss_share"] for l in rec["dowell"]["per_layer"]), 1.0, places=14)

            comp = rec["comparison"]
            self.assertAlmostEqual(comp["total_signed_rel_err"], (rec["femm"]["f_r_total"] - rec["dowell"]["f_r_total"]) / rec["dowell"]["f_r_total"], places=12)
            self.assertAlmostEqual(comp["total_abs_rel_err"], abs(comp["total_signed_rel_err"]), places=15)
            self.assertLess(comp["total_signed_rel_err"], 0.0)
            for i in range(4):
                signed = (femm_frs[i] - rec["dowell"]["per_layer"][i]["f_r"]) / rec["dowell"]["per_layer"][i]["f_r"]
                self.assertAlmostEqual(comp["per_layer_signed_rel_err"][i], signed, places=12)
                self.assertAlmostEqual(comp["per_layer_abs_rel_err"][i], abs(signed), places=15)

        # Explicit block-L1 check: terminal-power-derived F_R (~6.36) must NOT be reported as 1.798.
        block100 = cases[0]
        l1 = block100["femm"]["per_layer"][0]
        self.assertAlmostEqual(l1["f_r"], 1.7981070739664635, places=12)
        terminal_derived = l1["p_terminal_real_w"] / (0.5 * 0.5**2 * R_DC_LAYER)
        self.assertGreater(terminal_derived, 6.0)
        self.assertGreater(l1["terminal_over_block_loss"], 3.5)

    def test_numeric_ranges_and_aggregates(self):
        cases = self.artifact["cases"]
        val = self.artifact["source_validation"]
        self.assertEqual(val["cases_validated"], 6)
        self.assertEqual(val["mesh_nodes_min"], 33252)
        self.assertEqual(val["mesh_nodes_max"], 76344)
        self.assertEqual(val["mesh_elements_min"], 66104)
        self.assertEqual(val["mesh_elements_max"], 152289)
        self.assertLess(val["max_residuals_rel"]["power_identity_total_rel"], 1e-9)
        self.assertLess(val["max_rel_diff_recomputed_vs_stored_femm_f_r_total"], 1e-12)
        self.assertLess(val["max_rel_diff_stored_dowell_f_r_total"], 1e-12)
        self.assertLess(val["max_abs_closed_form_rel_diff_layer_model_vs_classical_equivalent_m"], 1e-10)
        self.assertLess(val["max_rel_diff_p_total_terminal_vs_block"], 1e-9)
        self.assertGreater(val["max_abs_terminal_over_block_loss_ratio"], 3.5)
        self.assertTrue(val["summary_checked"])
        self.assertEqual(val["summary_fine_entries_checked"], 4)
        self.assertEqual(val["summary_mesh_check_pairs_checked"], 2)
        self.assertTrue(val["metadata_dowell_reference_checked"])
        self.assertEqual(val["metadata_dowell_reference_entries_checked"], 4)
        self.assertTrue(val["source_sha256_matches_pin"])

        by_id = {c["case_id"]: c for c in cases}
        # Total F_R, per-layer values and signed errors (source-derived, 12-decimal regression).
        expectations = {
            "block_t0p5mm_f100khz_fine": (
                4.978352440603435,
                7.100829831783679,
                -0.298905542233941,
                [1.7981070739664635, 8.158626638237905, 8.158559436668781, 1.7981166135405833],
            ),
            "interleaved_t0p5mm_f100khz_fine": (
                1.881176406325006,
                2.3553389420275654,
                -0.201313928641787,
                [1.939318221115573, 1.823003883492082, 1.8230572839687904, 1.9393262367235768],
            ),
            "block_t0p5mm_f100khz_coarse": (
                4.98938095482318,
                7.100829831783679,
                -0.2973524118983313,
                [1.8008883565568798, 8.17837917869144, 8.177208832722027, 1.801047451322372],
            ),
            "interleaved_t0p5mm_f100khz_coarse": (
                1.8837112089292596,
                2.3553389420275654,
                -0.20023773423128255,
                [1.942160530528087, 1.8252706393093707, 1.8251473174844095, 1.9422663483951692],
            ),
            "block_t0p5mm_f400khz_fine": (
                11.187665268255067,
                14.501471181930093,
                -0.2285151535386474,
                [3.6985530636376223, 18.677511987823543, 18.6760733079394, 3.698522713619692],
            ),
            "interleaved_t0p5mm_f400khz_fine": (
                4.016251529764788,
                4.784565390008089,
                -0.16058174517748658,
                [4.079301797704522, 3.9530828338011097, 3.9533727938370653, 4.07924869371645],
            ),
        }
        for case_id, (femm_fr, dow_fr, signed, femm_layers) in expectations.items():
            with self.subTest(case_id=case_id):
                rec = by_id[case_id]
                self.assertAlmostEqual(rec["femm"]["f_r_total"], femm_fr, places=12)
                self.assertAlmostEqual(rec["dowell"]["f_r_total"], dow_fr, places=12)
                self.assertAlmostEqual(rec["comparison"]["total_signed_rel_err"], signed, places=12)
                self.assertAlmostEqual(
                    rec["comparison"]["total_abs_rel_err"], abs(signed), places=12
                )
                for i, expected_fr in enumerate(femm_layers):
                    self.assertAlmostEqual(rec["femm"]["per_layer"][i]["f_r"], expected_fr, places=12)
                self.assertLess(rec["femm"]["p_ac_total_block_loss_w"], rec["dowell"]["total_p_ac_w"])

        overall = self.artifact["aggregates"]["overall"]
        self.assertEqual(overall["n_cases"], 6)
        self.assertEqual(overall["n_layers"], 24)
        self.assertTrue(all(c["comparison"]["total_signed_rel_err"] < 0.0 for c in cases))
        self.assertAlmostEqual(overall["total_vs_dowell"]["mean_signed_rel_err"], -0.23115108595357928, places=12)
        self.assertAlmostEqual(overall["total_vs_dowell"]["mean_abs_rel_err"], 0.23115108595357928, places=12)
        self.assertAlmostEqual(overall["total_vs_dowell"]["median_abs_rel_err"], 0.21491454109021718, places=12)
        self.assertAlmostEqual(overall["total_vs_dowell"]["max_abs_rel_err"], 0.298905542233941, places=12)
        self.assertEqual(overall["total_vs_dowell"]["max_abs_ref"], "block_t0p5mm_f100khz_fine")
        self.assertAlmostEqual(overall["total_vs_dowell"]["min_signed_rel_err"], -0.298905542233941, places=12)
        self.assertAlmostEqual(overall["total_vs_dowell"]["max_signed_rel_err"], -0.16058174517748658, places=12)
        self.assertEqual(overall["total_vs_dowell"]["max_signed_ref"], "interleaved_t0p5mm_f400khz_fine")
        self.assertEqual(overall["total_vs_dowell"]["negative_count"], 6)
        self.assertEqual(overall["femm_below_dowell_total_count"], 6)
        self.assertAlmostEqual(overall["per_layer_vs_dowell"]["mean_signed_rel_err"], -0.22274931600579806, places=12)
        self.assertAlmostEqual(overall["per_layer_vs_dowell"]["max_abs_rel_err"], 0.31130013879884844, places=12)
        self.assertEqual(overall["per_layer_vs_dowell"]["max_abs_ref"], "block_t0p5mm_f100khz_fine:L3")
        self.assertAlmostEqual(overall["per_layer_vs_dowell"]["max_signed_rel_err"], -0.1474038987483405, places=12)
        self.assertEqual(overall["per_layer_vs_dowell"]["max_signed_ref"], "interleaved_t0p5mm_f400khz_fine:L1")
        self.assertEqual(overall["per_layer_vs_dowell"]["negative_count"], 24)
        self.assertAlmostEqual(overall["femm_f_r_total_range"]["min"], 1.881176406325006, places=12)
        self.assertEqual(overall["femm_f_r_total_range"]["min_ref"], "interleaved_t0p5mm_f100khz_fine")
        self.assertAlmostEqual(overall["femm_f_r_total_range"]["max"], 11.187665268255067, places=12)
        self.assertEqual(overall["femm_f_r_total_range"]["max_ref"], "block_t0p5mm_f400khz_fine")
        self.assertAlmostEqual(overall["dowell_f_r_total_range"]["min"], 2.3553389420275654, places=12)
        self.assertAlmostEqual(overall["dowell_f_r_total_range"]["max"], 14.501471181930093, places=12)

        agg = self.artifact["aggregates"]
        self.assertEqual([g["n_cases"] for g in agg["by_frequency_khz"].values()], [4, 2])
        self.assertEqual([g["n_cases"] for g in agg["by_frequency_khz_fine"].values()], [2, 2])
        self.assertEqual([g["n_cases"] for g in agg["by_topology"].values()], [3, 3])
        self.assertEqual(agg["by_mesh_tag"]["fine"]["n_cases"], 4)
        self.assertEqual(agg["by_mesh_tag"]["coarse"]["n_cases"], 2)
        self.assertEqual(agg["by_topology"]["block"]["femm_below_dowell_total_count"], 3)
        self.assertEqual(agg["by_topology"]["interleaved"]["femm_below_dowell_total_count"], 3)
        self.assertAlmostEqual(agg["by_frequency_khz_fine"]["100"]["total_vs_dowell"]["mean_signed_rel_err"], -0.2501097354378641, places=10)

        # Layer-position summaries: inner layers carry larger negative deviation than outer layers.
        pos = agg["by_layer_position"]
        self.assertEqual(pos["outer_L1_L4"]["n_layers"], 12)
        self.assertEqual(pos["inner_L2_L3"]["n_layers"], 12)
        self.assertLess(
            pos["inner_L2_L3"]["vs_dowell"]["mean_signed_rel_err"],
            pos["outer_L1_L4"]["vs_dowell"]["mean_signed_rel_err"],
        )
        self.assertLess(pos["inner_L2_L3"]["vs_dowell"]["mean_signed_rel_err"], 0.0)
        # Independently derive layer-position means from the case records.
        outer_errs, inner_errs = [], []
        for c in cases:
            for i, v in enumerate(c["comparison"]["per_layer_signed_rel_err"]):
                (outer_errs if i in (0, 3) else inner_errs).append(v)
        self.assertAlmostEqual(pos["outer_L1_L4"]["vs_dowell"]["mean_signed_rel_err"], statistics.fmean(outer_errs), places=12)
        self.assertAlmostEqual(pos["inner_L2_L3"]["vs_dowell"]["mean_signed_rel_err"], statistics.fmean(inner_errs), places=12)

        # Topology ordering / reduction percentages.
        ordering = agg["topology_ordering"]
        self.assertAlmostEqual(ordering["100_fine"]["femm_interleaved_over_block_ratio"], 0.377871279458267, places=12)
        self.assertAlmostEqual(ordering["100_fine"]["femm_interleaved_reduction_pct"], 62.212872054173296, places=10)
        self.assertAlmostEqual(ordering["100_fine"]["dowell_interleaved_over_block_ratio"], 0.33169911092432425, places=12)
        self.assertAlmostEqual(ordering["100_fine"]["dowell_interleaved_reduction_pct"], 66.83008890756757, places=10)
        self.assertAlmostEqual(ordering["100_fine"]["reduction_pct_femm_minus_dowell"], -4.617216853394275, places=10)
        self.assertAlmostEqual(ordering["400_fine"]["femm_interleaved_over_block_ratio"], 0.35898924694867995, places=12)
        self.assertAlmostEqual(ordering["400_fine"]["femm_interleaved_reduction_pct"], 64.101075305132, places=10)
        self.assertAlmostEqual(ordering["400_fine"]["dowell_interleaved_over_block_ratio"], 0.32993655126315813, places=12)
        self.assertAlmostEqual(ordering["400_fine"]["dowell_interleaved_reduction_pct"], 67.00634487368418, places=10)
        self.assertAlmostEqual(ordering["400_fine"]["reduction_pct_femm_minus_dowell"], -2.9052695685521854, places=10)
        self.assertAlmostEqual(ordering["100_coarse"]["femm_interleaved_over_block_ratio"], 0.3775440732999745, places=12)
        for key in ("100_fine", "400_fine", "100_coarse"):
            self.assertTrue(ordering[key]["agrees"])
            self.assertTrue(ordering[key]["both_models_interleaved_lower"])

        # Mesh noise.
        mn = agg["mesh_noise"]
        self.assertAlmostEqual(mn["block_100khz"]["f_r_total_rel_change_coarse_vs_fine"], 0.002215293985575819, places=12)
        self.assertAlmostEqual(mn["block_100khz"]["max_abs_per_layer_f_r_rel_change"], 0.002421061942086977, places=12)
        self.assertEqual(mn["block_100khz"]["max_abs_per_layer_id"], "L2")
        self.assertAlmostEqual(mn["block_100khz"]["signed_err_shift_coarse_minus_fine"], 0.0015531303356097204, places=12)
        self.assertAlmostEqual(mn["block_100khz"]["mesh_noise_over_femm_dowell_gap"], 0.007411351321957089, places=10)
        self.assertAlmostEqual(mn["interleaved_100khz"]["f_r_total_rel_change_coarse_vs_fine"], 0.0013474560895676082, places=12)
        self.assertAlmostEqual(mn["interleaved_100khz"]["max_abs_per_layer_f_r_rel_change"], 0.001516048004671754, places=12)
        self.assertEqual(mn["interleaved_100khz"]["max_abs_per_layer_id"], "L4")
        self.assertAlmostEqual(mn["interleaved_100khz"]["signed_err_shift_coarse_minus_fine"], 0.0010761944105044385, places=12)
        self.assertLess(mn["block_100khz"]["abs_signed_err_shift"], 0.005)
        self.assertLess(mn["interleaved_100khz"]["abs_signed_err_shift"], 0.005)
        self.assertTrue(all(v["within_3pct_two_mesh_noise_tolerance"] for v in mn.values()))

        # Fine frequency/topology groups.
        fg = agg["by_frequency_topology_fine"]
        self.assertEqual(set(fg), {"100_block", "100_interleaved", "400_block", "400_interleaved"})
        self.assertAlmostEqual(fg["100_block"]["femm_f_r_total"], 4.978352440603435, places=12)
        self.assertAlmostEqual(fg["100_block"]["dowell_f_r_total"], 7.100829831783679, places=12)
        self.assertAlmostEqual(fg["100_block"]["signed_rel_err"], -0.298905542233941, places=12)
        self.assertAlmostEqual(fg["400_interleaved"]["signed_rel_err"], -0.16058174517748658, places=12)
        self.assertAlmostEqual(fg["100_block"]["femm_p_ac_w"], 0.008582679607600318, places=15)
        self.assertAlmostEqual(fg["100_block"]["dowell_p_ac_w"], 0.01224183062999506, places=15)

    def test_trends_and_observations_consistent_with_cases(self):
        trends = self.artifact["trends"]
        fm = trends["frequency_monotonic"]
        self.assertEqual(fm["pairs_checked"], 2)
        self.assertEqual(fm["pairs_consistent_up"], 2)
        self.assertTrue(fm["block"]["both_increase"] and fm["interleaved"]["both_increase"])
        self.assertAlmostEqual(fm["block"]["femm_change_pct_100_to_400"], 124.72626037900585, places=9)
        self.assertAlmostEqual(fm["block"]["dowell_change_pct_100_to_400"], 104.22220396017326, places=9)
        self.assertAlmostEqual(fm["interleaved"]["femm_change_pct_100_to_400"], 113.49680531082052, places=9)
        self.assertAlmostEqual(fm["interleaved"]["dowell_change_pct_100_to_400"], 103.13702221937335, places=9)
        errf = trends["error_vs_frequency"]
        self.assertEqual(errf["pairs_checked"], 2)
        self.assertEqual(errf["abs_err_decreases_pairs"], 2)
        self.assertAlmostEqual(errf["block"]["signed_err_100khz"], -0.298905542233941, places=12)
        self.assertAlmostEqual(errf["block"]["signed_err_400khz"], -0.2285151535386474, places=12)
        self.assertAlmostEqual(errf["interleaved"]["signed_err_100khz"], -0.201313928641787, places=12)
        self.assertAlmostEqual(errf["interleaved"]["signed_err_400khz"], -0.16058174517748658, places=12)
        self.assertTrue(errf["block"]["abs_err_decreases_at_400khz"])
        self.assertTrue(errf["interleaved"]["abs_err_decreases_at_400khz"])
        self.assertTrue(errf["block"]["femm_below_dowell_both"])
        self.assertTrue(errf["interleaved"]["femm_below_dowell_both"])

        lp = trends["layer_profile"]
        self.assertEqual(lp["block_inner_gt_outer_counts"], {"femm": 3, "dowell": 3, "n": 3})
        self.assertEqual(lp["interleaved_counts"], {"dowell_uniform": 3, "femm_outer_gt_inner": 3, "n": 3})
        for rec in lp["by_case"]:
            if rec["topology"] == "block":
                self.assertTrue(rec["femm_inner_gt_outer"])
                self.assertTrue(rec["dowell_inner_gt_outer"])
                self.assertGreater(rec["femm_inner_over_outer"], 4.0)
                self.assertGreater(rec["dowell_inner_over_outer"], 5.0)
            else:
                self.assertFalse(rec["femm_inner_gt_outer"])
                self.assertFalse(rec["dowell_inner_gt_outer"])
                self.assertAlmostEqual(rec["dowell_inner_over_outer"], 1.0, places=12)
                self.assertLess(rec["femm_inner_over_outer"], 1.0)
                self.assertGreater(rec["femm_inner_over_outer"], 0.9)
        sym = trends["layer_order_symmetry"]
        self.assertTrue(sym["dowell_mirror_rel_diff_all_zero"])
        self.assertLess(sym["max_abs_femm_mirror_rel_diff"], 1e-3)
        self.assertGreater(sym["max_abs_femm_mirror_rel_diff"], 0.0)
        cs = trends["consistency_summary"]
        self.assertEqual(cs["topology_ordering_fine_frequencies_checked"], 2)
        self.assertEqual(cs["topology_ordering_fine_frequencies_agrees"], 2)
        self.assertTrue(cs["topology_ordering_coarse_100khz_agrees"])
        self.assertEqual(cs["frequency_monotonic_pairs_agrees"], 2)
        self.assertEqual(cs["block_inner_gt_outer_femm_agrees"], 3)
        self.assertEqual(cs["block_inner_gt_outer_dowell_agrees"], 3)
        self.assertEqual(cs["femm_below_dowell_total_cases"], 6)
        self.assertEqual(cs["total_cases"], 6)
        self.assertEqual(cs["error_abs_decreases_at_400khz_pairs"], 2)

        obs = self.artifact["observations"]
        ids = [o["id"] for o in obs]
        self.assertEqual(
            ids,
            [
                "femm_below_dowell_total_all_cases",
                "per_layer_deviations",
                "topology_ordering_and_reduction",
                "frequency_trend",
                "error_magnitude_vs_frequency_descriptive",
                "layer_distribution_shape",
                "terminal_power_is_not_layer_joule_loss",
                "mesh_noise_small_vs_model_gap",
                "empirical_only_not_design_rule",
            ],
        )
        for o in obs:
            self.assertIn(o["text"], self.md)
            self.assertNotIn("nan", o["text"].lower())
        joined_obs = " ".join(o["text"] for o in obs)
        self.assertIn("-29.89%", joined_obs)
        self.assertIn("6/6", joined_obs)

        considered = self.artifact["considered_not_applied"]
        self.assertEqual(len(considered), 4)
        self.assertTrue(all(c["applied"] is False for c in considered))
        models = [c["model"] for c in considered]
        self.assertTrue(any("Oblique" in m for m in models))
        self.assertTrue(any("m = 4" in m for m in models))
        m4_item = next(c for c in considered if "m = 4" in c["model"])
        self.assertAlmostEqual(m4_item["classical_m4_unidirectional_f_r_100khz"], 26.082793390807907, places=9)
        self.assertAlmostEqual(m4_item["classical_m4_unidirectional_f_r_400khz"], 53.36909434961731, places=9)
        self.assertIn("NOT applied", m4_item["reason"])
        self.assertIn("terminal real power", considered[3]["model"].lower())
        joined_c = " ".join(c["model"] + " " + c["reason"] for c in considered)
        self.assertIn("block_resistive_loss_w", joined_c)
        self.assertIn("open-window", joined_c)
        self.assertGreaterEqual(len(self.artifact["limitations"]), 6)
        joined_lim = " ".join(self.artifact["limitations"]).lower()
        self.assertIn("infinite-width", joined_lim)
        self.assertIn("not_released", joined_lim)
        self.assertIn("not transformer design rules", joined_lim)
        self.assertIn("block_resistive_loss_w", joined_lim)
        self.assertIn("closed magnetic window", joined_lim)

    def test_markdown_has_all_rows_and_key_caveats(self):
        md = self.md
        self.assertIn("dowell_vs_femm_multilayer_v016", md)
        self.assertIn("`COMPLETED`", md)
        self.assertIn("`NOT_RELEASED`", md)
        self.assertIn("不是变压器设计规则", md)
        self.assertIn("闭合磁窗口", md)
        self.assertIn("开放边界", md)
        self.assertIn("端口有功", md)
        self.assertIn("没有硬套 m=4", md)
        self.assertIn("斜入射", md)
        self.assertIn("开放窗口", md)
        self.assertIn(self.source_sha, md)
        self.assertIn("| case | 层 | FEMM F_R,k |", md)
        for rec in self.artifact["cases"]:
            self.assertEqual(md.count(f"| {rec['case_id']} |"), 5)  # 1 case row + 4 layer rows
        for needle in (
            "4.9784",
            "7.1008",
            "-29.89%",
            "1.8812",
            "2.3553",
            "-20.13%",
            "11.1877",
            "14.5015",
            "-22.85%",
            "4.0163",
            "4.7846",
            "-16.06%",
            "62.21%",
            "66.83%",
            "64.10%",
            "67.01%",
            "6/6",
        ):
            self.assertIn(needle, md)
        self.assertIn("## 限制", md)
        self.assertIn("## 复现", md)
        self.assertIn("python scripts/compare_multilayer_dowell_v016.py", md)

    def test_source_scan_and_default_artifacts_untouched_by_temp_run(self):
        default_paths = [p for p in (COMPARISON_JSON, COMPARISON_MD) if p.exists()]
        before = {p: _sha256_file(p) for p in [SCAN_JSON, *default_paths]}
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            out_json = tmp / "cmp.json"
            out_md = tmp / "cmp.md"
            result = compare.run_comparison(SCAN_JSON, out_json, out_md)
            self.assertEqual(len(result["cases"]), 6)
            self.assertTrue(out_json.exists() and out_md.exists())
            self.assertLessEqual(out_json.stat().st_size, compare.MAX_JSON_BYTES)
            self.assertEqual(
                json.loads(out_json.read_text(encoding="utf-8"))["provenance"]["source_scan_sha256"],
                self.source_sha,
            )
            self.assertEqual(
                json.loads(out_json.read_text(encoding="utf-8"))["provenance"]["source_scan_sha256_expected"],
                compare.EXPECTED_SOURCE_SHA256,
            )
        after = {p: _sha256_file(p) for p in [SCAN_JSON, *default_paths]}
        self.assertEqual(before, after)
        self.assertEqual(_sha256_file(SCAN_JSON), self.source_sha)


if __name__ == "__main__":
    unittest.main()
