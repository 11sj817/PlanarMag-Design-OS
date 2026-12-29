"""Boundary-hardening tests for thermal.py and thermal_dynamic.py (V0.1.8).

Covers the P3 / boundary items from the V0.1.7 analytical-module audit plus
the V0.1.8 transient-module robustness contract:

* absolute temperatures in the nodal thermal network must be strictly > 0 K
  (fixed boundaries and solved unknown nodes), with no silent non-positive
  temperatures;
* singular, floating, non-finite, overflowing or ill-conditioned networks
  raise ``ValueError``; stiff-but-connected networks may use the deterministic
  row-equilibration fallback and must still pass the energy-balance check;
* mappings are not accepted where a sequence of numeric values is required,
  while integral node indices (including NumPy integers when available) are
  accepted;
* extreme thermal_dynamic inputs (R_th, C_th, time, power, segment duration,
  cumulative time, segment count, via count) either return finite valid values
  or raise ``ValueError`` -- never ``inf``/``nan`` or a leaked ``OverflowError``
  / ``MemoryError``;
* positive quantities that would underflow to zero (time constants, steady or
  transient rises, energies, pulse tails, dt/tau steps) raise ``ValueError``;
* normal-domain values and precision remain compatible with the V0.1.6 /
  V0.1.7 tests and example artifacts.

All tests are read-only with respect to datasets, modules and artifacts.
"""

from __future__ import annotations

import itertools
import math
import unittest

from planarmag.analytical import thermal as thermal
from planarmag.analytical import thermal_dynamic as td
from planarmag.analytical.thermal import ThermalResistanceEdge, solve_thermal_network_1d
from planarmag.analytical.thermal_dynamic import PowerSegment


def _rel_close(observed: float, expected: float, rel: float, abs_tol: float = 0.0) -> bool:
    return abs(observed - expected) <= max(rel * max(abs(observed), abs(expected)), abs_tol)


def _iter_result_numbers(value):
    if isinstance(value, bool):
        return
    if isinstance(value, (int, float)):
        yield float(value)
    elif isinstance(value, tuple):
        for item in value:
            yield from _iter_result_numbers(item)
    elif hasattr(value, "__dataclass_fields__"):
        for name in value.__dataclass_fields__:
            yield from _iter_result_numbers(getattr(value, name))


