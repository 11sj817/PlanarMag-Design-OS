"""Offline-first tests for the compact real-FEMM 2-D AC single-foil scan (V0.1.4).

Default run (no FEMM needed):
  * pure-function tests of ``scripts/run_femm_ac_foil_scan.py`` (grid plan, case
    ids, 1-D deviation arithmetic, per-case gating checks, case record assembly,
    scan summary/trend aggregation, three-state classification, markdown helpers);
  * read-only re-derivation of the delivered ``foil_scan_v014.json`` / ``.md``
    when present: 18 cases, required fields, finite positive values, R_ac/R_dc
    increasing with frequency, R_ac >= R_dc, width-trend honesty, 1-D deviations
    recomputed with ``ac_reference_factors``, summary ranges, cleanup manifest
    (per-case size/SHA-256, deleted flags) and untouched V0.1.3 baseline.
Opt-in live run:
  * set PMDOS_RUN_FEMM_AC_FOIL_SCAN=1 to execute one real FEMM scan case in a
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

from planarmag.core.constants import COPPER_RHO_20_OHM_M  # noqa: E402
from planarmag.solvers.femm.ac_probe import (  # noqa: E402
    FemmAcFoilSpec,
    ac_reference_factors,
)
from planarmag.solvers.femm.adapter import femm_environment  # noqa: E402

_MOD_NAME = "pmdos_run_femm_ac_foil_scan"
_SPEC = importlib.util.spec_from_file_location(_MOD_NAME, ROOT / "scripts" / "run_femm_ac_foil_scan.py")
assert _SPEC is not None and _SPEC.loader is not None
scan = importlib.util.module_from_spec(_SPEC)
sys.modules[_MOD_NAME] = scan
_SPEC.loader.exec_module(scan)

ARTIFACT_DIR = ROOT / "artifacts" / "data_factory" / "femm_ac_probe"
SCAN_JSON = ARTIFACT_DIR / "foil_scan_v014.json"
SCAN_MD = ARTIFACT_DIR / "foil_scan_v014.md"
BASELINE_JSON = ARTIFACT_DIR / "ac_magnetics_probe.json"
HEX = set("0123456789abcdef")
MAX_JSON_BYTES = 500 * 1024


def _synthetic_case(
    cid: str,
    width_mm: float,
    thickness_mm: float,
    frequency_khz: float,
    ratio: float,
    *,
    nodes: int = 1000,
    elements: int = 2000,
    passed: bool = True,
    solved: bool = True,
) -> dict:
    """Minimal solved-case record with the keys consumed by summarize_scan."""
    f = frequency_khz * 1e3
    sym = 1.0 + 0.1 * ratio
    dow = 1.0 + 0.5 * ratio
    return {
        "case_id": cid,
        "representative": True,
        "width_mm": width_mm,
        "thickness_mm": thickness_mm,
        "frequency_khz": frequency_khz,
        "frequency_hz": f,
        "solved": solved,
        "mesh": {"nodes": nodes, "elements": elements},
        "r_dc_ohm": 1.0 / (width_mm * thickness_mm),
        "r_ac_ohm": ratio / (width_mm * thickness_mm),
        "x_ohm": 0.1,
        "r_ac_over_r_dc": ratio,
        "one_d": {
            "f_r_symmetric_slab": sym,
            "f_r_dowell_m1": dow,
            "rel_diff_vs_symmetric_slab": (ratio - sym) / sym,
            "rel_diff_vs_dowell_m1": (ratio - dow) / dow,
            "between_1d_brackets": min(sym, dow) < ratio < max(sym, dow),
        },
        "checks": {
            "kcl_current_residual_rel": 1e-12,
            "kcl_block_current_residual_rel": 1e-12,
            "power_identity_rel": 1e-10,
            "passed": passed,
        },
        "raw_files": [],
    }


def _synthetic_rec(r_ac_ohm: float, *, block_current: complex = 1.0 + 0j, i_res: float = 0.0, p_res: float = 1e-10) -> dict:
    """Minimal simulate_ac_foil_case() result consumed by build_case_record."""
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
        "timings_s": {"setup": 0.01, "solve": 0.02, "total": 0.03},
    }


class TestFoilScanPlanAndConfig(unittest.TestCase):
    def test_default_config_and_plan_order(self):
        cfg = scan.FoilScanConfig()
        self.assertEqual(cfg.mesh_copper_mm, 0.02)
        self.assertEqual(cfg.depth_m, 1.0)
        self.assertEqual(cfg.current_peak_a, 1.0)
        self.assertEqual(cfg.rho_ohm_m, COPPER_RHO_20_OHM_M)
        self.assertEqual(cfg.temperature_c, 20.0)
        plan = scan.plan_scan_cases(cfg)
        self.assertEqual(len(plan), 18)
        self.assertEqual(len({p["case_id"] for p in plan}), 18)
        rep = [p for p in plan if p["representative"]]
        other = [p for p in plan if not p["representative"]]
        self.assertEqual(len(rep), 12)
        self.assertEqual(len(other), 6)
        self.assertEqual({p["width_mm"] for p in rep}, {5.0, 20.0})
        self.assertEqual({p["width_mm"] for p in other}, {10.0})
        self.assertTrue(all(p["representative"] for p in plan[:12]))
        self.assertTrue(all(not p["representative"] for p in plan[12:]))
        for p in plan:
            self.assertEqual(set(p), {"case_id", "width_mm", "thickness_mm", "frequency_khz", "width_m", "thickness_m", "frequency_hz", "representative"})
            self.assertAlmostEqual(p["width_m"], p["width_mm"] * 1e-3, places=15)
            self.assertAlmostEqual(p["thickness_m"], p["thickness_mm"] * 1e-3, places=15)
            self.assertAlmostEqual(p["frequency_hz"], p["frequency_khz"] * 1e3, places=9)
            self.assertEqual(scan._safe_tag(p["case_id"]), p["case_id"])
        self.assertEqual({p["thickness_mm"] for p in plan}, {0.1, 0.35, 0.5})
        self.assertEqual({p["frequency_khz"] for p in plan}, {100.0, 400.0})

    def test_case_id_format(self):
        self.assertEqual(scan.case_id_for(5.0, 0.1, 100.0), "w5mm_t0p1mm_f100khz")
        self.assertEqual(scan.case_id_for(10.0, 0.35, 400.0), "w10mm_t0p35mm_f400khz")
        self.assertEqual(scan.case_id_for(20.0, 0.5, 400.0), "w20mm_t0p5mm_f400khz")
        ids = {scan.case_id_for(w, t, f) for w in (5, 10, 20) for t in (0.1, 0.35, 0.5) for f in (100, 400)}
        self.assertEqual(len(ids), 18)

    def test_config_validation_rejects_bad_inputs(self):
        with self.assertRaises(ValueError):
            scan.FoilScanConfig(widths_mm=())
        with self.assertRaises(ValueError):
            scan.FoilScanConfig(widths_mm=(5.0, 5.0))
        with self.assertRaises(ValueError):
            scan.FoilScanConfig(thicknesses_mm=(-0.1,))
        with self.assertRaises(ValueError):
            scan.FoilScanConfig(frequencies_khz=(0.0,))
        with self.assertRaises(ValueError):
            scan.FoilScanConfig(mesh_copper_mm=0.2)  # coarser than the 0.1 mm foil
        with self.assertRaises(ValueError):
            scan.FoilScanConfig(temperature_c=80.0)  # rho is fixed at 20 degC
        with self.assertRaises(ValueError):
            scan.FoilScanConfig(box_half_x_m=10.05e-3)  # < 0.1 mm clearance for w=20 mm
        with self.assertRaises(ValueError):
            scan.FoilScanConfig(time_budget_s=0.0)
        ok = scan.FoilScanConfig(time_budget_s=None)
        self.assertIsNone(ok.time_budget_s)

    def test_spec_for_case_matches_shared_settings(self):
        cfg = scan.FoilScanConfig()
        for entry in scan.plan_scan_cases(cfg)[::5]:
            spec = scan.spec_for_case(cfg, entry)
            self.assertIsInstance(spec, FemmAcFoilSpec)
            self.assertAlmostEqual(spec.width_m, entry["width_m"])
            self.assertAlmostEqual(spec.thickness_m, entry["thickness_m"])
            self.assertAlmostEqual(spec.depth_m, 1.0)
            self.assertAlmostEqual(spec.mesh_copper_m, 0.02e-3)
            self.assertAlmostEqual(spec.mesh_air_m, 0.5e-3)
            self.assertAlmostEqual(spec.rho_ohm_m, 1.724e-8)
            self.assertAlmostEqual(spec.sigma_ms_per_m, 1.0 / 1.724e-8 / 1e6, places=9)
            self.assertEqual(spec.current_peak_a, 1.0)
            self.assertEqual(spec.ac_frequencies_hz, (entry["frequency_hz"],))
            expected_rdc = 1.724e-8 * 1.0 / (spec.width_m * spec.thickness_m)
            self.assertAlmostEqual(spec.r_dc_analytic_ohm, expected_rdc, places=15)

    def test_parse_floats(self):
        self.assertEqual(scan._parse_floats("5, 10,20", "x"), (5.0, 10.0, 20.0))
        with self.assertRaises(ValueError):
            scan._parse_floats("", "x")
        with self.assertRaises(ValueError):
            scan._parse_floats("5,abc", "x")


class TestPureDeviationAndChecks(unittest.TestCase):
    def test_one_d_deviations_match_probe_reference(self):
        spec = FemmAcFoilSpec()  # 10 mm x 0.5 mm baseline
        ref = ac_reference_factors(spec, 400e3)
        self.assertAlmostEqual(ref["f_r_symmetric_slab"], 2.355339, places=5)
        self.assertAlmostEqual(ref["f_r_dowell_m1"], 4.784565, places=5)
        dev = scan.one_d_deviations(3.7065116310180395, ref["f_r_symmetric_slab"], ref["f_r_dowell_m1"])
        self.assertAlmostEqual(dev["rel_diff_vs_symmetric_slab"], 0.5736638005175412, places=9)
        self.assertAlmostEqual(dev["rel_diff_vs_dowell_m1"], -0.2253190564061179, places=9)
        self.assertTrue(dev["between_1d_brackets"])
        # above both 1-D references (thin foil / strong 2-D edge crowding case)
        dev2 = scan.one_d_deviations(1.4592, 1.0047, 1.0723)
        self.assertFalse(dev2["between_1d_brackets"])
        self.assertGreater(dev2["rel_diff_vs_symmetric_slab"], 0.0)
        self.assertGreater(dev2["rel_diff_vs_dowell_m1"], 0.0)
        # below both 1-D references
        dev3 = scan.one_d_deviations(0.9, 1.0, 1.2)
        self.assertFalse(dev3["between_1d_brackets"])
        self.assertAlmostEqual(dev3["rel_diff_vs_symmetric_slab"], -0.1, places=12)
        self.assertAlmostEqual(dev3["rel_diff_vs_dowell_m1"], -0.25, places=12)

    def test_one_d_deviations_rejects_bad_inputs(self):
        for bad in (0.0, -1.0, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                scan.one_d_deviations(bad, 1.0, 1.1)
            with self.assertRaises(ValueError):
                scan.one_d_deviations(1.0, bad, 1.1)
            with self.assertRaises(ValueError):
                scan.one_d_deviations(1.0, 1.0, bad)

    def test_evaluate_case_checks_pass_and_fail(self):
        ok = scan.evaluate_case_checks(
            r_ac_ohm=0.006, r_dc_ohm=0.003448, x_ohm=0.2,
            kcl_current_residual_rel=1e-12, kcl_block_current_residual_rel=1e-11, power_identity_rel=1e-10,
        )
        self.assertTrue(ok["passed"])
        for key in ("finite_positive", "r_ac_ge_r_dc", "kcl_current_ok", "kcl_block_current_ok", "power_identity_ok"):
            self.assertTrue(ok[key], key)
        # R_ac below R_dc
        low = scan.evaluate_case_checks(
            r_ac_ohm=0.003, r_dc_ohm=0.003448, x_ohm=0.2,
            kcl_current_residual_rel=0.0, kcl_block_current_residual_rel=0.0, power_identity_rel=0.0,
        )
        self.assertFalse(low["r_ac_ge_r_dc"])
        self.assertFalse(low["passed"])
        # KCL / block KCL / power / non-finite failures
        cases = {
            "kcl_current_ok": {"kcl_current_residual_rel": 1e-4},
            "kcl_block_current_ok": {"kcl_block_current_residual_rel": 1e-4},
            "power_identity_ok": {"power_identity_rel": 1e-4},
            "finite_positive": {"r_ac_ohm": float("nan")},
        }
        base = dict(
            r_ac_ohm=0.006, r_dc_ohm=0.003448, x_ohm=0.2,
            kcl_current_residual_rel=0.0, kcl_block_current_residual_rel=0.0, power_identity_rel=0.0,
        )
        for flag, override in cases.items():
            kwargs = dict(base, **override)
            out = scan.evaluate_case_checks(**kwargs)
            self.assertFalse(out[flag], flag)
            self.assertFalse(out["passed"], flag)

    def test_build_case_record_from_synthetic_result(self):
        cfg = scan.FoilScanConfig()
        entry = scan.plan_scan_cases(cfg)[0]
        spec = scan.spec_for_case(cfg, entry)
        r_dc = spec.r_dc_analytic_ohm
        rec = _synthetic_rec(1.5 * r_dc, block_current=1.0 + 1e-12j)
        case = scan.build_case_record(entry, rec, spec)
        self.assertEqual(case["case_id"], entry["case_id"])
        self.assertTrue(case["solved"])
        self.assertAlmostEqual(case["r_dc_ohm"], r_dc, places=15)
        self.assertAlmostEqual(case["r_ac_ohm"], 1.5 * r_dc, places=15)
        self.assertAlmostEqual(case["r_ac_over_r_dc"], 1.5, places=12)
        ref = ac_reference_factors(spec, entry["frequency_hz"])
        self.assertAlmostEqual(case["one_d"]["f_r_symmetric_slab"], ref["f_r_symmetric_slab"], places=12)
        self.assertAlmostEqual(case["one_d"]["f_r_dowell_m1"], ref["f_r_dowell_m1"], places=12)
        self.assertAlmostEqual(
            case["one_d"]["rel_diff_vs_symmetric_slab"],
            (1.5 - ref["f_r_symmetric_slab"]) / ref["f_r_symmetric_slab"], places=12,
        )
        self.assertTrue(case["checks"]["passed"])
        self.assertLess(case["checks"]["kcl_block_current_residual_rel"], 1e-9)
        self.assertEqual(case["mesh"], {"nodes": 1234, "elements": 2345})
        # block-integral current divergence must fail the block-KCL check
        bad = scan.build_case_record(entry, _synthetic_rec(1.5 * r_dc, block_current=1.2 + 0j), spec)
        self.assertAlmostEqual(bad["checks"]["kcl_block_current_residual_rel"], 0.2, places=12)
        self.assertFalse(bad["checks"]["passed"])
        # failed case record keeps numeric fields null and records the error
        failed = scan.failed_case_record(entry, "analyze", "simulated crash")
        self.assertFalse(failed["solved"])
        self.assertIsNone(failed["r_ac_ohm"])
        self.assertEqual(failed["error"], {"stage": "analyze", "message": "simulated crash"})

    def test_summarize_scan_ranges_and_trends(self):
        # 2 widths x 1 thickness x 2 frequencies
        cases = [
            _synthetic_case("n_lo", 5.0, 0.5, 100.0, 1.80, nodes=900, elements=1800),
            _synthetic_case("n_hi", 5.0, 0.5, 400.0, 3.30, nodes=900, elements=1800),
            _synthetic_case("w_lo", 20.0, 0.5, 100.0, 2.10, nodes=3800, elements=7600),
            _synthetic_case("w_hi", 20.0, 0.5, 400.0, 4.10, nodes=3800, elements=7600),
        ]
        s = scan.summarize_scan(cases, raw_cleanup={"file_count": 0}, limitations=["lim"])
        self.assertEqual(s["cases_recorded"], 4)
        self.assertEqual(s["cases_solved"], 4)
        self.assertEqual(s["cases_passed_checks"], 4)
        r = s["r_ac_over_r_dc"]
        self.assertEqual(r["overall"]["min"], 1.80)
        self.assertEqual(r["overall"]["max"], 4.10)
        self.assertEqual(r["overall"]["min_case"], "n_lo")
        self.assertEqual(r["overall"]["max_case"], "w_hi")
        self.assertEqual(r["by_frequency_khz"]["100"]["min"], 1.80)
        self.assertEqual(r["by_frequency_khz"]["100"]["max"], 2.10)
        self.assertEqual(r["by_frequency_khz"]["400"]["max_case"], "w_hi")
        t = r["by_thickness_mm"]["0.5"]
        self.assertEqual(t["widths_mm"], [5.0, 20.0])
        self.assertEqual(t["overall"]["min"], 1.80)
        self.assertEqual(t["overall"]["max"], 4.10)
        self.assertEqual(r["by_width_mm"]["5"]["by_frequency_khz"]["400"]["max"], 3.30)
        self.assertEqual(r["by_width_mm"]["20"]["overall"]["min"], 2.10)
        fm = s["trends"]["frequency_monotonic"]
        self.assertEqual(fm["pairs_checked"], 2)
        self.assertEqual(fm["pairs_satisfied"], 2)
        self.assertTrue(fm["all_ok"])
        wo = s["trends"]["width_ordering"]
        self.assertEqual(wo["pairs_checked"], 2)
        self.assertEqual(wo["pairs_ordered"], 0)
        self.assertFalse(wo["all_ok"])
        wr = s["trends"]["wider_ordering"]
        self.assertEqual(wr["pairs_checked"], 2)
        self.assertEqual(wr["pairs_ordered"], 2)
        self.assertTrue(wr["all_ok"])
        self.assertEqual(s["mesh"], {"cases": 4, "nodes_min": 900, "nodes_max": 3800, "elements_min": 1800, "elements_max": 7600})
        self.assertEqual(s["raw_cleanup"], {"file_count": 0})
        self.assertEqual(s["limitations"], ["lim"])
        # flip the width hypothesis: narrower larger -> width_ordering true, wider false
        flipped = copy.deepcopy(cases)
        for c in flipped:
            if c["width_mm"] == 5.0:
                c["r_ac_over_r_dc"] += 2.0
        s2 = scan.summarize_scan(flipped)
        self.assertTrue(s2["trends"]["width_ordering"]["all_ok"])
        self.assertFalse(s2["trends"]["wider_ordering"]["all_ok"])
        self.assertEqual(len(s2["trends"]["wider_ordering"]["failing"]), 2)
        # failed case is counted as recorded but not solved; empty input is safe
        bad_entry = dict(scan.plan_scan_cases(scan.FoilScanConfig())[0], case_id="bad")
        with_failed = cases + [scan.failed_case_record(bad_entry, "analyze", "boom")]
        s3 = scan.summarize_scan(with_failed)
        self.assertEqual(s3["cases_recorded"], 5)
        self.assertEqual(s3["cases_solved"], 4)
        empty = scan.summarize_scan([])
        self.assertEqual(empty["cases_solved"], 0)
        self.assertIsNone(empty["r_ac_over_r_dc"]["overall"])
        self.assertIsNone(empty["mesh"]["nodes_min"])
        self.assertTrue(empty["trends"]["frequency_monotonic"]["all_ok"])

    def test_classify_scan_status(self):
        good = _synthetic_case("a", 5.0, 0.5, 100.0, 1.5)
        bad_check = _synthetic_case("b", 5.0, 0.5, 400.0, 2.0, passed=False)
        failed = {"case_id": "c", "solved": False, "checks": None}
        self.assertEqual(scan.classify_scan_status([good]), scan.STATUS_VERIFIED)
        self.assertEqual(scan.classify_scan_status([good], extra_checks={"frequency_monotonic_all": True}), scan.STATUS_VERIFIED)
        self.assertEqual(scan.classify_scan_status([good], extra_checks={"frequency_monotonic_all": False}), scan.STATUS_FAILED)
        self.assertEqual(scan.classify_scan_status([good, bad_check]), scan.STATUS_FAILED)
        self.assertEqual(scan.classify_scan_status([good, failed]), scan.STATUS_FAILED)
        self.assertEqual(scan.classify_scan_status([]), scan.STATUS_UNVERIFIED)
        self.assertEqual(scan.classify_scan_status([], live_error="lock timeout"), scan.STATUS_UNVERIFIED)
        self.assertEqual(scan.classify_scan_status([failed], live_error="session died"), scan.STATUS_UNVERIFIED)
        self.assertIn(scan.STATUS_VERIFIED, scan.ALLOWED_STATUSES)

    def test_markdown_helpers(self):
        self.assertEqual(scan._md_cell("|a|b|"), "\\|a\\|b\\|")
        self.assertEqual(scan._fmt_range(None), "-")
        self.assertEqual(scan._fmt_range({"min": 1.0, "max": 2.5}), "1.0000 - 2.5000")
        self.assertEqual(scan._fmt_range({"min": 0.1, "max": 0.25}, pct=True), "+10.00% .. +25.00%")


def _sha256_file(path: Path) -> str:
    import hashlib

    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _range_pairs(cases: list[dict], key_fn) -> dict:
    vals = [(float(key_fn(c)), c["case_id"]) for c in cases if key_fn(c) is not None]
    lo = min(vals, key=lambda t: (t[0], t[1]))
    hi = max(vals, key=lambda t: (t[0], t[1]))
    return {"min": lo[0], "max": hi[0], "min_case": lo[1], "max_case": hi[1]}


class TestFoilScanArtifactReadOnly(unittest.TestCase):
    """Re-derive the saved real-FEMM scan artifact from its own numbers (no FEMM, no writes)."""

    @classmethod
    def setUpClass(cls):
        if not SCAN_JSON.exists():
            raise unittest.SkipTest(f"foil scan artifact not generated yet: {SCAN_JSON}")
        cls.data = json.loads(SCAN_JSON.read_text(encoding="utf-8"))
        cls.cases = cls.data["cases"]
        cls.by_id = {c["case_id"]: c for c in cls.cases}

    def test_metadata_grid_and_solver(self):
        d = self.data
        self.assertEqual(d["schema_version"], "1.0")
        self.assertEqual(d["scan_id"], "femm_ac_foil_scan_v014")
        self.assertIn(d["status"], scan.ALLOWED_STATUSES)
        self.assertEqual(d["status"], scan.STATUS_VERIFIED)
        self.assertEqual(d["errors"], [])
        self.assertEqual(set(d), {"schema_version", "scan_id", "kind", "status", "status_meaning", "metadata", "cases", "summary", "raw_cleanup", "errors", "status_rationale", "artifacts_written", "timings_s"})
        meta = d["metadata"]
        self.assertTrue(meta["timestamps_utc"]["started"].endswith("+00:00"))
        self.assertTrue(meta["timestamps_utc"]["finished"].endswith("+00:00"))
        self.assertGreater(meta["timestamps_utc"]["elapsed_s"], 0.0)
        self.assertGreater(d["timings_s"]["cases_phase_s"], 0.0)
        self.assertGreaterEqual(d["timings_s"]["total_s"], d["timings_s"]["cases_phase_s"])
        solver = meta["solver"]
        self.assertIn("FEMM 4.2", solver["name"])
        self.assertEqual(solver["tier_tag"], "L2_FEMM_2D_AC_SCAN")
        self.assertEqual(solver["pyfemm_version"], "0.1.4")
        model = meta["model"]
        st = model["settings"]
        self.assertEqual(st["widths_mm"], [5.0, 10.0, 20.0])
        self.assertEqual(st["thicknesses_mm"], [0.1, 0.35, 0.5])
        self.assertEqual(st["frequencies_khz"], [100.0, 400.0])
        self.assertEqual(st["mesh_copper_mm"], 0.02)
        self.assertEqual(st["depth_m"], 1.0)
        self.assertEqual(st["current_peak_a"], 1.0)
        self.assertEqual(st["rho_ohm_m"], COPPER_RHO_20_OHM_M)
        self.assertEqual(st["temperature_c"], 20.0)
        self.assertAlmostEqual(model["material"]["sigma_ms_per_m"], 1.0 / COPPER_RHO_20_OHM_M / 1e6, places=9)
        self.assertEqual(model["mesh"]["copper_block_mesh_mm"], 0.02)
        self.assertEqual(model["excitation"]["turns"], 1)
        self.assertEqual(model["geometry"]["depth_m"], 1.0)
        self.assertAlmostEqual(model["geometry"]["air_box_half_x_mm"], 15.0)
        self.assertAlmostEqual(model["geometry"]["air_box_half_y_mm"], 10.0)
        grid = meta["grid"]
        plan = scan.plan_scan_cases(scan.FoilScanConfig())
        self.assertEqual(grid["requested"]["n_cases_planned"], 18)
        self.assertEqual(grid["planned_case_ids"], [p["case_id"] for p in plan])
        self.assertEqual(grid["representative_case_ids"], [p["case_id"] for p in plan if p["representative"]])
        self.assertEqual(len(grid["representative_case_ids"]), 12)
        self.assertEqual(len(grid["non_representative_case_ids"]), 6)
        self.assertEqual(grid["executed_case_ids"], [p["case_id"] for p in plan])
        self.assertEqual(grid["skipped_cases"], [])
        self.assertFalse(grid["reduced_due_to_time_budget"])
        self.assertFalse(grid["reduced_to_12_representative_cases"])
        self.assertIsNone(grid["reduction_note"])
        self.assertIn("full requested 18-case grid", grid["selection"])
        # V0.1.3 baseline: recorded hashes match the current files and unchanged=True
        bref = meta["baseline_v013_reference"]
        self.assertTrue(bref["read_only"])
        self.assertTrue(bref["unchanged"])
        self.assertEqual(bref["sha256_before"], bref["sha256_after"])
        self.assertTrue(BASELINE_JSON.exists())
        self.assertEqual(bref["sha256_after"], _sha256_file(BASELINE_JSON))
        base_md = ARTIFACT_DIR / "ac_magnetics_probe.md"
        self.assertEqual(bref["md_sha256_before"], bref["md_sha256_after"])
        if base_md.exists():
            self.assertEqual(bref["md_sha256_after"], _sha256_file(base_md))
        # overlapping 10 x 0.5 mm cases re-derived from the read-only baseline JSON
        bdata = json.loads(BASELINE_JSON.read_text(encoding="utf-8"))
        ov = bref["overlap_check"]
        self.assertTrue(ov["available"])
        self.assertEqual(len(ov["cases"]), 2)
        max_rel = 0.0
        for item in ov["cases"]:
            c = self.by_id[item["case_id"]]
            self.assertAlmostEqual(c["width_mm"], 10.0)
            self.assertAlmostEqual(c["thickness_mm"], 0.5)
            key = f"{int(c['frequency_khz'])}_khz"
            r_base = bdata["one_d_references"][key]["r_ac_femm_ohm"]
            self.assertAlmostEqual(item["r_ac_baseline_ohm"], r_base, places=15)
            self.assertAlmostEqual(item["r_ac_scan_ohm"], c["r_ac_ohm"], places=15)
            rel = (c["r_ac_ohm"] - r_base) / r_base
            self.assertAlmostEqual(item["rel_diff"], rel, places=12)
            max_rel = max(max_rel, abs(rel))
        self.assertAlmostEqual(ov["max_abs_rel_diff"], max_rel, places=12)
        self.assertEqual(ov["max_abs_rel_diff"], d["summary"]["baseline_v013_overlap"]["max_abs_rel_diff"])
        self.assertLess(max_rel, 0.01)  # 0.02 mm scan mesh vs 0.015 mm baseline mesh: small sanity difference
        self.assertTrue(d["summary"]["baseline_v013_overlap"]["unchanged"])


    def test_cases_fields_finite_positive_and_postchecks(self):
        self.assertEqual(len(self.cases), 18)
        cfg = scan.FoilScanConfig()
        plan = {p["case_id"]: p for p in scan.plan_scan_cases(cfg)}
        self.assertEqual(set(self.by_id), set(plan))
        self.assertEqual(len({(c["width_mm"], c["thickness_mm"], c["frequency_khz"]) for c in self.cases}), 18)
        self.assertEqual({c["width_mm"] for c in self.cases}, {5.0, 10.0, 20.0})
        self.assertEqual({c["thickness_mm"] for c in self.cases}, {0.1, 0.35, 0.5})
        self.assertEqual({c["frequency_khz"] for c in self.cases}, {100.0, 400.0})
        for c in self.cases:
            cid = c["case_id"]
            p = plan[cid]
            self.assertEqual(cid, scan.case_id_for(c["width_mm"], c["thickness_mm"], c["frequency_khz"]))
            self.assertTrue(c["solved"], cid)
            self.assertIsNone(c["error"], cid)
            self.assertEqual(c["representative"], p["representative"], cid)
            self.assertAlmostEqual(c["width_m"], c["width_mm"] * 1e-3, places=15)
            self.assertAlmostEqual(c["thickness_m"], c["thickness_mm"] * 1e-3, places=15)
            self.assertAlmostEqual(c["frequency_hz"], c["frequency_khz"] * 1e3, places=9)
            self.assertEqual(c["mesh_copper_mm"], 0.02)
            for key in ("mesh", "r_dc_ohm", "r_ac_ohm", "x_ohm", "r_ac_over_r_dc", "one_d", "checks", "timings_s"):
                self.assertIn(key, c, f"{cid}:{key}")
            for key in ("r_dc_ohm", "r_ac_ohm", "x_ohm", "r_ac_over_r_dc", "skin_depth_m", "penetration_ratio_delta"):
                v = c[key]
                self.assertIsInstance(v, (int, float), f"{cid}:{key}")
                self.assertTrue(math.isfinite(v) and v > 0, f"{cid}:{key}={v!r}")
            nodes, elems = c["mesh"]["nodes"], c["mesh"]["elements"]
            self.assertIsInstance(nodes, int)
            self.assertIsInstance(elems, int)
            self.assertGreater(nodes, 1000, cid)
            self.assertGreater(elems, nodes, cid)
            spec = scan.spec_for_case(cfg, p)
            self.assertAlmostEqual(c["r_dc_ohm"], spec.r_dc_analytic_ohm, delta=1e-15 + 1e-12 * abs(c["r_dc_ohm"]), msg=cid)
            self.assertAlmostEqual(c["r_ac_over_r_dc"], c["r_ac_ohm"] / c["r_dc_ohm"], delta=1e-9, msg=cid)
            # R_ac >= R_dc (eddy currents can only raise the AC resistance here)
            self.assertGreaterEqual(c["r_ac_ohm"], c["r_dc_ohm"], cid)
            self.assertGreaterEqual(c["r_ac_over_r_dc"], 1.0, cid)
            # 1-D references and signed deviations re-derived independently
            ref = ac_reference_factors(spec, c["frequency_hz"])
            od = c["one_d"]
            self.assertAlmostEqual(od["f_r_symmetric_slab"], ref["f_r_symmetric_slab"], places=12, msg=cid)
            self.assertAlmostEqual(od["f_r_dowell_m1"], ref["f_r_dowell_m1"], places=12, msg=cid)
            self.assertAlmostEqual(c["skin_depth_m"], ref["skin_depth_m"], delta=1e-15, msg=cid)
            self.assertAlmostEqual(c["penetration_ratio_delta"], ref["penetration_ratio_delta"], places=12, msg=cid)
            dev = scan.one_d_deviations(c["r_ac_over_r_dc"], od["f_r_symmetric_slab"], od["f_r_dowell_m1"])
            self.assertAlmostEqual(od["rel_diff_vs_symmetric_slab"], dev["rel_diff_vs_symmetric_slab"], places=12, msg=cid)
            self.assertAlmostEqual(od["rel_diff_vs_dowell_m1"], dev["rel_diff_vs_dowell_m1"], places=12, msg=cid)
            self.assertEqual(od["between_1d_brackets"], dev["between_1d_brackets"], cid)
            self.assertAlmostEqual(od["rel_diff_vs_symmetric_slab"], (c["r_ac_over_r_dc"] - ref["f_r_symmetric_slab"]) / ref["f_r_symmetric_slab"], places=12)
            # KCL / block KCL / power identity / gating flags
            chk = c["checks"]
            self.assertIn("kcl_block_current_residual_rel", chk)
            self.assertTrue(chk["finite_positive"], cid)
            self.assertTrue(chk["r_ac_ge_r_dc"], cid)
            self.assertTrue(chk["kcl_current_ok"], cid)
            self.assertTrue(chk["kcl_block_current_ok"], cid)
            self.assertTrue(chk["power_identity_ok"], cid)
            self.assertTrue(chk["passed"], cid)
            self.assertGreaterEqual(chk["kcl_current_residual_rel"], 0.0)
            self.assertGreaterEqual(chk["kcl_block_current_residual_rel"], 0.0)
            self.assertGreaterEqual(chk["power_identity_rel"], 0.0)
            self.assertLessEqual(chk["kcl_current_residual_rel"], 1e-5, cid)
            self.assertLessEqual(chk["kcl_block_current_residual_rel"], 1e-5, cid)
            self.assertLessEqual(chk["power_identity_rel"], 1e-5, cid)
            expected_p = 0.5 * c["r_ac_ohm"]  # I_peak = 1 A: 0.5*Re(V*I*) = 0.5*R_ac
            self.assertAlmostEqual(chk["expected_power_from_circuit_w"], expected_p, delta=1e-15 + 1e-9 * expected_p, msg=cid)
            self.assertAlmostEqual(chk["block_resistive_loss_w"], expected_p, delta=1e-15 + 1e-5 * expected_p, msg=cid)
            rel_p = abs(chk["block_resistive_loss_w"] - chk["expected_power_from_circuit_w"]) / chk["expected_power_from_circuit_w"]
            self.assertAlmostEqual(chk["power_identity_rel"], rel_p, delta=1e-9 + 1e-6 * rel_p, msg=cid)
            t = c["timings_s"]
            for k in ("setup", "solve", "total"):
                self.assertTrue(math.isfinite(t[k]) and t[k] > 0, f"{cid}:{k}")
            self.assertEqual(len(c["raw_files"]), 2, cid)


    def test_physical_trends_frequency_and_resistance(self):
        # every case: R_ac >= R_dc, and R_ac/R_ac rises with frequency at fixed (w, t)
        self.assertTrue(all(c["r_ac_ohm"] >= c["r_dc_ohm"] for c in self.cases))
        pairs = {}
        for c in self.cases:
            pairs.setdefault((c["width_mm"], c["thickness_mm"]), {})[c["frequency_khz"]] = c
        self.assertEqual(len(pairs), 9)
        for key, fr in pairs.items():
            lo, hi = fr[100.0], fr[400.0]
            self.assertGreater(hi["r_ac_over_r_dc"], lo["r_ac_over_r_dc"], key)
            self.assertGreater(hi["r_ac_ohm"], lo["r_ac_ohm"], key)
            self.assertEqual(hi["mesh"]["nodes"], lo["mesh"]["nodes"], key)  # same geometry/mesh
        fm = self.data["summary"]["trends"]["frequency_monotonic"]
        self.assertEqual(fm["pairs_checked"], 9)
        self.assertEqual(fm["pairs_satisfied"], 9)
        self.assertTrue(fm["all_ok"])
        self.assertEqual(fm["failing"], [])
        # thickness trend at fixed (w, f): thicker foil has larger R_ac/R_dc in this grid
        for w in (5.0, 10.0, 20.0):
            for f in (100.0, 400.0):
                by_t = {c["thickness_mm"]: c["r_ac_over_r_dc"] for c in self.cases if c["width_mm"] == w and c["frequency_khz"] == f}
                self.assertLess(by_t[0.1], by_t[0.35], (w, f))
                self.assertLess(by_t[0.35], by_t[0.5], (w, f))

    def test_width_trend_is_monotonic_and_honestly_recorded(self):
        """Check the width trend against the pre-registered hypothesis without hiding a contradiction.

        Pre-registered hypothesis: narrower foil -> larger or equal edge crowding (R_ac/R_dc not smaller).
        The real isolated-foil FEMM data may instead be monotonic in the opposite direction; the
        artifact must record that honestly (width_ordering.all_ok reflects the hypothesis, and the
        observed direction is exposed in wider_ordering + markdown).
        """
        summary = self.data["summary"]["trends"]
        wo, wr = summary["width_ordering"], summary["wider_ordering"]
        tol = wo["tolerance_rel"]
        self.assertEqual(tol, wr["tolerance_rel"])
        self.assertIn("pre_registered_hypothesis", wo)
        narrow_ok, wide_ok, checked = 0, 0, 0
        for t in (0.1, 0.35, 0.5):
            for f in (100.0, 400.0):
                grp = sorted([c for c in self.cases if c["thickness_mm"] == t and c["frequency_khz"] == f], key=lambda c: c["width_mm"])
                self.assertEqual([c["width_mm"] for c in grp], [5.0, 10.0, 20.0])
                for narrow, wide in zip(grp, grp[1:]):
                    checked += 1
                    rn, rw = narrow["r_ac_over_r_dc"], wide["r_ac_over_r_dc"]
                    narrow_ok += int(rn >= rw * (1.0 - tol))
                    wide_ok += int(rw >= rn * (1.0 - tol))
        self.assertEqual(checked, 12)
        self.assertEqual(wo["pairs_checked"], checked)
        self.assertEqual(wr["pairs_checked"], checked)
        self.assertEqual(wo["pairs_ordered"], narrow_ok)
        self.assertEqual(wr["pairs_ordered"], wide_ok)
        self.assertEqual(wo["all_ok"], narrow_ok == checked)
        self.assertEqual(wr["all_ok"], wide_ok == checked)
        # the width trend must be uniform in exactly one direction over this grid
        self.assertTrue((narrow_ok == checked) != (wide_ok == checked), (narrow_ok, wide_ok))
        if narrow_ok != checked:
            # real data contradict the pre-registered narrower-crowding hypothesis: require full reverse ordering
            self.assertEqual(narrow_ok, 0)
            self.assertTrue(wr["all_ok"])
            self.assertEqual(wr["failing"], [])
            md = SCAN_MD.read_text(encoding="utf-8")
            self.assertIn("\u5b9e\u9645\u89c2\u6d4b\u65b9\u5411", md)  # "observed direction"
            self.assertIn("\u76f8\u53cd", md)  # "opposite/contradicts"


    def test_summary_ranges_and_aggregates_rederived(self):
        s = self.data["summary"]
        cases = self.cases
        self.assertEqual(s["cases_recorded"], 18)
        self.assertEqual(s["cases_solved"], 18)
        self.assertEqual(s["cases_passed_checks"], 18)
        r = s["r_ac_over_r_dc"]
        self.assertEqual(r["overall"], _range_pairs(cases, lambda c: c["r_ac_over_r_dc"]))
        for fk in ("100", "400"):
            sub = [c for c in cases if c["frequency_khz"] == float(fk)]
            self.assertEqual(r["by_frequency_khz"][fk], _range_pairs(sub, lambda c: c["r_ac_over_r_dc"]))
        for tk, entry in r["by_thickness_mm"].items():
            sub = [c for c in cases if c["thickness_mm"] == float(tk)]
            self.assertEqual(entry["thickness_mm"], float(tk))
            self.assertEqual(entry["widths_mm"], [5.0, 10.0, 20.0])
            self.assertEqual(entry["overall"], _range_pairs(sub, lambda c: c["r_ac_over_r_dc"]))
            for fk in ("100", "400"):
                subf = [c for c in sub if c["frequency_khz"] == float(fk)]
                self.assertEqual(entry["by_frequency_khz"][fk], _range_pairs(subf, lambda c: c["r_ac_over_r_dc"]))
        for wk, entry in r["by_width_mm"].items():
            sub = [c for c in cases if c["width_mm"] == float(wk)]
            self.assertEqual(entry["thicknesses_mm"], [0.1, 0.35, 0.5])
            self.assertEqual(entry["overall"], _range_pairs(sub, lambda c: c["r_ac_over_r_dc"]))
            for fk in ("100", "400"):
                subf = [c for c in sub if c["frequency_khz"] == float(fk)]
                self.assertEqual(entry["by_frequency_khz"][fk], _range_pairs(subf, lambda c: c["r_ac_over_r_dc"]))
        # 1-D deviation ranges
        od = s["one_d_deviation"]
        for key, od_key in (("vs_symmetric_slab", "rel_diff_vs_symmetric_slab"), ("vs_dowell_m1", "rel_diff_vs_dowell_m1")):
            self.assertEqual(od[key]["overall"], _range_pairs(cases, lambda c: c["one_d"][od_key]))
            for fk in ("100", "400"):
                sub = [c for c in cases if c["frequency_khz"] == float(fk)]
                self.assertEqual(od[key]["by_frequency_khz"][fk], _range_pairs(sub, lambda c: c["one_d"][od_key]))
        bt = od["between_1d_brackets"]
        not_between = [c["case_id"] for c in cases if not c["one_d"]["between_1d_brackets"]]
        self.assertEqual(bt["count"], 18 - len(not_between))
        self.assertEqual(bt["total"], 18)
        self.assertEqual(bt["cases_not_between"], not_between)
        # mesh / checks / limitations / cleanup passthrough
        nodes = [c["mesh"]["nodes"] for c in cases]
        elems = [c["mesh"]["elements"] for c in cases]
        self.assertEqual(s["mesh"], {"cases": 18, "nodes_min": min(nodes), "nodes_max": max(nodes), "elements_min": min(elems), "elements_max": max(elems)})
        self.assertGreaterEqual(s["mesh"]["nodes_min"], 7000)
        self.assertLessEqual(s["mesh"]["nodes_max"], 40000)
        chk = s["checks"]
        self.assertTrue(chk["all_solved_cases_passed"])
        self.assertEqual(chk["max_kcl_current_residual_rel"], max(c["checks"]["kcl_current_residual_rel"] for c in cases))
        self.assertEqual(chk["max_kcl_block_current_residual_rel"], max(c["checks"]["kcl_block_current_residual_rel"] for c in cases))
        self.assertEqual(chk["max_power_identity_rel"], max(c["checks"]["power_identity_rel"] for c in cases))
        self.assertLessEqual(chk["max_kcl_current_residual_rel"], 1e-5)
        self.assertLessEqual(chk["max_kcl_block_current_residual_rel"], 1e-5)
        self.assertLessEqual(chk["max_power_identity_rel"], 1e-5)
        self.assertGreaterEqual(len(s["limitations"]), 6)
        self.assertTrue(any("NOT_RELEASED" in lim for lim in s["limitations"]))
        self.assertEqual(s["raw_cleanup"]["file_count"], self.data["raw_cleanup"]["file_count"])
        self.assertEqual(s["raw_cleanup"]["total_bytes"], self.data["raw_cleanup"]["total_bytes"])
        self.assertEqual(s["raw_cleanup"]["all_deleted"], self.data["raw_cleanup"]["all_deleted"])
        s_core = {k: v for k, v in s.items() if k != "baseline_v013_overlap"}
        self.assertEqual(scan.summarize_scan(cases, raw_cleanup=s["raw_cleanup"], limitations=s["limitations"]), s_core)


    def test_cleanup_manifest_and_raw_files(self):
        raw = self.data["raw_cleanup"]
        self.assertEqual(raw["file_count"], 36)
        self.assertEqual(len(raw["files"]), 36)
        self.assertEqual(raw["total_bytes"], sum(f["bytes"] for f in raw["files"]))
        self.assertGreater(raw["total_bytes"], 10_000_000)
        self.assertTrue(raw["all_deleted"])
        self.assertFalse(raw["run_dir_exists_after_cleanup"])
        self.assertTrue(raw["temp_root_removed"])
        self.assertFalse(raw["temp_dir_exists_after_cleanup"])
        self.assertTrue(raw["completed"])
        self.assertEqual(raw["preexisting_entries_before_run"], [])
        names = [f["name"] for f in raw["files"]]
        self.assertEqual(len(set(names)), 36)
        manifest = {f["name"]: f for f in raw["files"]}
        self.assertEqual({Path(n).suffix for n in names}, {".fem", ".ans"})
        self.assertEqual(sum(1 for n in names if n.endswith(".fem")), 18)
        self.assertEqual(sum(1 for n in names if n.endswith(".ans")), 18)
        for f in raw["files"]:
            self.assertGreater(f["bytes"], 0, f["name"])
            self.assertEqual(len(f["sha256"]), 64)
            self.assertTrue(set(f["sha256"]) <= HEX, f["name"])
            self.assertTrue(f["deleted"], f["name"])
        for c in self.cases:
            cid = c["case_id"]
            self.assertEqual({f["name"] for f in c["raw_files"]}, {f"{cid}.fem", f"{cid}.ans"})
            for f in c["raw_files"]:
                self.assertEqual(f, manifest[f["name"]])
                self.assertTrue(f["deleted"])
        self.assertEqual(sum(sum(f["bytes"] for f in c["raw_files"]) for c in self.cases), raw["total_bytes"])
        self.assertFalse(Path(raw["run_dir"]).exists())
        self.assertFalse(Path(raw["temp_root"]).exists())
        leftovers = [p.name for p in ARTIFACT_DIR.iterdir() if p.suffix.lower() in (".fem", ".ans")]
        self.assertEqual(leftovers, [])
        self.assertLess(SCAN_JSON.stat().st_size, MAX_JSON_BYTES)
        self.assertLess(SCAN_MD.stat().st_size, 64 * 1024)
        aw = self.data["artifacts_written"]
        # Output paths in the artifact were recorded on Windows; compare basenames
        # in a platform-neutral way (PurePosixPath does not split backslashes on Linux).
        self.assertEqual(str(aw["json"]).replace("\\", "/").rsplit("/", 1)[-1], "foil_scan_v014.json")
        self.assertEqual(str(aw["md"]).replace("\\", "/").rsplit("/", 1)[-1], "foil_scan_v014.md")

    def test_markdown_matches_json(self):
        md = SCAN_MD.read_text(encoding="utf-8")
        d = self.data
        self.assertIn(f"`{d['status']}`", md)
        self.assertIn("foil_scan_v014.json", md)
        for c in self.cases:
            self.assertIn(c["case_id"], md)
        raw = d["raw_cleanup"]
        self.assertIn(str(raw["total_bytes"]), md)
        self.assertIn(f"{raw['file_count']} 个 .fem/.ans", md)
        self.assertIn(f"全部删除：`{raw['all_deleted']}`", md)
        self.assertIn(f"临时根目录已删除：`{raw['temp_root_removed']}`", md)
        self.assertIn("all_ok=True", md)
        self.assertIn("all_ok=False", md)
        self.assertIn("未落在区间内的 case", md)
        for lim in d["summary"]["limitations"]:
            self.assertIn(lim, md)
        block: list[str] = []
        blocks: list[list[str]] = []
        for line in md.splitlines() + [""]:
            if line.startswith("|"):
                block.append(line)
            elif block:
                blocks.append(block)
                block = []
        self.assertGreaterEqual(len(blocks), 3)
        for b in blocks:
            counts = {len(row.replace("\\|", "\x00").split("|")) for row in b}
            self.assertEqual(len(counts), 1, b[0])
            self.assertTrue(b[1].startswith("|---"), b[0])


@unittest.skipUnless(
    os.environ.get("PMDOS_RUN_FEMM_AC_FOIL_SCAN") == "1",
    "set PMDOS_RUN_FEMM_AC_FOIL_SCAN=1 to run one real FEMM AC foil scan case",
)
class TestFoilScanLiveOptIn(unittest.TestCase):
    def test_real_femm_single_case_runs_in_temp_only(self):
        env = femm_environment()
        if not env.get("available"):
            self.skipTest(f"FEMM/pyfemm unavailable: {env.get('error')}")
        base = scan.DEFAULT_TEMP_ROOT
        base.mkdir(parents=True, exist_ok=True)
        run_tmp = Path(tempfile.mkdtemp(prefix="optin_", dir=str(base)))
        before = {p.name: _sha256_file(p) for p in ARTIFACT_DIR.iterdir() if p.is_file()} if ARTIFACT_DIR.exists() else {}
        try:
            cfg = scan.FoilScanConfig(
                widths_mm=(5.0,), thicknesses_mm=(0.1,), frequencies_khz=(100.0,), time_budget_s=None
            )
            res = scan.run_foil_scan(
                cfg,
                out_path=run_tmp / "unused.json",
                md_path=run_tmp / "unused.md",
                temp_root=run_tmp,
                write_artifacts=False,
            )
            self.assertEqual(res["status"], scan.STATUS_VERIFIED, res.get("errors"))
            self.assertEqual(res["errors"], [])
            self.assertEqual(len(res["cases"]), 1)
            c = res["cases"][0]
            self.assertEqual(c["case_id"], "w5mm_t0p1mm_f100khz")
            self.assertTrue(c["solved"])
            self.assertTrue(c["checks"]["passed"])
            self.assertGreaterEqual(c["r_ac_over_r_dc"], 1.0)
            self.assertGreater(c["mesh"]["nodes"], 1000)
            self.assertEqual(res["raw_cleanup"]["file_count"], 2)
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
                base.rmdir()  # do not leave the shared scan temp root behind as an empty directory


if __name__ == "__main__":
    unittest.main()






