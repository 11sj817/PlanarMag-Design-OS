"""Tests for the L0 first-order transient thermal + via-array module (V0.1.7) and its example artifact.

Covers:
* closed-form step response, thermal time constant, half-life, time-to-fraction /
  time-to-target-rise and steady-state limits;
* exact piecewise-constant power recursion vs closed form / fine-grid forward-Euler
  discrete limit / analytic superposition;
* single rectangular pulse and three-pulse train: temperature continuity at
  switching instants, pulse energy partition, thermal memory and intra-segment queries;
* strict input validation (non-positive, non-finite, booleans, negative power,
  bad segments/sequences, overflow);
* via-array / extra parallel paths / series-parallel combinations consistent with
  ``planarmag.analytical.thermal``;
* the synthesized-artifact contract of
  ``artifacts/analytical/thermal_dynamic_examples_v017.json`` / ``.md``: strict JSON,
  compact size, curated dataset hashes, source-field provenance, no fabricated
  heat capacity for curated records, independent recomputation through the module,
  no absolute host paths;
* absence of built-in material/geometry defaults.

All tests are read-only with respect to datasets, modules and artifacts.
"""

from __future__ import annotations

import dataclasses
import hashlib
import inspect
import json
import math
import re
import unittest
from pathlib import Path
from typing import Any

from planarmag.analytical import thermal as thermal
from planarmag.analytical import thermal_dynamic as td
from planarmag.analytical.thermal import (
    temperature_rise_k,
    thermal_resistance_parallel,
    thermal_resistance_series,
    via_barrel_thermal_resistance,
)
from planarmag.analytical.thermal_dynamic import (
    PiecewiseThermalResponse,
    PowerSegment,
    half_life_s,
    piecewise_power_temperature_rise_k,
    pulse_energy_j,
    pulse_temperature_rise_k,
    series_parallel_thermal_resistance,
    simulate_piecewise_constant_power,
    steady_state_temperature_rise_k,
    step_response_temperature_k,
    step_response_temperature_rise_k,
    thermal_time_constant_s,
    time_to_temperature_rise_fraction_s,
    time_to_temperature_rise_k,
    via_array_thermal_resistance,
)

ROOT = Path(__file__).resolve().parents[1]
V014_REL = "datasets/literature/curated_benchmark_points_v014.jsonl"
V015_REL = "datasets/literature/curated_benchmark_points_v015.jsonl"
V014_PATH = ROOT / V014_REL
V015_PATH = ROOT / V015_REL
V014_SHA256 = "ce8eda8aad57619e24f4236c0fe2f73ea6345cef464fdbc0f19bb72927ab38e5"
V015_SHA256 = "03fb909e9c140706cee398a67b7eaa6c33b76cf5de4b283e001fcf203a3f872c"
V014_SIZE = 25267
V015_SIZE = 37308
FINELINE_ID = "fineline2021_single_via_thermal_resistance_193k_per_w"
TI_ID = "ti2013_an2020_single_via_thermal_resistance_261k_per_w"
ARTIFACT_JSON = ROOT / "artifacts" / "analytical" / "thermal_dynamic_examples_v017.json"
ARTIFACT_MD = ROOT / "artifacts" / "analytical" / "thermal_dynamic_examples_v017.md"
MAX_JSON_BYTES = 100 * 1024

BAD_POSITIVE_VALUES = (0.0, -1.0, -0.0001, float("nan"), float("inf"), float("-inf"), True, False, "1.0", None)
BAD_NONNEGATIVE_VALUES = (-1.0, -0.0001, -1e-9, float("nan"), float("inf"), float("-inf"), True, False, "0.0", None)
BAD_FRACTION_VALUES = (
    0.0,
    1.0,
    1.5,
    -0.1,
    -1.0,
    float("nan"),
    float("inf"),
    float("-inf"),
    True,
    False,
    "0.5",
    None,
)
PROVENANCE_FIELDS = (
    "source_kind",
    "verification_status",
    "title",
    "year",
    "page",
    "zotero_key",
    "attachment_key",
    "doi",
    "source_url",
    "quote",
    "scope_limits",
)


def _rel_close(observed: float, expected: float, rel: float, abs_tol: float = 0.0) -> bool:
    return abs(observed - expected) <= max(rel * max(abs(observed), abs(expected)), abs_tol)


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


def _load_jsonl(path: Path) -> tuple[bytes, list[dict[str, Any]]]:
    raw = path.read_bytes()
    rows = [json.loads(line) for line in raw.decode("utf-8").splitlines() if line.strip()]
    return raw, rows


def _line_ending_variants(raw: bytes) -> list[bytes]:
    lf = raw.replace(b"\r\n", b"\n")
    crlf = lf.replace(b"\n", b"\r\n")
    out: list[bytes] = []
    for item in (raw, lf, crlf):
        if item not in out:
            out.append(item)
    return out


def _forward_euler_step(rise: float, power: float, r_th: float, c_th: float, dt: float) -> float:
    """Explicit forward-Euler step for C dT/dt = P - T/R (test reference only)."""
    tau = r_th * c_th
    return rise + (dt / tau) * (power * r_th - rise)


# ---------------------------------------------------------------------------
# Step response and characteristic times
# ---------------------------------------------------------------------------


class TestStepResponseAndCharacteristicTimes(unittest.TestCase):
    def test_time_constant_and_steady_state(self) -> None:
        self.assertAlmostEqual(thermal_time_constant_s(2.5, 8.0), 20.0, places=14)
        self.assertAlmostEqual(thermal_time_constant_s(1.0, 1e-3), 1e-3, places=16)
        self.assertAlmostEqual(thermal_time_constant_s(5.0, 8.0), 2.0 * thermal_time_constant_s(2.5, 8.0), places=14)
        self.assertAlmostEqual(thermal_time_constant_s(2.5, 16.0), 2.0 * thermal_time_constant_s(2.5, 8.0), places=14)
        self.assertAlmostEqual(steady_state_temperature_rise_k(4.0, 2.5), 10.0, places=14)
        self.assertEqual(steady_state_temperature_rise_k(0.0, 2.5), 0.0)
        # delegates to thermal.temperature_rise_k
        r = via_barrel_thermal_resistance(250e-6, 25e-6, 1.6e-3, 384.0)
        self.assertAlmostEqual(
            steady_state_temperature_rise_k(0.25, r),
            temperature_rise_k(0.25, r),
            places=14,
        )

    def test_step_response_closed_form_values_and_limits(self) -> None:
        r, c, p, ambient = 2.5, 8.0, 4.0, 300.0
        tau = thermal_time_constant_s(r, c)
        steady = steady_state_temperature_rise_k(p, r)
        self.assertEqual(step_response_temperature_rise_k(0.0, p, r, c), 0.0)
        self.assertEqual(step_response_temperature_rise_k(10.0, 0.0, r, c), 0.0)
        self.assertAlmostEqual(
            step_response_temperature_rise_k(tau, p, r, c),
            steady * (1.0 - math.exp(-1.0)),
            places=13,
        )
        self.assertAlmostEqual(step_response_temperature_rise_k(tau, p, r, c), 6.321205588285577, places=12)
        self.assertAlmostEqual(step_response_temperature_rise_k(5.0 * tau, p, r, c), steady * (1.0 - math.exp(-5.0)), places=13)
        self.assertAlmostEqual(step_response_temperature_rise_k(40.0, p, r, c), 8.646647167633873, places=12)

        # monotone, bounded by the steady-state asymptote
        times = [0.0, 1.0, 2.5, 5.0, 10.0, 20.0, 40.0, 100.0]
        rises = [step_response_temperature_rise_k(t, p, r, c) for t in times]
        for earlier, later in zip(rises, rises[1:]):
            self.assertLessEqual(earlier, later)
            self.assertLessEqual(later, steady)
        closed = [steady * (1.0 - math.exp(-t / tau)) for t in times]
        for observed, expected in zip(rises, closed):
            self.assertTrue(_rel_close(observed, expected, 1e-13, 1e-15))

        # small-time limit: delta_T ~ P * t / C_th (expm1 accuracy)
        t_small = 1e-9 * tau
        small_rise = step_response_temperature_rise_k(t_small, p, r, c)
        self.assertAlmostEqual(small_rise, p * t_small / c, delta=1e-16)
        self.assertGreater(small_rise, 0.0)

        # long-time limit approaches P * R_th
        long_rise = step_response_temperature_rise_k(100.0 * tau, p, r, c)
        self.assertLessEqual(steady - long_rise, 1e-15 * steady)
        self.assertGreaterEqual(steady - long_rise, 0.0)

        # absolute temperature = ambient + rise
        self.assertAlmostEqual(step_response_temperature_k(0.0, p, r, c, ambient), ambient, places=14)
        self.assertAlmostEqual(step_response_temperature_k(20.0, p, r, c, ambient), 306.3212055882856, places=11)
        for t in times:
            self.assertAlmostEqual(
                step_response_temperature_k(t, p, r, c, ambient),
                ambient + step_response_temperature_rise_k(t, p, r, c),
                places=12,
            )
        self.assertAlmostEqual(step_response_temperature_k(50.0, 0.0, r, c, 298.15), 298.15, places=14)

    def test_half_life_fraction_and_target_rise_times(self) -> None:
        r, c, p = 2.5, 8.0, 4.0
        tau = thermal_time_constant_s(r, c)
        steady = steady_state_temperature_rise_k(p, r)
        half = half_life_s(r, c)
        self.assertAlmostEqual(half, tau * math.log(2.0), places=14)
        self.assertAlmostEqual(half, 13.862943611198906, places=12)
        self.assertAlmostEqual(time_to_temperature_rise_fraction_s(0.5, r, c), half, places=14)
        self.assertAlmostEqual(half, time_to_temperature_rise_fraction_s(0.5, r, c), places=14)
        self.assertAlmostEqual(
            step_response_temperature_rise_k(half, p, r, c) / steady,
            0.5,
            places=12,
        )
        for fraction in (0.1, 0.25, 0.5, 0.75, 0.9, 0.99):
            t_reached = time_to_temperature_rise_fraction_s(fraction, r, c)
            self.assertGreater(t_reached, 0.0)
            self.assertAlmostEqual(step_response_temperature_rise_k(t_reached, p, r, c) / steady, fraction, places=12)
            self.assertAlmostEqual(
                time_to_temperature_rise_k(fraction * steady, p, r, c),
                t_reached,
                places=12,
            )
        self.assertAlmostEqual(time_to_temperature_rise_fraction_s(0.5, 5.0, 8.0), 2.0 * half, places=13)
        self.assertAlmostEqual(time_to_temperature_rise_fraction_s(0.5, 2.5, 16.0), 2.0 * half, places=13)
        self.assertAlmostEqual(time_to_temperature_rise_k(5.0, p, r, c), half, places=13)
        self.assertAlmostEqual(time_to_temperature_rise_fraction_s(0.9, r, c), 46.05170185988092, places=11)

    def test_characteristic_time_monotonicity(self) -> None:
        times = [time_to_temperature_rise_fraction_s(f, 2.5, 8.0) for f in (0.05, 0.2, 0.5, 0.8, 0.95, 0.999)]
        for earlier, later in zip(times, times[1:]):
            self.assertLess(earlier, later)
        targets = [time_to_temperature_rise_k(target, 4.0, 2.5, 8.0) for target in (0.5, 2.0, 5.0, 9.0, 9.99)]
        for earlier, later in zip(targets, targets[1:]):
            self.assertLess(earlier, later)


