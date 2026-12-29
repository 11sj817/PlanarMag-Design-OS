"""Traceable L0/L1 transformer loss-budget aggregation (V0.1.6, research-only).

This module combines three explicit calculation pieces into one transparent
operating-point loss / efficiency arithmetic summary:

1. **Copper foil stack (L1)** -- ``foil_layer_sequence_loss`` from
   :mod:`planarmag.solvers.dowell.engine` (Dowell-type 1-D foil layer
   diffusion, sinusoidal steady state, closed magnetic window).  Per-layer
   width, thickness, length and signed RMS current are caller inputs; copper
   resistivity ``rho(T)`` is evaluated with
   :func:`planarmag.analytical.conductor.copper_resistivity`.  The engine's
   per-metre layer loss is multiplied by each layer's own ``length_m``.
2. **Core loss (L0)** -- :func:`planarmag.analytical.core_materials.steinmetz_loss_density`
   (classical sinusoidal Steinmetz) with an *explicit* material, record /
   temperature / flux density / frequency and dataset provenance.  There is
   **no default material**; ``P_core = P_v * V_core`` with a caller-supplied
   ``V_core`` (no core geometry or default volume is inferred).
3. **Lumped DC via barrels / rectangular copper bars (L0)** -- existing
   formulas from :mod:`planarmag.analytical.conductor`: via barrel area,
   single-via DC resistance and parallel-via loss (with an explicit
   ``sharing_factor`` defaulting to 1.0 = ideal equal sharing), plus
   rectangular-bar ``I^2 R`` via ``foil_dc_resistance``.

Total loss is the arithmetic sum of those terms.  Efficiency uses the
caller-specified output power, either directly as ``output_power_w`` or as
``output_voltage_v * output_current_a``:

    P_total = P_foil + P_core + P_via + P_bar                       [W]
    P_in    = P_out + P_total                                       [W]
    eta     = P_out / (P_out + P_total)                             [-]

Strict validation
-----------------
All inputs are SI and validated before any result is returned: non-finite
(NaN/Inf), boolean, wrong-type, non-positive geometry/volume/current, negative
flux density, non-closing foil ampere-turns, invalid counts and malformed
output-power specifications are rejected with ``ValueError`` regardless of any
flag.  Arithmetic overflow/underflow of derived quantities (for example
``I**2`` for extreme via/bar currents, non-finite current densities or a
``sharing_factor`` that drives the peak density out of float range) is also
converted to ``ValueError``; every number in the returned result and in
``as_dict()`` is finite.  The closed-window check for the foil stack uses the
relative tolerance ``1e-9 * sum(|I_layer|/width_m)`` only (no absolute floor),
so tiny single-foil currents cannot bypass ampere-turn closure.  Domain-bound
violations (core-material frequency/flux/temperature
outside the dataset row's declared applicability, and the implementation copper
temperature bound ``[-40, 200] degC`` for the linear ``rho(T)`` fit) are
rejected unless ``allow_extrapolation=True`` is passed explicitly; in that case
``extrapolation=True`` and every reason is recorded in ``warnings``.  Core
warnings, extrapolation reasons, conditions and provenance are passed through
verbatim from ``core_materials``.

Explicitly out of scope (research budget only, NOT a design release)
--------------------------------------------------------------------
This is a single-operating-point arithmetic budget, not a thermal, impedance,
field or reliability model.  It excludes: thermal rise / self-heating /
temperature feedback and cooling; leakage inductance / leakage flux / phase or
reactive power; terminations, connectors, solder, contact and pad/land
resistance; air-gap fringing, core shape factors and edge effects; 3-D current
crowding; non-sinusoidal waveforms, harmonics, DC flux bias and iGSE; AC core
effects beyond classical sinusoidal Steinmetz (no hysteresis decomposition or
core eddy-current separation); and skin/proximity effects for vias and copper
bars.  The Dowell 1-D foil model itself does include 1-D skin and inter-layer
proximity loss inside the foil stack, but no additional/3-D proximity or edge
proximity term is added.  All physical designs remain ``NOT_RELEASED``.
"""

from __future__ import annotations

import copy
import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from planarmag.analytical.conductor import (
    copper_resistivity,
    foil_dc_resistance,
    parallel_via_loss,
    via_barrel_area,
    via_dc_resistance,
)
from planarmag.analytical.core_materials import steinmetz_loss_density
from planarmag.core.constants import (
    COPPER_ALPHA_20_PER_K,
    COPPER_RHO_20_OHM_M,
    MU_0_H_PER_M,
    REFERENCE_TEMP_C,
)
__all__ = [
    "LOSS_BUDGET_SCHEMA_VERSION",
    "LOSS_BUDGET_TOOL_VERSION",
    "LOSS_BUDGET_STATUS",
    "COPPER_TEMPERATURE_BOUNDS_C",
    "FoilLayerSpec",
    "ViaGroupSpec",
    "CopperBarSpec",
    "LossBudgetResult",
    "compute_foil_layer_loss",
    "compute_via_group_loss",
    "compute_copper_bar_loss",
    "compute_loss_budget",
]

LOSS_BUDGET_SCHEMA_VERSION = "1.0"
LOSS_BUDGET_TOOL_VERSION = "0.1.6"
LOSS_BUDGET_STATUS = "RESEARCH_ONLY_NOT_RELEASED"
HARDWARE_STATUS = "NOT_RELEASED"

# Implementation bound for the linear copper rho(T) model used by this budget.
# This is a budget-level engineering bound covering normal industrial /
# magnetic operating temperatures, NOT a material limit and NOT vendor data.
COPPER_TEMPERATURE_BOUNDS_C = (-40.0, 200.0)
_COPPER_TEMPERATURE_BOUND_SOURCE = "implementation_budget_bound_not_material_limit"
_COPPER_TEMPERATURE_BOUND_NOTE = (
    "[-40, 200] degC is an implementation budget bound for the linear "
    "rho(T) = rho20*(1 + alpha20*(T - 20 C)) copper model (not a material limit "
    "or vendor statement); outside it ValueError is raised unless "
    "allow_extrapolation=True is passed explicitly."
)

DISCLAIMER = (
    "Research-only L0/L1 analytical loss budget (V0.1.6). It aggregates explicit "
    "Dowell-type 1-D copper foil loss, classical sinusoidal Steinmetz core loss from "
    "the v013 vendor dataset, and lumped DC via / copper-bar I^2R loss. It excludes "
    "thermal, leakage inductance, terminations/contacts, gap fringing, 3-D proximity/"
    "crowding, non-sinusoidal waveforms and AC core effects beyond classical "
    "sinusoidal Steinmetz; it is not a validated design input and not a design "
    "release. Hardware remains NOT_RELEASED."
)

SCOPE_WARNING = (
    "scope: L0/L1 research-only loss budget (NOT_RELEASED); excludes thermal effects, "
    "leakage inductance, terminations/contacts, gap fringing, non-sinusoidal waveforms, "
    "AC core effects beyond classical sinusoidal Steinmetz, and 3-D proximity/crowding "
    "beyond the 1-D Dowell foil model; not a design release."
)

