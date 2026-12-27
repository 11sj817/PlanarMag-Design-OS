"""Read-only checks of real FEMM mesh-convergence and N=20 layout-optimization artifacts."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "artifacts" / "data_factory"


class TestFemmStudies(unittest.TestCase):
    def test_mesh_convergence_artifact(self):
        p = DATA / "femm_mesh_convergence" / "mesh_convergence_summary.json"
        self.assertTrue(p.exists())
        mc = json.loads(p.read_text(encoding="utf-8"))
        self.assertTrue(mc["mesh_converged"])
        self.assertEqual(mc["status"], "PASSED")
        self.assertGreaterEqual(len(mc["levels"]), 3)
        for lv in mc["levels"]:
            self.assertEqual(lv["status"], "PASSED")
            self.assertIsInstance(lv["mesh_nodes"], int)
            self.assertGreater(lv["mesh_nodes"], 100)
            self.assertGreater(lv["mesh_elements"], 100)
        self.assertLess(mc["relative_change_two_finest"]["geometry_factor_total"], mc["tolerance"])
        self.assertIn("DC", mc["physics_scope"])

    def test_n20_layout_scan_artifact(self):
        p = DATA / "femm_layout_n20" / "n20_layout_scan_summary.json"
        self.assertTrue(p.exists())
        s = json.loads(p.read_text(encoding="utf-8"))
        self.assertEqual(s["n_candidates"], 12)
        self.assertEqual(s["n_passed"], 12)
        self.assertEqual(len(s["ranking"]), 12)
        self.assertEqual(s["fixed"]["pad_width_mm"], 6.5)
        self.assertEqual(s["fixed"]["N"], 20)
        k_values = [r["geometry_factor_total"] for r in s["ranking"]]
        self.assertEqual(k_values, sorted(k_values))
        self.assertAlmostEqual(s["best"]["geometry_factor_total"], k_values[0])
        self.assertTrue(all(r["kcl_via_residual_rel"] < 1e-5 for r in s["ranking"]))
        self.assertIn("DC", s["scope"])
        self.assertIn("NOT_RELEASED", s["scope"])
        self.assertTrue((DATA / "femm_layout_n20" / "n20_layout_scan.png").exists())
        self.assertTrue((DATA / "femm_layout_n20" / "n20_layout_scan.csv").exists())


if __name__ == "__main__":
    unittest.main()