# ---------------------------------------------------------------------------
# Piecewise recursion, discrete limit and superposition
# ---------------------------------------------------------------------------


class TestPiecewiseRecursionAndDiscreteLimit(unittest.TestCase):
    def test_exact_segment_recursion_matches_closed_form_for_any_split(self) -> None:
        r, c, p = 2.5, 8.0, 4.0
        tau = thermal_time_constant_s(r, c)
        steady = steady_state_temperature_rise_k(p, r)
        closed = step_response_temperature_rise_k(tau, p, r, c)
        for n_segments in (1, 2, 10, 100, 1000, 10000):
            segments = [PowerSegment(tau / n_segments, p)] * n_segments
            result = simulate_piecewise_constant_power(segments, r, c)
            self.assertIsInstance(result, PiecewiseThermalResponse)
            self.assertEqual(len(result.time_points_s), n_segments + 1)
            self.assertEqual(len(result.temperature_rises_k), n_segments + 1)
            self.assertEqual(result.temperature_rises_k[0], 0.0)
            self.assertEqual(result.time_points_s[0], 0.0)
            self.assertAlmostEqual(result.temperature_rises_k[-1], closed, places=11)
            self.assertTrue(_rel_close(result.temperature_rises_k[-1], closed, 1e-12, 1e-13))
            self.assertEqual(result.time_constant_s, tau)
            self.assertAlmostEqual(result.peak_rise_k, closed, places=12)
            self.assertAlmostEqual(result.last_segment_steady_rise_k, steady, places=12)
            self.assertAlmostEqual(result.energy_input_total_j, p * tau, places=10)
        # single segment is exactly the closed-form expression
        one = simulate_piecewise_constant_power([PowerSegment(tau, p)], r, c)
        self.assertAlmostEqual(one.temperature_rises_k[1], closed, places=13)

    def test_forward_euler_fine_grid_converges_to_closed_form(self) -> None:
        # Test-local explicit forward Euler: T_{n+1} = T_n + (dt/tau)(P R - T_n).
        # Stable for dt/tau <= 2; here dt/tau = 1/N so every run is stable and the
        # global error should shrink ~ 1/N toward the closed-form solution.
        r, c, p = 2.5, 8.0, 4.0
        tau = thermal_time_constant_s(r, c)
        t_end = 2.0 * tau
        closed = step_response_temperature_rise_k(t_end, p, r, c)
        errors = []
        for n_steps in (100, 1000, 10000):
            dt = t_end / n_steps
            rise = 0.0
            for _ in range(n_steps):
                rise = _forward_euler_step(rise, p, r, c, dt)
            errors.append(abs(rise - closed))
        self.assertLess(errors[0], 0.05)
        self.assertLess(errors[1], errors[0])
        self.assertLess(errors[2], errors[1])
        self.assertLess(errors[2], 5e-4)
        self.assertGreater(errors[0] / errors[1], 8.0)
        self.assertGreater(errors[1] / errors[2], 8.0)
        # The module recursion has no such step error: splitting t_end into 10000
        # constant-power segments already reproduces the closed form to ~1e-12.
        segments = [PowerSegment(t_end / 10000.0, p)] * 10000
        exact = simulate_piecewise_constant_power(segments, r, c).temperature_rises_k[-1]
        self.assertTrue(_rel_close(exact, closed, 1e-12, 1e-13))
        self.assertLess(abs(exact - closed), errors[2] * 1e-6)

    def test_two_segment_recursion_matches_standard_superposition(self) -> None:
        r, c = 2.5, 8.0
        tau = thermal_time_constant_s(r, c)
        p1, t1, p2, t2 = 4.0, 10.0, 1.5, 25.0
        result = simulate_piecewise_constant_power([PowerSegment(t1, p1), PowerSegment(t2, p2)], r, c)
        rise_mid = step_response_temperature_rise_k(t1, p1, r, c)
        final = p2 * r + (rise_mid - p2 * r) * math.exp(-t2 / tau)
        # superposition: response to p1 over t1+t2 plus response to (p2-p1) over t2
        superposition = (
            p1 * r * (1.0 - math.exp(-(t1 + t2) / tau))
            + (p2 - p1) * r * (1.0 - math.exp(-t2 / tau))
        )
        self.assertEqual(result.time_points_s, (0.0, t1, t1 + t2))
        self.assertAlmostEqual(result.temperature_rises_k[1], rise_mid, places=12)
        self.assertAlmostEqual(result.temperature_rises_k[2], final, places=12)
        self.assertAlmostEqual(final, superposition, places=12)
        self.assertEqual(result.last_segment_steady_rise_k, p2 * r)
        self.assertEqual(result.peak_rise_k, max(result.temperature_rises_k))

    def test_initial_rise_thermal_memory(self) -> None:
        r, c = 2.5, 8.0
        tau = thermal_time_constant_s(r, c)
        # zero power: pure exponential cooling from the initial rise
        cool = simulate_piecewise_constant_power([PowerSegment(12.5, 0.0)], r, c, initial_rise_k=3.0)
        self.assertEqual(cool.initial_rise_k, 3.0)
        self.assertEqual(cool.temperature_rises_k[0], 3.0)
        self.assertAlmostEqual(cool.temperature_rises_k[1], 3.0 * math.exp(-0.625), places=13)
        self.assertEqual(cool.peak_rise_k, 3.0)
        self.assertEqual(cool.last_segment_steady_rise_k, 0.0)
        self.assertEqual(cool.energy_input_total_j, 0.0)
        # non-zero initial rise plus constant power = independent superposition
        heated = simulate_piecewise_constant_power([PowerSegment(10.0, 4.0)], r, c, initial_rise_k=3.0)
        expected = 3.0 * math.exp(-0.5) + step_response_temperature_rise_k(10.0, 4.0, r, c)
        self.assertAlmostEqual(heated.temperature_rises_k[1], expected, places=12)
        # the same response equals two explicit segments: initial decay is modelled
        # by passing initial_rise_k; monotonicity holds within each constant-power segment
        self.assertGreater(heated.temperature_rises_k[1], heated.temperature_rises_k[0])


# ---------------------------------------------------------------------------
# Pulse response, continuity, energy and pulse train
# ---------------------------------------------------------------------------


