"""Offline tests for the FEMM 2-D vs Maxwell 3-D AC cross-check.

Default tests never start FEMM:
  * pure helpers of ``scripts/run_ac_crosscheck.py`` (specs, plan, case
    distillation, gating checks, comparison/verdict logic, raw cleanup, Markdown);
  * read-only re-derivation of ``artifacts/maxwell_v012/ac_crosscheck_femm2d.json``
    from its own numbers plus the read-only Maxwell / ac_probe source JSONs;
  * compatibility with ``scripts/validate_maxwell_results.py`` (the cross-check
    JSON is classified as an auxiliary record and must not claim VERIFIED).
"""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.solvers.femm.ac_probe import FemmAcFoilSpec, ac_reference_factors  # noqa: E402

SPEC = importlib.util.spec_from_file_location(
    "pmdos_run_ac_crosscheck", ROOT / "scripts" / "run_ac_crosscheck.py"
)
cc = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(cc)

VSPEC = importlib.util.spec_from_file_location(
    "pmdos_validate_maxwell_results_for_crosscheck",
    ROOT / "scripts" / "validate_maxwell_results.py",
)
vm = importlib.util.module_from_spec(VSPEC)
assert VSPEC.loader is not None
VSPEC.loader.exec_module(vm)

ARTIFACT_JSON = cc.DEFAULT_OUT
ARTIFACT_MD = cc.DEFAULT_MD
HEX = set("0123456789abcdef")
FREQS = (100.0e3, 400.0e3)


def _synthetic_cases() -> dict[str, dict]:
    """Synthetic simplified cases shaped like the saved live artifact."""
    specs = cc.build_specs()
    rows = {
        "w5_d20_dc_0hz_fine": ("w5_d20", 0.0, None, 0.015, 18541),
        "w5_d20_ac_100khz_fine": ("w5_d20", 100e3, 2.43149e-4, 0.015, 18541),
        "w5_d20_ac_400khz_fine": ("w5_d20", 400e3, 4.61987e-4, 0.015, 18541),
        "w5_d20_ac_400khz_coarse": ("w5_d20", 400e3, 4.64413e-4, 0.025, 9752),
        "w5_d1000_ac_400khz_fine": ("w5_d1000", 400e3, 50 * 4.61987e-4, 0.015, 18541),
        "w10_d1000_dc_0hz_fine": ("w10_d1000", 0.0, None, 0.015, 32734),
        "w10_d1000_ac_100khz_fine": ("w10_d1000", 100e3, 0.006621871850619483, 0.015, 32734),
        "w10_d1000_ac_400khz_fine": ("w10_d1000", 400e3, 0.0127800521037502, 0.015, 32734),
        "w10_d1000_ac_400khz_coarse": ("w10_d1000", 400e3, 0.0128321378155207, 0.025, 15781),
    }
    cases: dict[str, dict] = {}
    for cid, (spec_key, freq, r_ac, mesh_mm, nodes) in rows.items():
        spec = specs[spec_key]
        r_dc = spec.r_dc_analytic_ohm
        r = r_dc if r_ac is None else r_ac
        x = 0.0 if freq == 0.0 else 0.2 * r
        cases[cid] = {
            "case_id": cid,
            "spec_key": spec_key,
            "frequency_hz": freq,
            "geometry_mm": {
                "width_mm": spec.width_m * 1e3,
                "thickness_mm": spec.thickness_m * 1e3,
                "depth_mm": spec.depth_m * 1e3,
            },
            "mesh_copper_mm": mesh_mm,
            "mesh": {"nodes": nodes, "elements": 2 * nodes},
            "circuit": {"current": {"re": 1.0, "im": 0.0}, "voltage": {"re": r, "im": x}},
            "impedance": {
                "re_ohm": r,
                "im_ohm": x,
                "equivalent_inductance_from_X_h": None if freq == 0.0 else x / (2 * math.pi * freq),
            },
            "losses": {
                "resistive_loss_block_integral_w": r * (1.0 if freq == 0.0 else 0.5),
                "expected_power_from_circuit_w": r * (1.0 if freq == 0.0 else 0.5),
                "total_current_block_integral": {"re": 1.0, "im": 0.0},
            },
            "r_dc_analytic_ohm": r_dc,
            "r_ac_over_r_dc": r / r_dc,
            "checks": {
                "circuit_current_residual_rel": 0.0,
                "block_current_residual_rel": 1e-12,
                "power_identity_rel": 1e-10,
            },
        }
    return cases


