"""Offline-first tests for the real-FEMM 2-D AC two-foil proximity model (V0.1.5).

Default run (no FEMM needed):
  * pure-function tests of ``scripts/run_femm_ac_two_foil.py`` (spec validation,
    1-D references, case plan, read-only Maxwell extraction, FEMM-vs-Maxwell/1-D
    comparison arithmetic, per-case and global gating checks, three-state status,
    failure paths with fake sessions, markdown rendering);
  * read-only re-derivation of the delivered ``two_foil_proximity_v015.json`` / ``.md``
    when present: 6 real cases x 2 foils, complex V/I, per-foil and total power
    identity, mirror symmetry, DC anchor, mesh/depth/box checks, Maxwell source
    numbers and 1-D factors recomputed, raw cleanup manifest (12 files hashed and
    deleted), untouched read-only sources, compact size limits.
Opt-in live run:
  * set ``PMDOS_RUN_FEMM_TWO_FOIL=1`` to execute the real FEMM two-foil probe in a
    temporary directory with write_artifacts=False (never touches artifacts/).
"""

from __future__ import annotations

import copy
import importlib.util
import json
import math
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.core.io import sha256_file  # noqa: E402
from planarmag.solvers.femm.adapter import femm_environment  # noqa: E402

_MOD_NAME = "pmdos_run_femm_ac_two_foil"
_SPEC = importlib.util.spec_from_file_location(_MOD_NAME, ROOT / "scripts" / "run_femm_ac_two_foil.py")
assert _SPEC is not None and _SPEC.loader is not None
two_foil = importlib.util.module_from_spec(_SPEC)
sys.modules[_MOD_NAME] = two_foil
_SPEC.loader.exec_module(two_foil)

ARTIFACT_DIR = ROOT / "artifacts" / "data_factory" / "femm_ac_probe"
ART_JSON = ARTIFACT_DIR / "two_foil_proximity_v015.json"
ART_MD = ARTIFACT_DIR / "two_foil_proximity_v015.md"
MAXWELL_SRC = ROOT / "artifacts" / "maxwell_v012" / "maxwell_3d_two_foils.json"
HEX = set("0123456789abcdef")
MAX_JSON_BYTES = 300 * 1024
MAX_MD_BYTES = 64 * 1024

SPEC = two_foil.TwoFoilSpec()
R_DC = SPEC.r_dc_per_foil_ohm  # 1.724e-8 * 0.02 / (5e-3 * 0.5e-3) = 1.3792e-4 ohm


# ---------------------------------------------------------------------------
# Synthetic records (exercise pure logic only; numbers mirror the live run)
# ---------------------------------------------------------------------------


def _synth_circuit(
    spec: "two_foil.TwoFoilSpec",
    depth_m: float,
    frequency_hz: float,
    r_ac: float,
    *,
    i_pres: float,
    p_rel: float = 1e-11,
    i_res: float = 0.0,
    blk_res: float = 1e-12,
    x_ohm: float = 0.0,
) -> dict:
    r_dc_case = spec.rho_ohm_m * depth_m / (spec.width_m * spec.thickness_m)
    if frequency_hz > 0:
        expected = 0.5 * r_ac * abs(i_pres) ** 2
        volts = complex(r_ac * i_pres, x_ohm * i_pres)
    else:
        expected = r_ac * abs(i_pres) ** 2
        volts = complex(r_ac * i_pres, 0.0)
    p_block = expected * (1.0 + p_rel)
    return {
        "prescribed_current_peak_a": i_pres,
        "current": {"re": i_pres, "im": 0.0},
        "voltage": {"re": volts.real, "im": volts.imag},
        "flux_linkage": {"re": 1e-9 * i_pres, "im": 0.0},
        "impedance": {
            "re_ohm": r_ac,
            "im_ohm": x_ohm,
            "equivalent_inductance_from_X_h": (x_ohm / (2 * math.pi * frequency_hz) if frequency_hz > 0 else None),
        },
        "losses": {
            "resistive_loss_block_integral_w": p_block,
            "expected_power_from_circuit_w": expected,
            "total_current_block_integral": {"re": i_pres * (1.0 - blk_res), "im": 0.0},
        },
        "r_dc_analytic_ohm": r_dc_case,
        "r_ac_over_r_dc": r_ac / r_dc_case,
        "checks": {
            "current_residual_rel": i_res,
            "block_current_residual_rel": blk_res,
            "power_identity_rel": abs(p_rel),
        },
    }


def _make_case(
    cid: str,
    frequency_hz: float,
    ratio: float,
    *,
    depth_m: float | None = None,
    mesh_mm: float | None = None,
    box_half: tuple[float | None, float | None] = (None, None),
    nodes: int = 1000,
    elements: int = 2000,
    r1_factor: float = 1.0,
    r2_factor: float = 1.0,
    p_rel: float = 1e-11,
    i_res: float = 0.0,
    blk_res: float = 1e-12,
    asymmetry_override: float | None = None,
    spec: "two_foil.TwoFoilSpec" = SPEC,
) -> dict:
    depth = spec.depth_m if depth_m is None else depth_m
    mesh = spec.mesh_copper_m if mesh_mm is None else mesh_mm
    bx = spec.box_half_x_m if box_half[0] is None else box_half[0]
    by = spec.box_half_y_m if box_half[1] is None else box_half[1]
    r_dc_case = spec.rho_ohm_m * depth / (spec.width_m * spec.thickness_m)
    r_mean = ratio * r_dc_case
    r1 = r_mean * r1_factor
    r2 = r_mean * r2_factor
    x = 0.55e-3 * (frequency_hz / 100e3) if frequency_hz > 0 else 0.0
    c1 = _synth_circuit(spec, depth, frequency_hz, r1, i_pres=+spec.current_peak_a, p_rel=p_rel, i_res=i_res, blk_res=blk_res, x_ohm=x)
    c2 = _synth_circuit(spec, depth, frequency_hz, r2, i_pres=-spec.current_peak_a, p_rel=p_rel, i_res=i_res, blk_res=blk_res, x_ohm=x)
    p1 = c1["losses"]["resistive_loss_block_integral_w"]
    p2 = c2["losses"]["resistive_loss_block_integral_w"]
    e1 = c1["losses"]["expected_power_from_circuit_w"]
    e2 = c2["losses"]["expected_power_from_circuit_w"]
    asym = abs(r1 - r2) / max(0.5 * (abs(r1) + abs(r2)), 1e-30) if asymmetry_override is None else asymmetry_override
    return {
        "case_id": cid,
        "frequency_hz": frequency_hz,
        "depth_m": depth,
        "air_box_mm": [2 * bx * 1e3, 2 * by * 1e3],
        "mesh_copper_mm": mesh * 1e3,
        "mesh": {"nodes": nodes, "elements": elements},
        "circuits": {spec.foil_1_circuit: c1, spec.foil_2_circuit: c2},
        "totals": {
            "power_identity_total_rel": abs((p1 + p2) - (e1 + e2)) / max(abs(e1 + e2), 1e-30),
            "foil_resistance_asymmetry_rel": asym,
            "r_ac_total_derived_series_ohm": r1 + r2,
            "resistive_block_loss_total_w": p1 + p2,
            "expected_power_from_circuits_total_w": e1 + e2,
            "r_dc_analytic_per_foil_ohm": r_dc_case,
            "r_ac_mean_per_foil_ohm": 0.5 * (r1 + r2),
            "r_ac_over_r_dc_mean_per_foil": 0.5 * (r1 + r2) / r_dc_case,
        },
    }


