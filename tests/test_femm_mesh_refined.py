"""Checks for the refined FEMM mesh-convergence study.

The refined study varies both the copper block mesh size and the via-hole
circular-arc maximum segment angle (default schedule: coupon.arc_max_deg,
/2, /4, ...), so reported FEMM node/element counts must actually grow.

Default tests are read-only checks of the real FEMM artifacts in
``artifacts/data_factory/femm_mesh_convergence_refined``.  Set
``PMDOS_FEMM_RUN_REFINED=1`` to also regenerate a 3-level 3x3 coupon study with
real FEMM in a temporary directory (takes ~10-20 s and waits for the shared
FEMM file lock if another process is solving).
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from planarmag.solvers.femm.adapter import (
    FemmViaCoupon,
    _default_arc_max_degs,
    femm_environment,
    run_mesh_convergence,
)

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "artifacts" / "data_factory"
REFINED_DIR = DATA / "femm_mesh_convergence_refined"
SUMMARY = REFINED_DIR / "mesh_convergence_summary.json"


class TestFemmMeshRefinedArtifact(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not SUMMARY.exists():
            raise AssertionError(f"missing refined mesh-convergence summary: {SUMMARY}")
        cls.mc = json.loads(SUMMARY.read_text(encoding="utf-8"))

    def test_summary_reports_effective_refinement_and_convergence(self):
        mc = self.mc
        self.assertTrue(mc["mesh_converged"])
        self.assertTrue(mc["mesh_refinement_effective"])
        self.assertEqual(mc["status"], "PASSED")
        self.assertGreaterEqual(len(mc["levels"]), 4)
        self.assertLessEqual(mc["relative_change_two_finest"]["geometry_factor_total"], mc["tolerance"])
        self.assertLess(mc["relative_change_two_finest"]["geometry_factor_total"], 0.02)
        for key in ("geometry_factor_total", "geometry_factor_sheet", "sharing_factor"):
            self.assertLessEqual(mc["relative_change_two_finest"][key], mc["tolerance"])
            self.assertTrue(mc["key_metrics_within_tolerance"][key])
        self.assertIn("mesh_refinement_effective", mc["criterion"])
        self.assertIn("DC", mc["physics_scope"])
        self.assertIn("does not validate AC/3-D", mc["physics_scope"])

    def test_refinement_controls_and_growth_are_real(self):
        mc = self.mc
        levels = mc["levels"]
        controls = mc["refinement_controls"]
        self.assertTrue(controls["default_arc_schedule_used"])
        arcs = [lv["arc_max_deg"] for lv in levels]
        meshes = [lv["mesh_size_m"] for lv in levels]
        nodes = [lv["mesh_nodes"] for lv in levels]
        elements = [lv["mesh_elements"] for lv in levels]
        self.assertEqual(arcs, controls["arc_max_degs_coarse_to_fine"])
        self.assertEqual(meshes, controls["mesh_sizes_m_coarse_to_fine"])
        self.assertTrue(all(b < a for a, b in zip(arcs, arcs[1:])), arcs)
        self.assertTrue(all(b < a for a, b in zip(meshes, meshes[1:])), meshes)
        self.assertTrue(all(b > a for a, b in zip(nodes, nodes[1:])), nodes)
        self.assertTrue(all(b > a for a, b in zip(elements, elements[1:])), elements)
        check = mc["refinement_check"]
        self.assertTrue(check["all_levels_passed"])
        self.assertTrue(check["nodes_strictly_increasing"])
        self.assertTrue(check["elements_strictly_increasing"])
        self.assertTrue(check["controls_changed"])
        self.assertGreaterEqual(check["node_growth_finest_over_coarsest"], check["min_growth_required"])
        self.assertGreaterEqual(check["element_growth_finest_over_coarsest"], check["min_growth_required"])
        self.assertGreaterEqual(nodes[-1] / nodes[0], 2.0)
        self.assertLessEqual(arcs[-1], 3.0)

    def test_each_level_passed_with_raw_femm_artifacts(self):
        for lv in self.mc["levels"]:
            self.assertEqual(lv["status"], "PASSED")
            self.assertTrue(lv["converged"])
            self.assertIsInstance(lv["mesh_nodes"], int)
            self.assertIsInstance(lv["mesh_elements"], int)
            self.assertGreater(lv["mesh_nodes"], 100)
            self.assertGreater(lv["mesh_elements"], 100)
            self.assertLess(lv["kcl_via_residual_rel"], 1e-5)
            self.assertLess(lv["i_in_residual_rel"], 1e-5)
            self.assertGreater(lv["geometry_factor_total"], 1.0)
            self.assertGreater(lv["geometry_factor_sheet"], 1.0)
            self.assertGreater(lv["sharing_factor"], 1.0)
            art_dir = Path(lv["artifact_dir"])
            if not art_dir.is_absolute():
                art_dir = ROOT / art_dir
            self.assertTrue(art_dir.exists(), art_dir)
            name = lv["level_coupon_id"]
            raw_json = art_dir / f"{name}.json"
            self.assertTrue(raw_json.exists(), raw_json)
            self.assertTrue((art_dir / f"{name}.fec").exists())
            self.assertTrue((art_dir / f"{name}.anc").exists())
            raw = json.loads(raw_json.read_text(encoding="utf-8"))
            self.assertEqual(raw["status"], "PASSED")
            self.assertEqual(raw["mesh"]["reported_nodes"], lv["mesh_nodes"])
            self.assertEqual(raw["mesh"]["reported_elements"], lv["mesh_elements"])
            self.assertAlmostEqual(raw["mesh"]["arc_max_deg"], lv["arc_max_deg"])
            self.assertAlmostEqual(raw["mesh"]["mesh_size_m"], lv["mesh_size_m"])


class TestFemmMeshRefinedInterface(unittest.TestCase):
    def test_default_arc_schedule_halves_from_coupon_arc(self):
        self.assertEqual(_default_arc_max_degs(3, 12.0), (12.0, 6.0, 3.0))
        self.assertEqual(_default_arc_max_degs(4, 12.0), (12.0, 6.0, 3.0, 1.5))
        self.assertEqual(_default_arc_max_degs(2, 8.0), (8.0, 4.0))

    def test_arc_sequence_length_mismatch_rejected_before_femm(self):
        coupon = FemmViaCoupon("bad-arcs", 2, 2, 1.2e-3, 1.2e-3, 0.30e-3, 25e-6, 1.6e-3)
        with tempfile.TemporaryDirectory(prefix="pmdos_femm_refined_bad_") as tmp:
            with self.assertRaises(ValueError):
                run_mesh_convergence(
                    coupon,
                    tmp,
                    mesh_sizes_m=(0.30e-3, 0.20e-3, 0.14e-3),
                    arc_max_degs=(12.0, 6.0),
                )

    @unittest.skipUnless(
        os.environ.get("PMDOS_FEMM_RUN_REFINED") == "1",
        "set PMDOS_FEMM_RUN_REFINED=1 to regenerate the refined study with real FEMM",
    )
    def test_real_femm_refined_3x3_run(self):
        env = femm_environment()
        if not env.get("available"):
            self.skipTest(f"FEMM/pyfemm unavailable: {env.get('error')}")
        coupon = FemmViaCoupon("it_refined_3x3", 3, 3, 1.2e-3, 1.0e-3, 0.30e-3, 25e-6, 1.6e-3)
        with tempfile.TemporaryDirectory(prefix="pmdos_femm_refined_live_") as tmp:
            mc = run_mesh_convergence(
                coupon,
                tmp,
                mesh_sizes_m=(0.40e-3, 0.25e-3, 0.15e-3),
                rel_tol=0.02,
            )
            self.assertTrue(mc["mesh_refinement_effective"], mc["refinement_check"])
            self.assertTrue(mc["mesh_converged"], mc)
            self.assertEqual(len(mc["levels"]), 3)
            arcs = [lv["arc_max_deg"] for lv in mc["levels"]]
            self.assertEqual(arcs, [12.0, 6.0, 3.0])
            nodes = [lv["mesh_nodes"] for lv in mc["levels"]]
            self.assertTrue(all(b > a for a, b in zip(nodes, nodes[1:])), nodes)
            self.assertTrue((Path(tmp) / "mesh_convergence_summary.json").exists())


if __name__ == "__main__":
    unittest.main()
