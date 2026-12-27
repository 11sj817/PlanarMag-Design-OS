"""Integration tests that really call external solvers when available."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from planarmag.solvers.femm.adapter import FemmViaCoupon, femm_environment, solve_via_coupon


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
            self.assertGreater(m["sharing_factor"], 1.0)  # DC sharing in a real 2-D coupon is nonuniform
            self.assertGreater(m["geometry_factor_total"], 1.0)
            self.assertEqual(len(res["via_currents_a"]), 9)
            self.assertTrue((Path(tmp) / "it_3x3.fec").exists())
            self.assertTrue((Path(tmp) / "it_3x3.anc").exists())
            self.assertTrue((Path(tmp) / "it_3x3.json").exists())
            self.assertGreater((Path(tmp) / "it_3x3.fec").stat().st_size, 100)


if __name__ == "__main__":
    unittest.main()