def _synthetic_cases() -> dict[str, dict]:
    ids = two_foil.case_ids(SPEC)
    scale = SPEC.depth_check_m / SPEC.depth_m
    return {
        ids["dc"]: _make_case(ids["dc"], 0.0, 1.0, mesh_mm=SPEC.mesh_copper_m, nodes=32600, elements=64944),
        ids["ac_lo_fine"]: _make_case(ids["ac_lo_fine"], 100e3, 1.9250, nodes=32600, elements=64944),
        ids["ac_hi_fine"]: _make_case(ids["ac_hi_fine"], 400e3, 4.0158, nodes=32600, elements=64944),
        ids["ac_hi_coarse"]: _make_case(ids["ac_hi_coarse"], 400e3, 4.0270, mesh_mm=SPEC.mesh_copper_coarse_m, nodes=15442, elements=30628),
        ids["ac_hi_depth"]: _make_case(ids["ac_hi_depth"], 400e3, 4.0158, depth_m=SPEC.depth_check_m, nodes=32600, elements=64944),
        ids["ac_hi_widebox"]: _make_case(
            ids["ac_hi_widebox"], 400e3, 4.0327, box_half=(SPEC.wide_box_half_x_m, SPEC.wide_box_half_y_m), nodes=39319, elements=78244
        ),
    }


def _synthetic_maxwell() -> dict:
    return {
        "benchmark_id": "model_B_two_parallel_foils",
        "status": "VERIFIED_LIVE",
        "r_dc_per_foil_ohm": 0.00013793103448275863,
        "current_a": 1.0,
        "amplitude_convention": "peak",
        "by_frequency": {
            100e3: {"r_ac_per_foil_ohm": 0.0002616395201, "r_dc_per_foil_ohm": 0.00013793103448275863, "r_ac_over_r_dc_per_foil": 1.8968865207249999, "total_solid_loss_w": 0.0002616395201},
            400e3: {"r_ac_per_foil_ohm": 0.0005769535579, "r_dc_per_foil_ohm": 0.00013793103448275863, "r_ac_over_r_dc_per_foil": 4.182913294775, "total_solid_loss_w": 0.0005769535579},
        },
    }


def _fake_maxwell_doc() -> dict:
    def row(f, r_dc, r_ac, ratio, one_sided):
        two_sided = 1.0 + (ratio - 1.0) * 0.5
        return {
            "frequency_hz": f,
            "r_ac_per_foil_ohm": r_ac,
            "r_dc_uniform_per_foil_ohm": r_dc,
            "r_ac_over_r_dc_per_foil": ratio,
            "raw_solid_loss_w": r_ac,
            "analytic_matching": {"field_factor_r_ac_over_r_dc": one_sided},
            "analytic_alternative_other_field_boundary": {"field_factor_r_ac_over_r_dc": two_sided},
            "error_vs_matching_analytic_pct": (ratio - one_sided) / one_sided * 100.0,
        }

    return {
        "benchmark_id": "fake_two_foils",
        "status": "VERIFIED_LIVE",
        "r_dc_uniform_single_conductor_ohm": 1.3793103448275863e-4,
        "current_a": 1.0,
        "excitation": {"amplitude_convention": "peak"},
        "model": {"material": {"conductivity_s_per_m_readback": 58.0e6}},
        "results": [row(100e3, 1.3793103448275863e-4, 0.0002616395201, 1.8968865207249999, 2.3552), row(400e3, 1.3793103448275863e-4, 0.0005769535579, 4.182913294775, 4.7843)],
    }


# ---------------------------------------------------------------------------
# Fake FEMM sessions for failure-path tests
# ---------------------------------------------------------------------------


class _FakeFemmSetupFail:
    def newdocument(self, kind):
        pass

    def mi_probdef(self, *args):
        raise RuntimeError("simulated two-foil mi_probdef failure")


class _FakeFemmAnalyzeFail:
    def newdocument(self, kind):
        pass

    def __getattr__(self, name):
        if name == "mi_analyze":
            def fail(*args):
                raise OSError("simulated two-foil solver crash")

            return fail
        if name.startswith("mi_") or name.startswith("mo_"):
            return lambda *args, **kwargs: None
        raise AttributeError(name)


class _FakeSession:
    def __init__(self, femm):
        self.femm = femm
        self._femm = femm


# ---------------------------------------------------------------------------
# Pure spec / analytic tests
# ---------------------------------------------------------------------------


