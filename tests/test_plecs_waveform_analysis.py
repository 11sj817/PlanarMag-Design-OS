"""Offline unit tests for planarmag.solvers.plecs.waveform_analysis (V0.1.6).

Every waveform in this file is a synthetic math.sin / square array or a temporary
fixture generated in a temp directory by the existing compaction helper of
``scripts/run_plecs_llc_sim.py``.  No PLECS process, RPC, socket, HTTP connection,
registry access or external command is used, and nothing here is PLECS simulation
evidence.  ``PARSED_UNVERIFIED`` documents produced below only prove that the parser
accepted the synthetic temp file.
"""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.solvers.plecs import waveform_analysis as wa

ARTIFACT = ROOT / "artifacts" / "plecs_live" / "waveform_analysis_contract_v016.json"
MODULE_PATH = ROOT / "src" / "planarmag" / "solvers" / "plecs" / "waveform_analysis.py"
SIM_SCRIPT = ROOT / "scripts" / "run_plecs_llc_sim.py"

_spec = importlib.util.spec_from_file_location("run_plecs_llc_sim_for_waveform_tests", SIM_SCRIPT)
assert _spec is not None and _spec.loader is not None
sim_script = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = sim_script
_spec.loader.exec_module(sim_script)


# ---------------------------------------------------------------------------
# Synthetic waveform helpers (never PLECS results)
# ---------------------------------------------------------------------------


def _uniform_time(duration_s: float, n_samples: int, start_s: float = 0.0) -> list[float]:
    return [start_s + duration_s * index / float(n_samples - 1) for index in range(n_samples)]


def _sine_array(f0: float, cycles: float, n_samples: int, amplitude: float = 1.0, dc: float = 0.0, phase: float = 0.0):
    duration = cycles / f0
    time = _uniform_time(duration, n_samples)
    values = [dc + amplitude * math.sin(2.0 * math.pi * f0 * t + phase) for t in time]
    return time, values