def _synthetic_block() -> dict:
    return {
        "r_dc_ohm": 1.3793103448275863e-4,
        "by_frequency": {
            100e3: {
                "r_ac_ohm": 2.335608398e-4,
                "r_ac_over_r_dc": 1.69331608855,
                "reported_error_vs_two_sided_1d_pct": 44.858971753494956,
                "reported_error_vs_one_sided_1d_pct": -28.103985749389743,
            },
            400e3: {
                "r_ac_ohm": 4.602984254e-4,
                "r_ac_over_r_dc": 3.33716358415,
                "reported_error_vs_two_sided_1d_pct": 41.69165593183425,
                "reported_error_vs_one_sided_1d_pct": -30.248688053929087,
            },
        },
    }


def _synthetic_two_foils() -> dict:
    return {
        "r_dc_per_foil_ohm": 1.3793103448275863e-4,
        "by_frequency": {
            100e3: {"r_ac_over_r_dc_per_foil": 1.8968865207249999, "analytic_one_sided_factor": 2.3552294326741863, "analytic_two_sided_factor": 1.1689411211833665},
            400e3: {"r_ac_over_r_dc_per_foil": 4.182913294775, "analytic_one_sided_factor": 4.7843739293823875, "analytic_two_sided_factor": 2.3552294326741863},
        },
    }


def _synthetic_probe() -> dict:
    return {
        "one_d_references": {
            "100_khz": {"r_ac_femm_ohm": 0.006621871850619483, "f_r_femm_2d": 1.920496476397762},
            "400_khz": {"r_ac_femm_ohm": 0.0127800521037502, "f_r_femm_2d": 3.7065116310180395},
        }
    }


def _evaluate(cases=None, block=None, two_foils=None, probe=None) -> dict:
    return cc.evaluate_crosscheck(
        _synthetic_cases() if cases is None else cases,
        cc.build_specs(),
        _synthetic_block() if block is None else block,
        _synthetic_two_foils() if two_foils is None else two_foils,
        _synthetic_probe() if probe is None else probe,
    )


def _check_map(ev: dict) -> dict[str, dict]:
    return {c["name"]: c for c in ev["femm_validation_checks"]}


class TestPureSpecsAndPlan(unittest.TestCase):
    def test_specs_match_maxwell_and_probe(self):
        specs = cc.build_specs()
        s5 = specs["w5_d20"]
        self.assertAlmostEqual(s5.width_m, 5.0e-3)
        self.assertAlmostEqual(s5.thickness_m, 0.5e-3)
        self.assertAlmostEqual(s5.depth_m, 0.02)
        self.assertAlmostEqual(s5.rho_ohm_m, 1.0 / 58.0e6, places=18)
        # R_dc = rho * depth / (w*t) equals Maxwell uniform R_dc for 20x5x0.5 mm, sigma 58 MS/m
        self.assertAlmostEqual(s5.r_dc_analytic_ohm, 0.00013793103448275863, places=15)
        self.assertAlmostEqual(specs["w5_d1000"].r_dc_analytic_ohm, 50.0 * s5.r_dc_analytic_ohm, places=15)

    def test_10mm_spec_is_probe_default(self):
        s10 = cc.build_specs()["w10_d1000"]
        default = FemmAcFoilSpec()
        for name in (
            "width_m", "thickness_m", "depth_m", "box_half_x_m", "box_half_y_m",
            "mesh_copper_m", "mesh_copper_coarse_m", "mesh_air_m", "rho_ohm_m",
            "mu_r", "current_peak_a", "precision", "min_angle_deg", "acsolver", "circuit_name",
        ):
            self.assertEqual(getattr(s10, name), getattr(default, name), msg=name)
        self.assertEqual(tuple(s10.ac_frequencies_hz), tuple(default.ac_frequencies_hz))

    def test_case_plan_unique_and_consistent(self):
        specs = cc.build_specs()
        plan = cc.build_case_plan(specs)
        ids = [p[1] for p in plan]
        self.assertEqual(len(ids), 9)
        self.assertEqual(len(set(ids)), 9)
        for spec_key, cid, freq, mesh in plan:
            self.assertIn(spec_key, specs)
            self.assertGreaterEqual(freq, 0.0)
            self.assertTrue(cid.startswith(spec_key))
            s = specs[spec_key]
            self.assertIn(mesh, (s.mesh_copper_m, s.mesh_copper_coarse_m))
        self.assertIn(("w5_d20", "w5_d20_dc_0hz_fine", 0.0, specs["w5_d20"].mesh_copper_m), plan)
        self.assertIn(("w5_d20", "w5_d20_ac_400khz_coarse", 400e3, specs["w5_d20"].mesh_copper_coarse_m), plan)
        self.assertIn(("w5_d1000", "w5_d1000_ac_400khz_fine", 400e3, specs["w5_d1000"].mesh_copper_m), plan)