class TestTwoFoilSpecAndAnalytics(unittest.TestCase):
    def test_default_spec_values(self):
        self.assertEqual(SPEC.width_m, 5.0e-3)
        self.assertEqual(SPEC.thickness_m, 0.5e-3)
        self.assertEqual(SPEC.gap_m, 0.2e-3)
        self.assertAlmostEqual(SPEC.foil_center_y_m, 0.35e-3, places=15)
        self.assertAlmostEqual(SPEC.center_to_center_m, 0.7e-3, places=15)
        self.assertEqual(SPEC.depth_m, 0.02)
        self.assertAlmostEqual(SPEC.sigma_ms_per_m, 58.0046403712, places=8)
        self.assertAlmostEqual(SPEC.r_dc_per_foil_ohm, 1.724e-8 * 0.02 / (5e-3 * 0.5e-3), places=15)
        self.assertAlmostEqual(SPEC.r_dc_per_foil_ohm, 1.3792e-4, places=12)
        self.assertAlmostEqual(SPEC.r_dc_total_ohm, 2.7584e-4, places=12)
        self.assertEqual(SPEC.foil_1_circuit, "foil_1")
        self.assertEqual(SPEC.foil_2_circuit, "foil_2")

    def test_spec_validation_rejects_bad_inputs(self):
        bad_kwargs = [
            {"gap_m": 0.0},
            {"gap_m": -1e-4},
            {"width_m": -1e-3},
            {"thickness_m": -1e-3},
            {"rho_ohm_m": float("nan")},
            {"mesh_copper_m": 0.0},
            {"mesh_copper_m": 2e-3},
            {"mesh_copper_coarse_m": 2e-3},
            {"box_half_x_m": 2.5e-3},  # no 0.1 mm clearance beyond the 5 mm foil
            {"box_half_y_m": 0.5e-3},  # half span is 0.45 mm, clearance too small
            {"wide_box_half_x_m": 10e-3},
            {"wide_box_half_y_m": 5e-3},
            {"depth_m": 0.0},
            {"current_peak_a": 0.0},
            {"ac_frequencies_hz": (0.0, 400e3)},
            {"ac_frequencies_hz": (400e3, 400e3)},
            {"ac_frequencies_hz": ()},
            {"acsolver": 2},
            {"min_angle_deg": 5.0},
            {"precision": 1.0},
            {"foil_2_circuit": "foil_1"},
            {"foil_1_circuit": "foil 1"},
        ]
        for kw in bad_kwargs:
            with self.subTest(kw=kw):
                with self.assertRaises(ValueError):
                    two_foil.TwoFoilSpec(**kw)

    def test_1d_references_are_consistent(self):
        r100 = two_foil.two_foil_1d_references(SPEC, 100e3)
        r400 = two_foil.two_foil_1d_references(SPEC, 400e3)
        # Same rho/thickness as ac_probe default: 1.724e-8, 0.5 mm
        self.assertAlmostEqual(r100["f_r_symmetric_slab"], 1.168966, places=5)
        self.assertAlmostEqual(r100["f_r_dowell_m1"], 2.355339, places=5)
        self.assertAlmostEqual(r400["f_r_symmetric_slab"], 2.355339, places=5)
        self.assertAlmostEqual(r400["f_r_dowell_m1"], 4.784565, places=5)
        self.assertAlmostEqual(r100["penetration_ratio_delta"], 2.392661, places=5)
        self.assertAlmostEqual(r400["penetration_ratio_delta"], 4.785323, places=5)
        for ref in (r100, r400):
            self.assertLess(ref["l1_layer_solver_vs_closed_form_rel"], 1e-9)
            self.assertEqual(ref["matching_reference_for_opposite_current_pair"], "single_sided_dowell_m1")
            self.assertAlmostEqual(ref["r_ac_dowell_m1_ohm"], R_DC * ref["f_r_dowell_m1"], places=15)
            self.assertAlmostEqual(ref["r_ac_symmetric_slab_ohm"], R_DC * ref["f_r_symmetric_slab"], places=15)
            self.assertLess(ref["f_r_symmetric_slab"], ref["f_r_dowell_m1"])
        # 400 kHz is 4x frequency -> skin depth halves
        self.assertAlmostEqual(r100["skin_depth_m"] / r400["skin_depth_m"], 2.0, places=9)

    def test_probe_spec_for_references_preserves_material_and_geometry(self):
        probe_spec = two_foil.probe_spec_for_references(SPEC)
        self.assertEqual(probe_spec.width_m, SPEC.width_m)
        self.assertEqual(probe_spec.thickness_m, SPEC.thickness_m)
        self.assertEqual(probe_spec.rho_ohm_m, SPEC.rho_ohm_m)
        self.assertEqual(probe_spec.current_peak_a, SPEC.current_peak_a)
        self.assertEqual(probe_spec.depth_m, SPEC.depth_m)

    def test_case_ids_and_plan(self):
        ids = two_foil.case_ids(SPEC)
        self.assertEqual(
            ids,
            {
                "dc": "dc_0hz_fine",
                "ac_lo_fine": "ac_100khz_fine",
                "ac_hi_fine": "ac_400khz_fine",
                "ac_hi_coarse": "ac_400khz_coarse",
                "ac_hi_depth": "ac_400khz_depth1m_fine",
                "ac_hi_widebox": "ac_400khz_widebox_fine",
            },
        )
        plan = two_foil.build_case_plan(SPEC)
        self.assertEqual([p["case_id"] for p in plan], list(ids.values()))
        self.assertEqual([p["frequency_hz"] for p in plan], [0.0, 100e3, 400e3, 400e3, 400e3, 400e3])
        by_id = {p["case_id"]: p for p in plan}
        self.assertAlmostEqual(by_id["ac_400khz_coarse"]["mesh_copper_m"], SPEC.mesh_copper_coarse_m)
        self.assertAlmostEqual(by_id["ac_400khz_fine"]["mesh_copper_m"], SPEC.mesh_copper_m)
        self.assertAlmostEqual(by_id["ac_400khz_depth1m_fine"]["depth_m"], SPEC.depth_check_m)
        self.assertAlmostEqual(by_id["ac_400khz_widebox_fine"]["box_half_x_m"], SPEC.wide_box_half_x_m)
        self.assertAlmostEqual(by_id["ac_400khz_widebox_fine"]["box_half_y_m"], SPEC.wide_box_half_y_m)
        # 2-D y range check: gap 0.2 mm, foil thickness 0.5 mm, centre 0.35 mm, span 0.7 mm
        self.assertAlmostEqual(SPEC.gap_m, 0.2e-3)
        self.assertAlmostEqual(SPEC.thickness_m, 0.5e-3)

    def test_extract_maxwell_two_foils(self):
        ext = two_foil.extract_maxwell_two_foils(_fake_maxwell_doc())
        self.assertEqual(ext["benchmark_id"], "fake_two_foils")
        self.assertEqual(ext["status"], "VERIFIED_LIVE")
        self.assertEqual(ext["conductivity_s_per_m"], 58.0e6)
        self.assertEqual(sorted(ext["by_frequency"]), [100e3, 400e3])
        self.assertAlmostEqual(ext["by_frequency"][100e3]["r_ac_per_foil_ohm"], 0.0002616395201, places=15)
        self.assertAlmostEqual(ext["by_frequency"][400e3]["r_ac_over_r_dc_per_foil"], 4.182913294775, places=12)
        self.assertAlmostEqual(ext["by_frequency"][400e3]["analytic_one_sided_factor"], 4.7843, places=12)
        self.assertAlmostEqual(ext["by_frequency"][400e3]["analytic_two_sided_factor"], 1.0 + (4.182913294775 - 1.0) * 0.5, places=12)


# ---------------------------------------------------------------------------
# Gating, comparison and failure-path tests
# ---------------------------------------------------------------------------


