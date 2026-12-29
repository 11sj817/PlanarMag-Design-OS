"""Deterministic L0 first-order lumped transient thermal tools and via-array combinations.

V0.1.7 research module layered on top of :mod:`planarmag.analytical.thermal`
(V0.1.6).  It adds single-node first-order transient analytics (step response,
pulse response, piecewise-constant power recursion) and steady-state via-array /
multi-path thermal-resistance combinations.  These are research-only L0
analytical tools: they are not a thermal design release, not experimentally
validated, not FEA and not a substitute for a thermal solver or hardware
review.

SI conventions
--------------
* thermal capacitance: ``J/K`` (suffix ``_j_per_k``)
* thermal resistance: ``K/W`` (suffix ``_k_per_w``)
* power / heat flow: ``W`` (suffix ``_w``)
* energy: ``J`` (suffix ``_j``)
* time / time constant: ``s`` (suffix ``_s``)
* absolute temperature: ``K`` (suffix ``_k``)
* temperature rise / difference: ``K`` (suffix ``_k``; 1 K == 1 degC difference)

No material or geometry defaults
--------------------------------
No thermal capacitance, thermal resistance, material property, geometry or
via-count default is built in.  Every ``r_th_k_per_w``, ``c_th_j_per_k`` and
``single_via_r_th`` must be supplied by the caller from an explicit source
(curated record, measurement or clearly labelled illustrative parameter).  The
numbers appearing in docstrings are illustrative arithmetic only, never
material data.

Model scope
-----------
Single-node first-order lumped model with constant properties::

    C_th * dT/dt = P(t) - (T - T_amb) / R_th

With ``delta_T = T - T_amb`` and ``tau = R_th * C_th`` the node is isothermal
(no spatial gradients), properties are temperature independent, and the linear
conductance ``1 / R_th`` may stand for any caller-justified effective heat
path.  Not modelled here: spatial gradients / multi-node non-uniform heating,
temperature-dependent properties or loss sources, nonlinear convection /
radiation, contact / interface resistance, spreading or constriction
resistance, thermal coupling between vias or components, and self-heating
feedback of the power source.  The pulse / piecewise helpers are exact
analytic superpositions for a caller-defined power history; they are not
measurements and not FEA.

Discrete recursion
------------------
Piecewise-constant power histories are integrated with the exact exponential
(exponential-integrator) recursion.  For segment ``k`` with duration ``dt_k``
and constant power ``P_k``::

    delta_T_k = delta_T_{k-1} + (P_k * R_th - delta_T_{k-1}) * (1 - exp(-dt_k / tau))

equivalently ``delta_T_k = P_k R_th + (delta_T_{k-1} - P_k R_th) exp(-dt_k / tau)``.
The formula is exact for constant power on each segment and unconditionally
stable for any ``dt_k > 0`` (no CFL-like step limit; ``dt_k / tau -> infinity``
simply gives the segment steady state).  Using ``1 - exp(-x) = -expm1(-x)``
keeps small-step results accurate.

Validation policy
-----------------
All numeric inputs must be finite Python/NumPy real numbers (booleans are
rejected).  Thermal capacitance, thermal resistance, pulse/segment durations,
via counts and extra-path resistances must be strictly positive.  Power must
be finite and ``>= 0`` (zero is the off state; negative / active-cooling power
is rejected).  Absolute ambient temperature must be finite and ``> 0`` K.
Times must be finite and ``>= 0``.  Initial temperature rise must be finite and
``>= 0``.  Empty or non-numeric sequences and non-finite computed results
(overflow) raise ``ValueError``.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import math
from numbers import Integral, Real

from planarmag.analytical.thermal import (
    temperature_rise_k,
    thermal_resistance_parallel,
    thermal_resistance_series,
)

__all__ = [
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
]


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------


def _require_finite(name: str, value: float) -> float:
    if isinstance(value, bool) or not isinstance(value, Real):
        raise ValueError(f"{name} must be a finite real number, got {value!r}")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return result


def _require_positive(name: str, value: float) -> float:
    result = _require_finite(name, value)
    if not result > 0.0:
        raise ValueError(f"{name} must be > 0, got {value!r}")
    return result


def _require_nonnegative(name: str, value: float) -> float:
    result = _require_finite(name, value)
    if result < 0.0:
        raise ValueError(f"{name} must be >= 0, got {value!r}")
    return result


def _require_positive_int(name: str, value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, Integral):
        raise ValueError(f"{name} must be a positive integer, got {value!r}")
    result = int(value)
    if result < 1:
        raise ValueError(f"{name} must be >= 1, got {value!r}")
    return result


def _require_sequence(name: str, values: Sequence[float]) -> list[float]:
    if isinstance(values, (str, bytes)):
        raise ValueError(f"{name} must be a sequence, got {type(values).__name__}")
    try:
        items = list(values)
    except TypeError as exc:
        raise ValueError(f"{name} must be a sequence") from exc
    if not items:
        raise ValueError(f"{name} must contain at least one item")
    return items


def _require_finite_result(name: str, value: float) -> float:
    if not math.isfinite(value):
        raise ValueError(f"{name} is non-finite for the given inputs (overflow)")
    return value


def _require_finite_positive_result(name: str, value: float) -> float:
    if not (math.isfinite(value) and value > 0.0):
        raise ValueError(f"{name} is non-finite or non-positive for the given inputs (overflow/underflow)")
    return value


def _validated_time_constant_s(r_th_k_per_w: float, c_th_j_per_k: float) -> float:
    resistance = _require_positive("r_th_k_per_w", r_th_k_per_w)
    capacitance = _require_positive("c_th_j_per_k", c_th_j_per_k)
    tau = resistance * capacitance
    return _require_finite_positive_result("thermal_time_constant_s", tau)


def _validated_segment_steady_rise_k(
    power: float,
    resistance: float,
    label: str,
) -> float:
    steady = power * resistance
    if not (math.isfinite(steady) and steady >= 0.0):
        raise ValueError(f"{label}: P*R_th is non-finite for the given inputs (overflow)")
    return steady


# ---------------------------------------------------------------------------
# Single-node first-order step response and characteristic times
# ---------------------------------------------------------------------------


def thermal_time_constant_s(r_th_k_per_w: float, c_th_j_per_k: float) -> float:
    """Thermal time constant ``tau = R_th * C_th`` [s].

    ``r_th_k_per_w`` must be finite and strictly positive [K/W];
    ``c_th_j_per_k`` must be finite and strictly positive [J/K].  No defaults
    exist for either parameter.
    """
    return _validated_time_constant_s(r_th_k_per_w, c_th_j_per_k)


def steady_state_temperature_rise_k(power_w: float, r_th_k_per_w: float) -> float:
    """Steady-state rise ``delta_T_inf = P * R_th`` [K] for constant power.

    ``power_w`` must be finite and ``>= 0``; ``r_th_k_per_w`` must be finite
    and strictly positive.  Delegates the arithmetic and validation of
    ``P * R_th`` to :func:`planarmag.analytical.thermal.temperature_rise_k`.
    """
    power = _require_nonnegative("power_w", power_w)
    resistance = _require_positive("r_th_k_per_w", r_th_k_per_w)
    return _require_finite_result("steady_state_temperature_rise_k", temperature_rise_k(power, resistance))


def step_response_temperature_rise_k(
    t_s: float,
    power_w: float,
    r_th_k_per_w: float,
    c_th_j_per_k: float,
) -> float:
    """Closed-form step-response temperature rise ``delta_T(t)`` [K].

    For constant power ``P`` switched on at ``t = 0`` with zero initial rise::

        delta_T(t) = P * R_th * (1 - exp(-t / (R_th * C_th)))
                   = P * R_th * (-expm1(-t / tau))

    ``t_s`` must be finite and ``>= 0`` (``t = 0`` returns ``0.0``);
    ``power_w`` must be finite and ``>= 0`` (``0`` returns ``0.0``);
    ``r_th_k_per_w`` and ``c_th_j_per_k`` must be finite and strictly
    positive.  As ``t -> infinity`` the rise approaches ``P * R_th``.  The
    result is a temperature difference in kelvin.
    """
    time_s = _require_nonnegative("t_s", t_s)
    power = _require_nonnegative("power_w", power_w)
    tau = _validated_time_constant_s(r_th_k_per_w, c_th_j_per_k)
    if power == 0.0 or time_s == 0.0:
        return 0.0
    steady = steady_state_temperature_rise_k(power, r_th_k_per_w)
    factor = -math.expm1(-time_s / tau)
    return _require_finite_result("step_response_temperature_rise_k", steady * factor)


def step_response_temperature_k(
    t_s: float,
    power_w: float,
    r_th_k_per_w: float,
    c_th_j_per_k: float,
    ambient_temperature_k: float,
) -> float:
    """Absolute step-response temperature ``T(t) = T_amb + delta_T(t)`` [K].

    ``ambient_temperature_k`` is the constant ambient / sink temperature
    [K], finite and strictly positive.  All other arguments follow
    :func:`step_response_temperature_rise_k`: constant power switched on at
    ``t = 0`` with initial temperature equal to ambient, single isothermal
    node, constant properties.
    """
    ambient = _require_positive("ambient_temperature_k", ambient_temperature_k)
    rise = step_response_temperature_rise_k(t_s, power_w, r_th_k_per_w, c_th_j_per_k)
    temperature = ambient + rise
    return _require_finite_result("step_response_temperature_k", temperature)


def time_to_temperature_rise_fraction_s(
    fraction: float,
    r_th_k_per_w: float,
    c_th_j_per_k: float,
) -> float:
    """Time to reach a given fraction of the final step rise [s].

    Inverts ``f = 1 - exp(-t / tau)``::

        t(f) = -tau * ln(1 - f) = -tau * log1p(-f),   0 < f < 1

    ``fraction`` must be finite and strictly between ``0`` and ``1``
    (``f = 0`` is ``t = 0``; ``f >= 1`` would require infinite time and is
    rejected).  ``r_th_k_per_w`` and ``c_th_j_per_k`` must be finite and
    strictly positive.  For ``f = 0.5`` the result is ``tau * ln(2)``, also
    available as :func:`half_life_s`.
    """
    f = _require_finite("fraction", fraction)
    if not (0.0 < f < 1.0):
        raise ValueError(f"fraction must satisfy 0 < fraction < 1, got {fraction!r}")
    tau = _validated_time_constant_s(r_th_k_per_w, c_th_j_per_k)
    time_s = -tau * math.log1p(-f)
    return _require_finite_positive_result("time_to_temperature_rise_fraction_s", time_s)


def time_to_temperature_rise_k(
    target_rise_k: float,
    power_w: float,
    r_th_k_per_w: float,
    c_th_j_per_k: float,
) -> float:
    """Time for a constant-power step to reach a target temperature rise [s].

    Inverts ``delta_T(t) = P R_th (1 - exp(-t / tau))``::

        t = -tau * ln(1 - target_rise_k / (P * R_th))

    ``target_rise_k`` must be finite and strictly positive and strictly less
    than the steady-state rise ``P * R_th`` (reaching or exceeding the
    asymptote takes infinite time and is rejected); ``power_w`` must be finite
    and strictly positive; ``r_th_k_per_w`` and ``c_th_j_per_k`` must be
    finite and strictly positive.
    """
    target = _require_positive("target_rise_k", target_rise_k)
    power = _require_positive("power_w", power_w)
    tau = _validated_time_constant_s(r_th_k_per_w, c_th_j_per_k)
    steady = steady_state_temperature_rise_k(power, r_th_k_per_w)
    if not target < steady:
        raise ValueError(
            f"target_rise_k must be strictly less than the steady-state rise P*R_th = {steady!r} K, "
            f"got {target_rise_k!r}"
        )
    fraction = target / steady
    if not (0.0 < fraction < 1.0):
        raise ValueError("target_rise_k / (P*R_th) must lie strictly between 0 and 1")
    time_s = -tau * math.log1p(-fraction)
    return _require_finite_positive_result("time_to_temperature_rise_k", time_s)


def half_life_s(r_th_k_per_w: float, c_th_j_per_k: float) -> float:
    """Half-rise time ``t_1/2 = tau * ln(2) = R_th * C_th * ln(2)`` [s].

    Time for the step response to reach 50 % of its final rise
    ``P * R_th``.  ``r_th_k_per_w`` and ``c_th_j_per_k`` must be finite and
    strictly positive.
    """
    tau = _validated_time_constant_s(r_th_k_per_w, c_th_j_per_k)
    time_s = tau * math.log(2.0)
    return _require_finite_positive_result("half_life_s", time_s)


# ---------------------------------------------------------------------------
# Pulse response, thermal memory and piecewise-constant power recursion
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PowerSegment:
    """A constant-power interval of a piecewise power history (SI units).

    Attributes
    ----------
    duration_s:
        Segment duration [s], strictly positive finite.
    power_w:
        Constant dissipated power during the segment [W], finite and ``>= 0``
        (``0`` is the off state; negative power is rejected).  Validity is
        enforced by :func:`simulate_piecewise_constant_power` and
        :func:`piecewise_power_temperature_rise_k`.
    """

    duration_s: float
    power_w: float


@dataclass(frozen=True)
class PiecewiseThermalResponse:
    """Result of :func:`simulate_piecewise_constant_power` (all SI units).

    Attributes
    ----------
    time_points_s:
        Segment boundary times starting at ``0.0``; length ``n_segments + 1``.
    temperature_rises_k:
        Temperature rise above ambient at each boundary time; length
        ``n_segments + 1``; the first element equals ``initial_rise_k``.
    segment_powers_w, segment_durations_s:
        Validated power and duration of each segment in input order.
    time_constant_s:
        ``tau = R_th * C_th`` [s].
    initial_rise_k:
        Initial temperature rise above ambient [K].
    last_segment_steady_rise_k:
        Asymptotic rise ``P_last * R_th`` of the final segment [K].  It is the
        steady state the response would approach if the final segment lasted
        forever; it is not the final state of a finite history.
    peak_rise_k:
        Maximum temperature rise over all boundary times [K].  The exact
        response is monotonic inside each constant-power segment, so this is
        the exact peak of the piecewise history.
    energy_input_total_j:
        Sum of ``P_i * duration_i`` over all segments [J]; this is electrical
        input energy (dissipated heat), not stored thermal energy.
    """

    time_points_s: tuple[float, ...]
    temperature_rises_k: tuple[float, ...]
    segment_powers_w: tuple[float, ...]
    segment_durations_s: tuple[float, ...]
    time_constant_s: float
    initial_rise_k: float
    last_segment_steady_rise_k: float
    peak_rise_k: float
    energy_input_total_j: float


def _parse_power_segments(segments: Sequence[PowerSegment]) -> list[tuple[float, float]]:
    if isinstance(segments, (str, bytes)):
        raise ValueError("segments must be a sequence of PowerSegment")
    try:
        items = list(segments)
    except TypeError as exc:
        raise ValueError("segments must be a sequence of PowerSegment") from exc
    if not items:
        raise ValueError("segments must contain at least one PowerSegment")
    parsed: list[tuple[float, float]] = []
    for index, segment in enumerate(items):
        if not isinstance(segment, PowerSegment):
            raise ValueError(f"segments[{index}] must be a PowerSegment, got {type(segment).__name__}")
        duration = _require_positive(f"segments[{index}].duration_s", segment.duration_s)
        power = _require_nonnegative(f"segments[{index}].power_w", segment.power_w)
        parsed.append((duration, power))
    return parsed


def pulse_energy_j(power_w: float, pulse_duration_s: float) -> float:
    """Electrical energy of a rectangular power pulse ``E = P * t_on`` [J].

    ``power_w`` must be finite and ``>= 0``; ``pulse_duration_s`` must be
    finite and strictly positive.  For a single pulse starting from zero rise
    on a first-order node this is the total heat injected; part is stored as
    ``C_th * delta_T`` and the rest is conducted out through ``R_th``.
    """
    power = _require_nonnegative("power_w", power_w)
    duration = _require_positive("pulse_duration_s", pulse_duration_s)
    energy = power * duration
    return _require_finite_result("pulse_energy_j", energy)


def pulse_temperature_rise_k(
    t_s: float,
    power_w: float,
    pulse_duration_s: float,
    r_th_k_per_w: float,
    c_th_j_per_k: float,
) -> float:
    """Closed-form temperature rise for one rectangular power pulse [K].

    Starting from zero rise above ambient, constant power ``P`` is applied for
    ``0 <= t <= t_on`` and switched off afterwards::

        t <= t_on:  delta_T(t) = P * R_th * (1 - exp(-t / tau))
        t >  t_on:  delta_T(t) = P * R_th * (1 - exp(-t_on / tau)) * exp(-(t - t_on) / tau)

    ``t_s`` must be finite and ``>= 0``; ``power_w`` finite and ``>= 0``;
    ``pulse_duration_s`` finite and strictly positive; ``r_th_k_per_w`` and
    ``c_th_j_per_k`` finite and strictly positive.  The two branches coincide
    at ``t = t_on`` (temperature continuity).  After the pulse the rise decays
    exponentially with ``tau`` (thermal memory), never becoming exactly zero
    at finite time.
    """
    time_s = _require_nonnegative("t_s", t_s)
    power = _require_nonnegative("power_w", power_w)
    t_on = _require_positive("pulse_duration_s", pulse_duration_s)
    tau = _validated_time_constant_s(r_th_k_per_w, c_th_j_per_k)
    if power == 0.0 or time_s == 0.0:
        return 0.0
    steady = steady_state_temperature_rise_k(power, r_th_k_per_w)
    if time_s <= t_on:
        rise = steady * (-math.expm1(-time_s / tau))
    else:
        rise_at_end = steady * (-math.expm1(-t_on / tau))
        rise = rise_at_end * math.exp(-(time_s - t_on) / tau)
    return _require_finite_result("pulse_temperature_rise_k", rise)


def simulate_piecewise_constant_power(
    segments: Sequence[PowerSegment],
    r_th_k_per_w: float,
    c_th_j_per_k: float,
    initial_rise_k: float = 0.0,
) -> PiecewiseThermalResponse:
    """Exact response to an arbitrary piecewise-constant power history [SI].

    Applies the exact exponential recursion on each segment boundary::

        delta_T_k = delta_T_{k-1} + (P_k * R_th - delta_T_{k-1}) * (1 - exp(-dt_k / tau))

    ``segments`` must be a non-empty sequence of :class:`PowerSegment` with
    strictly positive durations and non-negative finite powers;
    ``initial_rise_k`` is the initial temperature rise above ambient [K],
    finite and ``>= 0`` (non-zero values represent residual thermal memory);
    ``r_th_k_per_w`` and ``c_th_j_per_k`` must be finite and strictly
    positive.  The recursion is exact for constant power on each segment and
    unconditionally stable for any ``dt_k > 0``.  Returns boundary times,
    boundary temperature rises, peak rise, final-segment asymptote and total
    input energy.  No extrapolation beyond the given history is performed.
    """
    parsed = _parse_power_segments(segments)
    tau = _validated_time_constant_s(r_th_k_per_w, c_th_j_per_k)
    resistance = _require_positive("r_th_k_per_w", r_th_k_per_w)
    initial = _require_nonnegative("initial_rise_k", initial_rise_k)

    times: list[float] = [0.0]
    rises: list[float] = [initial]
    powers: list[float] = []
    durations: list[float] = []
    energy_terms: list[float] = []
    time_acc = 0.0
    rise = initial

    for index, (duration, power) in enumerate(parsed):
        steady = _validated_segment_steady_rise_k(power, resistance, f"segments[{index}]")
        one_minus_decay = -math.expm1(-duration / tau)
        next_rise = rise + (steady - rise) * one_minus_decay
        if not (math.isfinite(next_rise) and next_rise >= 0.0):
            raise ValueError(f"temperature rise at segment index {index} is non-finite (overflow)")
        time_acc += duration
        if not math.isfinite(time_acc):
            raise ValueError("cumulative time is non-finite for the given segment durations (overflow)")
        energy = power * duration
        if not (math.isfinite(energy) and energy >= 0.0):
            raise ValueError(f"segments[{index}]: P*duration is non-finite (overflow)")
        energy_terms.append(energy)
        powers.append(power)
        durations.append(duration)
        times.append(time_acc)
        rises.append(next_rise)
        rise = next_rise

    try:
        energy_total = math.fsum(energy_terms)
    except OverflowError as exc:
        raise ValueError("total input energy overflows float range") from exc
    if not (math.isfinite(energy_total) and energy_total >= 0.0):
        raise ValueError("total input energy is non-finite (overflow)")

    last_steady = _validated_segment_steady_rise_k(parsed[-1][1], resistance, "last segment")
    return PiecewiseThermalResponse(
        time_points_s=tuple(float(value) for value in times),
        temperature_rises_k=tuple(float(value) for value in rises),
        segment_powers_w=tuple(float(value) for value in powers),
        segment_durations_s=tuple(float(value) for value in durations),
        time_constant_s=float(tau),
        initial_rise_k=float(initial),
        last_segment_steady_rise_k=float(last_steady),
        peak_rise_k=float(max(rises)),
        energy_input_total_j=float(energy_total),
    )


def piecewise_power_temperature_rise_k(
    t_s: float,
    segments: Sequence[PowerSegment],
    r_th_k_per_w: float,
    c_th_j_per_k: float,
    initial_rise_k: float = 0.0,
) -> float:
    """Exact temperature rise at an arbitrary time inside a power history [K].

    Evaluates the same exact per-segment recursion as
    :func:`simulate_piecewise_constant_power` up to ``t_s``.  ``t_s`` must be
    finite and ``0 <= t_s <= sum(duration_s)``; queries beyond the defined
    power history are rejected (no silent zero-power extrapolation).  Segment
    boundary values agree with ``simulate_piecewise_constant_power`` and the
    response is continuous across boundaries.
    """
    time_s = _require_nonnegative("t_s", t_s)
    parsed = _parse_power_segments(segments)
    tau = _validated_time_constant_s(r_th_k_per_w, c_th_j_per_k)
    resistance = _require_positive("r_th_k_per_w", r_th_k_per_w)
    initial = _require_nonnegative("initial_rise_k", initial_rise_k)

    try:
        total_duration = math.fsum(duration for duration, _ in parsed)
    except OverflowError as exc:
        raise ValueError("total power-history duration overflows float range") from exc
    if not (math.isfinite(total_duration) and total_duration > 0.0):
        raise ValueError("total power-history duration is non-finite (overflow)")
    if time_s > total_duration:
        raise ValueError(
            f"t_s={time_s!r} lies beyond the defined power-history duration {total_duration!r} s; "
            "extrapolation outside the power history is rejected"
        )

    rise = initial
    remaining = time_s
    for index, (duration, power) in enumerate(parsed):
        if remaining <= 0.0:
            break
        step = duration if remaining >= duration else remaining
        steady = _validated_segment_steady_rise_k(power, resistance, f"segments[{index}]")
        rise = rise + (steady - rise) * (-math.expm1(-step / tau))
        if not (math.isfinite(rise) and rise >= 0.0):
            raise ValueError(f"temperature rise at segment index {index} is non-finite (overflow)")
        remaining -= step
    return float(rise)


# ---------------------------------------------------------------------------
# Steady-state via-array and multi-path resistance combinations
# ---------------------------------------------------------------------------


def via_array_thermal_resistance(
    n_vias: int,
    single_via_r_th: float,
    parallel_extra_paths: Sequence[float] | None = None,
) -> float:
    """Steady-state thermal resistance of ``n_vias`` ideal parallel vias [K/W].

    All ``n_vias`` branches are identical single-via resistances
    ``single_via_r_th`` sharing the same two end temperatures, and every
    optional extra path in ``parallel_extra_paths`` spans the same end
    temperatures::

        1 / R_eq = n_vias / single_via_r_th + sum_i (1 / R_extra_i)

    Implemented as
    ``thermal_resistance_parallel([single_via_r_th] * n_vias + extras)`` from
    :mod:`planarmag.analytical.thermal`, so identical branches combine as
    ``R_single / n_vias`` and extra copper / air / dielectric / FR4-like paths
    combine in parallel.  No extra path is added implicitly: ``None`` means
    via barrels only and an explicit empty sequence is rejected.  No material,
    geometry or coupling default exists here: callers supply every resistance
    from an explicit source.  Excluded: via-to-via thermal coupling, mutual
    heating, board spreading, contact resistance and any transient term.
    """
    count = _require_positive_int("n_vias", n_vias)
    single = _require_positive("single_via_r_th", single_via_r_th)
    branches = [single] * count
    if parallel_extra_paths is not None:
        extras = _require_sequence("parallel_extra_paths", parallel_extra_paths)
        branches.extend(
            _require_positive(f"parallel_extra_paths[{i}]", value)
            for i, value in enumerate(extras)
        )
    return thermal_resistance_parallel(branches)


def series_parallel_thermal_resistance(
    parallel_groups_k_per_w: Sequence[Sequence[float]],
) -> float:
    """Series combination of parallel resistance groups [K/W].

    For groups ``g = 1..G`` (each a non-empty sequence of strictly positive
    finite branch resistances sharing two end temperatures)::

        R_total = sum_g ( 1 / sum_{i in g} (1 / R_{g,i}) )

    Implemented with :func:`planarmag.analytical.thermal.thermal_resistance_parallel`
    for each group and :func:`planarmag.analytical.thermal.thermal_resistance_series`
    for the series chain.  Every resistance is caller-supplied; no material,
    geometry, spreading or contact default is built in.  Steady-state linear
    combination only, no transient or coupling terms.
    """
    groups = _require_sequence("parallel_groups_k_per_w", parallel_groups_k_per_w)
    group_resistances: list[float] = []
    for group_index, group in enumerate(groups):
        if isinstance(group, (str, bytes)):
            raise ValueError(
                f"parallel_groups_k_per_w[{group_index}] must be a sequence of positive resistances"
            )
        try:
            values = list(group)
        except TypeError as exc:
            raise ValueError(
                f"parallel_groups_k_per_w[{group_index}] must be a sequence of positive resistances"
            ) from exc
        if not values:
            raise ValueError(f"parallel_groups_k_per_w[{group_index}] must contain at least one resistance")
        validated = [
            _require_positive(f"parallel_groups_k_per_w[{group_index}][{value_index}]", value)
            for value_index, value in enumerate(values)
        ]
        group_resistances.append(thermal_resistance_parallel(validated))
    total = thermal_resistance_series(group_resistances)
    return _require_finite_positive_result("series_parallel_thermal_resistance", total)