class TestPureHelpers(unittest.TestCase):
    def test_rel_diff(self):
        self.assertAlmostEqual(cc.rel_diff(1.05, 1.0), 0.05)
        self.assertAlmostEqual(cc.rel_diff(0.95, 1.0), -0.05)
        self.assertTrue(math.isnan(cc.rel_diff(1.0, 0.0)))

    def test_simplify_case(self):
        spec = cc.build_specs()["w5_d20"]
        r_dc = spec.r_dc_analytic_ohm
        raw = {
            "case_id": "synthetic_400k",
            "frequency_hz": 400e3,
            "mesh_copper_mm": 0.015,
            "mesh": {"nodes": 1000, "elements": 2000},
            "circuit": {
                "current": {"re": 1.0, "im": 0.0},
                "voltage": {"re": 0.012, "im": 0.78},
                "flux_linkage": {"re": 3.1e-7, "im": 0.0},
            },
            "impedance": {
                "re_ohm": 0.012,
                "im_ohm": 0.78,
                "equivalent_inductance_from_X_h": 0.78 / (2 * math.pi * 400e3),
            },
            "losses": {
                "resistive_loss_block_integral_w": 0.006,
                "expected_power_from_circuit_w": 0.006,
                "total_current_block_integral": {"re": 0.9999, "im": 0.0},
            },
            "checks": {"current_residual_rel": 0.0, "power_identity_rel": 1e-10},
            "raw_files": {"fem": "synthetic_400k.fem", "ans": "synthetic_400k.ans"},
            "timings_s": {"solve": 1.0, "total": 2.0},
        }
        out = cc.simplify_case(raw, spec, "w5_d20")
        self.assertEqual(out["case_id"], "synthetic_400k")
        self.assertAlmostEqual(out["r_ac_over_r_dc"], 0.012 / r_dc)
        self.assertAlmostEqual(out["checks"]["block_current_residual_rel"], 1e-4)
        self.assertAlmostEqual(out["checks"]["circuit_current_residual_rel"], 0.0)
        self.assertAlmostEqual(out["checks"]["power_identity_rel"], 1e-10)
        json.dumps(out)  # JSON-safe

    def test_collect_and_cleanup_raw_dir(self):
        with tempfile.TemporaryDirectory(prefix="pmdos_cc_test_") as tmp:
            tmp_root = Path(tmp)
            run_dir = tmp_root / "run_test"
            (run_dir / "sub").mkdir(parents=True)
            (run_dir / "a.fem").write_text("fem-data", encoding="ascii")
            (run_dir / "sub" / "a.ans").write_text("ans-data", encoding="ascii")
            manifest = cc.collect_raw_manifest(run_dir)
            self.assertEqual([f["relative_path"] for f in manifest], ["a.fem", "sub/a.ans"])
            by_name = {f["relative_path"]: f for f in manifest}
            self.assertEqual(by_name["a.fem"]["bytes"], 8)
            self.assertEqual(by_name["a.fem"]["sha256"], hashlib.sha256(b"fem-data").hexdigest())
            cleanup = cc.cleanup_raw_dir(tmp_root, run_dir, manifest)
            self.assertTrue(cleanup["all_deleted"])
            self.assertTrue(cleanup["run_dir_removed"])
            self.assertTrue(cleanup["tmp_dir_removed"])
            self.assertFalse(cleanup["tmp_dir_exists_after_cleanup"])
            self.assertEqual(cleanup["file_count"], 2)
            self.assertEqual(cleanup["total_bytes"], 8 + 8)
            self.assertEqual(cleanup["status"], "deleted_after_hash_manifest")
            self.assertFalse(tmp_root.exists())