class TestTwoFoilGatingAndComparison(unittest.TestCase):
    def test_synthetic_cases_pass_all_gating(self):
        cases = _synthetic_cases()
        checks = two_foil.validate_two_foil_cases(cases, SPEC)
        self.assertEqual(len(checks), 44)
        self.assertTrue(all(c["gating"] for c in checks))
        failed = [c for c in checks if not c["passed"]]
        self.assertEqual(failed, [])
        self.assertEqual(two_foil.classify_status(checks, live_run_completed=True), two_foil.STATUS_VERIFIED)
        names = {c["name"] for c in checks}
        for required in (
            "dc_0hz_fine_per_foil_r_dc_matches_analytic",
            "ac_100khz_exceeds_dc",
            "ac_400khz_exceeds_dc",
            "r_ac_increases_with_frequency",
            "ac_400khz_mesh_noise_within_1pct",
            "ac_400khz_depth_scaling_linear",
            "ac_400khz_depth_ratio_invariant",
            "ac_400khz_wide_box_within_2pct",
        ):
            self.assertIn(required, names)

    def test_gating_failures_mark_failed(self):
        cases = _synthetic_cases()
        ids = two_foil.case_ids(SPEC)
        mutations = []

        bad = copy.deepcopy(cases)
        bad[ids["ac_hi_fine"]]["totals"]["power_identity_total_rel"] = 1e-2
        mutations.append(("total power identity", bad))

        bad = copy.deepcopy(cases)
        bad[ids["ac_hi_fine"]]["circuits"][SPEC.foil_1_circuit]["checks"]["power_identity_rel"] = 1e-3
        mutations.append(("per-foil power identity", bad))

        bad = copy.deepcopy(cases)
        bad[ids["ac_hi_fine"]]["circuits"][SPEC.foil_2_circuit]["losses"]["resistive_loss_block_integral_w"] = -1e-6
        mutations.append(("negative block loss", bad))

        bad = copy.deepcopy(cases)
        bad[ids["ac_hi_fine"]]["totals"]["foil_resistance_asymmetry_rel"] = 0.01
        mutations.append(("mirror symmetry", bad))

        bad = copy.deepcopy(cases)
        bad[ids["ac_lo_fine"]]["circuits"][SPEC.foil_1_circuit]["checks"]["current_residual_rel"] = 1e-3
        mutations.append(("circuit KCL", bad))

        bad = copy.deepcopy(cases)
        bad[ids["ac_lo_fine"]]["circuits"][SPEC.foil_1_circuit]["checks"]["block_current_residual_rel"] = 1e-3
        mutations.append(("block KCL", bad))

        bad = copy.deepcopy(cases)
        bad[ids["dc"]]["circuits"][SPEC.foil_1_circuit]["impedance"]["re_ohm"] = 0.99 * R_DC
        mutations.append(("DC anchor", bad))

        bad = copy.deepcopy(cases)
        bad[ids["ac_hi_coarse"]] = _make_case(ids["ac_hi_coarse"], 400e3, 4.0158 * 1.05, mesh_mm=SPEC.mesh_copper_coarse_m)
        mutations.append(("mesh noise", bad))

        bad = copy.deepcopy(cases)
        bad[ids["ac_hi_depth"]] = _make_case(ids["ac_hi_depth"], 400e3, 4.0158 * 1.01, depth_m=SPEC.depth_check_m)
        mutations.append(("depth scaling", bad))

        bad = copy.deepcopy(cases)
        bad[ids["ac_hi_widebox"]] = _make_case(
            ids["ac_hi_widebox"], 400e3, 4.0158 * 1.05, box_half=(SPEC.wide_box_half_x_m, SPEC.wide_box_half_y_m)
        )
        mutations.append(("wide box", bad))

        bad = copy.deepcopy(cases)
        del bad[ids["ac_hi_widebox"]]
        mutations.append(("missing case", bad))

        for label, bad_cases in mutations:
            with self.subTest(label=label):
                checks = two_foil.validate_two_foil_cases(bad_cases, SPEC)
                self.assertTrue(any(not c["passed"] for c in checks if c["gating"]), msg=label)
                self.assertEqual(two_foil.classify_status(checks, live_run_completed=True), two_foil.STATUS_FAILED, msg=label)

    def test_classification_three_states(self):
        checks = two_foil.validate_two_foil_cases(_synthetic_cases(), SPEC)
        self.assertEqual(two_foil.classify_status(checks, live_run_completed=False), two_foil.STATUS_UNVERIFIED)
        self.assertEqual(two_foil.classify_status(checks, live_run_completed=True, error="boom"), two_foil.STATUS_UNVERIFIED)
        self.assertEqual(two_foil.classify_status([], live_run_completed=True), two_foil.STATUS_UNVERIFIED)
        self.assertIn(two_foil.STATUS_VERIFIED, two_foil.ALLOWED_STATUSES)

    def test_compare_two_foil_with_synthetic_maxwell(self):
        cases = _synthetic_cases()
        comp = two_foil.compare_two_foil(cases, SPEC, _synthetic_maxwell())
        rows = comp["rows"]
        self.assertEqual([r["frequency_hz"] for r in rows], [100e3, 400e3])
        self.assertTrue(all(r["available"] for r in rows))
        r100, r400 = rows
        fr100 = r100["femm_2d_per_foil"]["r_ac_over_r_dc"]
        self.assertAlmostEqual(fr100, 1.9250, places=9)
        self.assertAlmostEqual(r100["maxwell_3d_per_foil"]["r_ac_over_r_dc"], 1.8968865207249999, places=12)
        expected_rel = (1.9250 - 1.8968865207249999) / 1.8968865207249999
        self.assertAlmostEqual(r100["femm_vs_maxwell_3d"]["r_ac_over_r_dc_rel_diff"], expected_rel, places=12)
        self.assertTrue(r100["femm_vs_maxwell_3d"]["within_10pct"])
        self.assertTrue(r400["femm_vs_maxwell_3d"]["within_10pct"])
        od = r100["one_d_reference"]
        ref = two_foil.two_foil_1d_references(SPEC, 100e3)
        self.assertAlmostEqual(od["f_r_dowell_m1"], ref["f_r_dowell_m1"], places=12)
        self.assertAlmostEqual(od["f_r_symmetric_two_sided_slab"], ref["f_r_symmetric_slab"], places=12)
        self.assertAlmostEqual(od["femm_vs_dowell_m1_rel_diff"], (1.9250 - ref["f_r_dowell_m1"]) / ref["f_r_dowell_m1"], places=12)
        self.assertAlmostEqual(od["maxwell_vs_dowell_m1_rel_diff"], (1.8968865207249999 - ref["f_r_dowell_m1"]) / ref["f_r_dowell_m1"], places=12)
        self.assertTrue(od["femm_between_1d_brackets"])
        summary = comp["summary"]
        self.assertTrue(summary["both_frequencies_available"])
        self.assertTrue(summary["both_frequencies_have_maxwell_comparison"])
        self.assertTrue(summary["within_10pct_both_frequencies"])
        self.assertLess(summary["max_abs_rel_diff_femm_vs_maxwell_r_ac_over_r_dc"], 0.10)
        self.assertIn("within the 10%", summary["conclusion"])
        self.assertIn("1.9250", summary["conclusion"])
        self.assertIn("4.0158", summary["conclusion"])

    def test_compare_two_foil_outside_10pct_and_missing_data(self):
        cases = _synthetic_cases()
        mw = copy.deepcopy(_synthetic_maxwell())
        mw["by_frequency"][100e3]["r_ac_over_r_dc_per_foil"] = 1.5  # 1.925 vs 1.5 -> +28%
        comp = two_foil.compare_two_foil(cases, SPEC, mw)
        self.assertFalse(comp["rows"][0]["femm_vs_maxwell_3d"]["within_10pct"])
        self.assertTrue(comp["rows"][1]["femm_vs_maxwell_3d"]["within_10pct"])
        self.assertFalse(comp["summary"]["within_10pct_both_frequencies"])
        self.assertIn("exceeds the 10% comparison threshold", comp["summary"]["conclusion"])

        comp_none = two_foil.compare_two_foil(cases, SPEC, None)
        self.assertFalse(comp_none["summary"]["both_frequencies_have_maxwell_comparison"])
        self.assertIn("no Maxwell 3-D per-frequency row", comp_none["summary"]["conclusion"])

        ids = two_foil.case_ids(SPEC)
        bad = copy.deepcopy(cases)
        del bad[ids["ac_hi_fine"]]
        comp_missing = two_foil.compare_two_foil(bad, SPEC, _synthetic_maxwell())
        self.assertFalse(comp_missing["rows"][1]["available"])
        self.assertFalse(comp_missing["summary"]["both_frequencies_available"])
        self.assertIn("incomplete", comp_missing["summary"]["conclusion"])

    def test_failure_paths_report_real_errors(self):
        with tempfile.TemporaryDirectory(prefix="pmdos_two_foil_") as tmp:
            with self.assertRaises(two_foil.TwoFoilFemmError) as ctx:
                two_foil.simulate_two_foil_case(SPEC, 100e3, tmp, session=_FakeSession(_FakeFemmSetupFail()), case_id="fake_setup")
            err = ctx.exception
            self.assertEqual(err.stage, "setup")
            self.assertEqual(err.case_id, "fake_setup")
            self.assertIn("simulated two-foil mi_probdef failure", str(err))
            self.assertIsInstance(err, RuntimeError)

            with self.assertRaises(two_foil.TwoFoilFemmError) as ctx2:
                two_foil.simulate_two_foil_case(SPEC, 100e3, tmp, session=_FakeSession(_FakeFemmAnalyzeFail()), case_id="fake_solve")
            err2 = ctx2.exception
            self.assertEqual(err2.stage, "analyze")
            self.assertEqual(err2.case_id, "fake_solve")
            self.assertIn("simulated two-foil solver crash", str(err2))

    def test_invalid_inputs_rejected_before_femm(self):
        with self.assertRaises(two_foil.TwoFoilFemmError) as ctx:
            two_foil.simulate_two_foil_case(SPEC, 100e3, Path(tempfile.gettempdir()) / "femm_two_foil_\u6d4b\u8bd5")
        self.assertEqual(ctx.exception.stage, "setup")
        with tempfile.TemporaryDirectory(prefix="pmdos_two_foil_") as tmp:
            with self.assertRaises(ValueError):
                two_foil.simulate_two_foil_case(SPEC, -1.0, tmp)
            with self.assertRaises(ValueError):
                two_foil.simulate_two_foil_case(SPEC, float("nan"), tmp)
            with self.assertRaises(ValueError):
                two_foil.simulate_two_foil_case(SPEC, 100e3, tmp, mesh_copper_m=0.0)
            with self.assertRaises(ValueError):
                two_foil.simulate_two_foil_case(SPEC, 100e3, tmp, box_half_x_m=2.5e-3)

    def test_render_markdown_unverified_stub_escapes_pipes(self):
        result = {
            "status": two_foil.STATUS_UNVERIFIED,
            "status_rationale": "unit-test rationale | with pipe",
            "timestamps_utc": {"finished": "2026-01-01T00:00:00+00:00", "elapsed_s": 0.1},
            "solver": {"name": "fake solver", "pyfemm_version": None},
            "model": {
                "spec": two_foil.asdict(SPEC),
                "derived": {
                    "sigma_s_per_m": SPEC.sigma_s_per_m,
                    "sigma_ms_per_m": SPEC.sigma_ms_per_m,
                    "r_dc_per_foil_ohm": SPEC.r_dc_per_foil_ohm,
                    "r_dc_total_two_foils_ohm": SPEC.r_dc_total_ohm,
                    "foil_center_y_mm": SPEC.foil_center_y_m * 1e3,
                    "center_to_center_mm": SPEC.center_to_center_m * 1e3,
                },
            },
            "cases": [],
            "errors": [{"stage": "environment", "case_id": None, "message": "fake error | detail"}],
            "maxwell_3d_comparison": {"rows": [], "summary": {}},
            "validation_checks": [
                {"name": "x|y", "gating": True, "passed": False, "value": 1.0, "limit": 2.0, "note": "|a| / |b|"}
            ],
            "raw_cleanup": {"temp_root": "T", "run_dir": "R", "files": [], "file_count": 0, "total_bytes": 0, "all_deleted": True, "tmp_root_removed": True},
            "source_artifacts_read_only": {},
            "limitations": ["limit"],
        }
        md = two_foil.render_markdown(result)
        self.assertIn("UNIT-TEST", md.upper())
        self.assertIn("x\\|y", md)
        self.assertIn("\\|a\\| / \\|b\\|", md)
        self.assertIn("fake error | detail", md)
        self.assertIn("`UNVERIFIED`", md)
        # every table row must have a consistent cell layout (escaped pipes must not split cells)
        for line in md.splitlines():
            if line.startswith("| ") and not line.startswith("|---") and "---" not in line.split("|")[1]:
                cells = line.replace("\\|", "\x00").split("|")
                self.assertEqual(len(cells), 8, msg=line)


