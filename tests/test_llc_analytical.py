"""Tests for the L0 ideal LLC FHA analytical module (V0.1.6).

All checks are offline and deterministic.  The artifact tests only read
``artifacts/analytical/llc_fha_examples_v016.json/.md`` and the static
``artifacts/plecs_llc16k_structure.json``; they never write main data and never
call PLECS or any solver.  Passing tests prove the software formulas and artifact
consistency only -- not hardware accuracy, PLECS waveforms or a design release.
"""

from __future__ import annotations

import dataclasses
import json
import math
import unittest
from pathlib import Path
from typing import Any

import planarmag.analytical as analytical_pkg
from planarmag.analytical.llc import (
    BRIDGE_DC_GAIN_FACTOR,
    LLC_FHA_LIMITATIONS,
    RECTIFIER_AC_LOAD_FACTOR,
    LlcFhaResult,
    llc_fha_ac_load_resistance_ohm,
    llc_fha_gain_complex,
    llc_fha_input_fundamental_peak_v,
    llc_fha_point,
    llc_fha_point_dict,
    llc_fha_sweep,
    llc_fha_tank_parameters,
)

ROOT = Path(__file__).resolve().parents[1]
ARTIFACT_JSON = ROOT / "artifacts" / "analytical" / "llc_fha_examples_v016.json"
ARTIFACT_MD = ROOT / "artifacts" / "analytical" / "llc_fha_examples_v016.md"
STRUCTURE_JSON = ROOT / "artifacts" / "plecs_llc16k_structure.json"
MAX_ARTIFACT_BYTES = 100 * 1024

# Illustrative synthetic full-bridge set (not LLC16K, not a real design).
SYN: dict[str, Any] = {
    "lr_h": 100e-6,
    "lm_h": 500e-6,
    "cr_f": 100e-9,
    "turns_ratio": 4.0,
    "vin_v": 400.0,
    "r_load_ohm": 12.5,
}
INPUT_KEYS = (
    "lr_h",
    "lm_h",
    "cr_f",
    "turns_ratio",
    "vin_v",
    "r_load_ohm",
    "fsw_hz",
    "bridge_topology",
    "rectifier_topology",
)
REQUIRED_OUTPUT_KEYS = (
    "lr_h",
    "lm_h",
    "cr_f",
    "turns_ratio",
    "vin_v",
    "r_load_ohm",
    "fsw_hz",
    "bridge_topology",
    "rectifier_topology",
    "fr_hz",
    "fp_hz",
    "fn",
    "k_ratio",
    "zr_ohm",
    "r_ac_ohm",
    "q_factor",
    "omega_rad_s",
    "input_fundamental_voltage_peak_v",
    "input_fundamental_voltage_rms_v",
    "gain_real",
    "gain_imag",
    "gain_magnitude",
    "gain_phase_rad",
    "gain_phase_deg",
    "gain_db",
    "normalized_dc_gain",
    "dc_voltage_gain",
    "output_voltage_v",
    "tank_voltage_peak_v",
    "input_impedance_real_ohm",
    "input_impedance_imag_ohm",
    "input_impedance_magnitude_ohm",
    "input_impedance_phase_rad",
    "input_impedance_phase_deg",
    "operating_region",
    "zvs_phase_criterion_satisfied",
    "resonant_current_rms_a",
    "magnetizing_current_rms_a",
    "ac_load_branch_current_rms_a",
    "secondary_current_rms_a",
    "secondary_winding_current_rms_a",
    "output_current_a",
    "output_power_w",
    "ac_load_power_w",
)


def _rel(observed: float, expected: float) -> float:
    return abs(observed - expected) / max(abs(observed), abs(expected), 1e-300)


def _reject_constant(token: str) -> None:
    raise ValueError(f"non-finite JSON constant {token!r} is not allowed")


def _load_strict_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"), parse_constant=_reject_constant)


def _iter_numbers(value: Any):
    if isinstance(value, bool):
        return
    if isinstance(value, (int, float)):
        yield float(value)
    elif isinstance(value, dict):
        for item in value.values():
            yield from _iter_numbers(item)
    elif isinstance(value, list):
        for item in value:
            yield from _iter_numbers(item)


def _independent_h(lr: float, lm: float, cr: float, r_ac: float, fsw: float) -> complex:
    """Independent admittance-form impedance division (not the module implementation)."""
    omega = 2.0 * math.pi * fsw
    y_m = complex(0.0, -1.0 / (omega * lm))
    y_p = y_m + 1.0 / r_ac
    z_p = 1.0 / y_p
    z_series = complex(0.0, omega * lr) + 1.0 / complex(0.0, omega * cr)
    return z_p / (z_series + z_p)


class TestLlcFhaTankAndEquivalents(unittest.TestCase):
    def test_tank_parameters_hand_calculation(self) -> None:
        tp = llc_fha_tank_parameters(100e-6, 500e-6, 100e-9)
        fr = 1.0 / (2.0 * math.pi * math.sqrt(100e-6 * 100e-9))
        fp = 1.0 / (2.0 * math.pi * math.sqrt((100e-6 + 500e-6) * 100e-9))
        self.assertAlmostEqual(tp.fr_hz, fr, places=9)
        self.assertAlmostEqual(tp.fr_hz, 50329.212104487044, places=9)
        self.assertAlmostEqual(tp.fp_hz, fp, places=9)
        self.assertAlmostEqual(tp.fp_hz, fr / math.sqrt(6.0), places=9)
        self.assertAlmostEqual(tp.fp_hz, 20546.814802049994, places=8)
        self.assertAlmostEqual(tp.k_ratio, 5.0, places=15)
        self.assertAlmostEqual(tp.zr_ohm, math.sqrt(100e-6 / 100e-9), places=12)
        self.assertAlmostEqual(tp.zr_ohm, math.sqrt(1000.0), places=12)
        d = tp.as_dict()
        self.assertEqual(
            set(d),
            {"lr_h", "lm_h", "cr_f", "fr_hz", "fp_hz", "k_ratio", "zr_ohm"},
        )
        json.dumps(d, allow_nan=False)

    def test_ac_load_resistance_hand_calculation(self) -> None:
        expected = 8.0 / (math.pi**2) * 4.0**2 * 12.5
        self.assertAlmostEqual(expected, 1600.0 / (math.pi**2), places=12)
        for rectifier in ("full_bridge", "center_tapped"):
            r_ac = llc_fha_ac_load_resistance_ohm(4.0, 12.5, rectifier)
            self.assertAlmostEqual(r_ac, expected, places=12)
        self.assertEqual(RECTIFIER_AC_LOAD_FACTOR, 8.0 / (math.pi**2))
        # n^2 scaling and linear R_load scaling
        self.assertAlmostEqual(
            llc_fha_ac_load_resistance_ohm(8.0, 12.5) / expected, 4.0, places=12
        )
        self.assertAlmostEqual(
            llc_fha_ac_load_resistance_ohm(4.0, 25.0) / expected, 2.0, places=12
        )
        with self.assertRaises(ValueError):
            llc_fha_ac_load_resistance_ohm(4.0, 12.5, "half_bridge_rectifier")
        with self.assertRaises(ValueError):
            llc_fha_ac_load_resistance_ohm(0.0, 12.5)

    def test_input_fundamental_voltage(self) -> None:
        full = llc_fha_input_fundamental_peak_v(400.0, "full_bridge")
        half = llc_fha_input_fundamental_peak_v(400.0, "half_bridge")
        self.assertAlmostEqual(full, 4.0 * 400.0 / math.pi, places=12)
        self.assertAlmostEqual(half, 2.0 * 400.0 / math.pi, places=12)
        self.assertAlmostEqual(half / full, 0.5, places=15)
        self.assertEqual(BRIDGE_DC_GAIN_FACTOR, {"full_bridge": 1.0, "half_bridge": 0.5})
        p_full = llc_fha_point(**SYN, fsw_hz=50329.212104487044, bridge_topology="full_bridge")
        p_half = llc_fha_point(**SYN, fsw_hz=50329.212104487044, bridge_topology="half_bridge")
        self.assertAlmostEqual(p_full.input_fundamental_voltage_peak_v, full, places=12)
        self.assertAlmostEqual(p_half.input_fundamental_voltage_peak_v, half, places=12)
        self.assertAlmostEqual(
            p_full.input_fundamental_voltage_rms_v, full / math.sqrt(2.0), places=12
        )
        with self.assertRaises(ValueError):
            llc_fha_input_fundamental_peak_v(400.0, "push_pull")


