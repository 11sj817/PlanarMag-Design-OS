"""Tests for deterministic L0 core-loss tools (synthetic parameters only).

All Steinmetz coefficients used here are clearly synthetic numbers chosen to
exercise the software; none is a measured or manufacturer material constant.
"""

from __future__ import annotations

import math
import unittest

from planarmag.analytical.core_loss import (
    core_loss_w,
    fit_steinmetz,
    igse_core_loss_w,
    igse_volumetric_loss,
    steinmetz_k_to_igse_ki,
    volumetric_loss_steinmetz,
)

# Synthetic Steinmetz parameters (software test values, not material data).
SYN_K = 3.7
SYN_ALPHA = 1.55
SYN_BETA = 2.65
SYN_F_HZ = 100e3
SYN_B_PK_T = 0.08
SYN_VE_M3 = 2.5e-5  # synthetic effective volume, m^3


def _sine_waveform(f_hz: float, b_pk_t: float, n_intervals: int) -> tuple[list[float], list[float]]:
    t = [i / (n_intervals * f_hz) for i in range(n_intervals + 1)]
    b = [b_pk_t * math.sin(2.0 * math.pi * i / n_intervals) for i in range(n_intervals + 1)]
    return b, t


def _symmetric_triangle(f_hz: float, b_pk_t: float) -> tuple[list[float], list[float]]:
    period = 1.0 / f_hz
    return [-b_pk_t, b_pk_t, -b_pk_t], [0.0, 0.5 * period, period]


class TestSteinmetzLoss(unittest.TestCase):
    def test_formula_and_units(self):
        pv = volumetric_loss_steinmetz(SYN_F_HZ, SYN_B_PK_T, SYN_K, SYN_ALPHA, SYN_BETA)
        expected = SYN_K * (SYN_F_HZ**SYN_ALPHA) * (SYN_B_PK_T**SYN_BETA)
        self.assertAlmostEqual(pv, expected, places=12)
        self.assertGreater(pv, 0.0)

    def test_frequency_and_flux_scaling(self):
        pv0 = volumetric_loss_steinmetz(SYN_F_HZ, SYN_B_PK_T, SYN_K, SYN_ALPHA, SYN_BETA)
        pv_f2 = volumetric_loss_steinmetz(2.0 * SYN_F_HZ, SYN_B_PK_T, SYN_K, SYN_ALPHA, SYN_BETA)
        pv_b2 = volumetric_loss_steinmetz(SYN_F_HZ, 2.0 * SYN_B_PK_T, SYN_K, SYN_ALPHA, SYN_BETA)
        pv_fb2 = volumetric_loss_steinmetz(2.0 * SYN_F_HZ, 2.0 * SYN_B_PK_T, SYN_K, SYN_ALPHA, SYN_BETA)
        self.assertAlmostEqual(pv_f2 / pv0, 2.0**SYN_ALPHA, places=12)
        self.assertAlmostEqual(pv_b2 / pv0, 2.0**SYN_BETA, places=12)
        self.assertAlmostEqual(pv_fb2 / pv0, 2.0 ** (SYN_ALPHA + SYN_BETA), places=12)

    def test_core_loss_scales_with_effective_volume(self):
        pv = volumetric_loss_steinmetz(SYN_F_HZ, SYN_B_PK_T, SYN_K, SYN_ALPHA, SYN_BETA)
        loss = core_loss_w(SYN_F_HZ, SYN_B_PK_T, SYN_K, SYN_ALPHA, SYN_BETA, SYN_VE_M3)
        self.assertAlmostEqual(loss, pv * SYN_VE_M3, places=12)
        loss_double = core_loss_w(SYN_F_HZ, SYN_B_PK_T, SYN_K, SYN_ALPHA, SYN_BETA, 2.0 * SYN_VE_M3)
        self.assertAlmostEqual(loss_double, 2.0 * loss, places=12)

    def test_zero_flux_density_returns_zero(self):
        self.assertEqual(
            volumetric_loss_steinmetz(SYN_F_HZ, 0.0, SYN_K, SYN_ALPHA, SYN_BETA), 0.0
        )
        self.assertEqual(
            core_loss_w(SYN_F_HZ, 0.0, SYN_K, SYN_ALPHA, SYN_BETA, SYN_VE_M3), 0.0
        )

    def test_invalid_inputs_raise(self):
        base = {
            "f_hz": SYN_F_HZ,
            "b_pk_t": SYN_B_PK_T,
            "k": SYN_K,
            "alpha": SYN_ALPHA,
            "beta": SYN_BETA,
        }
        bad_values = [
            ("f_hz", 0.0),
            ("f_hz", -1.0),
            ("f_hz", float("nan")),
            ("f_hz", float("inf")),
            ("f_hz", "100e3"),
            ("b_pk_t", -1e-12),
            ("b_pk_t", float("nan")),
            ("b_pk_t", float("inf")),
            ("k", 0.0),
            ("k", -1.0),
            ("k", float("nan")),
            ("k", float("inf")),
            ("alpha", 0.0),
            ("alpha", -1.0),
            ("alpha", float("nan")),
            ("beta", 0.0),
            ("beta", -1.0),
            ("beta", float("nan")),
            ("beta", float("inf")),
        ]
        for key, bad in bad_values:
            args = dict(base)
            args[key] = bad
            with self.subTest(key=key, bad=bad):
                with self.assertRaises(ValueError):
                    volumetric_loss_steinmetz(**args)

        # B = 0 must not bypass validation of the other parameters.
        with self.assertRaises(ValueError):
            volumetric_loss_steinmetz(SYN_F_HZ, 0.0, 0.0, SYN_ALPHA, SYN_BETA)
        with self.assertRaises(ValueError):
            volumetric_loss_steinmetz(0.0, 0.0, SYN_K, SYN_ALPHA, SYN_BETA)

        for bad_ve in (0.0, -1e-6, float("nan"), float("inf")):
            with self.subTest(bad_ve=bad_ve):
                with self.assertRaises(ValueError):
                    core_loss_w(SYN_F_HZ, SYN_B_PK_T, SYN_K, SYN_ALPHA, SYN_BETA, bad_ve)
                with self.assertRaises(ValueError):
                    core_loss_w(SYN_F_HZ, 0.0, SYN_K, SYN_ALPHA, SYN_BETA, bad_ve)


