"""End-to-end L0 LLC FHA -> planar-transformer loss -> lumped thermal estimate (V0.1.7).

Research-only, pure-Python coupling of existing analytical modules (no solver
call, no PLECS execution, no experiment):

1. :func:`planarmag.analytical.llc.llc_fha_point` computes an ideal lossless
   LLC First Harmonic Approximation operating point (``|H|``, ``Vo``, RMS
   currents, output power, input-impedance region).
2. The FHA RMS currents are mapped through an explicit winding template into
   :func:`planarmag.analytical.loss_budget.compute_loss_budget` inputs
   (Dowell-type 1-D foil layers, lumped DC via barrels, lumped DC copper bars)
   together with an explicit core material / record / temperature / flux
   density / volume.  The budget returns copper, core and total loss plus a
   post-hoc ``P_out / (P_out + P_loss)`` efficiency.
3. The loss breakdown is mapped to steady-state temperature rises with an
   explicit 1-D thermal-resistance network built from
   :mod:`planarmag.analytical.thermal` (plane walls, via barrels, series /
   parallel combinations, 2-node network solver).

Honesty rules
-------------
* FHA currents are single-frequency sinusoidal RMS phasors.  Real LLC tank and
  rectifier currents are non-sinusoidal and a center-tapped secondary half
  winding conducts on alternate half-cycles.  The sinusoidal Dowell foil stack
  and the classical sinusoidal Steinmetz core loss are therefore waveform-
  mismatched approximations; no claim of waveform accuracy is made.
* Losses are added *after* the ideal lossless FHA calculation using the FHA
  output power.  The tank operating point is not re-solved with losses and no
  electrothermal iteration is performed.
* Out-of-domain core conditions (frequency / flux density / discrete
  temperature), capacitive FHA operating regions and malformed inputs are
  rejected explicitly and recorded; nothing is forced through silently.
* This is an illustrative L0/L1 research coupling, not a PLECS waveform
  reproduction, not a converged simulation, not experimental validation and
  not a design release.  Hardware remains ``NOT_RELEASED``.
"""

from __future__ import annotations

import copy
import math
from collections.abc import Mapping, Sequence
from typing import Any

from planarmag.analytical.core_materials import find_steinmetz_records
from planarmag.analytical.llc import llc_fha_point
from planarmag.analytical.loss_budget import (
    CopperBarSpec,
    FoilLayerSpec,
    ViaGroupSpec,
    compute_loss_budget,
)
from planarmag.analytical.thermal import (
    ThermalResistanceEdge,
    plane_wall_thermal_resistance,
    solve_thermal_network_1d,
    temperature_rise_k,
    thermal_resistance_parallel,
    thermal_resistance_series,
    via_barrel_thermal_resistance,
)

__all__ = [
    "SYSTEM_BUDGET_SCHEMA_VERSION",
    "SYSTEM_BUDGET_TOOL_VERSION",
    "SYSTEM_BUDGET_STATUS",
    "HARDWARE_STATUS",
    "OPERATING_REGION_REJECTION",
    "ALLOWED_CURRENT_SOURCES",
    "SYSTEM_BUDGET_ASSUMPTIONS",
    "SYSTEM_BUDGET_LIMITATIONS",
    "build_budget_inputs_from_fha",
    "evaluate_thermal_stack",
    "evaluate_llc_fha_budget",
]

SYSTEM_BUDGET_SCHEMA_VERSION = "1.0"
SYSTEM_BUDGET_TOOL_VERSION = "0.1.7"
SYSTEM_BUDGET_STATUS = "RESEARCH_ONLY_NOT_RELEASED"
HARDWARE_STATUS = "NOT_RELEASED"
OPERATING_REGION_REJECTION = "FHA_OPERATING_REGION_REJECTION"

#: FHA result fields that may be used as an element current source.
ALLOWED_CURRENT_SOURCES: tuple[str, ...] = (
    "resonant_current_rms_a",
    "magnetizing_current_rms_a",
    "ac_load_branch_current_rms_a",
    "secondary_current_rms_a",
    "secondary_winding_current_rms_a",
    "output_current_a",
)

_LLC_INPUT_KEYS = frozenset(
    {
        "lr_h",
        "lm_h",
        "cr_f",
        "turns_ratio",
        "vin_v",
        "r_load_ohm",
        "fsw_hz",
        "bridge_topology",
        "rectifier_topology",
    }
)
_FOIL_KEYS = frozenset(
    {
        "layer_id",
        "width_m",
        "thickness_m",
        "length_m",
        "current_rms_from",
        "current_sign",
        "current_divisor",
    }
)
_VIA_KEYS = frozenset(
    {
        "group_id",
        "n_vias",
        "finished_diameter_m",
        "plating_thickness_m",
        "barrel_length_m",
        "current_rms_from",
        "current_divisor",
        "sharing_factor",
    }
)
_BAR_KEYS = frozenset(
    {
        "bar_id",
        "n_bars",
        "width_m",
        "thickness_m",
        "length_m",
        "current_rms_from",
        "current_divisor",
    }
)
_CORE_KEYS = frozenset(
    {
        "material",
        "b_pk_t",
        "volume_m3",
        "temperature_c",
        "record_id",
        "manufacturer",
        "allow_extrapolation",
    }
)
_THERMAL_KEYS = frozenset(
    {
        "ambient_temperature_c",
        "k_copper_w_m_k",
        "k_copper_source",
        "winding_to_ambient_plane_wall",
        "winding_to_ambient_vias",
        "winding_to_core_plane_wall",
        "core_to_ambient_plane_wall",
    }
)
_PLANE_WALL_KEYS = frozenset({"length_m", "area_m2", "k_w_m_k"})
_THERMAL_VIA_KEYS = frozenset(
    {"n_vias", "finished_diameter_m", "plating_thickness_m", "length_m"}
)