ASSUMPTIONS: tuple[str, ...] = (
    "All inputs are SI and describe one fixed steady-state operating point.",
    "Copper foil loss uses the layer-resolved Dowell-type 1-D diffusion engine with "
    "sinusoidal current at frequency_hz, copper rho(T) from the linear model "
    "(rho20 and alpha20 from planarmag.core.constants), mu_r=1.0, and a closed "
    "1-D magnetic window sum(I_layer/width_m)=0.",
    "Copper foil layer loss is the engine's total 1-D loss per metre (DC + 1-D "
    "skin + 1-D inter-layer proximity) multiplied by each layer's length_m; it is "
    "not an incremental AC-only term to be added on top of a separate DC loss.",
    "Core loss is classical sinusoidal Steinmetz via core_materials.steinmetz_loss_density "
    "with explicit material, record/temperature/B/f condition and dataset provenance; "
    "P_core = P_v * V_core with caller-supplied V_core (no default core size).",
    "Via barrel loss is lumped DC I^2R with user-supplied sharing_factor (1.0 = ideal "
    "equal sharing); rectangular copper-bar loss is lumped DC I^2R. Both use rho(T) at "
    "the same budget temperature_c.",
    "Efficiency is P_out / (P_out + total_loss) where total_loss contains only the "
    "listed foil, core, via and copper-bar components; no other losses are included.",
)

EXCLUSIONS: tuple[str, ...] = (
    "thermal rise, self-heating, temperature feedback, cooling and thermal resistance",
    "leakage inductance, leakage flux, reactive power, phase and magnetizing current",
    "terminations, connectors, solder joints, contact resistance and pad/land resistance",
    "proximity/skin effects outside the 1-D Dowell foil layer model (3-D, edge, via/pad, "
    "external-field and termination proximity)",
    "air-gap fringing, core shape factors and 3-D edge effects",
    "non-sinusoidal waveforms, harmonics, DC flux bias and iGSE core loss",
    "AC core effects beyond classical sinusoidal Steinmetz (hysteresis decomposition, "
    "relaxation, core eddy-current separation, temperature interpolation)",
    "3-D current crowding, insulation, safety, manufacturing tolerance and design release",
)

LIMITATIONS: tuple[str, ...] = (
    "Research-only L0/L1 arithmetic loss budget; not a validated design input, not an "
    "accuracy claim and not a hardware design release (hardware remains NOT_RELEASED).",
    "No thermal model: temperature_c is a fixed uniform input for copper and core; no "
    "self-heating, cooling, hot-spot or temperature-dependent feedback is solved.",
    "No leakage inductance or leakage-field loss, no impedance/phase, no reactive power "
    "and no magnetizing-current waveform: all losses are resistive real-power terms.",
    "No terminations, contacts, solder, connector or pad/land losses; via and copper-bar "
    "terms are lumped DC I^2R only, excluding skin/proximity effects, pad copper and "
    "layout current crowding beyond the scalar sharing_factor.",
    "Dowell-type 1-D foil model: infinite-width foil, sinusoidal steady state at "
    "frequency_hz, uniform copper, tangential field and a closed 1-D magnetic window; "
    "it includes 1-D skin and inter-layer proximity inside the stack but excludes layer "
    "ends, vias, fringing, 3-D crowding, harmonics and core interaction.",
    "Core loss is classical sinusoidal Steinmetz only: no non-sinusoidal/iGSE waveform, "
    "no DC bias, no minor-loop/hysteresis separation and no core eddy-current "
    "decomposition; v013 coefficients are vendor-reported typical values for small "
    "toroid/test cores without a core shape factor and are not validated design inputs.",
    "Copper resistivity uses the conventional linear fit rho(T) = rho20*(1 + alpha20*(T-20)) "
    "with rho20=1.724e-08 ohm*m and alpha20=3.93e-03 1/K; the [-40, 200] degC bound is an "
    "implementation budget bound, not a material limit.",
    "V_core, foil lengths, via/bar geometry, output power and sharing_factor are caller "
    "assumptions: this module neither extracts them from geometry nor defaults them.",
    "No comparison against experiment or FEM/3-D solver is performed here; results are "
    "transparent arithmetic on the stated model inputs.",
)

UNITS: dict[str, str] = {
    "frequency_hz": "Hz",
    "temperature_c": "degC",
    "length_m": "m",
    "width_m": "m",
    "thickness_m": "m",
    "barrel_length_m": "m",
    "finished_diameter_m": "m",
    "plating_thickness_m": "m",
    "volume_m3": "m^3",
    "b_pk_t": "T (peak, sinusoidal)",
    "current_rms_a": "A RMS (signed direction for foil layers; positive magnitude elsewhere)",
    "total_current_rms_a": "A RMS",
    "current_per_bar_rms_a": "A RMS",
    "output_voltage_v": "V RMS",
    "output_current_a": "A RMS",
    "rho_ohm_m": "ohm*m",
    "pv_w_m3": "W/m^3",
    "power_w": "W",
    "resistance_ohm": "ohm",
    "barrel_area_m2": "m^2",
    "current_density_a_per_m2": "A/m^2",
    "efficiency": "dimensionless (0..1)",
    "efficiency_percent": "%",
    "loss_shares_of_total": "dimensionless fraction of total_loss_w",
    "formula_core": "P_core[W] = P_v[W/m^3] * V_core[m^3]",
    "formula_foil": "P_layer[W] = p_total_w_per_m[W/m] * length_m[m] from Dowell-type 1-D layer diffusion at rho(T)",
    "formula_via": "A = pi*t*(d+t); R_via = rho(T)*L/A; P_via_group = S * R_via * I_total^2 / N",
    "formula_bar": "R_bar = rho(T)*L/(w*t); P_bar_group = N_bar * I_bar^2 * R_bar",
    "formula_efficiency": "eta = P_out / (P_out + P_total_loss)",
}

_RHO_MODEL_TEXT = (
    "planarmag.analytical.conductor.copper_resistivity: "
    "rho(T) = rho20 * (1 + alpha20 * (T - 20 C)) with rho20=1.724e-08 ohm*m, "
    "alpha20=3.93e-03 1/K, T_ref=20 C (conventional annealed copper constants)"
)

_SOURCE_TIER_NOTES: dict[str, str] = {
    "copper_foil": (
        "L1: Dowell-type 1-D foil layer diffusion (planarmag.solvers.dowell.engine."
        "foil_layer_sequence_loss), sinusoidal steady state, closed 1-D magnetic window."
    ),
    "core": (
        "L0: classical sinusoidal Steinmetz formula (core_loss.volumetric_loss_steinmetz) "
        "evaluated through core_materials.steinmetz_loss_density on an explicit v013 "
        "vendor-reported dataset row; reference estimate, not a validated design input."
    ),
    "via": (
        "L0: lumped DC I^2R via-barrel formula (analytical.conductor.via_barrel_area, "
        "via_dc_resistance, parallel_via_loss)."
    ),
    "copper_bar": (
        "L0: lumped DC I^2R rectangular copper bar formula "
        "(analytical.conductor.foil_dc_resistance)."
    ),
    "aggregate": (
        "Mixed L0/L1 research-only arithmetic sum; no solver calibration and no thermal, "
        "leakage, termination or gap-fringing terms; hardware NOT_RELEASED."
    ),
}

_SOURCE_TIERS: dict[str, str] = {
    "copper_foil": "L1",
    "core": "L0",
    "via": "L0",
    "copper_bar": "L0",
    "aggregate": "L0+L1_research_budget_not_design_release",
}


# ---------------------------------------------------------------------------
# Input specifications
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FoilLayerSpec:
    """One copper foil layer in the stack (SI, signed RMS current).

    ``current_rms_a`` is a signed real RMS value relative to a common reference
    polarity (positive = one direction, negative = return); its magnitude must
    be > 0.  The signed sum ``sum(I / width_m)`` must close the 1-D magnetic
    window (enforced with the Dowell engine tolerance).
    """

    layer_id: str
    width_m: float
    thickness_m: float
    length_m: float
    current_rms_a: float


