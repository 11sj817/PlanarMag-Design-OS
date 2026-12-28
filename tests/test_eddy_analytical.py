"""Analytical 1-D slab eddy-current reference tests (no Maxwell results)."""

from __future__ import annotations

import cmath
import math
import unittest

from planarmag.analytical.conductor import foil_dc_resistance, skin_depth
from planarmag.analytical.eddy import (
    slab_ac_resistance_factor,
    slab_dc_resistance_ohm,
    slab_impedance_per_square,
)
from planarmag.core.constants import COPPER_RHO_20_OHM_M, MU_0_H_PER_M
from planarmag.solvers.dowell.engine import dowell_foil_factor

RHO_CU = COPPER_RHO_20_OHM_M


class TestEddyAnalytical(unittest.TestCase):
    def test_dc_limit_as_frequency_or_thickness_goes_to_zero(self):
        cases = [(70e-6, 1e-9), (1e-12, 1e6), (35e-6, 1.0)]
        for h, f in cases:
            self.assertAlmostEqual(slab_ac_resistance_factor(h, f, RHO_CU), 1.0, places=12)
            self.assertAlmostEqual(dowell_foil_factor(h, f, 1, RHO_CU), 1.0, places=8)
        # Exactly f = 0 or h = 0 is outside the positive-parameter domain.
        with self.assertRaises(ValueError):
            slab_ac_resistance_factor(70e-6, 0.0, RHO_CU)
        with self.assertRaises(ValueError):
            slab_ac_resistance_factor(0.0, 100e3, RHO_CU)

    def test_thin_slab_quartic_series(self):
        f = 100e3
        for delta in (0.01, 0.05, 0.1):
            h = delta * skin_depth(f, RHO_CU)
            fr = slab_ac_resistance_factor(h, f, RHO_CU)
            series = 1.0 + (4.0 / 45.0) * delta**4
            self.assertLess(abs(fr - series) / series, 1e-10, msg=f"Delta={delta}")
            self.assertGreater(fr, 1.0)

    def test_known_values_at_delta_one(self):
        delta = 1.0
        f = 100e3
        h = delta * skin_depth(f, RHO_CU)
        denom = math.cosh(2.0) - math.cos(2.0)
        expected_real = (math.sinh(2.0) + math.sin(2.0)) / denom
        expected_imag = (math.sinh(2.0) - math.sin(2.0)) / denom
        self.assertAlmostEqual(expected_real, 1.0856357047503278, places=12)
        self.assertAlmostEqual(expected_imag, 0.6503925810415222, places=12)
        self.assertAlmostEqual(slab_ac_resistance_factor(h, f, RHO_CU), expected_real, places=12)
        z = slab_impedance_per_square(h, f, RHO_CU)
        self.assertAlmostEqual(z.real / (RHO_CU / h), expected_real, places=12)
        self.assertAlmostEqual(z.imag / (RHO_CU / h), expected_imag, places=12)
        # Independent direct evaluation of (rho/h) * z * coth(z), coth = 1/tanh.
        z_direct = (RHO_CU / h) * complex(delta, delta) / cmath.tanh(complex(delta, delta))
        self.assertLess(abs(z - z_direct) / abs(z_direct), 1e-12)

    def test_thin_and_thick_slab_regimes(self):
        f = 100e3
        delta0 = skin_depth(f, RHO_CU)
        # Thin slab: barely above DC.
        h_thin = 0.2 * delta0
        fr_thin = slab_ac_resistance_factor(h_thin, f, RHO_CU)
        self.assertGreater(fr_thin, 1.0)
        self.assertLess(fr_thin, 1.001)
        # Thick slab (Delta = 10): matches the closed hyperbolic form and is near Delta.
        h_thick = 10.0 * delta0
        fr_thick = slab_ac_resistance_factor(h_thick, f, RHO_CU)
        closed = 10.0 * (math.sinh(20.0) + math.sin(20.0)) / (math.cosh(20.0) - math.cos(20.0))
        self.assertLess(abs(fr_thick - closed) / closed, 1e-12)
        self.assertLess(abs(fr_thick - 10.0) / 10.0, 1e-7)
        # Fixed thickness in the thick-slab regime: F_R scales as sqrt(f).
        h_scale = 50.0 * delta0
        fr_1 = slab_ac_resistance_factor(h_scale, f, RHO_CU)
        fr_4 = slab_ac_resistance_factor(h_scale, 4.0 * f, RHO_CU)
        self.assertLess(abs(fr_4 / fr_1 - 2.0), 1e-12)

    def test_high_frequency_asymptote_and_surface_impedance(self):
        f = 100e3
        delta0 = skin_depth(f, RHO_CU)
        r_surface = RHO_CU / delta0  # rho / delta
        for delta in (30.0, 50.0, 100.0, 1000.0):
            h = delta * delta0
            fr = slab_ac_resistance_factor(h, f, RHO_CU)
            self.assertLess(abs(fr - delta) / delta, 1e-12, msg=f"Delta={delta}")
            z = slab_impedance_per_square(h, f, RHO_CU)
            self.assertTrue(math.isfinite(z.real) and math.isfinite(z.imag))
            self.assertLess(abs(z.real - r_surface) / r_surface, 1e-12)
            self.assertLess(abs(z.imag - r_surface) / r_surface, 1e-12)

    def test_large_delta_does_not_overflow(self):
        for h, f in ((1e-3, 1e6), (70e-6, 1e8), (70e-6, 1e10)):
            delta = h / skin_depth(f, RHO_CU)
            self.assertGreater(delta, 10.0)
            fr = slab_ac_resistance_factor(h, f, RHO_CU)
            self.assertTrue(math.isfinite(fr))
            self.assertLess(abs(fr - delta) / delta, 1e-6)
            z = slab_impedance_per_square(h, f, RHO_CU)
            self.assertTrue(math.isfinite(z.real) and math.isfinite(z.imag))

    def test_matches_dowell_m1_for_all_delta(self):
        f = 400e3
        delta0 = skin_depth(f, RHO_CU)
        deltas = [
            1e-5,
            1e-4,
            3e-4,
            1e-3,
            1e-2,
            0.05,
            0.1,
            0.3,
            0.5,
            1.0,
            2.0,
            5.0,
            10.0,
            15.0,
            19.99,
            20.0,
            20.01,
            30.0,
            100.0,
        ]
        for delta in deltas:
            h = delta * delta0
            fr_slab = slab_ac_resistance_factor(h, f, RHO_CU)
            fr_dowell = dowell_foil_factor(h, f, m_layers=1, rho_ohm_m=RHO_CU)
            rel_err = abs(fr_slab - fr_dowell) / fr_dowell
            self.assertLess(rel_err, 1e-8, msg=f"Delta={delta}: slab={fr_slab!r}, dowell={fr_dowell!r}, rel={rel_err:.3e}")

    def test_matches_dowell_m1_for_other_mu_and_rho(self):
        f = 100e3
        for mu_r, rho, delta in ((4.0, RHO_CU, 1.0), (1.0, 3.0e-8, 2.5), (100.0, RHO_CU, 0.7)):
            h = delta * skin_depth(f, rho, mu_r)
            fr_slab = slab_ac_resistance_factor(h, f, rho, mu_r)
            fr_dowell = dowell_foil_factor(h, f, m_layers=1, rho_ohm_m=rho, mu_r=mu_r)
            self.assertLess(abs(fr_slab - fr_dowell) / fr_dowell, 1e-8, msg=f"mu_r={mu_r}, rho={rho}, Delta={delta}")

    def test_factor_depends_only_on_delta(self):
        h = 70e-6
        f = 100e3
        # Delta = h * sqrt(pi * f * mu0 * mu_r / rho): 2*h at f equals h at 4*f.
        self.assertAlmostEqual(
            slab_ac_resistance_factor(2.0 * h, f, RHO_CU),
            slab_ac_resistance_factor(h, 4.0 * f, RHO_CU),
            places=12,
        )
        # mu_r = 4 equals doubling thickness (mu_r = 1).
        self.assertAlmostEqual(
            slab_ac_resistance_factor(h, f, RHO_CU, mu_r=4.0),
            slab_ac_resistance_factor(2.0 * h, f, RHO_CU, mu_r=1.0),
            places=12,
        )

    def test_dc_resistance_and_power_relations(self):
        length, width, thickness, frequency, current = 0.1, 5e-3, 70e-6, 1e6, 10.0
        r_dc = slab_dc_resistance_ohm(length, width, thickness, RHO_CU)
        self.assertAlmostEqual(r_dc, RHO_CU * length / (width * thickness), places=15)
        self.assertAlmostEqual(r_dc, foil_dc_resistance(length, width, thickness, RHO_CU), places=15)

        z_sq = slab_impedance_per_square(thickness, frequency, RHO_CU)
        fr = slab_ac_resistance_factor(thickness, frequency, RHO_CU)
        self.assertLess(abs(z_sq.real - (RHO_CU / thickness) * fr) / z_sq.real, 1e-12)
        # Resistance per square scales to a finite patch as L / W.
        r_ac_from_sheet = z_sq.real * length / width
        r_ac = r_dc * fr
        self.assertLess(abs(r_ac_from_sheet - r_ac) / r_ac, 1e-12)
        self.assertGreater(r_ac, r_dc)

        # Power: I_rms^2 * R_ac must equal R_square * K_rms^2 * (L * W).
        p_ac = current**2 * r_ac
        p_dc = current**2 * r_dc
        k_rms = current / width  # A/m
        p_from_square = z_sq.real * k_rms**2 * length * width
        self.assertLess(abs(p_from_square - p_ac) / p_ac, 1e-12)
        self.assertGreater(p_ac, p_dc)
        # Z_square = R_square + j*X_square with positive internal reactance.
        self.assertGreater(z_sq.imag, 0.0)

    def test_low_frequency_internal_inductance_limit(self):
        f = 100e3
        delta = 0.01
        h = delta * skin_depth(f, RHO_CU)
        z = slab_impedance_per_square(h, f, RHO_CU)
        # Thin slab: R_square -> rho/h and X_square -> omega * mu0 * mu_r * h / 3.
        self.assertLess(abs(z.real - RHO_CU / h) / (RHO_CU / h), 1e-8)
        x_expected = 2.0 * math.pi * f * MU_0_H_PER_M * h / 3.0
        self.assertLess(abs(z.imag - x_expected) / x_expected, 1e-8)
        # Thin slab, fixed geometry: X_square = omega * mu0 * mu_r * h / 3 is linear in mu_r.
        mu_r = 2.0
        z_mu = slab_impedance_per_square(h, f, RHO_CU, mu_r=mu_r)
        x_mu_expected = mu_r * x_expected
        self.assertLess(abs(z_mu.imag - x_mu_expected) / x_mu_expected, 1e-8)
        self.assertLess(abs(z_mu.real - RHO_CU / h) / (RHO_CU / h), 1e-8)

    def test_invalid_inputs_rejected(self):
        valid = dict(thickness_m=70e-6, frequency_hz=100e3, rho_ohm_m=RHO_CU, mu_r=1.0)
        for bad in (0.0, -1e-6, float("nan"), float("inf"), float("-inf")):
            for name in valid:
                kwargs = dict(valid)
                kwargs[name] = bad
                with self.assertRaises(ValueError, msg=f"{name}={bad!r}"):
                    slab_ac_resistance_factor(**kwargs)
                with self.assertRaises(ValueError, msg=f"{name}={bad!r}"):
                    slab_impedance_per_square(**kwargs)
        for bad_mu in (0.0, -1.0, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                slab_ac_resistance_factor(70e-6, 100e3, RHO_CU, mu_r=bad_mu)
            with self.assertRaises(ValueError):
                slab_impedance_per_square(70e-6, 100e3, RHO_CU, mu_r=bad_mu)
        bad_geometry = [
            dict(length_m=0.0, width_m=5e-3, thickness_m=70e-6, rho_ohm_m=RHO_CU),
            dict(length_m=0.1, width_m=-5e-3, thickness_m=70e-6, rho_ohm_m=RHO_CU),
            dict(length_m=0.1, width_m=5e-3, thickness_m=0.0, rho_ohm_m=RHO_CU),
            dict(length_m=0.1, width_m=5e-3, thickness_m=70e-6, rho_ohm_m=0.0),
            dict(length_m=float("nan"), width_m=5e-3, thickness_m=70e-6, rho_ohm_m=RHO_CU),
            dict(length_m=0.1, width_m=float("inf"), thickness_m=70e-6, rho_ohm_m=RHO_CU),
            dict(length_m=0.1, width_m=5e-3, thickness_m=float("-inf"), rho_ohm_m=RHO_CU),
            dict(length_m=0.1, width_m=5e-3, thickness_m=70e-6, rho_ohm_m=float("nan")),
        ]
        for kwargs in bad_geometry:
            with self.assertRaises(ValueError):
                slab_dc_resistance_ohm(**kwargs)
        # Booleans and non-numeric values are rejected too.
        with self.assertRaises(ValueError):
            slab_ac_resistance_factor(True, 100e3, RHO_CU)
        with self.assertRaises(ValueError):
            slab_impedance_per_square("70e-6", 100e3, RHO_CU)


if __name__ == "__main__":
    unittest.main()
