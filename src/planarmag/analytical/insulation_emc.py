"""Deterministic L0 research-prototype insulation-field, margin and EMC proxies (SI units).

V0.1.8 adds explicit-input, arithmetic-only helpers for early research screening of
planar-transformer / PCB insulation spacing and first-order EMC parasitics:

* ideal 1-D uniform electric field between parallel plates ``E = V / d`` together
  with the caller-supplied allowable field ``E_allow`` -> ``safety_factor = E_allow / E``
  and ``field_margin = E_allow - E``;
* explicit clearance/creepage arithmetic margin ``distance - required`` against a
  caller-supplied required distance (no standards lookup);
* parallel-plate / inter-layer capacitance ``C = eps0 * eps_r * A / d``;
* approximate go-return loop partial inductance for two parallel round wires and
  for two wide parallel current sheets;
* ideal capacitive common-mode displacement-current magnitude ``I = 2*pi*f*C*V``.

Research status and boundaries
------------------------------
These functions are **L0 research prototypes only**.  They are not insulation
coordination, partial-discharge, EMC or safety qualification, not a design
release and not a substitute for standards review, field simulation or hardware
testing.  Hardware remains ``NOT_RELEASED``.  No function returns a pass/fail,
compliant/non-compliant or design-release verdict; every result carries
``research_status = "L0_RESEARCH_PROTOTYPE_ONLY"`` and
``compliance_or_design_release_conclusion = None``.

No material, geometry, clearance/creepage or safety-limit defaults
--------------------------------------------------------------------
Every voltage, thickness, distance, required distance, allowable field,
relative permittivity, area, conductor geometry, frequency and capacitance is a
**mandatory explicit caller argument** with no default.  No standard table
value, material relative permittivity, clearance/creepage rule or dielectric
strength limit is embedded here.  Only the universal physical constants
``EPS_0_F_PER_M`` and ``MU_0_H_PER_M`` are imported from
:mod:`planarmag.core.constants`.  Numbers appearing in docstrings are
illustrative arithmetic only, never material data or standard limits.

Formula sources (explicit, no fabricated citations)
---------------------------------------------------
* uniform field / parallel-plate capacitance: classical electrostatics
  (Gauss's law between equipotential plates; textbook result);
* clearance/creepage margin: plain arithmetic definition against a
  caller-supplied required distance;
* two-wire loop inductance: classical magnetostatics / two-wire transmission-line
  inductance per unit length ``(mu0/pi) * (ln(d/a) + 1/4)`` for ``d >> a`` and
  long lines, including the uniform-current internal-inductance term ``1/4``
  (textbook result; approximation);
* wide-sheet loop inductance: classical parallel-plate current-sheet partial
  inductance ``mu0 * h * l / w`` for ``w >> h`` and ``l >> h`` (textbook result;
  approximation);
* common-mode displacement current: capacitor constitutive relation
  ``I = C * dV/dt`` for a sinusoidal waveform -> ``2*pi*f*C*V``.

These are textbook/classical analytical expressions; no project-specific
literature reference is claimed or fabricated.

Validation policy
-----------------
All numeric inputs must be finite Python/NumPy real numbers; booleans,
strings, ``None``, ``NaN`` and ``+/-inf`` are rejected with ``ValueError``.
Voltages, thicknesses, distances, required distances, allowable fields,
permittivities, areas, lengths, spacings, radii, widths, frequencies and
capacitances must be strictly positive, except ``relative_permittivity`` which
must additionally be ``>= 1.0`` (vacuum lower bound for a passive dielectric).
For two round wires the center-to-center spacing must satisfy
``center_spacing_m > 2 * conductor_radius_m`` (non-overlapping conductors).
Non-finite derived results (overflow/underflow) also raise ``ValueError``.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from numbers import Real

from planarmag.core.constants import EPS_0_F_PER_M, MU_0_H_PER_M

__all__ = [
    "RESEARCH_STATUS",
    "EVIDENCE_TIER",
    "HARDWARE_STATUS",
    "LIMITATIONS",
    "UniformFieldResult",
    "ParallelPlateCapacitanceResult",
    "ClearanceCreepageMarginResult",
    "ParallelWireLoopInductanceResult",
    "WideSheetLoopInductanceResult",
    "CommonModeCurrentResult",
    "parallel_plate_uniform_field",
    "clearance_creepage_margin",
    "parallel_plate_capacitance",
    "parallel_wire_loop_partial_inductance",
    "wide_sheet_return_loop_inductance",
    "common_mode_displacement_current",
]

RESEARCH_STATUS = "L0_RESEARCH_PROTOTYPE_ONLY"
EVIDENCE_TIER = "L0"
HARDWARE_STATUS = "NOT_RELEASED"

LIMITATIONS = (
    "L0 research prototype only: explicit caller-supplied inputs and textbook arithmetic; "
    "not insulation coordination, not partial-discharge or dielectric-withstand qualification, "
    "not an EMC or safety assessment, not a design release; hardware remains NOT_RELEASED.",
    "No standards/regulatory limit values, material relative permittivities, dielectric strength "
    "limits, clearance/creepage tables or altitude/pollution/coating corrections are built in; "
    "every limit or required distance is an explicit caller input and no standard lookup is performed.",
    "Uniform-field results assume an ideal 1-D field between infinite parallel equipotential "
    "plates; fringing, edge/triple-junction stress enhancement, surface roughness, voids/delamination, "
    "partial discharge, space charge, temperature/humidity/aging and multi-layer field grading are excluded.",
    "Capacitance results use the infinite parallel-plate formula C = eps0*eps_r*A/d; fringing/edge "
    "fields, finite plate extent, stacked/interfacial dielectrics, series/parallel layer combinations, "
    "frequency/temperature dependence and dielectric losses are excluded.",
    "Loop-inductance results are low-frequency, uniform-current approximations (two round wires with "
    "d >> a and l >> d; wide parallel sheets with w >> h and l >> h); skin/proximity effects, finite "
    "width/thickness, edge crowding, nearby conductors, magnetic cores, vias/leads and partial-"
    "inductance decomposition are excluded. They are order-of-magnitude proxies only.",
    "Common-mode current is an ideal capacitive displacement-current magnitude only; winding/stray "
    "capacitance network, switch-node dv/dt harmonics, inductance, resonance, propagation, grounding, "
    "impedance termination, shielding, filter and LISN/EMC limit behaviour are excluded.",
    "Relative permittivity, allowable field, required distance and geometry must come from the "
    "caller with traceable provenance; illustrative/synthetic example values are not material data, "
    "not standard limits and must not be reused as design inputs.",
    "No function returns a pass/fail, compliant/non-compliant, safe-to-energize or release verdict; "
    "a negative margin or safety factor below one is an arithmetic result requiring formal engineering "
    "review, not an automated rejection or approval.",
    "No external dataset, L4 measurement, solver (FEMM/Maxwell/PLECS) or hardware experiment is used, "
    "calibrated or validated here; L4 verification of dielectric withstand, partial discharge, "
    "capacitance, loop inductance and common-mode current is future work.",
    "Values are deterministic Python float arithmetic in SI units; no uncertainty propagation, "
    "tolerance stack-up or measurement comparison is performed.",
)

_COMMON_WARNING = (
    "L0 research prototype only: explicit caller-supplied inputs and formula arithmetic; not insulation "
    "coordination, partial-discharge, EMC or safety qualification and not a design release; hardware NOT_RELEASED."
)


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


def _require_relative_permittivity(value: float) -> float:
    result = _require_positive("relative_permittivity", value)
    if result < 1.0:
        raise ValueError(f"relative_permittivity must be >= 1.0 (vacuum lower bound), got {value!r}")
    return result


def _require_finite_positive_result(name: str, value: float) -> float:
    if not (math.isfinite(value) and value > 0.0):
        raise ValueError(f"{name} is non-finite or non-positive for the given inputs (overflow/underflow)")
    return value


def _require_finite_result(name: str, value: float) -> float:
    if not math.isfinite(value):
        raise ValueError(f"{name} is non-finite for the given inputs (overflow)")
    return value


def _checked_positive_ratio(numerator: float, denominator: float, name: str) -> float:
    try:
        ratio = numerator / denominator
    except OverflowError as exc:
        raise ValueError(f"{name} is non-finite for the given inputs (overflow)") from exc
    return _require_finite_positive_result(name, ratio)


def _checked_finite_ratio(numerator: float, denominator: float, name: str) -> float:
    try:
        ratio = numerator / denominator
    except OverflowError as exc:
        raise ValueError(f"{name} is non-finite for the given inputs (overflow)") from exc
    return _require_finite_result(name, ratio)


# ---------------------------------------------------------------------------
# Result containers (frozen; every result carries formula/inputs/units/warnings)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class UniformFieldResult:
    """Result of :func:`parallel_plate_uniform_field` (SI units, L0 research only).

    Attributes
    ----------
    voltage_v, thickness_m, relative_permittivity, allowable_field_v_per_m:
        Validated caller inputs [V, m, 1, V/m].  ``allowable_field_v_per_m`` is
        an explicit caller-supplied limit, not a built-in standard/material value.
    electric_field_v_per_m:
        ``E = V / d`` [V/m]; independent of ``relative_permittivity`` in the
        uniform 1-D parallel-plate model.
    electric_displacement_c_per_m2:
        ``D = eps0 * eps_r * E`` [C/m^2].
    capacitance_per_area_f_per_m2:
        ``C'' = eps0 * eps_r / d`` [F/m^2].
    field_margin_v_per_m:
        ``E_allow - E`` [V/m]; may be negative when ``E > E_allow``.
    safety_factor:
        ``E_allow / E`` [1]; dimensionless arithmetic ratio, not a compliance verdict.
    formula, formula_source, inputs, units, warnings:
        Formula text, explicit formula provenance, validated SI inputs, unit
        strings and research/exclusion warnings.
    research_status, evidence_tier, hardware_status:
        Fixed ``L0_RESEARCH_PROTOTYPE_ONLY`` / ``L0`` / ``NOT_RELEASED`` tags.
    compliance_or_design_release_conclusion:
        Always ``None``; this module never issues compliance or release verdicts.
    """

    voltage_v: float
    thickness_m: float
    relative_permittivity: float
    allowable_field_v_per_m: float
    electric_field_v_per_m: float
    electric_displacement_c_per_m2: float
    capacitance_per_area_f_per_m2: float
    field_margin_v_per_m: float
    safety_factor: float
    formula: str
    formula_source: str
    inputs: dict[str, float]
    units: dict[str, str]
    warnings: tuple[str, ...]
    research_status: str = RESEARCH_STATUS
    evidence_tier: str = EVIDENCE_TIER
    hardware_status: str = HARDWARE_STATUS
    compliance_or_design_release_conclusion: None = None

    def as_dict(self) -> dict[str, object]:
        """Return a JSON-safe dict (lists for tuple/dict copies, None conclusion)."""
        return {
            "voltage_v": self.voltage_v,
            "thickness_m": self.thickness_m,
            "relative_permittivity": self.relative_permittivity,
            "allowable_field_v_per_m": self.allowable_field_v_per_m,
            "electric_field_v_per_m": self.electric_field_v_per_m,
            "electric_displacement_c_per_m2": self.electric_displacement_c_per_m2,
            "capacitance_per_area_f_per_m2": self.capacitance_per_area_f_per_m2,
            "field_margin_v_per_m": self.field_margin_v_per_m,
            "safety_factor": self.safety_factor,
            "formula": self.formula,
            "formula_source": self.formula_source,
            "inputs": dict(self.inputs),
            "units": dict(self.units),
            "warnings": list(self.warnings),
            "research_status": self.research_status,
            "evidence_tier": self.evidence_tier,
            "hardware_status": self.hardware_status,
            "compliance_or_design_release_conclusion": self.compliance_or_design_release_conclusion,
        }


@dataclass(frozen=True)
class ParallelPlateCapacitanceResult:
    """Result of :func:`parallel_plate_capacitance` (SI units, L0 research only).

    Attributes
    ----------
    area_m2, thickness_m, relative_permittivity:
        Validated caller inputs [m^2, m, 1].
    capacitance_f:
        ``C = eps0 * eps_r * A / d`` [F].
    capacitance_per_area_f_per_m2:
        ``C'' = eps0 * eps_r / d = C / A`` [F/m^2].
    formula, formula_source, inputs, units, warnings:
        Formula text, source note, validated inputs, unit strings and warnings.
    research_status, evidence_tier, hardware_status:
        Fixed ``L0_RESEARCH_PROTOTYPE_ONLY`` / ``L0`` / ``NOT_RELEASED`` tags.
    compliance_or_design_release_conclusion:
        Always ``None``.
    """

    area_m2: float
    thickness_m: float
    relative_permittivity: float
    capacitance_f: float
    capacitance_per_area_f_per_m2: float
    formula: str
    formula_source: str
    inputs: dict[str, float]
    units: dict[str, str]
    warnings: tuple[str, ...]
    research_status: str = RESEARCH_STATUS
    evidence_tier: str = EVIDENCE_TIER
    hardware_status: str = HARDWARE_STATUS
    compliance_or_design_release_conclusion: None = None

    def as_dict(self) -> dict[str, object]:
        """Return a JSON-safe dict."""
        return {
            "area_m2": self.area_m2,
            "thickness_m": self.thickness_m,
            "relative_permittivity": self.relative_permittivity,
            "capacitance_f": self.capacitance_f,
            "capacitance_per_area_f_per_m2": self.capacitance_per_area_f_per_m2,
            "formula": self.formula,
            "formula_source": self.formula_source,
            "inputs": dict(self.inputs),
            "units": dict(self.units),
            "warnings": list(self.warnings),
            "research_status": self.research_status,
            "evidence_tier": self.evidence_tier,
            "hardware_status": self.hardware_status,
            "compliance_or_design_release_conclusion": self.compliance_or_design_release_conclusion,
        }


@dataclass(frozen=True)
class ClearanceCreepageMarginResult:
    """Result of :func:`clearance_creepage_margin` (SI units, L0 research only).

    Attributes
    ----------
    actual_distance_m, required_distance_m:
        Validated caller inputs [m].  ``required_distance_m`` is explicit; no
        standards-based clearance/creepage table lookup is performed.
    margin_m:
        ``actual_distance_m - required_distance_m`` [m]; may be negative.
    relative_margin:
        ``(actual_distance_m - required_distance_m) / required_distance_m`` [1].
    distance_ratio:
        ``actual_distance_m / required_distance_m`` [1].
    formula, formula_source, inputs, units, warnings:
        Formula text, source note, validated inputs, unit strings and warnings.
    research_status, evidence_tier, hardware_status:
        Fixed ``L0_RESEARCH_PROTOTYPE_ONLY`` / ``L0`` / ``NOT_RELEASED`` tags.
    compliance_or_design_release_conclusion:
        Always ``None``.
    """

    actual_distance_m: float
    required_distance_m: float
    margin_m: float
    relative_margin: float
    distance_ratio: float
    formula: str
    formula_source: str
    inputs: dict[str, float]
    units: dict[str, str]
    warnings: tuple[str, ...]
    research_status: str = RESEARCH_STATUS
    evidence_tier: str = EVIDENCE_TIER
    hardware_status: str = HARDWARE_STATUS
    compliance_or_design_release_conclusion: None = None

    def as_dict(self) -> dict[str, object]:
        """Return a JSON-safe dict."""
        return {
            "actual_distance_m": self.actual_distance_m,
            "required_distance_m": self.required_distance_m,
            "margin_m": self.margin_m,
            "relative_margin": self.relative_margin,
            "distance_ratio": self.distance_ratio,
            "formula": self.formula,
            "formula_source": self.formula_source,
            "inputs": dict(self.inputs),
            "units": dict(self.units),
            "warnings": list(self.warnings),
            "research_status": self.research_status,
            "evidence_tier": self.evidence_tier,
            "hardware_status": self.hardware_status,
            "compliance_or_design_release_conclusion": self.compliance_or_design_release_conclusion,
        }


@dataclass(frozen=True)
class ParallelWireLoopInductanceResult:
    """Result of :func:`parallel_wire_loop_partial_inductance` (SI, L0 research only).

    Attributes
    ----------
    length_m, center_spacing_m, conductor_radius_m:
        Validated caller inputs [m]; requires ``center_spacing_m > 2 * conductor_radius_m``.
    inductance_h:
        Approximate go-return loop inductance ``L ~= (mu0 * l / pi) * (ln(d / a) + 1/4)`` [H].
    inductance_per_length_h_per_m:
        ``L' ~= (mu0 / pi) * (ln(d / a) + 1/4)`` [H/m].
    formula, formula_source, inputs, units, warnings:
        Formula text, source note, validated inputs, unit strings and warnings.
    research_status, evidence_tier, hardware_status:
        Fixed ``L0_RESEARCH_PROTOTYPE_ONLY`` / ``L0`` / ``NOT_RELEASED`` tags.
    compliance_or_design_release_conclusion:
        Always ``None``.
    """

    length_m: float
    center_spacing_m: float
    conductor_radius_m: float
    inductance_h: float
    inductance_per_length_h_per_m: float
    formula: str
    formula_source: str
    inputs: dict[str, float]
    units: dict[str, str]
    warnings: tuple[str, ...]
    research_status: str = RESEARCH_STATUS
    evidence_tier: str = EVIDENCE_TIER
    hardware_status: str = HARDWARE_STATUS
    compliance_or_design_release_conclusion: None = None

    def as_dict(self) -> dict[str, object]:
        """Return a JSON-safe dict."""
        return {
            "length_m": self.length_m,
            "center_spacing_m": self.center_spacing_m,
            "conductor_radius_m": self.conductor_radius_m,
            "inductance_h": self.inductance_h,
            "inductance_per_length_h_per_m": self.inductance_per_length_h_per_m,
            "formula": self.formula,
            "formula_source": self.formula_source,
            "inputs": dict(self.inputs),
            "units": dict(self.units),
            "warnings": list(self.warnings),
            "research_status": self.research_status,
            "evidence_tier": self.evidence_tier,
            "hardware_status": self.hardware_status,
            "compliance_or_design_release_conclusion": self.compliance_or_design_release_conclusion,
        }


@dataclass(frozen=True)
class WideSheetLoopInductanceResult:
    """Result of :func:`wide_sheet_return_loop_inductance` (SI, L0 research only).

    Attributes
    ----------
    length_m, sheet_spacing_m, sheet_width_m:
        Validated caller inputs [m].
    inductance_h:
        Approximate go-return loop inductance ``L ~= mu0 * h * l / w`` [H].
    inductance_per_length_h_per_m:
        ``L' ~= mu0 * h / w`` [H/m].
    formula, formula_source, inputs, units, warnings:
        Formula text, source note, validated inputs, unit strings and warnings.
    research_status, evidence_tier, hardware_status:
        Fixed ``L0_RESEARCH_PROTOTYPE_ONLY`` / ``L0`` / ``NOT_RELEASED`` tags.
    compliance_or_design_release_conclusion:
        Always ``None``.
    """

    length_m: float
    sheet_spacing_m: float
    sheet_width_m: float
    inductance_h: float
    inductance_per_length_h_per_m: float
    formula: str
    formula_source: str
    inputs: dict[str, float]
    units: dict[str, str]
    warnings: tuple[str, ...]
    research_status: str = RESEARCH_STATUS
    evidence_tier: str = EVIDENCE_TIER
    hardware_status: str = HARDWARE_STATUS
    compliance_or_design_release_conclusion: None = None

    def as_dict(self) -> dict[str, object]:
        """Return a JSON-safe dict."""
        return {
            "length_m": self.length_m,
            "sheet_spacing_m": self.sheet_spacing_m,
            "sheet_width_m": self.sheet_width_m,
            "inductance_h": self.inductance_h,
            "inductance_per_length_h_per_m": self.inductance_per_length_h_per_m,
            "formula": self.formula,
            "formula_source": self.formula_source,
            "inputs": dict(self.inputs),
            "units": dict(self.units),
            "warnings": list(self.warnings),
            "research_status": self.research_status,
            "evidence_tier": self.evidence_tier,
            "hardware_status": self.hardware_status,
            "compliance_or_design_release_conclusion": self.compliance_or_design_release_conclusion,
        }


@dataclass(frozen=True)
class CommonModeCurrentResult:
    """Result of :func:`common_mode_displacement_current` (SI, L0 research only).

    Attributes
    ----------
    frequency_hz, voltage_v, capacitance_f:
        Validated caller inputs [Hz, V, F].  The same amplitude convention
        (peak or RMS) applies to ``voltage_v`` and ``current_a``.
    angular_frequency_rad_per_s:
        ``omega = 2 * pi * f`` [rad/s].
    current_a:
        ``I = omega * C * V = 2 * pi * f * C * V`` [A] (same amplitude convention
        as ``voltage_v``).
    formula, formula_source, inputs, units, warnings:
        Formula text, source note, validated inputs, unit strings and warnings.
    research_status, evidence_tier, hardware_status:
        Fixed ``L0_RESEARCH_PROTOTYPE_ONLY`` / ``L0`` / ``NOT_RELEASED`` tags.
    compliance_or_design_release_conclusion:
        Always ``None``.
    """

    frequency_hz: float
    voltage_v: float
    capacitance_f: float
    angular_frequency_rad_per_s: float
    current_a: float
    formula: str
    formula_source: str
    inputs: dict[str, float]
    units: dict[str, str]
    warnings: tuple[str, ...]
    research_status: str = RESEARCH_STATUS
    evidence_tier: str = EVIDENCE_TIER
    hardware_status: str = HARDWARE_STATUS
    compliance_or_design_release_conclusion: None = None

    def as_dict(self) -> dict[str, object]:
        """Return a JSON-safe dict."""
        return {
            "frequency_hz": self.frequency_hz,
            "voltage_v": self.voltage_v,
            "capacitance_f": self.capacitance_f,
            "angular_frequency_rad_per_s": self.angular_frequency_rad_per_s,
            "current_a": self.current_a,
            "formula": self.formula,
            "formula_source": self.formula_source,
            "inputs": dict(self.inputs),
            "units": dict(self.units),
            "warnings": list(self.warnings),
            "research_status": self.research_status,
            "evidence_tier": self.evidence_tier,
            "hardware_status": self.hardware_status,
            "compliance_or_design_release_conclusion": self.compliance_or_design_release_conclusion,
        }


# ---------------------------------------------------------------------------
# (a) 1-D uniform field, capacitance and explicit safety factor
# ---------------------------------------------------------------------------

_UNIFORM_FIELD_FORMULA = (
    "E = V / d; D = eps0 * eps_r * E; C'' = eps0 * eps_r / d; "
    "safety_factor = E_allow / E; field_margin = E_allow - E"
)
_UNIFORM_FIELD_SOURCE = (
    "Classical electrostatics: uniform 1-D field between infinite parallel equipotential plates "
    "(Gauss's law / parallel-plate capacitor); textbook result, no project-specific citation claimed."
)


def parallel_plate_uniform_field(
    voltage_v: float,
    thickness_m: float,
    relative_permittivity: float,
    allowable_field_v_per_m: float,
) -> UniformFieldResult:
    """Ideal 1-D uniform field and explicit safety factor for a parallel-plate dielectric.

    Formula (SI, classical electrostatics)::

        E = V / d                               [V/m]
        D = eps0 * eps_r * E                    [C/m^2]
        C'' = eps0 * eps_r / d                  [F/m^2]
        safety_factor = E_allow / E             [1]
        field_margin = E_allow - E              [V/m]

    In the ideal uniform 1-D parallel-plate model the field ``E`` depends only
    on applied voltage ``V`` and dielectric thickness ``d``; ``relative_permittivity``
    ``eps_r`` enters the electric displacement ``D`` and the per-area capacitance
    ``C''``.  All inputs are mandatory explicit caller values: ``allowable_field_v_per_m``
    is a caller-supplied limit (not a built-in standard or material value), and
    ``relative_permittivity`` is a caller-supplied value (not a material default;
    must be finite and ``>= 1.0``, the vacuum lower bound).

    The returned ``safety_factor`` and ``field_margin_v_per_m`` are arithmetic
    only and imply no pass/fail, compliance or design-release verdict.  Negative
    ``field_margin_v_per_m`` and ``safety_factor < 1`` are returned normally (not
    rejected) so callers can see the deficit.  Excluded: fringing, edge/triple-
    junction field enhancement, voids, partial discharge, temperature/humidity/
    aging, multi-layer field grading and any dielectric-strength standard.

    Raises ``ValueError`` for non-finite, boolean, non-real, non-positive inputs,
    ``relative_permittivity < 1.0``, or non-finite derived results (overflow).
    """
    voltage = _require_positive("voltage_v", voltage_v)
    thickness = _require_positive("thickness_m", thickness_m)
    permittivity_rel = _require_relative_permittivity(relative_permittivity)
    allowable = _require_positive("allowable_field_v_per_m", allowable_field_v_per_m)

    electric_field = _checked_positive_ratio(voltage, thickness, "electric_field_v_per_m")
    eps = EPS_0_F_PER_M * permittivity_rel
    if not (math.isfinite(eps) and eps > 0.0):
        raise ValueError("eps0 * relative_permittivity is non-finite for the given inputs (overflow/underflow)")
    displacement = _require_finite_positive_result(
        "electric_displacement_c_per_m2", eps * electric_field
    )
    capacitance_per_area = _checked_positive_ratio(
        eps, thickness, "capacitance_per_area_f_per_m2"
    )
    safety_factor = _checked_positive_ratio(allowable, electric_field, "safety_factor")
    field_margin = _require_finite_result("field_margin_v_per_m", allowable - electric_field)

    warnings = (
        _COMMON_WARNING,
        "Ideal 1-D uniform field between infinite parallel plates (E = V / d): ignores fringing, edge "
        "stress enhancement, surface roughness, voids, partial discharge, space charge, temperature/humidity/"
        "aging and multi-layer field grading; E is independent of relative_permittivity in this model.",
        "allowable_field_v_per_m is an explicit caller-supplied limit (not a built-in standard or material "
        "value); safety_factor = E_allow / E and field_margin = E_allow - E are arithmetic only and imply no "
        "pass/fail, compliance or design-release verdict; a negative margin is a research observation.",
    )
    inputs = {
        "voltage_v": voltage,
        "thickness_m": thickness,
        "relative_permittivity": permittivity_rel,
        "allowable_field_v_per_m": allowable,
    }
    units = {
        "voltage_v": "V",
        "thickness_m": "m",
        "relative_permittivity": "1 (dimensionless)",
        "allowable_field_v_per_m": "V/m",
        "electric_field_v_per_m": "V/m",
        "electric_displacement_c_per_m2": "C/m^2",
        "capacitance_per_area_f_per_m2": "F/m^2",
        "field_margin_v_per_m": "V/m",
        "safety_factor": "1 (dimensionless)",
    }
    return UniformFieldResult(
        voltage_v=voltage,
        thickness_m=thickness,
        relative_permittivity=permittivity_rel,
        allowable_field_v_per_m=allowable,
        electric_field_v_per_m=electric_field,
        electric_displacement_c_per_m2=displacement,
        capacitance_per_area_f_per_m2=capacitance_per_area,
        field_margin_v_per_m=field_margin,
        safety_factor=safety_factor,
        formula=_UNIFORM_FIELD_FORMULA,
        formula_source=_UNIFORM_FIELD_SOURCE,
        inputs=inputs,
        units=units,
        warnings=warnings,
    )


_CAPACITANCE_FORMULA = "C = eps0 * eps_r * A / d; C'' = C / A = eps0 * eps_r / d"
_CAPACITANCE_SOURCE = (
    "Classical electrostatics: infinite parallel-plate capacitor (Gauss's law between equipotential "
    "plates); textbook result, no project-specific citation claimed."
)


def parallel_plate_capacitance(
    area_m2: float,
    thickness_m: float,
    relative_permittivity: float,
) -> ParallelPlateCapacitanceResult:
    """Parallel-plate / inter-layer capacitance ``C = eps0 * eps_r * A / d`` [F].

    Formula (SI, classical electrostatics)::

        C = eps0 * eps_r * A / d                [F]
        C'' = C / A = eps0 * eps_r / d          [F/m^2]

    ``area_m2`` is the overlapping plate area ``A`` [m^2], ``thickness_m`` is the
    dielectric separation ``d`` [m], and ``relative_permittivity`` is the
    caller-supplied relative permittivity ``eps_r`` (>= 1.0, no material
    default).  All three parameters are mandatory.  This is the ideal infinite
    parallel-plate approximation: fringing/edge fields, finite plate extent,
    stacked/interfacial dielectrics, frequency/temperature dependence and
    dielectric loss are excluded.  No pass/fail or design-release conclusion is
    produced.

    Raises ``ValueError`` for non-finite, boolean, non-real, non-positive inputs,
    ``relative_permittivity < 1.0``, or non-finite results (overflow/underflow).
    """
    area = _require_positive("area_m2", area_m2)
    thickness = _require_positive("thickness_m", thickness_m)
    permittivity_rel = _require_relative_permittivity(relative_permittivity)

    eps = EPS_0_F_PER_M * permittivity_rel
    if not (math.isfinite(eps) and eps > 0.0):
        raise ValueError("eps0 * relative_permittivity is non-finite for the given inputs (overflow/underflow)")
    capacitance_per_area = _checked_positive_ratio(
        eps, thickness, "capacitance_per_area_f_per_m2"
    )
    capacitance = _require_finite_positive_result(
        "capacitance_f", capacitance_per_area * area
    )

    warnings = (
        _COMMON_WARNING,
        "Infinite parallel-plate approximation C = eps0 * eps_r * A / d: ignores fringing/edge fields, "
        "finite plate extent, stacked/interfacial dielectrics, series/parallel layer combinations, "
        "frequency/temperature dependence of relative_permittivity and dielectric losses.",
        "relative_permittivity is an explicit caller-supplied value (not a built-in material constant); "
        "area_m2 is the assumed uniform overlap area and no layout/geometry extraction is performed; "
        "the capacitance is arithmetic only and implies no pass/fail, compliance or design-release verdict.",
    )
    inputs = {
        "area_m2": area,
        "thickness_m": thickness,
        "relative_permittivity": permittivity_rel,
    }
    units = {
        "area_m2": "m^2",
        "thickness_m": "m",
        "relative_permittivity": "1 (dimensionless)",
        "capacitance_f": "F",
        "capacitance_per_area_f_per_m2": "F/m^2",
    }
    return ParallelPlateCapacitanceResult(
        area_m2=area,
        thickness_m=thickness,
        relative_permittivity=permittivity_rel,
        capacitance_f=capacitance,
        capacitance_per_area_f_per_m2=capacitance_per_area,
        formula=_CAPACITANCE_FORMULA,
        formula_source=_CAPACITANCE_SOURCE,
        inputs=inputs,
        units=units,
        warnings=warnings,
    )


# ---------------------------------------------------------------------------
# (b) Explicit clearance / creepage margin (no standards lookup)
# ---------------------------------------------------------------------------

_MARGIN_FORMULA = (
    "margin = actual_distance - required_distance; "
    "relative_margin = (actual_distance - required_distance) / required_distance; "
    "distance_ratio = actual_distance / required_distance"
)
_MARGIN_SOURCE = (
    "Plain arithmetic margin definition against an explicit caller-supplied required_distance_m; "
    "no standards table, formula or lookup is used or implied."
)


def clearance_creepage_margin(
    actual_distance_m: float,
    required_distance_m: float,
) -> ClearanceCreepageMarginResult:
    """Explicit clearance/creepage arithmetic margin ``distance - required`` [m].

    Formula (SI, plain arithmetic)::

        margin_m = actual_distance_m - required_distance_m              [m]
        relative_margin = margin_m / required_distance_m                [1]
        distance_ratio = actual_distance_m / required_distance_m        [1]

    Both distances are mandatory explicit caller inputs.  ``required_distance_m``
    must be derived by the caller from whatever standard, rule or engineering
    requirement applies; this module contains **no** clearance/creepage table,
    working-voltage/altitude/pollution-degree/coating/CTI rule or standard
    lookup.  The result is not a compliance verdict: ``margin_m >= 0`` merely
    means the supplied actual distance is at least the supplied required
    distance, and a negative margin is returned normally as an arithmetic
    deficit.  No pass/fail field is produced.

    Raises ``ValueError`` for non-finite, boolean, non-real or non-positive
    distances, or non-finite results (overflow).
    """
    actual = _require_positive("actual_distance_m", actual_distance_m)
    required = _require_positive("required_distance_m", required_distance_m)

    margin = _require_finite_result("margin_m", actual - required)
    relative_margin = _checked_finite_ratio(margin, required, "relative_margin")
    distance_ratio = _checked_positive_ratio(actual, required, "distance_ratio")

    warnings = (
        _COMMON_WARNING,
        "required_distance_m is an explicit caller-supplied value; no standards-based clearance/creepage "
        "table lookup, working-voltage/altitude/pollution-degree/coating/CTI correction or creepage-path "
        "extraction is performed by this module.",
        "The margin is plain arithmetic (distance - required) and implies no pass/fail, compliance or "
        "design-release verdict; a zero or negative margin is returned as an arithmetic observation and "
        "requires formal engineering review rather than automatic approval or rejection.",
    )
    inputs = {
        "actual_distance_m": actual,
        "required_distance_m": required,
    }
    units = {
        "actual_distance_m": "m",
        "required_distance_m": "m",
        "margin_m": "m",
        "relative_margin": "1 (dimensionless)",
        "distance_ratio": "1 (dimensionless)",
    }
    return ClearanceCreepageMarginResult(
        actual_distance_m=actual,
        required_distance_m=required,
        margin_m=margin,
        relative_margin=relative_margin,
        distance_ratio=distance_ratio,
        formula=_MARGIN_FORMULA,
        formula_source=_MARGIN_SOURCE,
        inputs=inputs,
        units=units,
        warnings=warnings,
    )


# ---------------------------------------------------------------------------
# (c) EMC / parasitic proxies: loop partial inductance and common-mode current
# ---------------------------------------------------------------------------

_WIRE_LOOP_FORMULA = "L_loop ~= (mu0 * l / pi) * (ln(d / a) + 1/4); L' = L_loop / l [d >> a, l >> d]"
_WIRE_LOOP_SOURCE = (
    "Classical magnetostatics / two-wire transmission-line inductance per unit length "
    "L' = (mu0/pi) * (ln(d/a) + 1/4) for two round wires with center spacing d >> radius a and long line, "
    "including the uniform-current internal-inductance term 1/4; textbook approximation, no "
    "project-specific citation claimed."
)


def parallel_wire_loop_partial_inductance(
    length_m: float,
    center_spacing_m: float,
    conductor_radius_m: float,
) -> ParallelWireLoopInductanceResult:
    """Approximate go-return loop partial inductance of two parallel round wires [H].

    Formula (SI, classical magnetostatics; **approximation**)::

        L_loop ~= (mu0 * l / pi) * (ln(d / a) + 1/4)       [H]
        L' = L_loop / l ~= (mu0 / pi) * (ln(d / a) + 1/4)  [H/m]

    ``length_m`` is the common go-return length ``l`` [m], ``center_spacing_m``
    is the center-to-center spacing ``d`` [m] and ``conductor_radius_m`` is the
    round conductor radius ``a`` [m].  The expression is the long-line two-wire
    transmission-line inductance per unit length approximated for ``d >> a``
    (and ``l >> d``), including the ``1/4`` term for uniform DC current internal
    inductance; at high frequency skin/proximity effects remove the internal
    term and redistribute current, so this is an order-of-magnitude proxy only.
    Excluded: finite length/end effects, skin/proximity effects, nearby
    conductors, magnetic core/permeability and via/lead geometry.  All three
    inputs are mandatory explicit values (no defaults) and the result is not an
    EMC compliance or design-release conclusion.

    Requires ``center_spacing_m > 2 * conductor_radius_m`` (non-overlapping
    round conductors).  Raises ``ValueError`` for non-finite, boolean, non-real
    or non-positive inputs, overlapping conductors, or non-finite results.
    """
    length = _require_positive("length_m", length_m)
    spacing = _require_positive("center_spacing_m", center_spacing_m)
    radius = _require_positive("conductor_radius_m", conductor_radius_m)
    if not spacing > 2.0 * radius:
        raise ValueError(
            "center_spacing_m must be > 2 * conductor_radius_m, got "
            f"center_spacing_m={center_spacing_m!r}, conductor_radius_m={conductor_radius_m!r}"
        )
    ratio = _checked_positive_ratio(spacing, radius, "center_spacing_m / conductor_radius_m")
    if not ratio > 2.0:
        raise ValueError(
            "center_spacing_m / conductor_radius_m must be > 2 for non-overlapping conductors, "
            f"got ratio={ratio!r}"
        )
    log_term = math.log(ratio) + 0.25
    if not (math.isfinite(log_term) and log_term > 0.0):
        raise ValueError("ln(center_spacing_m / conductor_radius_m) + 1/4 is non-finite for the given inputs")
    per_length = _require_finite_positive_result(
        "inductance_per_length_h_per_m", (MU_0_H_PER_M / math.pi) * log_term
    )
    inductance = _require_finite_positive_result("inductance_h", per_length * length)

    warnings = (
        _COMMON_WARNING,
        "Approximate long-line two-wire go-return loop inductance L ~= (mu0*l/pi)*(ln(d/a)+1/4) for round "
        "conductors with center spacing d >> radius a and l >> d; the 1/4 term assumes uniform DC current "
        "internal inductance and is not valid for skin/proximity-dominated high-frequency current.",
        "Ignores finite-length/end and lead geometry, skin/proximity effects, nearby conductors, magnetic "
        "core/permeability and partial-inductance decomposition; order-of-magnitude research proxy only, "
        "implies no pass/fail, EMC compliance or design-release verdict.",
    )
    inputs = {
        "length_m": length,
        "center_spacing_m": spacing,
        "conductor_radius_m": radius,
    }
    units = {
        "length_m": "m",
        "center_spacing_m": "m",
        "conductor_radius_m": "m",
        "inductance_h": "H",
        "inductance_per_length_h_per_m": "H/m",
    }
    return ParallelWireLoopInductanceResult(
        length_m=length,
        center_spacing_m=spacing,
        conductor_radius_m=radius,
        inductance_h=inductance,
        inductance_per_length_h_per_m=per_length,
        formula=_WIRE_LOOP_FORMULA,
        formula_source=_WIRE_LOOP_SOURCE,
        inputs=inputs,
        units=units,
        warnings=warnings,
    )


_SHEET_LOOP_FORMULA = "L_loop ~= mu0 * h * l / w; L' = L_loop / l = mu0 * h / w [w >> h, l >> h]"
_SHEET_LOOP_SOURCE = (
    "Classical parallel-plate current-sheet (transmission-line) partial inductance L' = mu0 * h / w for two "
    "wide parallel current sheets carrying opposite uniform currents, w >> h and l >> h, no fringing; "
    "textbook magnetostatics approximation, no project-specific citation claimed."
)


def wide_sheet_return_loop_inductance(
    length_m: float,
    sheet_spacing_m: float,
    sheet_width_m: float,
) -> WideSheetLoopInductanceResult:
    """Approximate go-return loop partial inductance of two wide parallel current sheets [H].

    Formula (SI, classical magnetostatics; **approximation**)::

        L_loop ~= mu0 * h * l / w      [H]
        L' = L_loop / l = mu0 * h / w  [H/m]

    ``length_m`` is the common current-path length ``l`` [m], ``sheet_spacing_m``
    is the separation ``h`` [m] between the two wide sheets carrying opposite
    uniform currents, and ``sheet_width_m`` is the sheet width ``w`` [m].  Valid
    as an order-of-magnitude proxy when ``w >> h`` and ``l >> h`` with uniform
    current and negligible fringing; excluded are skin/proximity effects, edge
    crowding, finite width/thickness, nearby conductors, magnetic core and
    via/lead geometry.  All three inputs are mandatory explicit values (no
    defaults); the result is not an EMC compliance or design-release conclusion.

    Raises ``ValueError`` for non-finite, boolean, non-real or non-positive
    inputs, or non-finite results (overflow/underflow).
    """
    length = _require_positive("length_m", length_m)
    spacing = _require_positive("sheet_spacing_m", sheet_spacing_m)
    width = _require_positive("sheet_width_m", sheet_width_m)

    numerator = MU_0_H_PER_M * spacing
    if not (math.isfinite(numerator) and numerator > 0.0):
        raise ValueError("mu0 * sheet_spacing_m is non-finite for the given inputs (overflow/underflow)")
    per_length = _checked_positive_ratio(numerator, width, "inductance_per_length_h_per_m")
    inductance = _require_finite_positive_result("inductance_h", per_length * length)

    warnings = (
        _COMMON_WARNING,
        "Approximate wide-sheet go-return loop inductance L ~= mu0*h*l/w for two wide parallel sheets with "
        "w >> h and l >> h, uniform opposite currents and no fringing; order-of-magnitude proxy only.",
        "Ignores skin/proximity effects, edge crowding, finite width/thickness, nearby conductors, magnetic "
        "core/permeability and via/lead geometry; implies no pass/fail, EMC compliance or design-release verdict.",
    )
    inputs = {
        "length_m": length,
        "sheet_spacing_m": spacing,
        "sheet_width_m": width,
    }
    units = {
        "length_m": "m",
        "sheet_spacing_m": "m",
        "sheet_width_m": "m",
        "inductance_h": "H",
        "inductance_per_length_h_per_m": "H/m",
    }
    return WideSheetLoopInductanceResult(
        length_m=length,
        sheet_spacing_m=spacing,
        sheet_width_m=width,
        inductance_h=inductance,
        inductance_per_length_h_per_m=per_length,
        formula=_SHEET_LOOP_FORMULA,
        formula_source=_SHEET_LOOP_SOURCE,
        inputs=inputs,
        units=units,
        warnings=warnings,
    )


_COMMON_MODE_FORMULA = "omega = 2 * pi * f; I_cm = omega * C * V = 2 * pi * f * C * V"
_COMMON_MODE_SOURCE = (
    "Classical capacitor constitutive relation I = C * dV/dt for a sinusoidal amplitude convention "
    "(dV/dt amplitude = omega * V -> I = 2 * pi * f * C * V); textbook result, no project-specific "
    "citation claimed."
)


def common_mode_displacement_current(
    frequency_hz: float,
    voltage_v: float,
    capacitance_f: float,
) -> CommonModeCurrentResult:
    """Ideal capacitive common-mode displacement-current magnitude ``I = 2*pi*f*C*V`` [A].

    Formula (SI, classical capacitor relation; amplitude convention preserved)::

        omega = 2 * pi * f                        [rad/s]
        I_cm = omega * C * V = 2 * pi * f * C * V [A]

    ``frequency_hz`` is the sinusoidal frequency ``f`` [Hz], ``voltage_v`` is the
    voltage amplitude across the capacitance [V] and ``capacitance_f`` is the
    capacitance ``C`` [F].  If ``voltage_v`` is a peak amplitude the result is a
    peak current; if it is an RMS value the result is an RMS current.  All three
    inputs are mandatory explicit values (no defaults).  This is an order-of-
    magnitude displacement-current proxy only: it excludes the winding/stray
    capacitance network, switch-node dv/dt harmonic spectrum, inductance,
    resonance, propagation, grounding/impedance termination, shielding, filters
    and any EMC limit or compliance verdict.

    Raises ``ValueError`` for non-finite, boolean, non-real or non-positive
    inputs, or non-finite results (overflow/underflow).
    """
    frequency = _require_positive("frequency_hz", frequency_hz)
    voltage = _require_positive("voltage_v", voltage_v)
    capacitance = _require_positive("capacitance_f", capacitance_f)

    omega = _require_finite_positive_result(
        "angular_frequency_rad_per_s", 2.0 * math.pi * frequency
    )
    current = _require_finite_positive_result("current_a", omega * capacitance * voltage)

    warnings = (
        _COMMON_WARNING,
        "Ideal capacitive common-mode displacement current I = 2*pi*f*C*V only: excludes winding/stray "
        "capacitance network, switch-node dv/dt harmonics, inductance, resonance, propagation, grounding, "
        "impedance termination, shielding, filters and any EMC limit; order-of-magnitude proxy only.",
        "voltage_v and current_a share the same amplitude convention (peak yields peak, RMS yields RMS); "
        "the result implies no pass/fail, EMC compliance or design-release verdict.",
    )
    inputs = {
        "frequency_hz": frequency,
        "voltage_v": voltage,
        "capacitance_f": capacitance,
    }
    units = {
        "frequency_hz": "Hz",
        "voltage_v": "V",
        "capacitance_f": "F",
        "angular_frequency_rad_per_s": "rad/s",
        "current_a": "A",
    }
    return CommonModeCurrentResult(
        frequency_hz=frequency,
        voltage_v=voltage,
        capacitance_f=capacitance,
        angular_frequency_rad_per_s=omega,
        current_a=current,
        formula=_COMMON_MODE_FORMULA,
        formula_source=_COMMON_MODE_SOURCE,
        inputs=inputs,
        units=units,
        warnings=warnings,
    )