@dataclass(frozen=True)
class ViaGroupSpec:
    """A group of N parallel plated via barrels carrying a total RMS current.

    ``sharing_factor = N * sum(I_k^2) / I_total^2 >= 1`` (1.0 = ideal equal
    sharing, >1 = user-supplied non-uniform sharing penalty).  DC only.

    The default ``sharing_factor=1.0`` is retained for API/result compatibility
    and is an explicit ideal-equal-sharing assumption: it is recorded in the
    result's ``limitations`` and provenance note, but deliberately emits no
    warning (only values > 1.0 add a warning).  Pass a layout-derived value
    > 1.0 when current sharing is not known to be equal.
    """

    group_id: str
    n_vias: int
    finished_diameter_m: float
    plating_thickness_m: float
    barrel_length_m: float
    total_current_rms_a: float
    sharing_factor: float = 1.0


@dataclass(frozen=True)
class CopperBarSpec:
    """A group of N identical rectangular copper bars, each carrying I_bar RMS.

    Lumped DC I^2R only (``R_bar = rho(T) * length / (width * thickness)``);
    not a termination, contact or connector model.
    """

    bar_id: str
    n_bars: int
    width_m: float
    thickness_m: float
    length_m: float
    current_per_bar_rms_a: float


# ---------------------------------------------------------------------------
# Strict validation helpers
# ---------------------------------------------------------------------------


def _is_real_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _require_bool(name: str, value: Any) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a bool (True/False), got {value!r}")
    return value


def _require_real(name: str, value: Any) -> float:
    if not _is_real_number(value):
        raise ValueError(f"{name} must be a finite real number, got {value!r}")
    try:
        number = float(value)
    except OverflowError as exc:
        raise ValueError(f"{name} must be a finite real number, got {value!r}") from exc
    if not math.isfinite(number):
        raise ValueError(f"{name} must be a finite real number, got {value!r}")
    return number


def _require_positive(name: str, value: Any) -> float:
    number = _require_real(name, value)
    if not number > 0.0:
        raise ValueError(f"{name} must be a positive finite number, got {value!r}")
    return number


def _require_nonnegative(name: str, value: Any) -> float:
    number = _require_real(name, value)
    if number < 0.0:
        raise ValueError(f"{name} must be a finite number >= 0, got {value!r}")
    return number


def _require_int_ge(name: str, value: Any, minimum: int = 1) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ValueError(f"{name} must be an integer >= {minimum}, got {value!r}")
    return int(value)


def _require_nonempty_str(name: str, value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string, got {value!r}")
    return value.strip()


def _optional_nonempty_str(name: str, value: Any) -> str | None:
    if value is None:
        return None
    return _require_nonempty_str(name, value)


def _assert_all_finite(value: Any, path: str = "result") -> None:
    """Recursively reject non-finite floats so results stay strict JSON-safe."""
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"{path} contains a non-finite number: {value!r}")
        return
    if isinstance(value, int):
        return
    if isinstance(value, dict):
        for key, item in value.items():
            _assert_all_finite(item, f"{path}.{key}")
        return
    if isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _assert_all_finite(item, f"{path}[{index}]")
        return


def _foil_window_metrics(layers: list[dict[str, Any]]) -> tuple[float, float, float]:
    """Return (net_k, scale, tolerance) for the closed 1-D foil window.

    The tolerance is purely relative to the sheet-current magnitude scale
    ``sum(|I_layer| / width_m)``; there is no absolute floor in A/m, so a tiny
    single foil cannot slip through the closure check.
    """
    k_values: list[float] = []
    for layer in layers:
        try:
            k = layer["current_rms_a"] / layer["width_m"]
        except (OverflowError, ZeroDivisionError) as exc:
            raise ValueError(
                f"foil layer {layer['layer_id']!r}: sheet current I/width is invalid: {exc}"
            ) from exc
        if not (math.isfinite(k) and k != 0.0):
            raise ValueError(
                f"foil layer {layer['layer_id']!r}: sheet current I/width is non-finite or "
                f"underflowed to zero for I={layer['current_rms_a']!r} A and "
                f"width={layer['width_m']!r} m"
            )
        k_values.append(k)
    try:
        net_k = math.fsum(k_values)
        scale = math.fsum(abs(k) for k in k_values)
    except (OverflowError, ValueError) as exc:
        raise ValueError(f"foil sheet-current sum is not representable: {exc}") from exc
    if not (math.isfinite(net_k) and math.isfinite(scale) and scale > 0.0):
        raise ValueError(
            "foil sheet-current sum is non-finite or degenerate: "
            f"net_k={net_k!r} A/m, scale={scale!r} A/m"
        )
    return net_k, scale, 1e-9 * scale


def _validate_temperature(
    temperature_c: Any, allow_extrapolation: bool
) -> tuple[float, list[str], bool]:
    """Validate temperature, enforcing the copper implementation bound."""
    temperature = _require_real("temperature_c", temperature_c)
    if temperature <= -273.15:
        raise ValueError(
            f"temperature_c must be above absolute zero (-273.15 degC), got {temperature_c!r}"
        )
    low, high = COPPER_TEMPERATURE_BOUNDS_C
    if low <= temperature <= high:
        return temperature, [], False
    message = (
        f"temperature_c={temperature!r} is outside the implementation copper temperature "
        f"bound [{low!r}, {high!r}] degC applied to the linear rho(T) model "
        f"({_COPPER_TEMPERATURE_BOUND_SOURCE}; not a material limit)"
    )
    if not allow_extrapolation:
        raise ValueError(
            message + "; pass allow_extrapolation=True to use this temperature explicitly outside the bound"
        )
    return (
        temperature,
        [f"extrapolation: {message}; allowed explicitly by allow_extrapolation=True"],
        True,
    )


def _normalize_foil_layers(foil_layers: Any) -> list[dict[str, Any]]:
    if isinstance(foil_layers, (str, bytes, bytearray)):
        raise ValueError("foil_layers must be a non-empty sequence of FoilLayerSpec")
    try:
        raw = list(foil_layers)
    except TypeError as exc:
        raise ValueError("foil_layers must be a non-empty sequence of FoilLayerSpec") from exc
    if not raw:
        raise ValueError("foil_layers must contain at least one FoilLayerSpec")
    seen: set[str] = set()
    layers: list[dict[str, Any]] = []
    for index, spec in enumerate(raw):
        if not isinstance(spec, FoilLayerSpec):
            raise ValueError(
                f"foil_layers[{index}] must be a FoilLayerSpec, got {type(spec).__name__}"
            )
        loc = f"foil_layers[{index}]"
        layer_id = _require_nonempty_str(f"{loc}.layer_id", spec.layer_id)
        if layer_id in seen:
            raise ValueError(f"duplicate foil layer_id {layer_id!r}")
        seen.add(layer_id)
        width = _require_positive(f"{loc}.width_m", spec.width_m)
        thickness = _require_positive(f"{loc}.thickness_m", spec.thickness_m)
        length = _require_positive(f"{loc}.length_m", spec.length_m)
        current = _require_real(f"{loc}.current_rms_a", spec.current_rms_a)
        if current == 0.0:
            raise ValueError(
                f"{loc}.current_rms_a must be non-zero (signed RMS current), got {spec.current_rms_a!r}"
            )
        try:
            squared = current * current
        except OverflowError as exc:
            raise ValueError(
                f"{loc}.current_rms_a={spec.current_rms_a!r} squared magnitude overflows float range"
            ) from exc
        if not (math.isfinite(squared) and squared > 0.0):
            raise ValueError(
                f"{loc}.current_rms_a={spec.current_rms_a!r} squared magnitude is not a positive "
                "finite float (overflow or underflow)"
            )
        layers.append(
            {
                "layer_id": layer_id,
                "width_m": width,
                "thickness_m": thickness,
                "length_m": length,
                "current_rms_a": current,
            }
        )

    net_k, _scale, tolerance = _foil_window_metrics(layers)
    if abs(net_k) > tolerance:
        raise ValueError(
            "foil layer currents do not close the 1-D magnetic window: "
            f"sum(I_layer / width_m) = {net_k!r} A/m exceeds tolerance {tolerance!r} A/m; "
            "signed layer currents must satisfy sum(I_layer/width_m)=0 (e.g. forward and return layers)"
        )
    return layers