class TestLlcFhaOperatingPoint(unittest.TestCase):
    def setUp(self) -> None:
        self.fr = llc_fha_tank_parameters(SYN["lr_h"], SYN["lm_h"], SYN["cr_f"]).fr_hz
        self.r_ac = llc_fha_ac_load_resistance_ohm(SYN["turns_ratio"], SYN["r_load_ohm"])

    def test_resonance_unity_gain_and_definitions(self) -> None:
        p = llc_fha_point(**SYN, fsw_hz=self.fr)
        self.assertLessEqual(abs(p.gain_magnitude - 1.0), 1e-12)
        self.assertLessEqual(abs(p.gain_real - 1.0), 1e-12)
        self.assertLessEqual(abs(p.gain_imag), 1e-12)
        self.assertLessEqual(abs(p.gain_phase_rad), 1e-9)
        self.assertLessEqual(abs(p.gain_phase_deg), 1e-9)
        self.assertLessEqual(abs(p.gain_db), 1e-9)
        self.assertAlmostEqual(p.normalized_dc_gain, 1.0, places=12)
        self.assertAlmostEqual(p.dc_voltage_gain, 0.25, places=12)
        self.assertAlmostEqual(p.output_voltage_v, 100.0, places=10)
        self.assertAlmostEqual(p.output_current_a, 8.0, places=10)
        self.assertAlmostEqual(p.output_power_w, 800.0, places=9)
        self.assertAlmostEqual(p.ac_load_power_w, 800.0, places=9)
        self.assertAlmostEqual(p.fn, 1.0, places=12)
        self.assertAlmostEqual(p.q_factor, p.zr_ohm / p.r_ac_ohm, places=14)
        self.assertEqual(p.operating_region, "inductive")
        self.assertTrue(p.zvs_phase_criterion_satisfied)
        # At resonance Z_in = Z_p = j*w*Lm || R_ac (positive imaginary part).
        omega_lm = 2.0 * math.pi * self.fr * SYN["lm_h"]
        zp = complex(0.0, omega_lm) * self.r_ac / (complex(0.0, omega_lm) + self.r_ac)
        self.assertLessEqual(_rel(p.input_impedance_real_ohm, zp.real), 1e-10)
        self.assertLessEqual(_rel(p.input_impedance_imag_ohm, zp.imag), 1e-10)
        self.assertGreater(p.input_impedance_imag_ohm, 0.0)
        self.assertGreater(p.input_impedance_phase_deg, 0.0)

    def test_gain_matches_independent_admittance_division(self) -> None:
        for fn in (0.3, 0.5, 0.8, 1.0, 1.3, 2.0):
            fsw = fn * self.fr
            with self.subTest(fn=fn):
                p = llc_fha_point(**SYN, fsw_hz=fsw)
                h = _independent_h(
                    SYN["lr_h"], SYN["lm_h"], SYN["cr_f"], self.r_ac, fsw
                )
                self.assertLessEqual(_rel(p.gain_real, h.real), 1e-10)
                self.assertLessEqual(
                    abs(p.gain_imag - h.imag) / max(abs(h), 1e-300), 1e-10
                )
                self.assertLessEqual(_rel(p.gain_magnitude, abs(h)), 1e-10)
                h_complex = llc_fha_gain_complex(
                    SYN["lr_h"],
                    SYN["lm_h"],
                    SYN["cr_f"],
                    SYN["turns_ratio"],
                    SYN["r_load_ohm"],
                    fsw,
                )
                self.assertLessEqual(_rel(h_complex.real, h.real) if h.real else abs(h_complex.real), 1e-10)
                self.assertLessEqual(abs(h_complex - h) / abs(h), 1e-10)
                # Output voltage and RMS currents from independent closed forms.
                v_in1_pk = 4.0 * SYN["vin_v"] / math.pi
                vo = abs(h) * SYN["vin_v"] / SYN["turns_ratio"]
                v_p_pk = abs(h) * v_in1_pk
                i_ac_rms = v_p_pk / (self.r_ac * math.sqrt(2.0))
                i_m_rms = v_p_pk / (2.0 * math.pi * fsw * SYN["lm_h"] * math.sqrt(2.0))
                i_r_rms = math.hypot(i_m_rms, i_ac_rms)
                self.assertLessEqual(_rel(p.output_voltage_v, vo), 1e-10)
                self.assertLessEqual(_rel(p.ac_load_branch_current_rms_a, i_ac_rms), 1e-10)
                self.assertLessEqual(_rel(p.magnetizing_current_rms_a, i_m_rms), 1e-10)
                self.assertLessEqual(_rel(p.resonant_current_rms_a, i_r_rms), 1e-10)
                self.assertLessEqual(
                    _rel(p.secondary_current_rms_a, SYN["turns_ratio"] * i_ac_rms), 1e-10
                )
                self.assertLessEqual(_rel(p.secondary_winding_current_rms_a, SYN["turns_ratio"] * i_ac_rms), 1e-10)
                self.assertLessEqual(_rel(p.output_current_a, vo / SYN["r_load_ohm"]), 1e-10)
                self.assertLessEqual(_rel(p.output_power_w, vo * vo / SYN["r_load_ohm"]), 1e-10)
                self.assertLessEqual(_rel(p.ac_load_power_w, p.output_power_w), 1e-9)
                self.assertLessEqual(
                    _rel(p.tank_voltage_peak_v, abs(h) * v_in1_pk), 1e-10
                )
                # Complex KCL: I_r = I_m + I_ac.
                v_p = h * v_in1_pk
                z_series = complex(0.0, 2.0 * math.pi * fsw * SYN["lr_h"]) + 1.0 / complex(
                    0.0, 2.0 * math.pi * fsw * SYN["cr_f"]
                )
                z_p = (
                    complex(0.0, 2.0 * math.pi * fsw * SYN["lm_h"])
                    * self.r_ac
                    / (complex(0.0, 2.0 * math.pi * fsw * SYN["lm_h"]) + self.r_ac)
                )
                i_r = complex(v_in1_pk, 0.0) / (z_series + z_p)
                i_m = v_p / complex(0.0, 2.0 * math.pi * fsw * SYN["lm_h"])
                i_ac = v_p / self.r_ac
                self.assertLessEqual(abs(i_r - (i_m + i_ac)) / abs(i_r), 1e-12)
                self.assertAlmostEqual(p.resonant_current_rms_a, abs(i_r) / math.sqrt(2.0), places=10)

    def test_power_balance_and_current_quadrature(self) -> None:
        for fn in (0.3, 0.45, 0.8, 1.0, 1.4, 2.5):
            p = llc_fha_point(**SYN, fsw_hz=fn * self.fr)
            with self.subTest(fn=fn):
                self.assertLessEqual(_rel(p.output_power_w, p.ac_load_power_w), 1e-9)
                i_r_sq = p.resonant_current_rms_a**2
                i_sum_sq = p.magnetizing_current_rms_a**2 + p.ac_load_branch_current_rms_a**2
                self.assertLessEqual(abs(i_r_sq - i_sum_sq) / i_r_sq, 1e-9)
                self.assertGreaterEqual(p.resonant_current_rms_a, p.ac_load_branch_current_rms_a)
                self.assertGreaterEqual(p.resonant_current_rms_a, p.magnetizing_current_rms_a)
                self.assertLessEqual(
                    _rel(p.input_fundamental_voltage_rms_v, p.input_fundamental_voltage_peak_v / math.sqrt(2.0)),
                    1e-12,
                )
                self.assertLessEqual(
                    _rel(p.input_impedance_magnitude_ohm, math.hypot(p.input_impedance_real_ohm, p.input_impedance_imag_ohm)),
                    1e-12,
                )
                self.assertAlmostEqual(
                    p.input_impedance_phase_rad,
                    math.atan2(p.input_impedance_imag_ohm, p.input_impedance_real_ohm),
                    places=12,
                )
                self.assertAlmostEqual(
                    p.input_impedance_phase_deg, math.degrees(p.input_impedance_phase_rad), places=10
                )

    def test_gain_frequency_trend_and_peak(self) -> None:
        boost = llc_fha_point(**SYN, fsw_hz=0.8 * self.fr)
        buck = llc_fha_point(**SYN, fsw_hz=1.3 * self.fr)
        higher = llc_fha_point(**SYN, fsw_hz=2.0 * self.fr)
        lower = llc_fha_point(**SYN, fsw_hz=0.3 * self.fr)
        self.assertAlmostEqual(boost.gain_magnitude, 1.12129, places=4)
        self.assertAlmostEqual(buck.gain_magnitude, 0.92030, places=4)
        self.assertGreater(boost.gain_magnitude, 1.0)
        self.assertGreater(1.0, buck.gain_magnitude)
        self.assertGreater(buck.gain_magnitude, higher.gain_magnitude)
        self.assertLess(lower.gain_magnitude, 1.0)
        self.assertLess(boost.gain_phase_deg, 10.0)
        self.assertGreater(boost.gain_phase_deg, 0.0)
        self.assertLess(buck.gain_phase_deg, 0.0)
        # Increasing gain above the resonance frequency for a fixed load.
        freqs_above = [1.0 * self.fr, 1.2 * self.fr, 1.5 * self.fr, 2.0 * self.fr, 3.0 * self.fr]
        gains_above = [llc_fha_point(**SYN, fsw_hz=f).gain_magnitude for f in freqs_above]
        for left, right in zip(gains_above, gains_above[1:]):
            self.assertGreater(left, right)
        # Discrete peak search between fp/fr = 0.408 and 0.7.
        fp_ratio = 1.0 / math.sqrt(1.0 + 5.0)
        grid = [fp_ratio + 0.002 * i for i in range(0, 140)]
        peak_fn, peak_gain = max(
            ((fn, llc_fha_point(**SYN, fsw_hz=fn * self.fr).gain_magnitude) for fn in grid),
            key=lambda item: item[1],
        )
        self.assertGreater(peak_gain, 2.4)
        self.assertGreater(peak_fn, fp_ratio)
        self.assertLess(peak_fn, 0.7)
        self.assertLess(peak_fn, 1.0)

    def test_half_bridge_scales_voltages_currents_by_half(self) -> None:
        full = llc_fha_point(**SYN, fsw_hz=0.8 * self.fr, bridge_topology="full_bridge")
        half = llc_fha_point(**SYN, fsw_hz=0.8 * self.fr, bridge_topology="half_bridge")
        for key in (
            "gain_magnitude",
            "gain_phase_deg",
            "fr_hz",
            "fn",
            "k_ratio",
            "zr_ohm",
            "r_ac_ohm",
            "q_factor",
            "input_impedance_real_ohm",
            "input_impedance_imag_ohm",
            "input_impedance_phase_deg",
        ):
            self.assertAlmostEqual(getattr(half, key), getattr(full, key), places=11, msg=key)
        # tank_voltage_peak_v scales with the input fundamental (half bridge -> half).
        self.assertAlmostEqual(half.tank_voltage_peak_v / full.tank_voltage_peak_v, 0.5, places=12)
        self.assertAlmostEqual(
            half.input_fundamental_voltage_peak_v / full.input_fundamental_voltage_peak_v, 0.5, places=12
        )
        self.assertAlmostEqual(half.normalized_dc_gain / full.normalized_dc_gain, 0.5, places=12)
        self.assertAlmostEqual(half.dc_voltage_gain / full.dc_voltage_gain, 0.5, places=12)
        for key in (
            "output_voltage_v",
            "resonant_current_rms_a",
            "magnetizing_current_rms_a",
            "ac_load_branch_current_rms_a",
            "secondary_current_rms_a",
            "secondary_winding_current_rms_a",
            "output_current_a",
        ):
            self.assertAlmostEqual(getattr(half, key) / getattr(full, key), 0.5, places=11, msg=key)
        self.assertAlmostEqual(half.output_power_w / full.output_power_w, 0.25, places=11)
        self.assertAlmostEqual(half.ac_load_power_w / full.ac_load_power_w, 0.25, places=11)

    def test_rectifier_topologies_share_gain_but_differ_in_winding_rms(self) -> None:
        fb = llc_fha_point(
            **SYN, fsw_hz=0.8 * self.fr, rectifier_topology="full_bridge"
        )
        ct = llc_fha_point(
            **SYN, fsw_hz=0.8 * self.fr, rectifier_topology="center_tapped"
        )
        for key in (
            "r_ac_ohm",
            "q_factor",
            "gain_magnitude",
            "output_voltage_v",
            "output_current_a",
            "output_power_w",
            "resonant_current_rms_a",
            "magnetizing_current_rms_a",
            "ac_load_branch_current_rms_a",
            "secondary_current_rms_a",
        ):
            self.assertAlmostEqual(getattr(ct, key), getattr(fb, key), places=12, msg=key)
        self.assertAlmostEqual(fb.secondary_winding_current_rms_a, fb.secondary_current_rms_a, places=12)
        self.assertAlmostEqual(
            ct.secondary_winding_current_rms_a / ct.secondary_current_rms_a,
            1.0 / math.sqrt(2.0),
            places=12,
        )

    def test_operating_region_and_zvs_phase_criterion(self) -> None:
        cap = llc_fha_point(**SYN, fsw_hz=0.3 * self.fr)
        ind = llc_fha_point(**SYN, fsw_hz=0.8 * self.fr)
        res = llc_fha_point(**SYN, fsw_hz=self.fr)
        self.assertEqual(cap.operating_region, "capacitive")
        self.assertFalse(cap.zvs_phase_criterion_satisfied)
        self.assertLess(cap.input_impedance_imag_ohm, 0.0)
        self.assertLess(cap.input_impedance_phase_deg, 0.0)
        self.assertEqual(ind.operating_region, "inductive")
        self.assertTrue(ind.zvs_phase_criterion_satisfied)
        self.assertGreater(ind.input_impedance_imag_ohm, 0.0)
        self.assertGreater(ind.input_impedance_phase_deg, 0.0)
        # At resonance Z_in = Lm || R_ac is still inductive for a finite load.
        self.assertEqual(res.operating_region, "inductive")
        self.assertTrue(res.zvs_phase_criterion_satisfied)
        self.assertGreater(res.input_impedance_imag_ohm, 0.0)
        # Load-dependent region: R_ac = Zr (Q = 1) at 0.8*fr becomes capacitive.
        zr = llc_fha_tank_parameters(SYN["lr_h"], SYN["lm_h"], SYN["cr_f"]).zr_ohm
        r_load_q1 = zr * math.pi**2 / (8.0 * SYN["turns_ratio"] ** 2)
        heavy = llc_fha_point(**{**SYN, "r_load_ohm": r_load_q1}, fsw_hz=0.8 * self.fr)
        self.assertAlmostEqual(heavy.q_factor, 1.0, places=12)
        self.assertEqual(heavy.operating_region, "capacitive")
        self.assertFalse(heavy.zvs_phase_criterion_satisfied)
        self.assertLess(heavy.input_impedance_imag_ohm, 0.0)
        self.assertLess(heavy.gain_magnitude, ind.gain_magnitude)
        # Q = Zr/R_ac at fixed load is independent of fsw.
        for fn in (0.3, 0.8, 1.0, 2.0):
            q = llc_fha_point(**SYN, fsw_hz=fn * self.fr).q_factor
            self.assertAlmostEqual(q, zr / self.r_ac, places=12)
            p = llc_fha_point(**SYN, fsw_hz=fn * self.fr)
            self.assertEqual(
                p.zvs_phase_criterion_satisfied, p.operating_region == "inductive"
            )
            self.assertIn(p.operating_region, ("inductive", "capacitive", "resistive"))

    def test_resonance_gain_is_one_for_varied_loads_and_ratios(self) -> None:
        for r_load in (2.0, 12.5, 50.0):
            for turns_ratio in (1.0, 4.0, 8.0):
                for bridge, rectifier in (
                    ("full_bridge", "full_bridge"),
                    ("half_bridge", "center_tapped"),
                ):
                    with self.subTest(r_load=r_load, n=turns_ratio, bridge=bridge):
                        p = llc_fha_point(
                            lr_h=SYN["lr_h"],
                            lm_h=SYN["lm_h"],
                            cr_f=SYN["cr_f"],
                            turns_ratio=turns_ratio,
                            vin_v=SYN["vin_v"],
                            r_load_ohm=r_load,
                            fsw_hz=self.fr,
                            bridge_topology=bridge,
                            rectifier_topology=rectifier,
                        )
                        self.assertLessEqual(abs(p.gain_magnitude - 1.0), 1e-12)
                        self.assertLessEqual(abs(p.gain_phase_deg), 1e-9)
                        self.assertAlmostEqual(
                            p.normalized_dc_gain, BRIDGE_DC_GAIN_FACTOR[bridge], places=12
                        )
                        self.assertAlmostEqual(
                            p.output_voltage_v,
                            BRIDGE_DC_GAIN_FACTOR[bridge] * SYN["vin_v"] / turns_ratio,
                            places=9,
                        )