# ---------------------------------------------------------------------------
# Read-only re-derivation of the delivered artifact
# ---------------------------------------------------------------------------


class TestTwoFoilArtifactReadOnly(unittest.TestCase):
    def setUp(self):
        if not ART_JSON.exists() or not ART_MD.exists():
            self.skipTest(f"two-foil artifact not generated yet: {ART_JSON}")
        self.data = json.loads(ART_JSON.read_text(encoding="utf-8"))
        self.spec = two_foil.TwoFoilSpec(
            **{k: (tuple(v) if k == "ac_frequencies_hz" else v) for k, v in self.data["model"]["spec"].items()}
        )
        self.cases = {c["case_id"]: c for c in self.data["cases"]}

    def test_saved_artifact_consistency(self):
        d = self.data
        self.assertEqual(d["schema_version"], "1.0")
        self.assertEqual(d["record_id"], "femm_ac_two_foil_proximity_v015")
        self.assertEqual(d["kind"], "femm_2d_ac_two_foil_proximity_vs_maxwell_3d_and_1d")
        self.assertIn(d["status"], two_foil.ALLOWED_STATUSES)
        self.assertEqual(d["status"], two_foil.STATUS_VERIFIED)
        self.assertEqual(d["errors"], [])
        self.assertEqual(d["hardware_release_status"], "NOT_RELEASED")
        self.assertEqual(d["raw_cleanup"]["status"], "deleted_after_hash_manifest")

        checks = {c["name"]: c for c in d["validation_checks"]}
        self.assertEqual(len(d["validation_checks"]), 44)
        self.assertTrue(all(c["passed"] for c in d["validation_checks"] if c["gating"]))
        failed = [c["name"] for c in d["validation_checks"] if not c["passed"]]
        self.assertEqual(failed, [])

        # ---- model / material identity ----
        spec = self.spec
        self.assertEqual(spec.width_m, 5.0e-3)
        self.assertEqual(spec.thickness_m, 0.5e-3)
        self.assertEqual(spec.gap_m, 0.2e-3)
        self.assertEqual(spec.depth_m, 0.02)
        self.assertEqual(spec.rho_ohm_m, 1.724e-8)
        derived = d["model"]["derived"]
        self.assertAlmostEqual(derived["sigma_ms_per_m"], 1.0 / 1.724e-8 / 1e6, places=9)
        self.assertAlmostEqual(derived["r_dc_per_foil_ohm"], 1.724e-8 * 0.02 / (5e-3 * 0.5e-3), places=15)
        self.assertAlmostEqual(derived["foil_center_y_mm"], 0.35, places=12)
        self.assertAlmostEqual(derived["center_to_center_mm"], 0.7, places=12)
        self.assertEqual([float(f) for f in spec.ac_frequencies_hz], [100e3, 400e3])
        ids = two_foil.case_ids(spec)
        self.assertEqual(sorted(self.cases), sorted(ids.values()))

        # ---- per-case re-derivation: complex V/I, power, KCL, non-negativity ----
        for cid, c in self.cases.items():
            depth = float(c["depth_m"])
            r_dc_case = spec.rho_ohm_m * depth / (spec.width_m * spec.thickness_m)
            self.assertAlmostEqual(c["totals"]["r_dc_analytic_per_foil_ohm"], r_dc_case, places=15, msg=cid)
            self.assertGreater(c["mesh"]["nodes"], 1000, msg=cid)
            self.assertGreater(c["mesh"]["elements"], 1000, msg=cid)
            f = float(c["frequency_hz"])
            f1 = c["circuits"][spec.foil_1_circuit]
            f2 = c["circuits"][spec.foil_2_circuit]
            self.assertAlmostEqual(f1["prescribed_current_peak_a"], +1.0, places=15, msg=cid)
            self.assertAlmostEqual(f2["prescribed_current_peak_a"], -1.0, places=15, msg=cid)
            for foil in (f1, f2):
                cur = complex(foil["current"]["re"], foil["current"]["im"])
                volts = complex(foil["voltage"]["re"], foil["voltage"]["im"])
                z = volts / cur
                self.assertAlmostEqual(z.real, foil["impedance"]["re_ohm"], delta=1e-12 + 1e-9 * abs(z.real), msg=cid)
                self.assertAlmostEqual(z.imag, foil["impedance"]["im_ohm"], delta=1e-12 + 1e-9 * abs(z.imag), msg=cid)
                self.assertAlmostEqual(abs(cur - foil["prescribed_current_peak_a"]), 0.0, places=8, msg=cid)
                self.assertGreater(z.real, 0.0, msg=cid)
                self.assertAlmostEqual(foil["r_ac_over_r_dc"], z.real / r_dc_case, delta=1e-9 + 1e-7 * (z.real / r_dc_case), msg=cid)
                if f > 0:
                    expected = 0.5 * (volts * cur.conjugate()).real
                    self.assertAlmostEqual(z.imag / (2 * math.pi * f), foil["impedance"]["equivalent_inductance_from_X_h"], places=12, msg=cid)
                else:
                    expected = (volts * cur.conjugate()).real
                    self.assertAlmostEqual(z.real, r_dc_case, places=12, msg=cid)
                    self.assertIsNone(foil["impedance"]["equivalent_inductance_from_X_h"], msg=cid)
                p_block = foil["losses"]["resistive_loss_block_integral_w"]
                self.assertGreaterEqual(p_block, 0.0, msg=cid)
                self.assertAlmostEqual(
                    expected, foil["losses"]["expected_power_from_circuit_w"], delta=1e-12 + 1e-9 * abs(expected), msg=cid
                )
                rel = abs(p_block - expected) / max(abs(expected), 1e-30)
                self.assertLess(rel, two_foil.POWER_PER_FOIL_TOL, msg=cid)
                self.assertAlmostEqual(rel, foil["checks"]["power_identity_rel"], places=6, msg=cid)
                self.assertLess(foil["checks"]["current_residual_rel"], two_foil.CURRENT_TOL, msg=cid)
                self.assertLess(foil["checks"]["block_current_residual_rel"], two_foil.BLOCK_CURRENT_TOL, msg=cid)
                blk_cur = complex(foil["losses"]["total_current_block_integral"]["re"], foil["losses"]["total_current_block_integral"]["im"])
                self.assertLess(abs(blk_cur - foil["prescribed_current_peak_a"]) / 1.0, two_foil.BLOCK_CURRENT_TOL, msg=cid)
                self.assertAlmostEqual(foil["losses"]["copper_area_m2"], 5e-3 * 0.5e-3, places=12, msg=cid)

            # totals re-derived from the per-foil numbers
            r1 = f1["impedance"]["re_ohm"]
            r2 = f2["impedance"]["re_ohm"]
            p1 = f1["losses"]["resistive_loss_block_integral_w"]
            p2 = f2["losses"]["resistive_loss_block_integral_w"]
            e1 = f1["losses"]["expected_power_from_circuit_w"]
            e2 = f2["losses"]["expected_power_from_circuit_w"]
            tot = c["totals"]
            self.assertAlmostEqual(tot["r_ac_mean_per_foil_ohm"], 0.5 * (r1 + r2), places=15, msg=cid)
            self.assertAlmostEqual(tot["r_ac_total_derived_series_ohm"], r1 + r2, places=15, msg=cid)
            self.assertAlmostEqual(tot["r_ac_over_r_dc_mean_per_foil"], 0.5 * (r1 + r2) / r_dc_case, places=10, msg=cid)
            self.assertAlmostEqual(tot["resistive_block_loss_total_w"], p1 + p2, places=15, msg=cid)
            self.assertAlmostEqual(tot["expected_power_from_circuits_total_w"], e1 + e2, places=15, msg=cid)
            self.assertAlmostEqual(tot["power_identity_total_rel"], abs((p1 + p2) - (e1 + e2)) / abs(e1 + e2), places=9, msg=cid)
            self.assertLess(tot["power_identity_total_rel"], two_foil.POWER_TOTAL_TOL, msg=cid)
            self.assertAlmostEqual(tot["foil_resistance_asymmetry_rel"], abs(r1 - r2) / (0.5 * (abs(r1) + abs(r2))), places=9, msg=cid)
            self.assertLess(tot["foil_resistance_asymmetry_rel"], two_foil.SYMMETRY_TOL, msg=cid)
            net_i = complex(tot["net_circuit_current_sum"]["re"], tot["net_circuit_current_sum"]["im"])
            self.assertAlmostEqual(abs(net_i), 0.0, places=8, msg=cid)

        # ---- frequency / mesh / depth / box relations re-derived ----
        dc = self.cases[ids["dc"]]
        lo = self.cases[ids["ac_lo_fine"]]
        hi = self.cases[ids["ac_hi_fine"]]
        coarse = self.cases[ids["ac_hi_coarse"]]
        deep = self.cases[ids["ac_hi_depth"]]
        wide = self.cases[ids["ac_hi_widebox"]]

        def ratio(c):
            return float(c["totals"]["r_ac_over_r_dc_mean_per_foil"])

        self.assertAlmostEqual(ratio(dc), 1.0, places=9)
        self.assertGreater(ratio(lo), 1.001)
        self.assertGreater(ratio(hi), ratio(lo))
        self.assertAlmostEqual(ratio(lo), float(lo["totals"]["r_ac_mean_per_foil_ohm"]) / (spec.rho_ohm_m * 0.02 / (spec.width_m * spec.thickness_m)), places=9)
        mesh_rel = abs(ratio(coarse) - ratio(hi)) / ratio(hi)
        self.assertAlmostEqual(mesh_rel, checks["ac_400khz_mesh_noise_within_1pct"]["value"], places=9)
        self.assertLess(mesh_rel, two_foil.MESH_NOISE_TOL)
        self.assertAlmostEqual(float(deep["depth_m"]), spec.depth_check_m)
        self.assertAlmostEqual(ratio(deep), ratio(hi), places=9)  # depth-invariant ratio
        scale = float(deep["depth_m"]) / float(hi["depth_m"])
        self.assertAlmostEqual(
            float(deep["totals"]["r_ac_mean_per_foil_ohm"]),
            scale * float(hi["totals"]["r_ac_mean_per_foil_ohm"]),
            delta=1e-12 + 1e-7 * float(deep["totals"]["r_ac_mean_per_foil_ohm"]),
        )
        self.assertAlmostEqual(checks["ac_400khz_depth_scaling_linear"]["value"], 0.0, places=9)
        box_rel = (ratio(wide) - ratio(hi)) / ratio(hi)
        self.assertAlmostEqual(box_rel, checks["ac_400khz_wide_box_within_2pct"]["value"], places=9)
        self.assertLess(abs(box_rel), two_foil.BOX_SENSITIVITY_TOL)
        self.assertEqual(wide["air_box_mm"], [60.0, 40.0])
        self.assertEqual(hi["air_box_mm"], [30.0, 20.0])

        # ---- comparison vs Maxwell 3-D and 1-D references ----
        self.assertTrue(MAXWELL_SRC.exists())
        maxwell_doc = json.loads(MAXWELL_SRC.read_text(encoding="utf-8"))
        mw_by_f = {float(r["frequency_hz"]): r for r in maxwell_doc["results"]}
        comp = d["maxwell_3d_comparison"]
        rows = comp["rows"]
        self.assertEqual([float(r["frequency_hz"]) for r in rows], [100e3, 400e3])
        for r in rows:
            f = float(r["frequency_hz"])
            cid = r["femm_case_id"]
            self.assertIn(cid, self.cases)
            fr = ratio(self.cases[cid])
            self.assertAlmostEqual(r["femm_2d_per_foil"]["r_ac_over_r_dc"], fr, places=12)
            r1 = self.cases[cid]["circuits"][spec.foil_1_circuit]["impedance"]["re_ohm"]
            r2 = self.cases[cid]["circuits"][spec.foil_2_circuit]["impedance"]["re_ohm"]
            self.assertAlmostEqual(r["femm_2d_per_foil"]["r_ac_foil_1_ohm"], r1, places=15)
            self.assertAlmostEqual(r["femm_2d_per_foil"]["r_ac_foil_2_ohm"], r2, places=15)
            self.assertAlmostEqual(r["femm_2d_per_foil"]["r_ac_mean_ohm"], 0.5 * (r1 + r2), places=15)
            ref = two_foil.two_foil_1d_references(spec, f)
            od = r["one_d_reference"]
            self.assertAlmostEqual(od["f_r_dowell_m1"], ref["f_r_dowell_m1"], places=12)
            self.assertAlmostEqual(od["f_r_symmetric_two_sided_slab"], ref["f_r_symmetric_slab"], places=12)
            self.assertAlmostEqual(od["f_r_symmetric_slab_layer_solver"], ref["f_r_symmetric_slab_layer_solver"], places=12)
            self.assertLess(od["f_r_symmetric_slab_layer_solver_rel_diff"], 1e-9)
            self.assertAlmostEqual(od["femm_vs_dowell_m1_rel_diff"], (fr - ref["f_r_dowell_m1"]) / ref["f_r_dowell_m1"], places=12)
            self.assertAlmostEqual(od["femm_vs_symmetric_slab_rel_diff"], (fr - ref["f_r_symmetric_slab"]) / ref["f_r_symmetric_slab"], places=12)
            self.assertTrue(od["femm_between_1d_brackets"])

            m = mw_by_f[f]
            self.assertAlmostEqual(r["maxwell_3d_per_foil"]["r_ac_over_r_dc"], float(m["r_ac_over_r_dc_per_foil"]), places=12)
            self.assertAlmostEqual(r["maxwell_3d_per_foil"]["r_ac_ohm"], float(m["r_ac_per_foil_ohm"]), places=15)
            fx = r["femm_vs_maxwell_3d"]
            mw_ratio = float(m["r_ac_over_r_dc_per_foil"])
            self.assertAlmostEqual(fx["r_ac_over_r_dc_rel_diff"], (fr - mw_ratio) / mw_ratio, places=12)
            self.assertAlmostEqual(fx["r_ac_ohm_rel_diff"], (0.5 * (r1 + r2) - float(m["r_ac_per_foil_ohm"])) / float(m["r_ac_per_foil_ohm"]), places=12)
            self.assertEqual(fx["within_10pct"], abs(fx["r_ac_over_r_dc_rel_diff"]) <= two_foil.MAXWELL_AGREE_TOL)
            self.assertTrue(fx["within_10pct"])
            self.assertLessEqual(abs(fx["r_ac_over_r_dc_rel_diff"]), 0.10)
            self.assertAlmostEqual(od["maxwell_vs_dowell_m1_rel_diff"], (mw_ratio - ref["f_r_dowell_m1"]) / ref["f_r_dowell_m1"], places=12)
            self.assertAlmostEqual(od["maxwell_vs_symmetric_slab_rel_diff"], (mw_ratio - ref["f_r_symmetric_slab"]) / ref["f_r_symmetric_slab"], places=12)
            self.assertIn("FEMM 2-D", r["interpretation"])
        summary = comp["summary"]
        self.assertTrue(summary["both_frequencies_available"])
        self.assertTrue(summary["both_frequencies_have_maxwell_comparison"])
        self.assertTrue(summary["within_10pct_both_frequencies"])
        self.assertLessEqual(summary["max_abs_rel_diff_femm_vs_maxwell_r_ac_over_r_dc"], 0.10)
        self.assertAlmostEqual(
            summary["max_abs_rel_diff_femm_vs_maxwell_r_ac_over_r_dc"],
            max(abs(r["femm_vs_maxwell_3d"]["r_ac_over_r_dc_rel_diff"]) for r in rows),
            places=12,
        )
        self.assertAlmostEqual(
            summary["max_abs_rel_diff_femm_vs_dowell_m1"],
            max(abs(r["one_d_reference"]["femm_vs_dowell_m1_rel_diff"]) for r in rows),
            places=12,
        )
        self.assertIn("within the 10%", summary["conclusion"])
        # one_d_references block matches the pure helper too
        for f in (100e3, 400e3):
            key = f"{f / 1e3:g}_khz"
            self.assertIn(key, d["one_d_references"])
            ref = two_foil.two_foil_1d_references(spec, f)
            self.assertAlmostEqual(d["one_d_references"][key]["f_r_dowell_m1"], ref["f_r_dowell_m1"], places=12)
            self.assertAlmostEqual(d["one_d_references"][key]["f_r_symmetric_slab"], ref["f_r_symmetric_slab"], places=12)
            self.assertLess(d["one_d_references"][key]["l1_layer_solver_vs_closed_form_rel"], 1e-9)

        # ---- read-only sources untouched ----
        for key, meta in d["source_artifacts_read_only"].items():
            self.assertTrue(meta["exists"], msg=key)
            self.assertTrue(meta["unchanged"], msg=key)
            self.assertIsNotNone(meta["sha256_before"])
            self.assertEqual(len(meta["sha256_before"]), 64, msg=key)
            self.assertTrue(set(meta["sha256_before"]) <= HEX, msg=key)
            self.assertEqual(meta["sha256_before"], meta["sha256_after"], msg=key)
            p = ROOT / meta["path"]
            self.assertTrue(p.exists(), msg=key)
            # Hash was recorded on Windows (CRLF checkout); Linux git checkout is LF.
            # Accept raw or equivalent LF/CRLF forms of the tracked JSON source.
            import hashlib

            raw = p.read_bytes()
            lf = raw.replace(b"\r\n", b"\n")
            crlf = lf.replace(b"\n", b"\r\n")
            variants = {hashlib.sha256(b).hexdigest() for b in (raw, lf, crlf)}
            self.assertIn(meta["sha256_after"], variants, msg=key)
        self.assertEqual(
            d["source_artifacts_read_only"]["maxwell_two_foils"]["sha256_after"],
            comp["maxwell_source"]["sha256"],
        )

        # ---- raw cleanup manifest ----
        raw = d["raw_cleanup"]
        self.assertTrue(raw["all_deleted"])
        self.assertEqual(raw["file_count"], 12)
        self.assertEqual(len(raw["files"]), 12)
        self.assertEqual(raw["total_bytes"], sum(f["bytes"] for f in raw["files"]))
        self.assertGreater(raw["total_bytes"], 1_000_000)
        self.assertEqual(
            {Path(f["relative_path"]).name for f in raw["files"]},
            {f"{cid}{ext}" for cid in self.cases for ext in (".fem", ".ans")},
        )
        self.assertEqual({Path(f["relative_path"]).suffix for f in raw["files"]}, {".fem", ".ans"})
        for f in raw["files"]:
            self.assertEqual(Path(f["relative_path"]).name, f["relative_path"])
            self.assertTrue(f["deleted"], msg=f["relative_path"])
            self.assertGreater(f["bytes"], 0, msg=f["relative_path"])
            self.assertEqual(len(f["sha256"]), 64, msg=f["relative_path"])
            self.assertTrue(set(f["sha256"]) <= HEX, msg=f["relative_path"])
        self.assertTrue(raw["tmp_root_removed"])
        self.assertFalse(raw["tmp_root_exists_after_cleanup"])
        self.assertFalse(Path(raw["run_dir"]).exists())
        self.assertFalse(Path(raw["temp_root"]).exists())

        # ---- repository stays compact, no raw files in artifacts/ ----
        leftovers = [p.name for p in ARTIFACT_DIR.iterdir() if p.suffix.lower() in (".fem", ".ans")]
        self.assertEqual(leftovers, [])
        self.assertLess(ART_JSON.stat().st_size, MAX_JSON_BYTES)
        self.assertLess(ART_MD.stat().st_size, MAX_MD_BYTES)
        self.assertGreater(ART_JSON.stat().st_size, 10_000)

    def test_saved_markdown_matches_json(self):
        d = self.data
        md = ART_MD.read_text(encoding="utf-8")
        self.assertIn(f"`{d['status']}`", md)
        self.assertIn("two_foil_proximity_v015.json", md)
        self.assertIn(f"全部删除：`{d['raw_cleanup']['all_deleted']}`", md)
        for c in d["cases"]:
            self.assertIn(c["case_id"], md)
        for f in d["raw_cleanup"]["files"]:
            self.assertIn(f["sha256"], md)
        for r in d["maxwell_3d_comparison"]["rows"]:
            self.assertIn(f"{r['femm_2d_per_foil']['r_ac_over_r_dc']:.4f}", md)
            self.assertIn(f"{r['femm_vs_maxwell_3d']['r_ac_over_r_dc_rel_diff'] * 100:+.2f}%", md)
        for meta in d["source_artifacts_read_only"].values():
            self.assertIn(meta["sha256_before"], md)
        self.assertIn(d["maxwell_3d_comparison"]["summary"]["conclusion"], md)
        # every markdown table row must have a consistent, escaped cell layout
        for line in md.splitlines():
            if line.startswith("| ") and not line.startswith("|---") and "---" not in line.split("|")[1]:
                cells = line.replace("\\|", "\x00").split("|")
                self.assertGreaterEqual(len(cells), 4, msg=line)