SYSTEM_BUDGET_ASSUMPTIONS: tuple[str, ...] = (
    "LLC tank operating point is the ideal lossless FHA of "
    "planarmag.analytical.llc.llc_fha_point at the caller-supplied fsw, Vin, R_load, "
    "Lr, Lm, Cr, turns ratio and bridge/rectifier topologies.",
    "FHA RMS currents are mapped into explicit foil / via / copper-bar geometries; the "
    "current source field of each element (current_rms_from plus sign or divisor) is "
    "declared in the winding template, never inferred.",
    "Copper foil layers form a closed 1-D magnetic window (sum I_layer/width_m = 0) "
    "evaluated by loss_budget.compute_loss_budget / Dowell-type 1-D diffusion at "
    "frequency_hz = fsw_hz and copper rho(T) at the fixed budget temperature_c.",
    "Core loss is classical sinusoidal Steinmetz via core_materials / loss_budget with "
    "an explicit material, record, temperature, flux density B_pk and volume V_core; "
    "B_pk and V_core are caller assumptions, not derived from core geometry.",
    "Output power in the efficiency arithmetic is the ideal FHA output power "
    "Vo^2/R_load; losses are added post hoc without re-solving the tank or rectifier.",
    "Thermal rise is a steady-state 1-D conduction network with explicit resistances "
    "built from plane_wall_thermal_resistance, via_barrel_thermal_resistance, "
    "thermal_resistance_parallel and thermal_resistance_series, solved by "
    "solve_thermal_network_1d with a fixed ambient-temperature boundary.",
)

SYSTEM_BUDGET_LIMITATIONS: tuple[str, ...] = (
    "Research-only illustrative L0/L1 coupling (V0.1.7); not a PLECS waveform "
    "reproduction, not a converged time-domain simulation, not experimental validation "
    "and not a design release (hardware remains NOT_RELEASED).",
    "FHA currents are single-frequency sinusoidal RMS phasors: actual LLC tank and "
    "rectifier currents contain harmonics, dead time and commutation intervals, and a "
    "center-tapped secondary half winding conducts only on alternate half-cycles; the "
    "sinusoid-based Dowell 1-D stack and classical Steinmetz core loss are therefore "
    "waveform-mismatched approximations, not waveform-validated results.",
    "The illustrative 4-layer foil stack uses window-closing primary-referred signed "
    "currents (+I_r,-I_r,-I_r,+I_r); it does not separately represent the center-tapped "
    "secondary half-winding FHA RMS current, multi-turn layer geometry, the physical "
    "Np:Ns turns, leakage inductance or a winding layout.",
    "Core loss uses vendor reference-fit coefficients reported for small test cores "
    "(e.g. PC95 T20X5X10) without a planar-core shape factor; B_pk and V_core are caller "
    "assumptions. Extrapolated core points are flagged reference arithmetic only.",
    "Vias and copper bars are lumped DC I^2R elements with sharing_factor=1.0; skin and "
    "proximity effects, pad/land/contact/solder resistance and 3-D current crowding are "
    "excluded and their geometry/lengths are illustrative.",
    "Efficiency is post-hoc arithmetic eta = P_out/(P_out + P_loss) using the ideal "
    "lossless FHA output power; losses are not fed back into the tank voltage, FHA gain "
    "or operating point, and no temperature iteration is performed.",
    "Thermal model is steady-state 1-D conduction only with explicit illustrative k "
    "values and areas; it excludes spreading/constriction, contact/interface layers, "
    "convection, radiation, temperature-dependent k, anisotropy and transient heat "
    "capacity; it is not a thermal qualification.",
    "Loss is evaluated at one fixed uniform temperature_c (chosen to match a discrete "
    "core dataset row); thermal node temperatures are one-way estimates compared with "
    "that fixed temperature as a consistency warning only.",
    "Out-of-domain core conditions, missing discrete temperatures, capacitive FHA "
    "operating regions and malformed inputs are rejected explicitly; no loss or "
    "temperature result is produced for rejected scenarios.",
)


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------


def _real(
    name: str,
    value: Any,
    *,
    positive: bool = False,
    nonnegative: bool = False,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite real number, got {value!r}")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{name} must be finite, got {value!r}")
    if positive and not number > 0.0:
        raise ValueError(f"{name} must be > 0, got {value!r}")
    if nonnegative and number < 0.0:
        raise ValueError(f"{name} must be >= 0, got {value!r}")
    return number