class TestLlcFhaValidationAndTypes(unittest.TestCase):
    def test_rejects_zero_negative_nan_inf_and_wrong_types(self) -> None:
        base = {**SYN, "fsw_hz": 50e3}
        bad_values: tuple[Any, ...] = (
            -1.0,
            0.0,
            float("nan"),
            float("inf"),
            float("-inf"),
            True,
            False,
            "1.0",
            None,
            [1.0],
        )
        for field in ("lr_h", "lm_h", "cr_f", "turns_ratio", "vin_v", "r_load_ohm", "fsw_hz"):
            for bad in bad_values:
                with self.subTest(field=field, bad=bad):
                    kwargs = dict(base)
                    kwargs[field] = bad
                    with self.assertRaises(ValueError):
                        llc_fha_point(**kwargs)

    def test_rejects_invalid_topologies(self) -> None:
        base = {**SYN, "fsw_hz": 50e3}
        for bad_bridge in ("half-bridge", "Full_Bridge", "", None, 1):
            with self.subTest(bad_bridge=bad_bridge):
                with self.assertRaises(ValueError):
                    llc_fha_point(**base, bridge_topology=bad_bridge)
        for bad_rectifier in ("fullbridge", "center-tapped", "", None, 1):
            with self.subTest(bad_rectifier=bad_rectifier):
                with self.assertRaises(ValueError):
                    llc_fha_point(**base, rectifier_topology=bad_rectifier)

    def test_helper_and_sweep_validation(self) -> None:
        with self.assertRaises(ValueError):
            llc_fha_tank_parameters(0.0, 500e-6, 100e-9)
        with self.assertRaises(ValueError):
            llc_fha_tank_parameters(100e-6, -1e-6, 100e-9)
        with self.assertRaises(ValueError):
            llc_fha_tank_parameters(100e-6, 500e-6, float("nan"))
        with self.assertRaises(ValueError):
            llc_fha_tank_parameters(True, 500e-6, 100e-9)
        with self.assertRaises(ValueError):
            llc_fha_gain_complex(
                100e-6, 500e-6, 100e-9, 4.0, 12.5, 0.0
            )
        with self.assertRaises(ValueError):
            llc_fha_gain_complex(
                100e-6, 500e-6, 100e-9, 4.0, float("inf"), 50e3
            )
        with self.assertRaises(ValueError):
            llc_fha_sweep(**SYN, fsw_hz_values=[])
        with self.assertRaises(ValueError):
            llc_fha_sweep(**SYN, fsw_hz_values=123.0)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            llc_fha_sweep(**SYN, fsw_hz_values=[50e3, 0.0, 60e3])

    def test_dataclass_and_dict_output(self) -> None:
        p = llc_fha_point(**SYN, fsw_hz=0.8 * 50329.212104487044)
        self.assertIsInstance(p, LlcFhaResult)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            p.fsw_hz = 1.0  # type: ignore[misc]
        d = p.as_dict()
        self.assertEqual(set(d), set(REQUIRED_OUTPUT_KEYS))
        for key in REQUIRED_OUTPUT_KEYS:
            self.assertTrue(hasattr(p, key), key)
        for key, value in d.items():
            if isinstance(value, bool):
                self.assertIsInstance(value, bool, key)
            elif isinstance(value, (int, float)):
                self.assertTrue(math.isfinite(float(value)), key)
        self.assertEqual(d["bridge_topology"], "full_bridge")
        self.assertEqual(d["rectifier_topology"], "full_bridge")
        self.assertEqual(d["operating_region"], "inductive")
        self.assertEqual(d["zvs_phase_criterion_satisfied"], True)
        self.assertIsInstance(d["zvs_phase_criterion_satisfied"], bool)
        text = json.dumps(d, allow_nan=False)
        self.assertEqual(json.loads(text), d)
        d["turns_ratio"] = -999.0
        self.assertEqual(p.turns_ratio, 4.0)
        self.assertEqual(
            llc_fha_point_dict(**SYN, fsw_hz=0.8 * 50329.212104487044),
            p.as_dict(),
        )

    def test_sweep_matches_point_calls_in_order(self) -> None:
        freqs = [30e3, 40e3, 50e3, 75e3]
        results = llc_fha_sweep(**SYN, fsw_hz_values=freqs)
        self.assertEqual([r.fsw_hz for r in results], freqs)
        for r, f in zip(results, freqs):
            self.assertEqual(r, llc_fha_point(**SYN, fsw_hz=f))

    def test_package_exports_and_existing_exports_remain(self) -> None:
        for name in (
            "llc_fha_point",
            "llc_fha_point_dict",
            "llc_fha_sweep",
            "llc_fha_gain_complex",
            "llc_fha_tank_parameters",
            "llc_fha_ac_load_resistance_ohm",
            "llc_fha_input_fundamental_peak_v",
            "LlcFhaResult",
            "LlcTankParameters",
            "LLC_FHA_LIMITATIONS",
        ):
            self.assertTrue(hasattr(analytical_pkg, name), name)
        self.assertIs(analytical_pkg.llc_fha_point, llc_fha_point)
        # Existing analytical exports must still be present.
        for name in (
            "copper_resistivity",
            "turns_ratio",
            "llc_resonant_frequency_hz",
            "steinmetz_loss_density",
        ):
            self.assertTrue(hasattr(analytical_pkg, name), name)
        self.assertEqual(len(LLC_FHA_LIMITATIONS), 5)