class TestIGSE(unittest.TestCase):
    def test_ki_conversion_closed_form_reference_points(self):
        # alpha=1, beta=2: I_1 = 4, (2*pi)^0 = 1, 2^(1-2) = 1/2 -> k_i = k / 8.
        self.assertAlmostEqual(steinmetz_k_to_igse_ki(2.4, 1.0, 2.0), 2.4 / 8.0, places=14)
        # alpha=beta=1: I_1 = 4 -> k_i = k / 4.
        self.assertAlmostEqual(steinmetz_k_to_igse_ki(2.4, 1.0, 1.0), 2.4 / 4.0, places=14)
        # alpha=2, beta=2: I_2 = pi, (2*pi)^(-1) -> k_i = k / (2*pi^2).
        self.assertAlmostEqual(
            steinmetz_k_to_igse_ki(2.4, 2.0, 2.0), 2.4 / (2.0 * math.pi**2), places=14
        )

    def test_sine_wave_matches_classical_steinmetz(self):
        n = 8192
        b, t = _sine_waveform(SYN_F_HZ, SYN_B_PK_T, n)
        k_i = steinmetz_k_to_igse_ki(SYN_K, SYN_ALPHA, SYN_BETA)
        pv_igse = igse_volumetric_loss(b, t, k_i, SYN_ALPHA, SYN_BETA)
        pv_classic = volumetric_loss_steinmetz(
            SYN_F_HZ, SYN_B_PK_T, SYN_K, SYN_ALPHA, SYN_BETA
        )
        self.assertLess(abs(pv_igse - pv_classic) / pv_classic, 1e-6)

        # Coarser sampling of the same sine remains close and converges.
        b_coarse, t_coarse = _sine_waveform(SYN_F_HZ, SYN_B_PK_T, 512)
        pv_coarse = igse_volumetric_loss(b_coarse, t_coarse, k_i, SYN_ALPHA, SYN_BETA)
        err_coarse = abs(pv_coarse - pv_classic) / pv_classic
        err_fine = abs(pv_igse - pv_classic) / pv_classic
        self.assertLess(err_coarse, 1e-4)
        self.assertLess(err_fine, err_coarse)

    def test_symmetric_triangle_relation_to_classical_steinmetz(self):
        f = SYN_F_HZ
        b_m = SYN_B_PK_T
        # For alpha=2 the iGSE triangle/sine ratio is exactly 8/pi^2,
        # independent of beta.
        beta = SYN_BETA
        k_i = steinmetz_k_to_igse_ki(SYN_K, 2.0, beta)
        b, t = _symmetric_triangle(f, b_m)
        pv_tri = igse_volumetric_loss(b, t, k_i, 2.0, beta)
        pv_classic = volumetric_loss_steinmetz(f, b_m, SYN_K, 2.0, beta)
        self.assertAlmostEqual(pv_tri / pv_classic, 8.0 / math.pi**2, places=12)

        # For alpha=1, beta=2 the iGSE triangle equals the classical Steinmetz
        # value (ratio 1), which is an independent check of the k_i convention.
        k_i_12 = steinmetz_k_to_igse_ki(SYN_K, 1.0, 2.0)
        pv_tri_12 = igse_volumetric_loss(b, t, k_i_12, 1.0, 2.0)
        pv_classic_12 = volumetric_loss_steinmetz(f, b_m, SYN_K, 1.0, 2.0)
        self.assertAlmostEqual(pv_tri_12 / pv_classic_12, 1.0, places=12)

        # General exponent pair against the explicit segment analytic value:
        # slope = 4*f*Bm, DeltaB = 2*Bm, no hold intervals.
        k_i_gen = steinmetz_k_to_igse_ki(SYN_K, SYN_ALPHA, SYN_BETA)
        pv_gen = igse_volumetric_loss(b, t, k_i_gen, SYN_ALPHA, SYN_BETA)
        expected = k_i_gen * (4.0 * f * b_m) ** SYN_ALPHA * (2.0 * b_m) ** (
            SYN_BETA - SYN_ALPHA
        )
        self.assertLess(abs(pv_gen - expected) / expected, 1e-12)

    def test_unipolar_dc_biased_triangle_uses_full_cycle_swing(self):
        f = SYN_F_HZ
        b_m = SYN_B_PK_T
        period = 1.0 / f
        beta = SYN_BETA
        k_i = steinmetz_k_to_igse_ki(SYN_K, 2.0, beta)

        # Unipolar 0 -> Bm -> 0 has the same swing |slope| and DeltaB as a
        # symmetric -Bm/2 -> +Bm/2 -> -Bm/2 waveform (DC offset must not matter).
        b_uni = [0.0, b_m, 0.0]
        b_sym_half = [-0.5 * b_m, 0.5 * b_m, -0.5 * b_m]
        t = [0.0, 0.5 * period, period]
        pv_uni = igse_volumetric_loss(b_uni, t, k_i, 2.0, beta)
        pv_sym_half = igse_volumetric_loss(b_sym_half, t, k_i, 2.0, beta)
        self.assertAlmostEqual(pv_uni, pv_sym_half, places=12)

        # The unipolar waveform swings Bm peak-to-peak, so its B_pk is Bm/2;
        # it must NOT be evaluated as a Bm-amplitude sinusoid.
        pv_classic_half = volumetric_loss_steinmetz(f, 0.5 * b_m, SYN_K, 2.0, beta)
        pv_classic_full = volumetric_loss_steinmetz(f, b_m, SYN_K, 2.0, beta)
        self.assertAlmostEqual(pv_uni / pv_classic_half, 8.0 / math.pi**2, places=12)
        self.assertNotAlmostEqual(pv_uni, pv_classic_full, places=3)

        # Compared with the symmetric +/-Bm triangle (DeltaB doubled), the
        # unipolar result is smaller by 2^beta.
        b_sym_full = [-b_m, b_m, -b_m]
        pv_sym_full = igse_volumetric_loss(b_sym_full, t, k_i, 2.0, beta)
        self.assertAlmostEqual(pv_sym_full / pv_uni, 2.0**beta, places=12)

    def test_piecewise_segment_split_and_constant_hold(self):
        f = SYN_F_HZ
        b_m = SYN_B_PK_T
        period = 1.0 / f
        beta = SYN_BETA
        k_i = steinmetz_k_to_igse_ki(SYN_K, 2.0, beta)

        b_base, t_base = _symmetric_triangle(f, b_m)
        pv_base = igse_volumetric_loss(b_base, t_base, k_i, 2.0, beta)

        # Splitting a linear ramp at its midpoint must not change the integral.
        b_split = [-b_m, 0.0, b_m, -b_m]
        t_split = [0.0, 0.25 * period, 0.5 * period, period]
        self.assertAlmostEqual(
            igse_volumetric_loss(b_split, t_split, k_i, 2.0, beta), pv_base, places=12
        )

        # Two hold intervals at +/-Bm: ramp slope doubles (8*f*Bm) but each ramp
        # lasts only T/4, so for alpha=2 the average loss is 2^(alpha-1)=2x base.
        b_hold = [-b_m, b_m, b_m, -b_m, -b_m]
        t_hold = [0.0, 0.25 * period, 0.5 * period, 0.75 * period, period]
        pv_hold = igse_volumetric_loss(b_hold, t_hold, k_i, 2.0, beta)
        self.assertAlmostEqual(pv_hold / pv_base, 2.0, places=12)

    def test_igse_core_loss_wrapper(self):
        f = SYN_F_HZ
        b_m = SYN_B_PK_T
        beta = SYN_BETA
        b, t = _symmetric_triangle(f, b_m)
        k_i = steinmetz_k_to_igse_ki(SYN_K, 2.0, beta)
        pv = igse_volumetric_loss(b, t, k_i, 2.0, beta)
        loss = igse_core_loss_w(b, t, SYN_K, 2.0, beta, SYN_VE_M3)
        self.assertAlmostEqual(loss, pv * SYN_VE_M3, places=12)

        # Sine through the wrapper matches classical core_loss_w.
        n = 4096
        b_sine, t_sine = _sine_waveform(f, b_m, n)
        loss_sine = igse_core_loss_w(
            b_sine, t_sine, SYN_K, SYN_ALPHA, SYN_BETA, SYN_VE_M3
        )
        loss_classic = core_loss_w(
            f, b_m, SYN_K, SYN_ALPHA, SYN_BETA, SYN_VE_M3
        )
        self.assertLess(abs(loss_sine - loss_classic) / loss_classic, 1e-5)

    def test_zero_swing_returns_zero(self):
        period = 1.0 / SYN_F_HZ
        t = [0.0, 0.5 * period, period]
        for b_const in (0.0, 0.12):
            with self.subTest(b_const=b_const):
                b = [b_const, b_const, b_const]
                self.assertEqual(
                    igse_volumetric_loss(
                        b, t, steinmetz_k_to_igse_ki(SYN_K, SYN_ALPHA, SYN_BETA),
                        SYN_ALPHA, SYN_BETA
                    ),
                    0.0,
                )
                self.assertEqual(
                    igse_core_loss_w(b, t, SYN_K, SYN_ALPHA, SYN_BETA, SYN_VE_M3),
                    0.0,
                )

    def test_validation_rejects_bad_inputs_and_unclosed_waveforms(self):
        f = SYN_F_HZ
        b_m = SYN_B_PK_T
        period = 1.0 / f
        b, t = _symmetric_triangle(f, b_m)
        k_i = steinmetz_k_to_igse_ki(SYN_K, 2.0, SYN_BETA)

        for bad_k in (0.0, -1.0, float("nan"), float("inf")):
            with self.subTest(bad_k=bad_k):
                with self.assertRaises(ValueError):
                    steinmetz_k_to_igse_ki(bad_k, 2.0, 2.5)
        for args in [
            (SYN_K, 0.0, 2.5),
            (SYN_K, -1.0, 2.5),
            (SYN_K, float("nan"), 2.5),
            (SYN_K, 2.0, 0.0),
            (SYN_K, 2.0, float("nan")),
            (SYN_K, 2.0, 1.5),  # beta < alpha unsupported for iGSE
        ]:
            with self.subTest(args=args):
                with self.assertRaises(ValueError):
                    steinmetz_k_to_igse_ki(*args)

        for bad_ki in (0.0, -1.0, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                igse_volumetric_loss(b, t, bad_ki, 2.0, SYN_BETA)
        with self.assertRaises(ValueError):
            igse_volumetric_loss(b, t, k_i, 2.0, 1.0)  # beta < alpha
        with self.assertRaises(ValueError):
            igse_volumetric_loss(b, t, k_i, float("nan"), SYN_BETA)

        # Length mismatch / too few samples / non-sequences.
        with self.assertRaises(ValueError):
            igse_volumetric_loss(b, t[:-1], k_i, 2.0, SYN_BETA)
        with self.assertRaises(ValueError):
            igse_volumetric_loss([0.0, 0.0], [0.0, period], k_i, 2.0, SYN_BETA)
        with self.assertRaises(ValueError):
            igse_volumetric_loss(1.0, 2.0, k_i, 2.0, SYN_BETA)

        # Non-periodic closure (last sample does not return to the first).
        with self.assertRaises(ValueError):
            igse_volumetric_loss([-b_m, b_m, -0.9 * b_m], t, k_i, 2.0, SYN_BETA)
        # Time must be strictly increasing.
        for bad_t in (
            [0.0, 0.5 * period, 0.5 * period],
            [0.0, period, 0.5 * period],
        ):
            with self.assertRaises(ValueError):
                igse_volumetric_loss(b, bad_t, k_i, 2.0, SYN_BETA)
        # Non-finite waveform samples.
        with self.assertRaises(ValueError):
            igse_volumetric_loss([-b_m, float("nan"), -b_m], t, k_i, 2.0, SYN_BETA)
        with self.assertRaises(ValueError):
            igse_volumetric_loss(b, [0.0, float("inf"), period], k_i, 2.0, SYN_BETA)

        # Wrapper validates effective volume and k even for a flat waveform.
        for bad_ve in (0.0, -1.0, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                igse_core_loss_w(b, t, SYN_K, 2.0, SYN_BETA, bad_ve)
        flat = [0.05, 0.05, 0.05]
        with self.assertRaises(ValueError):
            igse_core_loss_w(flat, t, 0.0, 2.0, SYN_BETA, SYN_VE_M3)
        with self.assertRaises(ValueError):
            igse_core_loss_w(flat, t, SYN_K, 2.0, SYN_BETA, 0.0)


class TestFitSteinmetz(unittest.TestCase):
    @staticmethod
    def _synthetic_grid():
        f_values = [20e3, 50e3, 100e3, 200e3, 400e3]
        b_values = [0.02, 0.05, 0.1, 0.2, 0.3]
        return f_values, b_values

    def test_recovers_synthetic_coefficients_exactly(self):
        k_true, alpha_true, beta_true = 4.2, 1.55, 2.65  # synthetic values
        f_values, b_values = self._synthetic_grid()
        f_flat, b_flat, pv_flat = [], [], []
        for f in f_values:
            for b in b_values:
                f_flat.append(f)
                b_flat.append(b)
                pv_flat.append(volumetric_loss_steinmetz(f, b, k_true, alpha_true, beta_true))

        result = fit_steinmetz(f_flat, b_flat, pv_flat)
        self.assertLess(abs(result["k"] - k_true) / k_true, 1e-10)
        self.assertLess(abs(result["alpha"] - alpha_true), 1e-10)
        self.assertLess(abs(result["beta"] - beta_true), 1e-10)
        self.assertGreater(result["r_squared"], 1.0 - 1e-12)
        self.assertEqual(result["n_samples"], len(f_flat))
        self.assertEqual(len(result["residuals_log"]), len(f_flat))
        self.assertEqual(len(result["relative_residuals"]), len(f_flat))
        self.assertLess(max(abs(v) for v in result["residuals_log"]), 1e-9)
        self.assertLess(result["rmse_log"], 1e-9)
        self.assertLess(result["max_abs_relative_error"], 1e-9)
        self.assertIn("note", result)
        self.assertIn("measured material data", result["note"])
        self.assertIn("Hz", result["units"])

    def test_recovers_coefficients_from_synthetic_noisy_data(self):
        k_true, alpha_true, beta_true = 4.2, 1.55, 2.65  # synthetic values
        f_values, b_values = self._synthetic_grid()
        f_flat, b_flat, pv_flat = [], [], []
        idx = 0
        for f in f_values:
            for b in b_values:
                pv = volumetric_loss_steinmetz(f, b, k_true, alpha_true, beta_true)
                # Deterministic synthetic 1% multiplicative noise, not measurement data.
                noise = 1.0 + 0.01 * math.sin(0.9 * idx + 0.3)
                f_flat.append(f)
                b_flat.append(b)
                pv_flat.append(pv * noise)
                idx += 1

        result = fit_steinmetz(f_flat, b_flat, pv_flat)
        self.assertLess(abs(result["k"] - k_true) / k_true, 0.01)
        self.assertLess(abs(result["alpha"] - alpha_true), 0.005)
        self.assertLess(abs(result["beta"] - beta_true), 0.005)
        self.assertGreater(result["r_squared"], 0.999)
        self.assertLess(result["r_squared"], 1.0)
        self.assertEqual(result["n_samples"], len(f_flat))
        self.assertLess(result["max_abs_relative_error"], 0.02)
        self.assertAlmostEqual(sum(result["residuals_log"]), 0.0, places=10)

    def test_validation_rejects_bad_inputs(self):
        f = [20e3, 50e3, 100e3, 200e3]
        b = [0.05, 0.1, 0.1, 0.2]
        pv = [1.0, 2.0, 3.0, 4.0]

        # Too few samples.
        for n in (0, 1, 2):
            with self.subTest(n=n):
                with self.assertRaises(ValueError):
                    fit_steinmetz(f[:n], b[:n], pv[:n])
        # Length mismatch.
        with self.assertRaises(ValueError):
            fit_steinmetz(f, b[:-1], pv)
        with self.assertRaises(ValueError):
            fit_steinmetz(f, b, pv[:-1])

        # Non-positive / non-finite / non-numeric values in every input array.
        for name, values in (("f_hz", f), ("b_pk_t", b), ("pv_w_m3", pv)):
            for bad in (0.0, -1.0, float("nan"), float("inf"), "1.0"):
                with self.subTest(name=name, bad=bad):
                    args = {"f_hz": list(f), "b_pk_t": list(b), "pv_w_m3": list(pv)}
                    args[name][1] = bad
                    with self.assertRaises(ValueError):
                        fit_steinmetz(**args)
        with self.assertRaises(ValueError):
            fit_steinmetz(123.0, b, pv)

        # Collinear design in log space: B proportional to f -> not identifiable.
        with self.assertRaises(ValueError):
            fit_steinmetz(f, [v / 1e6 for v in f], pv)
        # No variation in one regressor.
        with self.assertRaises(ValueError):
            fit_steinmetz([100e3] * 4, b, pv)
        with self.assertRaises(ValueError):
            fit_steinmetz(f, [0.1] * 4, pv)

    def test_fit_is_invariant_to_row_order(self):
        k_true, alpha_true, beta_true = 3.1, 1.4, 2.3  # synthetic values
        f_values, b_values = self._synthetic_grid()
        rows = [
            (fv, bv, volumetric_loss_steinmetz(fv, bv, k_true, alpha_true, beta_true))
            for fv in f_values
            for bv in b_values
        ]
        forwards = fit_steinmetz(
            [r[0] for r in rows], [r[1] for r in rows], [r[2] for r in rows]
        )
        reversed_rows = list(reversed(rows))
        backwards = fit_steinmetz(
            [r[0] for r in reversed_rows],
            [r[1] for r in reversed_rows],
            [r[2] for r in reversed_rows],
        )
        self.assertAlmostEqual(forwards["k"], backwards["k"], places=9)
        self.assertAlmostEqual(forwards["alpha"], backwards["alpha"], places=10)
        self.assertAlmostEqual(forwards["beta"], backwards["beta"], places=10)


if __name__ == "__main__":
    unittest.main()
