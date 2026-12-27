"""Integration tests that really call external solvers when available."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from planarmag.solvers.femm.adapter import FemmViaCoupon, femm_environment, run_mesh_convergence, solve_via_coupon


class TestFemmIntegration(unittest.TestCase):
    def test_real_femm_current_flow_coupon(self):
        env = femm_environment()
        if not env.get("available"):
            self.skipTest(f"FEMM/pyfemm unavailable: {env.get('error')}")
        with tempfile.TemporaryDirectory(prefix="pmdos_femm_test_") as tmp:
            coupon = FemmViaCoupon("it_3x3", 3, 3, 1.2e-3, 1.0e-3, 0.30e-3, 25e-6, 1.6e-3, mesh_size_m=0.15e-3)
            res = solve_via_coupon(coupon, tmp)
            self.assertEqual(res["status"], "PASSED")
            self.assertTrue(res["converged"])
            self.assertEqual(res["tier"], "L2_FEMM_2D")
            m = res["metrics"]
            self.assertLess(m["kcl_via_residual_rel"], 1e-6)
            self.assertLess(m["i_in_residual_rel"], 1e-6)
            self.assertAlmostEqual(m["sum_via_current_a"], m["i_total_a"], places=5)
            self.assertGreater(m["sharing_factor"], 1.0)
            self.assertGreater(m["geometry_factor_total"], 1.0)
            self.assertEqual(len(res["via_currents_a"]), 9)
            self.assertIsInstance(res["mesh"]["reported_nodes"], int)
            self.assertIsInstance(res["mesh"]["reported_elements"], int)
            self.assertGreater(res["mesh"]["reported_nodes"], 100)
            self.assertGreater(res["mesh"]["reported_elements"], 100)
            self.assertAlmostEqual(res["settings"]["rho_effective_ohm_m"], 1.724e-8, places=18)
            self.assertTrue((Path(tmp) / "it_3x3.fec").exists())
            self.assertTrue((Path(tmp) / "it_3x3.anc").exists())
            self.assertTrue((Path(tmp) / "it_3x3.json").exists())
            self.assertGreater((Path(tmp) / "it_3x3.fec").stat().st_size, 100)

    def test_real_femm_mesh_convergence_and_temperature(self):
        env = femm_environment()
        if not env.get("available"):
            self.skipTest(f"FEMM/pyfemm unavailable: {env.get('error')}")
        with tempfile.TemporaryDirectory(prefix="pmdos_femm_mesh_test_") as tmp:
            coupon = FemmViaCoupon("it_mesh_2x2", 2, 2, 1.2e-3, 1.2e-3, 0.30e-3, 25e-6, 1.6e-3, mesh_size_m=0.2e-3)
            mc = run_mesh_convergence(coupon, tmp, mesh_sizes_m=(0.30e-3, 0.20e-3, 0.14e-3), rel_tol=0.02)
            self.assertTrue(mc["mesh_converged"], mc)
            self.assertEqual(len(mc["levels"]), 3)
            self.assertTrue(all(lv["status"] == "PASSED" for lv in mc["levels"]))
            self.assertLess(mc["relative_change_two_finest"]["geometry_factor_total"], 0.02)
            self.assertTrue((Path(tmp) / "mesh_convergence_summary.json").exists())
            # temperature coupling: 100 degC copper resistivity is used in FEMM/material and analytical R
            c100 = FemmViaCoupon("it_2x2_100c", 2, 2, 1.2e-3, 1.2e-3, 0.30e-3, 25e-6, 1.6e-3, mesh_size_m=0.2e-3, temp_c=100.0)
            r20 = solve_via_coupon(coupon, Path(tmp) / "t20", write_artifacts=False)
            r100 = solve_via_coupon(c100, Path(tmp) / "t100", write_artifacts=False)
            self.assertAlmostEqual(r100["settings"]["rho_effective_ohm_m"], 2.2660256e-8, places=15)
            self.assertGreater(r100["metrics"]["p_sheet_w"], r20["metrics"]["p_sheet_w"] * 1.25)
            self.assertAlmostEqual(r100["metrics"]["geometry_factor_total"], r20["metrics"]["geometry_factor_total"], delta=0.02)

    def test_coupon_validation(self):
        with self.assertRaises(ValueError):
            FemmViaCoupon("bad", 2, 2, 0.45e-3, 1.0e-3, 0.30e-3, 25e-6, 1.6e-3)  # web < 0.20 mm
        with self.assertRaises(ValueError):
            FemmViaCoupon("bad2", 2, 2, 1.2e-3, 1.2e-3, 0.30e-3, 25e-6, 1.6e-3, temp_c=float("nan"))


if __name__ == "__main__":
    unittest.main()