class TestLlcFhaArtifact(unittest.TestCase):
    payload: dict[str, Any]
    examples: list[dict[str, Any]]
    sweep: dict[str, Any]

    @classmethod
    def setUpClass(cls) -> None:
        if not ARTIFACT_JSON.is_file():
            raise AssertionError(f"artifact missing: {ARTIFACT_JSON}")
        if not ARTIFACT_MD.is_file():
            raise AssertionError(f"markdown artifact missing: {ARTIFACT_MD}")
        payload = _load_strict_json(ARTIFACT_JSON)
        if not isinstance(payload, dict):
            raise AssertionError("artifact must be a JSON object")
        cls.payload = payload
        cls.examples = payload["examples"]
        cls.sweep = payload["sweeps"][0]

    def test_top_level_structure_size_and_limitations(self) -> None:
        self.assertLess(ARTIFACT_JSON.stat().st_size, MAX_ARTIFACT_BYTES)
        self.assertLess(ARTIFACT_MD.stat().st_size, MAX_ARTIFACT_BYTES)
        for key in (
            "schema_version",
            "artifact",
            "module",
            "model_level",
            "generated_on",
            "disclaimer",
            "formulas",
            "units",
            "assumptions",
            "structure_parameter_relation",
            "parameter_sets",
            "examples",
            "sweeps",
            "summary",
            "limitations",
        ):
            self.assertIn(key, self.payload)
        self.assertEqual(self.payload["schema_version"], "llc_fha_examples_v016")
        self.assertEqual(self.payload["artifact"], "artifacts/analytical/llc_fha_examples_v016.json")
        self.assertEqual(self.payload["module"], "planarmag.analytical.llc")
        self.assertEqual(self.payload["model_level"], "L0_IDEAL_FHA_ANALYTICAL")
        disclaimer = self.payload["disclaimer"]
        self.assertIn("NOT_RELEASED", disclaimer)
        self.assertIn("NOT a PLECS", disclaimer)
        self.assertIn("FHA", disclaimer)
        self.assertIn("simulation_executed=false", disclaimer)
        for number in _iter_numbers(self.payload):
            self.assertTrue(math.isfinite(number), f"non-finite number in artifact: {number!r}")
        for key in (
            "fr_hz",
            "fp_hz",
            "k_ratio",
            "zr_ohm",
            "r_ac_ohm",
            "q_factor",
            "fn",
            "gain_complex",
            "normalized_dc_gain",
            "output_voltage_v",
            "operating_region",
        ):
            self.assertIn(key, self.payload["formulas"])
            self.assertTrue(self.payload["formulas"][key].strip())
        for key in ("lr_h", "lm_h", "cr_f", "turns_ratio", "vin_v", "r_load_ohm", "fsw_hz", "output_power_w"):
            self.assertIn(key, self.payload["units"])
            self.assertTrue(self.payload["units"][key].strip())
        limitations = self.payload["limitations"]
        self.assertIsInstance(limitations, list)
        self.assertGreaterEqual(len(limitations), len(LLC_FHA_LIMITATIONS) + 1)
        for item in LLC_FHA_LIMITATIONS:
            self.assertIn(item, limitations)
        joined = " ".join(limitations).lower()
        for phrase in (
            "harmonic",
            "dead time",
            "parasitic capacitance",
            "synchronous rectifier",
            "saturation",
            "thermal",
            "mode switching",
            "plecs",
            "experimental",
            "not_released",
            "simulation_executed=false",
        ):
            self.assertIn(phrase, joined, phrase)

    def test_structure_parameter_relation_flags_and_parameter_sets(self) -> None:
        rel = self.payload["structure_parameter_relation"]
        self.assertEqual(rel["source_artifact"], "artifacts/plecs_llc16k_structure.json")
        self.assertEqual(rel["source_schema_version"], "plecs_llc16k_structure_v013")
        self.assertTrue(rel["source_read_only"])
        self.assertFalse(rel["source_executed"])
        self.assertFalse(rel["source_simulation_executed"])
        self.assertFalse(rel["source_model_modified"])
        self.assertIsInstance(rel["caveats"], list)
        self.assertTrue(any("simulation_executed=false" in c for c in rel["caveats"]))
        ps = self.payload["parameter_sets"]
        self.assertEqual(
            set(ps),
            {
                "illustrative_synthetic_full_bridge",
                "illustrative_llc16k_static_structure_half_bridge_center_tapped",
            },
        )
        syn = ps["illustrative_synthetic_full_bridge"]
        struct = ps["illustrative_llc16k_static_structure_half_bridge_center_tapped"]
        self.assertEqual(syn["provenance"], "illustrative_synthetic_not_from_llc16k")
        self.assertEqual(
            struct["provenance"],
            "illustrative_from_llc16k_static_text_structure_not_simulation",
        )
        self.assertIn("not a real converter design", syn["description"])
        self.assertIn("NOT a PLECS simulation result", struct["description"])
        self.assertEqual(struct["inputs"]["bridge_topology"], "half_bridge")
        self.assertEqual(struct["inputs"]["rectifier_topology"], "center_tapped")
        self.assertEqual(self.payload["summary"]["structure_derived_examples_are_simulation_results"], False)

    def test_examples_structure_provenance_and_coverage(self) -> None:
        ex = self.examples
        self.assertGreaterEqual(len(ex), 10)
        ids = [e["example_id"] for e in ex]
        self.assertEqual(len(ids), len(set(ids)))
        statuses = [e["status"] for e in ex]
        self.assertIn("computed", statuses)
        self.assertIn("rejected", statuses)
        for e in ex:
            for key in (
                "example_id",
                "category",
                "status",
                "parameter_set",
                "purpose",
                "inputs",
                "outputs",
                "checks",
                "warnings",
            ):
                self.assertIn(key, e, f"{e.get('example_id')} missing {key}")
            self.assertEqual(set(e["inputs"]), set(INPUT_KEYS))
            self.assertIsInstance(e["warnings"], list)
            self.assertTrue(e["warnings"], e["example_id"])
            for w in e["warnings"]:
                self.assertIsInstance(w, str)
                self.assertTrue(w.strip())
            self.assertIn(e["parameter_set"], self.payload["parameter_sets"])
            self.assertTrue(all(isinstance(v, bool) for v in e["checks"].values() if isinstance(v, bool)))
            failed = [k for k, v in e["checks"].items() if isinstance(v, bool) and not v]
            self.assertEqual(failed, [], f"{e['example_id']} failed checks: {failed}")
            if e["status"] == "computed":
                self.assertIsInstance(e["outputs"], dict)
                self.assertEqual(set(e["outputs"]), set(REQUIRED_OUTPUT_KEYS))
                self.assertTrue(any("FHA" in w or "fha" in w for w in e["warnings"]))
                if e["parameter_set"].startswith("illustrative_llc16k"):
                    self.assertTrue(
                        any("NOT PLECS simulation results" in w for w in e["warnings"]),
                        e["example_id"],
                    )
            else:
                self.assertEqual(e["status"], "rejected")
                self.assertIsNone(e["outputs"])
                self.assertEqual(e["error_type"], "ValueError")
                self.assertIsInstance(e["error_message"], str)
                self.assertIn("lr_h", e["error_message"])
        # Required illustrative case coverage.
        by_id = {e["example_id"]: e for e in ex}
        res = by_id["illus_fb_resonance_gain_unity"]["outputs"]
        self.assertLessEqual(abs(res["gain_magnitude"] - 1.0), 1e-12)
        self.assertLessEqual(abs(res["gain_phase_deg"]), 1e-9)
        self.assertAlmostEqual(res["normalized_dc_gain"], 1.0, places=12)
        self.assertAlmostEqual(res["output_voltage_v"], 100.0, places=9)
        self.assertEqual(res["operating_region"], "inductive")
        boost = by_id["illus_fb_below_resonance_inductive_boost"]["outputs"]
        buck = by_id["illus_fb_above_resonance_inductive_buck"]["outputs"]
        cap = by_id["illus_fb_low_frequency_capacitive"]["outputs"]
        self.assertGreater(boost["gain_magnitude"], 1.0)
        self.assertLess(buck["gain_magnitude"], 1.0)
        self.assertGreater(boost["gain_magnitude"], buck["gain_magnitude"])
        self.assertEqual(cap["operating_region"], "capacitive")
        self.assertFalse(cap["zvs_phase_criterion_satisfied"])
        # Structure-derived illustrative examples exist at the documented frequencies.
        struct_examples = [
            e for e in ex
            if e["status"] == "computed"
            and e["parameter_set"]
            == "illustrative_llc16k_static_structure_half_bridge_center_tapped"
        ]
        self.assertGreaterEqual(len(struct_examples), 6)
        struct_by_id = {e["example_id"]: e for e in struct_examples}
        self.assertIn("structure_llc16k_illustrative_fseed_125khz", struct_by_id)
        self.assertIn("structure_llc16k_illustrative_at_fr", struct_by_id)
        self.assertIn("structure_llc16k_illustrative_fmin_114679", struct_by_id)
        self.assertIn("structure_llc16k_illustrative_fmax_155000", struct_by_id)
        self.assertEqual(
            struct_by_id["structure_llc16k_illustrative_fseed_125khz"]["inputs"]["fsw_hz"],
            125000.0,
        )
        # f_min < f_seed < fr < f_max for this static parameter set.
        fr = struct_by_id["structure_llc16k_illustrative_at_fr"]["outputs"]["fr_hz"]
        self.assertLess(
            struct_by_id["structure_llc16k_illustrative_fmin_114679"]["inputs"]["fsw_hz"], fr
        )
        self.assertLess(125000.0, fr)
        self.assertLess(
            fr, struct_by_id["structure_llc16k_illustrative_fmax_155000"]["inputs"]["fsw_hz"]
        )
        r_fr = struct_by_id["structure_llc16k_illustrative_at_fr"]["outputs"]
        self.assertLessEqual(abs(r_fr["gain_magnitude"] - 1.0), 1e-12)
        self.assertAlmostEqual(r_fr["normalized_dc_gain"], 0.5, places=12)
        r_seed = struct_by_id["structure_llc16k_illustrative_fseed_125khz"]["outputs"]
        self.assertAlmostEqual(r_seed["fr_hz"], 149292.91117634947, places=6)
        self.assertAlmostEqual(r_seed["q_factor"], 0.55382, places=4)
        self.assertAlmostEqual(r_seed["gain_magnitude"], 1.10872, places=4)
        self.assertAlmostEqual(r_seed["output_voltage_v"], 11.8409, places=3)
        self.assertEqual(r_seed["operating_region"], "inductive")
        r_fmin = struct_by_id["structure_llc16k_illustrative_fmin_114679"]["outputs"]
        r_fmax = struct_by_id["structure_llc16k_illustrative_fmax_155000"]["outputs"]
        self.assertGreater(r_fmin["gain_magnitude"], 1.0)
        self.assertLess(r_fmax["gain_magnitude"], 1.0)
        r_heavy = by_id["structure_llc16k_illustrative_heavy_load_half_capacitive"]["outputs"]
        r_light = by_id["structure_llc16k_illustrative_light_load_4x"]["outputs"]
        self.assertEqual(r_heavy["operating_region"], "capacitive")
        self.assertFalse(r_heavy["zvs_phase_criterion_satisfied"])
        self.assertEqual(r_light["operating_region"], "inductive")
        self.assertLess(r_heavy["gain_magnitude"], r_seed["gain_magnitude"])
        self.assertLess(r_seed["gain_magnitude"], r_light["gain_magnitude"])
        r_vset = by_id["structure_llc16k_illustrative_fsw_for_vset_fha_only"]["outputs"]
        source_vset = self.payload["structure_parameter_relation"]["extracted_resolved_values"]["V_set_v"]
        self.assertLessEqual(abs(r_vset["output_voltage_v"] - source_vset), 1e-9)
        self.assertLess(r_vset["fsw_hz"], fr)
        self.assertEqual(r_vset["operating_region"], "inductive")

    def test_computed_examples_recompute_identically(self) -> None:
        for e in self.examples:
            with self.subTest(example=e["example_id"]):
                if e["status"] == "rejected":
                    with self.assertRaises(ValueError) as ctx:
                        llc_fha_point(**e["inputs"])
                    self.assertEqual(str(ctx.exception), e["error_message"])
                    continue
                fresh = llc_fha_point(**e["inputs"]).as_dict()
                self.assertEqual(set(fresh), set(e["outputs"]))
                for key, recorded in e["outputs"].items():
                    new = fresh[key]
                    if isinstance(recorded, bool):
                        self.assertIs(new, recorded, key)
                    elif isinstance(recorded, str):
                        self.assertEqual(new, recorded, key)
                    else:
                        self.assertLessEqual(
                            _rel(new, recorded), 1e-12, f"{key}: fresh={new!r} recorded={recorded!r}"
                        )
                out = fresh
                k_inv = BRIDGE_DC_GAIN_FACTOR[out["bridge_topology"]]
                self.assertAlmostEqual(out["normalized_dc_gain"], k_inv * out["gain_magnitude"], places=12)
                self.assertAlmostEqual(out["dc_voltage_gain"], out["normalized_dc_gain"] / out["turns_ratio"], places=12)
                self.assertAlmostEqual(out["output_voltage_v"], out["dc_voltage_gain"] * out["vin_v"], places=9)
                self.assertLessEqual(_rel(out["output_power_w"], out["ac_load_power_w"]), 1e-9)
                self.assertEqual(
                    out["zvs_phase_criterion_satisfied"], out["operating_region"] == "inductive"
                )
                self.assertAlmostEqual(out["q_factor"], out["zr_ohm"] / out["r_ac_ohm"], places=12)
                self.assertLessEqual(
                    abs(out["gain_magnitude"] - math.hypot(out["gain_real"], out["gain_imag"])),
                    1e-12,
                )

    def test_structure_parameter_relation_matches_source_json(self) -> None:
        if not STRUCTURE_JSON.is_file():
            self.fail(f"static structure JSON missing: {STRUCTURE_JSON}")
        source = _load_strict_json(STRUCTURE_JSON)
        self.assertTrue(source["read_only"])
        self.assertFalse(source["executed"])
        self.assertFalse(source["simulation_executed"])
        self.assertFalse(source["model_modified"])
        rv = source["initialization"]["resolved_values"]
        comps = {c["name"]: c for c in source["schematic"]["components"]}

        def cparam(name: str, pname: str) -> Any:
            for p in comps[name]["parameters"]:
                if p["name"] == pname:
                    return p["resolved"]
            raise AssertionError(f"{name}.{pname} missing")

        ev = self.payload["structure_parameter_relation"]["extracted_resolved_values"]
        self.assertEqual(ev["Lr_h"], cparam("Lr", "L"))
        self.assertEqual(ev["Lr_h"], rv["L_ext"] + rv["Lp3"] + rv["L_stray"])
        self.assertEqual(ev["Lmag3_h"], cparam("Lm", "L"))
        self.assertEqual(ev["Lmag3_h"], rv["Lmag3"])
        self.assertEqual(ev["Cr_f"], cparam("Cr", "C"))
        self.assertEqual(ev["Cr_f"], rv["C_r"])
        self.assertEqual(ev["R_o_ohm"], cparam("Load", "R"))
        self.assertEqual(ev["R_o_ohm"], rv["R_o"])
        self.assertEqual(ev["V_DC_v"], rv["V_DC"])
        self.assertEqual(ev["fSeed_hz"], rv["fSeed"])
        self.assertEqual(ev["f_min_hz"], rv["f_min"])
        self.assertEqual(ev["f_max_hz"], rv["f_max"])
        self.assertEqual(ev["na3_primary_to_secondary_ratio"], rv["na3"])
        self.assertEqual(ev["nb3_primary_to_secondary_ratio"], rv["nb3"])
        self.assertEqual(ev["n_eq_comparison_value_only"], rv["n_eq"])
        self.assertEqual(ev["V_set_v"], rv["V_set"])
        t1_n = cparam("T1", "n")
        self.assertEqual(self.payload["structure_parameter_relation"]["t1_n_evaluated"], t1_n)
        self.assertAlmostEqual(1.0 / t1_n[1], ev["na3_primary_to_secondary_ratio"], places=12)
        s2 = self.payload["parameter_sets"][
            "illustrative_llc16k_static_structure_half_bridge_center_tapped"
        ]["inputs"]
        self.assertEqual(s2["lr_h"], ev["Lr_h"])
        self.assertEqual(s2["lm_h"], ev["Lmag3_h"])
        self.assertEqual(s2["cr_f"], ev["Cr_f"])
        self.assertEqual(s2["turns_ratio"], ev["na3_primary_to_secondary_ratio"])
        self.assertEqual(s2["vin_v"], ev["V_DC_v"])
        self.assertEqual(s2["r_load_ohm"], ev["R_o_ohm"])
        # Do not claim a PLECS simulation: the static JSON itself says it was not executed.
        self.assertIn("simulation_executed=false", " ".join(self.payload["structure_parameter_relation"]["caveats"]))

    def test_sweep_recomputes_and_shows_expected_trend(self) -> None:
        sweep = self.sweep
        self.assertEqual(sweep["sweep_id"], "sweep_full_bridge_illustrative_gain_trend")
        base = sweep["base_inputs"]
        points = sweep["points"]
        self.assertGreaterEqual(len(points), 10)
        self.assertTrue(all(bool(v) for v in sweep["checks"].values()))
        fresh = llc_fha_sweep(**base, fsw_hz_values=[p["fsw_hz"] for p in points])
        for p, r in zip(points, fresh):
            with self.subTest(fn=p["fn"]):
                self.assertAlmostEqual(p["fn"], r.fn, places=12)
                self.assertLessEqual(_rel(p["gain_magnitude"], r.gain_magnitude), 1e-12)
                self.assertLessEqual(abs(p["gain_phase_deg"] - r.gain_phase_deg), 1e-12)
                self.assertLessEqual(_rel(p["output_voltage_v"], r.output_voltage_v), 1e-12)
                self.assertLessEqual(
                    abs(p["input_impedance_phase_deg"] - r.input_impedance_phase_deg), 1e-12
                )
                self.assertEqual(p["operating_region"], r.operating_region)
                self.assertLessEqual(
                    _rel(p["resonant_current_rms_a"], r.resonant_current_rms_a), 1e-12
                )
                self.assertLessEqual(
                    _rel(
                        p["secondary_winding_current_rms_a"],
                        r.secondary_winding_current_rms_a,
                    ),
                    1e-12,
                )
                self.assertLessEqual(_rel(p["output_power_w"], r.output_power_w), 1e-12)
        fns = [p["fn"] for p in points]
        self.assertEqual(fns, sorted(fns))
        gains = [p["gain_magnitude"] for p in points]
        peak_index = max(range(len(gains)), key=lambda i: gains[i])
        peak = points[peak_index]
        tp = llc_fha_tank_parameters(base["lr_h"], base["lm_h"], base["cr_f"])
        self.assertGreater(peak["gain_magnitude"], 1.5)
        self.assertGreater(peak["fsw_hz"], tp.fp_hz)
        self.assertLess(peak["fsw_hz"], tp.fr_hz)
        at_one = next(p for p in points if abs(p["fn"] - 1.0) < 1e-12)
        self.assertAlmostEqual(at_one["gain_magnitude"], 1.0, places=12)
        self.assertAlmostEqual(at_one["output_voltage_v"], 100.0, places=9)
        self.assertEqual(at_one["operating_region"], "inductive")
        self.assertGreater(gains[0], 0.0)
        self.assertLess(gains[-1], at_one["gain_magnitude"])
        low = min(points, key=lambda p: p["fn"])
        self.assertEqual(low["operating_region"], "capacitive")

    def test_markdown_artifact_matches_json_and_limitations(self) -> None:
        text = ARTIFACT_MD.read_text(encoding="utf-8")
        self.assertTrue(text.strip())
        self.assertLess(len(text.encode("utf-8")), MAX_ARTIFACT_BYTES)
        self.assertIn("NOT_RELEASED", text)
        self.assertIn("NOT a PLECS", text)
        for heading in (
            "## Formulas",
            "## Units",
            "## Structure parameter relation",
            "## Examples",
            "## Sweep",
            "## Summary",
            "## Limitations",
            "## Reproduction",
        ):
            self.assertIn(heading, text)
        for col in (
            "example_id",
            "fsw_hz",
            "gain_magnitude",
            "gain_phase_deg",
            "normalized_dc_gain",
            "output_voltage_v",
            "operating_region",
            "resonant_current_rms_a",
            "magnetizing_current_rms_a",
            "secondary_winding_current_rms_a",
        ):
            self.assertIn(col, text)
        for e in self.examples:
            self.assertIn(e["example_id"], text)
        for limitation in self.payload["limitations"]:
            self.assertIn(limitation, text)
        for phrase in (
            "simulation_executed=false",
            "Illustrative synthetic parameters only",
            "NOT PLECS simulation results",
            "Capacitive-region illustration",
        ):
            self.assertIn(phrase, text)
        self.assertNotIn("C:\\Users\\", text)
        self.assertNotIn("C:/Users/", text)
        raw_json = ARTIFACT_JSON.read_text(encoding="utf-8")
        self.assertNotIn("C:\\Users\\", raw_json)
        self.assertNotIn("C:/Users/", raw_json)


if __name__ == "__main__":
    unittest.main()
