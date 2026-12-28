"""Tests for the N=20 coupled via-barrel-resistance mesh-sensitivity study.

Default tests are read-only:

* pure-function tests of ``scripts/run_coupled_mesh_sensitivity.py`` (relative
  changes, refinement/pass criterion, cleanup manifest, level validation);
* read-only verification of the delivered
  ``artifacts/data_factory/femm_coupled_probe/n20_mesh_sensitivity.json``:
  fields, mesh node/element growth, recomputation of the coupled network and
  K_geom / sharing metrics from the embedded 21x21 conductance matrix, relative
  change recomputation, cleanup manifest and untouched source probe.

No FEMM process is started unless ``PMDOS_RUN_N20_FEMM_MESH_SENSITIVITY=1`` is
set explicitly (then the real two-level run is executed into a temp directory,
~75 s; it uses FemmSession's built-in cross-process lock and may wait for it).
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import math
import os
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.solvers.femm.adapter import (  # noqa: E402
    FemmViaCoupon,
    femm_environment,
)
from planarmag.solvers.femm.coupled import (  # noqa: E402
    coupon_resistance_metrics,
    solve_coupled_network,
)

SPEC = importlib.util.spec_from_file_location(
    "pmdos_run_coupled_mesh_sensitivity", ROOT / "scripts" / "run_coupled_mesh_sensitivity.py"
)
ms = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(ms)

PROBE_DIR = ROOT / "artifacts" / "data_factory" / "femm_coupled_probe"
SUMMARY = PROBE_DIR / "n20_mesh_sensitivity.json"
N20_PROBE = PROBE_DIR / "n20_coupled_probe.json"
N20_BEST = "layout20-r5c4-rect-p1.0"
MAX_JSON_BYTES = 200 * 1024
HEX = set("0123456789abcdef")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _synthetic_level(
    label: str,
    *,
    mesh_size_m: float,
    arc_max_deg: float,
    nodes: int,
    elements: int,
    scale: float = 1.0,
    status: str = "VERIFIED",
) -> dict:
    """Synthetic level record with the metric keys used by evaluate_mesh_sensitivity."""
    base = {
        "sharing_factor": 1.214530,
        "K_geom_total": 1.146803,
        "K_geom_sheet": 1.130706,
        "R_total_eff_ohm": 0.0003226794,
        "R_sheet_eff_ohm": 0.0002570555,
        "R_barrel_eff_ohm": 6.562394e-05,
        "I_max_over_I_mean": 1.798121,
        "I_min_over_I_mean": 0.500576,
        "p_sheet_w": 0.0002570555,
        "p_barrel_w": 6.562394e-05,
        "p_total_w": 0.0003226794,
    }
    lv = {
        "label": label,
        "mesh_size_m": mesh_size_m,
        "arc_max_deg": arc_max_deg,
        "mesh_nodes": nodes,
        "mesh_elements": elements,
        "status": status,
        "verified": status == "VERIFIED",
    }
    for key, val in base.items():
        lv[key] = val * scale
    return lv


class TestCoupledMeshSensitivityPure(unittest.TestCase):
    def test_level_tag_and_normalise_levels(self):
        self.assertEqual(ms.level_tag(0.15e-3, 12.0), "mesh150um-arc12deg")
        self.assertEqual(ms.level_tag(0.10e-3, 6.0), "mesh100um-arc6deg")
        self.assertEqual(ms.level_tag(0.10e-3, 1.5), "mesh100um-arc1p5deg")
        norm = ms.normalise_levels(((0.15e-3, 12.0), (0.10e-3, 6.0)))
        self.assertEqual([n[0] for n in norm], ["coarse", "fine"])
        self.assertEqual(norm[0][1:], (0.15e-3, 12.0))
        self.assertEqual(norm[1][1:], (0.10e-3, 6.0))
        for bad in (
            ((0.15e-3, 12.0),),  # only one level
            ((0.15e-3, 12.0), (0.10e-3, 6.0), (0.08e-3, 3.0)),  # three levels
            ((0.15e-3, 12.0), (0.15e-3, 12.0)),  # no refinement
            ((0.10e-3, 12.0), (0.15e-3, 6.0)),  # mesh coarsened
            ((0.15e-3, 6.0), (0.10e-3, 12.0)),  # arc coarsened
            ((0.15e-3, 0.0), (0.10e-3, 6.0)),  # invalid arc
            ((0.0, 12.0), (0.10e-3, 6.0)),  # invalid mesh
        ):
            with self.assertRaises(ValueError, msg=str(bad)):
                ms.normalise_levels(bad)

    def test_relative_changes_formula(self):
        coarse = {"a": 100.0, "b": 0.0, "c": -2.0}
        fine = {"a": 102.0, "b": 0.0, "c": -2.1}
        rel = ms.compute_relative_changes(coarse, fine, ("a", "b", "c"))
        self.assertAlmostEqual(rel["a"]["abs_change"], 2.0)
        self.assertAlmostEqual(rel["a"]["relative_change"], 0.02)
        self.assertAlmostEqual(rel["a"]["abs_relative_change"], 0.02)
        self.assertEqual(rel["b"]["relative_change"], 0.0)
        self.assertAlmostEqual(rel["c"]["relative_change"], 0.05)
        self.assertAlmostEqual(rel["c"]["abs_relative_change"], 0.05)
        with self.assertRaises(ValueError):
            ms.compute_relative_changes({"a": float("nan")}, {"a": 1.0}, ("a",))

    def test_evaluate_pass_and_metric_separation(self):
        coarse = _synthetic_level("coarse", mesh_size_m=0.15e-3, arc_max_deg=12.0, nodes=6209, elements=12185)
        fine = _synthetic_level("fine", mesh_size_m=0.10e-3, arc_max_deg=6.0, nodes=9553, elements=18832, scale=1.01)
        # explicit small, sign-varied changes on the pass metrics
        fine["sharing_factor"] = coarse["sharing_factor"] * 1.0001
        fine["K_geom_total"] = coarse["K_geom_total"] * 0.999
        fine["K_geom_sheet"] = coarse["K_geom_sheet"] * 1.0001
        fine["R_total_eff_ohm"] = coarse["R_total_eff_ohm"] * 1.0001
        fine["I_max_over_I_mean"] = coarse["I_max_over_I_mean"] * 1.0001
        res = ms.evaluate_mesh_sensitivity([coarse, fine], tolerance=0.02)
        self.assertTrue(res["all_levels_verified"])
        self.assertTrue(res["refinement"]["effective"])
        self.assertAlmostEqual(res["refinement"]["node_growth_fine_over_coarse"], 9553 / 6209)
        self.assertAlmostEqual(res["refinement"]["element_growth_fine_over_coarse"], 18832 / 12185)
        self.assertTrue(res["coupled_mesh_sensitive_pass"])
        self.assertTrue(res["all_recorded_metrics_within_tolerance"])
        self.assertTrue(all(res["pass_metrics_within_tolerance"].values()))
        self.assertAlmostEqual(res["relative_change"]["K_geom_total"]["relative_change"], -0.001)
        self.assertTrue(res["relative_change"]["K_geom_total"]["within_tolerance"])

    def test_evaluate_two_percent_boundary(self):
        coarse = _synthetic_level("coarse", mesh_size_m=0.15e-3, arc_max_deg=12.0, nodes=6209, elements=12185)
        fine = _synthetic_level("fine", mesh_size_m=0.10e-3, arc_max_deg=6.0, nodes=9553, elements=18832)
        fine["K_geom_total"] = coarse["K_geom_total"] * 1.02  # exactly 2 % -> pass (<=)
        res = ms.evaluate_mesh_sensitivity([coarse, fine], tolerance=0.02)
        self.assertTrue(res["pass_metrics_within_tolerance"]["K_geom_total"])
        self.assertTrue(res["coupled_mesh_sensitive_pass"])
        fine["K_geom_total"] = coarse["K_geom_total"] * 1.0200001  # just above 2 % -> fail
        res = ms.evaluate_mesh_sensitivity([coarse, fine], tolerance=0.02)
        self.assertFalse(res["pass_metrics_within_tolerance"]["K_geom_total"])
        self.assertFalse(res["coupled_mesh_sensitive_pass"])
        self.assertFalse(res["all_recorded_metrics_within_tolerance"])
        # a secondary metric outside 2 % is reported separately and does not flip the pass flag
        fine["K_geom_total"] = coarse["K_geom_total"] * 1.001
        fine["p_sheet_w"] = coarse["p_sheet_w"] * 1.03
        res = ms.evaluate_mesh_sensitivity([coarse, fine], tolerance=0.02)
        self.assertTrue(res["coupled_mesh_sensitive_pass"])
        self.assertFalse(res["secondary_metrics_within_tolerance"]["p_sheet_w"])
        self.assertFalse(res["all_recorded_metrics_within_tolerance"])

    def test_evaluate_requires_effective_refinement_and_both_levels(self):
        coarse = _synthetic_level("coarse", mesh_size_m=0.15e-3, arc_max_deg=12.0, nodes=6209, elements=12185)
        same_mesh = _synthetic_level("fine", mesh_size_m=0.10e-3, arc_max_deg=6.0, nodes=6209, elements=12185)
        res = ms.evaluate_mesh_sensitivity([coarse, same_mesh], tolerance=0.02)
        self.assertFalse(res["refinement"]["effective"])
        self.assertFalse(res["refinement"]["nodes_strictly_increasing"])
        self.assertFalse(res["coupled_mesh_sensitive_pass"])
        # tiny growth below min_refinement_growth=1.25 is not effective
        tiny = _synthetic_level("fine", mesh_size_m=0.10e-3, arc_max_deg=6.0, nodes=6300, elements=12300)
        res = ms.evaluate_mesh_sensitivity([coarse, tiny], tolerance=0.02)
        self.assertFalse(res["refinement"]["effective"])
        self.assertFalse(res["coupled_mesh_sensitive_pass"])
        # fine level failed -> partial result keeps coarse, no pass, no relative changes
        failed = {"label": "fine", "status": "FAILED", "verified": False, "error": "boom", "failed_checks": ["exception"]}
        res = ms.evaluate_mesh_sensitivity([coarse, failed], tolerance=0.02)
        self.assertFalse(res["all_levels_verified"])
        self.assertFalse(res["refinement"]["effective"])
        self.assertFalse(res["coupled_mesh_sensitive_pass"])
        self.assertEqual(res["relative_change"], {})
        res_one = ms.evaluate_mesh_sensitivity([coarse], tolerance=0.02)
        self.assertFalse(res_one["all_levels_verified"])
        self.assertFalse(res_one["coupled_mesh_sensitive_pass"])

    def test_failed_level_entry_fields(self):
        entry = ms._failed_level_entry("fine", 0.10e-3, 6.0, "RuntimeError('x')", ["exception"])
        self.assertEqual(entry["label"], "fine")
        self.assertEqual(entry["tag"], "mesh100um-arc6deg")
        self.assertEqual(entry["level_coupon_id"], f"{N20_BEST}-mesh100um-arc6deg")
        self.assertEqual(entry["status"], "FAILED")
        self.assertFalse(entry["verified"])
        self.assertEqual(entry["failed_checks"], ["exception"])
        self.assertIsNone(entry["mesh_nodes"])
        self.assertEqual(entry["raw_artifacts"], [])

    def test_cleanup_manifest_hashes_and_removes_only_own_run_dir(self):
        with tempfile.TemporaryDirectory(prefix="pmdos_mesh_cleanup_test_") as td:
            tmp_root = Path(td) / "femm_coupled_mesh_tmp"
            run_dir = tmp_root / "run_test_p1"
            (run_dir / "coarse" / "extraction").mkdir(parents=True)
            (run_dir / "coarse" / "coupled_direct").mkdir(parents=True)
            payloads = {
                run_dir / "coarse" / "extraction" / "a_extract.fec": b"fec-extract",
                run_dir / "coarse" / "extraction" / "a_extract.anc": b"anc-extract-data",
                run_dir / "coarse" / "coupled_direct" / "a.fec": b"fec-direct",
                run_dir / "coarse" / "coupled_direct" / "a.anc": b"anc-direct-data",
                run_dir / "coarse" / "coupled_direct" / "a.json": b"{}",
            }
            for p, data in payloads.items():
                p.write_bytes(data)
            manifest = ms.collect_artifact_manifest(run_dir / "coarse", tmp_root, level_label="coarse")
            self.assertEqual(len(manifest), 5)
            for e in manifest:
                # manifest paths are relative to tmp_root
                p = tmp_root / e["relative_path"]
                self.assertTrue(p.exists())
                self.assertEqual(e["bytes"], p.stat().st_size)
                self.assertEqual(e["sha256"], hashlib.sha256(p.read_bytes()).hexdigest())
                self.assertEqual(len(e["sha256"]), 64)
            levels = [{"label": "coarse", "verified": True}]
            cleanup = ms.cleanup_raw_artifacts(tmp_root, run_dir, manifest, levels)
            self.assertTrue(cleanup["completed"])
            self.assertTrue(cleanup["removed"])
            self.assertTrue(cleanup["tmp_dir_removed"])
            self.assertFalse(tmp_root.exists())
            self.assertEqual(cleanup["file_count"], 5)
            self.assertEqual(cleanup["total_bytes"], sum(len(v) for v in payloads.values()))
            self.assertEqual(cleanup["leftover_paths"], [])

        # pre-existing content in the tmp root must be preserved and reported as leftover
        with tempfile.TemporaryDirectory(prefix="pmdos_mesh_cleanup_keep_") as td:
            tmp_root = Path(td) / "femm_coupled_mesh_tmp"
            tmp_root.mkdir(parents=True)
            keep = tmp_root / "keep_me.txt"
            keep.write_text("do not delete", encoding="utf-8")
            run_dir = tmp_root / "run_test_p2"
            (run_dir / "extraction").mkdir(parents=True)
            f = run_dir / "extraction" / "x.fec"
            f.write_bytes(b"12345")
            manifest = ms.collect_artifact_manifest(run_dir, tmp_root, level_label="coarse")
            cleanup = ms.cleanup_raw_artifacts(
                tmp_root, run_dir, manifest, [{"label": "coarse", "verified": False}], preexisting_entries=["keep_me.txt"]
            )
            self.assertFalse(cleanup["completed"])
            self.assertTrue(cleanup["removed"])
            self.assertFalse(cleanup["tmp_dir_removed"])
            self.assertEqual(cleanup["leftover_paths"], ["keep_me.txt"])
            self.assertFalse(run_dir.exists())
            self.assertTrue(keep.exists())

    def test_cleanup_flags_missing_artifacts_for_verified_level(self):
        with tempfile.TemporaryDirectory(prefix="pmdos_mesh_cleanup_missing_") as td:
            tmp_root = Path(td) / "tmp"
            run_dir = tmp_root / "run_x"
            (run_dir / "extraction").mkdir(parents=True)
            (run_dir / "extraction" / "only.fec").write_bytes(b"abc")
            manifest = ms.collect_artifact_manifest(run_dir / "extraction", tmp_root, level_label="coarse")
            cleanup = ms.cleanup_raw_artifacts(tmp_root, run_dir, manifest, [{"label": "coarse", "verified": True}])
            self.assertFalse(cleanup["artifact_completeness_ok"])
            self.assertFalse(cleanup["completed"])
            self.assertTrue(cleanup["removed"])


class TestCoupledMeshSensitivityArtifact(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not SUMMARY.exists():
            raise unittest.SkipTest(f"N=20 coupled mesh-sensitivity summary not generated yet: {SUMMARY}")
        cls.summary = json.loads(SUMMARY.read_text(encoding="utf-8"))
        cls.levels = {lv["label"]: lv for lv in cls.summary["levels"]}
        cls.coupon = FemmViaCoupon(**cls.summary["base_coupon"])

    def test_summary_schema_fields_and_status(self):
        s = self.summary
        p = SUMMARY
        self.assertLess(p.stat().st_size, MAX_JSON_BYTES, "summary JSON must stay < 200 KB")
        self.assertEqual(s["schema"], "femm_n20_coupled_mesh_sensitivity_v1")
        self.assertEqual(s["status"], "VERIFIED")
        self.assertTrue(s["verified"])
        self.assertTrue(s["complete"])
        self.assertEqual(s["tier"], "L2_FEMM_2D")
        self.assertIn("DC", s["scope"])
        self.assertIn("NOT_RELEASED", s["scope"])
        self.assertEqual(s["coupon_id"], N20_BEST)
        self.assertEqual(len(s["levels"]), 2)
        self.assertEqual(s["levels"][0]["label"], "coarse")
        self.assertEqual(s["levels"][1]["label"], "fine")
        self.assertTrue(s["coupled_mesh_sensitive_pass"])
        self.assertTrue(s["all_recorded_metrics_within_tolerance"])
        self.assertTrue(all(s["checks"].values()), [k for k, v in s["checks"].items() if not v])
        d = s["design"]
        self.assertEqual((d["n_rows"], d["n_cols"], d["pattern"]), (5, 4, "rect"))
        self.assertEqual(d["n_vias"], 20)
        for key, val in (
            ("pitch_x_mm", 1.0),
            ("pitch_y_mm", 1.0),
            ("pad_width_mm", 6.5),
            ("finished_diameter_mm", 0.30),
            ("plating_um", 25.0),
            ("barrel_length_mm", 1.6),
            ("inlet_length_mm", 3.0),
            ("edge_margin_mm", 1.2),
            ("copper_thickness_um", 35.0),
            ("temp_c", 20.0),
            ("total_current_a", 1.0),
        ):
            self.assertAlmostEqual(float(d[key]), val, places=9, msg=key)
        self.assertFalse(s["method"]["coupled_py_modified"])
        self.assertIn("N+1 = 21", s["method"]["extraction_solves_per_level"])
        self.assertEqual(s["method"]["direct_recheck_solves_per_level"], 1)
        self.assertEqual(s["method"]["total_solves_planned"], 44)
        self.assertEqual(
            set(s["method"]["reused_external_api"]),
            {
                "build_n20_probe_coupon",
                "extract_port_conductance_matrix",
                "solve_coupled_network",
                "coupon_resistance_metrics",
                "solve_femm_with_via_potentials",
                "FemmSession",
            },
        )
        self.assertIn("FemmSession", s["method"]["femm_lock_owner"])

    def test_two_levels_refinement_and_mesh_counts(self):
        coarse, fine = self.levels["coarse"], self.levels["fine"]
        self.assertAlmostEqual(coarse["mesh_size_m"], 0.15e-3, places=12)
        self.assertAlmostEqual(coarse["arc_max_deg"], 12.0, places=12)
        self.assertAlmostEqual(fine["mesh_size_m"], 0.10e-3, places=12)
        self.assertAlmostEqual(fine["arc_max_deg"], 6.0, places=12)
        for lv in (coarse, fine):
            self.assertEqual(lv["status"], "VERIFIED")
            self.assertTrue(lv["verified"])
            self.assertEqual(lv["failed_checks"], [])
            self.assertTrue(all(lv["checks"].values()), lv["failed_checks"])
            self.assertIsInstance(lv["mesh_nodes"], int)
            self.assertIsInstance(lv["mesh_elements"], int)
            self.assertGreater(lv["mesh_nodes"], 1000)
            self.assertGreater(lv["mesh_elements"], 1000)
            self.assertTrue(lv["mesh_counts_identical_all_ports"])
            self.assertEqual(len(lv["extraction"]["mesh"]["per_port_nodes"]), 21)
            self.assertEqual(len(set(lv["extraction"]["mesh"]["per_port_nodes"])), 1)
            self.assertEqual(lv["extraction"]["n_solves"], 21)
            self.assertEqual(lv["extraction"]["n_ports"], 21)
            self.assertEqual(lv["extraction"]["port_names"], ["IN"] + [f"V{k}" for k in range(1, 21)])
            self.assertEqual(len(lv["via_currents_a"]), 20)
            self.assertTrue(lv["direct_recheck"]["mesh_matches_extraction"])
        self.assertGreater(fine["mesh_nodes"], coarse["mesh_nodes"])
        self.assertGreater(fine["mesh_elements"], coarse["mesh_elements"])
        node_growth = fine["mesh_nodes"] / coarse["mesh_nodes"]
        elem_growth = fine["mesh_elements"] / coarse["mesh_elements"]
        self.assertGreaterEqual(node_growth, 1.25)
        self.assertGreaterEqual(elem_growth, 1.25)
        mr = self.summary["mesh_refinement"]
        self.assertTrue(mr["effective"])
        self.assertTrue(mr["nodes_strictly_increasing"])
        self.assertTrue(mr["elements_strictly_increasing"])
        self.assertTrue(mr["mesh_size_decreased"])
        self.assertTrue(mr["arc_max_deg_decreased"])
        self.assertAlmostEqual(mr["node_growth_fine_over_coarse"], node_growth, places=12)
        self.assertAlmostEqual(mr["element_growth_fine_over_coarse"], elem_growth, places=12)

    def test_per_level_network_kcl_energy_nonnegativity_and_direct_recheck(self):
        for lv in (self.levels["coarse"], self.levels["fine"]):
            nc = lv["network_checks"]
            self.assertEqual(nc["status"], "PASSED")
            self.assertTrue(nc["converged"])
            self.assertTrue(nc["kcl_ok"])
            self.assertTrue(nc["energy_ok"])
            self.assertTrue(nc["power_identity_ok"])
            self.assertTrue(nc["barrel_law_ok"])
            self.assertTrue(nc["non_negativity_ok"])
            self.assertLess(nc["kcl_residual_rel"], 1e-6)
            self.assertLess(nc["energy_balance_residual_rel"], 1e-6)
            self.assertLess(nc["sheet_power_identity_residual_rel"], 1e-6)
            self.assertLess(nc["barrel_law_residual_rel"], 1e-9)
            self.assertGreaterEqual(lv["via_current_min_a"], 0.0)
            self.assertGreaterEqual(min(lv["via_electrode_potentials_v"]), 0.0)
            self.assertAlmostEqual(sum(lv["via_currents_a"]), 1.0, places=9)
            self.assertAlmostEqual(lv["via_current_mean_a"], 0.05, places=9)
            self.assertAlmostEqual(lv["I_max_over_I_mean"], lv["via_current_max_a"] / lv["via_current_mean_a"], places=9)
            self.assertAlmostEqual(lv["I_min_over_I_mean"], lv["via_current_min_a"] / lv["via_current_mean_a"], places=9)
            # direct FEMM recheck with the coupled electrode potentials
            dr = lv["direct_recheck"]
            self.assertEqual(dr["status"], "PASSED")
            self.assertTrue(dr["converged"])
            self.assertTrue(dr["mesh_matches_extraction"])
            self.assertEqual(dr["n_fe_solves"], 1)
            self.assertTrue(all(dr["checks"].values()), dr["checks"])
            self.assertLess(dr["agreement"]["max_via_current_diff_rel_i_total"], 1e-2)
            self.assertLess(dr["agreement"]["p_sheet_rel_diff"], 1e-2)
            self.assertLess(dr["agreement"]["v_in_rel_diff"], 1e-2)
            self.assertLess(dr["direct_i_in_residual_rel"], 1e-5)
            self.assertLess(dr["direct_kcl_via_residual_rel"], 1e-5)
            # timings recorded and finite
            tm = lv["timings_s"]
            self.assertGreater(tm["extraction_s"], 0.0)
            self.assertGreater(tm["direct_femm_s"], 0.0)
            self.assertGreaterEqual(tm["total_s"], 0.0)
            self.assertEqual(len(lv["extraction"]["per_solve_elapsed_s"]), 21)

    def test_each_level_recomputes_from_embedded_conductance_matrix(self):
        coupon = self.coupon
        ana = coupon.analytical()
        r_b_expected = float(ana["single_via_r_dc_ohm"])
        r_total_ideal = float(ana["r_total_ideal_equal_share_ohm"])
        r_sheet_ideal = float(ana["r_sheet_ideal_ohm"])
        for lv in (self.levels["coarse"], self.levels["fine"]):
            self.assertAlmostEqual(lv["single_via_r_dc_ohm"], r_b_expected, places=15)
            g = np.asarray(lv["extraction"]["conductance_s"], dtype=float)
            self.assertEqual(g.shape, (21, 21))
            self.assertTrue(np.all(np.isfinite(g)))
            self.assertLessEqual(float(np.max(np.abs(g - g.T))), 1e-12 * float(np.max(np.abs(g))))
            net = solve_coupled_network(g.tolist(), lv["single_via_r_dc_ohm"], 1.0)
            self.assertEqual(net["status"], "PASSED")
            metrics = coupon_resistance_metrics(
                coupon, net["via_currents_a"], net["p_sheet_w"], p_barrel_w=net["p_barrel_w"]
            )
            pairs = {
                "sharing_factor": metrics["sharing_factor"],
                "K_geom_total": metrics["geometry_factor_total"],
                "K_geom_sheet": metrics["geometry_factor_sheet"],
                "R_total_eff_ohm": metrics["r_total_eff_ohm"],
                "R_sheet_eff_ohm": metrics["r_sheet_eff_ohm"],
                "R_barrel_eff_ohm": metrics["r_barrel_eff_ohm"],
                "p_sheet_w": metrics["p_sheet_w"],
                "p_barrel_w": metrics["p_barrel_w"],
                "p_total_w": metrics["p_total_w"],
                "I_max_over_I_mean": metrics["via_current_max_over_mean"],
                "I_min_over_I_mean": metrics["via_current_min_over_mean"],
            }
            for key, recomputed in pairs.items():
                stored = float(lv[key])
                self.assertLessEqual(
                    abs(stored - recomputed),
                    1e-9 * max(abs(recomputed), 1e-30),
                    msg=f"{lv['label']} {key}: stored={stored!r} recomputed={recomputed!r}",
                )
            for a, b in zip(lv["via_currents_a"], net["via_currents_a"]):
                self.assertLessEqual(abs(a - b), 1e-12)
            for a, b in zip(lv["via_electrode_potentials_v"], net["via_electrode_potentials_v"]):
                self.assertLessEqual(abs(a - b), 1e-12)
            # direct algebraic identities
            i_v = np.asarray(lv["via_currents_a"], dtype=float)
            self.assertGreaterEqual(float(np.sum(i_v)), 0.0)
            sharing = 20.0 * float(np.sum(i_v * i_v)) / float(np.sum(i_v) ** 2)
            self.assertAlmostEqual(lv["sharing_factor"], sharing, places=9)
            self.assertAlmostEqual(lv["K_geom_sheet"], lv["R_sheet_eff_ohm"] / r_sheet_ideal, places=9)
            self.assertAlmostEqual(lv["K_geom_total"], lv["R_total_eff_ohm"] / r_total_ideal, places=9)
            self.assertAlmostEqual(
                lv["R_total_eff_ohm"], lv["R_sheet_eff_ohm"] + lv["R_barrel_eff_ohm"], places=15
            )
            self.assertAlmostEqual(lv["R_sheet_eff_ohm"], lv["p_sheet_w"], places=15)
            self.assertAlmostEqual(lv["R_barrel_eff_ohm"], lv["p_barrel_w"], places=15)
            self.assertAlmostEqual(
                lv["R_barrel_eff_ohm"], lv["single_via_r_dc_ohm"] * float(np.sum(i_v * i_v)), places=15
            )
            self.assertAlmostEqual(
                lv["R_barrel_eff_ohm"], lv["single_via_r_dc_ohm"] * sharing / 20.0, places=15
            )
            # 2-D coupled K_geom: sheet > 1, total < fixed-0 V reference value for this layout
            self.assertGreater(lv["K_geom_total"], 1.0)
            self.assertGreater(lv["K_geom_sheet"], 1.0)
            self.assertGreaterEqual(lv["sharing_factor"], 1.0 - 1e-9)
            self.assertLess(lv["sharing_factor"], 3.305246247952161)  # fixed-0 V sharing from n20 probe

    def test_relative_changes_and_pass_criterion_recomputed(self):
        s = self.summary
        coarse, fine = self.levels["coarse"], self.levels["fine"]
        tol = s["tolerance"]
        self.assertAlmostEqual(tol, 0.02, places=12)
        self.assertEqual(s["pass_metrics"], list(ms.PASS_METRICS))
        rel = s["relative_change_fine_vs_coarse"]
        self.assertEqual(set(rel), set(s["pass_metrics"]) | set(s["secondary_metrics"]))
        for key, item in rel.items():
            a, b = float(coarse[key]), float(fine[key])
            expected_rel = (b - a) / a
            self.assertAlmostEqual(item["coarse"], a, places=15)
            self.assertAlmostEqual(item["fine"], b, places=15)
            self.assertLessEqual(abs(item["relative_change"] - expected_rel), 1e-12 * max(1.0, abs(expected_rel)), msg=key)
            self.assertAlmostEqual(item["abs_change"], b - a, places=15)
            self.assertAlmostEqual(item["abs_relative_change"], abs(expected_rel), places=12)
            self.assertEqual(item["within_tolerance"], abs(expected_rel) <= tol, msg=key)
        for key in s["pass_metrics"]:
            self.assertTrue(s["pass_metrics_within_tolerance"][key], key)
            self.assertTrue(rel[key]["within_tolerance"], key)
            a, b = float(coarse[key]), float(fine[key])
            self.assertLessEqual(abs(b - a) / abs(a), 0.02, key)
        for key in s["secondary_metrics"]:
            self.assertTrue(s["secondary_metrics_within_tolerance"][key], key)
        # recompute the full evaluation from the stored level records
        eval_res = ms.evaluate_mesh_sensitivity(
            s["levels"],
            tolerance=tol,
            pass_metrics=s["pass_metrics"],
            secondary_metrics=s["secondary_metrics"],
        )
        self.assertEqual(eval_res["coupled_mesh_sensitive_pass"], s["coupled_mesh_sensitive_pass"])
        self.assertTrue(eval_res["coupled_mesh_sensitive_pass"])
        self.assertEqual(eval_res["refinement"], s["mesh_refinement"])
        self.assertEqual(eval_res["pass_metrics_within_tolerance"], s["pass_metrics_within_tolerance"])
        self.assertEqual(eval_res["secondary_metrics_within_tolerance"], s["secondary_metrics_within_tolerance"])
        self.assertEqual(eval_res["all_recorded_metrics_within_tolerance"], s["all_recorded_metrics_within_tolerance"])
        manual_pass = (
            all(lv["status"] == "VERIFIED" and lv["verified"] for lv in s["levels"])
            and eval_res["refinement"]["effective"]
            and all(rel[k]["abs_relative_change"] <= tol for k in s["pass_metrics"])
        )
        self.assertTrue(manual_pass)
        self.assertEqual(s["coupled_mesh_sensitive_pass"], manual_pass)

    def test_cleanup_manifest_and_source_probe_untouched(self):
        s = self.summary
        cl = s["cleanup"]
        self.assertTrue(cl["completed"])
        self.assertTrue(cl["removed"])
        self.assertTrue(cl["tmp_dir_removed"])
        self.assertEqual(cl["leftover_paths"], [])
        self.assertEqual(cl["errors"], [])
        self.assertTrue(cl["artifact_completeness_ok"])
        self.assertTrue(cl["all_hashes_valid"])
        self.assertEqual(cl["preexisting_tmp_dir_entries"], [])
        self.assertFalse(Path(cl["tmp_dir"]).exists(), f"temp dir was not cleaned: {cl['tmp_dir']}")
        self.assertFalse(Path(cl["run_dir"]).exists())
        files = cl["files"]
        self.assertEqual(cl["file_count"], len(files))
        self.assertEqual(cl["file_count"], 10)
        self.assertEqual(cl["expected_min_files_for_verified_levels"], 10)
        self.assertEqual(cl["verified_levels"], 2)
        self.assertEqual(cl["total_bytes"], sum(f["bytes"] for f in files))
        self.assertEqual(len({f["relative_path"] for f in files}), len(files))
        categories = set()
        levels_seen = set()
        for f in files:
            self.assertGreater(f["bytes"], 0)
            self.assertEqual(len(f["sha256"]), 64)
            self.assertTrue(set(f["sha256"]) <= HEX, f["sha256"])
            self.assertTrue(f["relative_path"].startswith("run_"))
            self.assertIn(f["level"], ("coarse", "fine"))
            self.assertIn(f["category"], ("extraction", "coupled_direct"))
            self.assertTrue(f["relative_path"].endswith((".fec", ".anc", ".json")))
            categories.add(f["category"])
            levels_seen.add(f["level"])
        self.assertEqual(categories, {"extraction", "coupled_direct"})
        self.assertEqual(levels_seen, {"coarse", "fine"})
        for lv in self.levels.values():
            self.assertEqual(
                {f["relative_path"] for f in lv["raw_artifacts"]},
                {f["relative_path"] for f in files if f["level"] == lv["label"]},
            )
            self.assertEqual(lv["raw_artifact_bytes"], sum(f["bytes"] for f in lv["raw_artifacts"]))
        # source probe was only read: SHA-256 before == after == current file
        sp = s["source_probe"]
        self.assertTrue(sp["unchanged"])
        self.assertEqual(sp["sha256_before"], sp["sha256_after"])
        self.assertEqual(len(sp["sha256_after"]), 64)
        if N20_PROBE.exists():
            self.assertEqual(_sha256_file(N20_PROBE), sp["sha256_after"])
        # coarse level reproduces the existing probe's best-layout coupled metrics
        cons = s["consistency_with_existing_probe"]
        self.assertTrue(cons["available"])
        self.assertTrue(cons["consistent_within_tolerance"])
        self.assertEqual(cons["source_probe_label"], "best_fixed0v")
        self.assertLessEqual(cons["max_relative_diff"], cons["tolerance_rel"])
        self.assertEqual(cons["source_probe_mesh_nodes"], self.levels["coarse"]["mesh_nodes"])
        self.assertEqual(cons["source_probe_mesh_elements"], self.levels["coarse"]["mesh_elements"])
        for key, item in cons["metrics"].items():
            self.assertLessEqual(item["relative_diff"], cons["tolerance_rel"], key)
        self.assertTrue(math.isfinite(s["timings_s"]["total_s"]))
        self.assertGreater(s["timings_s"]["total_s"], 0.0)
        self.assertTrue(s["limitations"])


class TestCoupledMeshSensitivityRealFemmGated(unittest.TestCase):
    @unittest.skipUnless(
        os.environ.get("PMDOS_RUN_N20_FEMM_MESH_SENSITIVITY") == "1"
        and femm_environment().get("available"),
        "set PMDOS_RUN_N20_FEMM_MESH_SENSITIVITY=1 (and provide FEMM/pyfemm) to run the real-FEMM "
        "N=20 coupled mesh-sensitivity study; ~75 s",
    )
    def test_real_femm_n20_coupled_mesh_sensitivity_gated(self):
        with tempfile.TemporaryDirectory(prefix="pmdos_n20_mesh_sens_") as td:
            tmp = Path(td)
            res = ms.run_mesh_sensitivity(
                tmp / "summary.json",
                tmp_dir=tmp / "raw_tmp",
                tolerance=0.02,
                global_timeout_s=600.0,
            )
            self.assertTrue((tmp / "summary.json").exists())
            self.assertFalse((tmp / "raw_tmp").exists())
        self.assertEqual(res["status"], "VERIFIED", res.get("checks"))
        self.assertTrue(res["verified"])
        self.assertTrue(res["coupled_mesh_sensitive_pass"])
        self.assertEqual(len(res["levels"]), 2)
        self.assertTrue(all(lv["status"] == "VERIFIED" for lv in res["levels"]))
        self.assertTrue(res["cleanup"]["completed"])
        self.assertGreater(res["levels"][1]["mesh_nodes"], res["levels"][0]["mesh_nodes"])
        self.assertGreater(res["levels"][1]["mesh_elements"], res["levels"][0]["mesh_elements"])


if __name__ == "__main__":
    unittest.main()