def _normalize_via_group(spec: Any, loc: str) -> dict[str, Any]:
    if not isinstance(spec, ViaGroupSpec):
        raise ValueError(f"{loc} must be a ViaGroupSpec, got {type(spec).__name__}")
    group_id = _require_nonempty_str(f"{loc}.group_id", spec.group_id)
    n_vias = _require_int_ge(f"{loc}.n_vias", spec.n_vias, 1)
    diameter = _require_positive(f"{loc}.finished_diameter_m", spec.finished_diameter_m)
    plating = _require_positive(f"{loc}.plating_thickness_m", spec.plating_thickness_m)
    length = _require_positive(f"{loc}.barrel_length_m", spec.barrel_length_m)
    current = _require_positive(f"{loc}.total_current_rms_a", spec.total_current_rms_a)
    sharing = _require_real(f"{loc}.sharing_factor", spec.sharing_factor)
    if sharing < 1.0:
        raise ValueError(f"{loc}.sharing_factor must be finite and >= 1.0, got {spec.sharing_factor!r}")
    return {
        "group_id": group_id,
        "n_vias": n_vias,
        "finished_diameter_m": diameter,
        "plating_thickness_m": plating,
        "barrel_length_m": length,
        "total_current_rms_a": current,
        "sharing_factor": sharing,
    }


def _normalize_via_groups(via_groups: Any) -> list[dict[str, Any]]:
    if isinstance(via_groups, (str, bytes, bytearray)):
        raise ValueError("via_groups must be a sequence of ViaGroupSpec")
    try:
        raw = list(via_groups)
    except TypeError as exc:
        raise ValueError("via_groups must be a sequence of ViaGroupSpec") from exc
    seen: set[str] = set()
    groups: list[dict[str, Any]] = []
    for index, spec in enumerate(raw):
        normalized = _normalize_via_group(spec, f"via_groups[{index}]")
        gid = normalized["group_id"]
        if gid in seen:
            raise ValueError(f"duplicate via group_id {gid!r}")
        seen.add(gid)
        groups.append(normalized)
    return groups


def _normalize_copper_bar(spec: Any, loc: str) -> dict[str, Any]:
    if not isinstance(spec, CopperBarSpec):
        raise ValueError(f"{loc} must be a CopperBarSpec, got {type(spec).__name__}")
    bar_id = _require_nonempty_str(f"{loc}.bar_id", spec.bar_id)
    n_bars = _require_int_ge(f"{loc}.n_bars", spec.n_bars, 1)
    width = _require_positive(f"{loc}.width_m", spec.width_m)
    thickness = _require_positive(f"{loc}.thickness_m", spec.thickness_m)
    length = _require_positive(f"{loc}.length_m", spec.length_m)
    current = _require_positive(f"{loc}.current_per_bar_rms_a", spec.current_per_bar_rms_a)
    return {
        "bar_id": bar_id,
        "n_bars": n_bars,
        "width_m": width,
        "thickness_m": thickness,
        "length_m": length,
        "current_per_bar_rms_a": current,
    }


def _normalize_copper_bars(copper_bars: Any) -> list[dict[str, Any]]:
    if isinstance(copper_bars, (str, bytes, bytearray)):
        raise ValueError("copper_bars must be a sequence of CopperBarSpec")
    try:
        raw = list(copper_bars)
    except TypeError as exc:
        raise ValueError("copper_bars must be a sequence of CopperBarSpec") from exc
    seen: set[str] = set()
    bars: list[dict[str, Any]] = []
    for index, spec in enumerate(raw):
        normalized = _normalize_copper_bar(spec, f"copper_bars[{index}]")
        bid = normalized["bar_id"]
        if bid in seen:
            raise ValueError(f"duplicate copper bar_id {bid!r}")
        seen.add(bid)
        bars.append(normalized)
    return bars


def _normalize_output_spec(
    output_power_w: Any, output_voltage_v: Any, output_current_a: Any
) -> tuple[dict[str, Any], float]:
    has_power = output_power_w is not None
    has_v = output_voltage_v is not None
    has_i = output_current_a is not None
    if has_power and (has_v or has_i):
        raise ValueError(
            "provide either output_power_w or both output_voltage_v and output_current_a, not both"
        )
    if has_power:
        p_out = _require_positive("output_power_w", output_power_w)
        return (
            {"mode": "output_power_w", "output_power_w": p_out},
            p_out,
        )
    if not has_v and not has_i:
        raise ValueError(
            "output power is required: provide output_power_w or both output_voltage_v and output_current_a"
        )
    if has_v != has_i:
        raise ValueError(
            "output_voltage_v and output_current_a must be provided together (or provide output_power_w)"
        )
    voltage = _require_positive("output_voltage_v", output_voltage_v)
    current = _require_positive("output_current_a", output_current_a)
    p_out = voltage * current
    if not (math.isfinite(p_out) and p_out > 0.0):
        raise ValueError(
            f"output_voltage_v*output_current_a is not a positive finite power, got {p_out!r}"
        )
    return (
        {
            "mode": "voltage_times_current",
            "output_voltage_v": voltage,
            "output_current_a": current,
            "output_power_w_derived": p_out,
        },
        p_out,
    )