class TestEvaluateCrosscheck(unittest.TestCase):
    def test_all_checks_pass_and_edge_effect_supported(self):
        ev = _evaluate()
        self.assertTrue(ev["femm_validation_all_passed"])
        self.assertGreaterEqual(len(ev["femm_validation_checks"]), 30)
        self.assertTrue(all(c["passed"] for c in ev["femm_validation_checks"]))
        b = ev["comparison_5mm_vs_maxwell_block"]
        self.assertTrue(b["summary"]["within_5pct_both_frequencies"])
        self.assertTrue(b["summary"]["within_8pct_both_frequencies"])
        self.assertTrue(ev["verdict"]["finite_width_2d_edge_effect_explanation_supported"])
        self.assertIn("Finite-width 2-D transverse edge effect supported", ev["verdict"]["interpretation"])
        # 10 mm context is explicitly not equivalent
        for row in ev["comparison_10mm_context"]["rows"]:
            self.assertFalse(row["maxwell_two_foils_context"]["physically_equivalent_to_femm_10x0.5"])
        self.assertEqual(len(b["rows"]), 2)

    def test_between_5_and_8pct(self):
        cases = _synthetic_cases()
        mr = _synthetic_block()["by_frequency"][100e3]["r_ac_over_r_dc"]
        target = mr * 1.06
        cases["w5_d20_ac_100khz_fine"]["r_ac_over_r_dc"] = target
        cases["w5_d20_ac_100khz_fine"]["impedance"]["re_ohm"] = target * cc.build_specs()["w5_d20"].r_dc_analytic_ohm
        ev = _evaluate(cases=cases)
        b = ev["comparison_5mm_vs_maxwell_block"]["summary"]
        self.assertFalse(b["within_5pct_both_frequencies"])
        self.assertTrue(b["within_8pct_both_frequencies"])
        self.assertTrue(ev["verdict"]["finite_width_2d_edge_effect_explanation_supported"])

    def test_not_close_disproves_attribution(self):
        cases = _synthetic_cases()
        rdc5 = cc.build_specs()["w5_d20"].r_dc_analytic_ohm
        cases["w5_d20_ac_100khz_fine"]["r_ac_over_r_dc"] = 2.3
        cases["w5_d20_ac_100khz_fine"]["impedance"]["re_ohm"] = 2.3 * rdc5
        ev = _evaluate(cases=cases)
        b = ev["comparison_5mm_vs_maxwell_block"]["summary"]
        self.assertFalse(b["within_8pct_both_frequencies"])
        self.assertFalse(ev["verdict"]["finite_width_2d_edge_effect_explanation_supported"])
        self.assertIn("does NOT agree", ev["verdict"]["interpretation"])

    def test_mesh_noise_failure(self):
        cases = _synthetic_cases()
        cases["w5_d20_ac_400khz_coarse"]["impedance"]["re_ohm"] = 1.02 * cases["w5_d20_ac_400khz_fine"]["impedance"]["re_ohm"]
        ev = _evaluate(cases=cases)
        cm = _check_map(ev)
        self.assertFalse(cm["w5_d20_ac_400khz_mesh_noise"]["passed"])
        self.assertFalse(ev["femm_validation_all_passed"])

    def test_depth_invariance_failure(self):
        cases = _synthetic_cases()
        cases["w5_d1000_ac_400khz_fine"]["impedance"]["re_ohm"] *= 1.01
        cases["w5_d1000_ac_400khz_fine"]["r_ac_over_r_dc"] *= 1.01
        ev = _evaluate(cases=cases)
        cm = _check_map(ev)
        self.assertFalse(cm["w5_depth_scaling_linear_400khz"]["passed"])
        self.assertFalse(cm["w5_ratio_depth_invariant_400khz"]["passed"])

    def test_kcl_and_power_failures(self):
        cases = _synthetic_cases()
        cases["w5_d20_ac_100khz_fine"]["checks"]["block_current_residual_rel"] = 1e-3
        cases["w5_d20_ac_100khz_fine"]["checks"]["power_identity_rel"] = 1e-2
        ev = _evaluate(cases=cases)
        cm = _check_map(ev)
        self.assertFalse(cm["w5_d20_ac_100khz_fine_kcl_block_current"]["passed"])
        self.assertFalse(cm["w5_d20_ac_100khz_fine_power_identity"]["passed"])
        self.assertFalse(ev["femm_validation_all_passed"])

    def test_probe_reproduction_failure(self):
        cases = _synthetic_cases()
        cases["w10_d1000_ac_400khz_fine"]["impedance"]["re_ohm"] *= 1.005
        ev = _evaluate(cases=cases)
        cm = _check_map(ev)
        self.assertFalse(cm["w10_rerun_reproduces_existing_probe"]["passed"])

    def test_missing_case_yields_false_checks(self):
        cases = _synthetic_cases()
        del cases["w5_d1000_ac_400khz_fine"]
        ev = _evaluate(cases=cases)
        cm = _check_map(ev)
        self.assertFalse(cm["w5_depth_scaling_linear_400khz"]["passed"])
        self.assertFalse(ev["femm_validation_all_passed"])

    def test_render_markdown_synthetic(self):
        ev = _evaluate()
        result = {
            "status": "CROSSCHECK_COMPLETE",
            "record_type": cc.RECORD_TYPE,
            "timestamp_completed_utc": "2026-01-01T00:00:00+00:00",
            "solver": {"name": "fake", "pyfemm_version": "0.1.4"},
            "femm_cases": [
                {
                    **c,
                    "checks": c["checks"],
                }
                for c in _synthetic_cases().values()
            ],
            "evaluation": ev,
            "raw_cleanup": {"temp_root": "T", "run_dir": "R", "file_count": 0, "total_bytes": 0, "all_deleted": True, "status": "deleted_after_hash_manifest", "files": []},
            "limitations": ["limit"],
        }
        md = cc.render_markdown(result)
        self.assertIn("CROSSCHECK_COMPLETE", md)
        self.assertIn("ac_crosscheck_femm2d.json", md)
        self.assertIn("Finite-width 2-D transverse edge effect supported", md)
        self.assertIn("1.7628", md)
        self.assertIn("3.3494", md)
        self.assertIn("不等同", md)