# ---------------------------------------------------------------------------
# Opt-in real FEMM run (never writes artifacts/, temp only)
# ---------------------------------------------------------------------------


@unittest.skipUnless(os.environ.get("PMDOS_RUN_FEMM_TWO_FOIL") == "1", "set PMDOS_RUN_FEMM_TWO_FOIL=1 to run the real FEMM two-foil probe")
class TestFemmTwoFoilLiveOptIn(unittest.TestCase):
    def test_real_femm_two_foil_runs_in_temp_only(self):
        env = femm_environment()
        if not env.get("available"):
            self.skipTest(f"FEMM/pyfemm unavailable: {env.get('error')}")
        base = two_foil.DEFAULT_TEMP_ROOT.parent
        base.mkdir(parents=True, exist_ok=True)
        run_tmp = Path(tempfile.mkdtemp(prefix="optin_two_foil_", dir=str(base)))
        try:
            before = sorted(p.name for p in ARTIFACT_DIR.iterdir()) if ARTIFACT_DIR.exists() else []
            res = two_foil.run_two_foil_probe(temp_root=run_tmp, artifacts_dir=None, write_artifacts=False)
            self.assertEqual(res["status"], two_foil.STATUS_VERIFIED, res.get("errors"))
            self.assertEqual(res["errors"], [])
            self.assertEqual(len(res["cases"]), 6)
            self.assertEqual(len(res["validation_checks"]), 44)
            self.assertTrue(all(c["passed"] for c in res["validation_checks"] if c["gating"]))
            self.assertTrue(res["raw_cleanup"]["all_deleted"])
            self.assertEqual(res["raw_cleanup"]["file_count"], 12)
            self.assertFalse(res["raw_cleanup"]["tmp_root_exists_after_cleanup"])
            self.assertFalse(Path(res["raw_cleanup"]["run_dir"]).exists())
            self.assertEqual(res["artifacts_written"], {"json": None, "md": None})
            ids = two_foil.case_ids(SPEC)
            cases = {c["case_id"]: c for c in res["cases"]}
            self.assertEqual(sorted(cases), sorted(ids.values()))
            for c in cases.values():
                f1 = c["circuits"][SPEC.foil_1_circuit]
                f2 = c["circuits"][SPEC.foil_2_circuit]
                self.assertAlmostEqual(f1["prescribed_current_peak_a"], +1.0)
                self.assertAlmostEqual(f2["prescribed_current_peak_a"], -1.0)
                self.assertGreater(f1["impedance"]["re_ohm"], 0.0)
                self.assertGreater(f2["impedance"]["re_ohm"], 0.0)
            comp = res["maxwell_3d_comparison"]
            self.assertTrue(comp["summary"]["both_frequencies_have_maxwell_comparison"])
            self.assertTrue(comp["summary"]["within_10pct_both_frequencies"])
            for key, meta in res["source_artifacts_read_only"].items():
                self.assertTrue(meta["unchanged"], msg=key)
            after = sorted(p.name for p in ARTIFACT_DIR.iterdir()) if ARTIFACT_DIR.exists() else []
            self.assertEqual(before, after)  # live test never writes into artifacts/
        finally:
            shutil.rmtree(run_tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