def _dedupe_preserve_order(items: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


# ---------------------------------------------------------------------------
# Component evaluators (shared by standalone helpers and the aggregator)
# ---------------------------------------------------------------------------


def _foil_loss_impl(
    layers: list[dict[str, Any]],
    frequency_hz: float,
    temperature_c: float,
    rho_ohm_m: float,
    base_warnings: list[str],
    temperature_extrapolated: bool,
) -> dict[str, Any]:
    # Lazy import avoids a circular import at package import time:
    # analytical.__init__ -> loss_budget -> dowell.engine -> analytical.conductor
    # (analytical.__init__ may still be initializing when dowell.engine imports it).
    from planarmag.solvers.dowell.engine import FoilLayer, foil_layer_sequence_loss

    engine_layers = [
        FoilLayer(
            layer_id=layer["layer_id"],
            thickness_m=layer["thickness_m"],
            width_m=layer["width_m"],
            current_rms_a=layer["current_rms_a"],
        )
        for layer in layers
    ]
    try:
        engine_result = foil_layer_sequence_loss(
            engine_layers, frequency_hz, rho_ohm_m=rho_ohm_m, mu_r=1.0
        )
    except ValueError:
        raise
    except (OverflowError, ZeroDivisionError, FloatingPointError) as exc:
        raise ValueError(
            "foil layer 1-D loss evaluation failed for extreme inputs "
            f"(overflow/underflow/degenerate arithmetic): {exc}"
        ) from exc
    rows: list[dict[str, Any]] = []
    for layer, engine_row in zip(layers, engine_result["layers"]):
        length = layer["length_m"]
        raw_fields = (
            "h_bottom_a_per_m",
            "h_top_a_per_m",
            "p_dc_w_per_m",
            "p_ac_w_per_m",
        )
        for field_name in raw_fields:
            raw_value = engine_row[field_name]
            if not (
                isinstance(raw_value, (int, float))
                and not isinstance(raw_value, bool)
                and math.isfinite(float(raw_value))
            ):
                raise ValueError(
                    f"foil layer {layer['layer_id']!r}: engine returned non-finite "
                    f"{field_name}={raw_value!r}"
                )
        p_dc_w = engine_row["p_dc_w_per_m"] * length
        p_total_w = engine_row["p_ac_w_per_m"] * length
        if not (
            math.isfinite(p_dc_w)
            and math.isfinite(p_total_w)
            and p_dc_w > 0.0
            and p_total_w > 0.0
        ):
            raise ValueError(
                f"foil layer {layer['layer_id']!r}: non-finite or non-positive 1-D loss "
                f"(p_dc_w={p_dc_w!r}, p_total_w={p_total_w!r})"
            )
        f_r = p_total_w / p_dc_w
        if not (math.isfinite(f_r) and f_r > 0.0):
            raise ValueError(
                f"foil layer {layer['layer_id']!r}: non-finite or non-positive f_r={f_r!r}"
            )
        rows.append(
            {
                "layer_id": layer["layer_id"],
                "thickness_m": layer["thickness_m"],
                "width_m": layer["width_m"],
                "length_m": length,
                "current_rms_a": layer["current_rms_a"],
                "h_bottom_a_per_m": engine_row["h_bottom_a_per_m"],
                "h_top_a_per_m": engine_row["h_top_a_per_m"],
                "p_dc_w_per_m": engine_row["p_dc_w_per_m"],
                "p_total_w_per_m": engine_row["p_ac_w_per_m"],
                "p_dc_w": p_dc_w,
                "p_total_w": p_total_w,
                "f_r": f_r,
            }
        )
    try:
        p_dc = math.fsum(row["p_dc_w"] for row in rows)
        p_total = math.fsum(row["p_total_w"] for row in rows)
    except OverflowError as exc:
        raise ValueError(f"foil layer loss sum overflows float range: {exc}") from exc
    if not (
        math.isfinite(p_dc)
        and math.isfinite(p_total)
        and p_dc > 0.0
        and p_total > 0.0
    ):
        raise ValueError(
            f"foil loss sum is non-finite or non-positive (p_dc_w={p_dc!r}, p_total_w={p_total!r})"
        )
    p_excess = p_total - p_dc
    if p_excess < 0.0 and abs(p_excess) <= 1e-12 * max(1.0, p_total):
        p_excess = 0.0  # floating-point roundoff only
    if p_excess < 0.0:
        raise ValueError(
            "1-D foil solver returned total loss below DC loss "
            f"(p_total_w={p_total!r}, p_dc_w={p_dc!r}); refusing to report a non-physical result"
        )
    f_r_total = p_total / p_dc
    if not (math.isfinite(f_r_total) and f_r_total > 0.0):
        raise ValueError(f"foil f_r_total is non-finite or non-positive: {f_r_total!r}")

    _net_k, _scale, window_tolerance = _foil_window_metrics(layers)
    provenance = {
        "module": "planarmag.solvers.dowell.engine",
        "function": "foil_layer_sequence_loss",
        "engine_model": engine_result["model"],
        "engine_limitations": engine_result["limitations"],
        "closed_window_tolerance_a_per_m": window_tolerance,
        "mu_r": 1.0,
        "rho_ohm_m": rho_ohm_m,
        "temperature_c": temperature_c,
        "rho_model": _RHO_MODEL_TEXT,
    }
    return {
        "layer_count": len(rows),
        "frequency_hz": frequency_hz,
        "temperature_c": temperature_c,
        "rho_ohm_m": rho_ohm_m,
        "rho_model": _RHO_MODEL_TEXT,
        "mu_r": 1.0,
        "p_dc_w": p_dc,
        "p_loss_w": p_total,
        "p_ac_excess_w": p_excess,
        "f_r_total": f_r_total,
        "layers": rows,
        "source_tier": _SOURCE_TIERS["copper_foil"],
        "model": engine_result["model"],
        "limitations": (
            "1-D Dowell-type foil diffusion: infinite-width foil, sinusoidal steady state at "
            "frequency_hz, uniform copper, tangential field, closed 1-D magnetic window. "
            "p_total_w_per_m (engine p_ac_w_per_m) is total 1-D copper loss including DC, "
            "1-D skin and 1-D inter-layer proximity; it is not an incremental AC-only loss. "
            "Excludes layer ends, vias/terminations, fringing, 3-D crowding, harmonics, "
            "temperature gradients and core interaction."
        ),
        "warnings": list(base_warnings),
        "extrapolation": bool(temperature_extrapolated),
        "provenance": provenance,
    }


def _via_loss_impl(
    group: dict[str, Any],
    temperature_c: float,
    rho_ohm_m: float,
    base_warnings: list[str],
    temperature_extrapolated: bool,
) -> dict[str, Any]:
    gid = group["group_id"]
    try:
        area = via_barrel_area(group["finished_diameter_m"], group["plating_thickness_m"])
        single_r = via_dc_resistance(
            group["finished_diameter_m"],
            group["plating_thickness_m"],
            group["barrel_length_m"],
            rho_ohm_m=rho_ohm_m,
        )
    except ValueError:
        raise
    except (OverflowError, ZeroDivisionError, FloatingPointError) as exc:
        raise ValueError(
            f"via_group {gid!r}: via geometry/resistance arithmetic failed for extreme inputs: {exc}"
        ) from exc
    if not (math.isfinite(area) and area > 0.0):
        raise ValueError(
            f"via_group {gid!r}: non-finite or non-positive barrel_area_m2={area!r}"
        )
    if not (math.isfinite(single_r) and single_r > 0.0):
        raise ValueError(
            f"via_group {gid!r}: non-finite or non-positive single_via_resistance_ohm={single_r!r}"
        )
    try:
        loss_w = parallel_via_loss(
            group["total_current_rms_a"],
            group["n_vias"],
            single_r,
            sharing_factor=group["sharing_factor"],
        )
    except ValueError:
        raise
    except (OverflowError, ZeroDivisionError, FloatingPointError) as exc:
        raise ValueError(
            f"via_group {gid!r}: via loss arithmetic failed for extreme inputs: {exc}"
        ) from exc
    if not (math.isfinite(loss_w) and loss_w > 0.0):
        raise ValueError(
            f"via_group {gid!r}: non-finite or non-positive loss_w={loss_w!r}"
        )
    try:
        current_per_via = group["total_current_rms_a"] / group["n_vias"]
        mean_j = current_per_via / area
        peak_j = group["sharing_factor"] * current_per_via / area
        loss_per_via = loss_w / group["n_vias"]
    except (OverflowError, ZeroDivisionError, FloatingPointError) as exc:
        raise ValueError(
            f"via_group {gid!r}: derived via current/density arithmetic failed for extreme inputs: {exc}"
        ) from exc
    for field_name, value in (
        ("loss_per_via_w", loss_per_via),
        ("current_per_via_average_a", current_per_via),
        ("average_current_density_a_per_m2", mean_j),
        ("sharing_adjusted_peak_current_density_a_per_m2", peak_j),
    ):
        if not (math.isfinite(value) and value > 0.0):
            raise ValueError(
                f"via_group {gid!r}: derived field {field_name} is non-finite or non-positive: {value!r}"
            )
    warnings = list(base_warnings)
    if group["sharing_factor"] > 1.0:
        warnings.append(
            f"via_group {group['group_id']!r}: sharing_factor={group['sharing_factor']!r} > 1.0 "
            "is a user-supplied scalar non-uniform current-sharing penalty, not derived from a "
            "layout solve; peak density is approximated as sharing_factor * mean."
        )
    return {
        "group_id": group["group_id"],
        "n_vias": group["n_vias"],
        "finished_diameter_m": group["finished_diameter_m"],
        "plating_thickness_m": group["plating_thickness_m"],
        "barrel_length_m": group["barrel_length_m"],
        "total_current_rms_a": group["total_current_rms_a"],
        "sharing_factor": group["sharing_factor"],
        "temperature_c": temperature_c,
        "rho_ohm_m": rho_ohm_m,
        "barrel_area_m2": area,
        "single_via_resistance_ohm": single_r,
        "loss_w": loss_w,
        "loss_per_via_w": loss_per_via,
        "current_per_via_average_a": current_per_via,
        "average_current_density_a_per_m2": mean_j,
        "sharing_adjusted_peak_current_density_a_per_m2": peak_j,
        "source_tier": _SOURCE_TIERS["via"],
        "model": (
            "lumped DC via barrel: A = pi*t*(d+t); R_single = rho(T)*L/A; "
            "P_group = sharing_factor * R_single * I_total^2 / N"
        ),
        "limitations": (
            "DC only; excludes pad/land/contact/solder resistance, skin and proximity effects, "
            "layout current crowding beyond the scalar sharing_factor, and thermal feedback. "
            "sharing_factor=1.0 is an ideal equal-sharing assumption."
        ),
        "warnings": warnings,
        "extrapolation": bool(temperature_extrapolated),
        "provenance": {
            "module": "planarmag.analytical.conductor",
            "functions": ["via_barrel_area", "via_dc_resistance", "parallel_via_loss"],
            "rho_model": _RHO_MODEL_TEXT,
            "sharing_factor_note": (
                "sharing_factor = N * sum(I_k^2) / I_total^2 >= 1; 1.0 = ideal equal sharing"
            ),
        },
    }


def _bar_loss_impl(
    bar: dict[str, Any],
    temperature_c: float,
    rho_ohm_m: float,
    base_warnings: list[str],
    temperature_extrapolated: bool,
) -> dict[str, Any]:
    bid = bar["bar_id"]
    try:
        single_r = foil_dc_resistance(
            bar["length_m"], bar["width_m"], bar["thickness_m"], rho_ohm_m=rho_ohm_m
        )
    except ValueError:
        raise
    except (OverflowError, ZeroDivisionError, FloatingPointError) as exc:
        raise ValueError(
            f"copper_bar {bid!r}: bar resistance arithmetic failed for extreme inputs: {exc}"
        ) from exc
    if not (math.isfinite(single_r) and single_r > 0.0):
        raise ValueError(
            f"copper_bar {bid!r}: non-finite or non-positive single_bar_resistance_ohm={single_r!r}"
        )
    try:
        loss_per_bar = bar["current_per_bar_rms_a"] ** 2 * single_r
        loss_w = bar["n_bars"] * loss_per_bar
        total_current = bar["n_bars"] * bar["current_per_bar_rms_a"]
        current_density = bar["current_per_bar_rms_a"] / (
            bar["width_m"] * bar["thickness_m"]
        )
    except ValueError:
        raise
    except (OverflowError, ZeroDivisionError, FloatingPointError) as exc:
        raise ValueError(
            f"copper_bar {bid!r}: bar loss/current-density arithmetic failed for extreme inputs: {exc}"
        ) from exc
    if not (math.isfinite(loss_per_bar) and loss_per_bar > 0.0):
        raise ValueError(
            f"copper_bar {bid!r}: non-finite or non-positive loss_per_bar_w={loss_per_bar!r}"
        )
    if not (math.isfinite(loss_w) and loss_w > 0.0):
        raise ValueError(
            f"copper_bar {bid!r}: non-finite or non-positive loss_w={loss_w!r}"
        )
    if not (math.isfinite(total_current) and total_current > 0.0):
        raise ValueError(
            f"copper_bar {bid!r}: non-finite or non-positive total_current_rms_a={total_current!r}"
        )
    if not (math.isfinite(current_density) and current_density > 0.0):
        raise ValueError(
            f"copper_bar {bid!r}: non-finite or non-positive current_density_a_per_m2={current_density!r}"
        )
    return {
        "bar_id": bar["bar_id"],
        "n_bars": bar["n_bars"],
        "width_m": bar["width_m"],
        "thickness_m": bar["thickness_m"],
        "length_m": bar["length_m"],
        "current_per_bar_rms_a": bar["current_per_bar_rms_a"],
        "total_current_rms_a": total_current,
        "temperature_c": temperature_c,
        "rho_ohm_m": rho_ohm_m,
        "single_bar_resistance_ohm": single_r,
        "loss_per_bar_w": loss_per_bar,
        "loss_w": loss_w,
        "current_density_a_per_m2": current_density,
        "source_tier": _SOURCE_TIERS["copper_bar"],
        "model": (
            "lumped DC rectangular copper bar: R_bar = rho(T)*L/(w*t); "
            "P_group = N_bars * I_bar^2 * R_bar"
        ),
        "limitations": (
            "DC only; excludes skin and proximity effects, contacts, terminations, joints, "
            "pad copper and thermal feedback. This is a user-defined bar segment, not a "
            "complete termination or busbar system model."
        ),
        "warnings": list(base_warnings),
        "extrapolation": bool(temperature_extrapolated),
        "provenance": {
            "module": "planarmag.analytical.conductor",
            "functions": ["foil_dc_resistance"],
            "rho_model": _RHO_MODEL_TEXT,
        },
    }


# ---------------------------------------------------------------------------
# Public component helpers
# ---------------------------------------------------------------------------


def compute_foil_layer_loss(
    foil_layers: Sequence[FoilLayerSpec],
    frequency_hz: float,
    temperature_c: float,
    *,
    allow_extrapolation: bool = False,
) -> dict[str, Any]:
    """Evaluate the Dowell-type 1-D layer-resolved copper foil loss (L1).

    Parameters are SI: layer ``width_m``, ``thickness_m``, ``length_m`` and
    signed ``current_rms_a``; ``frequency_hz``; ``temperature_c`` -> ``rho(T)``.
    ``allow_extrapolation=True`` permits ``temperature_c`` outside the
    implementation copper bound ``[-40, 200] degC`` with an explicit warning;
    structural invalid inputs are always rejected.
    """
    allow = _require_bool("allow_extrapolation", allow_extrapolation)
    frequency = _require_positive("frequency_hz", frequency_hz)
    layers = _normalize_foil_layers(foil_layers)
    temperature, warnings, temp_extrap = _validate_temperature(temperature_c, allow)
    rho = copper_resistivity(temperature)
    return _foil_loss_impl(layers, frequency, temperature, rho, warnings, temp_extrap)


def compute_via_group_loss(
    via_group: ViaGroupSpec,
    temperature_c: float,
    *,
    allow_extrapolation: bool = False,
) -> dict[str, Any]:
    """Evaluate lumped DC via-barrel loss for one explicit via group (L0)."""
    allow = _require_bool("allow_extrapolation", allow_extrapolation)
    group = _normalize_via_group(via_group, "via_group")
    temperature, warnings, temp_extrap = _validate_temperature(temperature_c, allow)
    rho = copper_resistivity(temperature)
    return _via_loss_impl(group, temperature, rho, warnings, temp_extrap)


def compute_copper_bar_loss(
    copper_bar: CopperBarSpec,
    temperature_c: float,
    *,
    allow_extrapolation: bool = False,
) -> dict[str, Any]:
    """Evaluate lumped DC rectangular copper-bar loss for one explicit bar group (L0)."""
    allow = _require_bool("allow_extrapolation", allow_extrapolation)
    bar = _normalize_copper_bar(copper_bar, "copper_bar")
    temperature, warnings, temp_extrap = _validate_temperature(temperature_c, allow)
    rho = copper_resistivity(temperature)
    return _bar_loss_impl(bar, temperature, rho, warnings, temp_extrap)


# ---------------------------------------------------------------------------
# Result container
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class LossBudgetResult:
    """Frozen loss-budget result; use :meth:`as_dict` for a JSON-safe payload."""

    schema_version: str
    tool: str
    tool_version: str
    status: str
    disclaimer: str
    extrapolation: bool
    warnings: tuple[str, ...]
    inputs: dict[str, Any]
    summary: dict[str, Any]
    copper_foil: dict[str, Any]
    core: dict[str, Any]
    via_groups: tuple[dict[str, Any], ...]
    copper_bars: tuple[dict[str, Any], ...]
    source_tiers: dict[str, str]
    source_tier_notes: dict[str, str]
    provenance: dict[str, Any]
    assumptions: tuple[str, ...]
    exclusions: tuple[str, ...]
    limitations: tuple[str, ...]

    # Convenience accessors -------------------------------------------------
    @property
    def frequency_hz(self) -> float:
        return self.inputs["frequency_hz"]

    @property
    def temperature_c(self) -> float:
        return self.inputs["temperature_c"]

    @property
    def copper_foil_loss_w(self) -> float:
        return self.summary["copper_foil_loss_w"]

    @property
    def core_loss_w(self) -> float:
        return self.summary["core_loss_w"]

    @property
    def via_loss_w(self) -> float:
        return self.summary["via_loss_w"]

    @property
    def copper_bar_loss_w(self) -> float:
        return self.summary["copper_bar_loss_w"]

    @property
    def total_loss_w(self) -> float:
        return self.summary["total_loss_w"]

    @property
    def output_power_w(self) -> float:
        return self.summary["output_power_w"]

    @property
    def input_power_w(self) -> float:
        return self.summary["input_power_w"]

    @property
    def efficiency(self) -> float:
        return self.summary["efficiency"]

    @property
    def efficiency_percent(self) -> float:
        return self.summary["efficiency_percent"]

    @property
    def loss_shares_of_total(self) -> dict[str, float]:
        return self.summary["loss_shares_of_total"]

    def as_dict(self) -> dict[str, Any]:
        """Return a fresh JSON-safe dictionary (all numbers finite, SI units)."""
        payload = {
            "schema_version": self.schema_version,
            "tool": self.tool,
            "tool_version": self.tool_version,
            "status": self.status,
            "disclaimer": self.disclaimer,
            "extrapolation": self.extrapolation,
            "warnings": list(self.warnings),
            "units": copy.deepcopy(UNITS),
            "inputs": copy.deepcopy(self.inputs),
            "result": copy.deepcopy(self.summary),
            "copper_foil": copy.deepcopy(self.copper_foil),
            "core": copy.deepcopy(self.core),
            "via_groups": copy.deepcopy(list(self.via_groups)),
            "copper_bars": copy.deepcopy(list(self.copper_bars)),
            "source_tiers": copy.deepcopy(self.source_tiers),
            "source_tier_notes": copy.deepcopy(self.source_tier_notes),
            "provenance": copy.deepcopy(self.provenance),
            "assumptions": list(self.assumptions),
            "exclusions": list(self.exclusions),
            "limitations": list(self.limitations),
        }
        _assert_all_finite(payload, "loss_budget.as_dict")
        return payload


# ---------------------------------------------------------------------------
# Aggregator
# ---------------------------------------------------------------------------


def compute_loss_budget(
    *,
    frequency_hz: float,
    temperature_c: float,
    core_material: str,
    core_b_pk_t: float,
    core_volume_m3: float,
    foil_layers: Sequence[FoilLayerSpec],
    via_groups: Sequence[ViaGroupSpec] = (),
    copper_bars: Sequence[CopperBarSpec] = (),
    output_power_w: float | None = None,
    output_voltage_v: float | None = None,
    output_current_a: float | None = None,
    core_record_id: str | None = None,
    core_manufacturer: str | None = None,
    allow_extrapolation: bool = False,
    core_dataset_path: Any = None,
    core_records: Iterable[Any] | None = None,
    core_verify_status: Any = None,
) -> LossBudgetResult:
    """Compute a traceable L0/L1 transformer loss budget at one operating point.

    All parameters are keyword-only and SI.  ``core_material`` and
    ``core_volume_m3`` are mandatory: there is no default material and no
    default core volume.  ``core_record_id`` / ``core_manufacturer`` are
    passed explicitly to ``core_materials.steinmetz_loss_density``; its
    warnings, extrapolation reasons, conditions and provenance are preserved.

    Output power must be supplied either as ``output_power_w`` or as both
    ``output_voltage_v`` and ``output_current_a`` (never both forms, never
    neither).  The voltage/current pair is RMS and is multiplied directly as
    ``P_out = V * I``, i.e. it is interpreted as equivalent real output power
    at unity power factor (DC or unity-PF equivalent); for a non-resistive AC
    load pass the already-known real output power via ``output_power_w``
    instead, otherwise efficiency would be overestimated.  The result records
    which form was used in ``summary['output_mode']`` and
    ``inputs['output']``.  ``allow_extrapolation=True`` only overrides domain
    bounds (core dataset applicability and the copper implementation
    temperature bound); it never makes a malformed/NaN/negative input valid.
    """
    allow = _require_bool("allow_extrapolation", allow_extrapolation)

    # ---- structural validation (never overridable) ------------------------
    frequency = _require_positive("frequency_hz", frequency_hz)
    temperature = _require_real("temperature_c", temperature_c)
    material = _require_nonempty_str("core_material", core_material)
    b_pk = _require_nonnegative("core_b_pk_t", core_b_pk_t)
    v_core = _require_positive("core_volume_m3", core_volume_m3)
    record_id = _optional_nonempty_str("core_record_id", core_record_id)
    manufacturer = _optional_nonempty_str("core_manufacturer", core_manufacturer)
    layers = _normalize_foil_layers(foil_layers)
    vias = _normalize_via_groups(via_groups)
    bars = _normalize_copper_bars(copper_bars)
    output_spec, p_out = _normalize_output_spec(
        output_power_w, output_voltage_v, output_current_a
    )

    # ---- temperature domain + rho(T) --------------------------------------
    temperature, temp_warnings, temp_extrap = _validate_temperature(temperature, allow)
    rho = copper_resistivity(temperature)
    if not (math.isfinite(rho) and rho > 0.0):
        raise ValueError(f"copper_resistivity returned an invalid rho(T)={rho!r}")

    # ---- core loss: explicit material/temperature/B/f through core_materials
    try:
        core_raw = steinmetz_loss_density(
            material,
            frequency,
            b_pk,
            temperature,
            record_id=record_id,
            manufacturer=manufacturer,
            allow_extrapolation=allow,
            path=core_dataset_path,
            records=core_records,
            verify_status=core_verify_status,
        )
    except ValueError:
        raise
    except (OverflowError, ZeroDivisionError, FloatingPointError) as exc:
        raise ValueError(
            f"core loss evaluation failed for extreme inputs: {exc}"
        ) from exc
    pv_w_m3 = float(core_raw["pv_w_m3"])
    p_core = pv_w_m3 * v_core
    if not (math.isfinite(p_core) and p_core >= 0.0):
        raise ValueError(
            f"core loss P_v * V_core is non-finite or negative (P_v={pv_w_m3!r}, V_core={v_core!r})"
        )
    core = copy.deepcopy(core_raw)
    core["volume_m3"] = v_core
    core["p_core_w"] = p_core
    core["source_tier"] = _SOURCE_TIERS["core"]
    core["model"] = (
        "classical sinusoidal Steinmetz via core_materials.steinmetz_loss_density; "
        "P_core = P_v * V_core"
    )
    core["volume_note"] = (
        "V_core is an explicit caller input; no core geometry, dimensions or default volume "
        "is inferred, and no core shape factor is applied."
    )

    # ---- copper foil (L1) -------------------------------------------------
    foil = _foil_loss_impl(
        layers, frequency, temperature, rho, temp_warnings, temp_extrap
    )

    # ---- lumped DC via / copper-bar losses (L0) ---------------------------
    via_results = [
        _via_loss_impl(group, temperature, rho, temp_warnings, temp_extrap)
        for group in vias
    ]
    bar_results = [
        _bar_loss_impl(bar, temperature, rho, temp_warnings, temp_extrap)
        for bar in bars
    ]

    # ---- aggregate arithmetic --------------------------------------------
    foil_loss = foil["p_loss_w"]
    try:
        via_loss = math.fsum(item["loss_w"] for item in via_results)
        bar_loss = math.fsum(item["loss_w"] for item in bar_results)
        total_loss = math.fsum([foil_loss, p_core, via_loss, bar_loss])
    except OverflowError as exc:
        raise ValueError(f"loss aggregation overflows float range: {exc}") from exc
    if not (
        math.isfinite(via_loss)
        and via_loss >= 0.0
        and math.isfinite(bar_loss)
        and bar_loss >= 0.0
    ):
        raise ValueError(
            f"component loss sum is non-finite or negative (via={via_loss!r}, bar={bar_loss!r})"
        )
    if not (math.isfinite(total_loss) and total_loss > 0.0):
        raise ValueError(f"total loss is non-finite or non-positive: {total_loss!r}")
    shares = {
        "copper_foil": foil_loss / total_loss,
        "core": p_core / total_loss,
        "via": via_loss / total_loss,
        "copper_bar": bar_loss / total_loss,
    }
    try:
        share_sum = math.fsum(shares.values())
    except (OverflowError, ValueError) as exc:
        raise ValueError(f"loss share sum is not representable: {exc}") from exc
    if not (math.isfinite(share_sum) and math.isclose(share_sum, 1.0, rel_tol=1e-12, abs_tol=1e-12)):
        raise ValueError(f"loss shares do not sum to 1 (sum={share_sum!r})")
    input_power = p_out + total_loss
    efficiency = p_out / input_power
    if not (math.isfinite(input_power) and input_power > p_out):
        raise ValueError(f"input power is invalid: {input_power!r}")
    if not (math.isfinite(efficiency) and 0.0 < efficiency <= 1.0):
        raise ValueError(f"efficiency is outside (0, 1]: {efficiency!r}")

    summary = {
        "copper_foil_loss_w": foil_loss,
        "copper_foil_dc_loss_w": foil["p_dc_w"],
        "copper_foil_ac_excess_over_dc_w": foil["p_ac_excess_w"],
        "copper_foil_f_r_total": foil["f_r_total"],
        "core_loss_w": p_core,
        "core_loss_density_w_m3": pv_w_m3,
        "core_volume_m3": v_core,
        "via_loss_w": via_loss,
        "copper_bar_loss_w": bar_loss,
        "total_loss_w": total_loss,
        "output_power_w": p_out,
        "input_power_w": input_power,
        "efficiency": efficiency,
        "efficiency_percent": efficiency * 100.0,
        "loss_fraction_of_input": total_loss / input_power,
        "loss_shares_of_total": shares,
        "output_mode": output_spec["mode"],
    }

    # ---- warnings / extrapolation aggregation -----------------------------
    extrapolation = bool(
        core_raw["extrapolation"]
        or foil["extrapolation"]
        or any(item["extrapolation"] for item in via_results)
        or any(item["extrapolation"] for item in bar_results)
    )
    component_warnings: list[str] = []
    component_warnings.extend(core_raw["warnings"])
    component_warnings.extend(foil["warnings"])
    for item in via_results:
        component_warnings.extend(item["warnings"])
    for item in bar_results:
        component_warnings.extend(item["warnings"])
    component_warnings.append(SCOPE_WARNING)
    warnings = tuple(_dedupe_preserve_order(component_warnings))

    # ---- inputs / provenance ---------------------------------------------
    inputs = {
        "frequency_hz": frequency,
        "temperature_c": temperature,
        "core": {
            "material": material,
            "record_id": record_id,
            "manufacturer": manufacturer,
            "b_pk_t": b_pk,
            "volume_m3": v_core,
            "allow_extrapolation": allow,
            "verify_status": None if core_verify_status is None else str(core_verify_status),
        },
        "copper_foil": {
            "layers": copy.deepcopy(layers),
            "rho_ohm_m_derived": rho,
            "rho_model": _RHO_MODEL_TEXT,
        },
        "via_groups": copy.deepcopy(vias),
        "copper_bars": copy.deepcopy(bars),
        "output": copy.deepcopy(output_spec),
    }

    if core_records is not None:
        dataset_note = "caller-supplied in-memory records (not embedded in the result)"
    elif core_dataset_path is not None:
        dataset_note = "caller-supplied dataset path (not embedded in the result)"
    else:
        dataset_note = "datasets/core_loss/steinmetz_parameters_v013.jsonl (default relative dataset)"

    source_tiers = dict(_SOURCE_TIERS)
    provenance = {
        "generator": "planarmag.analytical.loss_budget.compute_loss_budget",
        "tool_version": LOSS_BUDGET_TOOL_VERSION,
        "schema_version": LOSS_BUDGET_SCHEMA_VERSION,
        "status": LOSS_BUDGET_STATUS,
        "hardware_status": HARDWARE_STATUS,
        "source_tiers": dict(source_tiers),
        "core": copy.deepcopy(core_raw["provenance"]),
        "core_dataset": {
            "record_id": core_raw["record_id"],
            "material": core_raw["material"],
            "manufacturer": core_raw["manufacturer"],
            "verification_status": core_raw["verification_status"],
            "k_source": core_raw["k_source"],
            "dataset_note": dataset_note,
        },
        "copper_foil": copy.deepcopy(foil["provenance"]),
        "via_groups": [
            {"group_id": item["group_id"], **copy.deepcopy(item["provenance"])}
            for item in via_results
        ],
        "copper_bars": [
            {"bar_id": item["bar_id"], **copy.deepcopy(item["provenance"])}
            for item in bar_results
        ],
        "constants": {
            "rho20_ohm_m": COPPER_RHO_20_OHM_M,
            "alpha20_per_k": COPPER_ALPHA_20_PER_K,
            "reference_temp_c": REFERENCE_TEMP_C,
            "mu_0_h_per_m": MU_0_H_PER_M,
        },
        "temperature_bound": {
            "copper_implementation_bound_c": list(COPPER_TEMPERATURE_BOUNDS_C),
            "source": _COPPER_TEMPERATURE_BOUND_SOURCE,
            "note": _COPPER_TEMPERATURE_BOUND_NOTE,
        },
    }

    result = LossBudgetResult(
        schema_version=LOSS_BUDGET_SCHEMA_VERSION,
        tool="planarmag.analytical.loss_budget",
        tool_version=LOSS_BUDGET_TOOL_VERSION,
        status=LOSS_BUDGET_STATUS,
        disclaimer=DISCLAIMER,
        extrapolation=extrapolation,
        warnings=warnings,
        inputs=inputs,
        summary=summary,
        copper_foil=foil,
        core=core,
        via_groups=tuple(via_results),
        copper_bars=tuple(bar_results),
        source_tiers=source_tiers,
        source_tier_notes=dict(_SOURCE_TIER_NOTES),
        provenance=provenance,
        assumptions=ASSUMPTIONS,
        exclusions=EXCLUSIONS,
        limitations=LIMITATIONS,
    )
    _assert_all_finite(result.as_dict(), "loss_budget_result")
    return result
