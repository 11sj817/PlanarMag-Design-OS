"""Deterministic L0 analytical tests."""

from __future__ import annotations

import math
import unittest

from planarmag.analytical.conductor import (
    copper_resistivity,
    foil_dc_resistance,
    min_vias_for_current_density,
    min_vias_for_loss,
    parallel_via_loss,
    required_foil_width,
    required_via_diameter,
    skin_depth,
    via_barrel_area,
    via_dc_resistance,
    via_point,
)
from planarmag.analytical.transformer import (
    core_loss_steinmetz,
    flux_density_sine_rms,
    flux_density_square_rms,
    llc_resonant_frequency_hz,
    magnetizing_inductance,
    turns_ratio,
)
from planarmag.core.constants import COPPER_RHO_20_OHM_M


class TestViaAnalytics(unittest.TestCase):
    def test_benchmark_reference_area(self):
        area = via_barrel_area(0.30e-3, 25e-6)
        self.assertAlmostEqual(area * 1e6, 0.02552544031, places=8)
        self.assertLess(abs(area * 1e6 - 0.02553) / 0.02553, 0.002)

    def test_benchmark_reference_resistance(self):
        r = via_dc_resistance(0.30e-3, 25e-6, 1.60e-3, COPPER_RHO_20_OHM_M)
        self.assertAlmostEqual(r * 1e3, 1.080647372, places=7)
        self.assertLess(abs(r * 1e3 - 1.081) / 1.081, 0.002)

    def test_benchmark_min_vias_is_20(self):
        r = via_dc_resistance(0.30e-3, 25e-6, 1.60e-3)
        n = min_vias_for_loss(66.64, r, 0.25)
        self.assertEqual(n, 20)
        self.assertLessEqual(parallel_via_loss(66.64, 20, r), 0.25)
        self.assertGreater(parallel_via_loss(66.64, 19, r), 0.25)

    def test_required_diameter_inverts_budget(self):
        d = required_via_diameter(66.64, 20, 25e-6, 1.60e-3, 0.25)
        self.assertAlmostEqual(d * 1e3, 0.286937319, places=7)
        # 0.25 mm with 20 vias exceeds budget, 0.30 mm stays below budget
        self.assertGreater(parallel_via_loss(66.64, 20, via_dc_resistance(0.25e-3, 25e-6, 1.6e-3)), 0.25)
        self.assertLess(parallel_via_loss(66.64, 20, via_dc_resistance(0.30e-3, 25e-6, 1.6e-3)), 0.25)
        d_req = required_via_diameter(66.64, 20, 25e-6, 1.60e-3, 0.25)
        loss_at_d_req = parallel_via_loss(66.64, 20, via_dc_resistance(d_req, 25e-6, 1.6e-3))
        self.assertAlmostEqual(loss_at_d_req, 0.25, places=10)
        with self.assertRaises(ValueError):
            required_via_diameter(66.64, 0, 25e-6, 1.6e-3, 0.25)
        with self.assertRaises(ValueError):
            required_via_diameter(66.64, 20, 0.0, 1.6e-3, 0.25)

    def test_temperature_correction(self):
        self.assertAlmostEqual(copper_resistivity(20.0), COPPER_RHO_20_OHM_M)
        rho100 = copper_resistivity(100.0)
        self.assertAlmostEqual(rho100 / COPPER_RHO_20_OHM_M, 1.0 + 3.93e-3 * 80.0, places=12)
        self.assertGreater(rho100, COPPER_RHO_20_OHM_M)

    def test_sharing_factor_increases_loss(self):
        ideal = parallel_via_loss(66.64, 20, 1.08e-3, 1.0)
        nonuniform = parallel_via_loss(66.64, 20, 1.08e-3, 1.30)
        self.assertAlmostEqual(nonuniform, ideal * 1.30)
        with self.assertRaises(ValueError):
            parallel_via_loss(66.64, 20, 1.08e-3, 0.9)
        with self.assertRaises(ValueError):
            parallel_via_loss(66.64, 0, 1.08e-3)

    def test_current_density_and_foil_width(self):
        n = min_vias_for_current_density(66.64, 100e6, 0.3e-3, 25e-6)
        self.assertEqual(n, math.ceil(66.64 / (100e6 * via_barrel_area(0.3e-3, 25e-6))))
        w = required_foil_width(33.32, 70e-6, 10e6)
        self.assertAlmostEqual(w * 1e3, 47.6, places=9)
        r = foil_dc_resistance(0.1, w, 70e-6)
        self.assertAlmostEqual(r, COPPER_RHO_20_OHM_M * 0.1 / (w * 70e-6))

    def test_skin_depth(self):
        d = skin_depth(400e3, COPPER_RHO_20_OHM_M)
        self.assertAlmostEqual(d * 1e6, 104.5, delta=0.2)

    def test_via_point_shape(self):
        p = via_point(0.30e-3, 25e-6, 1.60e-3, 66.64, 0.25)
        self.assertEqual(p.min_vias_loss, 20)
        self.assertAlmostEqual(p.loss_at_min_vias_w, 0.23995178, places=7)
        self.assertAlmostEqual(p.average_current_per_via_a, 66.64 / 20)
        self.assertAlmostEqual(p.total_loss_w, p.loss_at_min_vias_w)

    def test_input_validation(self):
        with self.assertRaises(ValueError):
            via_barrel_area(0.0, 25e-6)
        with self.assertRaises(ValueError):
            via_dc_resistance(0.3e-3, -1e-6, 1.6e-3)
        with self.assertRaises(ValueError):
            skin_depth(-1.0)