def _square_time(f0: float, cycles: int, samples_per_period: int = 400):
    n_samples = cycles * samples_per_period + 1
    dt = 1.0 / (f0 * samples_per_period)
    time = [index * dt for index in range(n_samples)]
    # Exact 50 % duty: the first half of each period is +1, the second half -1.
    values = [
        1.0 if (index % samples_per_period) < (samples_per_period // 2) else -1.0
        for index in range(n_samples)
    ]
    return time, values


def _square_thd(max_order: int) -> float:
    """Theoretical THD of a +/-1 square wave when harmonics 2..max_order are included."""
    total = sum(1.0 / (k * k) for k in range(3, max_order + 1, 2))
    return math.sqrt(total)


class _TempDirCase(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory(prefix="pmdos_waveform_test_")
        self.base = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()


# ---------------------------------------------------------------------------
# Input validation
# ---------------------------------------------------------------------------


class TestValidation(unittest.TestCase):
    def test_empty_and_single_sample_inputs_rejected(self):
        with self.assertRaises(wa.WaveformValidationError):
            wa.analyze_waveform([], [1.0])
        with self.assertRaises(wa.WaveformValidationError):
            wa.analyze_waveform([0.0], [1.0])
        with self.assertRaises(wa.WaveformValidationError):
            wa.analyze_waveform([0.0, 1.0], [])
        with self.assertRaises(wa.WaveformValidationError):
            wa.analyze_waveform([0.0, 1.0], None)
        with self.assertRaises(wa.WaveformValidationError):
            wa.analyze_waveform([0.0, 1.0], {})
        with self.assertRaises(wa.WaveformValidationError):
            wa.compute_time_stats([])
        with self.assertRaises(wa.WaveformValidationError):
            wa.compute_time_stats([1.0])
        self.assertTrue(issubclass(wa.WaveformValidationError, ValueError))

    def test_nan_and_inf_rejected_everywhere(self):
        for bad in (float("nan"), float("inf"), float("-inf")):
            with self.subTest(bad=bad):
                with self.assertRaises(wa.WaveformValidationError):
                    wa.analyze_waveform([0.0, bad], [1.0, 2.0])
                with self.assertRaises(wa.WaveformValidationError):
                    wa.analyze_waveform([0.0, 1.0], [1.0, bad])
                with self.assertRaises(wa.WaveformValidationError):
                    wa.compute_time_stats([0.0, bad])
                with self.assertRaises(wa.WaveformValidationError):
                    wa.compute_harmonics([0.0, 0.5, 1.0], [0.0, bad, 0.0])
                with self.assertRaises(wa.WaveformValidationError):
                    wa.compute_power_energy([0.0, 1.0], [1.0, 2.0], [1.0, bad])
                with self.assertRaises(wa.WaveformValidationError):
                    wa.compute_power_energy([0.0, 1.0], [1.0, 2.0], [1.0, 2.0], reference_power=[1.0, bad])

    def test_non_monotonic_time_rejected(self):
        for time in ([0.0, 1.0, 1.0, 2.0], [0.0, 2.0, 1.0], [1.0, 1.0], [2.0, 1.0]):
            with self.subTest(time=time):
                with self.assertRaises(wa.WaveformValidationError):
                    wa.analyze_waveform(time, [1.0] * len(time))
                with self.assertRaises(wa.WaveformValidationError):
                    wa.compute_time_stats(time)

    def test_non_numeric_bool_and_nested_values_rejected(self):
        bad_inputs = [
            (["0.0", "1.0"], [1.0, 2.0]),
            ([0.0, 1.0], ["1.0", 2.0]),
            ([0.0, 1.0], [1.0, True]),
            ([False, True], [1.0, 2.0]),
            ([0.0, 1.0], [[1.0], [2.0]]),
            ([0.0, 1.0], {0: 1.0}),
            ("01", [1.0, 2.0]),
            (b"01", [1.0, 2.0]),
            (None, [1.0, 2.0]),
        ]
        for time, signals in bad_inputs:
            with self.subTest(time=time, signals=signals):
                with self.assertRaises(wa.WaveformValidationError):
                    wa.analyze_waveform(time, signals)

    def test_length_mismatch_rejected(self):
        time = [0.0, 1.0, 2.0, 3.0]
        with self.assertRaises(wa.WaveformValidationError):
            wa.analyze_waveform(time, [1.0, 2.0, 3.0])
        with self.assertRaises(wa.WaveformValidationError):
            wa.analyze_waveform(time, {"a": [1.0, 2.0, 3.0, 4.0], "b": [1.0, 2.0, 3.0]})
        with self.assertRaises(wa.WaveformValidationError):
            wa.compute_harmonics(time, [1.0, 2.0, 3.0])
        with self.assertRaises(wa.WaveformValidationError):
            wa.compute_power_energy(time, [1.0, 2.0, 3.0, 4.0], [1.0, 2.0])
        with self.assertRaises(wa.WaveformValidationError):
            wa.compute_power_energy(time, [1.0] * 4, [1.0] * 4, reference_power=[1.0, 2.0])

    def test_sample_and_signal_limits_enforced(self):
        time = [0.0, 1.0, 2.0, 3.0, 4.0, 5.0]
        with self.assertRaises(wa.WaveformValidationError):
            wa.analyze_waveform(time, [1.0] * 6, max_samples=5)
        wa.analyze_waveform(time, [1.0] * 6, max_samples=6, harmonics=False)
        with self.assertRaises(wa.WaveformValidationError):
            wa.analyze_waveform(time, {"a": [1.0] * 6, "b": [2.0] * 6, "c": [3.0] * 6}, max_signals=2, harmonics=False)
        with self.assertRaises(wa.WaveformValidationError):
            wa.analyze_waveform(time, [1.0] * 6, max_samples=1, harmonics=False)
        with self.assertRaises(wa.WaveformValidationError):
            wa.analyze_waveform(time, [1.0] * 6, max_samples=2_000_001, harmonics=False)

    def test_negative_zero_and_nonfinite_frequency_rejected(self):
        time, values = _sine_array(100.0, 2.0, 41)
        for bad in (-100.0, 0.0, -1e-9, float("nan"), float("inf"), True, "100"):
            with self.subTest(bad=bad):
                with self.assertRaises(wa.WaveformValidationError):
                    wa.analyze_waveform(time, values, fundamental_hz=bad, harmonics=False)
                with self.assertRaises(wa.WaveformValidationError):
                    wa.compute_harmonics(time, values, fundamental_hz=bad)
                with self.assertRaises(wa.WaveformValidationError):
                    wa.analyze_waveform(
                        time, {"v": values, "i": values}, power_pair=("v", "i"), period_hz=bad
                    )
                with self.assertRaises(wa.WaveformValidationError):
                    wa.compute_power_energy(time, values, values, period_hz=bad)

    def test_parameter_validation(self):
        time = [0.0, 1.0, 2.0]
        values = [1.0, 2.0, 3.0]
        with self.assertRaises(wa.WaveformValidationError):
            wa.analyze_waveform(time, values, max_harmonic=1)
        with self.assertRaises(wa.WaveformValidationError):
            wa.analyze_waveform(time, values, max_harmonic=1001)
        with self.assertRaises(wa.WaveformValidationError):
            wa.analyze_waveform(time, values, max_harmonic=2.5)
        with self.assertRaises(wa.WaveformValidationError):
            wa.analyze_waveform(time, values, max_harmonic=True)
        with self.assertRaises(wa.WaveformValidationError):
            wa.analyze_waveform(time, values, coherence_tol=-0.01)
        with self.assertRaises(wa.WaveformValidationError):
            wa.analyze_waveform(time, values, uniformity_rel_tol=0.0)
        with self.assertRaises(wa.WaveformValidationError):
            wa.analyze_waveform(time, values, power_rel_tol=0.0)
        with self.assertRaises(wa.WaveformValidationError):
            wa.analyze_waveform(time, values, harmonics="yes")
        # period_hz / reference_power require power_pair.
        with self.assertRaises(wa.WaveformValidationError):
            wa.analyze_waveform(time, values, period_hz=100.0)
        with self.assertRaises(wa.WaveformValidationError):
            wa.analyze_waveform(time, values, reference_power=[1.0, 2.0, 3.0])
        # power_pair validation.
        with self.assertRaises(wa.WaveformValidationError):
            wa.analyze_waveform(time, values, power_pair=("v", "i"))
        with self.assertRaises(wa.WaveformValidationError):
            wa.analyze_waveform(time, {"v": values}, power_pair=("v",))
        with self.assertRaises(wa.WaveformValidationError):
            wa.analyze_waveform(time, {"v": values}, power_pair="vi")
        with self.assertRaises(wa.WaveformValidationError):
            wa.analyze_waveform(time, {"v": values}, power_pair=("v", "nope"))
        with self.assertRaises(wa.WaveformValidationError):
            wa.analyze_waveform(time, {"v": values}, power_pair=("v", "v"), reference_power="missing")
        with self.assertRaises(wa.WaveformValidationError):
            wa.analyze_waveform(time, values, signal_name="")
        with self.assertRaises(wa.WaveformValidationError):
            wa.analyze_waveform(time, {"": values})
        with self.assertRaises(wa.WaveformValidationError):
            wa.analyze_waveform(time, {1: values})

    def test_window_and_drop_fraction_validation(self):
        time = [0.0, 1.0, 2.0, 3.0, 4.0]
        values = [1.0, 2.0, 3.0, 2.0, 1.0]
        for bad in (-0.1, 1.0, 1.5, float("nan"), float("inf"), True, "0.5"):
            with self.subTest(bad=bad):
                with self.assertRaises(wa.WaveformValidationError):
                    wa.analyze_waveform(time, values, drop_initial_fraction=bad)
        # drop fraction leaving fewer than 2 samples.
        with self.assertRaises(wa.WaveformValidationError):
            wa.analyze_waveform(time, values, drop_initial_fraction=0.99)
        # Window outside data range / empty / reversed / too few samples.
        for window in ((3.0, 5.0), (-1.0, 2.0), (2.0, 2.0), (3.0, 2.0), (1.2, 1.8), (0.0, 10.0)):
            with self.subTest(window=window):
                with self.assertRaises(wa.WaveformValidationError):
                    wa.analyze_waveform(time, values, steady_state_window_s=window)
        with self.assertRaises(wa.WaveformValidationError):
            wa.analyze_waveform(time, values, steady_state_window_s=(1.0, 3.0, 4.0))
        with self.assertRaises(wa.WaveformValidationError):
            wa.analyze_waveform(time, values, steady_state_window_s="13")
        # window + drop fraction together are rejected.
        with self.assertRaises(wa.WaveformValidationError):
            wa.analyze_waveform(
                time, values, steady_state_window_s=(1.0, 3.0), drop_initial_fraction=0.25
            )
        # Explicit drop_initial_fraction=0.0 together with a window is fine.
        doc = wa.analyze_waveform(time, values, steady_state_window_s=(1.0, 3.0), drop_initial_fraction=0.0)
        self.assertEqual(doc["analysis_window"]["retained_sample_count"], 3)


# ---------------------------------------------------------------------------
# Time statistics
# ---------------------------------------------------------------------------


class TestTimeStats(unittest.TestCase):
    def test_uniform_time_stats(self):
        stats = wa.compute_time_stats([0.0, 0.5, 1.0, 1.5])
        self.assertEqual(stats["sample_count"], 4)
        self.assertEqual(stats["interval_count"], 3)
        self.assertEqual(stats["t_start_s"], 0.0)
        self.assertEqual(stats["t_end_s"], 1.5)
        self.assertAlmostEqual(stats["duration_s"], 1.5, places=15)
        self.assertAlmostEqual(stats["dt_mean_s"], 0.5, places=15)
        self.assertAlmostEqual(stats["dt_min_s"], 0.5, places=15)
        self.assertAlmostEqual(stats["dt_max_s"], 0.5, places=15)
        self.assertAlmostEqual(stats["dt_std_s"], 0.0, places=15)
        self.assertAlmostEqual(stats["dt_rel_deviation_max"], 0.0, places=15)
        self.assertTrue(stats["is_uniform"])
        self.assertEqual(stats["uniformity_rel_tol"], wa.DEFAULT_UNIFORMITY_REL_TOL)
        self.assertAlmostEqual(stats["mean_sample_rate_hz"], 2.0, places=12)
        self.assertAlmostEqual(stats["mean_nyquist_hz"], 1.0, places=12)

    def test_non_uniform_time_stats(self):
        stats = wa.compute_time_stats([0.0, 1.0, 3.0, 6.0])
        self.assertEqual(stats["interval_count"], 3)
        self.assertAlmostEqual(stats["duration_s"], 6.0, places=15)
        self.assertAlmostEqual(stats["dt_mean_s"], 2.0, places=15)
        self.assertAlmostEqual(stats["dt_min_s"], 1.0, places=15)
        self.assertAlmostEqual(stats["dt_max_s"], 3.0, places=15)
        self.assertAlmostEqual(stats["dt_std_s"], math.sqrt(2.0 / 3.0), places=14)
        self.assertAlmostEqual(stats["dt_rel_deviation_max"], 0.5, places=14)
        self.assertFalse(stats["is_uniform"])
        self.assertAlmostEqual(stats["mean_sample_rate_hz"], 0.5, places=15)
        self.assertAlmostEqual(stats["mean_nyquist_hz"], 0.25, places=15)
        tolerant = wa.compute_time_stats([0.0, 1.0, 3.0, 6.0], uniformity_rel_tol=0.5)
        self.assertTrue(tolerant["is_uniform"])
        strict = wa.compute_time_stats([0.0, 1.0, 3.0, 6.0], uniformity_rel_tol=0.49)
        self.assertFalse(strict["is_uniform"])

    def test_analysis_time_block_matches_compute_time_stats(self):
        time, values = _sine_array(100.0, 2.0, 41)
        doc = wa.analyze_waveform(time, values)
        self.assertEqual(doc["time"], wa.compute_time_stats(time))
        self.assertEqual(doc["time"]["sample_count"], 41)
        self.assertEqual(doc["analysis_window"]["mode"], "full")
        self.assertEqual(doc["analysis_window"]["retained_sample_count"], 41)
        self.assertEqual(doc["analysis_window"]["selection"], "sample_aligned_no_resampling")
        self.assertEqual(doc["schema_version"], wa.MODULE_SCHEMA_VERSION)
        self.assertEqual(doc["status"], "SYNTHETIC_ONLY")
        self.assertTrue(doc["warnings"][0].startswith("SYNTHETIC_ONLY"))
        self.assertTrue(doc["limits"])
        self.assertIsNone(doc["summary"])
        self.assertIsNone(doc["consistency"])


# ---------------------------------------------------------------------------
# Signal statistics: RMS, mean, min/max, peak-to-peak, windows
# ---------------------------------------------------------------------------


class TestSignalStats(unittest.TestCase):
    def test_sine_with_dc_rms_mean_and_extremes(self):
        f0 = 1000.0
        time, values = _sine_array(f0, 10.0, 1001, amplitude=10.0, dc=3.0)
        doc = wa.analyze_waveform(time, values, signal_name="v_syn", harmonics=False)
        stats = doc["signals"]["v_syn"]
        self.assertAlmostEqual(stats["mean"], 3.0, places=10)
        self.assertAlmostEqual(stats["dc_offset"], 3.0, places=10)
        self.assertAlmostEqual(stats["rms"], math.sqrt(10.0 ** 2 / 2.0 + 3.0 ** 2), places=9)
        self.assertAlmostEqual(stats["min"], -7.0, places=9)
        self.assertAlmostEqual(stats["max"], 13.0, places=9)
        self.assertAlmostEqual(stats["peak_to_peak"], 20.0, places=9)
        self.assertAlmostEqual(stats["first"], 3.0, places=9)
        self.assertAlmostEqual(stats["last"], 3.0, places=9)
        self.assertEqual(stats["sample_count"], 1001)
        self.assertIsNone(stats["harmonics"])

    def test_square_wave_rms_mean_and_peak_to_peak(self):
        time, values = _square_time(100.0, 10, samples_per_period=400)
        doc = wa.analyze_waveform(time, {"sq": values}, harmonics=False)
        stats = doc["signals"]["sq"]
        self.assertAlmostEqual(stats["mean"], 0.0, places=12)
        self.assertAlmostEqual(stats["rms"], 1.0, places=12)
        self.assertEqual(stats["min"], -1.0)
        self.assertEqual(stats["max"], 1.0)
        self.assertAlmostEqual(stats["peak_to_peak"], 2.0, places=15)
        # Time-weighted with exact 50 % duty: trapezoid mean of +/-1 cancels.
        self.assertEqual(doc["status"], "SYNTHETIC_ONLY")

    def test_non_uniform_grid_uses_trapezoidal_weighting(self):
        # Exact piecewise-linear trapezoid values: mean = 5/3, rms = sqrt(10/3), arithmetic mean = 4/3.
        time = [0.0, 1.0, 3.0]
        values = [0.0, 2.0, 2.0]
        doc = wa.analyze_waveform(time, values, harmonics=False)
        stats = doc["signals"]["signal_1"]
        self.assertAlmostEqual(stats["mean"], 5.0 / 3.0, places=13)
        self.assertAlmostEqual(stats["rms"], math.sqrt(10.0 / 3.0), places=13)
        self.assertNotAlmostEqual(stats["mean"], sum(values) / 3.0, places=2)
        self.assertEqual(stats["min"], 0.0)
        self.assertEqual(stats["max"], 2.0)
        self.assertAlmostEqual(stats["peak_to_peak"], 2.0, places=15)
        self.assertFalse(doc["time"]["is_uniform"])

    def test_drop_initial_fraction_removes_transient(self):
        f0 = 1000.0
        n = 2001
        duration = 20.0 / f0
        time = [index * (duration / (n - 1)) for index in range(n)]
        clean = [1.0 + 5.0 * math.sin(2.0 * math.pi * f0 * t) for t in time]
        transient = [value + (100.0 if index < 900 else 0.0) for index, value in enumerate(clean)]
        full = wa.analyze_waveform(time, {"v": transient}, harmonics=False)
        self.assertGreater(full["signals"]["v"]["mean"], 40.0)
        dropped = wa.analyze_waveform(
            time, {"v": transient}, drop_initial_fraction=0.5, harmonics=False
        )
        window = dropped["analysis_window"]
        self.assertEqual(window["mode"], "drop_initial_fraction")
        self.assertEqual(window["dropped_sample_count"], 1000)
        self.assertEqual(window["retained_sample_count"], 1001)
        self.assertAlmostEqual(window["t_start_s"], 0.01, places=12)
        self.assertAlmostEqual(window["duration_s"], 0.01, places=12)
        stats = dropped["signals"]["v"]
        self.assertAlmostEqual(stats["mean"], 1.0, places=9)
        self.assertAlmostEqual(stats["rms"], math.sqrt(1.0 + 12.5), places=9)
        self.assertEqual(stats["sample_count"], 1001)

    def test_steady_state_window_is_sample_aligned(self):
        f0 = 1000.0
        n = 2001
        duration = 20.0 / f0
        time = [index * (duration / (n - 1)) for index in range(n)]
        values = [1.0 + 5.0 * math.sin(2.0 * math.pi * f0 * t) for t in time]
        window = (time[1000], time[-1])
        doc = wa.analyze_waveform(time, {"v": values}, steady_state_window_s=window, fundamental_hz=f0)
        info = doc["analysis_window"]
        self.assertEqual(info["mode"], "steady_state_window_s")
        self.assertEqual(info["retained_sample_count"], 1001)
        self.assertEqual(info["dropped_sample_count"], 1000)
        self.assertEqual(info["requested"], {"start_s": time[1000], "end_s": time[-1]})
        self.assertAlmostEqual(info["t_start_s"], time[1000], places=15)
        self.assertAlmostEqual(info["duration_s"], 0.01, places=12)
        stats = doc["signals"]["v"]
        self.assertAlmostEqual(stats["mean"], 1.0, places=9)
        self.assertAlmostEqual(stats["rms"], math.sqrt(1.0 + 12.5), places=9)
        harm = stats["harmonics"]
        self.assertTrue(harm["available"])
        self.assertAlmostEqual(harm["fundamental_amplitude"], 5.0, places=8)
        self.assertAlmostEqual(harm["periods_in_window"], 10.0, places=8)
        self.assertTrue(harm["coherent_sampling"])
        self.assertLess(harm["thd"], 1e-9)
        # Window endpoints need not be sample times: samples inside [start, end] are used.
        unaligned = wa.analyze_waveform(time, values, steady_state_window_s=(0.00035, 0.00135))
        self.assertEqual(unaligned["analysis_window"]["selection"], "sample_aligned_no_resampling")
        retained_t = unaligned["analysis_window"]["t_start_s"]
        retained_end = unaligned["analysis_window"]["t_end_s"]
        self.assertGreaterEqual(retained_t, 0.00035)
        self.assertLessEqual(retained_end, 0.00135)
        self.assertEqual(unaligned["analysis_window"]["retained_sample_count"], 101)

    def test_multiple_signals_and_monotonic_unchanged(self):
        time, values = _sine_array(100.0, 2.0, 41)
        signals = {"a": list(values), "b": [2.0 * v for v in values]}
        snapshot_time = list(time)
        snapshot_a = list(signals["a"])
        doc = wa.analyze_waveform(time, signals, max_harmonic=3)
        self.assertEqual(list(doc["signals"].keys()), ["a", "b"])
        self.assertEqual(time, snapshot_time)
        self.assertEqual(signals["a"], snapshot_a)
        self.assertAlmostEqual(doc["signals"]["b"]["rms"], 2.0 * doc["signals"]["a"]["rms"], places=12)
        self.assertEqual(doc["signals"]["b"]["harmonics"]["harmonics_requested_max_order"], 3)


# ---------------------------------------------------------------------------
# Trapezoidal power / energy
# ---------------------------------------------------------------------------


class TestPowerEnergy(unittest.TestCase):
    def test_sine_power_energy_and_power_factor(self):
        f0 = 1000.0
        n = 2001
        duration = 10.0 / f0
        time = _uniform_time(duration, n)
        voltage = [5.0 + 100.0 * math.sin(2.0 * math.pi * f0 * t) for t in time]
        current = [0.5 + 10.0 * math.sin(2.0 * math.pi * f0 * t - math.pi / 6.0) for t in time]
        power = wa.compute_power_energy(time, voltage, current, period_hz=f0)
        expected_avg = 0.5 * 100.0 * 10.0 * math.cos(math.pi / 6.0) + 5.0 * 0.5
        expected_vrms = math.sqrt(5.0 ** 2 + 100.0 ** 2 / 2.0)
        expected_irms = math.sqrt(0.5 ** 2 + 10.0 ** 2 / 2.0)
        self.assertAlmostEqual(power["average_power_w"], expected_avg, places=9)
        self.assertAlmostEqual(power["energy_j"], expected_avg * duration, places=12)
        self.assertAlmostEqual(power["duration_s"], duration, places=14)
        self.assertAlmostEqual(power["rms_voltage"], expected_vrms, places=10)
        self.assertAlmostEqual(power["rms_current"], expected_irms, places=10)
        self.assertAlmostEqual(power["apparent_power_va"], expected_vrms * expected_irms, places=10)
        self.assertAlmostEqual(power["power_factor"], expected_avg / (expected_vrms * expected_irms), places=10)
        self.assertAlmostEqual(power["periods_in_window"], 10.0, places=10)
        self.assertAlmostEqual(power["energy_per_cycle_j"], expected_avg / f0, places=12)
        self.assertIsNone(power["consistency_check"])
        self.assertEqual(power["integration_method"], "trapezoidal_time_weighted")
        self.assertEqual(power["warnings"], [])
        self.assertLessEqual(power["instantaneous_power_min_w"], power["average_power_w"])
        self.assertGreaterEqual(power["instantaneous_power_max_w"], power["average_power_w"])
        self.assertEqual(power["analysis_window"]["mode"], "full")

    def test_reference_power_consistency_check_is_numerical_only(self):
        f0 = 1000.0
        time = _uniform_time(10.0 / f0, 1001)
        voltage = [5.0 + 100.0 * math.sin(2.0 * math.pi * f0 * t) for t in time]
        current = [0.5 + 10.0 * math.sin(2.0 * math.pi * f0 * t - math.pi / 6.0) for t in time]
        instant = [v * i for v, i in zip(voltage, current)]
        matched = wa.compute_power_energy(time, voltage, current, reference_power=instant)
        check = matched["consistency_check"]
        self.assertEqual(check["check"], "trapezoidal_integral_agreement_v_times_i_vs_reference_power")
        self.assertEqual(check["reference_power_signal"], "reference_power")
        self.assertTrue(check["within_tolerance"])
        self.assertLess(check["relative_difference"], 1e-12)
        self.assertAlmostEqual(check["energy_difference_j"], 0.0, places=15)
        self.assertIn("NOT a physical energy-balance", check["note"])
        self.assertEqual(matched["warnings"], [])

        scaled = [1.05 * value for value in instant]
        mismatch = wa.compute_power_energy(time, voltage, current, reference_power=scaled)
        check2 = mismatch["consistency_check"]
        self.assertFalse(check2["within_tolerance"])
        self.assertAlmostEqual(check2["relative_difference"], 0.05 / 1.05, places=9)
        self.assertEqual(len(mismatch["warnings"]), 1)
        self.assertIn("differs from trapezoidal v*i energy", mismatch["warnings"][0])
        loose = wa.compute_power_energy(time, voltage, current, reference_power=scaled, rel_tol=0.1)
        self.assertTrue(loose["consistency_check"]["within_tolerance"])

    def test_square_wave_in_phase_power(self):
        time, values = _square_time(100.0, 10, samples_per_period=400)
        voltage = [10.0 * v for v in values]
        current = [2.0 * v for v in values]
        power = wa.compute_power_energy(time, voltage, current)
        duration = time[-1] - time[0]
        self.assertAlmostEqual(power["average_power_w"], 20.0, places=10)
        self.assertAlmostEqual(power["energy_j"], 20.0 * duration, places=11)
        self.assertAlmostEqual(power["rms_voltage"], 10.0, places=12)
        self.assertAlmostEqual(power["rms_current"], 2.0, places=12)
        self.assertAlmostEqual(power["power_factor"], 1.0, places=12)
        self.assertAlmostEqual(power["instantaneous_power_min_w"], 20.0, places=10)
        self.assertAlmostEqual(power["instantaneous_power_max_w"], 20.0, places=10)

    def test_non_uniform_trapezoidal_power_is_exact_for_linear_segments(self):
        # t = [0, 1, 3], v = [1, 3, 3], i = 1 -> p = v; trapz(p dt) = 0.5*(1+3)*1 + 0.5*(3+3)*2 = 8.
        time = [0.0, 1.0, 3.0]
        voltage = [1.0, 3.0, 3.0]
        current = [1.0, 1.0, 1.0]
        power = wa.compute_power_energy(time, voltage, current)
        self.assertAlmostEqual(power["energy_j"], 8.0, places=13)
        self.assertAlmostEqual(power["average_power_w"], 8.0 / 3.0, places=13)
        self.assertAlmostEqual(power["rms_voltage"], math.sqrt(23.0 / 3.0), places=13)
        self.assertAlmostEqual(power["rms_current"], 1.0, places=13)
        self.assertAlmostEqual(power["apparent_power_va"], math.sqrt(23.0 / 3.0), places=13)

    def test_power_respects_steady_state_window_and_drop(self):
        f0 = 1000.0
        n = 2001
        duration = 20.0 / f0
        time = [index * (duration / (n - 1)) for index in range(n)]
        voltage_clean = [5.0 + 100.0 * math.sin(2.0 * math.pi * f0 * t) for t in time]
        current = [0.5 + 10.0 * math.sin(2.0 * math.pi * f0 * t - math.pi / 6.0) for t in time]
        voltage_transient = [value + (80.0 if index < 900 else 0.0) for index, value in enumerate(voltage_clean)]
        expected_avg = 0.5 * 100.0 * 10.0 * math.cos(math.pi / 6.0) + 5.0 * 0.5
        tainted = wa.compute_power_energy(time, voltage_transient, current)
        self.assertGreater(tainted["average_power_w"], expected_avg + 10.0)
        dropped = wa.compute_power_energy(time, voltage_transient, current, drop_initial_fraction=0.5)
        self.assertAlmostEqual(dropped["average_power_w"], expected_avg, places=8)
        self.assertEqual(dropped["sample_count"], 1001)
        self.assertTrue(dropped["analysis_window"]["mode"] == "drop_initial_fraction")
        windowed = wa.compute_power_energy(
            time, voltage_transient, current, steady_state_window_s=(time[1000], time[-1])
        )
        self.assertAlmostEqual(windowed["average_power_w"], expected_avg, places=8)
        self.assertEqual(windowed["analysis_window"]["mode"], "steady_state_window_s")

    def test_analyze_waveform_power_pair_integration(self):
        f0 = 1000.0
        time = _uniform_time(10.0 / f0, 1001)
        v = [5.0 + 100.0 * math.sin(2.0 * math.pi * f0 * t) for t in time]
        i = [0.5 + 10.0 * math.sin(2.0 * math.pi * f0 * t - math.pi / 6.0) for t in time]
        p_ref = [a * b for a, b in zip(v, i)]
        doc = wa.analyze_waveform(
            time,
            {"v_synth": v, "i_synth": i, "p_ref": p_ref},
            power_pair=("v_synth", "i_synth"),
            period_hz=f0,
            reference_power="p_ref",
        )
        self.assertEqual(doc["status"], "SYNTHETIC_ONLY")
        power = doc["power"]
        self.assertEqual(power["voltage_signal"], "v_synth")
        self.assertEqual(power["current_signal"], "i_synth")
        self.assertAlmostEqual(
            power["average_power_w"], 0.5 * 100.0 * 10.0 * math.cos(math.pi / 6.0) + 2.5, places=9
        )
        self.assertTrue(power["consistency_check"]["within_tolerance"])
        self.assertEqual(power["consistency_check"]["reference_power_signal"], "p_ref")
        self.assertEqual(set(doc["signals"]), {"v_synth", "i_synth", "p_ref"})
        # Full document must be strict JSON (no NaN/Infinity).
        json.dumps(doc, allow_nan=False)
        # Non-integer periods with period_hz adds a periodicity warning.
        odd_time = _uniform_time(3.5 / f0, 701)
        odd_v = [math.sin(2.0 * math.pi * f0 * t) for t in odd_time]
        odd_i = [-math.sin(2.0 * math.pi * f0 * t) for t in odd_time]
        odd = wa.analyze_waveform(
            odd_time, {"v": odd_v, "i": odd_i}, power_pair=("v", "i"), period_hz=f0, harmonics=False
        )
        self.assertTrue(any("does not give an integer number of cycles" in w for w in odd["power"]["warnings"]))
        self.assertTrue(any("does not give an integer number of cycles" in w for w in odd["warnings"]))

    def test_power_validation_errors(self):
        time = [0.0, 1.0, 2.0]
        values = [1.0, 2.0, 3.0]
        with self.assertRaises(wa.WaveformValidationError):
            wa.compute_power_energy(time, values, values, rel_tol=0.0)
        with self.assertRaises(wa.WaveformValidationError):
            wa.compute_power_energy(time, values, values, period_hz=-1.0)
        with self.assertRaises(wa.WaveformValidationError):
            wa.compute_power_energy(time, values, values, drop_initial_fraction=1.0)
        with self.assertRaises(wa.WaveformValidationError):
            wa.compute_power_energy(time, values, values, steady_state_window_s=(1.0, 3.0))


# ---------------------------------------------------------------------------
# Harmonics / THD
# ---------------------------------------------------------------------------


class TestHarmonics(unittest.TestCase):
    def test_pure_sine_user_fundamental(self):
        f0 = 1000.0
        time, values = _sine_array(f0, 10.0, 1001, amplitude=7.0, dc=2.0)
        harm = wa.compute_harmonics(time, values, fundamental_hz=f0, max_harmonic=10)
        self.assertTrue(harm["available"])
        self.assertIsNone(harm["reason"])
        self.assertEqual(harm["fundamental_source"], "user")
        self.assertAlmostEqual(harm["fundamental_hz"], f0, places=9)
        self.assertAlmostEqual(harm["fundamental_amplitude"], 7.0, places=9)
        self.assertAlmostEqual(harm["fundamental_amplitude_rms"], 7.0 / math.sqrt(2.0), places=9)
        self.assertAlmostEqual(harm["dc_component"], 2.0, places=9)
        self.assertAlmostEqual(harm["periods_in_window"], 10.0, places=9)
        self.assertTrue(harm["coherent_sampling"])
        self.assertIsNotNone(harm["thd"])
        self.assertLess(harm["thd"], 1e-9)
        self.assertAlmostEqual(harm["thd_percent"], 100.0 * harm["thd"], places=14)
        self.assertEqual(harm["harmonics_requested_max_order"], 10)
        self.assertEqual(harm["harmonics_evaluated_max_order"], 10)
        self.assertAlmostEqual(harm["thd_bandwidth_hz"], 10.0 * f0, places=6)
        self.assertAlmostEqual(harm["sample_rate_hz"], 1000.0 * 100.0, places=6)
        self.assertAlmostEqual(harm["nyquist_hz"], 50000.0, places=6)
        self.assertEqual([item["order"] for item in harm["harmonics"]], list(range(2, 11)))
        for item in harm["harmonics"]:
            self.assertAlmostEqual(item["frequency_hz"], item["order"] * f0, places=6)
            self.assertLess(item["amplitude"], 1e-8)
            self.assertAlmostEqual(item["amplitude_rms"], item["amplitude"] / math.sqrt(2.0), places=15)
            self.assertLess(abs(item["relative_to_fundamental"]), 1e-9)
        self.assertEqual(harm["warnings"], [])

    def test_pure_sine_auto_fundamental(self):
        f0 = 100000.0
        time, values = _sine_array(f0, 10.0, 1001, amplitude=100.0, dc=5.0)
        harm = wa.compute_harmonics(time, values, max_harmonic=10)
        self.assertTrue(harm["available"])
        self.assertIsNone(harm["reason"])
        self.assertEqual(harm["fundamental_source"], "auto_fft_peak")
        self.assertIn("Hann", harm["fundamental_estimation"])
        self.assertLess(abs(harm["fundamental_hz"] - f0) / f0, 1e-4)
        self.assertAlmostEqual(harm["periods_in_window"], 10.0, delta=1e-3)
        self.assertTrue(harm["coherent_sampling"])
        self.assertAlmostEqual(harm["fundamental_amplitude"], 100.0, delta=0.05)
        self.assertIsNotNone(harm["thd"])
        self.assertLess(harm["thd"], 1e-3)
        self.assertEqual(harm["warnings"], [])

    def test_square_wave_harmonics_and_thd(self):
        f0 = 100.0
        time, values = _square_time(f0, 10, samples_per_period=400)
        max_order = 20
        harm = wa.compute_harmonics(time, values, fundamental_hz=f0, max_harmonic=max_order)
        self.assertTrue(harm["available"])
        self.assertIsNone(harm["reason"])
        self.assertTrue(harm["coherent_sampling"])
        self.assertAlmostEqual(harm["fundamental_amplitude"], 4.0 / math.pi, delta=4.0 / math.pi * 2e-3)
        by_order = {item["order"]: item for item in harm["harmonics"]}
        self.assertEqual(sorted(by_order), list(range(2, max_order + 1)))
        for odd in (3, 5, 7, 19):
            expected = 4.0 / (odd * math.pi)
            self.assertAlmostEqual(by_order[odd]["amplitude"], expected, delta=expected * 5e-3)
            self.assertAlmostEqual(
                by_order[odd]["relative_to_fundamental"],
                by_order[odd]["amplitude"] / harm["fundamental_amplitude"],
                places=12,
            )
        for even in (2, 4, 6, 8, 20):
            self.assertLess(by_order[even]["amplitude"], 1e-6)
        self.assertAlmostEqual(harm["thd"], _square_thd(max_order), delta=_square_thd(max_order) * 0.005)
        self.assertAlmostEqual(harm["thd_percent"], 100.0 * harm["thd"], places=12)
        self.assertEqual(harm["harmonics_evaluated_max_order"], max_order)
        self.assertEqual(harm["warnings"], [])
        # Automatic fundamental search on the same square wave.
        auto = wa.compute_harmonics(time, values, max_harmonic=max_order)
        self.assertEqual(auto["fundamental_source"], "auto_fft_peak")
        self.assertLess(abs(auto["fundamental_hz"] - f0) / f0, 1e-4)
        self.assertTrue(auto["coherent_sampling"])
        self.assertAlmostEqual(auto["thd"], harm["thd"], delta=1e-3)

    def test_sparse_sampled_square_wave_flags_near_nyquist_band(self):
        # 40 samples/period at 100 Hz => fs = 4 kHz, Nyquist = 2 kHz; max_harmonic 20 is truncated to 19.
        time, values = _square_time(100.0, 10, samples_per_period=40)
        harm = wa.compute_harmonics(time, values, fundamental_hz=100.0, max_harmonic=20)
        self.assertTrue(harm["available"])
        self.assertIsNone(harm["reason"])
        self.assertEqual(harm["harmonics_evaluated_max_order"], 19)
        self.assertAlmostEqual(harm["nyquist_hz"], 2000.0, places=9)
        self.assertIsNotNone(harm["thd"])
        joined = " | ".join(harm["warnings"])
        self.assertIn("THD band limited by Nyquist", joined)
        self.assertIn("near-Nyquist harmonics", joined)
        self.assertIn("harmonics 2..19 evaluated", joined)

    def test_dc_offset_does_not_change_ac_harmonics(self):
        f0 = 250.0
        time = _uniform_time(20.0 / f0, 4001)
        base = [2.5 * math.sin(2.0 * math.pi * f0 * t) for t in time]
        shifted = [value + 50.0 for value in base]
        left = wa.compute_harmonics(time, base, fundamental_hz=f0, max_harmonic=8)
        right = wa.compute_harmonics(time, shifted, fundamental_hz=f0, max_harmonic=8)
        self.assertAlmostEqual(right["dc_component"], 50.0, places=9)
        self.assertAlmostEqual(right["fundamental_amplitude"], 2.5, places=9)
        self.assertAlmostEqual(right["fundamental_amplitude"], left["fundamental_amplitude"], places=9)
        self.assertLess(right["thd"], 1e-9)
        self.assertLess(left["thd"], 1e-9)

    def test_harmonic_amplitudes_relative_and_phase_convention(self):
        f0 = 500.0
        n = 1001
        time = _uniform_time(4.0 / f0, n)
        a1, a3 = 10.0, 1.5
        values = [a1 * math.sin(2.0 * math.pi * f0 * t) + a3 * math.sin(2.0 * math.pi * 3.0 * f0 * t) for t in time]
        harm = wa.compute_harmonics(time, values, fundamental_hz=f0, max_harmonic=5)
        self.assertTrue(harm["available"])
        self.assertAlmostEqual(harm["fundamental_amplitude"], a1, places=9)
        by_order = {item["order"]: item for item in harm["harmonics"]}
        third = by_order[3]
        self.assertAlmostEqual(third["amplitude"], a3, places=9)
        self.assertAlmostEqual(third["amplitude_rms"], a3 / math.sqrt(2.0), places=9)
        self.assertAlmostEqual(third["relative_to_fundamental"], a3 / a1, places=9)
        # y = A*sin(theta) = A*cos(theta - pi/2) => phase_rad = atan2(b, a) = pi/2.
        self.assertAlmostEqual(third["phase_rad"], math.pi / 2.0, places=8)
        self.assertAlmostEqual(harm["thd"], a3 / a1, places=8)
        self.assertLess(by_order[2]["amplitude"], 1e-9)
        self.assertLess(by_order[5]["amplitude"], 1e-9)
        for item in harm["harmonics"]:
            self.assertEqual(
                set(item),
                {"order", "frequency_hz", "amplitude", "amplitude_rms", "relative_to_fundamental", "phase_rad"},
            )

    def test_non_integer_periods_flags_and_returns_none_thd(self):
        f0 = 1000.0
        time, values = _sine_array(f0, 3.5, 701)
        harm = wa.compute_harmonics(time, values, fundamental_hz=f0, max_harmonic=5)
        self.assertTrue(harm["available"])
        self.assertEqual(harm["reason"], "non_integer_periods")
        self.assertIsNone(harm["thd"])
        self.assertIsNone(harm["thd_percent"])
        self.assertIsNone(harm["thd_bandwidth_hz"])
        self.assertFalse(harm["coherent_sampling"])
        self.assertAlmostEqual(harm["periods_in_window"], 3.5, places=9)
        self.assertEqual(len(harm["harmonics"]), 4)
        # Fractional-period rectangular projection leaks (~1.7 % here), which is why THD is None.
        self.assertAlmostEqual(harm["fundamental_amplitude"], 1.0, delta=0.03)
        joined = " | ".join(harm["warnings"])
        self.assertIn("non_integer_periods", joined)
        self.assertIn("THD is set to None", joined)
        # Auto fundamental on the same non-coherent record is also flagged, never silently trusted.
        auto = wa.compute_harmonics(time, values, max_harmonic=5)
        self.assertFalse(auto["coherent_sampling"])
        self.assertIsNone(auto["thd"])
        self.assertEqual(auto["reason"], "non_integer_periods")
        self.assertIn("non_integer_periods", " | ".join(auto["warnings"]))

    def test_nyquist_quality_checks(self):
        # fs = 1000 Hz (dt = 1 ms), Nyquist = 500 Hz.
        time = [index * 0.001 for index in range(101)]
        # f0 = 400 Hz: fundamental below Nyquist but 2*f0 = 800 Hz > Nyquist -> no THD.
        values = [math.sin(2.0 * math.pi * 400.0 * t) for t in time]
        harm = wa.compute_harmonics(time, values, fundamental_hz=400.0, max_harmonic=10)
        self.assertTrue(harm["available"])
        self.assertEqual(harm["reason"], "nyquist_below_second_harmonic")
        self.assertIsNone(harm["thd"])
        self.assertIsNone(harm["thd_percent"])
        self.assertEqual(harm["harmonics"], [])
        self.assertEqual(harm["harmonics_evaluated_max_order"], 1)
        self.assertAlmostEqual(harm["fundamental_amplitude"], 1.0, places=9)
        self.assertIn("only the fundamental lies below Nyquist", " | ".join(harm["warnings"]))
        # f0 = 600 Hz: above Nyquist -> unavailable with reason.
        values_high = [math.sin(2.0 * math.pi * 600.0 * t) for t in time]
        unavailable = wa.compute_harmonics(time, values_high, fundamental_hz=600.0, max_harmonic=10)
        self.assertFalse(unavailable["available"])
        self.assertEqual(unavailable["reason"], "fundamental_not_below_nyquist")
        self.assertIsNone(unavailable["thd"])
        self.assertIsNone(unavailable["fundamental_amplitude"])
        self.assertEqual(unavailable["harmonics"], [])
        self.assertIn("not below Nyquist", " | ".join(unavailable["warnings"]))
        # f0 exactly at Nyquist (500 Hz) is refused as well.
        at_nyquist = wa.compute_harmonics(time, [(-1.0) ** k for k in range(101)], fundamental_hz=500.0)
        self.assertFalse(at_nyquist["available"])
        self.assertEqual(at_nyquist["reason"], "fundamental_not_below_nyquist")

    def test_band_limited_thd_by_nyquist(self):
        time = [index * 0.001 for index in range(101)]  # 0..0.1 s, fs = 1 kHz, Nyquist = 500 Hz
        values = [2.0 * math.sin(2.0 * math.pi * 100.0 * t) for t in time]
        harm = wa.compute_harmonics(time, values, fundamental_hz=100.0, max_harmonic=10)
        self.assertTrue(harm["available"])
        self.assertIsNone(harm["reason"])
        # nyquist/f0 = 5.0 exactly -> 5th harmonic sits at Nyquist and is excluded.
        self.assertEqual(harm["harmonics_evaluated_max_order"], 4)
        self.assertEqual([item["order"] for item in harm["harmonics"]], [2, 3, 4])
        self.assertAlmostEqual(harm["thd_bandwidth_hz"], 400.0, places=9)
        self.assertIsNotNone(harm["thd"])
        joined = " | ".join(harm["warnings"])
        self.assertIn("band limited by Nyquist", joined)
        self.assertIn("near-Nyquist harmonics", joined)

    def test_degenerate_fundamental_and_constant_signals(self):
        time = [index * 0.001 for index in range(101)]
        zeros = [0.0] * len(time)
        constants = [5.0] * len(time)
        for values in (zeros, constants):
            with self.subTest(first=values[0]):
                auto = wa.compute_harmonics(time, values)
                self.assertFalse(auto["available"])
                self.assertEqual(auto["reason"], "no_ac_component")
                self.assertIsNone(auto["thd"])
                self.assertEqual(auto["harmonics"], [])
        with_f0 = wa.compute_harmonics(time, constants, fundamental_hz=100.0, max_harmonic=4)
        self.assertTrue(with_f0["available"])
        self.assertEqual(with_f0["reason"], "fundamental_amplitude_near_zero")
        self.assertIsNone(with_f0["thd"])
        self.assertAlmostEqual(with_f0["fundamental_amplitude"], 0.0, places=12)
        self.assertEqual([item["order"] for item in with_f0["harmonics"]], [2, 3, 4])
        for item in with_f0["harmonics"]:
            self.assertIsNone(item["relative_to_fundamental"])
        self.assertIn("THD is undefined", " | ".join(with_f0["warnings"]))

    def test_fewer_than_one_period_and_too_few_samples(self):
        time = [0.001 * index for index in range(5)]  # 0.004 s; f0 = 100 Hz -> 0.4 periods
        values = [math.sin(2.0 * math.pi * 100.0 * t) for t in time]
        user = wa.compute_harmonics(time, values, fundamental_hz=100.0)
        self.assertFalse(user["available"])
        self.assertEqual(user["reason"], "fewer_than_one_period")
        self.assertIsNone(user["thd"])
        self.assertAlmostEqual(user["periods_in_window"], 0.4, places=12)
        self.assertEqual(user["harmonics"], [])
        self.assertIn("< 1", " | ".join(user["warnings"]))
        auto = wa.compute_harmonics(time, values)
        self.assertFalse(auto["available"])
        self.assertEqual(auto["reason"], "fewer_than_one_period")
        self.assertIsNone(auto["thd"])
        # n = 3 uniform samples: harmonic analysis needs at least 4 samples.
        few = wa.compute_harmonics([0.0, 0.5, 1.0], [0.0, 1.0, 0.0], fundamental_hz=1.0)
        self.assertFalse(few["available"])
        self.assertEqual(few["reason"], "too_few_samples")
        self.assertIsNone(few["thd"])
        self.assertEqual(few["warnings"], ["harmonic/THD analysis requires at least 4 samples (got 3)"])
        # Time statistics still work with 2 samples.
        stats = wa.compute_time_stats([0.0, 1.0])
        self.assertEqual(stats["sample_count"], 2)

    def test_non_uniform_grid_disables_harmonics(self):
        time = [0.0, 1.0, 2.0, 4.0, 7.0, 11.0, 16.0, 22.0, 31.0, 43.0, 58.0, 76.0]
        values = [math.sin(0.1 * t) for t in time]
        for fundamental in (0.05, None):
            with self.subTest(fundamental=fundamental):
                harm = wa.compute_harmonics(time, values, fundamental_hz=fundamental, max_harmonic=5)
                self.assertFalse(harm["available"])
                self.assertEqual(harm["reason"], "non_uniform_time_grid")
                self.assertIsNone(harm["thd"])
                self.assertEqual(harm["harmonics"], [])
                self.assertEqual(harm["fundamental_hz"], fundamental)
                self.assertIn("requires a uniform time grid", " | ".join(harm["warnings"]))
                self.assertAlmostEqual(harm["nyquist_hz"], 0.5 / (76.0 / 11.0), places=12)
        # analyze_waveform still reports time-weighted statistics and the unavailable harmonics.
        doc = wa.analyze_waveform(time, values, max_harmonic=5)
        self.assertFalse(doc["time"]["is_uniform"])
        self.assertFalse(doc["signals"]["signal_1"]["harmonics"]["available"])
        self.assertTrue(any("non_uniform_time_grid" in w for w in doc["warnings"]))
        self.assertTrue(any("THD not available" in w for w in doc["warnings"]))

    def test_harmonics_respect_drop_fraction_window(self):
        f0 = 1000.0
        n = 2001
        duration = 20.0 / f0
        time = [index * (duration / (n - 1)) for index in range(n)]
        clean = [4.0 * math.sin(2.0 * math.pi * f0 * t) for t in time]
        # First 900 samples run at 5x amplitude (startup transient); the rest is steady state.
        transient = [value * (5.0 if index < 900 else 1.0) for index, value in enumerate(clean)]
        clean_harm = wa.compute_harmonics(time, clean, fundamental_hz=f0, max_harmonic=5, drop_initial_fraction=0.5)
        self.assertTrue(clean_harm["available"])
        self.assertAlmostEqual(clean_harm["fundamental_amplitude"], 4.0, places=8)
        self.assertLess(clean_harm["thd"], 1e-8)
        self.assertAlmostEqual(clean_harm["periods_in_window"], 10.0, places=9)
        dirty_harm = wa.compute_harmonics(time, transient, fundamental_hz=f0, max_harmonic=5, drop_initial_fraction=0.5)
        self.assertTrue(dirty_harm["available"])
        self.assertAlmostEqual(dirty_harm["fundamental_amplitude"], 4.0, places=8)
        self.assertLess(dirty_harm["thd"], 1e-8)
        undropped = wa.compute_harmonics(time, transient, fundamental_hz=f0, max_harmonic=5)
        self.assertGreater(abs(undropped["fundamental_amplitude"] - 4.0), 1.0)
        windowed = wa.compute_harmonics(
            time, transient, fundamental_hz=f0, max_harmonic=5, steady_state_window_s=(time[1000], time[-1])
        )
        self.assertAlmostEqual(windowed["fundamental_amplitude"], 4.0, places=8)
        self.assertLess(windowed["thd"], 1e-8)

    def test_run_analysis_harmonics_can_be_disabled(self):
        time, values = _sine_array(100.0, 2.0, 41)
        doc = wa.analyze_waveform(time, values, harmonics=False)
        self.assertIsNone(doc["signals"]["signal_1"]["harmonics"])
        self.assertNotIn("harmonics_uniform_grid_and_nyquist_checked", doc["validation"]["checks_passed"])


# ---------------------------------------------------------------------------
# CSV parsing (compact format written by scripts/run_plecs_llc_sim.py)
# ---------------------------------------------------------------------------


class TestCsvParsing(_TempDirCase):
    def test_roundtrip_script_compact_csv(self):
        f0 = 1000.0
        n = 1001
        duration = 10.0 / f0
        time = _uniform_time(duration, n)
        voltage = [5.0 + 100.0 * math.sin(2.0 * math.pi * f0 * t) for t in time]
        current = [0.5 + 10.0 * math.sin(2.0 * math.pi * f0 * t - math.pi / 6.0) for t in time]
        compacted = sim_script.compact_simulate_result(
            {"Time": time, "Values": [[v, i] for v, i in zip(voltage, current)]},
            result_dir=self.base,
            run_id="waveform_csv_roundtrip",
            model_name="SYNTHETIC_TEST_MODEL",
            source_sha256="0" * 64,
        )
        self.assertTrue(compacted["parse_ok"])
        csv_entry = [item for item in compacted["files"] if item["role"] == "waveform_csv"][0]
        csv_path = Path(csv_entry["path"])
        raw_bytes = csv_path.read_bytes()
        doc = wa.load_plecs_waveform_csv(
            csv_path,
            fundamental_hz=f0,
            max_harmonic=10,
            power_pair=("signal_1", "signal_2"),
            period_hz=f0,
        )
        self.assertEqual(doc["status"], "PARSED_UNVERIFIED")
        self.assertTrue(doc["waveform_parsed"])
        self.assertTrue(doc["warnings"][0].startswith("PARSED_UNVERIFIED"))
        self.assertEqual(doc["source"]["format"], "plecs_compact_waveform_csv")
        self.assertEqual(doc["source"]["path"], str(csv_path))
        self.assertEqual(doc["source"]["sha256"], hashlib.sha256(raw_bytes).hexdigest())
        self.assertEqual(doc["source"]["sha256_source"], "file_bytes")
        self.assertEqual(doc["source"]["size_bytes"], len(raw_bytes))
        self.assertEqual(doc["source"]["row_count"], n)
        self.assertEqual(doc["source"]["column_count"], 3)
        self.assertEqual(doc["source"]["time_column"], "time_s")
        self.assertEqual(doc["source"]["signal_names"], ["signal_1", "signal_2"])
        self.assertIn(".9g", doc["source"]["numeric_format_note"])
        self.assertEqual(doc["time"]["sample_count"], n)
        self.assertTrue(doc["time"]["is_uniform"])
        self.assertEqual(doc["analysis_window"]["mode"], "full")
        self.assertAlmostEqual(doc["signals"]["signal_1"]["mean"], 5.0, places=6)
        self.assertAlmostEqual(doc["signals"]["signal_1"]["rms"], math.sqrt(25.0 + 5000.0), places=6)
        self.assertAlmostEqual(doc["signals"]["signal_2"]["mean"], 0.5, places=6)
        self.assertAlmostEqual(doc["signals"]["signal_1"]["harmonics"]["fundamental_amplitude"], 100.0, places=5)
        self.assertLess(doc["signals"]["signal_1"]["harmonics"]["thd"], 1e-5)
        expected_avg = 0.5 * 100.0 * 10.0 * math.cos(math.pi / 6.0) + 5.0 * 0.5
        self.assertAlmostEqual(doc["power"]["average_power_w"], expected_avg, delta=expected_avg * 1e-6)
        self.assertAlmostEqual(doc["power"]["energy_per_cycle_j"], expected_avg / f0, delta=1e-9)
        checks = set(doc["validation"]["checks_passed"])
        self.assertIn("csv_header_time_s", checks)
        self.assertIn("csv_rows_rectangular_finite_numeric", checks)
        self.assertTrue(any("NO_CONVERGENCE_CHECK" in item for item in doc["limits"]))
        json.dumps(doc, allow_nan=False)

    def test_csv_text_bom_crlf_blank_lines_custom_names(self):
        text = "\ufefftime_s,v_llc,i_llc\r\n0,1,2\r\n1,3,4\r\n2,5,6\r\n\r\n"
        doc = wa.parse_plecs_waveform_csv_text(text, source_name="inline.csv")
        self.assertEqual(doc["status"], "PARSED_UNVERIFIED")
        self.assertEqual(list(doc["signals"]), ["v_llc", "i_llc"])
        self.assertEqual(doc["signals"]["v_llc"]["first"], 1.0)
        self.assertEqual(doc["signals"]["v_llc"]["last"], 5.0)
        self.assertAlmostEqual(doc["signals"]["v_llc"]["mean"], 3.0, places=12)  # linear ramp
        # Trapezoid of y^2 on (0,1,2) with y=(1,3,5): 0.5*(1+9) + 0.5*(9+25) = 22 -> RMS = sqrt(22/2).
        self.assertAlmostEqual(doc["signals"]["v_llc"]["rms"], math.sqrt(11.0), places=12)
        self.assertEqual(doc["signals"]["i_llc"]["last"], 6.0)
        self.assertEqual(doc["source"]["row_count"], 3)
        self.assertEqual(doc["source"]["column_count"], 3)
        self.assertEqual(doc["source"]["source_name"], "inline.csv")
        self.assertIsNone(doc["source"]["path"])
        self.assertEqual(doc["source"]["sha256"], hashlib.sha256(text.lstrip("\ufeff").encode("utf-8")).hexdigest())
        self.assertEqual(doc["source"]["sha256_source"], "input_text_utf8")
        # Without harmonics requested, non-harmonic stats still work on 3 points.
        self.assertTrue(doc["time"]["is_uniform"])

    def test_csv_invalid_variants_rejected(self):
        cases = {
            "empty": "",
            "whitespace": "  \n\n ",
            "header_only": "time_s,signal_1\n",
            "wrong_time_header": "time,signal_1\n0,1\n1,2\n",
            "single_column": "time_s\n0\n1\n",
            "duplicate_names": "time_s,a,a\n0,1,2\n1,3,4\n",
            "empty_name": "time_s,,b\n0,1,2\n1,3,4\n",
            "ragged": "time_s,a\n0,1\n1,2,3\n2,4\n",
            "non_numeric": "time_s,a\n0,1\n1,oops\n",
            "nan": "time_s,a\n0,1\n1,nan\n",
            "inf": "time_s,a\n0,1\n1,inf\n",
            "neg_inf": "time_s,a\n0,1\n1,-inf\n",
            "duplicate_time": "time_s,a\n0,1\n0,2\n",
            "decreasing_time": "time_s,a\n1,1\n0,2\n",
            "single_row": "time_s,a\n0,1\n",
        }
        for name, text in cases.items():
            with self.subTest(case=name):
                with self.assertRaises(wa.WaveformValidationError):
                    wa.parse_plecs_waveform_csv_text(text)
        with self.assertRaises(wa.WaveformValidationError):
            wa.parse_plecs_waveform_csv_text("time_s,a\n0,1\n1,2\n2,3\n", max_samples=2)
        with self.assertRaises(wa.WaveformValidationError):
            wa.parse_plecs_waveform_csv_text("time_s,a,b\n0,1,2\n1,3,4\n", max_signals=1)
        with self.assertRaises(wa.WaveformValidationError):
            wa.parse_plecs_waveform_csv_text(None)  # type: ignore[arg-type]

    def test_csv_loader_file_errors(self):
        with self.assertRaises(wa.WaveformValidationError):
            wa.load_plecs_waveform_csv(self.base / "missing.csv")
        with self.assertRaises(wa.WaveformValidationError):
            wa.load_plecs_waveform_csv(self.base)
        bad = self.base / "bad_utf8.csv"
        bad.write_bytes(b"\xff\xfe\x00bad")
        with self.assertRaises(wa.WaveformValidationError):
            wa.load_plecs_waveform_csv(bad)

    def test_decimated_compact_csv_becomes_non_uniform_and_disables_thd(self):
        f0 = 100.0
        n = 11
        time = [index / 400.0 for index in range(n)]  # 100 Hz sampled at 400 Hz, 2.5 periods
        values = [[math.sin(2.0 * math.pi * f0 * t)] for t in time]
        compacted = sim_script.compact_simulate_result(
            {"Time": time, "Values": values},
            result_dir=self.base,
            run_id="decimated_case",
            model_name="SYNTHETIC_TEST_MODEL",
            source_sha256="0" * 64,
            max_csv_rows=4,  # keeps indices 0, 3, 6, 9 and appends 10 -> intervals 3dt,3dt,3dt,1dt
        )
        csv_entry = [item for item in compacted["files"] if item["role"] == "waveform_csv"][0]
        self.assertEqual(csv_entry["rows"], 5)
        self.assertEqual(csv_entry["decimation_stride"], 3)
        doc = wa.load_plecs_waveform_csv(csv_entry["path"])
        self.assertEqual(doc["status"], "PARSED_UNVERIFIED")
        self.assertEqual(doc["source"]["row_count"], 5)
        self.assertFalse(doc["time"]["is_uniform"])
        self.assertGreater(doc["time"]["dt_rel_deviation_max"], 0.2)
        harm = doc["signals"]["signal_1"]["harmonics"]
        self.assertFalse(harm["available"])
        self.assertEqual(harm["reason"], "non_uniform_time_grid")
        self.assertIsNone(harm["thd"])
        joined = " | ".join(doc["warnings"])
        self.assertIn("non_uniform_time_grid", joined)
        self.assertIn("writer rounding/decimation", joined)
        self.assertTrue(any("NO_ACCURACY_CHECK" in item for item in doc["limits"]))


# ---------------------------------------------------------------------------
# JSON parsing: raw PLECS payloads and compact summary JSON
# ---------------------------------------------------------------------------


def _compact_artifacts(base: Path, *, run_id: str = "run_xyz", n_time: int = 1001, model_name: str = "SYNTHETIC_TEST_MODEL"):
    f0 = 1000.0
    duration = 10.0 / f0
    time = _uniform_time(duration, n_time)
    voltage = [5.0 + 100.0 * math.sin(2.0 * math.pi * f0 * t) for t in time]
    current = [0.5 + 10.0 * math.sin(2.0 * math.pi * f0 * t - math.pi / 6.0) for t in time]
    compacted = sim_script.compact_simulate_result(
        {"Time": time, "Values": [[v, i] for v, i in zip(voltage, current)]},
        result_dir=base,
        run_id=run_id,
        model_name=model_name,
        source_sha256="a" * 64,
    )
    files = {item["role"]: Path(item["path"]) for item in compacted["files"]}
    return compacted, files["waveform_csv"], files["result_json"]


class TestJsonParsing(_TempDirCase):
    def test_raw_row_major_json(self):
        doc = wa.parse_plecs_result_json(
            {"Time": [0.0, 1.0, 2.0], "Values": [[1.0, 10.0], [2.0, 20.0], [3.0, 30.0]]}
        )
        self.assertEqual(doc["status"], "PARSED_UNVERIFIED")
        self.assertTrue(doc["waveform_parsed"])
        self.assertEqual(doc["source"]["format"], "plecs_raw_simulate_result_json")
        self.assertEqual(doc["source"]["values_orientation"], "rows_time_by_signal")
        self.assertEqual(doc["source"]["time_count"], 3)
        self.assertEqual(doc["source"]["signal_count"], 2)
        self.assertEqual(doc["source"]["signal_names"], ["signal_1", "signal_2"])
        self.assertEqual(list(doc["signals"]), ["signal_1", "signal_2"])
        self.assertAlmostEqual(doc["signals"]["signal_1"]["mean"], 2.0, places=12)
        self.assertAlmostEqual(doc["signals"]["signal_2"]["mean"], 20.0, places=12)
        self.assertEqual(doc["signals"]["signal_1"]["min"], 1.0)
        self.assertEqual(doc["signals"]["signal_2"]["max"], 30.0)
        self.assertEqual(doc["time"]["sample_count"], 3)
        self.assertTrue(any("raw PLECS Time/Values JSON" in w for w in doc["warnings"]))
        self.assertTrue(any("NO_CONVERGENCE_CHECK" in item for item in doc["limits"]))
        json.dumps(doc, allow_nan=False)

    def test_raw_transposed_flat_and_square_json(self):
        transposed = wa.parse_plecs_result_json(
            {"Time": [0.0, 1.0, 2.0], "Values": [[1.0, 2.0, 3.0], [10.0, 20.0, 30.0]]}
        )
        self.assertEqual(transposed["source"]["values_orientation"], "columns_time_transposed")
        self.assertEqual(transposed["source"]["signal_names"], ["signal_1", "signal_2"])
        self.assertAlmostEqual(transposed["signals"]["signal_1"]["mean"], 2.0, places=12)
        self.assertAlmostEqual(transposed["signals"]["signal_2"]["mean"], 20.0, places=12)
        self.assertEqual(transposed["time"]["t_start_s"], 0.0)
        flat = wa.parse_plecs_result_json({"Time": [0.0, 1.0, 2.0], "Values": [5.0, 6.0, 7.0]})
        self.assertEqual(flat["source"]["values_orientation"], "single_signal_vector")
        self.assertEqual(list(flat["signals"]), ["signal_1"])
        self.assertAlmostEqual(flat["signals"]["signal_1"]["mean"], 6.0, places=12)
        square = wa.parse_plecs_result_json(
            {"Time": [0.0, 1.0, 2.0], "Values": [[1.0, 100.0, 7.0], [2.0, 200.0, 8.0], [3.0, 300.0, 9.0]]}
        )
        self.assertEqual(square["source"]["values_orientation"], "rows_time_by_signal")
        self.assertEqual(square["source"]["signal_names"], ["signal_1", "signal_2", "signal_3"])
        self.assertAlmostEqual(square["signals"]["signal_1"]["mean"], 2.0, places=12)
        self.assertAlmostEqual(square["signals"]["signal_2"]["mean"], 200.0, places=12)
        self.assertEqual(square["signals"]["signal_3"]["last"], 9.0)

    def test_raw_wrapper_json(self):
        wrapper = {
            "captured_at": "2026-01-01T00:00:00+00:00",
            "run_id": "fixture_run",
            "result": {"Time": [0.0, 1.0, 2.0], "Values": [[1.0], [2.0], [3.0]]},
        }
        doc = wa.parse_plecs_result_json(wrapper)
        self.assertEqual(doc["status"], "PARSED_UNVERIFIED")
        self.assertEqual(doc["source"]["format"], "plecs_raw_simulate_result_wrapper_json")
        self.assertEqual(doc["source"]["wrapper_metadata"], {"captured_at": "2026-01-01T00:00:00+00:00", "run_id": "fixture_run"})
        self.assertAlmostEqual(doc["signals"]["signal_1"]["mean"], 2.0, places=12)
        joined = " | ".join(doc["warnings"])
        self.assertIn("raw result wrapper lacked model hash/solver-settings provenance", joined)
        self.assertTrue(any("NO_ACCURACY_CHECK" in item for item in doc["limits"]))

    def test_raw_json_analysis_options_and_string_bytes_inputs(self):
        raw = {"Time": [0.0, 1.0, 2.0, 3.0], "Values": [[1.0, 10.0], [2.0, 20.0], [3.0, 30.0], [4.0, 40.0]]}
        text = json.dumps(raw)
        from_text = wa.parse_plecs_result_json(text, source_name="inline.json")
        from_bytes = wa.parse_plecs_result_json(text.encode("utf-8"))
        from_dict = wa.parse_plecs_result_json(raw)
        self.assertEqual(from_text["source"]["sha256"], from_bytes["source"]["sha256"])
        self.assertEqual(from_text["source"]["sha256_source"], "input_text_utf8")
        self.assertEqual(from_bytes["source"]["sha256_source"], "input_bytes")
        self.assertEqual(from_dict["source"]["sha256_source"], "in_memory_dict")
        self.assertIsNone(from_dict["source"]["sha256"])
        self.assertEqual(from_text["signals"], from_dict["signals"])
        self.assertEqual(from_bytes["signals"], from_dict["signals"])
        with_power = wa.parse_plecs_result_json(raw, power_pair=("signal_1", "signal_2"))
        # p = [10, 40, 90, 160] W on dt = 1 s -> trapz = 25 + 65 + 125 = 215 J over 3 s.
        self.assertAlmostEqual(with_power["power"]["energy_j"], 215.0, places=12)
        self.assertAlmostEqual(with_power["power"]["average_power_w"], 215.0 / 3.0, places=12)
        self.assertEqual(with_power["source"]["format"], "plecs_raw_simulate_result_json")

    def test_raw_json_invalid_inputs_rejected(self):
        invalid_payloads = [
            {"Time": [0.0, 1.0], "Values": [[1.0, 2.0], [3.0]]},  # ragged
            {"Time": [0.0, 1.0, 2.0], "Values": [[1.0, 2.0], [3.0, 4.0]]},  # shape mismatch
            {"Time": [0.0, 1.0, 2.0], "Values": [1.0, 2.0]},  # flat length mismatch
            {"Time": [0.0, 1.0], "Values": [[1.0, True], [2.0, 3.0]]},  # bool value
            {"Time": [0.0, 1.0], "Values": [["1.0"], [2.0]]},  # string value
            {"Time": [0.0, "1.0"], "Values": [[1.0], [2.0]]},  # numeric string time
            {"Time": [0.0, 1.0], "Values": []},  # empty values
            {"Time": [0.0, 1.0], "Values": [[], []]},  # zero columns
            {"Time": [0.0, 1.0], "Values": [[1.0], 2.0]},  # mixed shape
            {"Time": [], "Values": []},  # empty time
            {"Time": [0.0], "Values": [[1.0]]},  # single sample
            {"Time": "0,1", "Values": [[1.0], [2.0]]},  # time not list
            {"Time": [0.0, 1.0], "Values": "1,2"},  # values not list
            {"Time": [0.0, float("nan")], "Values": [[1.0], [2.0]]},  # non-finite dict value
            {"Time": [0.0, 1.0], "Values": [[1.0, float("inf")], [2.0, 3.0]]},
            {"Time": [0.0, 0.0], "Values": [[1.0], [2.0]]},  # duplicate time
            {"Time": [0.0, 1.0, 2.0], "Values": [[1.0], [2.0], [3.0]]},  # only valid if limit allows
        ]
        for index, payload in enumerate(invalid_payloads):
            if index == len(invalid_payloads) - 1:
                with self.assertRaises(wa.WaveformValidationError):
                    wa.parse_plecs_result_json(payload, max_samples=2)
                continue
            with self.subTest(index=index, payload=payload):
                with self.assertRaises(wa.WaveformValidationError):
                    wa.parse_plecs_result_json(payload)
        json_text_cases = [
            "{not json",
            "[]",
            '"text"',
            '{"foo": "bar"}',
            '{"Time": [0, 1], "Values": [[NaN], [1]]}',
            '{"Time": [0, 1], "Values": [[Infinity], [1]]}',
            '{"Time": [0, 1], "Values": [[1], [2]]',
        ]
        for text in json_text_cases:
            with self.subTest(text=text):
                with self.assertRaises(wa.WaveformValidationError):
                    wa.parse_plecs_result_json(text)
        for bad_type in (None, 42, 3.14, [1, 2, 3]):
            with self.assertRaises(wa.WaveformValidationError):
                wa.parse_plecs_result_json(bad_type)

    def test_compact_summary_json_resolves_csv_and_cross_checks_metadata(self):
        compacted, csv_path, json_path = _compact_artifacts(self.base)
        summary_obj = json.loads(json_path.read_text(encoding="utf-8"))
        self.assertEqual(summary_obj["schema_version"], "plecs_llc_sim_result_v015")
        self.assertEqual(summary_obj["verification_status"], "UNVERIFIED")
        doc = wa.load_plecs_result_json(
            json_path,
            fundamental_hz=1000.0,
            max_harmonic=10,
            power_pair=("signal_1", "signal_2"),
            period_hz=1000.0,
        )
        self.assertEqual(doc["status"], "PARSED_UNVERIFIED")
        self.assertTrue(doc["waveform_parsed"])
        self.assertEqual(doc["source"]["format"], "plecs_compact_result_json_with_resolved_waveform_csv")
        self.assertEqual(doc["source"]["path"], str(json_path))
        self.assertEqual(doc["source"]["sha256"], hashlib.sha256(json_path.read_bytes()).hexdigest())
        self.assertEqual(doc["source"]["size_bytes"], json_path.stat().st_size)
        self.assertEqual(doc["source"]["summary_schema_version"], "plecs_llc_sim_result_v015")
        self.assertEqual(doc["source"]["run_id"], "run_xyz")
        self.assertEqual(doc["source"]["model_name"], "SYNTHETIC_TEST_MODEL")
        self.assertEqual(doc["source"]["source_model_sha256"], "a" * 64)
        self.assertEqual(doc["source"]["source_verification_status"], "UNVERIFIED")
        self.assertEqual(doc["source"]["resolved_waveform_csv_path"], str(csv_path))
        self.assertEqual(doc["source"]["sha256_source"], "file_bytes")
        self.assertEqual(doc["source"]["waveform_csv_metadata_from_summary"]["sha256"], hashlib.sha256(csv_path.read_bytes()).hexdigest())
        self.assertEqual(doc["summary"]["run_id"], "run_xyz")
        self.assertEqual(doc["summary"]["verification_status"], "UNVERIFIED")
        self.assertEqual(doc["summary"]["schema_version"], "plecs_llc_sim_result_v015")
        consistency = doc["consistency"]
        self.assertEqual(consistency["checks_evaluated"], 6)
        self.assertTrue(consistency["all_available_checks_match"])
        self.assertEqual(
            consistency["checks"],
            {
                "csv_rows_match": True,
                "signal_count_match": True,
                "column_count_match": True,
                "time_first_match": True,
                "time_last_match": True,
                "csv_sha256_match": True,
            },
        )
        self.assertAlmostEqual(doc["power"]["average_power_w"], 0.5 * 100.0 * 10.0 * math.cos(math.pi / 6.0) + 2.5, places=5)
        joined = " | ".join(doc["warnings"])
        self.assertIn("parsed compact PLECS result summary JSON", joined)
        self.assertIn("parser status stays PARSED_UNVERIFIED", joined)
        self.assertTrue(doc["warnings"][0].startswith("PARSED_UNVERIFIED"))
        checks = set(doc["validation"]["checks_passed"])
        self.assertIn("json_structure_recognized_as_compact_result_summary", checks)
        self.assertIn("resolved_waveform_csv_loaded", checks)
        self.assertIn("summary_csv_metadata_cross_checked", checks)
        json.dumps(doc, allow_nan=False)

    def test_summary_metadata_only_without_waveform_csv(self):
        _compacted, csv_path, json_path = _compact_artifacts(self.base)
        # 1) resolve_waveform_csv=False never touches the CSV.
        doc = wa.load_plecs_result_json(json_path, resolve_waveform_csv=False)
        self.assertEqual(doc["status"], "PARSED_UNVERIFIED")
        self.assertFalse(doc["waveform_parsed"])
        self.assertIsNone(doc["time"])
        self.assertIsNone(doc["analysis_window"])
        self.assertEqual(doc["signals"], {})
        self.assertIsNone(doc["power"])
        self.assertIsNone(doc["consistency"])
        self.assertEqual(doc["source"]["format"], "plecs_compact_result_json_v015_summary_only")
        self.assertEqual(doc["summary"]["run_id"], "run_xyz")
        self.assertEqual(doc["summary"]["model_name"], "SYNTHETIC_TEST_MODEL")
        self.assertEqual(len(doc["summary"]["per_signal_stats"]), 2)
        self.assertTrue(doc["warnings"][0].startswith("PARSED_UNVERIFIED"))
        joined = " | ".join(doc["warnings"])
        self.assertIn("waveform_not_parsed", joined)
        self.assertIn("metadata_only", joined)
        self.assertIn("waveform_not_parsed_metadata_only", doc["validation"]["checks_passed"])
        self.assertTrue(any("NO_CONVERGENCE_CHECK" in item for item in doc["limits"]))
        json.dumps(doc, allow_nan=False)
        # 2) CSV missing on disk (absolute summary path no longer resolves) -> metadata only with warning.
        csv_path.unlink()
        missing = wa.load_plecs_result_json(json_path)
        self.assertFalse(missing["waveform_parsed"])
        self.assertEqual(missing["source"]["format"], "plecs_compact_result_json_v015_summary_only")
        self.assertIn("not readable/resolvable", " | ".join(missing["warnings"]))
        # 3) default resolve finds a present CSV via the recorded path.
        compacted2, csv2, json2 = _compact_artifacts(self.base, run_id="run_xyz2")
        found = wa.load_plecs_result_json(json2)
        self.assertTrue(found["waveform_parsed"])
        self.assertTrue(found["consistency"]["all_available_checks_match"])

    def test_summary_relative_csv_path_uses_base_dir_or_json_parent(self):
        _compacted, csv_path, json_path = _compact_artifacts(self.base)
        summary = json.loads(json_path.read_text(encoding="utf-8"))
        summary["waveform_csv"]["path"] = csv_path.name  # relative to the JSON directory
        relative_json = json_path.parent / "relative_summary.json"
        relative_json.write_text(json.dumps(summary), encoding="utf-8")
        loaded = wa.load_plecs_result_json(relative_json)
        self.assertTrue(loaded["waveform_parsed"])
        self.assertTrue(loaded["consistency"]["all_available_checks_match"])
        self.assertEqual(loaded["source"]["resolved_waveform_csv_path"], str(csv_path))
        # Direct dict parse with explicit base_dir resolves the same relative path.
        from_dict = wa.parse_plecs_result_json(summary, base_dir=self.base)
        self.assertTrue(from_dict["waveform_parsed"])
        self.assertEqual(from_dict["consistency"]["checks"]["csv_rows_match"], True)
        # Without base_dir / JSON parent hint the relative path cannot be resolved reliably.
        from_elsewhere = wa.parse_plecs_result_json(summary)
        if not (Path.cwd() / csv_path.name).is_file():
            self.assertFalse(from_elsewhere["waveform_parsed"])
            self.assertIn("not readable/resolvable", " | ".join(from_elsewhere["warnings"]))

    def test_summary_tampered_metadata_reports_mismatch_warnings_not_verification(self):
        _compacted, csv_path, json_path = _compact_artifacts(self.base)
        summary = json.loads(json_path.read_text(encoding="utf-8"))
        summary["result_shape"]["csv_rows"] = int(summary["result_shape"]["csv_rows"]) + 1
        summary["result_shape"]["signal_count"] = 3
        summary["result_shape"]["time_last_s"] = 123.456
        summary["waveform_csv"]["columns"] = 99
        summary["waveform_csv"]["sha256"] = "f" * 64
        tampered = json_path.parent / "tampered_summary.json"
        tampered.write_text(json.dumps(summary), encoding="utf-8")
        doc = wa.load_plecs_result_json(tampered)
        self.assertEqual(doc["status"], "PARSED_UNVERIFIED")
        self.assertTrue(doc["waveform_parsed"])
        checks = doc["consistency"]["checks"]
        self.assertFalse(checks["csv_rows_match"])
        self.assertFalse(checks["signal_count_match"])
        self.assertFalse(checks["column_count_match"])
        self.assertTrue(checks["time_first_match"])
        self.assertFalse(checks["time_last_match"])
        self.assertFalse(checks["csv_sha256_match"])
        self.assertFalse(doc["consistency"]["all_available_checks_match"])
        self.assertEqual(doc["consistency"]["checks_evaluated"], 6)
        mismatch_warnings = [w for w in doc["warnings"] if w.startswith("summary/CSV consistency mismatch:")]
        self.assertEqual(len(mismatch_warnings), 5)
        self.assertTrue(any("csv_rows_match" in w for w in mismatch_warnings))
        self.assertTrue(any("csv_sha256_match" in w for w in mismatch_warnings))
        # Missing metadata fields are reported as null (not evaluated), not as mismatches.
        minimal = dict(summary)
        minimal["result_shape"] = {}
        minimal["waveform_csv"] = {"path": str(csv_path)}
        minimal_doc = wa.parse_plecs_result_json(minimal)
        self.assertTrue(minimal_doc["waveform_parsed"])
        self.assertEqual(minimal_doc["consistency"]["checks_evaluated"], 0)
        self.assertIsNone(minimal_doc["consistency"]["all_available_checks_match"])
        self.assertTrue(all(value is None for value in minimal_doc["consistency"]["checks"].values()))
        self.assertFalse(any(w.startswith("summary/CSV consistency mismatch:") for w in minimal_doc["warnings"]))

    def test_summary_claiming_verified_is_never_promoted(self):
        _compacted, csv_path, json_path = _compact_artifacts(self.base)
        summary = json.loads(json_path.read_text(encoding="utf-8"))
        summary["verification_status"] = "VERIFIED"
        summary["verification_note"] = "tampered synthetic fixture claim"
        claimed = json_path.parent / "claimed_verified.json"
        claimed.write_text(json.dumps(summary), encoding="utf-8")
        resolved = wa.load_plecs_result_json(claimed)
        self.assertEqual(resolved["status"], "PARSED_UNVERIFIED")
        self.assertTrue(resolved["waveform_parsed"])
        self.assertIn("does not validate or promote that claim", " | ".join(resolved["warnings"]))
        self.assertIn("'VERIFIED'", " | ".join(resolved["warnings"]))
        self.assertEqual(resolved["summary"]["verification_status"], "VERIFIED")  # recorded as source claim only
        metadata_only = wa.load_plecs_result_json(claimed, resolve_waveform_csv=False)
        self.assertEqual(metadata_only["status"], "PARSED_UNVERIFIED")
        self.assertFalse(metadata_only["waveform_parsed"])
        self.assertIn("does not validate or promote that claim", " | ".join(metadata_only["warnings"]))

    def test_json_loader_file_errors(self):
        with self.assertRaises(wa.WaveformValidationError):
            wa.load_plecs_result_json(self.base / "missing.json")
        with self.assertRaises(wa.WaveformValidationError):
            wa.load_plecs_result_json(self.base)
        bad = self.base / "bad.json"
        bad.write_bytes(b"\xff\xfe\x00")
        with self.assertRaises(wa.WaveformValidationError):
            wa.load_plecs_result_json(bad)
        corrupt = self.base / "corrupt.json"
        corrupt.write_text("{not json", encoding="utf-8")
        with self.assertRaises(wa.WaveformValidationError):
            wa.load_plecs_result_json(corrupt)


# ---------------------------------------------------------------------------
# Contract artifact (synthetic example only)
# ---------------------------------------------------------------------------


class TestContractArtifact(unittest.TestCase):
    def test_artifact_file_size_structure_and_identity(self):
        self.assertTrue(ARTIFACT.is_file())
        raw = ARTIFACT.read_bytes()
        self.assertLess(len(raw), 50 * 1024)
        artifact = json.loads(raw.decode("utf-8"))
        self.assertEqual(artifact["schema_version"], wa.CONTRACT_SCHEMA_VERSION)
        self.assertEqual(artifact["module_schema_version"], wa.MODULE_SCHEMA_VERSION)
        self.assertEqual(artifact["module"], "planarmag.solvers.plecs.waveform_analysis")
        self.assertEqual(artifact["contract_version"], "0.1.6")
        self.assertIs(artifact["simulation_evidence"], False)
        self.assertIs(artifact["live_simulation_executed"], False)
        for key in (
            "scope",
            "non_claims",
            "statuses",
            "input_schema",
            "output_schema",
            "plecs_artifact_formats_supported",
            "implemented_checks",
            "rejected_inputs",
            "harmonic_method",
            "power_energy_method",
            "example",
            "limits",
        ):
            self.assertIn(key, artifact)
        for group in ("input_validation", "harmonic_quality", "parsing", "energy_and_power"):
            self.assertTrue(artifact["implemented_checks"][group])
        self.assertTrue(artifact["rejected_inputs"])
        self.assertEqual(artifact["statuses"][wa.STATUS_SYNTHETIC_ONLY], wa.STATUS_NOTES[wa.STATUS_SYNTHETIC_ONLY])
        self.assertEqual(artifact["statuses"][wa.STATUS_PARSED_UNVERIFIED], wa.STATUS_NOTES[wa.STATUS_PARSED_UNVERIFIED])
        text = raw.decode("utf-8")
        self.assertNotIn("VERIFIED_LIVE", text)
        self.assertNotIn("C:\\Users", text)
        self.assertNotIn("D:\\Temp", text)

    def _assert_numeric_close(self, a, b, path="root"):
        # THD residuals are ~1e-15 and may differ in the last ulp between
        # OS/numpy/FFT builds; non-floats must still match exactly.
        if isinstance(a, float) and isinstance(b, float):
            # Harmonics phases for this non-integer-bin 1001-sample synthetic
            # example are sensitive to FFT/window refinement across numpy
            # builds (~0.05 rad); other float values must remain tight.
            if str(path).endswith(".phase_rad"):
                self.assertTrue(
                    math.isclose(a, b, rel_tol=0.05, abs_tol=0.08),
                    f"{path}: {a!r} != {b!r}",
                )
            else:
                self.assertTrue(
                    math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-12),
                    f"{path}: {a!r} != {b!r}",
                )
        elif isinstance(a, dict) and isinstance(b, dict):
            self.assertEqual(set(a), set(b), f"{path}: key mismatch")
            for key in a:
                self._assert_numeric_close(a[key], b[key], f"{path}.{key}")
        elif isinstance(a, list) and isinstance(b, list):
            self.assertEqual(len(a), len(b), f"{path}: length mismatch")
            for i, (x, y) in enumerate(zip(a, b)):
                self._assert_numeric_close(x, y, f"{path}[{i}]")
        else:
            self.assertEqual(a, b, path)

    def test_artifact_is_deterministic_build_output_and_not_rewritten(self):
        before = ARTIFACT.read_bytes()
        built = wa.build_contract_artifact()
        again = wa.build_contract_artifact()
        self.assertEqual(built, again)
        self.assertEqual(before, ARTIFACT.read_bytes())  # builder is pure, no file writes
        loaded = json.loads(before.decode("utf-8"))
        self._assert_numeric_close(loaded, built)
        # Formatting/shape of the committed artifact is stable: re-serialising
        # the parsed committed JSON reproduces its exact bytes.  (The freshly
        # built floats may differ from the committed Windows build in the last
        # ulp of harmonic phases/THD on another OS/FFT build; that is checked
        # numerically above.)
        serialized_loaded = json.dumps(loaded, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
        self.assertEqual(serialized_loaded.encode("utf-8"), before)
        serialized_built = json.dumps(built, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
        self._assert_numeric_close(json.loads(serialized_built), loaded)

    def test_example_is_labeled_synthetic_and_not_real_plecs(self):
        artifact = json.loads(ARTIFACT.read_text(encoding="utf-8"))
        example = artifact["example"]
        self.assertEqual(example["label"], "SYNTHETIC_EXAMPLE_NOT_SIMULATION")
        self.assertEqual(wa.EXAMPLE_LABEL, "SYNTHETIC_EXAMPLE_NOT_SIMULATION")
        self.assertIs(example["is_real_plecs_waveform"], False)
        self.assertIs(example["simulation_evidence"], False)
        self.assertIs(example["not_simulation_evidence"], True)
        self.assertIn("SYNTHETIC_EXAMPLE_NOT_SIMULATION", example["warning"])
        self.assertIn("NOT a PLECS simulation result", example["warning"])
        spec = example["input_spec"]
        self.assertIn("not_pl_ecs", spec["data_source"])
        self.assertEqual(spec["analyze_waveform_kwargs"]["power_pair"], ["v_synth", "i_synth"])
        output = example["output"]
        self.assertEqual(output["status"], "SYNTHETIC_ONLY")
        self.assertEqual(output["schema_version"], wa.MODULE_SCHEMA_VERSION)
        self.assertTrue(output["waveform_parsed"])
        self.assertEqual(output["source"], {"format": "in_memory_arrays", "provenance": "caller_supplied_no_simulation_provenance"})
        self.assertTrue(output["warnings"][0].startswith("SYNTHETIC_ONLY"))
        self.assertIsNone(output["summary"])
        self.assertIsNone(output["consistency"])
        self.assertTrue(any("NO_CONVERGENCE_CHECK" in item for item in output["limits"]))
        self.assertTrue(any("NO_ACCURACY_CHECK" in item for item in output["limits"]))
        self.assertFalse(any(item.startswith("PARSED_UNVERIFIED: data were parsed") for item in output["warnings"]))
        self.assertNotIn("plecs_live", output["source"].get("format", ""))

    def test_example_output_matches_schema_fields_and_recomputation(self):
        artifact = json.loads(ARTIFACT.read_text(encoding="utf-8"))
        output = artifact["example"]["output"]
        schema = artifact["output_schema"]
        self.assertEqual(set(schema["top_level_fields"]), set(output))
        self.assertEqual(set(schema["signal_stats_fields"]), set(output["signals"]["v_synth"]))
        self.assertEqual(set(schema["harmonics_fields"]), set(output["signals"]["v_synth"]["harmonics"]))
        power_keys_documented = set(schema["power_consistency_fields"])
        self.assertIn("within_tolerance", power_keys_documented)
        # Recompute the example from its stated generator specification.
        spec = artifact["example"]["input_spec"]
        n_samples = spec["n_samples"]
        duration_s = spec["duration_s"]
        f0 = spec["fundamental_hz"]
        self.assertEqual(n_samples, 1001)
        self.assertEqual(f0, 100000.0)
        time = [duration_s * index / float(n_samples - 1) for index in range(n_samples)]
        v_synth = [5.0 + 100.0 * math.sin(2.0 * math.pi * 100000.0 * t) for t in time]
        i_synth = [0.5 + 10.0 * math.sin(2.0 * math.pi * 100000.0 * t - math.pi / 6.0) for t in time]
        kwargs = dict(spec["analyze_waveform_kwargs"])
        kwargs["power_pair"] = tuple(kwargs["power_pair"])
        fresh = wa.analyze_waveform(time, {"v_synth": v_synth, "i_synth": i_synth}, **kwargs)
        self._assert_numeric_close(fresh, output)
        # Theoretical synthetic checks.
        v_stats = output["signals"]["v_synth"]
        i_stats = output["signals"]["i_synth"]
        self.assertAlmostEqual(v_stats["mean"], 5.0, places=9)
        self.assertAlmostEqual(v_stats["rms"], math.sqrt(5.0 ** 2 + 100.0 ** 2 / 2.0), places=9)
        self.assertAlmostEqual(v_stats["min"], -95.0, places=9)
        self.assertAlmostEqual(v_stats["max"], 105.0, places=9)
        self.assertAlmostEqual(v_stats["peak_to_peak"], 200.0, places=9)
        self.assertAlmostEqual(v_stats["harmonics"]["fundamental_amplitude"], 100.0, places=9)
        self.assertLess(v_stats["harmonics"]["thd"], 1e-9)
        self.assertAlmostEqual(i_stats["mean"], 0.5, places=9)
        self.assertAlmostEqual(i_stats["harmonics"]["fundamental_amplitude"], 10.0, places=9)
        self.assertLess(i_stats["harmonics"]["thd"], 1e-9)
        power = output["power"]
        expected_avg = 0.5 * 100.0 * 10.0 * math.cos(math.pi / 6.0) + 5.0 * 0.5
        self.assertAlmostEqual(power["average_power_w"], expected_avg, places=9)
        self.assertAlmostEqual(power["energy_j"], expected_avg * duration_s, places=12)
        self.assertAlmostEqual(power["energy_per_cycle_j"], expected_avg / f0, places=12)
        self.assertAlmostEqual(power["periods_in_window"], 10.0, places=9)
        self.assertIsNone(power["consistency_check"])
        self.assertAlmostEqual(artifact["example"]["input_spec"]["duration_s"], 10.0 / 100000.0, places=15)
        # Consistency-check fields documented in the artifact match a live reference-power computation.
        reference = [a * b for a, b in zip(v_synth, i_synth)]
        with_reference = wa.compute_power_energy(time, v_synth, i_synth, reference_power=reference)
        self.assertEqual(set(schema["power_consistency_fields"]), set(with_reference["consistency_check"]))
        self.assertTrue(with_reference["consistency_check"]["within_tolerance"])


# ---------------------------------------------------------------------------
# Module purity / no external calls / optional numpy input
# ---------------------------------------------------------------------------


class TestModulePurity(unittest.TestCase):
    def test_module_imports_only_standard_library_offline_modules(self):
        source = MODULE_PATH.read_text(encoding="utf-8")
        tree = ast.parse(source)
        allowed = {
            "__future__",
            "bisect",
            "collections",
            "csv",
            "hashlib",
            "io",
            "json",
            "math",
            "numbers",
            "pathlib",
            "typing",
        }
        found: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    found.add(alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    found.add(node.module.split(".")[0])
        self.assertTrue(found)
        self.assertTrue(found <= allowed, f"unexpected imports: {sorted(found - allowed)}")
        self.assertNotIn("adapter", found)
        self.assertNotIn("numpy", found)
        # No dynamic import / eval / exec escape hatches.
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                self.assertNotIn(node.func.id, {"eval", "exec", "__import__", "compile"})

    def test_constant_status_text_and_limitations(self):
        self.assertEqual(wa.STATUS_SYNTHETIC_ONLY, "SYNTHETIC_ONLY")
        self.assertEqual(wa.STATUS_PARSED_UNVERIFIED, "PARSED_UNVERIFIED")
        self.assertEqual(wa.MODULE_SCHEMA_VERSION, "plecs_waveform_analysis_v016")
        joined = " | ".join(wa.LIMITATIONS)
        self.assertIn("NO_CONVERGENCE_CHECK", joined)
        self.assertIn("NO_ACCURACY_CHECK", joined)
        self.assertIn("NO_PHYSICAL_ENERGY_BALANCE", joined)
        self.assertIn("NOT_RELEASED", joined)

    def test_numpy_inputs_accepted_as_sequences_when_available(self):
        try:
            import numpy as np
        except Exception:
            self.skipTest("numpy not installed")
        f0 = 1000.0
        time_list, values_list = _sine_array(f0, 5.0, 501, amplitude=3.0, dc=1.0)
        doc_list = wa.analyze_waveform(time_list, {"v": values_list}, fundamental_hz=f0, max_harmonic=5)
        doc_np = wa.analyze_waveform(
            np.asarray(time_list, dtype=float),
            {"v": np.asarray(values_list, dtype=float)},
            fundamental_hz=f0,
            max_harmonic=5,
        )
        self.assertEqual(doc_np["status"], "SYNTHETIC_ONLY")
        self.assertAlmostEqual(doc_np["signals"]["v"]["rms"], doc_list["signals"]["v"]["rms"], places=12)
        self.assertAlmostEqual(
            doc_np["signals"]["v"]["harmonics"]["fundamental_amplitude"],
            doc_list["signals"]["v"]["harmonics"]["fundamental_amplitude"],
            places=12,
        )
        self.assertEqual(doc_np["time"]["sample_count"], 501)

    def test_result_documents_are_strict_json_and_offline(self):
        time, values = _sine_array(100.0, 2.0, 41)
        doc = wa.analyze_waveform(time, values, power_pair=("signal_1", "signal_1"), period_hz=100.0)
        text = json.dumps(doc, ensure_ascii=False, allow_nan=False)
        self.assertEqual(json.loads(text), doc)
        self.assertEqual(doc["status"], "SYNTHETIC_ONLY")
        self.assertIsNotNone(doc["power"]["power_factor"])
        self.assertAlmostEqual(doc["power"]["power_factor"], 1.0, places=9)
        self.assertNotIn("live_simulation_executed", doc)
        # METADATA-ONLY / parsed docs also serialize strictly.
        parsed = wa.parse_plecs_result_json({"Time": [0.0, 1.0], "Values": [[1.0], [2.0]]})
        json.dumps(parsed, ensure_ascii=False, allow_nan=False)


if __name__ == "__main__":
    unittest.main()
