"""Deterministic L0 thermal-resistance and 1-D heat-conduction tools (SI units).

V0.1.6 building blocks for future L4 thermal calibration and planar-transformer /
via thermal studies.  These are research-only L0 analytical tools: they are not
a thermal design release, not experimentally validated, and not a substitute
for a thermal solver or hardware review.

SI conventions
--------------
* lengths, radii, thicknesses, widths: ``m`` (suffix ``_m``)
* cross-sectional areas: ``m^2`` (suffix ``_m2``)
* thermal conductivity: ``W/(m*K)`` (suffix ``_w_m_k``)
* thermal resistance: ``K/W`` (suffix ``_k_per_w``)
* thermal conductance: ``W/K`` (suffix ``_w_per_k``)
* power / heat flow: ``W`` (suffix ``_w``)
* temperature / temperature difference: ``K`` (suffix ``_k``); a temperature
  *difference* of 1 K equals 1 degC

No material constants are built in
----------------------------------
No thermal conductivity, filler conductivity, convection coefficient or
manufacturing/safety rule is hard-coded here.  Every ``k_w_m_k`` must be
supplied by the caller from a traceable source (a provenance-tagged material
record or a cited benchmark record).  The synthetic numbers appearing in
docstrings/tests are illustrative arithmetic only, never material data.

Model scope
-----------
Steady-state 1-D conduction only.  Unless a function says otherwise, each
formula assumes uniform 1-D heat flow, isothermal end faces, adiabatic lateral
surfaces, homogeneous isotropic material and temperature-independent
properties.  Not modelled here: convection, radiation, contact/interface
resistance, spreading/constriction resistance (pads, planes, core windows),
transient heat capacity / thermal diffusion, temperature-dependent k(T),
anisotropy (e.g. FR4 glass/epoxy), planar ferrite-core shape corrections, and
via-to-via thermal coupling.  The optional nodal network solver only solves a
caller-defined linear resistive network with fixed-temperature boundaries.

Validation policy
-----------------
All numeric inputs must be finite Python/NumPy real numbers (booleans are
rejected).  Dimensions, areas, conductivities, positive resistances and
conductances must be strictly positive.  Negative thermal resistances are
always rejected; zero area / zero conductivity / zero length are rejected.
Absolute temperatures in the nodal network must be finite and strictly
positive kelvin (``> 0 K``), both for fixed boundaries and for solved unknown
nodes.  Empty series/parallel lists, mappings where a sequence of numbers is
required, non-numeric values, ``NaN`` and ``inf`` raise ``ValueError``.
Non-finite computed results (overflow) also raise ``ValueError``.  The nodal
solver uses partial-pivoted Gaussian elimination; when the raw matrix is too
stiff for the unscaled pivot threshold it retries once with row equilibration
(diagonal scaling) before rejecting the network as singular/ill-conditioned.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import math
from numbers import Integral, Real

from planarmag.analytical.conductor import via_barrel_area

__all__ = [
    "ThermalResistanceEdge",
    "ThermalNetworkResult",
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
]


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------


def _require_finite(name: str, value: float) -> float:
    if isinstance(value, bool) or not isinstance(value, Real):
        raise ValueError(f"{name} must be a finite real number, got {value!r}")
    try:
        result = float(value)
    except OverflowError as exc:
        raise ValueError(f"{name} overflows float range, got {value!r}") from exc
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


def _require_absolute_temperature_k(name: str, value: float) -> float:
    result = _require_finite(name, value)
    if not result > 0.0:
        raise ValueError(
            f"{name} is an absolute temperature in kelvin and must be > 0 K, got {value!r}"
        )
    return result


def _require_finite_result(name: str, value: float) -> float:
    if not (math.isfinite(value) and value > 0.0):
        raise ValueError(f"{name} is non-finite or non-positive for the given inputs (overflow/underflow)")
    return value


def _require_node_index(name: str, value: int, n_nodes: int) -> int:
    if isinstance(value, bool) or not isinstance(value, Integral):
        raise ValueError(f"{name} must be an integer node index, got {value!r}")
    result = int(value)
    if result < 0 or result >= n_nodes:
        raise ValueError(f"{name} must be in [0, {n_nodes - 1}], got {value!r}")
    return result


def _require_sequence(name: str, values: Sequence[float]) -> list[float]:
    if isinstance(values, (str, bytes, Mapping)):
        raise ValueError(f"{name} must be a sequence of finite numbers, got {type(values).__name__}")
    try:
        items = list(values)
    except TypeError as exc:
        raise ValueError(f"{name} must be a sequence of finite numbers") from exc
    if not items:
        raise ValueError(f"{name} must contain at least one value")
    return items


# ---------------------------------------------------------------------------
# Fundamental 1-D conduction elements
# ---------------------------------------------------------------------------


def plane_wall_thermal_resistance(
    length_m: float,
    area_m2: float,
    k_w_m_k: float,
) -> float:
    """1-D plane-wall conduction resistance ``R_th = L / (k * A)`` [K/W].

    Parameters
    ----------
    length_m:
        Heat-flow path length in the flow direction [m], strictly positive.
    area_m2:
        Cross-sectional area normal to the heat flow [m^2], strictly positive.
    k_w_m_k:
        Caller-supplied isotropic thermal conductivity [W/(m*K)], strictly
        positive.  No default material value exists.

    Assumptions: steady-state 1-D conduction, uniform cross-section, isothermal
    end faces, adiabatic sides, no spreading/contact/convection/radiation.
    """
    length = _require_positive("length_m", length_m)
    area = _require_positive("area_m2", area_m2)
    k = _require_positive("k_w_m_k", k_w_m_k)
    denominator = k * area
    if not (math.isfinite(denominator) and denominator > 0.0):
        raise ValueError("k_w_m_k * area_m2 is non-finite for the given inputs (overflow/underflow)")
    resistance = length / denominator
    return _require_finite_result("plane_wall_thermal_resistance_k_per_w", resistance)


def rectangular_pillar_thermal_resistance(
    length_m: float,
    width_m: float,
    thickness_m: float,
    k_w_m_k: float,
) -> float:
    """1-D axial conduction resistance of a rectangular pillar/bar [K/W].

    ``R_th = L / (k * w * t)`` with heat flowing along ``length_m`` through the
    uniform rectangular cross-section ``width_m * thickness_m``.  Useful for a
    rectangular copper post/block or a straight conductor segment when an
    explicitly justified 1-D approximation is acceptable.  No default material
    conductivity is provided.
    """
    length = _require_positive("length_m", length_m)
    width = _require_positive("width_m", width_m)
    thickness = _require_positive("thickness_m", thickness_m)
    k = _require_positive("k_w_m_k", k_w_m_k)
    area = width * thickness
    if not (math.isfinite(area) and area > 0.0):
        raise ValueError("rectangular cross-section area is non-finite for the given inputs")
    return plane_wall_thermal_resistance(length, area, k)


def cylindrical_radial_thermal_resistance(
    inner_radius_m: float,
    outer_radius_m: float,
    length_m: float,
    k_w_m_k: float,
) -> float:
    """Steady 1-D radial conduction resistance of a cylindrical shell [K/W].

    ``R_th = ln(r_outer / r_inner) / (2 * pi * k * L)``.

    Heat flows *radially* between two concentric isothermal cylindrical
    surfaces (inner radius ``inner_radius_m``, outer radius ``outer_radius_m``)
    over an axial length ``length_m``.  Requires ``outer_radius_m >
    inner_radius_m > 0``.  Assumes axial length much larger than the wall
    thickness (no end effects, no axial conduction), isotropic homogeneous
    material and temperature-independent ``k_w_m_k``.

    Note: this is *not* the axial resistance along a via barrel.  Radial heat
    flow is across the barrel wall (small radius ratio), whereas heat removal
    from a via along its barrel axis uses :func:`via_barrel_thermal_resistance`
    with the annular copper cross-section.
    """
    r1 = _require_positive("inner_radius_m", inner_radius_m)
    r2 = _require_positive("outer_radius_m", outer_radius_m)
    length = _require_positive("length_m", length_m)
    k = _require_positive("k_w_m_k", k_w_m_k)
    if not r2 > r1:
        raise ValueError(
            f"outer_radius_m must be > inner_radius_m, got inner={inner_radius_m!r}, outer={outer_radius_m!r}"
        )
    ratio = r2 / r1
    if not (math.isfinite(ratio) and ratio > 1.0):
        raise ValueError("radius ratio outer_radius_m / inner_radius_m is non-finite or not > 1")
    denominator = 2.0 * math.pi * k * length
    if not (math.isfinite(denominator) and denominator > 0.0):
        raise ValueError("2*pi*k_w_m_k*length_m is non-finite for the given inputs (overflow/underflow)")
    resistance = math.log(ratio) / denominator
    return _require_finite_result("cylindrical_radial_thermal_resistance_k_per_w", resistance)


def via_barrel_thermal_resistance(
    finished_diameter_m: float,
    plating_thickness_m: float,
    length_m: float,
    k_w_m_k: float,
) -> float:
    """1-D axial thermal resistance of a plated via barrel / annular tube [K/W].

    The barrel is a uniform annular shell between the finished hole diameter
    ``finished_diameter_m`` and the outer barrel diameter
    ``finished_diameter_m + 2 * plating_thickness_m``.  Its cross-sectional
    area is::

        A = pi * ((d/2 + b)^2 - (d/2)^2) = pi * b * (d + b)

    (identical to :func:`planarmag.analytical.conductor.via_barrel_area` and to
    the ``A = pi * (d + b) * b`` convention of the Fineline via example and the
    TI ``pi * (r^2 - (r - t)^2)`` convention with drill radius ``r = d/2 + b``).
    Heat is assumed to flow axially along ``length_m`` with uniform axial flux,
    isothermal end faces and adiabatic cylindrical surfaces::

        R_th = length_m / (k_w_m_k * A)

    ``k_w_m_k`` is caller-supplied (no built-in copper or other material
    default).  Excluded: pads/planes and spreading resistance, liner/interface
    layers, solder/plug filler paths (combine explicitly in parallel with
    :func:`thermal_resistance_parallel` using a separately sourced filler
    resistance), convection, radiation and via-to-via coupling.
    """
    diameter = _require_positive("finished_diameter_m", finished_diameter_m)
    plating = _require_positive("plating_thickness_m", plating_thickness_m)
    length = _require_positive("length_m", length_m)
    k = _require_positive("k_w_m_k", k_w_m_k)
    area = via_barrel_area(diameter, plating)
    if not (math.isfinite(area) and area > 0.0):
        raise ValueError("via barrel cross-sectional area is non-finite for the given inputs")
    denominator = k * area
    if not (math.isfinite(denominator) and denominator > 0.0):
        raise ValueError("k_w_m_k * barrel area is non-finite for the given inputs (overflow/underflow)")
    resistance = length / denominator
    return _require_finite_result("via_barrel_thermal_resistance_k_per_w", resistance)


def via_sleeve_thermal_resistance(
    finished_diameter_m: float,
    plating_thickness_m: float,
    length_m: float,
    k_w_m_k: float,
) -> float:
    """Alias of :func:`via_barrel_thermal_resistance` for a copper via sleeve.

    Provided for readability in via-sleeve thermal reproductions; identical
    inputs, formula and validation.  Only copper/annular *sleeve* axial
    conduction is represented (no filler, pads, planes or interfaces).
    """
    return via_barrel_thermal_resistance(
        finished_diameter_m=finished_diameter_m,
        plating_thickness_m=plating_thickness_m,
        length_m=length_m,
        k_w_m_k=k_w_m_k,
    )


# ---------------------------------------------------------------------------
# Series / parallel combinations
# ---------------------------------------------------------------------------


def thermal_resistance_series(resistances_k_per_w: Sequence[float]) -> float:
    """Total resistance of thermal paths in series [K/W]: ``sum(R_i)``.

    Accepts a non-empty sequence of finite resistances ``>= 0`` (zero is an
    ideal lossless/zero-drop element and contributes nothing; negative
    resistances are rejected).  Each element must be supplied by the caller.
    """
    items = _require_sequence("resistances_k_per_w", resistances_k_per_w)
    values = [_require_nonnegative(f"resistances_k_per_w[{i}]", item) for i, item in enumerate(items)]
    try:
        total = math.fsum(values)
    except OverflowError as exc:
        raise ValueError("series thermal resistance overflows float range") from exc
    if not (math.isfinite(total) and total >= 0.0):
        raise ValueError("series thermal resistance is non-finite for the given inputs (overflow)")
    return total


def thermal_resistance_parallel(resistances_k_per_w: Sequence[float]) -> float:
    """Equivalent resistance of parallel thermal paths [K/W].

    ``1 / R_eq = sum(1 / R_i)``, i.e. ``R_eq = 1 / sum(G_i)`` with
    ``G_i = 1 / R_i`` [W/K].  Accepts a non-empty sequence of strictly positive
    finite resistances; zero or negative branch resistances are rejected
    (a zero-resistance branch is a degenerate ideal thermal short and is not
    silently accepted).  Useful for copper + dielectric/filler/air paths that
    share the same end temperatures.
    """
    items = _require_sequence("resistances_k_per_w", resistances_k_per_w)
    values = [_require_positive(f"resistances_k_per_w[{i}]", item) for i, item in enumerate(items)]
    try:
        conductance = math.fsum(1.0 / value for value in values)
    except OverflowError as exc:
        raise ValueError("parallel thermal conductance overflows float range") from exc
    if not (math.isfinite(conductance) and conductance > 0.0):
        raise ValueError("parallel thermal conductance is non-finite for the given resistances (overflow)")
    resistance = 1.0 / conductance
    return _require_finite_result("parallel_thermal_resistance_k_per_w", resistance)


def thermal_conductance_w_per_k(thermal_resistance_k_per_w: float) -> float:
    """Thermal conductance ``G = 1 / R_th`` [W/K] from resistance [K/W].

    Requires a strictly positive finite resistance (zero resistance would imply
    infinite conductance and is rejected).
    """
    resistance = _require_positive("thermal_resistance_k_per_w", thermal_resistance_k_per_w)
    conductance = 1.0 / resistance
    return _require_finite_result("thermal_conductance_w_per_k", conductance)


# ---------------------------------------------------------------------------
# Temperature rise and inverses
# ---------------------------------------------------------------------------


def temperature_rise_k(
    power_w: float,
    thermal_resistance_k_per_w: float,
) -> float:
    """Steady-state temperature rise ``DeltaT = P * R_th`` [K].

    ``power_w`` must be finite and ``>= 0`` (heat dissipated in the path);
    ``thermal_resistance_k_per_w`` must be finite and ``>= 0`` (negative
    thermal resistance is rejected; zero resistance returns 0.0 K).  The
    result is a temperature *difference* in kelvin (numerically equal to degC
    difference).  Absolute temperatures and ambient boundary conditions are
    outside this function.
    """
    power = _require_nonnegative("power_w", power_w)
    resistance = _require_nonnegative("thermal_resistance_k_per_w", thermal_resistance_k_per_w)
    if power == 0.0 or resistance == 0.0:
        return 0.0
    delta_t = power * resistance
    if not (math.isfinite(delta_t) and delta_t >= 0.0):
        raise ValueError("temperature rise is non-finite for the given inputs (overflow)")
    return delta_t


def power_from_temperature_rise(
    delta_t_k: float,
    thermal_resistance_k_per_w: float,
) -> float:
    """Heat flow ``P = DeltaT / R_th`` [W] from a steady temperature rise.

    ``delta_t_k`` must be finite and ``>= 0`` [K]; ``thermal_resistance_k_per_w``
    must be strictly positive finite [K/W].  For measured ``DeltaT`` and known
    loss this is the inverse of :func:`temperature_rise_k`.
    """
    delta_t = _require_nonnegative("delta_t_k", delta_t_k)
    resistance = _require_positive("thermal_resistance_k_per_w", thermal_resistance_k_per_w)
    if delta_t == 0.0:
        return 0.0
    power = delta_t / resistance
    if not (math.isfinite(power) and power >= 0.0):
        raise ValueError("heat flow is non-finite for the given inputs (overflow)")
    return power


def thermal_resistance_from_temperature_rise(
    delta_t_k: float,
    power_w: float,
) -> float:
    """Equivalent thermal resistance ``R_th = DeltaT / P`` [K/W].

    Intended for steady-state L4 thermal-baseline extraction when a known
    dissipation ``power_w`` [W] produces a measured temperature rise
    ``delta_t_k`` [K] against a declared boundary.  Requires finite
    ``delta_t_k >= 0`` and strictly positive finite ``power_w``.
    """
    delta_t = _require_nonnegative("delta_t_k", delta_t_k)
    power = _require_positive("power_w", power_w)
    if delta_t == 0.0:
        return 0.0
    resistance = delta_t / power
    return _require_finite_result("thermal_resistance_k_per_w", resistance)


def thermal_conductivity_from_resistance(
    length_m: float,
    area_m2: float,
    thermal_resistance_k_per_w: float,
) -> float:
    """Back-calculate thermal conductivity from a plane-wall resistance [W/(m*K)].

    Inverts ``R_th = L / (k * A)``: ``k = L / (R_th * A)``.  Requires positive
    finite ``length_m``, ``area_m2`` and ``thermal_resistance_k_per_w``.
    """
    length = _require_positive("length_m", length_m)
    area = _require_positive("area_m2", area_m2)
    resistance = _require_positive("thermal_resistance_k_per_w", thermal_resistance_k_per_w)
    denominator = resistance * area
    if not (math.isfinite(denominator) and denominator > 0.0):
        raise ValueError(
            "thermal_resistance_k_per_w * area_m2 is non-finite for the given inputs (overflow/underflow)"
        )
    k = length / denominator
    return _require_finite_result("thermal_conductivity_w_m_k", k)


def area_from_thermal_resistance(
    length_m: float,
    k_w_m_k: float,
    thermal_resistance_k_per_w: float,
) -> float:
    """Back-calculate required cross-sectional area from a resistance [m^2].

    Inverts ``R_th = L / (k * A)``: ``A = L / (k * R_th)``.  Requires positive
    finite ``length_m``, ``k_w_m_k`` and ``thermal_resistance_k_per_w``.
    """
    length = _require_positive("length_m", length_m)
    k = _require_positive("k_w_m_k", k_w_m_k)
    resistance = _require_positive("thermal_resistance_k_per_w", thermal_resistance_k_per_w)
    denominator = k * resistance
    if not (math.isfinite(denominator) and denominator > 0.0):
        raise ValueError("k_w_m_k * thermal_resistance_k_per_w is non-finite for the given inputs (overflow/underflow)")
    area = length / denominator
    return _require_finite_result("area_m2", area)


# ---------------------------------------------------------------------------
# Optional 1-D lumped nodal thermal network (steady-state linear conduction)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ThermalResistanceEdge:
    """A conductive edge between two nodes with constant thermal resistance.

    Attributes
    ----------
    node_a, node_b:
        Distinct integer node indices ``0 <= index < n_nodes``.
    resistance_k_per_w:
        Constant linear thermal resistance ``R_ij`` [K/W], strictly positive
        finite.  The edge conductance is ``G_ij = 1 / R_ij`` [W/K].  Parallel
        edges between the same node pair are allowed and add conductances.
    """

    node_a: int
    node_b: int
    resistance_k_per_w: float


@dataclass(frozen=True)
class ThermalNetworkResult:
    """Result of :func:`solve_thermal_network_1d` (all SI units).

    Attributes
    ----------
    node_temperatures_k:
        Solved/assigned absolute temperature at each node [K].
    branch_heat_flows_w:
        Heat flow along each input edge, aligned with the input edge order;
        positive means heat flows from ``node_a`` to ``node_b`` [W].
    fixed_nodes:
        Sorted tuple of fixed-temperature boundary node indices.
    total_power_injection_w:
        Sum of nodal heat injections over the unknown nodes [W].
    boundary_heat_out_w:
        Net heat conducted from the network into the fixed-temperature
        boundaries [W]; equals ``total_power_injection_w`` in steady state.
    energy_residual_w:
        Maximum absolute nodal/global energy-balance residual of the solved
        system [W] (floating-point check only, not a model error estimate).
    """

    node_temperatures_k: tuple[float, ...]
    branch_heat_flows_w: tuple[float, ...]
    fixed_nodes: tuple[int, ...]
    total_power_injection_w: float
    boundary_heat_out_w: float
    energy_residual_w: float


class _IllConditionedSystem(Exception):
    """Internal marker: raw partial pivoting hit the conditioning threshold."""


def _eliminate_linear_system(
    matrix: list[list[float]],
    rhs: list[float],
    *,
    equilibrate: bool,
) -> list[float]:
    """Deterministic Gaussian elimination with partial pivoting (pure Python).

    ``equilibrate=True`` scales each row by its diagonal before elimination
    (Jacobi-style row equilibration).  The unscaled path is tried first and
    kept numerically identical for normal networks; equilibration is only a
    fallback for stiff but connected systems with extreme conductance ratios.
    """
    n = len(rhs)
    a = [row[:] for row in matrix]
    b = list(rhs)
    if equilibrate:
        for i in range(n):
            diagonal = a[i][i]
            if not (math.isfinite(diagonal) and diagonal > 0.0):
                raise ValueError(
                    "thermal network matrix is singular: every unknown node must be connected "
                    "to a fixed-temperature boundary through finite-resistance edges"
                )
            for j in range(n):
                scaled = a[i][j] / diagonal
                if not math.isfinite(scaled):
                    raise ValueError("thermal network matrix is non-finite after row equilibration")
                a[i][j] = scaled
            scaled_rhs = b[i] / diagonal
            if not math.isfinite(scaled_rhs):
                raise ValueError(
                    "thermal network right-hand side is non-finite after row equilibration (overflow)"
                )
            b[i] = scaled_rhs
    scale = max(abs(a[i][i]) for i in range(n))
    if not (scale > 0.0 and math.isfinite(scale)):
        raise ValueError(
            "thermal network matrix is singular: every unknown node must be connected "
            "to a fixed-temperature boundary through finite-resistance edges"
        )
    for col in range(n):
        pivot_row = max(range(col, n), key=lambda row: abs(a[row][col]))
        pivot_magnitude = abs(a[pivot_row][col])
        if not math.isfinite(pivot_magnitude):
            raise ValueError("thermal network matrix contains a non-finite pivot (overflow)")
        if pivot_magnitude <= 1e-13 * scale:
            raise _IllConditionedSystem(
                "thermal network matrix is singular or too ill-conditioned: every unknown node "
                "must be connected to a fixed-temperature boundary through finite-resistance edges"
            )
        if pivot_row != col:
            a[col], a[pivot_row] = a[pivot_row], a[col]
            b[col], b[pivot_row] = b[pivot_row], b[col]
        pivot = a[col][col]
        for row in range(col + 1, n):
            factor = a[row][col] / pivot
            if not math.isfinite(factor):
                raise ValueError("thermal network solution is non-finite (overflow or ill-conditioned matrix)")
            if factor == 0.0:
                continue
            a[row][col] = 0.0
            for k in range(col + 1, n):
                updated = a[row][k] - factor * a[col][k]
                if not math.isfinite(updated):
                    raise ValueError("thermal network solution is non-finite (overflow or ill-conditioned matrix)")
                a[row][k] = updated
            updated_rhs = b[row] - factor * b[col]
            if not math.isfinite(updated_rhs):
                raise ValueError("thermal network solution is non-finite (overflow or ill-conditioned matrix)")
            b[row] = updated_rhs
    x = [0.0] * n
    for row in range(n - 1, -1, -1):
        try:
            acc = b[row] - math.fsum(a[row][k] * x[k] for k in range(row + 1, n))
        except OverflowError as exc:
            raise ValueError(
                "thermal network solution is non-finite (overflow or ill-conditioned matrix)"
            ) from exc
        if not math.isfinite(acc):
            raise ValueError("thermal network solution is non-finite (overflow or ill-conditioned matrix)")
        value = acc / a[row][row]
        if not math.isfinite(value):
            raise ValueError("thermal network solution is non-finite (overflow or ill-conditioned matrix)")
        x[row] = value
    return x


def _solve_dense_linear_system(matrix: list[list[float]], rhs: list[float]) -> list[float]:
    """Deterministic Gaussian elimination with partial pivoting (pure Python)."""
    n = len(rhs)
    if n == 0:
        return []
    if len(matrix) != n or any(len(row) != n for row in matrix):
        raise ValueError("thermal network matrix dimension does not match the right-hand side")
    for i in range(n):
        if not math.isfinite(rhs[i]):
            raise ValueError("thermal network right-hand side contains non-finite values (overflow)")
        for j in range(n):
            if not math.isfinite(matrix[i][j]):
                raise ValueError("thermal network matrix contains non-finite entries (overflow)")
    try:
        return _eliminate_linear_system(matrix, rhs, equilibrate=False)
    except _IllConditionedSystem as unscaled_error:
        try:
            return _eliminate_linear_system(matrix, rhs, equilibrate=True)
        except _IllConditionedSystem:
            raise ValueError(str(unscaled_error)) from None


def solve_thermal_network_1d(
    n_nodes: int,
    edges: Sequence[ThermalResistanceEdge],
    power_w: Sequence[float],
    fixed_temperatures_k: Mapping[int, float],
) -> ThermalNetworkResult:
    """Solve a steady-state 1-D lumped linear thermal resistance network.

    Model assumptions (explicit)
    ----------------------------
    * Pure steady-state conduction through constant linear resistances
      ``R_ij`` [K/W] supplied by the caller; edge conductance ``G_ij = 1/R_ij``.
    * Heat is exchanged only at nodes: nodal heat injection ``power_w[i]`` [W]
      (positive = heat generated/injected, negative = heat removed).
    * Nodes in ``fixed_temperatures_k`` are ideal Dirichlet temperature
      boundaries at fixed absolute temperature [K]; they may absorb or supply
      any heat flow, so ``power_w[i]`` must be exactly ``0.0`` for fixed nodes.
      Fixed temperatures must be finite and strictly positive kelvin
      (``> 0 K``); solved unknown-node temperatures are checked for finiteness
      and for ``> 0 K`` as well before branch flows are evaluated.
    * Every unknown node must be connected (through edges) to at least one
      fixed-temperature node, otherwise the system is singular and
      ``ValueError`` is raised.  If the unscaled matrix is too stiff for the
      pivot threshold, a single row-equilibrated (diagonal-scaled) retry is
      attempted before rejecting the network.
    * No convection/radiation links, no temperature-dependent resistance, no
      thermal capacitance, no contact/spreading physics beyond edges the caller
      explicitly adds.  A constant resistance to an ambient node crudely
      represents a linearized convection/radiation path only if the caller
      supplies and justifies that resistance.

    Solves the symmetric linear system ``A T_unknown = b`` by Gaussian
    elimination with partial pivoting (pure standard library, deterministic).
    Returns node temperatures, per-edge heat flows (positive ``node_a ->
    node_b``), boundary heat flow and the energy-balance residual.
    """
    if isinstance(n_nodes, bool) or not isinstance(n_nodes, Integral) or int(n_nodes) < 1:
        raise ValueError(f"n_nodes must be an integer >= 1, got {n_nodes!r}")
    n_nodes = int(n_nodes)

    if not isinstance(fixed_temperatures_k, Mapping) or not fixed_temperatures_k:
        raise ValueError("fixed_temperatures_k must be a non-empty mapping of {node_index: temperature_k}")
    fixed: dict[int, float] = {}
    for raw_index, raw_temp in fixed_temperatures_k.items():
        index = _require_node_index("fixed_temperatures_k key", raw_index, n_nodes)
        fixed[index] = _require_absolute_temperature_k(f"fixed_temperatures_k[{index}]", raw_temp)

    if isinstance(power_w, (str, bytes, Mapping)):
        raise ValueError("power_w must be a sequence of finite numbers")
    try:
        power_items = list(power_w)
    except TypeError as exc:
        raise ValueError("power_w must be a sequence of finite numbers") from exc
    if len(power_items) != n_nodes:
        raise ValueError(f"power_w must have length n_nodes={n_nodes}, got {len(power_items)}")
    powers = [_require_finite(f"power_w[{i}]", item) for i, item in enumerate(power_items)]
    for index in fixed:
        if powers[index] != 0.0:
            raise ValueError(
                f"power_w[{index}] must be 0.0 at fixed-temperature node {index}; "
                "fixed nodes are ideal temperature boundaries"
            )

    if isinstance(edges, (str, bytes, Mapping)):
        raise ValueError("edges must be a sequence of ThermalResistanceEdge")
    try:
        edge_items = list(edges)
    except TypeError as exc:
        raise ValueError("edges must be a sequence of ThermalResistanceEdge") from exc

    parsed_edges: list[tuple[int, int, float]] = []
    for edge_index, edge in enumerate(edge_items):
        if not isinstance(edge, ThermalResistanceEdge):
            raise ValueError(
                f"edges[{edge_index}] must be a ThermalResistanceEdge, got {type(edge).__name__}"
            )
        node_a = _require_node_index(f"edges[{edge_index}].node_a", edge.node_a, n_nodes)
        node_b = _require_node_index(f"edges[{edge_index}].node_b", edge.node_b, n_nodes)
        if node_a == node_b:
            raise ValueError(f"edges[{edge_index}] is a self-loop at node {node_a}; self-loops are not allowed")
        resistance = _require_positive(f"edges[{edge_index}].resistance_k_per_w", edge.resistance_k_per_w)
        conductance = 1.0 / resistance
        if not (math.isfinite(conductance) and conductance > 0.0):
            raise ValueError(f"edges[{edge_index}] conductance is non-finite for resistance {resistance!r}")
        parsed_edges.append((node_a, node_b, conductance))

    unknown_nodes = [index for index in range(n_nodes) if index not in fixed]
    position = {node: pos for pos, node in enumerate(unknown_nodes)}
    m = len(unknown_nodes)
    matrix = [[0.0] * m for _ in range(m)]
    rhs = [powers[node] for node in unknown_nodes]

    for node_a, node_b, conductance in parsed_edges:
        a_unknown = node_a in position
        b_unknown = node_b in position
        if a_unknown and b_unknown:
            ia = position[node_a]
            ib = position[node_b]
            matrix[ia][ia] += conductance
            matrix[ib][ib] += conductance
            matrix[ia][ib] -= conductance
            matrix[ib][ia] -= conductance
        elif a_unknown:
            ia = position[node_a]
            matrix[ia][ia] += conductance
            rhs[ia] += conductance * fixed[node_b]
        elif b_unknown:
            ib = position[node_b]
            matrix[ib][ib] += conductance
            rhs[ib] += conductance * fixed[node_a]
        # both fixed: no unknown contribution; branch flow is post-computed

    for row in range(m):
        if not math.isfinite(rhs[row]):
            raise ValueError(
                "thermal network right-hand side is non-finite (overflow in power or conductance * boundary temperature)"
            )
        for col in range(m):
            if not math.isfinite(matrix[row][col]):
                raise ValueError(
                    "thermal network matrix contains non-finite entries (overflow in conductance assembly)"
                )

    solution = _solve_dense_linear_system(matrix, rhs)
    temperatures = [0.0] * n_nodes
    for index, temperature in fixed.items():
        temperatures[index] = temperature
    for node, pos in position.items():
        temperatures[node] = solution[pos]
    for node, temperature in enumerate(temperatures):
        if not math.isfinite(temperature):
            raise ValueError(f"thermal network temperature at node {node} is non-finite (overflow)")
        if not temperature > 0.0:
            raise ValueError(
                f"thermal network temperature at node {node} is {temperature!r} K; "
                "absolute temperatures must be > 0 K"
            )

    branch_flows: list[float] = []
    conductive_outflow = [0.0] * n_nodes  # net heat leaving node through edges
    for node_a, node_b, conductance in parsed_edges:
        flow = (temperatures[node_a] - temperatures[node_b]) * conductance
        if not math.isfinite(flow):
            raise ValueError("thermal network branch heat flow is non-finite (overflow)")
        branch_flows.append(flow)
        conductive_outflow[node_a] += flow
        conductive_outflow[node_b] -= flow
    for node, outflow in enumerate(conductive_outflow):
        if not math.isfinite(outflow):
            raise ValueError(f"thermal network nodal heat accumulation at node {node} is non-finite (overflow)")

    nodal_residuals: list[float] = []
    for node in unknown_nodes:
        residual = abs(conductive_outflow[node] - powers[node])
        if not math.isfinite(residual):
            raise ValueError(f"thermal network nodal energy residual at node {node} is non-finite (overflow)")
        nodal_residuals.append(residual)
    try:
        total_injection = math.fsum(powers[node] for node in unknown_nodes)
        boundary_heat_out = -math.fsum(conductive_outflow[node] for node in fixed)
    except OverflowError as exc:
        raise ValueError("thermal network heat-flow aggregation overflows float range") from exc
    if not (math.isfinite(total_injection) and math.isfinite(boundary_heat_out)):
        raise ValueError("thermal network heat-flow aggregation is non-finite (overflow)")
    global_residual = abs(boundary_heat_out - total_injection)
    if not math.isfinite(global_residual):
        raise ValueError("thermal network global energy residual is non-finite (overflow)")
    energy_residual = max([global_residual] + nodal_residuals)
    if not math.isfinite(energy_residual):
        raise ValueError("thermal network energy residual is non-finite")
    flow_scale = max([1.0, abs(total_injection)] + [abs(v) for v in branch_flows])
    if energy_residual > 1e-7 * flow_scale:
        raise ValueError(
            f"thermal network solve failed the energy-balance residual check: {energy_residual:.3e} W"
        )

    return ThermalNetworkResult(
        node_temperatures_k=tuple(float(t) for t in temperatures),
        branch_heat_flows_w=tuple(float(f) for f in branch_flows),
        fixed_nodes=tuple(sorted(fixed)),
        total_power_injection_w=float(total_injection),
        boundary_heat_out_w=float(boundary_heat_out),
        energy_residual_w=float(energy_residual),
    )