class TestThermalHardening(unittest.TestCase):
    def test_fixed_absolute_temperature_must_be_positive_kelvin(self) -> None:
        edge = ThermalResistanceEdge(0, 1, 1.0)
        for bad in (0.0, -0.0, -1.0, -300.0, float("nan"), float("inf"), float("-inf"), True, False, "300", None):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    solve_thermal_network_1d(2, [edge], [0.0, 1.0], {0: bad})
        # all-fixed networks validate absolute temperatures too
        with self.assertRaises(ValueError):
            solve_thermal_network_1d(2, [edge], [0.0, 0.0], {0: 300.0, 1: -5.0})
        with self.assertRaises(ValueError):
            solve_thermal_network_1d(2, [edge], [0.0, 0.0], {0: 300.0, 1: 0.0})
        # tiny but strictly positive kelvin remains valid
        result = solve_thermal_network_1d(2, [edge], [0.0, 0.0], {0: 1e-300})
        self.assertTrue(all(math.isfinite(t) and t > 0.0 for t in result.node_temperatures_k))
        self.assertAlmostEqual(result.node_temperatures_k[0], 1e-300, places=323)
        self.assertAlmostEqual(result.node_temperatures_k[1], 1e-300, places=323)

    def test_solved_unknown_temperature_must_stay_positive_kelvin(self) -> None:
        edge = ThermalResistanceEdge(0, 1, 1.0)
        # T1 = 300 + (-300 * 1) = 0 K -> rejected
        with self.assertRaises(ValueError):
            solve_thermal_network_1d(2, [edge], [0.0, -300.0], {0: 300.0})
        # T1 = 300 - 1e6 K -> negative absolute temperature -> rejected
        with self.assertRaises(ValueError):
            solve_thermal_network_1d(2, [edge], [0.0, -1e6], {0: 300.0})
        # moderate heat removal stays positive and remains accepted
        result = solve_thermal_network_1d(2, [edge], [0.0, -4.0], {0: 300.0})
        self.assertAlmostEqual(result.node_temperatures_k[1], 296.0, places=12)
        self.assertAlmostEqual(result.boundary_heat_out_w, -4.0, places=12)

    def test_singular_floating_and_nonfinite_network_paths_raise_value_error(self) -> None:
        edge = ThermalResistanceEdge(0, 1, 1.0)
        # floating component 1-2 with no boundary
        with self.assertRaises(ValueError):
            solve_thermal_network_1d(3, [ThermalResistanceEdge(1, 2, 1.0)], [0.0, 1.0, 0.0], {0: 300.0})
        # isolated unknown node
        with self.assertRaises(ValueError):
            solve_thermal_network_1d(3, [edge], [0.0, 0.0, 1.0], {0: 300.0})
        # zero matrix
        with self.assertRaises(ValueError):
            solve_thermal_network_1d(2, [], [0.0, 1.0], {0: 300.0})
        # conductance * boundary temperature overflows the right-hand side
        with self.assertRaises(ValueError):
            solve_thermal_network_1d(2, [ThermalResistanceEdge(0, 1, 1e-300)], [0.0, 0.0], {0: 1e308})
        # two huge unknown-node powers overflow/are non-finite in the solve
        with self.assertRaises(ValueError):
            solve_thermal_network_1d(
                3,
                [ThermalResistanceEdge(0, 1, 1.0), ThermalResistanceEdge(1, 2, 1.0)],
                [0.0, 1e308, 1e308],
                {0: 300.0},
            )
        # all-fixed branch flow overflow is rejected, not returned as inf
        with self.assertRaises(ValueError):
            solve_thermal_network_1d(
                2,
                [ThermalResistanceEdge(0, 1, 1e-300)],
                [0.0, 0.0],
                {0: 1e308, 1: 1e-300},
            )
        # missing / non-finite / bool edge resistance and self-loop remain rejected
        for bad_edge in (
            ThermalResistanceEdge(0, 0, 1.0),
            ThermalResistanceEdge(0, 1, 0.0),
            ThermalResistanceEdge(0, 1, -1.0),
            ThermalResistanceEdge(0, 1, float("nan")),
            ThermalResistanceEdge(0, 1, float("inf")),
            ThermalResistanceEdge(0, 1, True),
        ):
            with self.assertRaises(ValueError):
                solve_thermal_network_1d(2, [bad_edge], [0.0, 1.0], {0: 300.0})

    def test_stiff_connected_network_runs_equilibrated_fallback_with_balance(self) -> None:
        # R ratio 1e12 previously tripped the unscaled pivot threshold.  The
        # row-equilibrated retry solves the temperatures accurately enough for
        # the strict energy-balance residual check to pass.
        edges = [ThermalResistanceEdge(0, 1, 1e-6), ThermalResistanceEdge(1, 2, 1e6)]
        result = solve_thermal_network_1d(3, edges, [0.0, 0.0, 1.0], {0: 300.0})
        self.assertTrue(all(math.isfinite(t) and t > 0.0 for t in result.node_temperatures_k))
        self.assertAlmostEqual(result.node_temperatures_k[1], 300.000001, places=6)
        self.assertTrue(_rel_close(result.node_temperatures_k[2], 1000300.000001, 1e-10))
        self.assertAlmostEqual(result.branch_heat_flows_w[0], -1.0, places=5)
        self.assertAlmostEqual(result.branch_heat_flows_w[1], -1.0, places=9)
        self.assertAlmostEqual(result.boundary_heat_out_w, 1.0, places=6)
        self.assertLess(result.energy_residual_w, 1e-7)
        # Extreme 1e24 conductance contrast solves mathematically but cannot
        # meet the strict branch-flow residual in double precision; it must
        # raise ValueError rather than return an unbalanced result.
        extreme = [ThermalResistanceEdge(0, 1, 1e-12), ThermalResistanceEdge(1, 2, 1e12)]
        with self.assertRaises(ValueError):
            solve_thermal_network_1d(3, extreme, [0.0, 0.0, 1.0], {0: 300.0})

    def test_mapping_inputs_are_rejected_where_sequences_are_required(self) -> None:
        for func in (thermal.thermal_resistance_series, thermal.thermal_resistance_parallel):
            with self.subTest(func=func.__name__):
                with self.assertRaises(ValueError):
                    func({1.0: 2.0})  # type: ignore[arg-type]
        edge = ThermalResistanceEdge(0, 1, 1.0)
        with self.assertRaises(ValueError):
            solve_thermal_network_1d(2, {0: edge}, [0.0, 1.0], {0: 300.0})  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            solve_thermal_network_1d(2, [edge], {0: 0.0, 1: 1.0}, {0: 300.0})  # type: ignore[arg-type]
        # normal sequence forms remain accepted
        self.assertEqual(thermal.thermal_resistance_series((1.0, 2.0)), 3.0)
        self.assertEqual(thermal.thermal_resistance_parallel(iter([2.0, 2.0])), 1.0)
        # integers too large for a finite float raise ValueError, not OverflowError
        for call in (
            lambda: thermal.plane_wall_thermal_resistance(10**400, 1.0, 1.0),
            lambda: thermal.thermal_resistance_series([10**400]),
            lambda: thermal.thermal_resistance_parallel([10**400]),
        ):
            with self.assertRaises(ValueError):
                call()

    def test_integral_node_indices_accept_numpy_integers_when_available(self) -> None:
        try:
            import numpy as np
        except Exception:  # pragma: no cover - optional dependency
            self.skipTest("numpy not installed")
        edge_np = ThermalResistanceEdge(np.int64(0), np.int64(1), 1.0)
        result_np = solve_thermal_network_1d(
            np.int64(2), [edge_np], [0.0, 3.0], {np.int64(0): 300.0}
        )
        result_py = solve_thermal_network_1d(2, [ThermalResistanceEdge(0, 1, 1.0)], [0.0, 3.0], {0: 300.0})
        self.assertEqual(result_np.node_temperatures_k, result_py.node_temperatures_k)
        self.assertEqual(result_np.fixed_nodes, (0,))
        # floats/bools remain invalid even if numerically integral
        for bad_index in (1.0, True, False):
            with self.assertRaises(ValueError):
                solve_thermal_network_1d(2, [ThermalResistanceEdge(bad_index, 1, 1.0)], [0.0, 1.0], {0: 300.0})

    def test_original_formula_values_and_reference_network_unchanged(self) -> None:
        r = thermal.via_barrel_thermal_resistance(250e-6, 25e-6, 1.6e-3, 384.0)
        self.assertAlmostEqual(r, 192.91508253563072, places=10)
        self.assertAlmostEqual(thermal.via_sleeve_thermal_resistance(250e-6, 25e-6, 1.6e-3, 384.0), r, places=14)
        self.assertAlmostEqual(thermal.plane_wall_thermal_resistance(2e-3, 4e-4, 0.5), 10.0, places=14)
        self.assertAlmostEqual(thermal.cylindrical_radial_thermal_resistance(5e-3, 6e-3, 0.1, 0.3), 0.9672458998655868, places=12)
        self.assertEqual(thermal.thermal_resistance_series([0.0, 2.0, 3.0]), 5.0)
        self.assertAlmostEqual(thermal.thermal_resistance_parallel([10.0, 40.0]), 8.0, places=14)
        edges = [
            ThermalResistanceEdge(0, 1, 2.0),
            ThermalResistanceEdge(0, 2, 4.0),
            ThermalResistanceEdge(1, 2, 1.0),
        ]
        result = solve_thermal_network_1d(3, edges, [0.0, 3.0, 1.0], {0: 300.0})
        self.assertAlmostEqual(result.node_temperatures_k[1], 305.4285714285714, places=10)
        self.assertAlmostEqual(result.node_temperatures_k[2], 305.1428571428571, places=10)
        self.assertLess(result.energy_residual_w, 1e-10)