class TestTransformerAnalytics(unittest.TestCase):
    def test_basic_relations(self):
        self.assertEqual(turns_ratio(8, 2), 4.0)
        self.assertAlmostEqual(flux_density_square_rms(400.0, 400e3, 4, 100e-6), 400.0 / (4 * 400e3 * 4 * 100e-6))
        self.assertAlmostEqual(flux_density_sine_rms(400.0, 100e3, 4, 100e-6), 400.0 / (math.sqrt(2.0) * math.pi * 100e3 * 4 * 100e-6))
        self.assertAlmostEqual(flux_density_sine_rms(400.0, 100e3, 4, 100e-6), 2.25079, places=4)
        self.assertAlmostEqual(magnetizing_inductance(100e-9, 20), 40e-6)
        self.assertAlmostEqual(llc_resonant_frequency_hz(3.7e-6, 330e-9), 1 / (2 * math.pi * math.sqrt(3.7e-6 * 330e-9)))
        p = core_loss_steinmetz(1e-6, 1.0, 1e5, 0.1, 1.3, 2.5)
        self.assertAlmostEqual(p, 1e-6 * (1e5**1.3) * (0.1**2.5))
        with self.assertRaises(ValueError):
            flux_density_sine_rms(400, 0, 4, 100e-6)


    def test_strict_validation_and_temperature_coupling(self):
        # Non-finite / invalid inputs must not propagate NaN or negative resistance.
        for bad_temp in (float("nan"), float("inf"), -300.0):
            with self.assertRaises(ValueError):
                copper_resistivity(bad_temp)
        with self.assertRaises(ValueError):
            copper_resistivity(-250.0)  # linear model becomes non-positive below ~-234 C
        rho100 = copper_resistivity(100.0)
        self.assertAlmostEqual(rho100, COPPER_RHO_20_OHM_M * (1.0 + 3.93e-3 * 80.0), places=18)
        p100_at_20 = parallel_via_loss(66.64, 20, via_dc_resistance(0.30e-3, 25e-6, 1.6e-3, rho100))
        self.assertAlmostEqual(p100_at_20, 0.31539, places=4)
        self.assertGreater(p100_at_20, 0.30)
        self.assertEqual(min_vias_for_loss(66.64, via_dc_resistance(0.30e-3, 25e-6, 1.6e-3, rho100), 0.25), 26)
        with self.assertRaises(ValueError):
            min_vias_for_loss(66.64, -1e-3, 0.25)
        with self.assertRaises(ValueError):
            min_vias_for_loss(float("nan"), 1e-3, 0.25)
        with self.assertRaises(ValueError):
            required_via_diameter(0.0, 20, 25e-6, 1.6e-3, 0.25)
        with self.assertRaises(ValueError):
            via_point(0.30e-3, 25e-6, 1.6e-3, 66.64, 0.25, sharing_factor=0.9)

    def test_sharing_factor_in_inverse_diameter_and_peak_density(self):
        d_req = required_via_diameter(66.64, 20, 25e-6, 1.6e-3, 0.25, sharing_factor=1.3)
        self.assertAlmostEqual(d_req * 1e3, 0.380519, places=5)
        loss = parallel_via_loss(66.64, 20, via_dc_resistance(d_req, 25e-6, 1.6e-3), 1.3)
        self.assertAlmostEqual(loss, 0.25, places=10)
        n_ideal = min_vias_for_current_density(66.64, 100e6, 0.30e-3, 25e-6, 1.0)
        n_nonuniform = min_vias_for_current_density(66.64, 100e6, 0.30e-3, 25e-6, 1.3)
        self.assertGreaterEqual(n_nonuniform, n_ideal)
        self.assertGreaterEqual(1.3 * 66.64 / n_nonuniform, 0.0)
        self.assertLessEqual(1.3 * 66.64 / n_nonuniform, 100e6 * via_barrel_area(0.30e-3, 25e-6) + 1e-9)

    def test_transformer_validation(self):
        for args in [(8.5, 2), (8, 2.0), (0, 2)]:
            with self.assertRaises(ValueError):
                turns_ratio(*args)
        with self.assertRaises(ValueError):
            flux_density_square_rms(400.0, 0.0, 4, 100e-6)
        with self.assertRaises(ValueError):
            flux_density_sine_rms(-1.0, 100e3, 4, 100e-6)
        with self.assertRaises(ValueError):
            core_loss_steinmetz(1e-6, 1.0, 1e5, 0.1, float("nan"), 2.5)
        with self.assertRaises(ValueError):
            core_loss_steinmetz(1e-6, 1.0, 1e5, 0.1, -1.0, 2.5)


if __name__ == "__main__":
    unittest.main()
