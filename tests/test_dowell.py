"""Dowell 1-D foil solver tests."""

from __future__ import annotations

import unittest

from planarmag.solvers.dowell.engine import (
    FoilLayer,
    classical_block_matches_layer_model,
    dowell_foil_factor,
    dowell_harmonic_loss,
    dowell_scan,
    dowell_winding_loss,
    foil_layer_sequence_loss,
)


class TestDowell(unittest.TestCase):
    def test_dc_limit(self):
        self.assertAlmostEqual(dowell_foil_factor(35e-6, 1.0, 4), 1.0, places=9)
        self.assertAlmostEqual(dowell_foil_factor(70e-6, 10.0, 1), 1.0, places=9)

    def test_classical_matches_layer_model(self):
        for m in (1, 2, 5):
            res = classical_block_matches_layer_model(70e-6, 1e6, 10e-3, 1.0, m)
            self.assertLess(abs(res["relative_difference"]), 1e-8, msg=f"m={m}, {res}")
            self.assertGreater(res["f_r_classical"], 1.0)

    def test_known_value(self):
        # Delta = h/delta at 1 MHz for 70 um copper is ~1.060; classical Dowell m=2 gives ~1.506
        fr = dowell_foil_factor(70e-6, 1e6, 2)
        self.assertAlmostEqual(fr, 1.50615, places=4)

    def test_loss_and_harmonics(self):
        r = dowell_winding_loss(10.0, 0.01, 400e3, 70e-6, 8)
        self.assertAlmostEqual(r["r_ac_ohm"], r["r_dc_ohm"] * r["f_r"])
        self.assertAlmostEqual(r["p_ac_w"], 100.0 * r["r_dc_ohm"] * r["f_r"])
        h = dowell_harmonic_loss(0.01, 70e-6, [(1, 10.0), (3, 2.0), (5, 1.0)], 400e3, m_layers=4)
        manual = 0.0
        for n, i in ((1, 10.0), (3, 2.0), (5, 1.0)):
            manual += i * i * 0.01 * dowell_foil_factor(70e-6, n * 400e3, 4)
        self.assertAlmostEqual(h["total_p_ac_w"], manual)
        self.assertEqual(len(h["harmonics"]), 3)
        rows = dowell_scan([100e3, 400e3], [35e-6, 70e-6], 0.01, 5.0, 2)
        self.assertEqual(len(rows), 4)

    def test_sequence_interleaving_reduces_proximity_loss(self):
        f = 400_000.0
        i = 10.0
        w = 10e-3
        block = [FoilLayer(f"P{k}", 70e-6, w, i) for k in range(4)] + [FoilLayer(f"S{k}", 70e-6, w, -i) for k in range(4)]
        inter = []
        for k in range(4):
            inter.append(FoilLayer(f"P{k}", 70e-6, w, i))
            inter.append(FoilLayer(f"S{k}", 70e-6, w, -i))
        rb = foil_layer_sequence_loss(block, f)
        ri = foil_layer_sequence_loss(inter, f)
        self.assertLess(ri["f_r_total"], rb["f_r_total"])
        self.assertAlmostEqual(rb["total_p_dc_w_per_m"], ri["total_p_dc_w_per_m"])
        self.assertEqual(len(rb["layers"]), 8)

    def test_unbalanced_sequence_rejected(self):
        layers = [FoilLayer("P1", 70e-6, 10e-3, 1.0)]
        with self.assertRaises(ValueError):
            foil_layer_sequence_loss(layers, 100e3)
        with self.assertRaises(ValueError):
            dowell_foil_factor(70e-6, 100e3, 0)


if __name__ == "__main__":
    unittest.main()