class TestThermalDynamicHardening(unittest.TestCase):
    def test_extreme_time_constant_and_steady_boundaries(self) -> None:
        with self.assertRaises(ValueError):
            td.thermal_time_constant_s(1e308, 10.0)  # tau -> inf
        with self.assertRaises(ValueError):
            td.thermal_time_constant_s(1e-300, 1e-300)  # tau underflows to 0
        with self.assertRaises(ValueError):
            td.steady_state_temperature_rise_k(1e308, 10.0)  # P*R -> inf
        with self.assertRaises(ValueError):
            td.steady_state_temperature_rise_k(1e-300, 1e-300)  # positive rise underflows to 0
        self.assertEqual(td.steady_state_temperature_rise_k(0.0, 2.5), 0.0)
        # huge Python integers overflow float conversion -> ValueError (not OverflowError)
        with self.assertRaises(ValueError):
            td.thermal_time_constant_s(10**400, 1.0)
        with self.assertRaises(ValueError):
            td.steady_state_temperature_rise_k(10**400, 2.5)
        # finite large/tiny representable values still work
        self.assertEqual(td.thermal_time_constant_s(1.0, 1e308), 1e308)
        self.assertTrue(
            _rel_close(td.steady_state_temperature_rise_k(1e-200, 1e-100), 1e-300, 1e-12)
        )

    def test_step_response_extremes_and_absolute_temperature_boundaries(self) -> None:
        # t/tau overflow is a benign saturation limit; t/tau underflow is rejected
        self.assertEqual(td.step_response_temperature_rise_k(1e308, 1.0, 1.0, 1e-308), 1.0)
        with self.assertRaises(ValueError):
            td.step_response_temperature_rise_k(5e-324, 1.0, 1.0, 1e308)
        with self.assertRaises(ValueError):
            td.step_response_temperature_rise_k(1.0, 1e-300, 1e-300, 1.0)  # steady underflow
        with self.assertRaises(ValueError):
            td.step_response_temperature_rise_k(1.0, 1e308, 10.0, 1.0)  # steady overflow
        # zero time / zero power return exactly 0 after validation
        self.assertEqual(td.step_response_temperature_rise_k(0.0, 4.0, 2.5, 8.0), 0.0)
        self.assertEqual(td.step_response_temperature_rise_k(10.0, 0.0, 2.5, 8.0), 0.0)
        # absolute ambient temperature must be finite and strictly > 0 K
        for bad_ambient in (0.0, -0.0, -1.0, -300.0, float("nan"), float("inf"), float("-inf"), True, False, "300", None):
            with self.subTest(bad_ambient=bad_ambient):
                with self.assertRaises(ValueError):
                    td.step_response_temperature_k(5.0, 4.0, 2.5, 8.0, bad_ambient)
        self.assertEqual(td.step_response_temperature_k(0.0, 4.0, 2.5, 8.0, 5e-324), 5e-324)
        with self.assertRaises(ValueError):
            td.step_response_temperature_k(1e308, 1e308, 1.0, 1.0, 1e308)  # ambient + rise -> inf
        self.assertEqual(td.step_response_temperature_k(0.0, 4.0, 2.5, 8.0, 1.7e308), 1.7e308)
        # normal closed-form value is unchanged
        r, c, p = 2.5, 8.0, 4.0
        tau = td.thermal_time_constant_s(r, c)
        self.assertAlmostEqual(
            td.step_response_temperature_rise_k(tau, p, r, c),
            6.321205588285577,
            places=12,
        )

    def test_characteristic_time_underflow_and_overflow_paths(self) -> None:
        # tau * log term overflows for fraction close to 1 and huge tau
        with self.assertRaises(ValueError):
            td.time_to_temperature_rise_fraction_s(math.nextafter(1.0, 0.0), 1.0, 1e308)
        # tiny tau and tiny fraction underflow to 0 -> rejected
        with self.assertRaises(ValueError):
            td.time_to_temperature_rise_fraction_s(5e-324, 1.0, 5e-324)
        with self.assertRaises(ValueError):
            td.time_to_temperature_rise_k(5e-324, 1.0, 1.0, 5e-324)
        # target close to steady with huge tau overflows the logarithm product
        with self.assertRaises(ValueError):
            td.time_to_temperature_rise_k(
                math.nextafter(1e154, 0.0), 1.0, 1e154, 1e154
            )
        with self.assertRaises(ValueError):
            td.time_to_temperature_rise_k(10.0, 4.0, 2.5, 8.0)  # target >= steady
        # normal precision unchanged
        self.assertAlmostEqual(td.half_life_s(2.5, 8.0), 13.862943611198906, places=12)
        self.assertAlmostEqual(td.time_to_temperature_rise_fraction_s(0.9, 2.5, 8.0), 46.05170185988092, places=11)

    def test_pulse_energy_and_pulse_response_boundaries(self) -> None:
        self.assertEqual(td.pulse_energy_j(0.0, 10.0), 0.0)
        with self.assertRaises(ValueError):
            td.pulse_energy_j(1e308, 10.0)  # overflow
        with self.assertRaises(ValueError):
            td.pulse_energy_j(1e-300, 1e-300)  # positive energy underflows to 0
        # pulse tail underflow at finite time is rejected (docstring: never exactly zero)
        with self.assertRaises(ValueError):
            td.pulse_temperature_rise_k(1e308, 1.0, 1.0, 1.0, 1e-308)
        # time / tau or pulse duration / tau underflow
        with self.assertRaises(ValueError):
            td.pulse_temperature_rise_k(5e-324, 1.0, 1.0, 1.0, 1e308)
        with self.assertRaises(ValueError):
            td.pulse_temperature_rise_k(1.0, 1.0, 5e-324, 1.0, 1e308)
        # steady-state overflow inside the pulse
        with self.assertRaises(ValueError):
            td.pulse_temperature_rise_k(1.0, 1e308, 1.0, 10.0, 1.0)
        # zero time / zero power still return exactly 0
        self.assertEqual(td.pulse_temperature_rise_k(0.0, 4.0, 10.0, 2.5, 8.0), 0.0)
        self.assertEqual(td.pulse_temperature_rise_k(5.0, 0.0, 10.0, 2.5, 8.0), 0.0)
        # normal pulse continuity and small positive tail preserved
        r, c, p, t_on = 2.5, 8.0, 4.0, 10.0
        tau = td.thermal_time_constant_s(r, c)
        peak = td.pulse_temperature_rise_k(t_on, p, t_on, r, c)
        self.assertAlmostEqual(peak, 3.934693402873666, places=12)
        self.assertAlmostEqual(td.pulse_temperature_rise_k(t_on, p, t_on, r, c), peak, places=15)
        far_tail = td.pulse_temperature_rise_k(100.0 * tau, p, t_on, r, c)
        self.assertGreater(far_tail, 0.0)
        self.assertLess(far_tail, 1e-15)

    def test_simulate_piecewise_overflow_underflow_and_stability(self) -> None:
        # underflow of dt/tau, P*R, positive-power rise, and P*duration
        with self.assertRaises(ValueError):
            td.simulate_piecewise_constant_power([PowerSegment(1e-300, 1.0)], 1.0, 1e308)
        with self.assertRaises(ValueError):
            td.simulate_piecewise_constant_power([PowerSegment(1.0, 1e-300)], 1e-300, 1.0)
        with self.assertRaises(ValueError):
            td.simulate_piecewise_constant_power([PowerSegment(1e-3, 5e-324)], 1.0, 1.0)
        with self.assertRaises(ValueError):
            td.simulate_piecewise_constant_power(
                [PowerSegment(1e-300, 1e-300)], 1.0, 1.0, initial_rise_k=1.0
            )
        # energy overflow and cumulative time overflow
        with self.assertRaises(ValueError):
            td.simulate_piecewise_constant_power([PowerSegment(10.0, 1e308)], 1.0, 1.0)
        with self.assertRaises(ValueError):
            td.simulate_piecewise_constant_power(
                [PowerSegment(1e308, 0.0), PowerSegment(1e308, 0.0)], 1.0, 1.0
            )
        # cumulative timestamp that would not advance is rejected
        with self.assertRaises(ValueError):
            td.simulate_piecewise_constant_power(
                [PowerSegment(1e20, 0.0), PowerSegment(1e-20, 0.0)], 1.0, 1.0
            )
        # segment-count cap (100000 allowed, 100001 rejected without overflow)
        with self.assertRaises(ValueError):
            td.simulate_piecewise_constant_power([PowerSegment(1.0, 0.0)] * 100001, 1.0, 1.0)
        # mapping segments rejected; generator segments accepted
        with self.assertRaises(ValueError):
            td.simulate_piecewise_constant_power({0: PowerSegment(1.0, 1.0)}, 1.0, 1.0)  # type: ignore[arg-type]
        gen_result = td.simulate_piecewise_constant_power(
            (PowerSegment(1.0, 2.0) for _ in range(3)), 1.0, 1.0
        )
        list_result = td.simulate_piecewise_constant_power([PowerSegment(1.0, 2.0)] * 3, 1.0, 1.0)
        self.assertEqual(gen_result, list_result)
        self.assertTrue(all(math.isfinite(n) for n in _iter_result_numbers(gen_result)))
        # extreme but representable limits remain finite
        long_on = td.simulate_piecewise_constant_power([PowerSegment(1e308, 1.0)], 1.0, 1e-308)
        self.assertEqual(long_on.temperature_rises_k[-1], 1.0)
        self.assertTrue(all(math.isfinite(n) for n in _iter_result_numbers(long_on)))
        long_off = td.simulate_piecewise_constant_power([PowerSegment(1e308, 0.0)], 1.0, 1.0)
        self.assertEqual(long_off.temperature_rises_k[-1], 0.0)
        self.assertTrue(all(math.isfinite(n) for n in _iter_result_numbers(long_off)))
        # negative initial rise and negative/non-finite model parameters rejected
        for bad_initial in (-1.0, -1e-9, float("nan"), float("inf"), True, "0"):
            with self.assertRaises(ValueError):
                td.simulate_piecewise_constant_power(
                    [PowerSegment(1.0, 1.0)], 1.0, 1.0, initial_rise_k=bad_initial
                )
        # 10000-segment precision regression from V0.1.7 remains exact to tolerance
        r, c, p = 2.5, 8.0, 4.0
        tau = td.thermal_time_constant_s(r, c)
        closed = td.step_response_temperature_rise_k(tau, p, r, c)
        result = td.simulate_piecewise_constant_power([PowerSegment(tau / 10000.0, p)] * 10000, r, c)
        self.assertTrue(_rel_close(result.temperature_rises_k[-1], closed, 1e-12, 1e-13))

    def test_piecewise_query_upfront_validation_and_underflow(self) -> None:
        # a later segment with overflowing P*R is rejected even for t_s = 0
        bad_history = [PowerSegment(1.0, 1.0), PowerSegment(1.0, 1e308)]
        with self.assertRaises(ValueError):
            td.piecewise_power_temperature_rise_k(0.0, bad_history, 10.0, 1.0)
        # total duration overflow
        with self.assertRaises(ValueError):
            td.piecewise_power_temperature_rise_k(
                1.0, [PowerSegment(1e308, 0.0), PowerSegment(1e308, 0.0)], 1.0, 1.0
            )
        # step / tau underflow
        with self.assertRaises(ValueError):
            td.piecewise_power_temperature_rise_k(1e-300, [PowerSegment(1e-300, 1.0)], 1.0, 1e308)
        # query beyond history already rejected; mapping segments rejected
        segments = [PowerSegment(10.0, 4.0), PowerSegment(10.0, 0.0)]
        with self.assertRaises(ValueError):
            td.piecewise_power_temperature_rise_k(20.0 + 1e-9, segments, 2.5, 8.0)
        with self.assertRaises(ValueError):
            td.piecewise_power_temperature_rise_k(0.0, {0: segments[0]}, 2.5, 8.0)  # type: ignore[arg-type]
        self.assertEqual(td.piecewise_power_temperature_rise_k(0.0, segments, 2.5, 8.0), 0.0)
        # normal boundary agreement with simulate is preserved
        result = td.simulate_piecewise_constant_power(segments, 2.5, 8.0)
        for t, rise in zip(result.time_points_s, result.temperature_rises_k):
            self.assertAlmostEqual(td.piecewise_power_temperature_rise_k(t, segments, 2.5, 8.0), rise, places=12)
        # benign saturation limit for huge time / tiny tau remains finite
        self.assertEqual(
            td.piecewise_power_temperature_rise_k(1e308, [PowerSegment(1e308, 1.0)], 1.0, 1e-308),
            1.0,
        )
        # max segment count applies to this API as well
        with self.assertRaises(ValueError):
            td.piecewise_power_temperature_rise_k(0.0, [PowerSegment(1.0, 0.0)] * 100001, 1.0, 1.0)

    def test_via_array_large_count_and_extra_path_sequences(self) -> None:
        # large counts are evaluated analytically (no huge list allocation)
        for n_vias in (10**6, 10**12, 10**100):
            with self.subTest(n_vias=n_vias):
                observed = td.via_array_thermal_resistance(n_vias, 193.0)
                self.assertTrue(math.isfinite(observed) and observed > 0.0)
                self.assertTrue(_rel_close(observed, 193.0 / float(n_vias), 1e-12))
        with self.assertRaises(ValueError):
            td.via_array_thermal_resistance(10**400, 193.0)  # int/float overflow
        huge = 10**12
        with_extras = td.via_array_thermal_resistance(huge, 193.0, [100.0, 240.0])
        expected = 1.0 / (huge / 193.0 + 1.0 / 100.0 + 1.0 / 240.0)
        self.assertTrue(_rel_close(with_extras, expected, 1e-12))
        self.assertAlmostEqual(
            td.via_array_thermal_resistance(16, 12.0, [100.0, 240.0]),
            thermal.thermal_resistance_parallel([12.0] * 16 + [100.0, 240.0]),
            places=15,
        )
        # extras validation still runs for huge counts and rejects mappings/empty
        for bad_extras in ([], (), "100", {100.0: 1.0}, [0.0], [-1.0], [float("nan")], [True], [1e-320]):
            with self.subTest(bad_extras=bad_extras):
                with self.assertRaises(ValueError):
                    td.via_array_thermal_resistance(huge, 193.0, bad_extras)  # type: ignore[arg-type]
        # generator extras accepted for normal counts
        self.assertAlmostEqual(
            td.via_array_thermal_resistance(16, 12.0, (v for v in (100.0, 240.0))),
            td.via_array_thermal_resistance(16, 12.0, [100.0, 240.0]),
            places=15,
        )

    def test_series_parallel_mapping_and_overflow_paths(self) -> None:
        with self.assertRaises(ValueError):
            td.series_parallel_thermal_resistance({0: [1.0]})  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            td.series_parallel_thermal_resistance([{0: 1.0}])  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            td.series_parallel_thermal_resistance([[1.0], []])
        with self.assertRaises(ValueError):
            td.series_parallel_thermal_resistance([[1e308], [1e308]])  # series overflow
        with self.assertRaises(ValueError):
            td.series_parallel_thermal_resistance([[1e-320]])  # parallel conductance overflow
        # normal values and generators remain supported
        self.assertAlmostEqual(td.series_parallel_thermal_resistance([[8.0, 24.0], [1.5]]), 7.5, places=14)
        self.assertAlmostEqual(
            td.series_parallel_thermal_resistance((tuple(group) for group in ((8.0, 24.0), (1.5,)))),
            7.5,
            places=14,
        )

    def test_all_public_apis_finite_or_value_error_on_extreme_grids(self) -> None:
        vals = (5e-324, 1e-300, 1e-200, 1.0, 1e200, 1e308)
        nonneg = (0.0, 0.5, 1.0, 1e200, 1e308)

        def check(label: str, func, arg_sets, *, allow_zero: bool = True) -> None:
            for args in arg_sets:
                try:
                    result = func(*args)
                except ValueError:
                    continue
                except Exception as exc:  # pragma: no cover - failure path
                    self.fail(f"{label}{args!r} leaked {type(exc).__name__}: {exc}")
                if isinstance(result, float):
                    self.assertTrue(math.isfinite(result), f"{label}{args!r} returned {result!r}")
                    if not allow_zero:
                        self.assertGreater(result, 0.0, f"{label}{args!r} returned {result!r}")
                else:
                    for number in _iter_result_numbers(result):
                        self.assertTrue(math.isfinite(number), f"{label}{args!r} returned non-finite {number!r}")

        check("thermal_time_constant_s", td.thermal_time_constant_s, itertools.product(vals, vals), allow_zero=False)
        check("steady_state_temperature_rise_k", td.steady_state_temperature_rise_k, itertools.product(nonneg, vals))
        check("step_response_temperature_rise_k", td.step_response_temperature_rise_k, itertools.product(nonneg, nonneg, vals, vals))
        check("step_response_temperature_k", td.step_response_temperature_k, itertools.product(nonneg, nonneg, vals, vals, vals), allow_zero=False)
        check(
            "time_to_temperature_rise_fraction_s",
            td.time_to_temperature_rise_fraction_s,
            ((f, r, c) for f in (5e-324, 0.5, math.nextafter(1.0, 0.0)) for r in vals for c in vals),
            allow_zero=False,
        )
        check("time_to_temperature_rise_k", td.time_to_temperature_rise_k, itertools.product(vals, vals, vals, vals), allow_zero=False)
        check("half_life_s", td.half_life_s, itertools.product(vals, vals), allow_zero=False)
        check("pulse_energy_j", td.pulse_energy_j, itertools.product(nonneg, vals))
        check("pulse_temperature_rise_k", td.pulse_temperature_rise_k, itertools.product(nonneg, nonneg, vals, vals, vals))
        check(
            "simulate_piecewise_constant_power",
            td.simulate_piecewise_constant_power,
            (([PowerSegment(d, p)], r, c) for d in vals for p in (0.0, 0.5, 1e200) for r in vals for c in vals),
        )
        check(
            "piecewise_power_temperature_rise_k",
            td.piecewise_power_temperature_rise_k,
            (([PowerSegment(d, p)], t, r, c) for d in vals for p in (0.0, 0.5, 1e200) for t in nonneg for r in vals for c in vals),
        )
        check(
            "via_array_thermal_resistance",
            td.via_array_thermal_resistance,
            ((n, r) for n in (1, 10**6, 10**400) for r in vals),
            allow_zero=False,
        )
        check(
            "series_parallel_thermal_resistance",
            td.series_parallel_thermal_resistance,
            (([a, b],) for a in vals for b in vals),
            allow_zero=False,
        )


if __name__ == "__main__":
    unittest.main()