class TestPulseAndThermalMemory(unittest.TestCase):
    def test_single_pulse_closed_form(self) -> None:
        r, c, p, t_on = 2.5, 8.0, 4.0, 10.0
        tau = thermal_time_constant_s(r, c)
        peak = step_response_temperature_rise_k(t_on, p, r, c)
        self.assertEqual(pulse_energy_j(p, t_on), 40.0)
        self.assertEqual(pulse_temperature_rise_k(0.0, p, t_on, r, c), 0.0)
        self.assertEqual(pulse_temperature_rise_k(5.0, 0.0, t_on, r, c), 0.0)
        # during the pulse: identical to the step response
        for t in (0.0, 2.5, 5.0, 10.0):
            self.assertAlmostEqual(
                pulse_temperature_rise_k(t, p, t_on, r, c),
                step_response_temperature_rise_k(t, p, r, c),
                places=13,
            )
        self.assertAlmostEqual(pulse_temperature_rise_k(t_on, p, t_on, r, c), 3.934693402873666, places=12)
        # after the pulse: exponential decay with tau from the turn-off rise
        for t in (10.0, 12.0, 15.0, 30.0, 50.0, 100.0):
            expected = peak * math.exp(-(t - t_on) / tau)
            self.assertAlmostEqual(pulse_temperature_rise_k(t, p, t_on, r, c), expected, places=12)
        self.assertAlmostEqual(pulse_temperature_rise_k(15.0, p, t_on, r, c), 3.064342303303902, places=12)
        self.assertAlmostEqual(pulse_temperature_rise_k(30.0, p, t_on, r, c), 1.4474928102301252, places=12)
        residual_100 = pulse_temperature_rise_k(100.0, p, t_on, r, c)
        self.assertAlmostEqual(residual_100, 0.0437104953915684, places=13)
        self.assertGreater(residual_100, 0.0)
        # thermal memory: strictly positive residual at finite time, decaying to ~0 only as t -> infinity
        for earlier, later in ((12.0, 15.0), (15.0, 30.0), (30.0, 100.0)):
            self.assertGreater(
                pulse_temperature_rise_k(earlier, p, t_on, r, c),
                pulse_temperature_rise_k(later, p, t_on, r, c),
            )
        self.assertLess(pulse_temperature_rise_k(100.0 * tau, p, t_on, r, c), 1e-15)
        self.assertGreater(pulse_temperature_rise_k(100.0 * tau, p, t_on, r, c), 0.0)

    def test_pulse_temperature_continuity_at_turn_off(self) -> None:
        r, c, p, t_on = 2.5, 8.0, 4.0, 10.0
        peak = pulse_temperature_rise_k(t_on, p, t_on, r, c)
        # both closed-form branches agree exactly at t = t_on
        self.assertAlmostEqual(peak, peak * math.exp(-0.0), places=15)
        eps = 1e-9
        left = pulse_temperature_rise_k(t_on - eps, p, t_on, r, c)
        right = pulse_temperature_rise_k(t_on + eps, p, t_on, r, c)
        self.assertLess(abs(peak - left), 1e-8)
        self.assertLess(abs(peak - right), 1e-8)
        self.assertLessEqual(left, peak)
        self.assertLessEqual(right, peak)
        # piecewise recursion gives the same continuous boundary value
        segments = [PowerSegment(t_on, p), PowerSegment(5.0, 0.0)]
        self.assertAlmostEqual(piecewise_power_temperature_rise_k(t_on, segments, r, c), peak, places=13)
        self.assertAlmostEqual(piecewise_power_temperature_rise_k(t_on - eps, segments, r, c), left, places=11)
        self.assertAlmostEqual(piecewise_power_temperature_rise_k(t_on + eps, segments, r, c), right, places=11)

    def test_single_pulse_energy_partition(self) -> None:
        r, c, p, t_on = 2.5, 8.0, 4.0, 10.0
        tau = thermal_time_constant_s(r, c)
        energy = pulse_energy_j(p, t_on)
        peak = pulse_temperature_rise_k(t_on, p, t_on, r, c)
        stored = c * peak
        conducted = energy - stored
        self.assertAlmostEqual(energy, 40.0, places=14)
        self.assertGreater(stored, 0.0)
        self.assertLess(stored, energy)
        self.assertGreater(conducted, 0.0)
        self.assertAlmostEqual(stored + conducted, energy, places=13)
        # stored fraction = (1 - exp(-t_on/tau)) / (t_on/tau)
        expected_fraction = (1.0 - math.exp(-t_on / tau)) / (t_on / tau)
        self.assertAlmostEqual(stored / energy, expected_fraction, places=13)
        self.assertAlmostEqual(stored / energy, 0.786938680574733, places=12)
        # numeric integral of conducted power delta_T(t)/R over [0, t_on] (Simpson)
        n = 2000
        h = t_on / n
        f = lambda t: pulse_temperature_rise_k(t, p, t_on, r, c) / r
        integral = f(0.0) + f(t_on)
        integral += 4.0 * math.fsum(f((2 * i - 1) * h) for i in range(1, n // 2 + 1))
        integral += 2.0 * math.fsum(f(2 * i * h) for i in range(1, n // 2))
        integral *= h / 3.0
        self.assertAlmostEqual(integral, conducted, places=9)
        # long-pulse limit: stored -> C*P*R = P*tau, fraction -> tau/t_on = 1/100
        long_pulse = pulse_temperature_rise_k(100.0 * tau, p, 100.0 * tau, r, c)
        self.assertTrue(_rel_close(c * long_pulse, p * tau, 1e-12, 1e-9))
        self.assertTrue(_rel_close(c * long_pulse / (p * 100.0 * tau), tau / (100.0 * tau), 1e-12, 1e-12))

    def test_three_pulse_train_boundaries_memory_and_queries(self) -> None:
        r, c = 2.5, 8.0
        tau = thermal_time_constant_s(r, c)
        segments = [
            PowerSegment(10.0, 4.0),
            PowerSegment(10.0, 0.0),
            PowerSegment(10.0, 4.0),
            PowerSegment(10.0, 0.0),
            PowerSegment(10.0, 4.0),
            PowerSegment(10.0, 0.0),
        ]
        result = simulate_piecewise_constant_power(segments, r, c)
        self.assertEqual(result.time_points_s, (0.0, 10.0, 20.0, 30.0, 40.0, 50.0, 60.0))
        self.assertEqual(result.segment_powers_w, (4.0, 0.0, 4.0, 0.0, 4.0, 0.0))
        self.assertEqual(result.segment_durations_s, (10.0,) * 6)
        self.assertEqual(result.initial_rise_k, 0.0)
        self.assertEqual(result.time_constant_s, tau)
        self.assertEqual(result.energy_input_total_j, 120.0)
        self.assertEqual(result.last_segment_steady_rise_k, 0.0)

        # independent step-by-step recurrence
        rise = 0.0
        expected = [0.0]
        for seg in segments:
            steady = seg.power_w * r
            rise = rise + (steady - rise) * (1.0 - math.exp(-seg.duration_s / tau))
            expected.append(rise)
        for stored, computed in zip(result.temperature_rises_k, expected):
            self.assertAlmostEqual(stored, computed, places=12)

        expected_rises = [
            0.0,
            3.934693402873666,
            2.3865121854119113,
            5.382186213103791,
            3.2644609545300827,
            5.9146890592309305,
            3.587440257090431,
        ]
        for stored, value in zip(result.temperature_rises_k, expected_rises):
            self.assertAlmostEqual(stored, value, places=11)

        # thermal memory: residual heat builds up; third pulse peak > first pulse peak
        single_peak = pulse_temperature_rise_k(10.0, 4.0, 10.0, r, c)
        self.assertAlmostEqual(result.temperature_rises_k[1], single_peak, places=13)
        self.assertAlmostEqual(result.peak_rise_k, 5.9146890592309305, places=11)
        self.assertAlmostEqual(result.peak_rise_k, max(result.temperature_rises_k), places=15)
        self.assertAlmostEqual(result.temperature_rises_k[5], result.peak_rise_k, places=15)
        self.assertGreater(result.peak_rise_k, single_peak)
        self.assertLess(result.temperature_rises_k[1], result.temperature_rises_k[3])
        self.assertLess(result.temperature_rises_k[3], result.temperature_rises_k[5])
        self.assertGreater(result.temperature_rises_k[2], result.temperature_rises_k[0])
        self.assertGreater(result.temperature_rises_k[-1], 0.0)
        self.assertAlmostEqual(result.temperature_rises_k[-1], 3.587440257090431, places=11)
        self.assertLess(result.temperature_rises_k[-1], result.temperature_rises_k[5])

        # arbitrary-time queries agree with boundary states and manual segment algebra
        for t, boundary_rise in zip(result.time_points_s, result.temperature_rises_k):
            self.assertAlmostEqual(piecewise_power_temperature_rise_k(t, segments, r, c), boundary_rise, places=11)
        self.assertEqual(piecewise_power_temperature_rise_k(0.0, segments, r, c), 0.0)
        rise_20 = result.temperature_rises_k[2]
        expected_25 = rise_20 + (4.0 * r - rise_20) * (1.0 - math.exp(-5.0 / tau))
        self.assertAlmostEqual(piecewise_power_temperature_rise_k(25.0, segments, r, c), expected_25, places=12)
        expected_55 = result.temperature_rises_k[5] * math.exp(-5.0 / tau)
        self.assertAlmostEqual(piecewise_power_temperature_rise_k(55.0, segments, r, c), expected_55, places=12)
        self.assertAlmostEqual(piecewise_power_temperature_rise_k(55.0, segments, r, c), 4.6063644709529195, places=11)

        # extra long off segment: tail decays towards 0 but stays positive at finite time
        extended = list(segments) + [PowerSegment(10.0 * tau, 0.0)]
        tail = simulate_piecewise_constant_power(extended, r, c)
        self.assertGreater(tail.temperature_rises_k[-1], 0.0)
        self.assertLess(tail.temperature_rises_k[-1], tail.temperature_rises_k[6])
        self.assertAlmostEqual(tail.temperature_rises_k[-1], result.temperature_rises_k[-1] * math.exp(-10.0), places=12)
        self.assertEqual(tail.peak_rise_k, result.peak_rise_k)


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


class TestValidation(unittest.TestCase):
    def test_time_constant_step_and_steady_state_reject_bad_inputs(self) -> None:
        for bad in BAD_POSITIVE_VALUES:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    thermal_time_constant_s(bad, 8.0)
                with self.assertRaises(ValueError):
                    thermal_time_constant_s(2.5, bad)
                with self.assertRaises(ValueError):
                    steady_state_temperature_rise_k(4.0, bad)
                with self.assertRaises(ValueError):
                    step_response_temperature_rise_k(5.0, 4.0, bad, 8.0)
                with self.assertRaises(ValueError):
                    step_response_temperature_rise_k(5.0, 4.0, 2.5, bad)
                with self.assertRaises(ValueError):
                    step_response_temperature_k(5.0, 4.0, 2.5, 8.0, bad)
        for bad in BAD_NONNEGATIVE_VALUES:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    step_response_temperature_rise_k(bad, 4.0, 2.5, 8.0)
                with self.assertRaises(ValueError):
                    step_response_temperature_rise_k(5.0, bad, 2.5, 8.0)
                with self.assertRaises(ValueError):
                    steady_state_temperature_rise_k(bad, 2.5)
                with self.assertRaises(ValueError):
                    step_response_temperature_k(bad, 4.0, 2.5, 8.0, 300.0)
                with self.assertRaises(ValueError):
                    step_response_temperature_k(5.0, bad, 2.5, 8.0, 300.0)
        # ambient temperature must be strictly positive kelvin
        for bad in (0.0, -1.0, -300.0, float("nan"), float("inf"), True, False, "300", None):
            with self.assertRaises(ValueError):
                step_response_temperature_k(5.0, 4.0, 2.5, 8.0, bad)

    def test_characteristic_time_functions_reject_bad_inputs(self) -> None:
        for bad in BAD_FRACTION_VALUES:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    time_to_temperature_rise_fraction_s(bad, 2.5, 8.0)
        for bad in BAD_POSITIVE_VALUES:
            with self.assertRaises(ValueError):
                time_to_temperature_rise_fraction_s(0.5, bad, 8.0)
            with self.assertRaises(ValueError):
                time_to_temperature_rise_fraction_s(0.5, 2.5, bad)
            with self.assertRaises(ValueError):
                half_life_s(bad, 8.0)
            with self.assertRaises(ValueError):
                half_life_s(2.5, bad)
            # target rise must be strictly positive
            with self.assertRaises(ValueError):
                time_to_temperature_rise_k(bad, 4.0, 2.5, 8.0)
            # power must be strictly positive (0 W steady rise can never be reached)
            with self.assertRaises(ValueError):
                time_to_temperature_rise_k(5.0, bad, 2.5, 8.0)
            with self.assertRaises(ValueError):
                time_to_temperature_rise_k(5.0, 4.0, bad, 8.0)
            with self.assertRaises(ValueError):
                time_to_temperature_rise_k(5.0, 4.0, 2.5, bad)
        # reaching or exceeding the steady-state rise takes infinite time and is rejected
        for target in (10.0, 10.1, 100.0):
            with self.assertRaises(ValueError):
                time_to_temperature_rise_k(target, 4.0, 2.5, 8.0)

    def test_pulse_and_segment_validation(self) -> None:
        for bad in BAD_NONNEGATIVE_VALUES:
            with self.assertRaises(ValueError):
                pulse_energy_j(bad, 10.0)
            with self.assertRaises(ValueError):
                pulse_temperature_rise_k(bad, 4.0, 10.0, 2.5, 8.0)
            with self.assertRaises(ValueError):
                pulse_temperature_rise_k(5.0, bad, 10.0, 2.5, 8.0)
        for bad in BAD_POSITIVE_VALUES:
            with self.assertRaises(ValueError):
                pulse_energy_j(4.0, bad)
            with self.assertRaises(ValueError):
                pulse_temperature_rise_k(5.0, 4.0, bad, 2.5, 8.0)
            with self.assertRaises(ValueError):
                pulse_temperature_rise_k(5.0, 4.0, 10.0, bad, 8.0)
            with self.assertRaises(ValueError):
                pulse_temperature_rise_k(5.0, 4.0, 10.0, 2.5, bad)

        good = [PowerSegment(10.0, 4.0)]
        bad_segment_lists = (
            [],
            (),
            "12",
            b"12",
            5.0,
            None,
            [(10.0, 4.0)],
            [PowerSegment(0.0, 4.0)],
            [PowerSegment(-10.0, 4.0)],
            [PowerSegment(float("nan"), 4.0)],
            [PowerSegment(float("inf"), 4.0)],
            [PowerSegment(True, 4.0)],
            [PowerSegment("10", 4.0)],
            [PowerSegment(10.0, -1.0)],
            [PowerSegment(10.0, -0.0001)],
            [PowerSegment(10.0, float("nan"))],
            [PowerSegment(10.0, float("inf"))],
            [PowerSegment(10.0, float("-inf"))],
            [PowerSegment(10.0, False)],
            [PowerSegment(10.0, True)],
            [PowerSegment(10.0, "4")],
            [good[0], PowerSegment(0.0, 0.0)],
        )
        for bad_segments in bad_segment_lists:
            with self.subTest(bad_segments=bad_segments):
                with self.assertRaises(ValueError):
                    simulate_piecewise_constant_power(bad_segments, 2.5, 8.0)
                with self.assertRaises(ValueError):
                    piecewise_power_temperature_rise_k(5.0, bad_segments, 2.5, 8.0)

        # bad initial rise and model parameters
        for bad in BAD_NONNEGATIVE_VALUES:
            with self.assertRaises(ValueError):
                simulate_piecewise_constant_power(good, 2.5, 8.0, initial_rise_k=bad)
            with self.assertRaises(ValueError):
                piecewise_power_temperature_rise_k(5.0, good, 2.5, 8.0, initial_rise_k=bad)
        for bad in BAD_POSITIVE_VALUES:
            with self.assertRaises(ValueError):
                simulate_piecewise_constant_power(good, bad, 8.0)
            with self.assertRaises(ValueError):
                simulate_piecewise_constant_power(good, 2.5, bad)
            with self.assertRaises(ValueError):
                piecewise_power_temperature_rise_k(5.0, good, bad, 8.0)
            with self.assertRaises(ValueError):
                piecewise_power_temperature_rise_k(5.0, good, 2.5, bad)

        # arbitrary-time query: no negative time and no extrapolation beyond the history
        segments = [PowerSegment(10.0, 4.0), PowerSegment(10.0, 0.0)]
        for bad_time in (-1.0, -1e-9, float("nan"), float("inf"), float("-inf"), True, "5", None):
            with self.assertRaises(ValueError):
                piecewise_power_temperature_rise_k(bad_time, segments, 2.5, 8.0)
        for beyond in (20.0 + 1e-9, 20.5, 100.0):
            with self.assertRaises(ValueError):
                piecewise_power_temperature_rise_k(beyond, segments, 2.5, 8.0)
        self.assertAlmostEqual(piecewise_power_temperature_rise_k(20.0, segments, 2.5, 8.0), 3.934693402873666 * math.exp(-0.5), places=12)

    def test_overflow_is_rejected_with_value_error(self) -> None:
        with self.assertRaises(ValueError):
            thermal_time_constant_s(1e308, 10.0)  # tau -> inf
        with self.assertRaises(ValueError):
            thermal_time_constant_s(1e-300, 1e-300)  # tau underflows to 0
        with self.assertRaises(ValueError):
            steady_state_temperature_rise_k(1e308, 10.0)  # P*R -> inf
        with self.assertRaises(ValueError):
            step_response_temperature_rise_k(1.0, 1e308, 10.0, 1.0)
        with self.assertRaises(ValueError):
            pulse_energy_j(1e308, 10.0)
        with self.assertRaises(ValueError):
            pulse_temperature_rise_k(1.0, 1e308, 1.0, 10.0, 1.0)
        with self.assertRaises(ValueError):
            simulate_piecewise_constant_power([PowerSegment(1.0, 1e308)], 10.0, 1.0)
        with self.assertRaises(ValueError):
            simulate_piecewise_constant_power([PowerSegment(1.0, 1e308), PowerSegment(1.0, 1e308)], 1.0, 1.0)  # P*R -> inf
        with self.assertRaises(ValueError):
            simulate_piecewise_constant_power([PowerSegment(1e308, 0.0), PowerSegment(1e308, 0.0)], 1.0, 1.0)
        with self.assertRaises(ValueError):
            simulate_piecewise_constant_power([PowerSegment(10.0, 1e308)], 1.0, 1.0)  # energy -> inf
        with self.assertRaises(ValueError):
            piecewise_power_temperature_rise_k(1.0, [PowerSegment(1e308, 1e308)], 10.0, 1.0)

    def test_via_array_and_series_parallel_validation(self) -> None:
        for bad_n in (0, -1, -16, 1.5, 16.0, True, False, "16", None, float("nan"), float("inf")):
            with self.subTest(bad_n=bad_n):
                with self.assertRaises(ValueError):
                    via_array_thermal_resistance(bad_n, 193.0)
        for bad in BAD_POSITIVE_VALUES:
            with self.assertRaises(ValueError):
                via_array_thermal_resistance(16, bad)
            with self.assertRaises(ValueError):
                via_array_thermal_resistance(16, 193.0, [bad])
        for bad_extras in (
            [],
            (),
            "100",
            b"100",
            5.0,
            [0.0],
            [-1.0],
            [float("nan")],
            [float("inf")],
            [float("-inf")],
            [True],
            [False],
            [None],
            ["100"],
            [100.0, 0.0],
            [100.0, float("nan")],
        ):
            with self.subTest(bad_extras=bad_extras):
                with self.assertRaises(ValueError):
                    via_array_thermal_resistance(16, 193.0, bad_extras)

        for bad_groups in (
            [],
            (),
            "12",
            b"12",
            5.0,
            None,
            [5.0],
            [None],
            [[]],
            [()],
            ["12"],
            [b"12"],
            [[1.0, float("nan")]],
            [[1.0, float("inf")]],
            [[1.0, float("-inf")]],
            [[1.0, 0.0]],
            [[1.0, -1.0]],
            [[1.0, True]],
            [[1.0, False]],
            [[1.0, None]],
            [[1.0, "2"]],
            [[1.0], []],
        ):
            with self.subTest(bad_groups=bad_groups):
                with self.assertRaises(ValueError):
                    series_parallel_thermal_resistance(bad_groups)

        with self.assertRaises(ValueError):
            series_parallel_thermal_resistance([[1e308], [1e308]])  # series overflow
        with self.assertRaises(ValueError):
            via_array_thermal_resistance(40, 1e-320)  # parallel conductance overflow
        with self.assertRaises(ValueError):
            via_array_thermal_resistance(2, 1e-320)


# ---------------------------------------------------------------------------
# Via array / series-parallel consistency with thermal.py
# ---------------------------------------------------------------------------


class TestViaArrayAndSeriesParallel(unittest.TestCase):
    def test_via_array_matches_thermal_resistance_parallel(self) -> None:
        for n_vias, single_r in ((1, 193.0), (2, 12.0), (7, 3.3), (16, 193.0), (40, 261.0), (100, 0.5)):
            with self.subTest(n_vias=n_vias, single_r=single_r):
                observed = via_array_thermal_resistance(n_vias, single_r)
                expected = thermal_resistance_parallel([single_r] * n_vias)
                self.assertAlmostEqual(observed, expected, places=15)
                self.assertTrue(_rel_close(observed, single_r / n_vias, 1e-14, 0.0))
        self.assertEqual(via_array_thermal_resistance(1, 193.0), 193.0)

    def test_via_array_with_extra_parallel_paths(self) -> None:
        n_vias, single_r = 16, 12.0
        extras = [100.0, 240.0]
        observed = via_array_thermal_resistance(n_vias, single_r, extras)
        expected = thermal_resistance_parallel([single_r] * n_vias + extras)
        self.assertAlmostEqual(observed, expected, places=15)
        independent = 1.0 / (n_vias / single_r + sum(1.0 / value for value in extras))
        self.assertTrue(_rel_close(observed, independent, 1e-14, 0.0))
        self.assertAlmostEqual(observed, 0.7421150278293136, places=14)
        self.assertAlmostEqual(1.0 / observed, 1.3475, places=12)
        # order independence, tuple/generator acceptance
        self.assertAlmostEqual(via_array_thermal_resistance(n_vias, single_r, list(reversed(extras))), observed, places=15)
        self.assertAlmostEqual(via_array_thermal_resistance(n_vias, single_r, (100.0, 240.0)), observed, places=15)
        self.assertAlmostEqual(
            via_array_thermal_resistance(n_vias, single_r, (value for value in extras)),
            observed,
            places=15,
        )
        # extra path always lowers the resistance; a negligible-conductance path barely changes it
        array_only = via_array_thermal_resistance(n_vias, single_r)
        self.assertLess(observed, array_only)
        huge_extra = via_array_thermal_resistance(n_vias, single_r, [1e18])
        self.assertLessEqual(huge_extra, array_only)
        self.assertAlmostEqual(huge_extra, array_only, places=15)
        self.assertGreater(huge_extra, array_only - 1e-14)
        # one extra path equals the explicit thermal_resistance_parallel two-branch call
        self.assertAlmostEqual(
            via_array_thermal_resistance(16, 193.0, [1244712.0]),
            thermal_resistance_parallel([193.0] * 16 + [1244712.0]),
            places=15,
        )

    def test_via_array_on_curated_fineline_and_ti_values(self) -> None:
        # Fineline v014 recorded 193 K/W
        r_fin16 = via_array_thermal_resistance(16, 193.0)
        r_fin40 = via_array_thermal_resistance(40, 193.0)
        self.assertAlmostEqual(r_fin16, 12.0625, places=13)
        self.assertAlmostEqual(r_fin40, 4.825, places=13)
        self.assertAlmostEqual(r_fin16, 193.0 / 16.0, places=14)
        self.assertAlmostEqual(r_fin40, 193.0 / 40.0, places=14)
        self.assertAlmostEqual(r_fin16, thermal_resistance_parallel([193.0] * 16), places=12)
        # Fineline exact-geometry single via from V0.1.6 thermal.py (computed, not assumed)
        r_exact = via_barrel_thermal_resistance(250e-6, 25e-6, 1.6e-3, 384.0)
        self.assertAlmostEqual(via_array_thermal_resistance(16, r_exact), r_exact / 16.0, places=12)
        self.assertAlmostEqual(via_array_thermal_resistance(40, r_exact), r_exact / 40.0, places=12)
        self.assertLess(abs((r_exact - 193.0) / 193.0), 0.0005)
        # TI v015 recorded 261 K/W; rounded recorded array values 16.3 (4x4) and 6.525 (40x)
        r_ti16 = via_array_thermal_resistance(16, 261.0)
        r_ti40 = via_array_thermal_resistance(40, 261.0)
        self.assertAlmostEqual(r_ti16, 16.3125, places=12)
        self.assertAlmostEqual(r_ti40, 6.525, places=12)
        self.assertLess(abs((r_ti16 - 16.3) / 16.3), 0.001)
        self.assertAlmostEqual((r_ti16 - 16.3) / 16.3 * 100.0, 0.07668711656441281, places=10)
        self.assertLess(abs((r_ti40 - 6.525) / 6.525), 1e-12)
        r_ti_exact = via_barrel_thermal_resistance(2.0 * (0.01524 - 0.00175) * 1e-2, 0.00175 * 1e-2, 0.165e-2, 400.0)
        self.assertAlmostEqual(via_array_thermal_resistance(16, r_ti_exact), 16.322264935957147, places=8)
        self.assertAlmostEqual(via_array_thermal_resistance(40, r_ti_exact), 6.528905974382859, places=8)

    def test_series_parallel_builder(self) -> None:
        self.assertAlmostEqual(series_parallel_thermal_resistance([[8.0, 24.0], [1.5]]), 7.5, places=14)
        manual = thermal_resistance_series(
            [thermal_resistance_parallel([8.0, 24.0]), thermal_resistance_parallel([1.5])]
        )
        self.assertAlmostEqual(manual, 7.5, places=14)
        self.assertAlmostEqual(
            series_parallel_thermal_resistance([[10.0, 40.0]]),
            thermal_resistance_parallel([10.0, 40.0]),
            places=14,
        )
        self.assertAlmostEqual(series_parallel_thermal_resistance([[10.0, 40.0]]), 8.0, places=14)
        self.assertAlmostEqual(
            series_parallel_thermal_resistance([[2.0], [3.0], [5.0]]),
            thermal_resistance_series([2.0, 3.0, 5.0]),
            places=14,
        )
        self.assertAlmostEqual(series_parallel_thermal_resistance([[2.0], [3.0], [5.0]]), 10.0, places=14)
        self.assertAlmostEqual(
            series_parallel_thermal_resistance([[1.0, 1.0, 1.0, 1.0], [2.0, 2.0], [3.0]]),
            0.25 + 1.0 + 3.0,
            places=14,
        )
        # accepts tuples and generators at both levels
        self.assertAlmostEqual(
            series_parallel_thermal_resistance((tuple(g) for g in ((8.0, 24.0), (1.5,)))),
            7.5,
            places=14,
        )
        # adding a parallel branch inside a group lowers total; adding a series group raises it
        base = series_parallel_thermal_resistance([[8.0, 24.0], [1.5]])
        self.assertLess(series_parallel_thermal_resistance([[8.0, 24.0, 12.0], [1.5]]), base)
        self.assertGreater(series_parallel_thermal_resistance([[8.0, 24.0], [1.5], [2.0]]), base)


# ---------------------------------------------------------------------------
# Module contract: no defaults, exports, docstrings
# ---------------------------------------------------------------------------


class TestModuleContract(unittest.TestCase):
    def test_no_material_or_geometry_default_parameters(self) -> None:
        public_functions = [
            getattr(td, name) for name in td.__all__ if inspect.isfunction(getattr(td, name))
        ]
        public_dataclasses = [
            getattr(td, name) for name in td.__all__ if inspect.isclass(getattr(td, name))
        ]
        self.assertEqual(len(public_functions), 13)
        self.assertEqual(len(public_dataclasses), 2)
        self.assertEqual(set(public_dataclasses), {PowerSegment, PiecewiseThermalResponse})
        for func in public_functions:
            signature = inspect.signature(func)
            self.assertTrue((func.__doc__ or "").strip(), f"{func.__name__} needs a docstring")
            for param_name, param in signature.parameters.items():
                if any(
                    token in param_name
                    for token in ("r_th", "c_th", "single_via", "duration", "n_vias", "power", "t_s", "ambient", "fraction")
                ):
                    self.assertIs(
                        param.default,
                        inspect.Parameter.empty,
                        f"{func.__name__}.{param_name} must not have a built-in default",
                    )
        sig = inspect.signature(via_array_thermal_resistance)
        self.assertIs(sig.parameters["n_vias"].default, inspect.Parameter.empty)
        self.assertIs(sig.parameters["single_via_r_th"].default, inspect.Parameter.empty)
        self.assertIs(sig.parameters["parallel_extra_paths"].default, None)
        for func in public_dataclasses:
            self.assertTrue((func.__doc__ or "").strip())

    def test_module_source_has_no_material_constants_or_io(self) -> None:
        source = Path(td.__file__).read_text(encoding="utf-8")
        self.assertNotIn("384", source)
        self.assertNotIn("401", source)
        self.assertNotIn("COPPER", source)
        self.assertNotIn("import open", source)
        self.assertNotIn("import json", source)
        self.assertNotIn("Path(", source)
        # reuses thermal.py combination functions explicitly
        self.assertIn("from planarmag.analytical.thermal import", source)
        self.assertIn("thermal_resistance_parallel", source)
        self.assertIn("thermal_resistance_series", source)
        # no hard-coded 1.6 mm / 250 um / 25 um via geometry literals
        for literal in ("1.6e-3", "250e-6", "25e-6", "1244712"):
            self.assertNotIn(literal, source)

    def test_module_all_matches_public_objects(self) -> None:
        self.assertEqual(len(td.__all__), len(set(td.__all__)))
        expected = {
            "PowerSegment",
            "PiecewiseThermalResponse",
            "thermal_time_constant_s",
            "steady_state_temperature_rise_k",
            "step_response_temperature_rise_k",
            "step_response_temperature_k",
            "time_to_temperature_rise_fraction_s",
            "time_to_temperature_rise_k",
            "half_life_s",
            "pulse_energy_j",
            "pulse_temperature_rise_k",
            "simulate_piecewise_constant_power",
            "piecewise_power_temperature_rise_k",
            "via_array_thermal_resistance",
            "series_parallel_thermal_resistance",
        }
        self.assertEqual(set(td.__all__), expected)
        for name in td.__all__:
            self.assertTrue(hasattr(td, name))
            self.assertIs(getattr(td, name), globals()[name])

    def test_dataclasses_are_frozen(self) -> None:
        segment = PowerSegment(10.0, 4.0)
        self.assertEqual((segment.duration_s, segment.power_w), (10.0, 4.0))
        with self.assertRaises(dataclasses.FrozenInstanceError):
            segment.power_w = 0.0  # type: ignore[misc]
        result = simulate_piecewise_constant_power([segment], 2.5, 8.0)
        self.assertIsInstance(result, PiecewiseThermalResponse)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            result.peak_rise_k = 0.0  # type: ignore[misc]
        self.assertIsInstance(result.time_points_s, tuple)
        self.assertIsInstance(result.temperature_rises_k, tuple)


# ---------------------------------------------------------------------------
# Artifact validation
# ---------------------------------------------------------------------------


class TestThermalDynamicExamplesArtifact(unittest.TestCase):
    payload: dict[str, Any]
    markdown: str
    rows14: list[dict[str, Any]]
    rows15: list[dict[str, Any]]
    by_case: dict[str, dict[str, Any]]
    curated: dict[str, dict[str, Any]]
    illustrative: dict[str, dict[str, Any]]

    @classmethod
    def setUpClass(cls) -> None:
        for path in (V014_PATH, V015_PATH):
            if not path.is_file():
                raise AssertionError(f"curated dataset missing: {path}")
        raw14, cls.rows14 = _load_jsonl(V014_PATH)
        raw15, cls.rows15 = _load_jsonl(V015_PATH)
        if not any(
            len(v) == V014_SIZE and hashlib.sha256(v).hexdigest() == V014_SHA256
            for v in _line_ending_variants(raw14)
        ):
            raise AssertionError("v014 curated dataset size/SHA-256 differs from the documented values")
        if not any(
            len(v) == V015_SIZE and hashlib.sha256(v).hexdigest() == V015_SHA256
            for v in _line_ending_variants(raw15)
        ):
            raise AssertionError("v015 curated dataset size/SHA-256 differs from the documented values")
        if not ARTIFACT_JSON.is_file():
            raise AssertionError(f"dynamic thermal example JSON artifact missing: {ARTIFACT_JSON}")
        if not ARTIFACT_MD.is_file():
            raise AssertionError(f"dynamic thermal example MD artifact missing: {ARTIFACT_MD}")
        payload = _load_strict_json(ARTIFACT_JSON)
        if not isinstance(payload, dict):
            raise AssertionError("dynamic thermal artifact must be a JSON object")
        cls.payload = payload
        cls.markdown = ARTIFACT_MD.read_text(encoding="utf-8")
        cls.by_case = {row["case_id"]: row for row in cls.rows14 + cls.rows15}
        cls.curated = {e["example_id"]: e for e in payload["curated_steady_state_combinations"]}
        cls.illustrative = {e["example_id"]: e for e in payload["illustrative_examples"]}

    # -- structure ---------------------------------------------------------
    def test_top_level_structure_size_and_finite_numbers(self) -> None:
        self.assertLess(ARTIFACT_JSON.stat().st_size, MAX_JSON_BYTES)
        self.assertGreater(ARTIFACT_JSON.stat().st_size, 10000)
        self.assertGreater(ARTIFACT_MD.stat().st_size, 2000)
        for key in (
            "schema_version",
            "artifact",
            "module",
            "module_version",
            "generated_by",
            "generated_on",
            "disclaimer",
            "datasets",
            "units",
            "formulas",
            "summary",
            "curated_steady_state_combinations",
            "illustrative_examples",
            "limitations",
            "reproduction",
        ):
            self.assertIn(key, self.payload)
        self.assertEqual(self.payload["schema_version"], "1.0")
        self.assertEqual(self.payload["artifact"], "artifacts/analytical/thermal_dynamic_examples_v017.json")
        self.assertEqual(self.payload["module"], "planarmag.analytical.thermal_dynamic")
        self.assertEqual(self.payload["module_version"], "0.1.7")
        self.assertEqual(self.payload["generated_on"], "2026-12-29")
        self.assertIn("NOT_RELEASED", self.payload["disclaimer"])
        self.assertIn("not fea", self.payload["disclaimer"].lower())
        self.assertIn("no l4 calibration", self.payload["disclaimer"].lower())
        for number in _iter_numbers(self.payload):
            self.assertTrue(math.isfinite(number), f"non-finite number in artifact: {number!r}")
        summary = self.payload["summary"]
        self.assertEqual(summary["curated_steady_state_combination_examples"], 2)
        self.assertEqual(summary["illustrative_examples_computed"], 4)
        self.assertEqual(summary["material_or_geometry_defaults_built_into_module"], 0)
        self.assertEqual(summary["curated_heat_capacities_fabricated"], 0)
        self.assertEqual(summary["transient_results_presented_as_measured_or_fea"], 0)
        self.assertEqual(summary["l4_measurements_calibrated"], 0)
        self.assertEqual(len(self.payload["curated_steady_state_combinations"]), 2)
        self.assertEqual(len(self.payload["illustrative_examples"]), 4)

    def test_dataset_hashes_sizes_and_counts_match_files(self) -> None:
        raw14, _ = _load_jsonl(V014_PATH)
        raw15, _ = _load_jsonl(V015_PATH)
        for key, rel, raw, rows, sha, size in (
            ("v014", V014_REL, raw14, self.rows14, V014_SHA256, V014_SIZE),
            ("v015", V015_REL, raw15, self.rows15, V015_SHA256, V015_SIZE),
        ):
            ds = self.payload["datasets"][key]
            variants = _line_ending_variants(raw)
            self.assertEqual(ds["path"], rel)
            self.assertEqual(ds["sha256"], sha)
            self.assertIn(ds["sha256"], {hashlib.sha256(v).hexdigest() for v in variants})
            self.assertEqual(ds["size_bytes"], size)
            self.assertIn(ds["size_bytes"], {len(v) for v in variants})
            self.assertEqual(ds["record_count"], len(rows))
            self.assertEqual(ds["record_count"], 10)

    def test_no_absolute_host_paths(self) -> None:
        json_text = ARTIFACT_JSON.read_text(encoding="utf-8")
        for label, text in (("json", json_text), ("md", self.markdown)):
            self.assertIsNone(re.search(r"[A-Za-z]:\\", text), f"{label} contains a Windows drive path")
            self.assertIsNone(re.search(r"[A-Za-z]:/(?!/)", text), f"{label} contains a drive-relative path")
            self.assertNotIn("/Users/", text)
            self.assertNotIn("/home/", text)
            self.assertNotIn("19863", text)
            self.assertNotIn("C:/", text)
            self.assertNotIn("D:/", text)
            self.assertNotIn("AppData", text)
        self.assertIn("<ZOTERO_DATA>/storage/NT95C2VX/", json_text)
        self.assertIn("<ZOTERO_DATA>/storage/MQ92ENHA/", json_text)

    # -- curated steady-state combinations ---------------------------------
    def test_curated_examples_provenance_and_no_fabricated_heat_capacity(self) -> None:
        expected = {
            "fineline2021_recorded_193k_per_w_array_16_and_40_steady_state": FINELINE_ID,
            "ti2013_recorded_261k_per_w_array_16_and_40_steady_state": TI_ID,
        }
        self.assertEqual(set(self.curated), set(expected))
        self.assertTrue(set(self.curated).isdisjoint(self.illustrative))
        for example_id, case_id in expected.items():
            example = self.curated[example_id]
            row = self.by_case[case_id]
            with self.subTest(example_id=example_id):
                self.assertEqual(example["source_case_id"], case_id)
                self.assertEqual(example["source_dataset"], V014_REL if row in self.rows14 else V015_REL)
                self.assertFalse(example["is_illustrative"])
                self.assertFalse(example["synthetic_parameters"])
                self.assertTrue(example["is_real_material_or_benchmark"])
                self.assertEqual(example["category"], "curated_recorded_resistance_steady_state_parallel_combination")
                self.assertEqual(example["source_record"]["case_id"], case_id)
                self.assertEqual(example["source_record"]["value"], row["value"])
                self.assertEqual(example["source_record"]["value_si"], row["value_si"])
                self.assertEqual(example["source_record"]["status"], row["status"])
                self.assertEqual(example["source_record"]["status"], "CURATED_NOT_REPRODUCED")
                self.assertEqual(example["source_record"]["quantity"], row["quantity"])
                self.assertEqual(example["source_record"]["source_kind"], row["source_kind"])
                self.assertEqual(example["source_record"]["verification_status"], row["verification_status"])
                self.assertFalse(example["source_record"]["thermal_capacitance_recorded"])
                for field in PROVENANCE_FIELDS:
                    self.assertEqual(example["source_provenance"][field], row[field], f"{example_id}.{field}")
                inputs = example["inputs_si"]
                self.assertEqual(inputs["single_via_thermal_resistance_k_per_w"], row["value_si"])
                self.assertEqual(inputs["n_vias"], [16, 40])
                self.assertIsNone(inputs["parallel_extra_paths_k_per_w"])
                self.assertIsNone(inputs["thermal_capacitance_j_per_k"])
                self.assertFalse(inputs["transient_inputs_provided"])
                computed = example["computed"]
                self.assertFalse(computed["transient_computed"])
                for transient_key in ("time_constant_s", "thermal_time_constant_s", "half_life_s", "temperature_rises_k"):
                    self.assertNotIn(transient_key, computed)
                self.assertIn("no thermal capacitance", computed["transient_note"].lower())
                self.assertEqual(example["assessment"]["status"], "STEADY_STATE_COMBINATION_SANITY_ONLY")
                self.assertTrue(example["assessment"]["summary"].strip())
                self.assertTrue(example["purpose"].strip())
                warnings = example["warnings"]
                self.assertIsInstance(warnings, list)
                self.assertGreaterEqual(len(warnings), 4)
                self.assertTrue(all(isinstance(w, str) and w.strip() for w in warnings))
                joined = " ".join(warnings)
                self.assertIn("CURATED_NOT_REPRODUCED", joined)
                self.assertIn("no thermal capacitance", joined.lower())
                self.assertIn("not measured", joined.lower())
                self.assertIn("FEA", joined)
                self.assertIn("no heat capacity is fabricated", joined.lower())

    def test_fineline_curated_combination_recomputes(self) -> None:
        example = self.curated["fineline2021_recorded_193k_per_w_array_16_and_40_steady_state"]
        row = self.by_case[FINELINE_ID]
        self.assertEqual(example["source_dataset"], V014_REL)
        self.assertEqual(example["source_provenance"]["source_url"], "<ZOTERO_DATA>/storage/NT95C2VX/Schweitzer_2021_Fineline_Temperature-Management-PCB.pdf")
        r = example["inputs_si"]["single_via_thermal_resistance_k_per_w"]
        self.assertEqual(r, 193.0)
        self.assertEqual(r, row["value_si"])
        r16 = via_array_thermal_resistance(16, r)
        r40 = via_array_thermal_resistance(40, r)
        computed = example["computed"]
        self.assertAlmostEqual(computed["array_16_vias_thermal_resistance_k_per_w"], r16, places=11)
        self.assertAlmostEqual(computed["array_40_vias_thermal_resistance_k_per_w"], r40, places=11)
        self.assertAlmostEqual(r16, 12.0625, places=12)
        self.assertAlmostEqual(r40, 4.825, places=12)
        self.assertAlmostEqual(r16, thermal_resistance_parallel([193.0] * 16), places=11)
        self.assertAlmostEqual(r40, thermal_resistance_parallel([193.0] * 40), places=11)
        self.assertAlmostEqual(computed["array_16_vias_thermal_conductance_w_per_k"], 1.0 / r16, places=12)
        self.assertAlmostEqual(computed["array_40_vias_thermal_conductance_w_per_k"], 1.0 / r40, places=12)
        self.assertFalse(computed["parallel_extra_paths_applied"])
        self.assertEqual(computed["ideal_parallel_scaling_formula"], "R_array(N) = R_single / N (identical branches, ideal equal sharing)")

    def test_ti_curated_combination_recomputes(self) -> None:
        example = self.curated["ti2013_recorded_261k_per_w_array_16_and_40_steady_state"]
        row = self.by_case[TI_ID]
        self.assertEqual(example["source_dataset"], V015_REL)
        self.assertEqual(example["source_provenance"]["source_url"], "<ZOTERO_DATA>/storage/MQ92ENHA/TI_AN-2020_SNVA419C_Thermal-Design.pdf")
        r = example["inputs_si"]["single_via_thermal_resistance_k_per_w"]
        self.assertEqual(r, 261.0)
        self.assertEqual(r, row["value_si"])
        r16 = via_array_thermal_resistance(16, r)
        r40 = via_array_thermal_resistance(40, r)
        computed = example["computed"]
        self.assertAlmostEqual(computed["array_16_vias_thermal_resistance_k_per_w"], r16, places=11)
        self.assertAlmostEqual(computed["array_40_vias_thermal_resistance_k_per_w"], r40, places=11)
        self.assertAlmostEqual(r16, 16.3125, places=12)
        self.assertAlmostEqual(r40, 6.525, places=12)
        self.assertAlmostEqual(computed["array_16_vias_thermal_conductance_w_per_k"], 1.0 / r16, places=12)
        self.assertAlmostEqual(computed["array_40_vias_thermal_conductance_w_per_k"], 1.0 / r40, places=12)
        recorded = row["conditions"]["array_examples_k_per_w"]
        comparisons = computed["recorded_array_comparisons"]
        for key, label, count, computed_value, recorded_key in (
            ("4x4_12mil_0p5oz", "4x4_12mil_0p5oz", 16, r16, "4x4_12mil_0p5oz"),
            ("40x_12mil_0p5oz", "40x_12mil_0p5oz", 40, r40, "40x_12mil_0p5oz"),
        ):
            item = comparisons[key]
            self.assertEqual(item["array_label"], label)
            self.assertEqual(item["branch_count"], count)
            self.assertAlmostEqual(item["computed_k_per_w"], computed_value, places=11)
            self.assertEqual(item["source_recorded_k_per_w"], recorded[recorded_key])
            expected_rel = (computed_value - recorded[recorded_key]) / recorded[recorded_key] * 100.0
            self.assertTrue(_rel_close(item["relative_difference_vs_recorded_pct"], expected_rel, 1e-11, 1e-11))
        self.assertAlmostEqual(comparisons["4x4_12mil_0p5oz"]["relative_difference_vs_recorded_pct"], 0.07668711656441281, places=9)
        self.assertAlmostEqual(comparisons["40x_12mil_0p5oz"]["relative_difference_vs_recorded_pct"], 0.0, places=12)
        self.assertLess(abs(comparisons["4x4_12mil_0p5oz"]["relative_difference_vs_recorded_pct"]), 0.1)
        self.assertEqual(comparisons["4x4_12mil_0p5oz"]["source_recorded_k_per_w"], 16.3)
        self.assertEqual(comparisons["40x_12mil_0p5oz"]["source_recorded_k_per_w"], 6.525)

    # -- illustrative examples ---------------------------------------------
    def test_illustrative_examples_are_flagged_synthetic(self) -> None:
        expected = {
            "illustrative_first_order_step_and_characteristic_times",
            "illustrative_single_pulse_and_three_pulse_train",
            "illustrative_via_array_parallel_paths_and_series_parallel",
            "illustrative_recorded_via_resistance_with_synthetic_heat_capacity",
        }
        self.assertEqual(set(self.illustrative), expected)
        self.assertTrue(set(self.illustrative).isdisjoint(self.curated))
        for name, example in self.illustrative.items():
            with self.subTest(example_id=name):
                self.assertTrue(example["is_illustrative"], name)
                self.assertTrue(example["synthetic_parameters"], name)
                self.assertFalse(example["is_real_material_or_benchmark"], name)
                self.assertIsNone(example["source_dataset"], name)
                self.assertIsNone(example["source_case_id"], name)
                self.assertTrue(example["category"].startswith("illustrative_"), name)
                self.assertGreaterEqual(len(example["warnings"]), 3, name)
                self.assertTrue(
                    any("ILLUSTRATIVE SYNTHETIC PARAMETERS ONLY" in warning for warning in example["warnings"]),
                    name,
                )
                self.assertTrue(all(isinstance(w, str) and w.strip() for w in example["warnings"]), name)
                self.assertTrue(example["purpose"].strip(), name)
                self.assertNotIn(name, self.by_case)

    def test_illustrative_step_example_recomputes(self) -> None:
        example = self.illustrative["illustrative_first_order_step_and_characteristic_times"]
        inputs = example["inputs_si"]
        self.assertEqual(
            inputs,
            {
                "power_w": 4.0,
                "r_th_k_per_w": 2.5,
                "c_th_j_per_k": 8.0,
                "ambient_temperature_k": 300.0,
                "times_s": [0.0, 2.5, 5.0, 10.0, 20.0, 40.0],
                "target_fraction": 0.5,
                "target_fraction_other": 0.9,
                "target_rise_k": 5.0,
            },
        )
        p, r, c, ambient = inputs["power_w"], inputs["r_th_k_per_w"], inputs["c_th_j_per_k"], inputs["ambient_temperature_k"]
        tau = thermal_time_constant_s(r, c)
        steady = steady_state_temperature_rise_k(p, r)
        rises = [step_response_temperature_rise_k(t, p, r, c) for t in inputs["times_s"]]
        temps = [step_response_temperature_k(t, p, r, c, ambient) for t in inputs["times_s"]]
        half = half_life_s(r, c)
        t50 = time_to_temperature_rise_fraction_s(inputs["target_fraction"], r, c)
        t90 = time_to_temperature_rise_fraction_s(inputs["target_fraction_other"], r, c)
        t_target = time_to_temperature_rise_k(inputs["target_rise_k"], p, r, c)
        rise_tau = step_response_temperature_rise_k(tau, p, r, c)
        computed = example["computed"]
        self.assertEqual(tau, 20.0)
        self.assertEqual(steady, 10.0)
        self.assertEqual(computed["time_constant_s"], tau)
        self.assertAlmostEqual(computed["steady_state_temperature_rise_k"], steady, places=13)
        self.assertAlmostEqual(computed["steady_state_temperature_k"], ambient + steady, places=13)
        for stored, expected in zip(computed["step_temperature_rises_k"], rises):
            self.assertAlmostEqual(stored, expected, places=12)
        for stored, expected in zip(computed["step_temperatures_k"], temps):
            self.assertAlmostEqual(stored, expected, places=12)
        self.assertAlmostEqual(computed["half_life_s"], half, places=12)
        self.assertAlmostEqual(computed["time_to_50pct_fraction_s"], t50, places=12)
        self.assertAlmostEqual(computed["time_to_90pct_fraction_s"], t90, places=12)
        self.assertAlmostEqual(computed["time_to_target_rise_5k_s"], t_target, places=12)
        self.assertAlmostEqual(computed["rise_at_one_time_constant_k"], rise_tau, places=12)
        self.assertAlmostEqual(computed["half_life_s"], 13.862943611198906, places=11)
        self.assertAlmostEqual(computed["time_to_90pct_fraction_s"], 46.05170185988092, places=11)
        self.assertAlmostEqual(computed["step_temperature_rises_k"][4], 6.321205588285577, places=11)
        self.assertAlmostEqual(computed["step_temperatures_k"][4], 306.3212055882856, places=10)
        self.assertAlmostEqual(computed["step_temperature_rises_k"][-1], 8.646647167633873, places=11)
        checks = computed["checks"]
        for key, value in checks.items():
            if isinstance(value, bool):
                self.assertTrue(value, key)
        self.assertTrue(_rel_close(checks["rise_at_tau_fraction_of_steady"], 1.0 - math.exp(-1.0), 1e-12, 1e-12))
        self.assertTrue(_rel_close(checks["rise_at_40s_fraction_of_steady"], 1.0 - math.exp(-2.0), 1e-12, 1e-12))

    def test_illustrative_pulse_example_recomputes(self) -> None:
        example = self.illustrative["illustrative_single_pulse_and_three_pulse_train"]
        inputs = example["inputs_si"]
        r, c = inputs["r_th_k_per_w"], inputs["c_th_j_per_k"]
        p, t_on = inputs["pulse_power_w"], inputs["pulse_duration_s"]
        self.assertEqual((r, c, p, t_on), (2.5, 8.0, 4.0, 10.0))
        self.assertEqual(inputs["single_pulse_query_times_s"], [0.0, 5.0, 10.0, 15.0, 30.0, 100.0])
        self.assertEqual(len(inputs["train_segments"]), 6)
        computed = example["computed"]
        single = computed["single_pulse"]
        tau = thermal_time_constant_s(r, c)
        energy = pulse_energy_j(p, t_on)
        peak = pulse_temperature_rise_k(t_on, p, t_on, r, c)
        rises = [pulse_temperature_rise_k(t, p, t_on, r, c) for t in inputs["single_pulse_query_times_s"]]
        self.assertAlmostEqual(single["time_constant_s"], tau, places=13)
        self.assertAlmostEqual(single["pulse_energy_j"], energy, places=13)
        self.assertAlmostEqual(energy, 40.0, places=13)
        self.assertAlmostEqual(single["peak_rise_k"], peak, places=12)
        self.assertAlmostEqual(single["peak_time_s"], t_on, places=13)
        self.assertAlmostEqual(peak, 3.934693402873666, places=11)
        for stored, expected in zip(single["rises_at_query_times_k"], rises):
            self.assertAlmostEqual(stored, expected, places=12)
        self.assertAlmostEqual(single["stored_thermal_energy_at_pulse_end_j"], c * peak, places=12)
        self.assertAlmostEqual(single["conducted_energy_during_pulse_j"], energy - c * peak, places=12)
        self.assertAlmostEqual(
            single["stored_thermal_energy_at_pulse_end_j"] + single["conducted_energy_during_pulse_j"],
            energy,
            places=12,
        )
        self.assertAlmostEqual(
            single["stored_energy_fraction_of_pulse_energy"],
            c * peak / energy,
            places=13,
        )
        self.assertAlmostEqual(single["residual_rise_at_100s_k"], rises[-1], places=13)
        self.assertGreater(single["residual_rise_at_100s_k"], 0.0)

        segments = [
            PowerSegment(item["duration_s"], item["power_w"]) for item in inputs["train_segments"]
        ]
        result = simulate_piecewise_constant_power(segments, r, c)
        train = computed["pulse_train"]
        self.assertEqual(train["time_points_s"], list(result.time_points_s))
        self.assertEqual(train["segment_powers_w"], list(result.segment_powers_w))
        self.assertEqual(train["segment_durations_s"], list(result.segment_durations_s))
        for stored, expected in zip(train["temperature_rises_k"], result.temperature_rises_k):
            self.assertAlmostEqual(stored, expected, places=11)
        self.assertAlmostEqual(train["peak_rise_k"], result.peak_rise_k, places=11)
        self.assertAlmostEqual(train["peak_time_s"], 50.0, places=12)
        self.assertAlmostEqual(train["final_rise_k"], result.temperature_rises_k[-1], places=11)
        self.assertAlmostEqual(train["last_segment_steady_rise_k"], 0.0, places=12)
        self.assertAlmostEqual(train["energy_input_total_j"], 120.0, places=12)
        query_55 = piecewise_power_temperature_rise_k(55.0, segments, r, c)
        self.assertAlmostEqual(train["piecewise_query_at_55s_k"], query_55, places=11)
        self.assertAlmostEqual(train["peak_rise_k"], 5.9146890592309305, places=11)
        self.assertAlmostEqual(train["final_rise_k"], 3.587440257090431, places=11)
        self.assertAlmostEqual(query_55, 4.6063644709529195, places=11)
        checks = train["checks"]
        for key, value in checks.items():
            if isinstance(value, bool):
                self.assertTrue(value, key)
        self.assertAlmostEqual(checks["energy_three_pulses_j"], 120.0, places=12)

    def test_illustrative_array_example_recomputes(self) -> None:
        example = self.illustrative["illustrative_via_array_parallel_paths_and_series_parallel"]
        inputs = example["inputs_si"]
        self.assertEqual(inputs["n_vias"], 16)
        self.assertEqual(inputs["single_via_thermal_resistance_k_per_w"], 12.0)
        self.assertEqual(inputs["parallel_extra_paths_k_per_w"], [100.0, 240.0])
        self.assertEqual(inputs["series_parallel_groups_k_per_w"], [[8.0, 24.0], [1.5]])
        array_only = via_array_thermal_resistance(inputs["n_vias"], inputs["single_via_thermal_resistance_k_per_w"])
        array_extra = via_array_thermal_resistance(
            inputs["n_vias"],
            inputs["single_via_thermal_resistance_k_per_w"],
            inputs["parallel_extra_paths_k_per_w"],
        )
        sp_total = series_parallel_thermal_resistance(inputs["series_parallel_groups_k_per_w"])
        computed = example["computed"]
        self.assertAlmostEqual(computed["array_only_thermal_resistance_k_per_w"], array_only, places=14)
        self.assertAlmostEqual(computed["array_with_two_extra_parallel_paths_k_per_w"], array_extra, places=14)
        self.assertAlmostEqual(array_only, 0.75, places=14)
        self.assertAlmostEqual(array_extra, 0.7421150278293136, places=14)
        self.assertAlmostEqual(computed["series_parallel_thermal_resistance_k_per_w"], sp_total, places=14)
        self.assertAlmostEqual(sp_total, 7.5, places=14)
        self.assertEqual(computed["series_parallel_group_resistances_k_per_w"], [6.0, 1.5])
        self.assertAlmostEqual(
            computed["array_with_two_extra_parallel_paths_k_per_w"],
            thermal_resistance_parallel([12.0] * 16 + [100.0, 240.0]),
            places=14,
        )
        self.assertAlmostEqual(
            computed["series_parallel_thermal_resistance_k_per_w"],
            thermal_resistance_series([thermal_resistance_parallel([8.0, 24.0]), 1.5]),
            places=14,
        )
        self.assertAlmostEqual(
            computed["extra_paths_resistance_change_k_per_w"],
            array_extra - array_only,
            places=14,
        )
        checks = computed["checks"]
        self.assertTrue(checks)
        for key, value in checks.items():
            self.assertIsInstance(value, bool, key)
            self.assertTrue(value, key)

    def test_illustrative_mixed_example_recomputes_and_is_labeled_synthetic(self) -> None:
        example = self.illustrative["illustrative_recorded_via_resistance_with_synthetic_heat_capacity"]
        synthetic = example["synthetic_inputs_si"]
        self.assertEqual(synthetic["thermal_capacitance_j_per_k"], 0.05)
        self.assertEqual(synthetic["power_w"], 0.1)
        self.assertEqual(synthetic["ambient_temperature_k"], 300.0)
        self.assertEqual(synthetic["query_time_s"], 60.0)
        self.assertTrue(synthetic["thermal_capacitance_is_synthetic_not_from_record"])
        recorded_inputs = example["recorded_resistance_inputs"]
        self.assertEqual(len(recorded_inputs), 2)
        expected_refs = (
            ("fineline_v014_recorded_193_k_per_w", V014_REL, FINELINE_ID, 193.0),
            ("ti_v015_recorded_261_k_per_w", V015_REL, TI_ID, 261.0),
        )
        for recorded, (label, dataset, case_id, r_value) in zip(recorded_inputs, expected_refs):
            row = self.by_case[case_id]
            self.assertEqual(recorded["label"], label)
            self.assertEqual(recorded["source_dataset"], dataset)
            self.assertEqual(recorded["source_case_id"], case_id)
            self.assertEqual(recorded["recorded_single_via_thermal_resistance_k_per_w"], r_value)
            self.assertEqual(recorded["recorded_single_via_thermal_resistance_k_per_w"], row["value_si"])
            self.assertEqual(recorded["record_source_kind"], row["source_kind"])
            self.assertEqual(recorded["record_status"], "CURATED_NOT_REPRODUCED")
            self.assertEqual(recorded["record_status"], row["status"])

        c_th = synthetic["thermal_capacitance_j_per_k"]
        power = synthetic["power_w"]
        ambient = synthetic["ambient_temperature_k"]
        t_query = synthetic["query_time_s"]
        computed = example["computed"]
        self.assertTrue(computed["checks"]["heat_capacity_is_synthetic_not_from_record"])
        self.assertTrue(computed["checks"]["transient_is_illustrative_arithmetic_only"])
        self.assertEqual(len(computed["cases"]), 2)
        for case, (label, dataset, case_id, r_value) in zip(computed["cases"], expected_refs):
            with self.subTest(label=label):
                self.assertEqual(case["label"], label)
                self.assertEqual(case["source_case_id"], case_id)
                self.assertEqual(case["source_dataset"], dataset)
                self.assertEqual(case["recorded_single_via_thermal_resistance_k_per_w"], r_value)
                self.assertEqual(case["record_status"], "CURATED_NOT_REPRODUCED")
                self.assertEqual(case["synthetic_c_th_j_per_k"], c_th)
                tau = thermal_time_constant_s(r_value, c_th)
                steady = steady_state_temperature_rise_k(power, r_value)
                rise_tau = step_response_temperature_rise_k(tau, power, r_value, c_th)
                rise_q = step_response_temperature_rise_k(t_query, power, r_value, c_th)
                temp_q = step_response_temperature_k(t_query, power, r_value, c_th, ambient)
                half = half_life_s(r_value, c_th)
                self.assertAlmostEqual(case["thermal_time_constant_s"], tau, places=11)
                self.assertAlmostEqual(case["steady_state_temperature_rise_k"], steady, places=11)
                self.assertAlmostEqual(case["steady_state_temperature_k"], ambient + steady, places=11)
                self.assertAlmostEqual(case["rise_at_one_time_constant_k"], rise_tau, places=11)
                self.assertAlmostEqual(case["half_life_s"], half, places=11)
                self.assertAlmostEqual(case["time_to_half_rise_s"], half, places=11)
                self.assertAlmostEqual(case["time_to_half_rise_s"], time_to_temperature_rise_fraction_s(0.5, r_value, c_th), places=11)
                self.assertAlmostEqual(case["step_rise_at_60s_k"], rise_q, places=11)
                self.assertAlmostEqual(case["step_temperature_at_60s_k"], temp_q, places=11)
                self.assertAlmostEqual(case["step_rise_fraction_of_steady_at_60s"], rise_q / steady, places=12)
        self.assertAlmostEqual(computed["cases"][0]["thermal_time_constant_s"], 9.65, places=12)
        self.assertAlmostEqual(computed["cases"][0]["steady_state_temperature_rise_k"], 19.3, places=12)
        self.assertAlmostEqual(computed["cases"][0]["half_life_s"], 6.688870292403473, places=10)
        self.assertAlmostEqual(computed["cases"][1]["thermal_time_constant_s"], 13.05, places=12)
        self.assertAlmostEqual(computed["cases"][1]["steady_state_temperature_rise_k"], 26.1, places=12)
        self.assertAlmostEqual(computed["cases"][1]["half_life_s"], 9.045570706307286, places=10)
        joined = " ".join(example["warnings"])
        self.assertIn("ILLUSTRATIVE SYNTHETIC PARAMETERS ONLY", joined)
        self.assertIn("C_th=0.05 J/K", joined)
        self.assertIn("synthetic", joined.lower())
        self.assertIn("must not be attributed", joined.lower())
        self.assertIn("not FEA", joined)
        self.assertIn("not an L4 calibration", joined)

    # -- shared formulas/units/limitations/markdown -------------------------
    def test_formulas_units_and_limitations(self) -> None:
        formulas = self.payload["formulas"]
        for key in (
            "first_order_ode",
            "time_constant",
            "steady_state_rise",
            "step_response_rise",
            "step_response_temperature",
            "time_to_fraction",
            "half_life",
            "time_to_target_rise",
            "pulse_energy",
            "pulse_response",
            "piecewise_recursion",
            "via_array",
            "series_parallel",
        ):
            self.assertIn(key, formulas)
            self.assertIsInstance(formulas[key], str)
            self.assertTrue(formulas[key].strip())
        self.assertIn("C_th * dT/dt", formulas["first_order_ode"])
        self.assertIn("R_th * C_th", formulas["time_constant"])
        self.assertIn("expm1", formulas["step_response_rise"])
        self.assertIn("log1p", formulas["time_to_fraction"])
        self.assertIn("t_on", formulas["pulse_response"])
        self.assertIn("unconditionally stable", formulas["piecewise_recursion"])
        self.assertIn("n_vias", formulas["via_array"])
        self.assertIn("R_extra", formulas["via_array"])
        units = self.payload["units"]
        for key in (
            "thermal_capacitance_j_per_k",
            "thermal_resistance_k_per_w",
            "thermal_conductance_w_per_k",
            "power_w",
            "energy_j",
            "time_s",
            "time_constant_s",
            "temperature_k",
            "temperature_rise_k",
        ):
            self.assertIn(key, units)
            self.assertTrue(str(units[key]).strip())
        self.assertEqual(units["thermal_capacitance_j_per_k"], "J/K")
        self.assertEqual(units["thermal_resistance_k_per_w"], "K/W")
        self.assertEqual(units["time_constant_s"], "s")
        limitations = self.payload["limitations"]
        self.assertIsInstance(limitations, list)
        self.assertGreaterEqual(len(limitations), 8)
        for item in limitations:
            self.assertIsInstance(item, str)
            self.assertTrue(item.strip())
        joined = " ".join(limitations).lower()
        for keyword in (
            "not_released",
            "not a thermal design release",
            "single-node",
            "spatial",
            "temperature-dependent",
            "convection",
            "radiation",
            "contact",
            "spreading",
            "coupling",
            "no thermal capacitance",
            "not measured",
            "not fea",
            "l4",
            "curated_not_reproduced",
            "unconditionally stable",
        ):
            self.assertIn(keyword, joined, f"limitations missing keyword {keyword!r}")

    def test_markdown_contains_required_content(self) -> None:
        md = self.markdown
        for token in (
            "NOT_RELEASED",
            "thermal_dynamic_examples_v017.json",
            V014_REL,
            V015_REL,
            V014_SHA256,
            V015_SHA256,
            FINELINE_ID,
            TI_ID,
            "fineline2021_recorded_193k_per_w_array_16_and_40_steady_state",
            "ti2013_recorded_261k_per_w_array_16_and_40_steady_state",
            "illustrative_first_order_step_and_characteristic_times",
            "illustrative_single_pulse_and_three_pulse_train",
            "illustrative_via_array_parallel_paths_and_series_parallel",
            "illustrative_recorded_via_resistance_with_synthetic_heat_capacity",
            "ILLUSTRATIVE SYNTHETIC PARAMETERS ONLY",
            "CURATED_NOT_REPRODUCED",
            "12.0625",
            "4.8250",
            "16.3125",
            "6.5250",
            "0.0767",
            "20.0",
            "10.0",
            "13.862943611",
            "46.051701860",
            "3.934693403",
            "31.477547223",
            "8.522452777",
            "5.914689059",
            "3.587440257",
            "4.606364471",
            "0.742115028",
            "**7.5 K/W**",
            "9.6500",
            "13.0500",
            "19.3000",
            "26.1000",
            "12.199926785",
            "16.498346585",
            "19.261515953",
            "25.837043283",
            "python -m unittest tests.test_thermal_dynamic_v017 -v",
            "python -m unittest tests.test_thermal -v",
            "convection",
            "radiation",
            "FR4",
            "contact",
            "temperature-dependent",
            "spatial",
            "single-node",
            "not FEA",
            "not an L4 calibration",
            "no heat capacity is fabricated",
        ):
            self.assertIn(token, md, f"markdown missing {token!r}")
        self.assertNotIn("fabrication-ready", md.lower())
        self.assertNotIn("safe to energize", md.lower())

    def test_summary_and_checks_consistent_with_actual_content(self) -> None:
        summary = self.payload["summary"]
        self.assertEqual(
            summary["curated_steady_state_combination_examples"],
            len(self.payload["curated_steady_state_combinations"]),
        )
        self.assertEqual(summary["illustrative_examples_computed"], len(self.payload["illustrative_examples"]))
        self.assertEqual(summary["material_or_geometry_defaults_built_into_module"], 0)
        self.assertEqual(summary["curated_heat_capacities_fabricated"], 0)
        self.assertEqual(summary["transient_results_presented_as_measured_or_fea"], 0)
        self.assertEqual(summary["l4_measurements_calibrated"], 0)
        # illustrative examples never claim curated status; curated examples never claim transient results
        for example in self.payload["illustrative_examples"]:
            self.assertNotIn("CURATED_NOT_REPRODUCED", json.dumps(example["warnings"]))
            self.assertIsNone(example["source_case_id"])
            self.assertIsNone(example["source_dataset"])
        for example in self.payload["curated_steady_state_combinations"]:
            self.assertFalse(example["computed"]["transient_computed"])
            self.assertIsNone(example["inputs_si"]["thermal_capacitance_j_per_k"])
        # every boolean check stored in illustrative computed payloads is True
        step = self.illustrative["illustrative_first_order_step_and_characteristic_times"]["computed"]["checks"]
        for key, value in step.items():
            if isinstance(value, bool):
                self.assertTrue(value, key)
        pulse = self.illustrative["illustrative_single_pulse_and_three_pulse_train"]["computed"]["pulse_train"]["checks"]
        for key, value in pulse.items():
            if isinstance(value, bool):
                self.assertTrue(value, key)
        array_checks = self.illustrative["illustrative_via_array_parallel_paths_and_series_parallel"]["computed"]["checks"]
        self.assertTrue(all(array_checks.values()))
        mixed_checks = self.illustrative["illustrative_recorded_via_resistance_with_synthetic_heat_capacity"]["computed"]["checks"]
        self.assertTrue(all(mixed_checks.values()))


if __name__ == "__main__":
    unittest.main()
