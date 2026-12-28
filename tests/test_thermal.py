"""Tests for the L0 thermal-resistance module (V0.1.6) and its example artifact.

Covers:
* formula numerics / unit scaling for plane wall, rectangular pillar,
  cylindrical radial shell and via barrel;
* series / parallel combinations, temperature rise and inverse functions;
* strict input validation (non-positive, non-finite, booleans, negative
  resistances, zero area, overflow);
* the optional 1-D nodal network solver (solution, energy balance, rejection of
  floating/singular/invalid networks);
* the synthesized-artifact contract of
  ``artifacts/analytical/thermal_examples_v016.json`` / ``.md``: strict JSON,
  compact size, curated dataset hashes, source-field provenance, independent
  recomputation through the module, no absolute host paths;
* absence of built-in material thermal-conductivity defaults.

All tests are read-only with respect to datasets, module and artifacts.
"""

from __future__ import annotations

import hashlib
import inspect
import json
import math
import re
import unittest
from pathlib import Path
from typing import Any

import planarmag.analytical as analytical_pkg
from planarmag.analytical import thermal as thermal
from planarmag.analytical.conductor import via_barrel_area
from planarmag.analytical.thermal import (
    ThermalNetworkResult,
    ThermalResistanceEdge,
    area_from_thermal_resistance,
    cylindrical_radial_thermal_resistance,
    plane_wall_thermal_resistance,
    power_from_temperature_rise,
    rectangular_pillar_thermal_resistance,
    solve_thermal_network_1d,
    temperature_rise_k,
    thermal_conductance_w_per_k,
    thermal_conductivity_from_resistance,
    thermal_resistance_from_temperature_rise,
    thermal_resistance_parallel,
    thermal_resistance_series,
    via_barrel_thermal_resistance,
    via_sleeve_thermal_resistance,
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
ARTIFACT_JSON = ROOT / "artifacts" / "analytical" / "thermal_examples_v016.json"
ARTIFACT_MD = ROOT / "artifacts" / "analytical" / "thermal_examples_v016.md"
MAX_JSON_BYTES = 100 * 1024

BAD_POSITIVE_VALUES = (0.0, -1.0, -0.0001, float("nan"), float("inf"), float("-inf"), True, False, "1.0", None)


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


# ---------------------------------------------------------------------------
# Analytical formulas
# ---------------------------------------------------------------------------


class TestPlaneWallAndPillar(unittest.TestCase):
    def test_plane_wall_formula(self) -> None:
        # R = L / (k A) = 2e-3 / (0.5 * 4e-4) = 10 K/W
        r = plane_wall_thermal_resistance(2e-3, 4e-4, 0.5)
        self.assertAlmostEqual(r, 10.0, places=12)
        self.assertEqual(plane_wall_thermal_resistance(1.0, 1.0, 1.0), 1.0)

    def test_plane_wall_scaling(self) -> None:
        base = plane_wall_thermal_resistance(2e-3, 4e-4, 0.5)
        self.assertAlmostEqual(plane_wall_thermal_resistance(4e-3, 4e-4, 0.5), 2.0 * base, places=12)
        self.assertAlmostEqual(plane_wall_thermal_resistance(2e-3, 8e-4, 0.5), 0.5 * base, places=12)
        self.assertAlmostEqual(plane_wall_thermal_resistance(2e-3, 4e-4, 1.0), 0.5 * base, places=12)

    def test_rectangular_pillar_formula_and_equivalence(self) -> None:
        r = rectangular_pillar_thermal_resistance(0.01, 0.002, 0.001, 20.0)
        self.assertAlmostEqual(r, 250.0, places=9)
        self.assertAlmostEqual(
            r,
            plane_wall_thermal_resistance(0.01, 0.002 * 0.001, 20.0),
            places=12,
        )
        # 1 cm^2, 1 cm long, k=1 -> R = 1 / 1e-4 * 1e-2 = 100 K/W
        self.assertAlmostEqual(rectangular_pillar_thermal_resistance(0.01, 0.01, 0.01, 1.0), 100.0, places=9)


class TestCylindricalAndVia(unittest.TestCase):
    def test_cylindrical_radial_formula(self) -> None:
        r1, r2, length, k = 5e-3, 6e-3, 0.1, 0.3
        expected = math.log(r2 / r1) / (2.0 * math.pi * k * length)
        r = cylindrical_radial_thermal_resistance(r1, r2, length, k)
        self.assertAlmostEqual(r, expected, places=14)
        self.assertAlmostEqual(r, 0.9672458998655868, places=12)

    def test_cylindrical_radial_log_unit_ratio(self) -> None:
        # r2/r1 = e -> ln = 1 -> R = 1/(2*pi*k*L) = 1/(2*pi) for k=L=1
        r = cylindrical_radial_thermal_resistance(1.0, math.e, 1.0, 1.0)
        self.assertAlmostEqual(r, 1.0 / (2.0 * math.pi), places=14)
        # R scales as 1/L and 1/k
        base = cylindrical_radial_thermal_resistance(1.0, 2.0, 1.0, 1.0)
        self.assertAlmostEqual(cylindrical_radial_thermal_resistance(1.0, 2.0, 2.0, 1.0), base / 2.0, places=14)
        self.assertAlmostEqual(cylindrical_radial_thermal_resistance(1.0, 2.0, 1.0, 4.0), base / 4.0, places=14)

    def test_cylindrical_radial_invalid_radius_order(self) -> None:
        for r1, r2 in ((6e-3, 5e-3), (5e-3, 5e-3)):
            with self.assertRaises(ValueError):
                cylindrical_radial_thermal_resistance(r1, r2, 0.1, 0.3)

    def test_via_barrel_fineline_and_area_identity(self) -> None:
        d, b, length, k = 250e-6, 25e-6, 1.6e-3, 384.0
        area = via_barrel_area(d, b)
        self.assertAlmostEqual(area, 2.159844949342983e-08, places=20)
        r = via_barrel_thermal_resistance(d, b, length, k)
        # R = l / (lambda * A) = 192.91464... K/W (curated recomputation: 192.915 K/W)
        self.assertAlmostEqual(r, length / (k * area), places=14)
        self.assertAlmostEqual(r, 192.91508253563072, places=10)
        self.assertAlmostEqual(r, plane_wall_thermal_resistance(length, area, k), places=14)
        self.assertLess(abs(r - 193.0) / 193.0, 0.0005)
        self.assertAlmostEqual(via_sleeve_thermal_resistance(d, b, length, k), r, places=14)

    def test_via_barrel_fineline_printed_area_and_air_parallel(self) -> None:
        r_exact = via_barrel_thermal_resistance(250e-6, 25e-6, 1.6e-3, 384.0)
        r_printed = plane_wall_thermal_resistance(1.6e-3, 0.021588e-6, 384.0)
        self.assertAlmostEqual(r_printed, 193.00846149095173, places=9)
        self.assertLess(abs(r_printed - 193.0) / 193.0, 0.0001)
        r_air = thermal_resistance_parallel([r_exact, 1244712.0])
        self.assertAlmostEqual(r_air, 192.8851876989899, places=8)
        self.assertLess(r_air, r_exact)
        self.assertGreater(r_air, r_exact - 0.05)

    def test_via_barrel_ti_geometry_conversions(self) -> None:
        # TI AN-2020 Table 1: drill radius 0.01524 cm, plating 0.00175 cm, length 0.165 cm, k=4 W/(cm K)
        r_outer = 0.01524 * 1e-2
        b = 0.00175 * 1e-2
        length = 0.165 * 1e-2
        k = 4.0 * 100.0
        r_inner = r_outer - b
        d_finished = 2.0 * r_inner
        area_annulus = math.pi * (r_outer**2 - r_inner**2)
        area_barrel = via_barrel_area(d_finished, b)
        self.assertLess(abs(area_barrel - area_annulus), 1e-20)
        self.assertLess(abs(area_barrel - 0.000157951e-4) / 0.000157951e-4, 1e-5)
        r = via_barrel_thermal_resistance(d_finished, b, length, k)
        self.assertAlmostEqual(r, 261.15623897531435, places=10)
        self.assertAlmostEqual(r, plane_wall_thermal_resistance(length, area_annulus, k), places=12)
        # TI thin-wall annular-area formula and R=(L/k)/A
        self.assertAlmostEqual(r, (length / k) / area_annulus, places=12)
        self.assertLess(abs(r - 261.0) / 261.0, 0.001)
        self.assertAlmostEqual(thermal_resistance_parallel([r] * 16), 16.322264935957147, places=10)
        self.assertAlmostEqual(thermal_resistance_parallel([r] * 40), 6.528905974382859, places=10)

    def test_via_barrel_differs_from_radial_wall_geometry(self) -> None:
        # Axial barrel conduction and radial wall conduction are different quantities.
        d, b, length, k = 250e-6, 25e-6, 1.6e-3, 384.0
        r_axial = via_barrel_thermal_resistance(d, b, length, k)
        r_radial = cylindrical_radial_thermal_resistance(d / 2.0, d / 2.0 + b, length, k)
        self.assertGreater(r_axial, 100.0 * r_radial)


class TestSeriesParallelAndRise(unittest.TestCase):
    def test_series(self) -> None:
        self.assertAlmostEqual(thermal_resistance_series([2.0, 3.0, 5.0]), 10.0, places=14)
        self.assertAlmostEqual(thermal_resistance_series([1.25]), 1.25, places=14)
        self.assertAlmostEqual(thermal_resistance_series([0.0, 1.5, 0.0]), 1.5, places=14)
        self.assertEqual(thermal_resistance_series([0.0, 0.0]), 0.0)
        # accepts tuples and generators
        self.assertAlmostEqual(thermal_resistance_series((1.0, 2.0)), 3.0, places=14)
        self.assertAlmostEqual(thermal_resistance_series(iter([1.0, 2.0, 3.0])), 6.0, places=14)

    def test_parallel(self) -> None:
        # 10 || 40 = 400/50 = 8 K/W
        self.assertAlmostEqual(thermal_resistance_parallel([10.0, 40.0]), 8.0, places=14)
        self.assertAlmostEqual(thermal_resistance_parallel([7.5]), 7.5, places=14)
        self.assertAlmostEqual(thermal_resistance_parallel([1.0, 1.0, 1.0, 1.0]), 0.25, places=14)
        self.assertAlmostEqual(thermal_resistance_parallel([2.0] * 20), 0.1, places=14)
        # conductance additivity
        r_eq = thermal_resistance_parallel([3.0, 4.0, 12.0])
        self.assertAlmostEqual(1.0 / r_eq, 1.0 / 3.0 + 1.0 / 4.0 + 1.0 / 12.0, places=13)
        self.assertAlmostEqual(r_eq, 1.5, places=12)
        # symmetry
        self.assertAlmostEqual(
            thermal_resistance_parallel([2.0, 3.0, 7.0]),
            thermal_resistance_parallel([7.0, 2.0, 3.0]),
            places=14,
        )

    def test_conductance(self) -> None:
        self.assertAlmostEqual(thermal_conductance_w_per_k(2.0), 0.5, places=14)
        r = via_barrel_thermal_resistance(250e-6, 25e-6, 1.6e-3, 384.0)
        self.assertAlmostEqual(thermal_conductance_w_per_k(r), 1.0 / r, places=15)
        self.assertAlmostEqual(thermal_conductance_w_per_k(r) * r, 1.0, places=14)

    def test_temperature_rise(self) -> None:
        self.assertAlmostEqual(temperature_rise_k(2.0, 1.0), 2.0, places=14)
        self.assertAlmostEqual(temperature_rise_k(0.0, 10.0), 0.0, places=14)
        self.assertEqual(temperature_rise_k(10.0, 0.0), 0.0)
        self.assertEqual(temperature_rise_k(0.0, 0.0), 0.0)
        r = via_barrel_thermal_resistance(250e-6, 25e-6, 1.6e-3, 384.0)
        self.assertAlmostEqual(temperature_rise_k(0.25, r), 0.25 * r, places=12)

    def test_power_and_resistance_from_rise(self) -> None:
        self.assertAlmostEqual(power_from_temperature_rise(2.0, 1.0), 2.0, places=14)
        self.assertAlmostEqual(power_from_temperature_rise(10.0, 4.0), 2.5, places=14)
        self.assertEqual(power_from_temperature_rise(0.0, 4.0), 0.0)
        self.assertAlmostEqual(thermal_resistance_from_temperature_rise(10.0, 4.0), 2.5, places=14)
        self.assertEqual(thermal_resistance_from_temperature_rise(0.0, 4.0), 0.0)
        # round trips
        for power, resistance in ((2.0, 1.5), (0.25, 192.915), (4.0, 8.0)):
            dt = temperature_rise_k(power, resistance)
            self.assertAlmostEqual(thermal_resistance_from_temperature_rise(dt, power), resistance, places=11)
            self.assertAlmostEqual(power_from_temperature_rise(dt, resistance), power, places=11)


class TestInverses(unittest.TestCase):
    def test_conductivity_inverse_round_trip(self) -> None:
        length, area, k = 1.0e-3, 1.0e-4, 10.0
        r = plane_wall_thermal_resistance(length, area, k)
        self.assertAlmostEqual(r, 1.0, places=14)
        self.assertAlmostEqual(thermal_conductivity_from_resistance(length, area, r), k, places=11)
        for length, area, k in ((1.6e-3, 2.159844949342983e-08, 384.0), (0.165e-2, 1.5795142464086082e-08, 400.0)):
            r = plane_wall_thermal_resistance(length, area, k)
            self.assertAlmostEqual(thermal_conductivity_from_resistance(length, area, r), k, places=6)

    def test_area_inverse_round_trip(self) -> None:
        length, area, k = 1.0e-3, 1.0e-4, 10.0
        r = plane_wall_thermal_resistance(length, area, k)
        self.assertAlmostEqual(area_from_thermal_resistance(length, k, r), area, places=15)
        for length, area, k in ((1.6e-3, 2.159844949342983e-08, 384.0), (2e-3, 4e-4, 0.5)):
            r = plane_wall_thermal_resistance(length, area, k)
            self.assertAlmostEqual(area_from_thermal_resistance(length, k, r), area, delta=area * 1e-11)

    def test_unit_scaling_consistency(self) -> None:
        # Expressing lengths in mm-scaled SI factors must not change the physical result.
        # L = 2 mm -> 2e-3 m; A = 400 mm^2 -> 4e-4 m^2; k = 0.5 W/(m K)
        r_si = plane_wall_thermal_resistance(2e-3, 4e-4, 0.5)
        r_from_mm = plane_wall_thermal_resistance(2 * 1e-3, 400 * 1e-6, 0.5)
        self.assertAlmostEqual(r_si, r_from_mm, places=12)
        # Feeding mm numeric values without SI conversion scales R by (1e-3 / 1e-6) = 1e-3:
        # 2 mm / (0.5 * 400 mm^2) = 0.01 (in mm-based units) = 10 K/W * 1e-3.
        self.assertAlmostEqual(plane_wall_thermal_resistance(2.0, 400.0, 0.5), r_si * 1e-3, places=12)
        # TI cm -> SI equals direct metre inputs
        r_cm = via_barrel_thermal_resistance(2 * (0.01524 - 0.00175) * 1e-2, 0.00175 * 1e-2, 0.165 * 1e-2, 4.0 * 100.0)
        r_m = via_barrel_thermal_resistance(2.698e-4, 1.75e-5, 1.65e-3, 400.0)
        self.assertAlmostEqual(r_cm, r_m, places=12)


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


class TestValidation(unittest.TestCase):
    def test_plane_wall_rejects_bad_inputs(self) -> None:
        for bad in BAD_POSITIVE_VALUES:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    plane_wall_thermal_resistance(bad, 1e-4, 1.0)
                with self.assertRaises(ValueError):
                    plane_wall_thermal_resistance(1e-3, bad, 1.0)
                with self.assertRaises(ValueError):
                    plane_wall_thermal_resistance(1e-3, 1e-4, bad)

    def test_rectangular_pillar_rejects_bad_inputs(self) -> None:
        for bad in BAD_POSITIVE_VALUES:
            for args in (
                (bad, 1e-3, 1e-3, 1.0),
                (1e-3, bad, 1e-3, 1.0),
                (1e-3, 1e-3, bad, 1.0),
                (1e-3, 1e-3, 1e-3, bad),
            ):
                with self.assertRaises(ValueError):
                    rectangular_pillar_thermal_resistance(*args)

    def test_cylindrical_radial_rejects_bad_inputs(self) -> None:
        for bad in BAD_POSITIVE_VALUES:
            for args in (
                (bad, 2.0, 1.0, 1.0),
                (1.0, bad, 1.0, 1.0),
                (1.0, 2.0, bad, 1.0),
                (1.0, 2.0, 1.0, bad),
            ):
                with self.assertRaises(ValueError):
                    cylindrical_radial_thermal_resistance(*args)

    def test_via_barrel_rejects_bad_inputs(self) -> None:
        for bad in BAD_POSITIVE_VALUES:
            for args in (
                (bad, 25e-6, 1.6e-3, 384.0),
                (250e-6, bad, 1.6e-3, 384.0),
                (250e-6, 25e-6, bad, 384.0),
                (250e-6, 25e-6, 1.6e-3, bad),
            ):
                with self.assertRaises(ValueError):
                    via_barrel_thermal_resistance(*args)
                with self.assertRaises(ValueError):
                    via_sleeve_thermal_resistance(*args)

    def test_series_parallel_reject_bad_sequences_and_values(self) -> None:
        for func in (thermal_resistance_series, thermal_resistance_parallel):
            for bad_seq in ([], (), "12", b"12", 5.0, None, [1.0, float("nan")], [1.0, float("inf")], [1.0, -2.0], [1.0, True]):
                with self.subTest(func=func.__name__, bad=bad_seq):
                    with self.assertRaises(ValueError):
                        func(bad_seq)
        # zero is allowed in series but rejected in parallel
        self.assertEqual(thermal_resistance_series([0.0, 0.0]), 0.0)
        with self.assertRaises(ValueError):
            thermal_resistance_parallel([1.0, 0.0])
        with self.assertRaises(ValueError):
            thermal_resistance_parallel([0.0, 0.0])

    def test_zero_area_and_negative_resistance_explicit(self) -> None:
        with self.assertRaises(ValueError):
            plane_wall_thermal_resistance(1e-3, 0.0, 10.0)
        with self.assertRaises(ValueError):
            thermal_resistance_series([1.0, -0.1])
        with self.assertRaises(ValueError):
            thermal_resistance_parallel([1.0, -0.1])
        with self.assertRaises(ValueError):
            temperature_rise_k(1.0, -0.5)
        with self.assertRaises(ValueError):
            temperature_rise_k(-1.0, 0.5)
        with self.assertRaises(ValueError):
            thermal_conductivity_from_resistance(1.0, 1.0, -1.0)
        with self.assertRaises(ValueError):
            area_from_thermal_resistance(1.0, 1.0, -1.0)

    def test_temperature_and_inverse_validation(self) -> None:
        for bad in (float("nan"), float("inf"), float("-inf"), True, "1.0", None):
            with self.assertRaises(ValueError):
                temperature_rise_k(bad, 1.0)
            with self.assertRaises(ValueError):
                temperature_rise_k(1.0, bad)
            with self.assertRaises(ValueError):
                thermal_resistance_from_temperature_rise(bad, 1.0)
            with self.assertRaises(ValueError):
                thermal_resistance_from_temperature_rise(1.0, bad)
            with self.assertRaises(ValueError):
                power_from_temperature_rise(bad, 1.0)
            with self.assertRaises(ValueError):
                power_from_temperature_rise(1.0, bad)
        with self.assertRaises(ValueError):
            temperature_rise_k(1.0, -1.0)
        with self.assertRaises(ValueError):
            thermal_resistance_from_temperature_rise(-1.0, 1.0)
        with self.assertRaises(ValueError):
            thermal_resistance_from_temperature_rise(1.0, 0.0)
        with self.assertRaises(ValueError):
            thermal_resistance_from_temperature_rise(1.0, -1.0)
        with self.assertRaises(ValueError):
            power_from_temperature_rise(-1.0, 1.0)
        with self.assertRaises(ValueError):
            power_from_temperature_rise(1.0, 0.0)
        with self.assertRaises(ValueError):
            power_from_temperature_rise(1.0, -1.0)

    def test_conductance_and_inverse_validation(self) -> None:
        for bad in (0.0, -1.0, float("nan"), float("inf"), float("-inf"), True, "1.0", None):
            with self.assertRaises(ValueError):
                thermal_conductance_w_per_k(bad)
        for func, args_builder in (
            (thermal_conductivity_from_resistance, lambda bad: (1.0, 1.0, bad)),
            (thermal_conductivity_from_resistance, lambda bad: (1.0, bad, 1.0)),
            (thermal_conductivity_from_resistance, lambda bad: (bad, 1.0, 1.0)),
            (area_from_thermal_resistance, lambda bad: (1.0, 1.0, bad)),
            (area_from_thermal_resistance, lambda bad: (1.0, bad, 1.0)),
            (area_from_thermal_resistance, lambda bad: (bad, 1.0, 1.0)),
        ):
            for bad in BAD_POSITIVE_VALUES:
                with self.assertRaises(ValueError):
                    func(*args_builder(bad))

    def test_overflow_is_rejected_with_value_error(self) -> None:
        with self.assertRaises(ValueError):
            plane_wall_thermal_resistance(1e308, 1e-308, 1e-308)  # k*A underflows to 0
        with self.assertRaises(ValueError):
            plane_wall_thermal_resistance(1e308, 1e-50, 1e-50)  # R overflows to inf
        with self.assertRaises(ValueError):
            plane_wall_thermal_resistance(1e308, 1e308, 1e308)  # k*A overflows to inf
        with self.assertRaises(ValueError):
            cylindrical_radial_thermal_resistance(1.0, 2.0, 1e308, 1e308)  # denominator -> inf
        with self.assertRaises(ValueError):
            via_barrel_thermal_resistance(1e-300, 1e-300, 1e308, 1e-308)
        with self.assertRaises(ValueError):
            rectangular_pillar_thermal_resistance(1e308, 1e308, 1e308, 1e-300)
        with self.assertRaises(ValueError):
            temperature_rise_k(1e308, 10.0)
        with self.assertRaises(ValueError):
            thermal_resistance_series([1e308, 1e308])
        with self.assertRaises(ValueError):
            thermal_resistance_parallel([1e-320, 1e-320])
        with self.assertRaises(ValueError):
            thermal_conductance_w_per_k(1e-320)
        with self.assertRaises(ValueError):
            thermal_conductivity_from_resistance(1.0, 1e-308, 1e-308)
        with self.assertRaises(ValueError):
            area_from_thermal_resistance(1.0, 1e-308, 1e-308)


# ---------------------------------------------------------------------------
# Nodal network solver
# ---------------------------------------------------------------------------


class TestThermalNetwork(unittest.TestCase):
    @staticmethod
    def _reference_network() -> ThermalNetworkResult:
        edges = [
            ThermalResistanceEdge(0, 1, 2.0),
            ThermalResistanceEdge(0, 2, 4.0),
            ThermalResistanceEdge(1, 2, 1.0),
        ]
        return solve_thermal_network_1d(3, edges, [0.0, 3.0, 1.0], {0: 300.0})

    def test_reference_network_solution(self) -> None:
        result = self._reference_network()
        self.assertIsInstance(result, ThermalNetworkResult)
        self.assertEqual(len(result.node_temperatures_k), 3)
        self.assertAlmostEqual(result.node_temperatures_k[0], 300.0, places=12)
        self.assertAlmostEqual(result.node_temperatures_k[1], 305.4285714285714, places=10)
        self.assertAlmostEqual(result.node_temperatures_k[2], 305.1428571428571, places=10)
        # handwritten cross-check: 0.5(T1-300)+1.0(T1-T2)=3; 0.25(T2-300)+1.0(T2-T1)=1
        t1, t2 = result.node_temperatures_k[1], result.node_temperatures_k[2]
        self.assertAlmostEqual(0.5 * (t1 - 300.0) + 1.0 * (t1 - t2), 3.0, places=10)
        self.assertAlmostEqual(0.25 * (t2 - 300.0) + 1.0 * (t2 - t1), 1.0, places=10)
        self.assertEqual(result.fixed_nodes, (0,))
        self.assertEqual(len(result.branch_heat_flows_w), 3)
        flows = result.branch_heat_flows_w
        self.assertAlmostEqual(flows[0], (300.0 - t1) / 2.0, places=10)
        self.assertAlmostEqual(flows[1], (300.0 - t2) / 4.0, places=10)
        self.assertAlmostEqual(flows[2], (t1 - t2) / 1.0, places=10)
        self.assertAlmostEqual(flows[0], -2.7142857142857144, places=9)
        self.assertAlmostEqual(flows[1], -1.2857142857142858, places=9)
        self.assertAlmostEqual(flows[2], 0.2857142857142857, places=9)
        self.assertAlmostEqual(result.total_power_injection_w, 4.0, places=12)
        self.assertAlmostEqual(result.boundary_heat_out_w, 4.0, places=10)
        self.assertLess(result.energy_residual_w, 1e-10)

    def test_single_fixed_node_and_empty_edges(self) -> None:
        result = solve_thermal_network_1d(1, [], [0.0], {0: 310.0})
        self.assertEqual(result.node_temperatures_k, (310.0,))
        self.assertEqual(result.branch_heat_flows_w, ())
        self.assertEqual(result.fixed_nodes, (0,))
        self.assertEqual(result.total_power_injection_w, 0.0)
        self.assertEqual(result.boundary_heat_out_w, 0.0)
        self.assertEqual(result.energy_residual_w, 0.0)

    def test_series_chain_equals_series_resistance(self) -> None:
        # node0 fixed 300 K -> R=2 -> node1 -> R=3 -> node2 (5 W injected)
        edges = [ThermalResistanceEdge(0, 1, 2.0), ThermalResistanceEdge(1, 2, 3.0)]
        result = solve_thermal_network_1d(3, edges, [0.0, 0.0, 5.0], {0: 300.0})
        total_r = thermal_resistance_series([2.0, 3.0])
        self.assertAlmostEqual(result.node_temperatures_k[2], 300.0 + 5.0 * total_r, places=10)
        self.assertAlmostEqual(result.node_temperatures_k[1], 300.0 + 5.0 * 2.0, places=10)
        self.assertAlmostEqual(result.branch_heat_flows_w[0], -5.0, places=10)
        self.assertAlmostEqual(result.branch_heat_flows_w[1], -5.0, places=10)
        self.assertAlmostEqual(result.boundary_heat_out_w, 5.0, places=10)
        self.assertLess(result.energy_residual_w, 1e-10)

    def test_two_boundaries_split_flow_like_parallel_paths(self) -> None:
        edges = [ThermalResistanceEdge(0, 1, 2.0), ThermalResistanceEdge(1, 2, 3.0)]
        result = solve_thermal_network_1d(3, edges, [0.0, 6.0, 0.0], {0: 300.0, 2: 300.0})
        # 1/(1/2+1/3) = 1.2 K/W -> T1 = 307.2 K
        self.assertAlmostEqual(result.node_temperatures_k[1], 307.2, places=10)
        self.assertAlmostEqual(result.branch_heat_flows_w[0], -3.6, places=10)
        self.assertAlmostEqual(result.branch_heat_flows_w[1], 2.4, places=10)
        self.assertAlmostEqual(result.boundary_heat_out_w, 6.0, places=10)

    def test_parallel_duplicate_edges_add_conductance(self) -> None:
        edges = [ThermalResistanceEdge(0, 1, 2.0), ThermalResistanceEdge(0, 1, 2.0)]
        result = solve_thermal_network_1d(2, edges, [0.0, 10.0], {0: 300.0})
        # G_total = 0.5 + 0.5 = 1.0 W/K -> T1 = 310 K, each branch -5 W
        self.assertAlmostEqual(result.node_temperatures_k[1], 310.0, places=10)
        self.assertAlmostEqual(result.branch_heat_flows_w[0], -5.0, places=10)
        self.assertAlmostEqual(result.branch_heat_flows_w[1], -5.0, places=10)
        self.assertAlmostEqual(result.boundary_heat_out_w, 10.0, places=10)

    def test_all_nodes_fixed_and_zero_power(self) -> None:
        edges = [ThermalResistanceEdge(0, 1, 2.0)]
        result = solve_thermal_network_1d(2, edges, [0.0, 0.0], {0: 300.0, 1: 320.0})
        self.assertEqual(result.node_temperatures_k, (300.0, 320.0))
        self.assertAlmostEqual(result.branch_heat_flows_w[0], -10.0, places=12)
        self.assertAlmostEqual(result.boundary_heat_out_w, 0.0, places=12)
        self.assertLess(result.energy_residual_w, 1e-12)

    def test_zero_power_equals_uniform_temperature(self) -> None:
        edges = [ThermalResistanceEdge(0, 1, 2.0), ThermalResistanceEdge(1, 2, 5.0)]
        result = solve_thermal_network_1d(3, edges, [0.0, 0.0, 0.0], {0: 298.15})
        for temperature in result.node_temperatures_k:
            self.assertAlmostEqual(temperature, 298.15, places=12)
        self.assertAlmostEqual(result.boundary_heat_out_w, 0.0, places=12)

    def test_negative_injection_represents_heat_removal(self) -> None:
        edges = [ThermalResistanceEdge(0, 1, 2.0)]
        result = solve_thermal_network_1d(2, edges, [0.0, -4.0], {0: 300.0})
        self.assertAlmostEqual(result.node_temperatures_k[1], 292.0, places=12)
        self.assertAlmostEqual(result.boundary_heat_out_w, -4.0, places=12)
        self.assertAlmostEqual(result.total_power_injection_w, -4.0, places=12)

    def test_floating_and_singular_networks_are_rejected(self) -> None:
        # isolated node 2 not connected to fixed node 0
        edges = [ThermalResistanceEdge(0, 1, 1.0)]
        with self.assertRaises(ValueError):
            solve_thermal_network_1d(3, edges, [0.0, 0.0, 1.0], {0: 300.0})
        # component 1-2 has no fixed boundary
        edges2 = [ThermalResistanceEdge(1, 2, 1.0)]
        with self.assertRaises(ValueError):
            solve_thermal_network_1d(3, edges2, [0.0, 1.0, 0.0], {0: 300.0})
        # single unknown node with no edges -> zero matrix
        with self.assertRaises(ValueError):
            solve_thermal_network_1d(2, [], [0.0, 1.0], {0: 300.0})

    def test_invalid_network_inputs_are_rejected(self) -> None:
        good_edge = ThermalResistanceEdge(0, 1, 1.0)
        for bad_nodes in (0, -1, True, False, 1.5, "3", None):
            with self.assertRaises(ValueError):
                solve_thermal_network_1d(bad_nodes, [], [0.0], {0: 300.0})
        # no fixed boundary / empty or non-mapping fixed map
        for bad_fixed in ({}, [], None, {3: 300.0}):
            with self.assertRaises(ValueError):
                solve_thermal_network_1d(2, [good_edge], [0.0, 1.0], bad_fixed)
        # non-finite / bool fixed temperature and bad fixed keys
        for bad_fixed in ({0: float("nan")}, {0: float("inf")}, {0: True}, {True: 300.0}, {-1: 300.0}):
            with self.assertRaises(ValueError):
                solve_thermal_network_1d(2, [good_edge], [0.0, 1.0], bad_fixed)
        # power sequence mismatches / non-finite / string
        for bad_power in ([0.0], [0.0, 1.0, 2.0], [0.0, float("nan")], [0.0, float("inf")], "00", None):
            with self.assertRaises(ValueError):
                solve_thermal_network_1d(2, [good_edge], bad_power, {0: 300.0})
        # power at fixed node must be zero
        with self.assertRaises(ValueError):
            solve_thermal_network_1d(2, [good_edge], [1.0, 0.0], {0: 300.0})
        # invalid edge objects / fields
        for bad_edges in (
            "01",
            [(0, 1, 1.0)],
            [ThermalResistanceEdge(0, 0, 1.0)],
            [ThermalResistanceEdge(0, 2, 1.0)],
            [ThermalResistanceEdge(-1, 1, 1.0)],
            [ThermalResistanceEdge(True, 1, 1.0)],
            [ThermalResistanceEdge(0, 1, 0.0)],
            [ThermalResistanceEdge(0, 1, -1.0)],
            [ThermalResistanceEdge(0, 1, float("nan"))],
            [ThermalResistanceEdge(0, 1, float("inf"))],
            [ThermalResistanceEdge(0, 1, True)],
        ):
            with self.subTest(bad_edges=bad_edges):
                with self.assertRaises(ValueError):
                    solve_thermal_network_1d(2, bad_edges, [0.0, 1.0], {0: 300.0})


# ---------------------------------------------------------------------------
# Module contract: no defaults, exports, docstrings
# ---------------------------------------------------------------------------


class TestModuleContract(unittest.TestCase):
    def test_no_material_default_parameters(self) -> None:
        public_functions = [
            obj
            for name in thermal.__all__
            if inspect.isfunction(obj := getattr(thermal, name))
        ]
        self.assertGreaterEqual(len(public_functions), 14)
        for func in public_functions:
            signature = inspect.signature(func)
            for param_name, param in signature.parameters.items():
                if param_name.startswith("k_") or "resistance_k_per_w" in param_name:
                    self.assertIs(
                        param.default,
                        inspect.Parameter.empty,
                        f"{func.__name__}.{param_name} must not have a built-in default",
                    )
            self.assertTrue((func.__doc__ or "").strip(), f"{func.__name__} needs a docstring")

    def test_module_source_has_no_material_constants_or_i_o(self) -> None:
        source = Path(thermal.__file__).read_text(encoding="utf-8")
        self.assertNotIn("384", source)
        self.assertNotIn("401", source)
        self.assertNotIn("COPPER", source)
        self.assertNotIn("import open", source)
        self.assertNotIn("import json", source)
        self.assertNotIn("Path(", source)
        # k parameters must be required keyword/positional arguments
        sig = inspect.signature(plane_wall_thermal_resistance)
        self.assertIs(sig.parameters["k_w_m_k"].default, inspect.Parameter.empty)
        self.assertIs(sig.parameters["length_m"].default, inspect.Parameter.empty)
        self.assertIs(sig.parameters["area_m2"].default, inspect.Parameter.empty)

    def test_package_exports(self) -> None:
        for name in (
            "plane_wall_thermal_resistance",
            "rectangular_pillar_thermal_resistance",
            "cylindrical_radial_thermal_resistance",
            "via_barrel_thermal_resistance",
            "via_sleeve_thermal_resistance",
            "thermal_resistance_series",
            "thermal_resistance_parallel",
            "thermal_conductance_w_per_k",
            "temperature_rise_k",
            "power_from_temperature_rise",
            "thermal_resistance_from_temperature_rise",
            "thermal_conductivity_from_resistance",
            "area_from_thermal_resistance",
            "solve_thermal_network_1d",
            "ThermalResistanceEdge",
            "ThermalNetworkResult",
        ):
            self.assertTrue(hasattr(analytical_pkg, name), f"planarmag.analytical missing export {name}")
            self.assertIs(getattr(analytical_pkg, name), getattr(thermal, name))

    def test_module_all_matches_public_objects(self) -> None:
        self.assertEqual(len(thermal.__all__), len(set(thermal.__all__)))
        for name in thermal.__all__:
            self.assertTrue(hasattr(thermal, name))


# ---------------------------------------------------------------------------
# Artifact validation
# ---------------------------------------------------------------------------


class TestThermalExamplesArtifact(unittest.TestCase):
    payload: dict[str, Any]
    markdown: str
    rows14: list[dict[str, Any]]
    rows15: list[dict[str, Any]]
    by_case: dict[str, dict[str, Any]]
    curated: dict[str, dict[str, Any]]
    inventory: dict[str, dict[str, Any]]
    illustrative: dict[str, dict[str, Any]]

    @classmethod
    def setUpClass(cls) -> None:
        for path in (V014_PATH, V015_PATH):
            if not path.is_file():
                raise AssertionError(f"curated dataset missing: {path}")
        raw14, cls.rows14 = _load_jsonl(V014_PATH)
        raw15, cls.rows15 = _load_jsonl(V015_PATH)

        def _line_ending_variants(raw: bytes) -> list[bytes]:
            lf = raw.replace(b"\r\n", b"\n")
            crlf = lf.replace(b"\n", b"\r\n")
            out: list[bytes] = []
            for item in (raw, lf, crlf):
                if item not in out:
                    out.append(item)
            return out

        # Documented hashes/sizes were recorded on a Windows CRLF checkout; on
        # Linux git checkout the same text is LF. Accept the exact stored byte
        # form or its equivalent LF/CRLF line-ending variant.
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
            raise AssertionError(f"thermal example JSON artifact missing: {ARTIFACT_JSON}")
        if not ARTIFACT_MD.is_file():
            raise AssertionError(f"thermal example MD artifact missing: {ARTIFACT_MD}")
        payload = _load_strict_json(ARTIFACT_JSON)
        if not isinstance(payload, dict):
            raise AssertionError("thermal artifact must be a JSON object")
        cls.payload = payload
        cls.markdown = ARTIFACT_MD.read_text(encoding="utf-8")
        cls.by_case = {row["case_id"]: row for row in cls.rows14 + cls.rows15}
        cls.curated = {e["example_id"]: e for e in payload["curated_examples"]}
        cls.inventory = {e["case_id"]: e for e in payload["dataset_inventory"]}
        cls.illustrative = {e["example_id"]: e for e in payload["illustrative_examples"]}

    # -- structure ---------------------------------------------------------
    def test_top_level_structure_size_and_finite_numbers(self) -> None:
        self.assertLess(ARTIFACT_JSON.stat().st_size, MAX_JSON_BYTES)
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
            "dataset_inventory",
            "curated_examples",
            "illustrative_examples",
            "limitations",
            "reproduction",
        ):
            self.assertIn(key, self.payload)
        self.assertEqual(self.payload["schema_version"], "1.0")
        self.assertEqual(self.payload["artifact"], "artifacts/analytical/thermal_examples_v016.json")
        self.assertEqual(self.payload["module"], "planarmag.analytical.thermal")
        self.assertEqual(self.payload["module_version"], "0.1.6")
        self.assertIn("NOT_RELEASED", self.payload["disclaimer"])
        for number in _iter_numbers(self.payload):
            self.assertTrue(math.isfinite(number), f"non-finite number in artifact: {number!r}")
        summary = self.payload["summary"]
        self.assertEqual(summary["thermal_topic_curated_records_reviewed"], 6)
        self.assertEqual(summary["recomputable_with_l0_1d_module"], 2)
        self.assertEqual(summary["not_recomputable_with_l0_1d_module"], 4)
        self.assertEqual(summary["curated_examples_computed"], 2)
        self.assertEqual(summary["illustrative_examples_computed"], 3)
        self.assertEqual(summary["material_defaults_built_into_module"], 0)
        self.assertEqual(summary["l4_measurements_calibrated"], 0)
        self.assertEqual(len(self.payload["curated_examples"]), 2)
        self.assertEqual(len(self.payload["illustrative_examples"]), 3)
        self.assertEqual(len(self.payload["dataset_inventory"]), 6)

    def test_dataset_hashes_sizes_and_counts_match_files(self) -> None:
        raw14, _ = _load_jsonl(V014_PATH)
        raw15, _ = _load_jsonl(V015_PATH)
        for key, rel, raw, rows, sha, size in (
            ("v014", V014_REL, raw14, self.rows14, V014_SHA256, V014_SIZE),
            ("v015", V015_REL, raw15, self.rows15, V015_SHA256, V015_SIZE),
        ):
            ds = self.payload["datasets"][key]
            lf = raw.replace(b"\r\n", b"\n")
            crlf = lf.replace(b"\n", b"\r\n")
            variants = (raw, lf, crlf)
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

    # -- inventory provenance ---------------------------------------------
    def test_inventory_matches_curated_records(self) -> None:
        expected_cases = {
            "fineline2021_single_via_thermal_resistance_193k_per_w",
            "ti2013_an2020_single_via_thermal_resistance_261k_per_w",
            "shen2020_optimal_via_diameter_unfilled_0p25mm",
            "gorecki2026_thermal_model_deviation_dc_1p5k",
            "ferroxcube2001_forward_pcb_temp_rise_500khz_32k",
            "pi2025_der1054q_secondary_winding_temp_800v_112c",
        }
        self.assertEqual(set(self.inventory), expected_cases)
        for case_id, item in self.inventory.items():
            row = self.by_case[case_id]
            for field in ("topic", "quantity", "value", "unit", "value_si", "unit_si", "source_kind", "verification_status", "status", "year", "page", "doi", "source_url", "zotero_key"):
                self.assertEqual(item[field], row[field], f"{case_id}.{field} differs from curated JSONL")
            self.assertEqual(item["status"], "CURATED_NOT_REPRODUCED")
            self.assertTrue(item["reason"].strip())
            self.assertIn(item["topic"], ("via_thermal", "planar_transformer_thermal"))
            self.assertEqual(item["dataset"], V014_REL if case_id in {r["case_id"] for r in self.rows14} else V015_REL)
        recomputable = {c for c, i in self.inventory.items() if i["recomputability"] == "recomputable_with_l0_1d_module"}
        not_recomputable = {c for c, i in self.inventory.items() if i["recomputability"] == "not_recomputable_with_l0_1d_module"}
        self.assertEqual(len(recomputable), 2)
        self.assertEqual(len(not_recomputable), 4)
        self.assertEqual(recomputable | not_recomputable, expected_cases)
        linked = {i["linked_example_id"] for i in self.inventory.values() if i["linked_example_id"]}
        self.assertEqual(linked, set(self.curated))
        for case_id in recomputable:
            example = self.curated[self.inventory[case_id]["linked_example_id"]]
            self.assertEqual(example["source_case_id"], case_id)
        for case_id in not_recomputable:
            self.assertIsNone(self.inventory[case_id]["linked_example_id"])
            self.assertNotIn(case_id, {e["source_case_id"] for e in self.payload["curated_examples"]})

    # -- curated examples --------------------------------------------------
    def test_fineline_curated_example_recomputes(self) -> None:
        example = self.curated["fineline2021_via_sleeve_193k_per_w"]
        row = self.by_case["fineline2021_single_via_thermal_resistance_193k_per_w"]
        self.assertEqual(example["source_case_id"], row["case_id"])
        self.assertEqual(example["source_dataset"], V014_REL)
        self.assertFalse(example["is_illustrative"])
        self.assertFalse(example["synthetic_parameters"])
        self.assertTrue(example["is_real_material_or_benchmark"])
        self.assertEqual(example["source_record"]["value"], 193)
        self.assertEqual(example["source_record"]["value_si"], 193.0)
        self.assertEqual(example["source_record"]["status"], "CURATED_NOT_REPRODUCED")
        for field in ("source_kind", "verification_status", "title", "year", "page", "zotero_key", "doi", "source_url", "quote", "scope_limits"):
            self.assertEqual(example["source_provenance"][field], row[field])
        # input conversions tied to actual record fields
        cond = row["conditions"]
        self.assertEqual(cond["via_diameter_um"], 250)
        self.assertEqual(cond["copper_plating_thickness_um"], 25)
        self.assertEqual(cond["pcb_thickness_mm"], 1.6)
        self.assertEqual(cond["copper_thermal_conductivity_w_mk"], 384)
        self.assertEqual(cond["effective_area_mm2"], 0.021588)
        inputs = example["inputs_si"]
        self.assertEqual(inputs["finished_diameter_m"], cond["via_diameter_um"] * 1e-6)
        self.assertEqual(inputs["plating_thickness_m"], cond["copper_plating_thickness_um"] * 1e-6)
        self.assertEqual(inputs["length_m"], cond["pcb_thickness_mm"] * 1e-3)
        self.assertEqual(inputs["k_cu_w_m_k"], float(cond["copper_thermal_conductivity_w_mk"]))
        self.assertEqual(inputs["printed_effective_area_m2"], cond["effective_area_mm2"] * 1e-6)
        self.assertIn("1,244,712 K/W", cond["via_filling"])
        self.assertEqual(inputs["air_column_resistance_k_per_w"], 1244712.0)
        # independent recomputation
        d, b, length, k = inputs["finished_diameter_m"], inputs["plating_thickness_m"], inputs["length_m"], inputs["k_cu_w_m_k"]
        area = via_barrel_area(d, b)
        r = via_barrel_thermal_resistance(d, b, length, k)
        r_printed = plane_wall_thermal_resistance(length, inputs["printed_effective_area_m2"], k)
        r_air = thermal_resistance_parallel([r, inputs["air_column_resistance_k_per_w"]])
        computed = example["computed"]
        self.assertAlmostEqual(computed["via_barrel_area_m2"], area, places=20)
        self.assertAlmostEqual(computed["via_barrel_thermal_resistance_k_per_w"], r, places=11)
        self.assertAlmostEqual(r, 192.91508253563072, places=10)
        self.assertTrue(_rel_close(computed["relative_difference_vs_source_value_pct"], (r - 193.0) / 193.0 * 100.0, 1e-12, 1e-12))
        self.assertLess(abs((r - 193.0) / 193.0), 0.0005)
        self.assertAlmostEqual(computed["thermal_conductance_w_per_k"], 1.0 / r, places=13)
        self.assertAlmostEqual(computed["printed_area_path"]["plane_wall_thermal_resistance_k_per_w"], r_printed, places=11)
        self.assertAlmostEqual(r_printed, 193.00846149095173, places=9)
        self.assertLess(abs((r_printed - 193.0) / 193.0), 0.0001)
        self.assertEqual(computed["printed_area_path"]["effective_area_m2"], inputs["printed_effective_area_m2"])
        self.assertAlmostEqual(computed["area_difference_geometry_vs_printed_pct"], (area - 2.1588e-8) / 2.1588e-8 * 100.0, places=10)
        air = computed["air_parallel_path"]
        self.assertEqual(air["air_column_resistance_k_per_w"], 1244712.0)
        self.assertAlmostEqual(air["parallel_thermal_resistance_k_per_w"], r_air, places=11)
        self.assertAlmostEqual(air["delta_vs_copper_only_k_per_w"], r_air - r, places=12)
        self.assertAlmostEqual(air["copper_resistance_k_per_w"], r, places=11)
        self.assertLess(air["parallel_thermal_resistance_k_per_w"], r)
        self.assertGreater(r_air, r - 0.05)
        self.assertTrue(any("CURATED_NOT_REPRODUCED" in w for w in example["warnings"]))
        self.assertTrue(any("384" in w for w in example["warnings"]))
        self.assertTrue(any("not" in w and ("measured" in w or "FEA" in w) for w in example["warnings"]))

    def test_ti_curated_example_recomputes(self) -> None:
        example = self.curated["ti2013_single_via_261k_per_w"]
        row = self.by_case["ti2013_an2020_single_via_thermal_resistance_261k_per_w"]
        self.assertEqual(example["source_case_id"], row["case_id"])
        self.assertEqual(example["source_dataset"], V015_REL)
        self.assertFalse(example["is_illustrative"])
        self.assertFalse(example["synthetic_parameters"])
        self.assertTrue(example["is_real_material_or_benchmark"])
        self.assertEqual(example["source_record"]["value"], 261)
        self.assertEqual(example["source_record"]["value_si"], 261.0)
        self.assertEqual(example["source_record"]["status"], "CURATED_NOT_REPRODUCED")
        for field in ("source_kind", "verification_status", "title", "year", "page", "zotero_key", "doi", "source_url", "quote", "scope_limits"):
            self.assertEqual(example["source_provenance"][field], row[field])
        cond = row["conditions"]
        inputs = example["inputs_si"]
        r_outer = cond["drill_hole_radius_cm"] * 1e-2
        b = cond["copper_plating_thickness_cm"] * 1e-2
        length = cond["via_length_cm"] * 1e-2
        k = cond["copper_thermal_conductivity_w_per_cm_k"] * 100.0
        self.assertEqual(inputs["drill_hole_radius_outer_barrel_m"], r_outer)
        self.assertEqual(inputs["plating_thickness_m"], b)
        self.assertEqual(inputs["via_length_m"], length)
        self.assertEqual(inputs["k_cu_w_m_k"], k)
        self.assertEqual(inputs["k_cu_w_m_k"], 400.0)
        self.assertAlmostEqual(inputs["finished_hole_radius_m"], r_outer - b, places=15)
        self.assertAlmostEqual(inputs["finished_hole_diameter_m"], 2.0 * (r_outer - b), places=15)
        self.assertAlmostEqual(inputs["outer_barrel_diameter_m"], 2.0 * r_outer, places=15)
        self.assertEqual(inputs["curator_recomputed_area_m2"], cond["curator_recomputed_area_cm2"] * 1e-4)
        self.assertEqual(inputs["curator_recomputed_theta_k_per_w"], cond["curator_recomputed_theta_k_per_w"])
        d_finished = 2.0 * (r_outer - b)
        area = math.pi * (r_outer**2 - (r_outer - b) ** 2)
        self.assertLess(abs(area - via_barrel_area(d_finished, b)), 1e-20)
        r = via_barrel_thermal_resistance(d_finished, b, length, k)
        computed = example["computed"]
        self.assertAlmostEqual(computed["area_from_annulus_geometry_m2"], area, places=20)
        self.assertAlmostEqual(computed["via_barrel_area_m2"], via_barrel_area(d_finished, b), places=20)
        self.assertAlmostEqual(computed["via_barrel_thermal_resistance_k_per_w"], r, places=10)
        self.assertAlmostEqual(computed["plane_wall_with_geometry_area_k_per_w"], r, places=10)
        self.assertAlmostEqual(r, 261.15623897531435, places=9)
        self.assertLess(abs(area - float(cond["curator_recomputed_area_cm2"]) * 1e-4) / (float(cond["curator_recomputed_area_cm2"]) * 1e-4), 1e-5)
        self.assertLess(abs((r - 261.0) / 261.0), 0.001)
        self.assertLess(abs((r - 261.16) / 261.16), 1e-4)
        self.assertTrue(_rel_close(computed["relative_difference_vs_source_value_pct"], (r - 261.0) / 261.0 * 100.0, 1e-12, 1e-12))
        self.assertTrue(_rel_close(computed["relative_difference_vs_curator_recomputed_pct"], (r - 261.16) / 261.16 * 100.0, 1e-12, 1e-12))
        arrays = computed["array_scaling_ideal_equal_parallel"]
        r16 = thermal_resistance_parallel([r] * 16)
        r40 = thermal_resistance_parallel([r] * 40)
        self.assertEqual(arrays["4x4_single_branch_count"], 16)
        self.assertEqual(arrays["40x_single_branch_count"], 40)
        self.assertAlmostEqual(arrays["4x4_computed_k_per_w"], r16, places=10)
        self.assertAlmostEqual(arrays["40x_computed_k_per_w"], r40, places=10)
        self.assertEqual(arrays["4x4_source_recorded_k_per_w"], cond["array_examples_k_per_w"]["4x4_12mil_0p5oz"])
        self.assertEqual(arrays["40x_source_recorded_k_per_w"], cond["array_examples_k_per_w"]["40x_12mil_0p5oz"])
        self.assertAlmostEqual(r16, 16.322264935957147, places=9)
        self.assertAlmostEqual(r40, 6.528905974382859, places=9)
        self.assertLess(abs((r16 - 16.3) / 16.3), 0.002)
        self.assertLess(abs((r40 - 6.525) / 6.525), 0.001)
        self.assertTrue(any("CURATED_NOT_REPRODUCED" in w for w in example["warnings"]))
        self.assertTrue(any("typo" in w for w in example["warnings"]))
        self.assertTrue(any("Table 1" in w for w in example["warnings"]))

    # -- illustrative examples --------------------------------------------
    def test_illustrative_examples_are_flagged_synthetic(self) -> None:
        self.assertEqual(len(self.illustrative), 3)
        self.assertEqual(
            set(self.illustrative),
            {
                "illustrative_plane_wall_inverse_and_rise",
                "illustrative_series_parallel_and_1d_network",
                "illustrative_rectangular_pillar_and_radial_cylinder",
            },
        )
        self.assertTrue(set(self.illustrative).isdisjoint(self.curated))
        for name, example in self.illustrative.items():
            self.assertTrue(example["is_illustrative"], name)
            self.assertTrue(example["synthetic_parameters"], name)
            self.assertFalse(example["is_real_material_or_benchmark"], name)
            self.assertIsNone(example["source_dataset"], name)
            self.assertIsNone(example["source_case_id"], name)
            self.assertTrue(example["category"].startswith("illustrative_"), name)
            self.assertGreaterEqual(len(example["warnings"]), 2, name)
            self.assertTrue(
                any("ILLUSTRATIVE SYNTHETIC PARAMETERS ONLY" in warning for warning in example["warnings"]),
                name,
            )
            self.assertNotIn(name, self.by_case)

    def test_illustrative_plane_wall_recomputes(self) -> None:
        example = self.illustrative["illustrative_plane_wall_inverse_and_rise"]
        inputs = example["inputs_si"]
        self.assertEqual(inputs, {"length_m": 1e-3, "area_m2": 1e-4, "k_w_m_k": 10.0, "power_w": 2.0})
        r = plane_wall_thermal_resistance(inputs["length_m"], inputs["area_m2"], inputs["k_w_m_k"])
        dt = temperature_rise_k(inputs["power_w"], r)
        computed = example["computed"]
        self.assertAlmostEqual(r, 1.0, places=14)
        self.assertAlmostEqual(dt, 2.0, places=14)
        self.assertAlmostEqual(computed["plane_wall_thermal_resistance_k_per_w"], r, places=14)
        self.assertAlmostEqual(computed["temperature_rise_k"], dt, places=14)
        self.assertAlmostEqual(computed["thermal_conductance_w_per_k"], thermal_conductance_w_per_k(r), places=14)
        self.assertAlmostEqual(
            computed["recovered_thermal_conductivity_w_m_k"],
            thermal_conductivity_from_resistance(inputs["length_m"], inputs["area_m2"], r),
            places=12,
        )
        self.assertAlmostEqual(
            computed["recovered_area_m2"],
            area_from_thermal_resistance(inputs["length_m"], inputs["k_w_m_k"], r),
            places=15,
        )
        self.assertAlmostEqual(
            computed["thermal_resistance_from_temperature_rise_k_per_w"],
            thermal_resistance_from_temperature_rise(dt, inputs["power_w"]),
            places=12,
        )
        self.assertAlmostEqual(
            computed["power_from_temperature_rise_w"],
            power_from_temperature_rise(dt, r),
            places=12,
        )

    def test_illustrative_network_recomputes(self) -> None:
        example = self.illustrative["illustrative_series_parallel_and_1d_network"]
        inputs = example["inputs_si"]
        self.assertEqual(inputs["series_resistances_k_per_w"], [2.0, 3.0, 5.0])
        self.assertEqual(inputs["parallel_resistances_k_per_w"], [10.0, 40.0])
        series = thermal_resistance_series(inputs["series_resistances_k_per_w"])
        parallel = thermal_resistance_parallel(inputs["parallel_resistances_k_per_w"])
        net_inputs = inputs["network"]
        self.assertEqual(net_inputs["n_nodes"], 3)
        edges = [
            ThermalResistanceEdge(edge["node_a"], edge["node_b"], edge["resistance_k_per_w"])
            for edge in net_inputs["edges"]
        ]
        fixed = {int(key): value for key, value in net_inputs["fixed_temperatures_k"].items()}
        result = solve_thermal_network_1d(net_inputs["n_nodes"], edges, net_inputs["power_w"], fixed)
        computed = example["computed"]
        self.assertAlmostEqual(series, 10.0, places=14)
        self.assertAlmostEqual(parallel, 8.0, places=14)
        self.assertAlmostEqual(computed["series_thermal_resistance_k_per_w"], series, places=14)
        self.assertAlmostEqual(computed["parallel_thermal_resistance_k_per_w"], parallel, places=14)
        stored = computed["network"]
        self.assertEqual(len(stored["node_temperatures_k"]), 3)
        for a, b in zip(stored["node_temperatures_k"], result.node_temperatures_k):
            self.assertAlmostEqual(a, b, places=10)
        for a, b in zip(stored["branch_heat_flows_w"], result.branch_heat_flows_w):
            self.assertAlmostEqual(a, b, places=10)
        self.assertEqual(stored["fixed_nodes"], list(result.fixed_nodes))
        self.assertAlmostEqual(stored["total_power_injection_w"], result.total_power_injection_w, places=12)
        self.assertAlmostEqual(stored["boundary_heat_out_w"], result.boundary_heat_out_w, places=10)
        self.assertEqual(stored["energy_residual_w"], result.energy_residual_w)
        self.assertLess(result.energy_residual_w, 1e-10)
        self.assertAlmostEqual(result.node_temperatures_k[1], 305.4285714285714, places=10)
        self.assertAlmostEqual(result.node_temperatures_k[2], 305.1428571428571, places=10)
        self.assertAlmostEqual(result.boundary_heat_out_w, 4.0, places=10)
        self.assertTrue(computed["network_checks"]["energy_balance_closes"])
        self.assertAlmostEqual(computed["network_checks"]["node_1_rise_above_boundary_k"], result.node_temperatures_k[1] - 300.0, places=10)
        self.assertAlmostEqual(computed["network_checks"]["node_2_rise_above_boundary_k"], result.node_temperatures_k[2] - 300.0, places=10)

    def test_illustrative_geometry_helpers_recompute(self) -> None:
        example = self.illustrative["illustrative_rectangular_pillar_and_radial_cylinder"]
        pillar = example["inputs_si"]["pillar"]
        radial = example["inputs_si"]["radial_shell"]
        pillar_area = pillar["width_m"] * pillar["thickness_m"]
        pillar_r = rectangular_pillar_thermal_resistance(
            pillar["length_m"], pillar["width_m"], pillar["thickness_m"], pillar["k_w_m_k"]
        )
        pillar_dt = temperature_rise_k(pillar["power_w"], pillar_r)
        radial_r = cylindrical_radial_thermal_resistance(
            radial["inner_radius_m"], radial["outer_radius_m"], radial["length_m"], radial["k_w_m_k"]
        )
        computed = example["computed"]
        self.assertAlmostEqual(pillar_area, 2e-6, places=18)
        self.assertAlmostEqual(pillar_r, 250.0, places=9)
        self.assertAlmostEqual(pillar_dt, 25.0, places=9)
        self.assertAlmostEqual(computed["pillar_cross_section_area_m2"], pillar_area, places=18)
        self.assertAlmostEqual(computed["pillar_thermal_resistance_k_per_w"], pillar_r, places=10)
        self.assertAlmostEqual(computed["pillar_temperature_rise_k"], pillar_dt, places=10)
        self.assertAlmostEqual(computed["radial_shell_radius_ratio"], 1.2, places=14)
        self.assertAlmostEqual(computed["radial_shell_thermal_resistance_k_per_w"], radial_r, places=14)
        self.assertAlmostEqual(radial_r, 0.9672458998655868, places=12)
        self.assertAlmostEqual(
            computed["radial_shell_thermal_conductance_w_per_k"],
            thermal_conductance_w_per_k(radial_r),
            places=14,
        )

    # -- shared warnings/formulas/markdown --------------------------------
    def test_formulas_units_and_limitations(self) -> None:
        formulas = self.payload["formulas"]
        for key in (
            "plane_wall",
            "rectangular_pillar",
            "cylindrical_radial_shell",
            "via_barrel_axial",
            "series",
            "parallel",
            "conductance",
            "temperature_rise",
            "thermal_resistance_from_rise",
            "power_from_rise",
            "thermal_conductivity_inverse",
            "area_inverse",
            "network",
        ):
            self.assertIn(key, formulas)
            self.assertIsInstance(formulas[key], str)
            self.assertTrue(formulas[key].strip())
        units = self.payload["units"]
        for key in ("length_m", "area_m2", "k_w_m_k", "thermal_resistance_k_per_w", "thermal_conductance_w_per_k", "power_w", "temperature_rise_k"):
            self.assertIn(key, units)
        limitations = self.payload["limitations"]
        self.assertIsInstance(limitations, list)
        self.assertGreaterEqual(len(limitations), 8)
        joined = " ".join(limitations).lower()
        for keyword in (
            "not_released",
            "convection",
            "radiation",
            "contact",
            "transient",
            "anisotropy",
            "fr4",
            "no thermal conductivity",
            "curated_not_reproduced",
            "not a thermal design release",
        ):
            self.assertIn(keyword, joined, f"limitations missing keyword {keyword!r}")
        for item in limitations:
            self.assertIsInstance(item, str)
            self.assertTrue(item.strip())

    def test_markdown_contains_required_content(self) -> None:
        md = self.markdown
        for token in (
            "NOT_RELEASED",
            "thermal_examples_v016.json",
            V014_REL,
            V015_REL,
            V014_SHA256,
            V015_SHA256,
            "fineline2021_single_via_thermal_resistance_193k_per_w",
            "ti2013_an2020_single_via_thermal_resistance_261k_per_w",
            "shen2020_optimal_via_diameter_unfilled_0p25mm",
            "gorecki2026_thermal_model_deviation_dc_1p5k",
            "ferroxcube2001_forward_pcb_temp_rise_500khz_32k",
            "pi2025_der1054q_secondary_winding_temp_800v_112c",
            "fineline2021_via_sleeve_193k_per_w",
            "ti2013_single_via_261k_per_w",
            "illustrative_plane_wall_inverse_and_rise",
            "illustrative_series_parallel_and_1d_network",
            "illustrative_rectangular_pillar_and_radial_cylinder",
            "ILLUSTRATIVE SYNTHETIC PARAMETERS ONLY",
            "CURATED_NOT_REPRODUCED",
            "not_recomputable_with_l0_1d_module",
            "192.915083",
            "193.008461",
            "261.156239",
            "16.3222649",
            "6.52890597",
            "305.428571",
            "305.142857",
            "0.9672459",
            "python -m unittest tests.test_thermal -v",
            "convection",
            "radiation",
            "FR4",
            "contact",
            "anisotropy",
        ):
            self.assertIn(token, md, f"markdown missing {token!r}")
        self.assertNotIn("fabrication-ready", md.lower())
        self.assertNotIn("safe to energize", md.lower())

    def test_curated_examples_have_complete_provenance(self) -> None:
        for name, example in self.curated.items():
            row = self.by_case[example["source_case_id"]]
            self.assertEqual(example["source_dataset"], V014_REL if row in self.rows14 else V015_REL)
            self.assertEqual(example["source_case_id"], row["case_id"])
            for field in ("source_kind", "verification_status", "title", "year", "page", "zotero_key", "doi", "source_url"):
                self.assertEqual(example["source_provenance"][field], row[field], f"{name}.{field}")
            self.assertIsInstance(example["warnings"], list)
            self.assertGreaterEqual(len(example["warnings"]), 4)
            self.assertTrue(all(isinstance(w, str) and w.strip() for w in example["warnings"]))
            self.assertTrue(example["purpose"].strip())
            self.assertTrue(example["assessment"]["summary"].strip())

    def test_summary_consistent_with_actual_statuses(self) -> None:
        recomputable = [i for i in self.payload["dataset_inventory"] if i["recomputability"] == "recomputable_with_l0_1d_module"]
        not_recomputable = [i for i in self.payload["dataset_inventory"] if i["recomputability"] == "not_recomputable_with_l0_1d_module"]
        self.assertEqual(self.payload["summary"]["recomputable_with_l0_1d_module"], len(recomputable))
        self.assertEqual(self.payload["summary"]["not_recomputable_with_l0_1d_module"], len(not_recomputable))
        for item in not_recomputable:
            self.assertEqual(set(item.keys()) & {"computed", "recomputed_value", "recomputed_value_si"}, set())
        for example in self.payload["illustrative_examples"]:
            self.assertNotIn("CURATED_NOT_REPRODUCED", json.dumps(example["warnings"]))


if __name__ == "__main__":
    unittest.main()