def _int_ge(name: str, value: Any, minimum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ValueError(f"{name} must be an integer >= {minimum}, got {value!r}")
    return int(value)


def _nonempty_str(name: str, value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string, got {value!r}")
    return value.strip()


def _optional_str(name: str, value: Any) -> str | None:
    if value is None:
        return None
    return _nonempty_str(name, value)


def _bool(name: str, value: Any) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a bool, got {value!r}")
    return value


def _mapping(name: str, value: Any) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} must be a mapping, got {type(value).__name__}")
    return value


def _check_keys(name: str, obj: Mapping[str, Any], allowed: frozenset[str], required: Sequence[str]) -> None:
    unknown = sorted(set(obj) - allowed)
    if unknown:
        raise ValueError(f"{name}: unknown key(s) {unknown}")
    missing = [key for key in required if key not in obj]
    if missing:
        raise ValueError(f"{name}: missing required key(s) {missing}")


def _dedupe(items: Sequence[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


# ---------------------------------------------------------------------------
# FHA -> loss-budget input mapping
# ---------------------------------------------------------------------------


def _resolve_current(
    fha: Mapping[str, Any],
    element: Mapping[str, Any],
    loc: str,
    *,
    allow_sign: bool,
) -> tuple[str, float, float, float]:
    key = element["current_rms_from"]
    if not isinstance(key, str) or key not in ALLOWED_CURRENT_SOURCES:
        raise ValueError(
            f"{loc}.current_rms_from must be one of {ALLOWED_CURRENT_SOURCES}, got {key!r}"
        )
    if key not in fha:
        raise ValueError(f"{loc}.current_rms_from={key!r} is not present in the FHA result")
    base = _real(f"{loc}: FHA {key}", fha[key], positive=True)
    divisor = _real(f"{loc}.current_divisor", element.get("current_divisor", 1.0), positive=True)
    sign = 1.0
    if allow_sign:
        sign = _real(f"{loc}.current_sign", element.get("current_sign", 1.0))
        if sign == 0.0:
            raise ValueError(f"{loc}.current_sign must be non-zero, got {element.get('current_sign')!r}")
    return key, base, sign, divisor


def build_budget_inputs_from_fha(
    fha: Mapping[str, Any],
    winding_spec: Mapping[str, Any],
) -> dict[str, Any]:
    """Resolve an explicit winding template into loss_budget component specs.

    ``fha`` is an :class:`LlcFhaResult` payload (dict with ``*_rms_a`` fields).
    ``winding_spec`` contains ``foil_layers``, ``via_groups`` and
    ``copper_bars`` lists.  Every element names the FHA current field it uses
    via ``current_rms_from`` (optionally ``current_sign`` for signed foil RMS
    current and ``current_divisor`` to split a current among parallel elements).
    Returns the dataclass specs plus a JSON-safe ``resolved`` record of every
    numeric input actually passed to ``loss_budget``.
    """
    fha_map = _mapping("fha", fha)
    winding = _mapping("winding_spec", winding_spec)
    for key in ("foil_layers", "via_groups", "copper_bars"):
        if key not in winding or not isinstance(winding[key], (list, tuple)):
            raise ValueError(f"winding_spec.{key} must be a list of element mappings")

    foil_layers: list[FoilLayerSpec] = []
    foil_rows: list[dict[str, Any]] = []
    for index, raw in enumerate(winding["foil_layers"]):
        loc = f"winding_spec.foil_layers[{index}]"
        item = _mapping(loc, raw)
        _check_keys(
            loc,
            item,
            _FOIL_KEYS,
            ("layer_id", "width_m", "thickness_m", "length_m", "current_rms_from"),
        )
        key, base, sign, divisor = _resolve_current(fha_map, item, loc, allow_sign=True)
        layer_id = _nonempty_str(f"{loc}.layer_id", item["layer_id"])
        width = _real(f"{loc}.width_m", item["width_m"], positive=True)
        thickness = _real(f"{loc}.thickness_m", item["thickness_m"], positive=True)
        length = _real(f"{loc}.length_m", item["length_m"], positive=True)
        current = sign * base / divisor
        foil_layers.append(
            FoilLayerSpec(
                layer_id=layer_id,
                width_m=width,
                thickness_m=thickness,
                length_m=length,
                current_rms_a=current,
            )
        )
        foil_rows.append(
            {
                "layer_id": layer_id,
                "width_m": width,
                "thickness_m": thickness,
                "length_m": length,
                "current_rms_from": key,
                "current_sign": sign,
                "current_divisor": divisor,
                "current_rms_a": current,
            }
        )
    if not foil_layers:
        raise ValueError("winding_spec.foil_layers must contain at least one layer")

    via_groups: list[ViaGroupSpec] = []
    via_rows: list[dict[str, Any]] = []
    for index, raw in enumerate(winding["via_groups"]):
        loc = f"winding_spec.via_groups[{index}]"
        item = _mapping(loc, raw)
        _check_keys(
            loc,
            item,
            _VIA_KEYS,
            (
                "group_id",
                "n_vias",
                "finished_diameter_m",
                "plating_thickness_m",
                "barrel_length_m",
                "current_rms_from",
            ),
        )
        key, base, _sign, divisor = _resolve_current(fha_map, item, loc, allow_sign=False)
        group_id = _nonempty_str(f"{loc}.group_id", item["group_id"])
        n_vias = _int_ge(f"{loc}.n_vias", item["n_vias"], 1)
        diameter = _real(f"{loc}.finished_diameter_m", item["finished_diameter_m"], positive=True)
        plating = _real(f"{loc}.plating_thickness_m", item["plating_thickness_m"], positive=True)
        length = _real(f"{loc}.barrel_length_m", item["barrel_length_m"], positive=True)
        current = base / divisor
        sharing = _real(f"{loc}.sharing_factor", item.get("sharing_factor", 1.0), positive=True)
        if sharing < 1.0:
            raise ValueError(f"{loc}.sharing_factor must be >= 1.0, got {sharing!r}")
        via_groups.append(
            ViaGroupSpec(
                group_id=group_id,
                n_vias=n_vias,
                finished_diameter_m=diameter,
                plating_thickness_m=plating,
                barrel_length_m=length,
                total_current_rms_a=current,
                sharing_factor=sharing,
            )
        )
        via_rows.append(
            {
                "group_id": group_id,
                "n_vias": n_vias,
                "finished_diameter_m": diameter,
                "plating_thickness_m": plating,
                "barrel_length_m": length,
                "current_rms_from": key,
                "current_divisor": divisor,
                "total_current_rms_a": current,
                "sharing_factor": sharing,
            }
        )

    copper_bars: list[CopperBarSpec] = []
    bar_rows: list[dict[str, Any]] = []
    for index, raw in enumerate(winding["copper_bars"]):
        loc = f"winding_spec.copper_bars[{index}]"
        item = _mapping(loc, raw)
        _check_keys(
            loc,
            item,
            _BAR_KEYS,
            ("bar_id", "n_bars", "width_m", "thickness_m", "length_m", "current_rms_from"),
        )
        key, base, _sign, divisor = _resolve_current(fha_map, item, loc, allow_sign=False)
        bar_id = _nonempty_str(f"{loc}.bar_id", item["bar_id"])
        n_bars = _int_ge(f"{loc}.n_bars", item["n_bars"], 1)
        width = _real(f"{loc}.width_m", item["width_m"], positive=True)
        thickness = _real(f"{loc}.thickness_m", item["thickness_m"], positive=True)
        length = _real(f"{loc}.length_m", item["length_m"], positive=True)
        current = base / divisor
        copper_bars.append(
            CopperBarSpec(
                bar_id=bar_id,
                n_bars=n_bars,
                width_m=width,
                thickness_m=thickness,
                length_m=length,
                current_per_bar_rms_a=current,
            )
        )
        bar_rows.append(
            {
                "bar_id": bar_id,
                "n_bars": n_bars,
                "width_m": width,
                "thickness_m": thickness,
                "length_m": length,
                "current_rms_from": key,
                "current_divisor": divisor,
                "current_per_bar_rms_a": current,
            }
        )

    return {
        "foil_layers": foil_layers,
        "via_groups": via_groups,
        "copper_bars": copper_bars,
        "resolved": {
            "foil_layers": foil_rows,
            "via_groups": via_rows,
            "copper_bars": bar_rows,
        },
    }


# ---------------------------------------------------------------------------
# Thermal network
# ---------------------------------------------------------------------------


def _plane_wall(name: str, spec: Any) -> dict[str, float]:
    wall = _mapping(name, spec)
    _check_keys(name, wall, _PLANE_WALL_KEYS, ("length_m", "area_m2", "k_w_m_k"))
    return {
        "length_m": _real(f"{name}.length_m", wall["length_m"], positive=True),
        "area_m2": _real(f"{name}.area_m2", wall["area_m2"], positive=True),
        "k_w_m_k": _real(f"{name}.k_w_m_k", wall["k_w_m_k"], positive=True),
    }


def evaluate_thermal_stack(
    losses: Mapping[str, Any],
    thermal_spec: Mapping[str, Any],
    *,
    fixed_loss_temperature_c: float,
) -> dict[str, Any]:
    """Map explicit losses to steady-state temperatures with a 2-node network.

    Network: node 0 = winding (foil + via + copper-bar loss injected), node 1 =
    core (core loss injected), node 2 = ambient fixed-temperature boundary.
    Edges: 0-1 winding-to-core plane wall, 0-2 winding-to-ambient (plane wall in
    parallel with an identical-via thermal barrel array), 1-2 core-to-ambient
    plane wall.  Every resistance, conductivity, area and temperature is an
    explicit caller input; no material value is defaulted here.
    """
    loss_map = _mapping("losses", losses)
    thermal = _mapping("thermal_spec", thermal_spec)
    _check_keys("thermal_spec", thermal, _THERMAL_KEYS, sorted(_THERMAL_KEYS))
    for key in ("winding_total_w", "core_w", "total_loss_w"):
        if key not in loss_map:
            raise ValueError(f"losses missing required key {key!r}")
    p_winding = _real("losses.winding_total_w", loss_map["winding_total_w"], nonnegative=True)
    p_core = _real("losses.core_w", loss_map["core_w"], nonnegative=True)
    p_total = _real("losses.total_loss_w", loss_map["total_loss_w"], nonnegative=True)
    if not math.isclose(p_winding + p_core, p_total, rel_tol=1e-9, abs_tol=1e-12):
        raise ValueError(
            "losses.total_loss_w must equal winding_total_w + core_w "
            f"(got {p_total!r} vs {p_winding + p_core!r})"
        )
    optional_losses = {
        key: (
            None
            if loss_map.get(key) is None
            else _real(f"losses.{key}", loss_map[key], nonnegative=True)
        )
        for key in ("copper_foil_w", "via_w", "copper_bar_w")
    }

    ambient_c = _real("thermal_spec.ambient_temperature_c", thermal["ambient_temperature_c"])
    if ambient_c <= -273.15:
        raise ValueError(f"ambient_temperature_c must be above absolute zero, got {ambient_c!r}")
    ambient_k = ambient_c + 273.15
    k_copper = _real("thermal_spec.k_copper_w_m_k", thermal["k_copper_w_m_k"], positive=True)
    k_copper_source = _nonempty_str("thermal_spec.k_copper_source", thermal["k_copper_source"])

    wall_wa = _plane_wall("thermal_spec.winding_to_ambient_plane_wall", thermal["winding_to_ambient_plane_wall"])
    wall_wc = _plane_wall("thermal_spec.winding_to_core_plane_wall", thermal["winding_to_core_plane_wall"])
    wall_ca = _plane_wall("thermal_spec.core_to_ambient_plane_wall", thermal["core_to_ambient_plane_wall"])
    via_spec = _mapping("thermal_spec.winding_to_ambient_vias", thermal["winding_to_ambient_vias"])
    _check_keys("thermal_spec.winding_to_ambient_vias", via_spec, _THERMAL_VIA_KEYS, sorted(_THERMAL_VIA_KEYS))
    n_vias = _int_ge("thermal_spec.winding_to_ambient_vias.n_vias", via_spec["n_vias"], 1)
    via_d = _real("thermal_spec.winding_to_ambient_vias.finished_diameter_m", via_spec["finished_diameter_m"], positive=True)
    via_t = _real("thermal_spec.winding_to_ambient_vias.plating_thickness_m", via_spec["plating_thickness_m"], positive=True)
    via_l = _real("thermal_spec.winding_to_ambient_vias.length_m", via_spec["length_m"], positive=True)

    r_wa_wall = plane_wall_thermal_resistance(wall_wa["length_m"], wall_wa["area_m2"], wall_wa["k_w_m_k"])
    r_via_single = via_barrel_thermal_resistance(via_d, via_t, via_l, k_copper)
    r_via_array = thermal_resistance_parallel([r_via_single] * n_vias)
    r_wa = thermal_resistance_parallel([r_wa_wall, r_via_array])
    r_wc = plane_wall_thermal_resistance(wall_wc["length_m"], wall_wc["area_m2"], wall_wc["k_w_m_k"])
    r_ca = plane_wall_thermal_resistance(wall_ca["length_m"], wall_ca["area_m2"], wall_ca["k_w_m_k"])
    r_passive = thermal_resistance_parallel(
        [r_wa, thermal_resistance_series([r_wc, r_ca])]
    )

    edges = [
        ThermalResistanceEdge(node_a=0, node_b=1, resistance_k_per_w=r_wc),
        ThermalResistanceEdge(node_a=0, node_b=2, resistance_k_per_w=r_wa),
        ThermalResistanceEdge(node_a=1, node_b=2, resistance_k_per_w=r_ca),
    ]
    powers = [p_winding, p_core, 0.0]
    network = solve_thermal_network_1d(3, edges, powers, {2: ambient_k})
    t_w_k, t_c_k, t_a_k = network.node_temperatures_k
    t_w_c = t_w_k - 273.15
    t_c_c = t_c_k - 273.15
    t_a_c = t_a_k - 273.15
    rise_w = t_w_k - t_a_k
    rise_c = t_c_k - t_a_k
    lumped_rise = temperature_rise_k(p_total, r_passive)
    fixed_t = _real("fixed_loss_temperature_c", fixed_loss_temperature_c)
    scale = max(1.0, abs(p_total))
    energy_ok = abs(network.boundary_heat_out_w - (p_winding + p_core)) <= 1e-9 * scale
    equivalent_r = (rise_w / p_total) if p_total > 0.0 else None

    return {
        "model": (
            "steady-state 1-D conduction network: node 0 = winding (foil+via+bar loss), "
            "node 1 = core (core loss), node 2 = ambient fixed-temperature boundary; edges "
            "0-1 winding-to-core plane wall, 0-2 winding-to-ambient (plane wall || thermal "
            "via array), 1-2 core-to-ambient plane wall"
        ),
        "k_copper_source": k_copper_source,
        "losses_w": {
            "copper_foil_w": optional_losses["copper_foil_w"],
            "via_w": optional_losses["via_w"],
            "copper_bar_w": optional_losses["copper_bar_w"],
            "winding_total_w": p_winding,
            "core_w": p_core,
            "total_loss_w": p_total,
        },
        "resistances_k_per_w": {
            "winding_to_ambient_plane_wall": r_wa_wall,
            "via_barrel_single": r_via_single,
            "winding_to_ambient_via_array": r_via_array,
            "winding_to_ambient_parallel": r_wa,
            "winding_to_core": r_wc,
            "core_to_ambient": r_ca,
            "winding_to_ambient_passive_equivalent_series_parallel": r_passive,
        },
        "power_injection_w": {
            "winding_node_w": p_winding,
            "core_node_w": p_core,
            "total_w": p_winding + p_core,
        },
        "network": {
            "node_names": ["winding", "core", "ambient"],
            "edges": [
                {"node_a": 0, "node_b": 1, "label": "winding_to_core", "resistance_k_per_w": r_wc},
                {"node_a": 0, "node_b": 2, "label": "winding_to_ambient", "resistance_k_per_w": r_wa},
                {"node_a": 1, "node_b": 2, "label": "core_to_ambient", "resistance_k_per_w": r_ca},
            ],
            "fixed_nodes": list(network.fixed_nodes),
            "node_temperatures_k": list(network.node_temperatures_k),
            "branch_heat_flows_w": list(network.branch_heat_flows_w),
            "total_power_injection_w": network.total_power_injection_w,
            "boundary_heat_out_w": network.boundary_heat_out_w,
            "energy_residual_w": network.energy_residual_w,
        },
        "node_temperatures_c": {"winding": t_w_c, "core": t_c_c, "ambient": t_a_c},
        "temperature_rise_k": {"winding": rise_w, "core": rise_c},
        "equivalent_thermal_resistance_k_per_w": equivalent_r,
        "lumped_single_node_check": {
            "thermal_resistance_k_per_w": r_passive,
            "power_w": p_total,
            "temperature_rise_k": lumped_rise,
            "note": (
                "All loss injected at the winding node through the passive equivalent "
                "R_th = R_wa || (R_wc + R_ca); compare with the distributed-source network "
                "(core loss injected at the core node)."
            ),
        },
        "fixed_temperature_comparison": {
            "fixed_loss_temperature_c": fixed_t,
            "winding_estimated_c": t_w_c,
            "winding_delta_k": t_w_c - fixed_t,
            "core_estimated_c": t_c_c,
            "core_delta_k": t_c_c - fixed_t,
        },
        "checks": {
            "energy_balance_ok": bool(energy_ok),
            "energy_residual_within_tolerance": bool(
                network.energy_residual_w <= 1e-7 * max(1.0, abs(network.total_power_injection_w))
            ),
            "winding_rise_nonnegative": bool(rise_w >= -1e-9),
            "core_rise_nonnegative": bool(rise_c >= -1e-9),
            "total_loss_equals_winding_plus_core": bool(
                math.isclose(p_winding + p_core, p_total, rel_tol=1e-9, abs_tol=1e-12)
            ),
        },
    }


# ---------------------------------------------------------------------------
# End-to-end scenario evaluation
# ---------------------------------------------------------------------------


def _fha_summary(fha: Mapping[str, Any]) -> dict[str, Any]:
    keys = (
        "fsw_hz",
        "fr_hz",
        "fp_hz",
        "fn",
        "k_ratio",
        "zr_ohm",
        "r_ac_ohm",
        "q_factor",
        "gain_magnitude",
        "gain_phase_deg",
        "normalized_dc_gain",
        "output_voltage_v",
        "output_current_a",
        "output_power_w",
        "resonant_current_rms_a",
        "magnetizing_current_rms_a",
        "ac_load_branch_current_rms_a",
        "secondary_current_rms_a",
        "secondary_winding_current_rms_a",
        "input_impedance_phase_deg",
        "operating_region",
        "zvs_phase_criterion_satisfied",
    )
    return {key: fha[key] for key in keys}


def _compact_core_diagnostics(query: Mapping[str, Any]) -> dict[str, Any]:
    diag = query["diagnostics"]
    same_material = [
        {"record_id": item["record_id"], "reasons": list(item["reasons"])}
        for item in diag["exclusions"]
        if not (item["reasons"] and item["reasons"][0].startswith("material "))
    ]
    return {
        "query": {
            "material": diag["query"]["material"],
            "manufacturer": diag["query"]["manufacturer"],
            "temperature_c": diag["query"]["temperature_c"],
            "frequency_hz": diag["query"]["frequency_hz"],
            "b_pk_t": diag["query"]["b_pk_t"],
            "record_id": diag["query"]["record_id"],
        },
        "matched_count": diag["matched_count"],
        "excluded_count": diag["excluded_count"],
        "matched_record_ids": [record["record_id"] for record in query["matches"]],
        "material_specific_exclusions": same_material,
        "overlap": {"has_overlap": bool(diag["overlap"]["has_overlap"])},
        "frequency_gap": {"in_declared_gap": bool(diag["frequency_gap"]["in_declared_gap"])},
    }


def evaluate_llc_fha_budget(
    spec: Mapping[str, Any],
    *,
    core_dataset_path: Any = None,
) -> dict[str, Any]:
    """Evaluate one LLC FHA -> loss-budget -> thermal scenario.

    ``spec`` keys: ``scenario_id``, ``description``, ``llc`` (llc_fha_point
    kwargs), ``core`` (material, b_pk_t, volume_m3, temperature_c, record_id,
    manufacturer, allow_extrapolation), ``winding`` (foil/via/copper-bar
    templates with explicit current sources), ``thermal`` (explicit network
    inputs), optional ``expected_status``, ``require_inductive`` (default
    ``True``), ``source_refs`` and ``notes``.

    Structural input errors raise ``ValueError`` (through validation or the
    underlying modules).  Domain/policy refusals are *captured* and returned
    with ``status="rejected"``, ``budget=None`` and ``thermal=None``:

    * core dataset domain violation / discrete temperature mismatch (from
      ``compute_loss_budget`` / ``core_materials``) -> ``rejection_stage =
      "core_domain"``;
    * FHA operating region not inductive while ``require_inductive=True`` ->
      ``rejection_stage = "fha_operating_region"``;
    * other loss-budget validation failures after a core record matched ->
      ``rejection_stage = "loss_budget_validation"``.
    """
    scenario = _mapping("spec", spec)
    scenario_id = _nonempty_str("spec.scenario_id", scenario.get("scenario_id"))
    description = _nonempty_str("spec.description", scenario.get("description"))
    llc_raw = _mapping("spec.llc", scenario.get("llc"))
    _check_keys("spec.llc", llc_raw, _LLC_INPUT_KEYS, ("lr_h", "lm_h", "cr_f", "turns_ratio", "vin_v", "r_load_ohm", "fsw_hz"))
    llc_kwargs = dict(llc_raw)
    llc_kwargs.setdefault("bridge_topology", "full_bridge")
    llc_kwargs.setdefault("rectifier_topology", "full_bridge")

    core_raw = _mapping("spec.core", scenario.get("core"))
    _check_keys(
        "spec.core",
        core_raw,
        _CORE_KEYS,
        ("material", "b_pk_t", "volume_m3", "temperature_c"),
    )
    material = _nonempty_str("spec.core.material", core_raw["material"])
    b_pk = _real("spec.core.b_pk_t", core_raw["b_pk_t"], nonnegative=True)
    volume = _real("spec.core.volume_m3", core_raw["volume_m3"], positive=True)
    temperature = _real("spec.core.temperature_c", core_raw["temperature_c"])
    if temperature <= -273.15:
        raise ValueError(f"spec.core.temperature_c must be above absolute zero, got {temperature!r}")
    record_id = _optional_str("spec.core.record_id", core_raw.get("record_id"))
    manufacturer = _optional_str("spec.core.manufacturer", core_raw.get("manufacturer"))
    allow_extrapolation = _bool(
        "spec.core.allow_extrapolation", core_raw.get("allow_extrapolation", False)
    )
    core_inputs = {
        "material": material,
        "b_pk_t": b_pk,
        "volume_m3": volume,
        "temperature_c": temperature,
        "record_id": record_id,
        "manufacturer": manufacturer,
        "allow_extrapolation": allow_extrapolation,
    }

    require_inductive = _bool("spec.require_inductive", scenario.get("require_inductive", True))
    if "winding" not in scenario:
        raise ValueError("spec.winding is required")
    if "thermal" not in scenario:
        raise ValueError("spec.thermal is required")
    winding_template = copy.deepcopy(dict(_mapping("spec.winding", scenario["winding"])))
    thermal_template = copy.deepcopy(dict(_mapping("spec.thermal", scenario["thermal"])))
    source_refs = scenario.get("source_refs", [])
    if not isinstance(source_refs, (list, tuple)) or any(not isinstance(ref, str) for ref in source_refs):
        raise ValueError("spec.source_refs must be a list of strings")
    expected_status = scenario.get("expected_status")
    if expected_status is not None and not isinstance(expected_status, str):
        raise ValueError("spec.expected_status must be a string or None")

    # ---- 1. ideal FHA operating point (structural errors propagate) -------
    fha_result = llc_fha_point(**llc_kwargs)
    fha_dict = fha_result.as_dict()

    # ---- 2. explicit winding mapping (structural errors propagate) ---------
    mapped = build_budget_inputs_from_fha(fha_dict, winding_template)
    resolved_loss_inputs = {
        "frequency_hz": fha_dict["fsw_hz"],
        "temperature_c": temperature,
        "output_power_w": fha_dict["output_power_w"],
        "foil_layers": mapped["resolved"]["foil_layers"],
        "via_groups": mapped["resolved"]["via_groups"],
        "copper_bars": mapped["resolved"]["copper_bars"],
    }

    # ---- 3. core dataset domain diagnostics (read-only query) -------------
    query = find_steinmetz_records(
        material,
        manufacturer=manufacturer,
        temperature_c=temperature,
        frequency_hz=fha_dict["fsw_hz"],
        b_pk_t=b_pk,
        record_id=record_id,
        path=core_dataset_path,
    )
    core_diag = _compact_core_diagnostics(query)
    core_diag["query"]["allow_extrapolation"] = allow_extrapolation

    base: dict[str, Any] = {
        "scenario_id": scenario_id,
        "description": description,
        "status": None,
        "expected_status": expected_status,
        "outcome_matches_expectation": None,
        "rejection_stage": None,
        "error_type": None,
        "error_message": None,
        "source_refs": list(source_refs),
        "inputs": {
            "llc": copy.deepcopy(llc_kwargs),
            "core": copy.deepcopy(core_inputs),
            "require_inductive": require_inductive,
        },
        "fha": copy.deepcopy(fha_dict),
        "fha_summary": _fha_summary(fha_dict),
        "core_domain_diagnostics": core_diag,
        "resolved_loss_inputs": resolved_loss_inputs,
        "budget": None,
        "thermal": None,
        "warnings": [],
        "checks": {},
    }

    def _finish(status: str, warnings: list[str]) -> dict[str, Any]:
        base["status"] = status
        base["warnings"] = _dedupe(warnings)
        base["outcome_matches_expectation"] = (
            None if expected_status is None else bool(status == expected_status)
        )
        return base

    # ---- 4. FHA operating-region policy -----------------------------------
    fha_warnings: list[str] = []
    if not fha_result.zvs_phase_criterion_satisfied:
        if require_inductive:
            base["rejection_stage"] = "fha_operating_region"
            base["error_type"] = OPERATING_REGION_REJECTION
            base["error_message"] = (
                f"FHA operating_region={fha_result.operating_region!r} at "
                f"fsw_hz={fha_result.fsw_hz!r} (input impedance phase "
                f"{fha_result.input_impedance_phase_deg!r} deg): the inductive ZVS phase "
                "criterion is not satisfied; refusing loss/thermal estimate "
                "(require_inductive=True)."
            )
            return _finish(
                "rejected",
                [f"rejected at fha_operating_region: {base['error_message']}"],
            )
        fha_warnings.append(
            f"FHA operating_region={fha_result.operating_region!r} at fsw_hz="
            f"{fha_result.fsw_hz!r}: inductive ZVS phase criterion not satisfied "
            "(require_inductive=False, computed with warning)."
        )

    # ---- 5. loss budget (domain refusal captured) -------------------------
    try:
        budget_result = compute_loss_budget(
            frequency_hz=fha_dict["fsw_hz"],
            temperature_c=temperature,
            core_material=material,
            core_b_pk_t=b_pk,
            core_volume_m3=volume,
            foil_layers=mapped["foil_layers"],
            via_groups=mapped["via_groups"],
            copper_bars=mapped["copper_bars"],
            output_power_w=fha_dict["output_power_w"],
            core_record_id=record_id,
            core_manufacturer=manufacturer,
            allow_extrapolation=allow_extrapolation,
            core_dataset_path=core_dataset_path,
        )
    except ValueError as exc:
        message = str(exc)
        stage = "core_domain" if core_diag["matched_count"] == 0 else "loss_budget_validation"
        base["rejection_stage"] = stage
        base["error_type"] = "ValueError"
        base["error_message"] = message
        return _finish("rejected", [f"rejected at {stage}: {message}"] + fha_warnings)

    budget_dict = budget_result.as_dict()
    summary = budget_result.summary
    status = "computed_extrapolation" if budget_result.extrapolation else "computed_in_domain"

    # ---- 6. loss breakdown -> thermal network -----------------------------
    losses = {
        "copper_foil_w": summary["copper_foil_loss_w"],
        "via_w": summary["via_loss_w"],
        "copper_bar_w": summary["copper_bar_loss_w"],
        "winding_total_w": math.fsum(
            [
                summary["copper_foil_loss_w"],
                summary["via_loss_w"],
                summary["copper_bar_loss_w"],
            ]
        ),
        "core_w": summary["core_loss_w"],
        "total_loss_w": summary["total_loss_w"],
    }
    thermal_result = evaluate_thermal_stack(
        losses, thermal_template, fixed_loss_temperature_c=temperature
    )

    # ---- 7. pipeline warnings (waveform / mapping / temperature mismatch) --
    warnings: list[str] = list(budget_result.warnings)
    warnings.extend(fha_warnings)
    warnings.append(
        "waveform mismatch: FHA currents are sinusoidal fundamental RMS phasors "
        f"(I_r_rms={fha_result.resonant_current_rms_a:.10g} A, "
        f"I_m_rms={fha_result.magnetizing_current_rms_a:.10g} A, "
        f"I_ac_rms={fha_result.ac_load_branch_current_rms_a:.10g} A, "
        f"I_secondary_winding_rms={fha_result.secondary_winding_current_rms_a:.10g} A); "
        "actual LLC tank/rectifier currents are non-sinusoidal and center-tapped secondary "
        "half-windings conduct on alternate half-cycles; Dowell 1-D and Steinmetz "
        "sinusoidal loss terms are approximations, not waveform-validated."
    )
    warnings.append(
        "Dowell foil stack currents are window-closing primary-referred signed RMS "
        f"currents (+/-I_r_rms={fha_result.resonant_current_rms_a:.10g} A); the center-tapped "
        f"secondary half-winding FHA RMS current ({fha_result.secondary_winding_current_rms_a:.10g} A) "
        "differs from I_r_rms, so secondary copper loss is not represented at its own FHA "
        "current in this illustrative balanced stack."
    )
    warnings.append(
        "post-hoc efficiency: eta = P_out/(P_out + P_loss) uses the ideal lossless FHA "
        f"output power P_out={fha_result.output_power_w:.10g} W; losses are not fed back "
        "into the tank operating point, FHA gain or output voltage."
    )
    warnings.append(
        f"core flux density B_pk={b_pk!r} T and core volume V_core={volume!r} m^3 are "
        f"explicit illustrative inputs (not derived from geometry); core loss uses record "
        f"{budget_result.core['record_id']!r} ({material}), a small-test-core reference fit "
        "without planar-core shape factor."
    )
    warnings.append(
        f"one-way thermal check: losses are evaluated at fixed uniform temperature_c="
        f"{temperature!r} C; the steady-state network at ambient "
        f"{thermal_result['node_temperatures_c']['ambient']!r} C "
        f"estimates winding {thermal_result['node_temperatures_c']['winding']!r} C and core "
        f"{thermal_result['node_temperatures_c']['core']!r} C; no electrothermal iteration "
        "is performed and thermal k values/areas are illustrative."
    )
    fixed_cmp = thermal_result["fixed_temperature_comparison"]
    warnings.append(
        f"temperature consistency: fixed loss temperature {temperature!r} C vs estimated "
        f"winding {fixed_cmp['winding_estimated_c']!r} C (delta {fixed_cmp['winding_delta_k']!r} K) "
        f"and core {fixed_cmp['core_estimated_c']!r} C (delta {fixed_cmp['core_delta_k']!r} K); "
        "copper rho(T) and core loss would change with the actual temperature and PC95 "
        "discrete temperatures are not interpolated."
    )
    if budget_result.extrapolation:
        warnings.append(
            "extrapolation: budget was computed with allow_extrapolation=True outside the "
            "declared core dataset domain; values are flagged extrapolated reference "
            "arithmetic, not valid design estimates."
        )
    max_temp = max(
        thermal_result["node_temperatures_c"]["winding"],
        thermal_result["node_temperatures_c"]["core"],
    )
    min_temp = min(
        thermal_result["node_temperatures_c"]["winding"],
        thermal_result["node_temperatures_c"]["core"],
    )
    if min_temp < -40.0 or max_temp > 200.0:
        warnings.append(
            f"thermal estimate range [{min_temp!r}, {max_temp!r}] C lies outside the copper "
            "implementation temperature bound [-40, 200] C used by rho(T); result is outside "
            "the intended temperature range."
        )

    # ---- 8. result checks ---------------------------------------------------
    k_values = [row["current_rms_a"] / row["width_m"] for row in resolved_loss_inputs["foil_layers"]]
    net_k = math.fsum(k_values)
    k_tol = max(1e-6, 1e-9 * max(1.0, math.fsum(abs(k) for k in k_values)))
    component_sum = math.fsum(
        [
            summary["copper_foil_loss_w"],
            summary["core_loss_w"],
            summary["via_loss_w"],
            summary["copper_bar_loss_w"],
        ]
    )
    base["budget"] = budget_dict
    base["thermal"] = thermal_result
    base["checks"] = {
        "foil_window_closed": bool(abs(net_k) <= k_tol),
        "foil_window_net_a_per_m": net_k,
        "budget_total_loss_equals_component_sum": bool(
            math.isclose(summary["total_loss_w"], component_sum, rel_tol=1e-12, abs_tol=0.0)
        ),
        "budget_output_power_equals_fha_output_power": bool(
            summary["output_power_w"] == fha_result.output_power_w
        ),
        "budget_efficiency_definition_consistent": bool(
            math.isclose(
                summary["efficiency"],
                summary["output_power_w"] / (summary["output_power_w"] + summary["total_loss_w"]),
                rel_tol=1e-12,
                abs_tol=0.0,
            )
        ),
        "thermal_boundary_heat_equals_total_loss": bool(
            math.isclose(
                thermal_result["network"]["boundary_heat_out_w"],
                summary["total_loss_w"],
                rel_tol=1e-9,
                abs_tol=1e-12,
            )
        ),
        "thermal_energy_residual_within_tolerance": bool(
            thermal_result["checks"]["energy_residual_within_tolerance"]
        ),
    }
    return _finish(status, warnings)
