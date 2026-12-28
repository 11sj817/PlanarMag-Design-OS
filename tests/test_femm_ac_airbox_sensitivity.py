"""Offline-first tests for the real-FEMM 2-D AC single-foil air-box sensitivity study (V0.1.5).

Default run (no FEMM needed):
  * pure-function tests of ``scripts/run_femm_ac_airbox_sensitivity.py`` (box/case
    config validation, plan/pair metadata, spec construction, per-solve gating checks,
    relative-change arithmetic, box-change aggregation, width-trend coverage, thresholds,
    four-state status classification);
  * read-only re-derivation of the delivered ``airbox_sensitivity_v015.json`` / ``.md``
    when present: 4 cases x 3 boxes = 12 real solves, standard-box re-solve vs v014,
    expanded/extra-large box deltas, width-trend robustness, checks, mesh, cleanup
    manifest (size/SHA-256, deleted flags), untouched ``foil_scan_v014.json/.md``,
    compact size limits and Markdown/JSON consistency.
Opt-in live run:
  * set ``PMDOS_RUN_FEMM_AC_AIRBOX=1`` to execute two real FEMM solves (one case in the
    30x20 and 60x40 boxes) in a temporary directory with write_artifacts=False (never
    touches artifacts/).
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

from planarmag.core.constants import COPPER_RHO_20_OHM_M  # noqa: E402
from planarmag.solvers.femm.ac_probe import (  # noqa: E402
    FemmAcFoilSpec,
    ac_reference_factors,
)
from planarmag.solvers.femm.adapter import femm_environment  # noqa: E402

_MOD_NAME = "pmdos_run_femm_ac_airbox_sensitivity"
_SPEC = importlib.util.spec_from_file_location(_MOD_NAME, ROOT / "scripts" / "run_femm_ac_airbox_sensitivity.py")
assert _SPEC is not None and _SPEC.loader is not None
airbox = importlib.util.module_from_spec(_SPEC)
sys.modules[_MOD_NAME] = airbox
_SPEC.loader.exec_module(airbox)

ARTIFACT_DIR = ROOT / "artifacts" / "data_factory" / "femm_ac_probe"
STUDY_JSON = ARTIFACT_DIR / "airbox_sensitivity_v015.json"
STUDY_MD = ARTIFACT_DIR / "airbox_sensitivity_v015.md"
V014_JSON = ARTIFACT_DIR / "foil_scan_v014.json"
V014_MD = ARTIFACT_DIR / "foil_scan_v014.md"
HEX = set("0123456789abcdef")
MAX_JSON_BYTES = 200 * 1024
MAX_MD_BYTES = 64 * 1024

DEFAULT_CASE_IDS = [
    "w5mm_t0p5mm_f400khz",
    "w20mm_t0p5mm_f400khz",
    "w5mm_t0p5mm_f100khz",
    "w20mm_t0p5mm_f100khz",
]
V014_RATIOS = {
    "w5mm_t0p5mm_f400khz": 3.3573466353818073,
    "w20mm_t0p5mm_f400khz": 4.137948922564783,
    "w5mm_t0p5mm_f100khz": 1.7642073924877075,
    "w20mm_t0p5mm_f100khz": 2.1149116823050575,
}


def _cfg() -> "airbox.AirboxStudyConfig":
    return airbox.AirboxStudyConfig()


def _synthetic_rec(r_ac_ohm: float, *, block_current: complex = 1.0 + 0j, i_res: float = 0.0, p_res: float = 1e-10) -> dict:
    """Minimal simulate_ac_foil_case() result consumed by build_run_record."""
    return {
        "impedance": {"re_ohm": r_ac_ohm, "im_ohm": 0.2},
        "circuit": {"current": {"re": 1.0, "im": 0.0}},
        "losses": {
            "total_current_block_integral": {"re": block_current.real, "im": block_current.imag},
            "resistive_loss_block_integral_w": 0.5 * r_ac_ohm,
            "expected_power_from_circuit_w": 0.5 * r_ac_ohm,
        },
        "checks": {"current_residual_rel": i_res, "power_identity_rel": p_res},
        "mesh": {"nodes": 1234, "elements": 2345},
        "mesh_copper_mm": 0.02,
        "mesh_air_mm": 0.5,
        "timings_s": {"setup": 0.01, "solve": 0.02, "total": 0.03},
    }


def _good_run(case: dict, box: "airbox.AirBoxSpec", cfg: "airbox.AirboxStudyConfig", ratio: float) -> dict:
    spec = airbox.spec_for_case(cfg, case, box)
    r_dc = spec.r_dc_analytic_ohm
    rec = _synthetic_rec(ratio * r_dc, block_current=1.0 + 1e-12j)
    return airbox.build_run_record(case, box, rec, spec)


def _synthetic_v014_entry(case: dict, cfg: "airbox.AirboxStudyConfig", ratio: float) -> dict:
    std_box = cfg.boxes[0]
    r_dc = airbox.spec_for_case(cfg, case, std_box).r_dc_analytic_ohm
    return {
        "solved": True,
        "r_dc_ohm": r_dc,
        "r_ac_ohm": ratio * r_dc,
        "x_ohm": 0.2,
        "r_ac_over_r_dc": ratio,
        "mesh": {"nodes": 1234, "elements": 2345},
        "mesh_copper_mm": 0.02,
        "one_d": {},
    }


def _make_cases(box_ratios: dict[str, dict[str, float | None]]) -> list[dict]:
    """Build case records for all default cases; ratio None or missing box key => skipped/failed run."""
    cfg = _cfg()
    plan = airbox.plan_cases(cfg.cases)
    cases = []
    for p in plan:
        cid = p["case_id"]
        runs: dict[str, dict] = {}
        for box in cfg.boxes:
            if box.box_id not in box_ratios:
                continue
            val = box_ratios[box.box_id].get(cid)
            if val is None:
                runs[box.box_id] = airbox.failed_run_record(p, box, "analyze", "simulated failure")
            else:
                runs[box.box_id] = _good_run(p, box, cfg, float(val))
        v014_entry = _synthetic_v014_entry(p, cfg, V014_RATIOS[cid])
        cases.append(airbox.build_case_record(p, runs, v014_entry, cfg.boxes))
    return cases


def _robust_ratios() -> dict[str, dict[str, float]]:
    return {
        "box30x20": dict(V014_RATIOS),
        "box60x40": {
            "w5mm_t0p5mm_f400khz": 3.3573466353818073 * 1.008,
            "w20mm_t0p5mm_f400khz": 4.137948922564783 * 0.996,
            "w5mm_t0p5mm_f100khz": 1.7642073924877075 * 1.0075,
            "w20mm_t0p5mm_f100khz": 2.1149116823050575 * 0.998,
        },
        "box80x50": {
            "w5mm_t0p5mm_f400khz": 3.3573466353818073 * 1.0085,
            "w20mm_t0p5mm_f400khz": 4.137948922564783 * 1.002,
            "w5mm_t0p5mm_f100khz": 1.7642073924877075 * 1.0085,
            "w20mm_t0p5mm_f100khz": 2.1149116823050575 * 1.0045,
        },
    }


class TestAirboxConfigAndPlan(unittest.TestCase):
    def test_default_config_boxes_and_plan(self):
        cfg = _cfg()
        self.assertEqual(cfg.mesh_copper_mm, 0.02)
        self.assertEqual(cfg.mesh_air_mm, 0.5)
        self.assertEqual(cfg.depth_m, 1.0)
        self.assertEqual(cfg.current_peak_a, 1.0)
        self.assertEqual(cfg.rho_ohm_m, COPPER_RHO_20_OHM_M)
        self.assertEqual(cfg.temperature_c, 20.0)
        self.assertEqual(cfg.time_budget_s, 180.0)
        self.assertEqual(len(cfg.cases), 4)
        self.assertEqual(len(cfg.boxes), 3)
        boxes = [(b.box_id, b.role, b.width_mm, b.height_mm) for b in cfg.boxes]
        self.assertEqual(
            boxes,
            [
                ("box30x20", "standard", 30.0, 20.0),
                ("box60x40", "expanded", 60.0, 40.0),
                ("box80x50", "extra_large", 80.0, 50.0),
            ],
        )
        self.assertAlmostEqual(cfg.boxes[0].half_x_m, 15.0e-3, places=12)
        self.assertAlmostEqual(cfg.boxes[0].half_y_m, 10.0e-3, places=12)
        plan = airbox.plan_cases(cfg.cases)
        self.assertEqual([p["case_id"] for p in plan], DEFAULT_CASE_IDS)
        self.assertEqual(len({p["case_id"] for p in plan}), 4)
        for p in plan:
            self.assertEqual(p["case_id"], airbox.case_id_for(p["width_mm"], p["thickness_mm"], p["frequency_khz"]))
            self.assertAlmostEqual(p["width_m"], p["width_mm"] * 1e-3, places=15)
            self.assertAlmostEqual(p["thickness_m"], p["thickness_mm"] * 1e-3, places=15)
            self.assertAlmostEqual(p["frequency_hz"], p["frequency_khz"] * 1e3, places=9)
            self.assertEqual(p["width_group_size"], 2)
        self.assertEqual(
            {p["case_id"]: (p["width_group_key"], p["width_role"], p["width_order_index"]) for p in plan},
            {
                "w5mm_t0p5mm_f400khz": ("t0p5_f400khz", "narrow", 0),
                "w20mm_t0p5mm_f400khz": ("t0p5_f400khz", "wide", 1),
                "w5mm_t0p5mm_f100khz": ("t0p5_f100khz", "narrow", 0),
                "w20mm_t0p5mm_f100khz": ("t0p5_f100khz", "wide", 1),
            },
        )
        self.assertEqual(airbox.expected_width_pair_count(plan), 2)
        self.assertEqual(airbox.case_id_for(5.0, 0.5, 400.0), "w5mm_t0p5mm_f400khz")
        self.assertEqual(airbox.case_id_for(20.0, 0.1, 100.0), "w20mm_t0p1mm_f100khz")
        self.assertEqual(airbox.solve_tag("w5mm_t0p5mm_f400khz", "box60x40"), "w5mm_t0p5mm_f400khz__box60x40")
        self.assertEqual(airbox._safe_tag(airbox.solve_tag("w5mm_t0p5mm_f400khz", "box60x40")), "w5mm_t0p5mm_f400khz__box60x40")

    def test_spec_for_case_uses_box_and_shared_settings(self):
        cfg = _cfg()
        plan = airbox.plan_cases(cfg.cases)
        for p in plan:
            for box in cfg.boxes:
                spec = airbox.spec_for_case(cfg, p, box)
                self.assertIsInstance(spec, FemmAcFoilSpec)
                self.assertAlmostEqual(spec.width_m, p["width_m"])
                self.assertAlmostEqual(spec.thickness_m, p["thickness_m"])
                self.assertAlmostEqual(spec.box_half_x_m, box.width_mm * 0.5e-3, places=12)
                self.assertAlmostEqual(spec.box_half_y_m, box.height_mm * 0.5e-3, places=12)
                self.assertAlmostEqual(spec.mesh_copper_m, 0.02e-3, places=15)
                self.assertAlmostEqual(spec.mesh_copper_coarse_m, 0.02e-3, places=15)
                self.assertAlmostEqual(spec.mesh_air_m, 0.5e-3, places=15)
                self.assertAlmostEqual(spec.depth_m, 1.0)
                self.assertAlmostEqual(spec.rho_ohm_m, COPPER_RHO_20_OHM_M)
                self.assertEqual(spec.current_peak_a, 1.0)
                self.assertEqual(spec.ac_frequencies_hz, (p["frequency_hz"],))
                expected_rdc = COPPER_RHO_20_OHM_M * 1.0 / (spec.width_m * spec.thickness_m)
                self.assertAlmostEqual(spec.r_dc_analytic_ohm, expected_rdc, places=15)
                self.assertAlmostEqual(spec.sigma_ms_per_m, 1.0 / COPPER_RHO_20_OHM_M / 1e6, places=9)
        # lateral clearance in the standard box: 12.5 mm for w=5, 5 mm for w=20; expanded: 27.5 / 20 mm
        spec_w5_std = airbox.spec_for_case(cfg, plan[0], cfg.boxes[0])
        spec_w20_std = airbox.spec_for_case(cfg, plan[1], cfg.boxes[0])
        spec_w20_exp = airbox.spec_for_case(cfg, plan[1], cfg.boxes[1])
        self.assertAlmostEqual((spec_w5_std.box_half_x_m - 0.5 * spec_w5_std.width_m) * 1e3, 12.5, places=12)
        self.assertAlmostEqual((spec_w20_std.box_half_x_m - 0.5 * spec_w20_std.width_m) * 1e3, 5.0, places=12)
        self.assertAlmostEqual((spec_w20_exp.box_half_x_m - 0.5 * spec_w20_exp.width_m) * 1e3, 20.0, places=12)

    def test_config_validation_rejects_bad_inputs(self):
        B = airbox.AirBoxSpec
        ok_std = B("box30x20", 30.0, 20.0, "standard")
        ok_exp = B("box60x40", 60.0, 40.0, "expanded")
        # AirBoxSpec / box id
        with self.assertRaises(ValueError):
            B("box30x20", 0.0, 20.0, "standard")
        with self.assertRaises(ValueError):
            B("bad id", 30.0, 20.0, "standard")
        with self.assertRaises(ValueError):
            B("box30x20", 30.0, 20.0, "huge")
        # invalid case lists / triples / duplicates
        with self.assertRaises(ValueError):
            airbox.AirboxStudyConfig(cases=())
        with self.assertRaises(ValueError):
            airbox.AirboxStudyConfig(cases=((5.0, 0.5),))
        with self.assertRaises(ValueError):
            airbox.AirboxStudyConfig(cases=((-5.0, 0.5, 100.0), (20.0, 0.5, 100.0)))
        with self.assertRaises(ValueError):
            airbox.AirboxStudyConfig(cases=((5.0, 0.5, 100.0), (5.0, 0.5, 100.0)))
        # invalid box lists / roles
        with self.assertRaises(ValueError):
            airbox.AirboxStudyConfig(boxes=(ok_std,))
        with self.assertRaises(ValueError):
            airbox.AirboxStudyConfig(boxes=(ok_std, B("box30x20", 40.0, 40.0, "expanded")))
        with self.assertRaises(ValueError):
            airbox.AirboxStudyConfig(boxes=(ok_std, B("box60x40", 30.0, 20.0, "expanded")))
        with self.assertRaises(ValueError):
            airbox.AirboxStudyConfig(boxes=(ok_exp, B("box30x20", 30.0, 20.0, "standard")))
        with self.assertRaises(ValueError):
            airbox.AirboxStudyConfig(boxes=(ok_std, B("box40x30", 40.0, 30.0, "extra_large")))
        with self.assertRaises(ValueError):
            airbox.AirboxStudyConfig(boxes=(ok_std, ok_exp, B("box80x50", 80.0, 50.0, "expanded")))
        # mesh / temperature / time budget / clearance
        with self.assertRaises(ValueError):
            airbox.AirboxStudyConfig(mesh_copper_mm=0.6)  # thicker than the 0.5 mm foil
        with self.assertRaises(ValueError):
            airbox.AirboxStudyConfig(mesh_air_mm=0.0)
        with self.assertRaises(ValueError):
            airbox.AirboxStudyConfig(temperature_c=80.0)  # rho fixed at 20 degC
        with self.assertRaises(ValueError):
            airbox.AirboxStudyConfig(time_budget_s=0.0)
        with self.assertRaises(ValueError):
            airbox.AirboxStudyConfig(boxes=(B("box20x20", 20.0, 20.0, "standard"), B("box60x40", 60.0, 40.0, "expanded")))
        with self.assertRaises(ValueError):
            airbox.AirboxStudyConfig(boxes=(B("box30x0p6", 30.0, 0.6, "standard"), B("box60x40", 60.0, 40.0, "expanded")))
        ok = airbox.AirboxStudyConfig(time_budget_s=None)
        self.assertIsNone(ok.time_budget_s)
        logs = airbox.AirboxStudyConfig(
            boxes=(B("box30x20", 30.0, 20.0, "standard"), B("box37x27", 37.0, 27.0, "expanded")),
            time_budget_s=None,
        )
        self.assertEqual(len(logs.boxes), 2)

    def test_parse_helpers(self):
        self.assertEqual(airbox._parse_cases("5:0.5:400, 20:0.5:400"), ((5.0, 0.5, 400.0), (20.0, 0.5, 400.0)))
        with self.assertRaises(ValueError):
            airbox._parse_cases("")
        with self.assertRaises(ValueError):
            airbox._parse_cases("5:0.5")
        with self.assertRaises(ValueError):
            airbox._parse_cases("5:abc:400")
        boxes = airbox._parse_boxes("30x20,60x40,80x50")
        self.assertEqual([(b.box_id, b.role, b.width_mm, b.height_mm) for b in boxes], [
            ("box30x20", "standard", 30.0, 20.0),
            ("box60x40", "expanded", 60.0, 40.0),
            ("box80x50", "extra_large", 80.0, 50.0),
        ])
        self.assertEqual([b.box_id for b in airbox._parse_boxes("30\u00d720, 60\u00d740")], ["box30x20", "box60x40"])
        with self.assertRaises(ValueError):
            airbox._parse_boxes("30x20")
        with self.assertRaises(ValueError):
            airbox._parse_boxes("30x20,60x40,80x50,100x60")
        with self.assertRaises(ValueError):
            airbox._parse_boxes("30,60x40")


class TestPureRecordsAndSummary(unittest.TestCase):
    def test_evaluate_run_checks_pass_and_fail(self):
        ok = airbox.evaluate_run_checks(
            r_ac_ohm=0.006, r_dc_ohm=0.003448, x_ohm=0.2,
            kcl_current_residual_rel=1e-12, kcl_block_current_residual_rel=1e-11, power_identity_rel=1e-10,
        )
        self.assertTrue(ok["passed"])
        for key in ("finite_positive", "r_ac_ge_r_dc", "kcl_current_ok", "kcl_block_current_ok", "power_identity_ok"):
            self.assertTrue(ok[key], key)
        base = dict(
            r_ac_ohm=0.006, r_dc_ohm=0.003448, x_ohm=0.2,
            kcl_current_residual_rel=0.0, kcl_block_current_residual_rel=0.0, power_identity_rel=0.0,
        )
        cases = {
            "kcl_current_ok": {"kcl_current_residual_rel": 1e-4},
            "kcl_block_current_ok": {"kcl_block_current_residual_rel": 1e-4},
            "power_identity_ok": {"power_identity_rel": 1e-4},
            "finite_positive": {"r_ac_ohm": float("nan")},
            "r_ac_ge_r_dc": {"r_ac_ohm": 0.003},
        }
        for flag, override in cases.items():
            out = airbox.evaluate_run_checks(**dict(base, **override))
            self.assertFalse(out[flag], flag)
            self.assertFalse(out["passed"], flag)

    def test_relative_box_change_and_validation(self):
        ch = airbox.relative_box_change(0.02, 3.0, 0.021, 3.15)
        self.assertAlmostEqual(ch["rel_change_r_ac"], 0.05, places=12)
        self.assertAlmostEqual(ch["rel_change_ratio"], 0.05, places=12)
        self.assertAlmostEqual(ch["abs_change_r_ac_ohm"], 0.001, places=15)
        self.assertAlmostEqual(ch["abs_change_ratio"], 0.15, places=12)
        neg = airbox.relative_box_change(0.02, 3.0, 0.018, 2.7)
        self.assertAlmostEqual(neg["rel_change_r_ac"], -0.1, places=12)
        self.assertAlmostEqual(neg["rel_change_ratio"], -0.1, places=12)
        for bad in (0.0, -1.0, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                airbox.relative_box_change(bad, 1.0, 1.0, 1.0)
            with self.assertRaises(ValueError):
                airbox.relative_box_change(1.0, 1.0, bad, 1.0)
        self.assertEqual(airbox.box_change_between_runs(None, None)["available"], False)
        self.assertEqual(
            airbox.box_change_between_runs({"box_id": "a", "solved": False}, {"box_id": "b", "solved": True})["available"],
            False,
        )

    def test_build_run_record_from_synthetic_result(self):
        cfg = _cfg()
        plan = airbox.plan_cases(cfg.cases)
        p = plan[0]
        box = cfg.boxes[1]
        spec = airbox.spec_for_case(cfg, p, box)
        r_dc = spec.r_dc_analytic_ohm
        rec = _synthetic_rec(1.5 * r_dc, block_current=1.0 + 1e-12j)
        run = airbox.build_run_record(p, box, rec, spec)
        self.assertEqual(run["box_id"], "box60x40")
        self.assertEqual(run["box_role"], "expanded")
        self.assertEqual(run["box_width_mm"], 60.0)
        self.assertEqual(run["box_height_mm"], 40.0)
        self.assertAlmostEqual(run["residual_clearance_x_mm"], 27.5, places=12)
        self.assertAlmostEqual(run["residual_clearance_y_mm"], 19.75, places=12)
        self.assertTrue(run["solved"])
        self.assertEqual(run["mesh"], {"nodes": 1234, "elements": 2345})
        self.assertEqual(run["mesh_copper_mm"], 0.02)
        self.assertEqual(run["mesh_air_mm"], 0.5)
        self.assertAlmostEqual(run["r_dc_ohm"], r_dc, places=15)
        self.assertAlmostEqual(run["r_ac_ohm"], 1.5 * r_dc, places=15)
        self.assertAlmostEqual(run["r_ac_over_r_dc"], 1.5, places=12)
        ref = ac_reference_factors(spec, p["frequency_hz"])
        self.assertAlmostEqual(run["one_d"]["f_r_symmetric_slab"], ref["f_r_symmetric_slab"], places=12)
        self.assertAlmostEqual(run["one_d"]["f_r_dowell_m1"], ref["f_r_dowell_m1"], places=12)
        self.assertAlmostEqual(
            run["one_d"]["rel_diff_vs_symmetric_slab"],
            (1.5 - ref["f_r_symmetric_slab"]) / ref["f_r_symmetric_slab"],
            places=12,
        )
        self.assertTrue(run["checks"]["passed"])
        self.assertLess(run["checks"]["kcl_current_residual_rel"], 1e-9)
        self.assertLess(run["checks"]["kcl_block_current_residual_rel"], 1e-9)
        self.assertEqual(run["raw_files"], [])
        self.assertIsNone(run["error"])
        bad = airbox.build_run_record(p, box, _synthetic_rec(1.5 * r_dc, block_current=1.2 + 0j), spec)
        self.assertAlmostEqual(bad["checks"]["kcl_block_current_residual_rel"], 0.2, places=12)
        self.assertFalse(bad["checks"]["passed"])
        failed = airbox.failed_run_record(p, box, "analyze", "simulated crash")
        self.assertFalse(failed["solved"])
        for key in ("r_ac_ohm", "r_dc_ohm", "r_ac_over_r_dc", "x_ohm", "mesh", "checks", "timings_s"):
            self.assertIsNone(failed[key], key)
        self.assertEqual(failed["error"], {"stage": "analyze", "message": "simulated crash"})
        self.assertAlmostEqual(failed["residual_clearance_x_mm"], 27.5, places=12)

    def test_compute_width_pairs(self):
        entries = [
            {"case_id": "a", "width_mm": 5.0, "thickness_mm": 0.5, "frequency_khz": 400.0, "solved": True, "r_ac_over_r_dc": 3.0},
            {"case_id": "b", "width_mm": 10.0, "thickness_mm": 0.5, "frequency_khz": 400.0, "solved": True, "r_ac_over_r_dc": 3.3},
            {"case_id": "c", "width_mm": 20.0, "thickness_mm": 0.5, "frequency_khz": 400.0, "solved": True, "r_ac_over_r_dc": 3.6},
            {"case_id": "d", "width_mm": 5.0, "thickness_mm": 0.5, "frequency_khz": 400.0, "solved": False, "r_ac_over_r_dc": 99.0},
            {"case_id": "e", "width_mm": 20.0, "thickness_mm": 0.5, "frequency_khz": 100.0, "solved": True, "r_ac_over_r_dc": 1.5},
            {"case_id": "f", "width_mm": 5.0, "thickness_mm": 0.5, "frequency_khz": 100.0, "solved": True, "r_ac_over_r_dc": 0.0},
        ]
        pairs = airbox.compute_width_pairs(entries, 1e-6)
        self.assertEqual(len(pairs), 2)
        self.assertEqual([(p["w_narrow_mm"], p["w_wide_mm"]) for p in pairs], [(5.0, 10.0), (10.0, 20.0)])
        self.assertEqual([p["case_id_narrow"] for p in pairs], ["a", "b"])
        self.assertTrue(all(p["wider_higher"] for p in pairs))
        self.assertAlmostEqual(pairs[0]["gap_rel"], 0.1, places=12)
        self.assertAlmostEqual(pairs[1]["gap_abs"], 0.3, places=12)
        self.assertEqual(airbox.compute_width_pairs([]), [])
        # equal ratios satisfy both non-strict orderings within tolerance
        eq = [
            {"case_id": "a", "width_mm": 5.0, "thickness_mm": 0.5, "frequency_khz": 100.0, "solved": True, "r_ac_over_r_dc": 2.0},
            {"case_id": "b", "width_mm": 20.0, "thickness_mm": 0.5, "frequency_khz": 100.0, "solved": True, "r_ac_over_r_dc": 2.0},
        ]
        p = airbox.compute_width_pairs(eq, 1e-6)[0]
        self.assertTrue(p["wider_higher"])
        self.assertTrue(p["narrower_higher"])

    def test_threshold_block_boundaries(self):
        ch = {
            "max_abs_rel_change_r_ac": 0.0501,
            "max_abs_rel_change_r_ac_case": "c",
            "per_case_rel_change_r_ac": {"a": 0.01, "b": -0.0100001, "c": 0.0501, "d": 0.05, "e": -0.0501},
        }
        blk = airbox._threshold_block(ch, 0.01, 0.05)
        self.assertEqual(blk["cases_abs_gt_minor"], ["b", "c", "d", "e"])
        self.assertEqual(blk["cases_abs_gt_material"], ["c", "e"])
        self.assertTrue(blk["any_abs_gt_minor"])
        self.assertTrue(blk["any_abs_gt_material"])
        self.assertEqual(blk["max_abs_rel_change_r_ac"], 0.0501)
        self.assertEqual(blk["max_abs_rel_change_r_ac_case"], "c")
        small = airbox._threshold_block(
            {"max_abs_rel_change_r_ac": 0.005, "max_abs_rel_change_r_ac_case": "a", "per_case_rel_change_r_ac": {"a": 0.005}},
            0.01,
            0.05,
        )
        self.assertFalse(small["any_abs_gt_minor"])
        self.assertFalse(small["any_abs_gt_material"])
        empty = airbox._threshold_block(
            {"max_abs_rel_change_r_ac": None, "max_abs_rel_change_r_ac_case": None, "per_case_rel_change_r_ac": {}},
            0.01,
            0.05,
        )
        self.assertFalse(empty["any_abs_gt_minor"])
        self.assertEqual(empty["cases_abs_gt_minor"], [])
        self.assertIsNone(airbox._threshold_block(None, 0.01, 0.05))

    def test_summarize_study_robust_case(self):
        cfg = _cfg()
        ratios = _robust_ratios()
        cases = _make_cases(ratios)
        s = airbox.summarize_study(cases, cfg.boxes, raw_cleanup={"file_count": 0}, skipped=[], limitations=["lim"])
        self.assertEqual(s["cases_planned"], 4)
        self.assertEqual(s["solves_planned"], 12)
        self.assertEqual(s["solves_recorded"], 12)
        self.assertEqual(s["solves_solved"], 12)
        self.assertEqual(s["solves_passed_checks"], 12)
        self.assertTrue(s["checks"]["all_solved_runs_passed"])
        self.assertFalse(s["skipped"])
        self.assertEqual(s["limitations"], ["lim"])
        self.assertEqual(s["raw_cleanup"], {"file_count": 0})
        self.assertEqual(set(s["box_changes_vs_standard"]), {"box60x40", "box80x50"})
        ch = s["box_changes_vs_standard"]["box60x40"]
        self.assertEqual(ch["cases_available"], 4)
        expected = {
            cid: (ratios["box60x40"][cid] - ratios["box30x20"][cid]) / ratios["box30x20"][cid] for cid in DEFAULT_CASE_IDS
        }
        for cid, v in expected.items():
            self.assertAlmostEqual(ch["per_case_rel_change_r_ac"][cid], v, places=12)
        self.assertAlmostEqual(ch["max_abs_rel_change_r_ac"], max(abs(v) for v in expected.values()), places=12)
        self.assertAlmostEqual(ch["mean_rel_change_r_ac"], sum(expected.values()) / 4, places=12)
        self.assertAlmostEqual(ch["min_rel_change_r_ac"], min(expected.values()), places=12)
        self.assertAlmostEqual(ch["max_rel_change_r_ac"], max(expected.values()), places=12)
        xl_exp = s["extra_large_vs_expanded"]
        self.assertEqual(xl_exp["ref_box_id"], "box60x40")
        self.assertEqual(xl_exp["other_box_id"], "box80x50")
        self.assertEqual(xl_exp["cases_available"], 4)
        wt = s["width_trend"]
        self.assertEqual(wt["pairs_expected"], 2)
        self.assertEqual(wt["v014"]["pairs_expected"], 2)
        self.assertEqual(wt["v014"]["pairs_checked"], 2)
        self.assertEqual(wt["v014"]["pairs_wider_higher"], 2)
        self.assertTrue(wt["v014"]["all_pairs_wider_higher"])
        for b in cfg.boxes:
            bt = wt["by_box"][b.box_id]
            self.assertEqual(bt["pairs_expected"], 2)
            self.assertEqual(bt["pairs_checked"], 2)
            self.assertEqual(bt["pairs_wider_higher"], 2)
            self.assertTrue(bt["all_pairs_wider_higher"])
            self.assertEqual(len(bt["pairs"]), 2)
            for p in bt["pairs"]:
                self.assertTrue(p["wider_higher"])
                self.assertGreater(p["gap_rel"], 0.0)
        self.assertTrue(wt["all_boxes_all_pairs_wider_higher"])
        self.assertTrue(wt["width_trend_robust_to_airbox"])
        bs = s["box_sensitivity"]
        self.assertEqual(bs["thresholds_rel"], {"minor": 0.01, "material": 0.05})
        self.assertFalse(bs["expanded_vs_standard"]["any_abs_gt_minor"])
        self.assertFalse(bs["extra_large_vs_standard"]["any_abs_gt_material"])
        conc = s["conclusion"]
        self.assertTrue(conc["v014_available"])
        self.assertTrue(conc["v014_width_trend_wider_higher"])
        self.assertTrue(conc["width_trend_preserved_in_all_boxes"])
        self.assertTrue(conc["width_trend_robust_to_airbox"])
        self.assertEqual(conc["standard_vs_v014_max_abs_rel_diff_r_ac"], 0.0)
        self.assertTrue(conc["standard_vs_v014_all_within_1pct"])
        self.assertFalse(conc["airbox_effect_on_r_ac_gt_1pct_any_box"])
        self.assertFalse(conc["airbox_effect_on_r_ac_gt_5pct_any_box"])
        self.assertAlmostEqual(
            conc["max_abs_change_any_box_vs_standard"]["max_abs_rel_change_r_ac"],
            max(
                s["box_changes_vs_standard"]["box60x40"]["max_abs_rel_change_r_ac"],
                s["box_changes_vs_standard"]["box80x50"]["max_abs_rel_change_r_ac"],
            ),
            places=12,
        )
        # standard-box ratios equal the rounded v014 reference values used here
        for c in cases:
            std = c["runs"]["box30x20"]
            self.assertAlmostEqual(std["r_ac_over_r_dc"], c["v014"]["r_ac_over_r_dc"], places=12)
            self.assertEqual(c["comparisons"]["standard_vs_v014"]["available"], True)
            self.assertAlmostEqual(c["comparisons"]["standard_vs_v014"]["rel_change_r_ac"], 0.0, places=12)
        self.assertEqual(s["mesh"]["solves"], 12)
        self.assertEqual(s["mesh"]["by_box"]["box30x20"]["solves"], 4)
        self.assertEqual(s["mesh"]["by_box"]["box60x40"]["solves"], 4)
        self.assertEqual(s["mesh"]["by_box"]["box80x50"]["solves"], 4)
        # JSON-serializable
        json.dumps(s)

    def test_summarize_study_flags_trend_reversal_and_large_change(self):
        cfg = _cfg()
        ratios = _robust_ratios()
        ratios["box60x40"] = {
            "w5mm_t0p5mm_f400khz": 3.50,
            "w20mm_t0p5mm_f400khz": 3.40,  # reversal: wide < narrow
            "w5mm_t0p5mm_f100khz": 1.80,
            "w20mm_t0p5mm_f100khz": 1.70,  # reversal
        }
        cases = _make_cases(ratios)
        s = airbox.summarize_study(cases, cfg.boxes)
        wt = s["width_trend"]
        self.assertFalse(wt["by_box"]["box60x40"]["all_pairs_wider_higher"])
        self.assertEqual(wt["by_box"]["box60x40"]["pairs_wider_higher"], 0)
        self.assertTrue(wt["by_box"]["box30x20"]["all_pairs_wider_higher"])
        self.assertTrue(wt["by_box"]["box80x50"]["all_pairs_wider_higher"])
        self.assertFalse(wt["all_boxes_all_pairs_wider_higher"])
        self.assertFalse(wt["width_trend_robust_to_airbox"])
        conc = s["conclusion"]
        self.assertFalse(conc["width_trend_preserved_in_all_boxes"])
        self.assertFalse(conc["width_trend_robust_to_airbox"])
        self.assertTrue(conc["expanded_vs_standard_any_gt_5pct"])
        self.assertTrue(conc["airbox_effect_on_r_ac_gt_5pct_any_box"])
        blk = s["box_sensitivity"]["expanded_vs_standard"]
        self.assertTrue(blk["any_abs_gt_material"])
        self.assertIn("w20mm_t0p5mm_f400khz", blk["cases_abs_gt_material"])
        self.assertIn("w20mm_t0p5mm_f100khz", blk["cases_abs_gt_material"])
        self.assertGreater(blk["max_abs_rel_change_r_ac"], 0.05)
        # v014 reference trend is still recorded as wider-higher
        self.assertTrue(wt["v014"]["all_pairs_wider_higher"])
        md = airbox.render_markdown(
            {
                "status": airbox.STATUS_FAILED,
                "status_rationale": "synthetic",
                "metadata": {
                    "timestamps_utc": {"finished": "2026-01-01T00:00:00+00:00", "elapsed_s": 1.0},
                    "solver": {"name": "x", "pyfemm_version": "0", "tier_tag": "t"},
                    "model": {
                        "settings": {"cases": [{"width_mm": w} for w in (5.0, 20.0)]},
                        "geometry": {"depth_m": 1.0},
                        "material": {"rho_ohm_m": 1.724e-08, "temperature_c": 20.0, "sigma_ms_per_m": 58.0, "mu_r": 1.0},
                        "excitation": {"current_peak_a": 1.0},
                        "mesh": {"copper_block_mesh_mm": 0.02, "air_mesh_mm": 0.5},
                        "solver_settings": {"precision": 1e-9, "min_angle_deg": 30.0, "acsolver": 0},
                        "v014_reference": {
                            "read_only": True,
                            "unchanged": True,
                            "sha256_before": "a",
                            "sha256_after": "a",
                        },
                    },
                    "plan": {
                        "boxes": [b.to_metadata() for b in cfg.boxes],
                        "case_selection_rationale": "synthetic",
                        "time_budget_s": 180.0,
                    },
                },
                "cases": cases,
                "summary": s,
                "raw_cleanup": {"temp_root": "t", "run_dir": "t/run_x", "file_count": 0, "total_bytes": 0,
                                "all_deleted": True, "run_dir_exists_after_cleanup": False,
                                "temp_root_removed": True, "temp_dir_exists_after_cleanup": False},
                "errors": [],
                "skipped": [],
                "timings_s": {"solves_phase_s": 1.0, "session_enter_s": 0.0},
            }
        )
        self.assertIn("未能保持", md)
        self.assertIn("box60x40", md)
        self.assertNotIn("R_ac/R/dc", md)

    def test_summarize_study_missing_or_failed_run_and_coverage(self):
        cfg = _cfg()
        ratios = _robust_ratios()
        # w5 400k fails in the extra-large box -> that box has only one evaluable pair (100 kHz)
        ratios_failed = copy.deepcopy(ratios)
        ratios_failed["box80x50"]["w5mm_t0p5mm_f400khz"] = None
        cases = _make_cases(ratios_failed)
        s = airbox.summarize_study(cases, cfg.boxes)
        self.assertEqual(s["solves_recorded"], 12)
        self.assertEqual(s["solves_solved"], 11)
        self.assertEqual(s["solves_passed_checks"], 11)
        # all_solved_runs_passed covers solved runs only; the failed recorded run still blocks VERIFIED
        self.assertTrue(s["checks"]["all_solved_runs_passed"])
        bt = s["width_trend"]["by_box"]["box80x50"]
        self.assertEqual(bt["pairs_expected"], 2)
        self.assertEqual(bt["pairs_checked"], 1)
        self.assertFalse(bt["all_pairs_wider_higher"])
        self.assertFalse(s["width_trend"]["width_trend_robust_to_airbox"])
        self.assertEqual(s["mesh"]["by_box"]["box80x50"]["solves"], 3)
        self.assertEqual(airbox.classify_study_status(cases, cfg.boxes), airbox.STATUS_FAILED)
        # missing optional extra box for all cases -> skipped -> PARTIAL if primary boxes complete
        ratios_no_xl = {k: v for k, v in ratios.items() if k != "box80x50"}
        cases_no_xl = _make_cases(ratios_no_xl)
        skipped = [
            {"case_id": cid, "box_id": "box80x50", "role": "extra_large", "reason": "time_budget_exceeded_before_start"}
            for cid in DEFAULT_CASE_IDS
        ]
        s2 = airbox.summarize_study(cases_no_xl, cfg.boxes, skipped=skipped)
        self.assertEqual(s2["solves_recorded"], 8)
        self.assertEqual(s2["solves_planned"], 12)
        self.assertEqual(len(s2["skipped"]), 4)
        self.assertEqual(airbox.classify_study_status(cases_no_xl, cfg.boxes, skipped=skipped), airbox.STATUS_PARTIAL)
        xl_blk = s2["box_sensitivity"]["extra_large_vs_standard"]
        self.assertIsNone(xl_blk["max_abs_rel_change_r_ac"])
        self.assertEqual(xl_blk["cases_abs_gt_minor"], [])
        self.assertFalse(xl_blk["any_abs_gt_minor"])
        self.assertIsNone(s2["conclusion"]["extra_large_vs_standard_max_abs_rel_change_r_ac"])
        self.assertEqual(s2["box_changes_vs_standard"]["box80x50"]["cases_available"], 0)
        # missing primary expanded box for one case -> UNVERIFIED even if skipped recorded
        cases_no_primary = _make_cases(ratios)
        for c in cases_no_primary:
            if c["case_id"] == "w20mm_t0p5mm_f400khz":
                c["runs"].pop("box60x40")
        skipped2 = [{"case_id": "w20mm_t0p5mm_f400khz", "box_id": "box60x40", "role": "expanded", "reason": "time_budget"}]
        self.assertEqual(
            airbox.classify_study_status(cases_no_primary, cfg.boxes, skipped=skipped2), airbox.STATUS_UNVERIFIED
        )

    def test_classify_study_status_states(self):
        cfg = _cfg()
        good = _make_cases(_robust_ratios())
        self.assertEqual(airbox.classify_study_status(good, cfg.boxes), airbox.STATUS_VERIFIED)
        self.assertEqual(
            airbox.classify_study_status(good, cfg.boxes, live_error="lock timeout"),
            airbox.STATUS_UNVERIFIED,
        )
        self.assertEqual(airbox.classify_study_status([], cfg.boxes), airbox.STATUS_UNVERIFIED)
        self.assertEqual(airbox.classify_study_status(good, cfg.boxes, env_available=False), airbox.STATUS_UNVERIFIED)
        # a failed/unpassed check -> FAILED
        bad = copy.deepcopy(good)
        bad[0]["runs"]["box30x20"]["checks"]["passed"] = False
        self.assertEqual(airbox.classify_study_status(bad, cfg.boxes), airbox.STATUS_FAILED)
        failed = copy.deepcopy(good)
        failed[0]["runs"]["box30x20"]["solved"] = False
        self.assertEqual(airbox.classify_study_status(failed, cfg.boxes), airbox.STATUS_FAILED)
        # partial: optional extra box skipped but standard+expanded complete
        skipped = [{"case_id": DEFAULT_CASE_IDS[0], "box_id": "box80x50", "role": "extra_large", "reason": "budget"}]
        self.assertEqual(airbox.classify_study_status(good, cfg.boxes, skipped=skipped), airbox.STATUS_PARTIAL)
        # primary pair missing although recorded others pass -> not VERIFIED
        partial_primary = copy.deepcopy(good)
        for c in partial_primary:
            c["runs"].pop("box60x40", None)
        self.assertEqual(airbox.classify_study_status(partial_primary, cfg.boxes), airbox.STATUS_UNVERIFIED)

    def test_summarize_empty_and_read_v014_reference(self):
        s = airbox.summarize_study([], _cfg().boxes)
        self.assertEqual(s["cases_planned"], 0)
        self.assertEqual(s["solves_planned"], 0)
        self.assertEqual(s["solves_solved"], 0)
        self.assertIsNone(s["conclusion"]["expanded_vs_standard_max_abs_rel_change_r_ac"])
        self.assertFalse(s["conclusion"]["width_trend_robust_to_airbox"])
        self.assertFalse(s["checks"]["all_solved_runs_passed"])
        self.assertIsNone(s["mesh"]["nodes_min"])
        ref, err = airbox.read_v014_cases(V014_JSON)
        self.assertIsNone(err)
        self.assertIsNotNone(ref)
        self.assertEqual(len(ref), 18)
        for cid in DEFAULT_CASE_IDS:
            self.assertTrue(ref[cid]["solved"], cid)
            self.assertAlmostEqual(ref[cid]["r_ac_over_r_dc"], V014_RATIOS[cid], places=9)
        missing, err2 = airbox.read_v014_cases(ROOT / "artifacts" / "__does_not_exist_v014__.json")
        self.assertIsNone(missing)
        self.assertIn("not found", err2)
        with tempfile.TemporaryDirectory() as td:
            corrupt = Path(td) / "bad.json"
            corrupt.write_text("{not json", encoding="utf-8")
            bad, err3 = airbox.read_v014_cases(corrupt)
            self.assertIsNone(bad)
            self.assertIn("unreadable", err3)


def _sha256_file(path: Path) -> str:
    import hashlib

    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class TestAirboxArtifactReadOnly(unittest.TestCase):
    """Re-derive the saved real-FEMM air-box sensitivity artifact from its own numbers (no FEMM, no writes)."""

    @classmethod
    def setUpClass(cls):
        if not STUDY_JSON.exists():
            raise unittest.SkipTest(f"air-box sensitivity artifact not generated yet: {STUDY_JSON}")
        cls.data = json.loads(STUDY_JSON.read_text(encoding="utf-8"))
        cls.cases = cls.data["cases"]
        cls.by_id = {c["case_id"]: c for c in cls.cases}
        cls.cfg = airbox.AirboxStudyConfig()
        cls.plan = airbox.plan_cases(cls.cfg.cases)
        cls.boxes = list(cls.cfg.boxes)
        cls.box_by_id = {b.box_id: b for b in cls.boxes}

    def test_top_level_metadata_and_plan(self):
        d = self.data
        self.assertEqual(d["schema_version"], "1.0")
        self.assertEqual(d["study_id"], "femm_ac_airbox_sensitivity_v015")
        self.assertIn(d["status"], airbox.ALLOWED_STATUSES)
        self.assertEqual(d["status"], airbox.STATUS_VERIFIED)
        self.assertEqual(d["errors"], [])
        self.assertEqual(d["skipped"], [])
        self.assertEqual(
            set(d),
            {
                "schema_version", "study_id", "kind", "status", "status_meaning", "metadata", "cases",
                "skipped", "summary", "raw_cleanup", "errors", "status_rationale", "artifacts_written", "timings_s",
            },
        )
        meta = d["metadata"]
        self.assertTrue(meta["timestamps_utc"]["started"].endswith("+00:00"))
        self.assertTrue(meta["timestamps_utc"]["finished"].endswith("+00:00"))
        self.assertGreater(meta["timestamps_utc"]["elapsed_s"], 0.0)
        timings = d["timings_s"]
        self.assertGreater(timings["solves_phase_s"], 0.0)
        self.assertGreaterEqual(timings["total_s"], timings["solves_phase_s"])
        self.assertGreaterEqual(timings["session_enter_s"], 0.0)
        solver = meta["solver"]
        self.assertIn("FEMM 4.2", solver["name"])
        self.assertEqual(solver["tier_tag"], "L2_FEMM_2D_AC_AIRBOX_SENSITIVITY")
        self.assertEqual(solver["pyfemm_version"], "0.1.4")
        self.assertIn("FemmSession", solver["interface"])
        model = meta["model"]
        st = model["settings"]
        self.assertEqual(st["cases"], [
            {"case_id": p["case_id"], "width_mm": p["width_mm"], "thickness_mm": p["thickness_mm"], "frequency_khz": p["frequency_khz"]}
            for p in self.plan
        ])
        self.assertEqual(st["boxes"], [b.to_metadata() for b in self.boxes])
        self.assertEqual(st["mesh_copper_mm"], 0.02)
        self.assertEqual(st["mesh_air_mm"], 0.5)
        self.assertEqual(st["depth_m"], 1.0)
        self.assertEqual(st["current_peak_a"], 1.0)
        self.assertEqual(st["rho_ohm_m"], COPPER_RHO_20_OHM_M)
        self.assertEqual(st["temperature_c"], 20.0)
        self.assertEqual(st["time_budget_s"], 180.0)
        self.assertAlmostEqual(model["material"]["sigma_ms_per_m"], 1.0 / COPPER_RHO_20_OHM_M / 1e6, places=9)
        self.assertEqual(model["mesh"]["copper_block_mesh_mm"], 0.02)
        self.assertEqual(model["mesh"]["air_mesh_mm"], 0.5)
        self.assertIn("A = 0", model["geometry"]["outer_boundary"])
        self.assertEqual(len(model["geometry"]["air_boxes"]), 3)
        self.assertEqual(model["excitation"]["turns"], 1)
        self.assertEqual(model["excitation"]["current_peak_a"], 1.0)
        self.assertEqual(model["geometry"]["depth_m"], 1.0)
        plan = meta["plan"]
        self.assertEqual(plan["case_ids"], DEFAULT_CASE_IDS)
        self.assertEqual(plan["n_cases"], 4)
        self.assertEqual(plan["n_boxes"], 3)
        self.assertEqual(plan["n_solves_planned"], 12)
        self.assertEqual(plan["skipped_solve_count"], 0)
        self.assertEqual(plan["boxes"], [b.to_metadata() for b in self.boxes])
        self.assertIn("matched width pairs", plan["case_selection_rationale"])
        self.assertIn("5 mm", plan["case_selection_rationale"])

    def test_v014_reference_is_read_only_and_unchanged(self):
        bref = self.data["metadata"]["model"]["v014_reference"]
        self.assertTrue(bref["read_only"])
        self.assertTrue(bref["available"])
        self.assertEqual(bref["status"], "VERIFIED_LIVE_AC")
        self.assertTrue(bref["unchanged"])
        self.assertTrue(V014_JSON.exists())
        self.assertTrue(V014_MD.exists())
        self.assertEqual(bref["sha256_before"], bref["sha256_after"])
        self.assertEqual(bref["sha256_after"], _sha256_file(V014_JSON))
        self.assertEqual(bref["md_sha256_before"], bref["md_sha256_after"])
        self.assertEqual(bref["md_sha256_after"], _sha256_file(V014_MD))
        self.assertEqual(bref["path"], "artifacts/data_factory/femm_ac_probe/foil_scan_v014.json")
        self.assertIsNone(bref["error"])
        self.assertEqual(self.data["summary"]["standard_vs_v014"]["cases_compared"], 4)

    def test_cases_runs_recomputed_from_stored_numbers(self):
        self.assertEqual(len(self.cases), 4)
        self.assertEqual([c["case_id"] for c in self.cases], DEFAULT_CASE_IDS)
        self.assertEqual(set(self.by_id), set(DEFAULT_CASE_IDS))
        n_runs = 0
        for c in self.cases:
            cid = c["case_id"]
            p = next(x for x in self.plan if x["case_id"] == cid)
            self.assertEqual(c["width_mm"], p["width_mm"])
            self.assertEqual(c["thickness_mm"], p["thickness_mm"])
            self.assertEqual(c["frequency_khz"], p["frequency_khz"])
            self.assertAlmostEqual(c["width_m"], p["width_m"], places=15)
            self.assertAlmostEqual(c["thickness_m"], p["thickness_m"], places=15)
            self.assertAlmostEqual(c["frequency_hz"], p["frequency_hz"], places=9)
            self.assertAlmostEqual(c["width_m"], c["width_mm"] * 1e-3, places=15)
            self.assertAlmostEqual(c["thickness_m"], c["thickness_mm"] * 1e-3, places=15)
            self.assertAlmostEqual(c["frequency_hz"], c["frequency_khz"] * 1e3, places=9)
            self.assertEqual(c["width_group_key"], p["width_group_key"])
            self.assertEqual(c["width_role"], p["width_role"])
            self.assertTrue(c["v014"]["available"])
            self.assertTrue(c["v014"]["solved"])
            self.assertAlmostEqual(c["v014"]["r_ac_over_r_dc"], V014_RATIOS[cid], places=9)
            self.assertEqual(set(c["runs"]), {"box30x20", "box60x40", "box80x50"})
            for b in self.boxes:
                r = c["runs"][b.box_id]
                n_runs += 1
                self.assertEqual(r["box_id"], b.box_id)
                self.assertEqual(r["box_role"], b.role)
                self.assertTrue(r["solved"], f"{cid}/{b.box_id}")
                self.assertIsNone(r["error"])
                spec = airbox.spec_for_case(self.cfg, p, b)
                r_dc = spec.r_dc_analytic_ohm
                self.assertAlmostEqual(r["r_dc_ohm"], r_dc, delta=1e-15 + 1e-12 * r_dc)
                for key in ("r_ac_ohm", "x_ohm", "r_ac_over_r_dc", "mesh_copper_mm", "mesh_air_mm", "penetration_ratio_delta"):
                    v = r[key]
                    self.assertIsInstance(v, (int, float), f"{cid}/{b.box_id}:{key}")
                    self.assertTrue(math.isfinite(v) and v > 0, f"{cid}/{b.box_id}:{key}={v!r}")
                self.assertGreaterEqual(r["r_ac_ohm"], r["r_dc_ohm"])
                self.assertAlmostEqual(r["r_ac_over_r_dc"], r["r_ac_ohm"] / r["r_dc_ohm"], delta=1e-9)
                self.assertEqual(r["mesh_copper_mm"], 0.02)
                self.assertEqual(r["mesh_air_mm"], 0.5)
                self.assertAlmostEqual(r["residual_clearance_x_mm"], b.half_x_m * 1e3 - 0.5 * c["width_mm"], places=12)
                self.assertAlmostEqual(r["residual_clearance_y_mm"], b.half_y_m * 1e3 - 0.5 * c["thickness_mm"], places=12)
                nodes, elems = r["mesh"]["nodes"], r["mesh"]["elements"]
                self.assertIsInstance(nodes, int)
                self.assertIsInstance(elems, int)
                self.assertGreater(nodes, 1000)
                self.assertGreater(elems, nodes)
                # one-dimensional references re-derived independently
                ref = ac_reference_factors(spec, c["frequency_hz"])
                od = r["one_d"]
                self.assertAlmostEqual(od["f_r_symmetric_slab"], ref["f_r_symmetric_slab"], places=12)
                self.assertAlmostEqual(od["f_r_dowell_m1"], ref["f_r_dowell_m1"], places=12)
                self.assertAlmostEqual(od["rel_diff_vs_symmetric_slab"], (r["r_ac_over_r_dc"] - ref["f_r_symmetric_slab"]) / ref["f_r_symmetric_slab"], places=10)
                self.assertAlmostEqual(od["rel_diff_vs_dowell_m1"], (r["r_ac_over_r_dc"] - ref["f_r_dowell_m1"]) / ref["f_r_dowell_m1"], places=10)
                self.assertEqual(od["between_1d_brackets"], min(ref["f_r_symmetric_slab"], ref["f_r_dowell_m1"]) < r["r_ac_over_r_dc"] < max(ref["f_r_symmetric_slab"], ref["f_r_dowell_m1"]))
                # gating checks
                chk = r["checks"]
                for flag in ("finite_positive", "r_ac_ge_r_dc", "kcl_current_ok", "kcl_block_current_ok", "power_identity_ok", "passed"):
                    self.assertTrue(chk[flag], f"{cid}/{b.box_id}:{flag}")
                for key, limit in (
                    ("kcl_current_residual_rel", 1e-5),
                    ("kcl_block_current_residual_rel", 1e-5),
                    ("power_identity_rel", 1e-5),
                ):
                    self.assertGreaterEqual(chk[key], 0.0)
                    self.assertLessEqual(chk[key], limit)
                expected_p = 0.5 * r["r_ac_ohm"]
                self.assertAlmostEqual(chk["expected_power_from_circuit_w"], expected_p, delta=1e-15 + 1e-9 * expected_p)
                self.assertAlmostEqual(chk["block_resistive_loss_w"], expected_p, delta=1e-15 + 1e-5 * expected_p)
                t = r["timings_s"]
                for k in ("setup", "solve", "total"):
                    self.assertTrue(math.isfinite(t[k]) and t[k] > 0, f"{cid}/{b.box_id}:{k}")
                # raw files (2 per solve) attached
                self.assertEqual(len(r["raw_files"]), 2)
                self.assertEqual({f["name"] for f in r["raw_files"]}, {f"{cid}__{b.box_id}.fem", f"{cid}__{b.box_id}.ans"})
        self.assertEqual(n_runs, 12)
        # standard box reproduces the read-only v014 reference exactly in this run
        for c in self.cases:
            sv = c["comparisons"]["standard_vs_v014"]
            self.assertTrue(sv["available"])
            self.assertAlmostEqual(sv["rel_change_r_ac"], 0.0, places=9)
            self.assertAlmostEqual(c["runs"]["box30x20"]["r_ac_over_r_dc"], c["v014"]["r_ac_over_r_dc"], places=9)
            self.assertLessEqual(abs(sv["rel_change_r_ac"]), 0.01)
        # per-box comparisons re-derived
        for c in self.cases:
            std = c["runs"]["box30x20"]
            for box_id in ("box60x40", "box80x50"):
                ch = c["comparisons"]["by_box_vs_standard"][box_id]
                self.assertTrue(ch["available"])
                other = c["runs"][box_id]
                exp = (other["r_ac_ohm"] - std["r_ac_ohm"]) / std["r_ac_ohm"]
                self.assertAlmostEqual(ch["rel_change_r_ac"], exp, places=12)
                self.assertAlmostEqual(ch["rel_change_ratio"], exp, places=12)  # R_dc is box independent
            re_ = c["runs"]["box60x40"]
            rx = c["runs"]["box80x50"]
            self.assertAlmostEqual(
                (rx["r_ac_ohm"] - re_["r_ac_ohm"]) / re_["r_ac_ohm"],
                (rx["r_ac_over_r_dc"] - re_["r_ac_over_r_dc"]) / re_["r_ac_over_r_dc"],
                places=12,
            )

    def test_width_trend_and_box_sensitivity_metrics(self):
        summary = self.data["summary"]
        wt = summary["width_trend"]
        self.assertEqual(wt["pairs_expected"], 2)
        self.assertEqual(wt["v014"]["pairs_checked"], 2)
        self.assertEqual(wt["v014"]["pairs_wider_higher"], 2)
        self.assertTrue(wt["v014"]["all_pairs_wider_higher"])
        for b in self.boxes:
            bt = wt["by_box"][b.box_id]
            self.assertEqual(bt["pairs_expected"], 2)
            self.assertEqual(bt["pairs_checked"], 2)
            self.assertEqual(len(bt["pairs"]), 2)
            for p in bt["pairs"]:
                rn = self.by_id[p["case_id_narrow"]]["runs"][b.box_id]["r_ac_over_r_dc"]
                rw = self.by_id[p["case_id_wide"]]["runs"][b.box_id]["r_ac_over_r_dc"]
                self.assertEqual(p["w_narrow_mm"], 5.0)
                self.assertEqual(p["w_wide_mm"], 20.0)
                self.assertAlmostEqual(p["ratio_narrow"], rn, places=12)
                self.assertAlmostEqual(p["ratio_wide"], rw, places=12)
                self.assertAlmostEqual(p["gap_abs"], rw - rn, places=12)
                self.assertAlmostEqual(p["gap_rel"], (rw - rn) / rn, places=12)
                self.assertEqual(p["wider_higher"], rw >= rn * (1.0 - wt["tolerance_rel"]))
                self.assertAlmostEqual(p["v014_gap_rel"], wt["v014"]["pairs"][0]["gap_rel"] if p["frequency_khz"] == 100.0 else wt["v014"]["pairs"][1]["gap_rel"], places=12)
                self.assertAlmostEqual(p["gap_rel_change_vs_v014"], p["gap_rel"] - p["v014_gap_rel"], places=12)
            self.assertEqual(bt["all_pairs_wider_higher"], bool(all(p["wider_higher"] for p in bt["pairs"]) and bt["pairs_checked"] == bt["pairs_expected"]))
        self.assertTrue(wt["all_boxes_all_pairs_wider_higher"])
        self.assertTrue(wt["width_trend_robust_to_airbox"])
        conc = summary["conclusion"]
        self.assertTrue(conc["v014_available"])
        self.assertTrue(conc["v014_width_trend_wider_higher"])
        self.assertTrue(conc["width_trend_preserved_in_all_boxes"])
        self.assertTrue(conc["width_trend_robust_to_airbox"])
        self.assertEqual(conc["standard_vs_v014_max_abs_rel_diff_r_ac"], 0.0)
        self.assertTrue(conc["standard_vs_v014_all_within_1pct"])
        # box-change maxima re-derived from stored per-case runs
        for box_id in ("box60x40", "box80x50"):
            changes = {}
            for c in self.cases:
                std = c["runs"]["box30x20"]
                other = c["runs"][box_id]
                changes[c["case_id"]] = (other["r_ac_ohm"] - std["r_ac_ohm"]) / std["r_ac_ohm"]
            blk = summary["box_changes_vs_standard"][box_id]
            self.assertEqual(blk["ref_box_id"], "box30x20")
            self.assertEqual(blk["other_box_id"], box_id)
            self.assertEqual(blk["cases_available"], 4)
            mx_cid = max(changes, key=lambda cid: abs(changes[cid]))
            self.assertEqual(blk["max_abs_rel_change_r_ac_case"], mx_cid)
            self.assertAlmostEqual(blk["max_abs_rel_change_r_ac"], abs(changes[mx_cid]), places=12)
            for cid, v in changes.items():
                self.assertAlmostEqual(blk["per_case_rel_change_r_ac"][cid], v, places=12)
        exp = summary["box_sensitivity"]["expanded_vs_standard"]
        xl = summary["box_sensitivity"]["extra_large_vs_standard"]
        xl_exp = summary["box_sensitivity"]["extra_large_vs_expanded"]
        self.assertEqual(exp["max_abs_rel_change_r_ac"], summary["box_changes_vs_standard"]["box60x40"]["max_abs_rel_change_r_ac"])
        self.assertEqual(xl["max_abs_rel_change_r_ac"], summary["box_changes_vs_standard"]["box80x50"]["max_abs_rel_change_r_ac"])
        for blk, change in ((exp, summary["box_changes_vs_standard"]["box60x40"]), (xl, summary["box_changes_vs_standard"]["box80x50"])):
            for key in ("max_abs_rel_change_r_ac", "max_abs_rel_change_r_ac_case"):
                self.assertEqual(blk[key], change[key], key)
            per = change["per_case_rel_change_r_ac"]
            self.assertEqual(blk["cases_abs_gt_minor"], sorted(cid for cid, v in per.items() if abs(v) > 0.01))
            self.assertEqual(blk["cases_abs_gt_material"], sorted(cid for cid, v in per.items() if abs(v) > 0.05))
            self.assertEqual(blk["any_abs_gt_minor"], bool(blk["cases_abs_gt_minor"]))
            self.assertEqual(blk["any_abs_gt_material"], bool(blk["cases_abs_gt_material"]))
        self.assertEqual(conc["expanded_vs_standard_max_abs_rel_change_r_ac"], exp["max_abs_rel_change_r_ac"])
        self.assertEqual(conc["expanded_vs_standard_any_gt_1pct"], exp["any_abs_gt_minor"])
        self.assertEqual(conc["expanded_vs_standard_any_gt_5pct"], exp["any_abs_gt_material"])
        self.assertEqual(conc["extra_large_vs_expanded_max_abs_rel_change_r_ac"], xl_exp["max_abs_rel_change_r_ac"])
        self.assertEqual(conc["airbox_effect_on_r_ac_gt_1pct_any_box"], bool(exp["any_abs_gt_minor"] or xl["any_abs_gt_minor"]))
        self.assertEqual(conc["airbox_effect_on_r_ac_gt_5pct_any_box"], bool(exp["any_abs_gt_material"] or xl["any_abs_gt_material"]))
        # for the delivered study the tested boxes change R_ac by less than 1% in every case
        self.assertLess(exp["max_abs_rel_change_r_ac"], 0.01)
        self.assertLess(xl["max_abs_rel_change_r_ac"], 0.01)
        self.assertLess(xl_exp["max_abs_rel_change_r_ac"], 0.01)
        # gap in R_ac/R_dc remains clearly positive (wide > narrow) in every box
        for b in self.boxes:
            for p in wt["by_box"][b.box_id]["pairs"]:
                self.assertGreater(p["gap_rel"], 0.15)

    def test_summary_rederived_exactly_from_cases(self):
        s = self.data["summary"]
        # cases in artifact have JSON lists; summarize_study accepts plain metadata from JSON
        recomputed = airbox.summarize_study(
            self.cases,
            self.boxes,
            raw_cleanup=s["raw_cleanup"],
            skipped=self.data["skipped"],
            limitations=s["limitations"],
        )
        # Floating-point sums can differ in the last ulp between Python/libm
        # versions (e.g. 3.11 vs 3.13); non-float fields must match exactly and
        # floats within 1e-9 relative (or 1e-12 absolute near zero).
        def _assert_close(a, b, path="root"):
            if isinstance(a, float) and isinstance(b, float):
                self.assertTrue(
                    math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-12),
                    f"{path}: {a!r} != {b!r}",
                )
            elif isinstance(a, dict) and isinstance(b, dict):
                self.assertEqual(set(a), set(b), f"{path}: key mismatch")
                for key in a:
                    _assert_close(a[key], b[key], f"{path}.{key}")
            elif isinstance(a, list) and isinstance(b, list):
                self.assertEqual(len(a), len(b), f"{path}: length mismatch")
                for i, (x, y) in enumerate(zip(a, b)):
                    _assert_close(x, y, f"{path}[{i}]")
            else:
                self.assertEqual(a, b, path)

        _assert_close(recomputed, s)
        # core aggregates independent re-check
        self.assertEqual(s["cases_planned"], 4)
        self.assertEqual(s["solves_planned"], 12)
        self.assertEqual(s["solves_recorded"], 12)
        self.assertEqual(s["solves_solved"], 12)
        self.assertEqual(s["solves_passed_checks"], 12)
        self.assertFalse(s["skipped"])
        chk = s["checks"]
        self.assertTrue(chk["all_solved_runs_passed"])
        runs = [r for c in self.cases for r in c["runs"].values()]
        self.assertEqual(chk["max_kcl_current_residual_rel"], max(r["checks"]["kcl_current_residual_rel"] for r in runs))
        self.assertEqual(chk["max_kcl_block_current_residual_rel"], max(r["checks"]["kcl_block_current_residual_rel"] for r in runs))
        self.assertEqual(chk["max_power_identity_rel"], max(r["checks"]["power_identity_rel"] for r in runs))
        self.assertLessEqual(chk["max_kcl_current_residual_rel"], 1e-5)
        self.assertLessEqual(chk["max_kcl_block_current_residual_rel"], 1e-5)
        self.assertLessEqual(chk["max_power_identity_rel"], 1e-5)
        nodes = [r["mesh"]["nodes"] for r in runs]
        elems = [r["mesh"]["elements"] for r in runs]
        self.assertEqual(s["mesh"]["nodes_min"], min(nodes))
        self.assertEqual(s["mesh"]["nodes_max"], max(nodes))
        self.assertEqual(s["mesh"]["elements_min"], min(elems))
        self.assertEqual(s["mesh"]["elements_max"], max(elems))
        self.assertEqual(s["mesh"]["solves"], 12)
        for b in self.boxes:
            sub = [c["runs"][b.box_id] for c in self.cases]
            self.assertEqual(s["mesh"]["by_box"][b.box_id]["solves"], 4)
            self.assertEqual(s["mesh"]["by_box"][b.box_id]["nodes_min"], min(r["mesh"]["nodes"] for r in sub))
            self.assertEqual(s["mesh"]["by_box"][b.box_id]["nodes_max"], max(r["mesh"]["nodes"] for r in sub))
        self.assertEqual(s["raw_cleanup"]["file_count"], self.data["raw_cleanup"]["file_count"])
        self.assertEqual(s["raw_cleanup"]["total_bytes"], self.data["raw_cleanup"]["total_bytes"])
        self.assertTrue(s["raw_cleanup"]["all_deleted"])
        self.assertGreaterEqual(len(s["limitations"]), 8)
        self.assertTrue(any("NOT_RELEASED" in lim for lim in s["limitations"]))

    def test_cleanup_manifest_and_raw_files(self):
        raw = self.data["raw_cleanup"]
        self.assertEqual(raw["file_count"], 24)
        self.assertEqual(len(raw["files"]), 24)
        self.assertEqual(raw["total_bytes"], sum(f["bytes"] for f in raw["files"]))
        self.assertGreater(raw["total_bytes"], 10_000_000)
        self.assertTrue(raw["all_deleted"])
        self.assertFalse(raw["run_dir_exists_after_cleanup"])
        self.assertTrue(raw["temp_root_removed"])
        self.assertFalse(raw["temp_dir_exists_after_cleanup"])
        self.assertTrue(raw["completed"])
        self.assertEqual(raw["preexisting_entries_before_run"], [])
        names = [f["name"] for f in raw["files"]]
        self.assertEqual(len(set(names)), 24)
        manifest = {f["name"]: f for f in raw["files"]}
        self.assertEqual({Path(n).suffix for n in names}, {".fem", ".ans"})
        self.assertEqual(sum(1 for n in names if n.endswith(".fem")), 12)
        self.assertEqual(sum(1 for n in names if n.endswith(".ans")), 12)
        for f in raw["files"]:
            self.assertGreater(f["bytes"], 0, f["name"])
            self.assertEqual(len(f["sha256"]), 64)
            self.assertTrue(set(f["sha256"]) <= HEX, f["name"])
            self.assertTrue(f["deleted"], f["name"])
        per_solve_bytes = 0
        for c in self.cases:
            for box_id, r in c["runs"].items():
                self.assertEqual({f["name"] for f in r["raw_files"]}, {f"{c['case_id']}__{box_id}.fem", f"{c['case_id']}__{box_id}.ans"})
                for f in r["raw_files"]:
                    self.assertEqual(f, manifest[f["name"]])
                    self.assertTrue(f["deleted"])
                per_solve_bytes += sum(f["bytes"] for f in r["raw_files"])
        self.assertEqual(per_solve_bytes, raw["total_bytes"])
        self.assertFalse(Path(raw["run_dir"]).exists())
        self.assertFalse(Path(raw["temp_root"]).exists())
        leftovers = [p.name for p in ARTIFACT_DIR.iterdir() if p.suffix.lower() in (".fem", ".ans")]
        self.assertEqual(leftovers, [])
        self.assertLess(STUDY_JSON.stat().st_size, MAX_JSON_BYTES)
        self.assertLess(STUDY_MD.stat().st_size, MAX_MD_BYTES)
        aw = self.data["artifacts_written"]
        self.assertEqual(str(aw["json"]).replace("\\", "/").rsplit("/", 1)[-1], "airbox_sensitivity_v015.json")
        self.assertEqual(str(aw["md"]).replace("\\", "/").rsplit("/", 1)[-1], "airbox_sensitivity_v015.md")

    def test_markdown_matches_json(self):
        md = STUDY_MD.read_text(encoding="utf-8")
        d = self.data
        self.assertIn(f"`{d['status']}`", md)
        self.assertIn("airbox_sensitivity_v015.json", md)
        for cid in DEFAULT_CASE_IDS:
            self.assertIn(cid, md)
        for b in self.boxes:
            self.assertIn(b.box_id, md)
            self.assertIn(f"{b.width_mm:g}×{b.height_mm:g}", md)
        raw = d["raw_cleanup"]
        self.assertIn(str(raw["total_bytes"]), md)
        self.assertIn(f"{raw['file_count']} 个 .fem/.ans", md)
        self.assertIn("全部删除：`True`", md)
        self.assertIn("临时根目录已删除：`True`", md)
        self.assertIn("width_trend_robust_to_airbox=True", md)
        self.assertIn("综合：", md)
        self.assertNotIn("R_ac/R/dc", md)
        self.assertNotIn("R_ac/R_ac", md)
        for lim in d["summary"]["limitations"]:
            self.assertIn(lim, md)
        # per-case box deltas shown in the comparison table
        for c in self.cases:
            std = c["runs"]["box30x20"]
            exp = c["runs"]["box60x40"]
            rel = (exp["r_ac_ohm"] - std["r_ac_ohm"]) / std["r_ac_ohm"]
            self.assertIn(f"{rel * 100:+.3f}%", md)
        # markdown tables are well-formed
        block: list[str] = []
        blocks: list[list[str]] = []
        for line in md.splitlines() + [""]:
            if line.startswith("|"):
                block.append(line)
            elif block:
                blocks.append(block)
                block = []
        self.assertGreaterEqual(len(blocks), 4)
        for b in blocks:
            counts = {len(row.replace("\\|", "\x00").split("|")) for row in b}
            self.assertEqual(len(counts), 1, b[0])
            self.assertTrue(b[1].startswith("|---"), b[0])


@unittest.skipUnless(
    os.environ.get("PMDOS_RUN_FEMM_AC_AIRBOX") == "1",
    "set PMDOS_RUN_FEMM_AC_AIRBOX=1 to run two real FEMM air-box solves",
)
class TestAirboxLiveOptIn(unittest.TestCase):
    def test_real_femm_single_case_two_boxes_in_temp_only(self):
        env = femm_environment()
        if not env.get("available"):
            self.skipTest(f"FEMM/pyfemm unavailable: {env.get('error')}")
        base = airbox.DEFAULT_TEMP_ROOT
        base.mkdir(parents=True, exist_ok=True)
        run_tmp = Path(tempfile.mkdtemp(prefix="optin_", dir=str(base)))
        before = {p.name: _sha256_file(p) for p in ARTIFACT_DIR.iterdir() if p.is_file()} if ARTIFACT_DIR.exists() else {}
        try:
            cfg = airbox.AirboxStudyConfig(
                cases=((5.0, 0.5, 400.0),),
                boxes=(airbox.DEFAULT_BOXES[0], airbox.DEFAULT_BOXES[1]),
                time_budget_s=None,
            )
            res = airbox.run_airbox_study(
                cfg,
                out_path=run_tmp / "unused.json",
                md_path=run_tmp / "unused.md",
                temp_root=run_tmp,
                write_artifacts=False,
            )
            self.assertEqual(res["status"], airbox.STATUS_VERIFIED, res.get("errors"))
            self.assertEqual(res["errors"], [])
            self.assertEqual(res["skipped"], [])
            self.assertEqual(len(res["cases"]), 1)
            c = res["cases"][0]
            self.assertEqual(c["case_id"], "w5mm_t0p5mm_f400khz")
            self.assertEqual(set(c["runs"]), {"box30x20", "box60x40"})
            for r in c["runs"].values():
                self.assertTrue(r["solved"])
                self.assertTrue(r["checks"]["passed"])
                self.assertGreaterEqual(r["r_ac_over_r_dc"], 1.0)
                self.assertGreater(r["mesh"]["nodes"], 1000)
            std = c["runs"]["box30x20"]
            self.assertAlmostEqual(std["r_ac_over_r_dc"], V014_RATIOS["w5mm_t0p5mm_f400khz"], places=9)
            self.assertEqual(res["raw_cleanup"]["file_count"], 4)
            self.assertGreater(res["raw_cleanup"]["total_bytes"], 1000)
            self.assertTrue(res["raw_cleanup"]["all_deleted"])
            self.assertTrue(res["raw_cleanup"]["completed"])
            self.assertFalse(Path(res["raw_cleanup"]["run_dir"]).exists())
            self.assertFalse(run_tmp.exists())
            self.assertEqual(res["artifacts_written"], {"json": None, "md": None})
            after = {p.name: _sha256_file(p) for p in ARTIFACT_DIR.iterdir() if p.is_file()} if ARTIFACT_DIR.exists() else {}
            self.assertEqual(before, after)  # opt-in live test never touches artifacts/
        finally:
            shutil.rmtree(run_tmp, ignore_errors=True)
            if base.exists() and not any(base.iterdir()):
                base.rmdir()


if __name__ == "__main__":
    unittest.main()