class TestCrosscheckArtifactReadOnly(unittest.TestCase):
    """Re-derive the saved live cross-check JSON without touching FEMM or writing."""

    def setUp(self):
        if not ARTIFACT_JSON.exists():
            self.skipTest(f"cross-check artifact not generated yet: {ARTIFACT_JSON}")
        self.data = json.loads(ARTIFACT_JSON.read_text(encoding="utf-8"))
        self.specs = cc.build_specs()

    def test_schema_and_status(self):
        d = self.data
        self.assertEqual(d["schema"], cc.SCHEMA)
        self.assertEqual(d["record_type"], cc.RECORD_TYPE)
        self.assertEqual(d["kind"], "femm_2d_vs_maxwell_3d_ac_crosscheck")
        self.assertEqual(d["hardware_release_status"], "NOT_RELEASED")
        self.assertIn(d["status"], ("CROSSCHECK_COMPLETE", "CHECKS_FAILED", "PARTIAL", "INCOMPLETE"))
        self.assertEqual(d["errors"], [])
        self.assertEqual(d["status"], "CROSSCHECK_COMPLETE")
        self.assertTrue(d["evaluation"]["femm_validation_all_passed"])
        self.assertTrue(all(c["passed"] for c in d["evaluation"]["femm_validation_checks"]))
        self.assertIn("timestamp_utc", d)
        self.assertNotIn("results", d)  # not a Maxwell result record
        self.assertFalse(any(k in d for k in ("verified", "verified_live")))

    def test_cases_rederived_from_circuit(self):
        specs = cc.build_specs()
        cases = {c["case_id"]: c for c in self.data["femm_cases"]}
        self.assertEqual(len(cases), 9)
        self.assertEqual(set(cases), {p[1] for p in cc.build_case_plan(specs)})
        for cid, c in cases.items():
            spec = specs[c["spec_key"]]
            cur = complex(c["circuit"]["current"]["re"], c["circuit"]["current"]["im"])
            volts = complex(c["circuit"]["voltage"]["re"], c["circuit"]["voltage"]["im"])
            z = volts / cur
            self.assertAlmostEqual(abs(cur), spec.current_peak_a, places=9, msg=cid)
            self.assertAlmostEqual(z.real, c["impedance"]["re_ohm"], delta=1e-12 + 1e-9 * abs(z.real), msg=cid)
            self.assertAlmostEqual(z.imag, c["impedance"]["im_ohm"], delta=1e-12 + 1e-9 * abs(z.imag), msg=cid)
            self.assertAlmostEqual(c["r_ac_over_r_dc"], z.real / spec.r_dc_analytic_ohm, delta=1e-9, msg=cid)
            self.assertAlmostEqual(c["geometry_mm"]["width_mm"], spec.width_m * 1e3)
            self.assertAlmostEqual(c["geometry_mm"]["thickness_mm"], spec.thickness_m * 1e3)
            self.assertAlmostEqual(c["geometry_mm"]["depth_mm"], spec.depth_m * 1e3)
            self.assertAlmostEqual(c["r_dc_analytic_ohm"], spec.r_dc_analytic_ohm, places=15)
            # independent power identity
            if c["frequency_hz"] > 0:
                expected = 0.5 * (volts * cur.conjugate()).real
            else:
                expected = (volts * cur.conjugate()).real
            p_block = c["losses"]["resistive_loss_block_integral_w"]
            rel = abs(p_block - expected) / max(expected, 1e-30)
            self.assertLess(rel, cc.POWER_TOL, msg=cid)
            self.assertAlmostEqual(rel, c["checks"]["power_identity_rel"], delta=1e-12, msg=cid)
            # KCL: circuit current and copper block current integral
            self.assertLess(c["checks"]["circuit_current_residual_rel"], cc.CURRENT_TOL, msg=cid)
            self.assertLess(c["checks"]["block_current_residual_rel"], cc.CURRENT_TOL, msg=cid)
            i_blk = complex(c["losses"]["total_current_block_integral"]["re"], c["losses"]["total_current_block_integral"]["im"])
            self.assertAlmostEqual(abs(i_blk - spec.current_peak_a) / spec.current_peak_a, c["checks"]["block_current_residual_rel"], places=10, msg=cid)
            self.assertGreater(c["mesh"]["nodes"], 1000, msg=cid)

    def test_ac_checks_and_mesh_depth_rederived(self):
        cases = {c["case_id"]: c for c in self.data["femm_cases"]}
        ev = self.data["evaluation"]
        cm = _check_map(ev)
        # DC anchors
        for cid, key in (("w5_d20_dc_0hz_fine", "w5_d20"), ("w10_d1000_dc_0hz_fine", "w10_d1000")):
            r = cases[cid]["impedance"]["re_ohm"]
            ana = self.specs[key].r_dc_analytic_ohm
            self.assertAlmostEqual(abs(r - ana) / ana, cm[f"{cid}_matches_analytic_rdc"]["value"], places=12)
        # 400 kHz mesh noise
        for label, fine_id, coarse_id in (
            ("w5_d20", "w5_d20_ac_400khz_fine", "w5_d20_ac_400khz_coarse"),
            ("w10_d1000", "w10_d1000_ac_400khz_fine", "w10_d1000_ac_400khz_coarse"),
        ):
            rf = cases[fine_id]["impedance"]["re_ohm"]
            rc = cases[coarse_id]["impedance"]["re_ohm"]
            rel = abs(rc - rf) / rf
            self.assertAlmostEqual(rel, cm[f"{label}_ac_400khz_mesh_noise"]["value"], places=10)
            self.assertLessEqual(rel, cc.MESH_NOISE_TOL)
            self.assertLess(cases[coarse_id]["mesh"]["nodes"], cases[fine_id]["mesh"]["nodes"])
        # depth invariance 20 mm vs 1 m at 400 kHz
        r20 = cases["w5_d20_ac_400khz_fine"]["impedance"]["re_ohm"]
        r1000 = cases["w5_d1000_ac_400khz_fine"]["impedance"]["re_ohm"]
        self.assertAlmostEqual(r1000 / r20, 50.0, delta=1e-10)
        ratio20 = cases["w5_d20_ac_400khz_fine"]["r_ac_over_r_dc"]
        ratio1000 = cases["w5_d1000_ac_400khz_fine"]["r_ac_over_r_dc"]
        self.assertLess(abs(ratio1000 - ratio20) / ratio20, cc.DEPTH_INVARIANCE_TOL)
        self.assertAlmostEqual(ratio1000, ratio20, delta=1e-9)
        # frequency trend
        self.assertGreater(cases["w5_d20_ac_400khz_fine"]["impedance"]["re_ohm"], cases["w5_d20_ac_100khz_fine"]["impedance"]["re_ohm"])
        self.assertGreater(cases["w10_d1000_ac_400khz_fine"]["impedance"]["re_ohm"], cases["w10_d1000_ac_100khz_fine"]["impedance"]["re_ohm"])

    def test_5mm_comparison_matches_sources(self):
        d = self.data
        ev = d["evaluation"]
        b = ev["comparison_5mm_vs_maxwell_block"]
        block_doc = json.loads(cc.MAXWELL_BLOCK_PATH.read_text(encoding="utf-8"))
        mw_by_f = {float(r["frequency_hz"]): r for r in block_doc["results"]}
        mw_rdc = float(block_doc["r_dc_uniform_single_conductor_ohm"])
        cases = {c["case_id"]: c for c in d["femm_cases"]}
        spec5 = self.specs["w5_d20"]
        for row in b["rows"]:
            f = float(row["frequency_hz"])
            khz = int(round(f / 1e3))
            c = cases[f"w5_d20_ac_{khz}khz_fine"]
            mw = mw_by_f[f]
            self.assertAlmostEqual(row["femm_r_ac_ohm"], c["impedance"]["re_ohm"], places=15)
            self.assertAlmostEqual(row["femm_r_ac_over_r_dc"], c["r_ac_over_r_dc"], places=12)
            self.assertAlmostEqual(row["maxwell_r_ac_ohm"], float(mw["r_ac_total_ohm"]), places=15)
            self.assertAlmostEqual(row["maxwell_r_ac_over_r_dc"], float(mw["r_ac_over_r_dc_total"]), places=12)
            self.assertAlmostEqual(row["maxwell_r_dc_ohm"], mw_rdc, places=15)
            self.assertAlmostEqual(row["femm_r_dc_ohm"], spec5.r_dc_analytic_ohm, places=15)
            rel = (row["femm_r_ac_over_r_dc"] - row["maxwell_r_ac_over_r_dc"]) / row["maxwell_r_ac_over_r_dc"]
            self.assertAlmostEqual(row["ratio_rel_diff"], rel, places=12)
            self.assertAlmostEqual(row["r_ac_rel_diff"], (row["femm_r_ac_ohm"] - row["maxwell_r_ac_ohm"]) / row["maxwell_r_ac_ohm"], places=12)
            self.assertEqual(row["within_5pct"], abs(rel) <= cc.STRONG_AGREEMENT_TOL)
            self.assertEqual(row["within_8pct"], abs(rel) <= cc.AGREEMENT_TOL)
            ref = ac_reference_factors(spec5, f)
            one_d = row["one_d_references"]
            self.assertAlmostEqual(one_d["two_sided_symmetric_slab_f_r"], ref["f_r_symmetric_slab"], places=10)
            self.assertAlmostEqual(one_d["one_sided_dowell_m1_f_r"], ref["f_r_dowell_m1"], places=10)
            self.assertAlmostEqual(one_d["femm_vs_two_sided_1d_rel_diff"], (row["femm_r_ac_over_r_dc"] - ref["f_r_symmetric_slab"]) / ref["f_r_symmetric_slab"], places=10)
            self.assertAlmostEqual(one_d["maxwell_recomputed_vs_two_sided_1d_rel_diff"], (row["maxwell_r_ac_over_r_dc"] - ref["f_r_symmetric_slab"]) / ref["f_r_symmetric_slab"], places=10)
            self.assertAlmostEqual(one_d["maxwell_reported_vs_two_sided_1d_pct"], float(mw["error_vs_matching_analytic_pct"]), places=9)
        s = b["summary"]
        self.assertTrue(s["within_5pct_both_frequencies"])
        self.assertTrue(s["within_8pct_both_frequencies"])
        self.assertTrue(s["finite_width_2d_edge_effect_explanation_supported"])
        self.assertTrue(ev["verdict"]["femm_2d_vs_maxwell_block_within_5pct_both"])
        self.assertTrue(ev["verdict"]["femm_2d_vs_maxwell_block_within_8pct_both"])

    def test_10mm_context_rederived(self):
        d = self.data
        t = d["evaluation"]["comparison_10mm_context"]
        cases = {c["case_id"]: c for c in d["femm_cases"]}
        probe_doc = json.loads(cc.EXISTING_PROBE_PATH.read_text(encoding="utf-8"))
        two_doc = json.loads(cc.MAXWELL_TWO_FOILS_PATH.read_text(encoding="utf-8"))
        tf_by_f = {float(r["frequency_hz"]): r for r in two_doc["results"]}
        for row in t["rows"]:
            f = float(row["frequency_hz"])
            khz = int(round(f / 1e3))
            c = cases[f"w10_d1000_ac_{khz}khz_fine"]
            self.assertAlmostEqual(row["femm_r_ac_over_r_dc"], c["r_ac_over_r_dc"], places=12)
            pref = probe_doc["one_d_references"][f"{khz}_khz"]
            self.assertAlmostEqual(row["existing_probe"]["probe_r_ac_ohm"], float(pref["r_ac_femm_ohm"]), places=15)
            self.assertLess(abs(row["existing_probe"]["r_ac_rel_diff"]), cc.EXISTING_PROBE_REPRO_TOL)
            self.assertTrue(row["existing_probe"]["reproduced_within_tolerance"])
            ctx = row["maxwell_two_foils_context"]
            self.assertFalse(ctx["physically_equivalent_to_femm_10x0.5"])
            self.assertAlmostEqual(ctx["maxwell_r_ac_over_r_dc_per_foil"], float(tf_by_f[f]["r_ac_over_r_dc_per_foil"]), places=12)
            self.assertAlmostEqual(ctx["ratio_rel_diff"], (row["femm_r_ac_over_r_dc"] - ctx["maxwell_r_ac_over_r_dc_per_foil"]) / ctx["maxwell_r_ac_over_r_dc_per_foil"], places=12)

    def test_source_hashes_unchanged(self):
        src = self.data["source_artifacts_read_only"]
        for key, rel in (
            ("maxwell_block", cc.MAXWELL_BLOCK_REL),
            ("maxwell_two_foils", cc.MAXWELL_TWO_FOILS_REL),
            ("existing_femm_probe", cc.EXISTING_PROBE_REL),
        ):
            self.assertEqual(src[key]["path"], rel.as_posix())
            self.assertTrue(src[key]["unchanged"], msg=key)
            self.assertEqual(src[key]["sha256_before"], src[key]["sha256_after"], msg=key)
            raw = (ROOT / rel).read_bytes()
            candidates = {
                hashlib.sha256(raw).hexdigest(),
                hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest(),
                hashlib.sha256(raw.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")).hexdigest(),
            }
            self.assertIn(src[key]["sha256_after"], candidates, msg=key)

    def test_raw_cleanup_manifest_and_no_raw_in_repo(self):
        raw = self.data["raw_cleanup"]
        self.assertTrue(raw["all_deleted"])
        self.assertEqual(raw["status"], "deleted_after_hash_manifest")
        self.assertEqual(raw["file_count"], len(raw["files"]))
        self.assertEqual(raw["file_count"], 18)
        self.assertEqual(raw["total_bytes"], sum(f["bytes"] for f in raw["files"]))
        self.assertGreater(raw["total_bytes"], 1_000_000)
        names = [f["relative_path"] for f in raw["files"]]
        self.assertEqual(len(set(names)), len(names))
        for f in raw["files"]:
            self.assertGreater(f["bytes"], 0)
            self.assertEqual(len(f["sha256"]), 64)
            self.assertTrue(set(f["sha256"]) <= HEX)
        self.assertEqual({Path(n).suffix for n in names}, {".fem", ".ans"})
        self.assertEqual(len([n for n in names if n.endswith(".fem")]), 9)
        self.assertEqual(len([n for n in names if n.endswith(".ans")]), 9)
        self.assertFalse(Path(raw["run_dir"]).exists())
        self.assertTrue(raw["tmp_dir_removed"])
        self.assertFalse(Path(raw["temp_root"]).exists())
        leftovers = [p.name for p in ARTIFACT_JSON.parent.iterdir() if p.suffix.lower() in (".fem", ".ans")]
        self.assertEqual(leftovers, [])
        self.assertLess(ARTIFACT_JSON.stat().st_size, cc.MAX_JSON_BYTES)
        self.assertLess(ARTIFACT_MD.stat().st_size, 32 * 1024)

    def test_markdown_matches_json(self):
        d = self.data
        md = ARTIFACT_MD.read_text(encoding="utf-8")
        self.assertIn(f"`{d['status']}`", md)
        self.assertIn("ac_crosscheck_femm2d.json", md)
        self.assertIn("全部删除：`True`", md)
        for c in d["femm_cases"]:
            self.assertIn(c["case_id"], md)
        for f in d["raw_cleanup"]["files"]:
            self.assertIn(f["sha256"], md)
        for row in d["evaluation"]["comparison_5mm_vs_maxwell_block"]["rows"]:
            self.assertIn(f"{row['femm_r_ac_over_r_dc']:.4f}", md)
            self.assertIn(f"{row['maxwell_r_ac_over_r_dc']:.4f}", md)

    def test_validator_classifies_as_auxiliary_without_verified_claim(self):
        res = vm.validate_file(ARTIFACT_JSON)
        self.assertEqual(res["kind"], "auxiliary")
        self.assertEqual(res["artifact_role"], "auxiliary_probe_record")
        self.assertEqual(res["status"], "UNVERIFIED")
        checks = {c["id"]: c["status"] for c in res["checks"]}
        self.assertEqual(checks["json_parse"], "PASS")
        self.assertEqual(checks["auxiliary_no_verified_claim"], "PASS")
        self.assertEqual(checks["timestamp"], "PASS")
        self.assertEqual(checks["raw_file_cleanup_record"], "PASS")
        self.assertNotIn("FAIL", checks.values())


if __name__ == "__main__":
    unittest.main()
