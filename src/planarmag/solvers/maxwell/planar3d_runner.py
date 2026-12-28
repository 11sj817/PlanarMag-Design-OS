"""Maxwell 3D EddyCurrent planar multi-layer winding coupon runner (plan-first, dry-run only).

Scope
-----
A **research simplified coupon** made of stacked rectangular copper layers (2, 4 or
8) separated by dielectric gaps along z, prepared for the next-step PyAEDT 1.9 /
Maxwell 3D ``EddyCurrent`` study of planar winding layer orders such as 4P4S block
(``PPPPSSSS``) vs interleaved (``PSPSPSPS``).

It is explicitly NOT:

* a complete planar transformer (no magnetic core, no spiral turn-arounds, no
  end-windings, no vias, no substrate/insulation stack, no thermal model);
* a manufacturing, DRC, insulation-qualified or creepage/clearance-checked layout;
* a solver result.

Each copper layer is simplified to one of two honest coupon geometries:

* ``solid_plate`` - one equivalent solid rectangular copper plate per layer covering
  the outer footprint ``outer_length_m x outer_width_m``.  The recorded inner window
  is NOT cut out of the plate.
* ``strip_array`` - ``strips_per_layer`` identical parallel copper strip bars per
  layer (running along x, side by side along y, separated by a positive
  ``strip_gap_m`` and centred inside the outer footprint).  A strip array is a
  parallel-strip coupon, NOT a spiral; equal current sharing among the strips is
  prescribed, not solved.

Layer connections (series / parallel = 并绕) are represented electrically by the
prescribed per-layer currents derived from the layer sequence and ampere-turn
balance - the same convention as ``planarmag.winding.synthesis.to_foil_layers``.
Every copper layer / strip is a separate conducting body with its own current
terminal pair: no end-windings or vias connect the layers inside the model.

Status vocabulary (an unexecuted plan must never read like a solver result)
--------------------------------------------------------------------------
* ``UNVERIFIED_DRY_RUN`` - return value of :func:`run_planar3d_simulation` with
  ``execute=False`` (the default).  No ``ansys.aedt.core`` import, no AEDT session,
  no model build, no directory creation, no solve.
* ``UNVERIFIED_DRY_RUN_NOT_EXECUTED`` - status stored inside the written plan JSON.
* ``UNVERIFIED_NOT_EXECUTED`` - returned when ``execute=True``: the live AEDT path is
  a reserved, unimplemented scaffold in this revision, so no session is opened and
  nothing is built or solved.
* ``NOT_RELEASED`` - hardware release status, always.

Units: strict SI in configuration (m, S/m, Hz, A).  The geometry plan exposes mm
coordinates with explicit ``_mm`` suffixes for PyAEDT calls made after
``modeler.model_units = "mm"``.

PyAEDT API baseline
-------------------
Call names and kwargs follow the repository's verified PyAEDT 1.9.0 adapter
baseline (``Maxwell3d`` constructor, ``modeler.create_box``, ``modeler.create_region``,
``create_setup``, ``add_eddy_current_sweep``, ``save_project``, ``release_desktop``)
and the patterns already used by the live via3d runner (``materials.add_material``,
``material.conductivity``, ``eddy_effects_on``, ``assign_current``,
``mesh.assign_length_mesh``).  Nothing here proves that a live build or solve works
for this planar coupon on the installed AEDT version; the live path is deliberately
not implemented here.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from planarmag.analytical.conductor import skin_depth

PLAN_SCHEMA_VERSION = "maxwell_planar3d_plan_v1"
RESULT_SCHEMA_VERSION = "maxwell_planar3d_result_v1"
ARTIFACT_SCHEMA_VERSION = "maxwell_planar3d_artifact_v1"
PLAN_FILENAME = "maxwell_planar3d_plan.json"
ARTIFACT_FILENAME = "maxwell_planar3d_plan.json"
ARTIFACT_SIZE_LIMIT_BYTES = 100 * 1024

STATUS_DRY_RUN = "UNVERIFIED_DRY_RUN"
STATUS_DRY_RUN_PLAN = "UNVERIFIED_DRY_RUN_NOT_EXECUTED"
STATUS_EXECUTE_SCAFFOLD = "UNVERIFIED_NOT_EXECUTED"
HARDWARE_RELEASE_STATUS = "NOT_RELEASED"
SOLVER_LABEL = "Ansys Maxwell 3D EddyCurrent (PyAEDT)"
API_BASELINE_NOTE = (
    "Call signatures checked statically against PyAEDT 1.9.0 / ansys.aedt.core 1.9.0 and the "
    "repository adapter baseline; live AEDT 2026 R1 behavior for this planar3d coupon runner "
    "has NOT been validated (no session opened, no model built, no solve executed)."
)
MODEL_SCOPE = (
    "RESEARCH_SIMPLIFIED_PLANAR_WINDING_COPPER_COUPON_"
    "NOT_A_TRANSFORMER_NO_CORE_NO_MANUFACTURING_MODEL"
)

SUPPORTED_LAYER_COUNTS = (2, 4, 8)
GEOMETRY_MODES = ("solid_plate", "strip_array")
WINDING_CONNECTIONS = ("series", "parallel")
EXCITATION_MODES = ("series_current", "reverse_layers")
WINDING_SYMBOLS = ("P", "S")
RESERVED_NAMES = {"vacuum", "air", "copper", "region", "perfect conductor"}

MESH_OP_NAME = "Length_PlanarCopper"
REGION_NAME = "Region"
_AMPER_TURN_RTOL = 1.0e-6
_STEP_RTOL = 1.0e-9
_LEN_TOL_M = 1.0e-12
_VERSION_RE = re.compile(r"^\d{4}\.\d$")
_IDENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _to_mm(value_m: float) -> float:
    """Convert metres to a clean millimetre float for presentation/API calls."""
    return float(f"{value_m * 1e3:.12g}")


def _json_ready(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _json_ready(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_ready(v) for v in value]
    return value


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    """Write JSON beside the target then replace atomically. Never creates directories."""
    text = json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _hz_to_aedt_string(freq_hz: float) -> str:
    for scale, unit in ((1e9, "GHz"), (1e6, "MHz"), (1e3, "kHz"), (1.0, "Hz")):
        if freq_hz >= scale:
            return f"{freq_hz / scale:.12g}{unit}"
    return f"{freq_hz:.12g}Hz"


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------
def _require_ident(name: str, value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string, got {value!r}")
    if not _IDENT_RE.match(value):
        raise ValueError(f"{name} must match {_IDENT_RE.pattern!r}, got {value!r}")
    return value


def _require_positive_real(name: str, value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite real number, got {value!r}")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{name} must be finite, got {value!r}")
    if number <= 0.0:
        raise ValueError(f"{name} must be > 0, got {value!r}")
    return number


def _require_nonnegative_real(name: str, value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite real number, got {value!r}")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{name} must be finite, got {value!r}")
    if number < 0.0:
        raise ValueError(f"{name} must be >= 0, got {value!r}")
    return number


def _require_nonzero_real(name: str, value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite non-zero real number, got {value!r}")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{name} must be finite, got {value!r}")
    if number == 0.0:
        raise ValueError(f"{name} must be non-zero, got {value!r}")
    return number


def _require_int(name: str, value: Any, *, minimum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer, got {value!r}")
    if value < minimum:
        raise ValueError(f"{name} must be >= {minimum}, got {value!r}")
    return value


def _require_pair(name: str, value: Any) -> tuple[Any, Any]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence) or len(value) != 2:
        raise ValueError(f"{name} must be a sequence of exactly 2 entries (P, S), got {value!r}")
    return value[0], value[1]


def _normalize_connections(value: Any) -> tuple[str, str]:
    first, second = _require_pair("winding_connections", value)
    out: list[str] = []
    for idx, item in enumerate((first, second)):
        if not isinstance(item, str) or item not in WINDING_CONNECTIONS:
            raise ValueError(
                f"winding_connections[{idx}] must be one of {WINDING_CONNECTIONS}, got {item!r}"
            )
        out.append(item)
    return out[0], out[1]


def _normalize_turns_per_layer(value: Any) -> tuple[int, int]:
    first, second = _require_pair("turns_per_layer", value)
    out: list[int] = []
    for idx, item in enumerate((first, second)):
        if isinstance(item, bool) or not isinstance(item, int):
            raise ValueError(f"turns_per_layer[{idx}] must be an integer, got {item!r}")
        if item != 1:
            raise ValueError(
                f"turns_per_layer[{idx}] must be 1: this simplified planar coupon models one equivalent "
                f"conductor per layer; multi-turn spiral geometry is NOT represented (got {item!r})"
            )
        out.append(item)
    return out[0], out[1]


def _normalize_frequencies(value: Any) -> tuple[tuple[float, ...], float | None]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise ValueError(f"frequencies_hz must be a non-empty sequence of Hz values, got {value!r}")
    if len(value) == 0:
        raise ValueError("frequencies_hz must not be empty")
    freqs = tuple(_require_positive_real(f"frequencies_hz[{idx}]", item) for idx, item in enumerate(value))
    for idx in range(1, len(freqs)):
        if freqs[idx] <= freqs[idx - 1]:
            raise ValueError(f"frequencies_hz must be strictly increasing, got {list(freqs)}")
    step: float | None = None
    if len(freqs) > 1:
        step = (freqs[-1] - freqs[0]) / (len(freqs) - 1)
        for idx in range(len(freqs) - 1):
            delta = freqs[idx + 1] - freqs[idx]
            if not math.isclose(delta, step, rel_tol=_STEP_RTOL, abs_tol=0.0):
                raise ValueError(
                    "frequencies_hz must be uniformly spaced when more than one frequency is given "
                    f"(single LinearStep sweep limit), got {list(freqs)}"
                )
    return freqs, step


def _normalize_layer_sequence(value: Any, n_layers: int) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"layer_sequence must be a non-empty string of 'P'/'S' symbols, got {value!r}")
    if len(value) != n_layers:
        raise ValueError(
            f"layer_sequence {value!r} has {len(value)} symbol(s) but n_layers={n_layers}"
        )
    unknown = sorted({ch for ch in value if ch not in WINDING_SYMBOLS})
    if unknown:
        raise ValueError(
            f"layer_sequence {value!r} contains unknown symbol(s) {unknown}; allowed symbols: {WINDING_SYMBOLS}"
        )
    counts = {sym: value.count(sym) for sym in WINDING_SYMBOLS}
    if counts["P"] < 1 or counts["S"] < 1:
        raise ValueError(
            f"layer_sequence {value!r} must contain at least one 'P' and one 'S' layer "
            f"(two-winding transformer coupon), got P={counts['P']}, S={counts['S']}"
        )
    return value


def _normalize_reversed_layers(value: Any, n_layers: int) -> tuple[int, ...]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise ValueError(f"reversed_layers must be a sequence of 1-based layer indices, got {value!r}")
    items: list[int] = []
    for idx, item in enumerate(value):
        if isinstance(item, bool) or not isinstance(item, int):
            raise ValueError(f"reversed_layers[{idx}] must be an integer, got {item!r}")
        if item < 1 or item > n_layers:
            raise ValueError(f"reversed_layers[{idx}]={item} is outside 1..{n_layers}")
        items.append(item)
    if len(set(items)) != len(items):
        raise ValueError(f"reversed_layers must not contain duplicates, got {list(value)!r}")
    return tuple(sorted(items))


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class PlanarWinding3DConfig:
    """Strict SI configuration for a simplified multi-layer planar winding coupon.

    Stack (z axis, metres): layer 1 at the bottom (``z=0``), each following copper
    layer separated by ``dielectric_thickness_m`` of copper-to-copper gap::

        layer k: z in [k*(t_cu + t_diel), k*(t_cu + t_diel) + t_cu]

    Layer order
    -----------
    ``layer_sequence`` is a string of ``n_layers`` symbols from ``{"P", "S"}`` in
    bottom-to-top stack order (e.g. ``"PPPPSSSS"`` = 4P4S block, ``"PSPSPSPS"`` =
    4P4S interleaved).  Repeated symbols are successive copper layers of that
    winding (``P1, P2, ...``), identical to ``planarmag.winding.synthesis`` layer
    ids.  Each winding appears at least once.

    Excitation
    ----------
    ``winding_connections`` gives the connection of each winding (``"series"`` or
    ``"parallel"`` = 并绕).  Series layers carry the full winding current; parallel
    layers share the winding current equally (``I_w / n_layers_of_winding``), the
    same convention as ``to_foil_layers``.  ``primary_current_rms_a`` is the signed
    RMS primary terminal current; ``secondary_current_rms_a`` may be ``None``
    (derived from equal and opposite ampere-turns ``N_p*I_p + N_s*I_s = 0``) or an
    explicit signed value that must satisfy the same balance.

    ``excitation_mode`` is ``"series_current"`` (natural winding current signs per
    layer) or ``"reverse_layers"`` (``reversed_layers`` lists 1-based stack indices
    whose current direction is flipped relative to the winding current sign).  A
    reversed layer generally opens the 1-D closed magnetic window and is recorded
    as such; no Dowell 1-D comparison should be applied to it.

    Geometry
    --------
    ``outer_length_m`` (x) and ``outer_width_m`` (y) define the outer copper
    footprint.  ``inner_length_m`` / ``inner_width_m`` record the inner window
    opening (both zero, or both positive and smaller than the outer dimensions);
    the simplified coupon does NOT cut this window out of the copper.  With
    ``geometry_mode="solid_plate"`` each layer is one equivalent solid plate over
    the outer footprint; with ``"strip_array"`` each layer is ``strips_per_layer``
    parallel strip bars along x, each ``strip_width_m`` wide, separated by
    ``strip_gap_m`` (> 0 when more than one strip) and centred in y inside the outer
    width.  ``turns_per_layer`` must be ``(1, 1)``: multi-turn spirals are not
    represented.

    Frequencies must be positive, strictly increasing and uniformly spaced when
    more than one frequency is given (maps to one LinearStep sweep in the plan).
    """

    # Identification / solver options
    project_name: str = "pmdos_planar3d_coupon"
    design_name: str = "planar3d_coupon_EC"
    setup_name: str = "Setup_EC_planar3d"
    solution_type: str = "EddyCurrent"
    aedt_version: str | None = None
    non_graphical: bool = True

    # Layer stack / winding layout
    n_layers: int = 8
    layer_sequence: str = "PPPPSSSS"
    winding_connections: tuple[str, str] = ("series", "series")
    turns_per_layer: tuple[int, int] = (1, 1)
    primary_current_rms_a: float = 10.0
    secondary_current_rms_a: float | None = None
    excitation_mode: str = "series_current"
    reversed_layers: tuple[int, ...] = ()

    # Geometry (SI metres)
    geometry_mode: str = "solid_plate"
    copper_thickness_m: float = 70.0e-6
    dielectric_thickness_m: float = 100.0e-6
    outer_length_m: float = 20.0e-3
    outer_width_m: float = 10.0e-3
    inner_length_m: float = 10.0e-3
    inner_width_m: float = 2.0e-3
    strips_per_layer: int = 1
    strip_width_m: float | None = None
    strip_gap_m: float | None = None

    # Material / operating point
    copper_material_name: str = "copper_planar3d"
    copper_conductivity_s_per_m: float = 58.0e6
    frequencies_hz: tuple[float, ...] = (100.0e3, 200.0e3, 300.0e3, 400.0e3)

    # Mesh / region / setup configuration
    maximum_passes: int = 12
    minimum_passes: int = 1
    percent_error: float = 1.0
    region_padding_percent: float = 100.0
    mesh_max_length_m: float | None = None
    mesh_max_elements: int | None = None
    cores: int | None = None

    def __post_init__(self) -> None:
        # --- identifiers / solver options ---
        _require_ident("project_name", self.project_name)
        _require_ident("design_name", self.design_name)
        _require_ident("setup_name", self.setup_name)
        _require_ident("copper_material_name", self.copper_material_name)
        if self.copper_material_name.casefold() in RESERVED_NAMES:
            raise ValueError(
                "copper_material_name must be a custom project material name, not "
                f"{self.copper_material_name!r}"
            )
        if self.solution_type != "EddyCurrent":
            raise ValueError(
                f"solution_type must be 'EddyCurrent' for a real 3D EddyCurrent solve, got {self.solution_type!r}"
            )
        if self.aedt_version is not None:
            if not isinstance(self.aedt_version, str) or not _VERSION_RE.match(self.aedt_version):
                raise ValueError(f"aedt_version must look like '2026.1' or be None, got {self.aedt_version!r}")
        if not isinstance(self.non_graphical, bool) or self.non_graphical is not True:
            raise ValueError("non_graphical must be True; interactive/GUI AEDT runs are not supported")

        # --- layer count / sequence ---
        n_layers = _require_int("n_layers", self.n_layers, minimum=1)
        if n_layers not in SUPPORTED_LAYER_COUNTS:
            raise ValueError(
                f"n_layers must be one of {SUPPORTED_LAYER_COUNTS} (supported planar coupon stack sizes), "
                f"got {n_layers}"
            )
        object.__setattr__(self, "n_layers", n_layers)
        layer_sequence = _normalize_layer_sequence(self.layer_sequence, n_layers)
        object.__setattr__(self, "layer_sequence", layer_sequence)

        counts = {"P": layer_sequence.count("P"), "S": layer_sequence.count("S")}
        layer_ids: list[str] = []
        local_indices: list[int] = []
        local_counter = {"P": 0, "S": 0}
        for symbol in layer_sequence:
            local_counter[symbol] += 1
            local_indices.append(local_counter[symbol])
            layer_ids.append(f"{symbol}{local_counter[symbol]}")

        # --- connections / turns ---
        connections = _normalize_connections(self.winding_connections)
        object.__setattr__(self, "winding_connections", connections)
        turns = _normalize_turns_per_layer(self.turns_per_layer)
        object.__setattr__(self, "turns_per_layer", turns)

        def total_turns(symbol: str) -> int:
            index = 0 if symbol == "P" else 1
            if connections[index] == "series":
                return counts[symbol] * turns[index]
            return turns[index]

        n_p_total = total_turns("P")
        n_s_total = total_turns("S")

        # --- winding currents / ampere-turn balance ---
        primary_current = _require_nonzero_real("primary_current_rms_a", self.primary_current_rms_a)
        object.__setattr__(self, "primary_current_rms_a", primary_current)
        if self.secondary_current_rms_a is None:
            secondary_current = -(n_p_total * primary_current) / n_s_total
            secondary_source = "derived_from_ampere_turn_balance"
        else:
            secondary_current = _require_nonzero_real("secondary_current_rms_a", self.secondary_current_rms_a)
            residual = n_p_total * primary_current + n_s_total * secondary_current
            scale = abs(n_p_total * primary_current) + abs(n_s_total * secondary_current)
            if abs(residual) > max(1e-12, _AMPER_TURN_RTOL * scale):
                raise ValueError(
                    "winding currents do not satisfy ampere-turn balance N_p*I_p + N_s*I_s = 0: "
                    f"N_p={n_p_total}, I_p={primary_current}, N_s={n_s_total}, I_s={secondary_current}, "
                    f"residual={residual} A-turns (relative tolerance {_AMPER_TURN_RTOL})"
                )
            secondary_source = "explicit_checked_against_ampere_turn_balance"
        object.__setattr__(self, "secondary_current_rms_a", secondary_current)
        winding_currents = {"P": primary_current, "S": secondary_current}

        # --- frequency list ---
        frequencies, frequency_step = _normalize_frequencies(self.frequencies_hz)
        object.__setattr__(self, "frequencies_hz", frequencies)

        # --- thicknesses / outer + inner dimensions ---
        copper_t = _require_positive_real("copper_thickness_m", self.copper_thickness_m)
        dielectric_t = _require_positive_real("dielectric_thickness_m", self.dielectric_thickness_m)
        object.__setattr__(self, "copper_thickness_m", copper_t)
        object.__setattr__(self, "dielectric_thickness_m", dielectric_t)

        outer_length = _require_positive_real("outer_length_m", self.outer_length_m)
        outer_width = _require_positive_real("outer_width_m", self.outer_width_m)
        inner_length = _require_nonnegative_real("inner_length_m", self.inner_length_m)
        inner_width = _require_nonnegative_real("inner_width_m", self.inner_width_m)
        if inner_length >= outer_length:
            raise ValueError(
                f"inner_length_m ({inner_length}) must be < outer_length_m ({outer_length})"
            )
        if inner_width >= outer_width:
            raise ValueError(f"inner_width_m ({inner_width}) must be < outer_width_m ({outer_width})")
        if (inner_length == 0.0) != (inner_width == 0.0):
            raise ValueError(
                "inner window must be either fully unset (inner_length_m == inner_width_m == 0) or a "
                f"proper rectangle; got inner_length_m={inner_length}, inner_width_m={inner_width}"
            )
        object.__setattr__(self, "outer_length_m", outer_length)
        object.__setattr__(self, "outer_width_m", outer_width)
        object.__setattr__(self, "inner_length_m", inner_length)
        object.__setattr__(self, "inner_width_m", inner_width)

        # --- copper pattern: solid plate or strip array ---
        if not isinstance(self.geometry_mode, str) or self.geometry_mode not in GEOMETRY_MODES:
            raise ValueError(f"geometry_mode must be one of {GEOMETRY_MODES}, got {self.geometry_mode!r}")
        strips = _require_int("strips_per_layer", self.strips_per_layer, minimum=1)
        if self.geometry_mode == "solid_plate":
            if strips != 1:
                raise ValueError(
                    f"strips_per_layer must be 1 when geometry_mode='solid_plate', got {strips}"
                )
            if self.strip_width_m is not None or self.strip_gap_m is not None:
                raise ValueError(
                    "strip_width_m and strip_gap_m must be None when geometry_mode='solid_plate'"
                )
            strip_width: float | None = None
            strip_gap: float | None = None
            effective_copper_width = outer_width
        else:
            if self.strip_width_m is None or self.strip_gap_m is None:
                raise ValueError(
                    "strip_width_m and strip_gap_m are required when geometry_mode='strip_array'"
                )
            strip_width = _require_positive_real("strip_width_m", self.strip_width_m)
            strip_gap = _require_nonnegative_real("strip_gap_m", self.strip_gap_m)
            if strips > 1 and strip_gap <= 0.0:
                raise ValueError(
                    "strip_gap_m must be > 0 when strips_per_layer > 1 so copper strips neither "
                    f"overlap nor touch (got strips_per_layer={strips}, strip_gap_m={strip_gap})"
                )
            total_width = strips * strip_width + (strips - 1) * strip_gap
            if total_width > outer_width + _LEN_TOL_M:
                raise ValueError(
                    f"strip array width {total_width} m ({strips} strips x {strip_width} m + "
                    f"{strips - 1} gaps x {strip_gap} m) exceeds outer_width_m ({outer_width} m)"
                )
            object.__setattr__(self, "strip_width_m", strip_width)
            object.__setattr__(self, "strip_gap_m", strip_gap)
            effective_copper_width = total_width
        object.__setattr__(self, "strips_per_layer", strips)

        # --- excitation mode / reversed layers ---
        if not isinstance(self.excitation_mode, str) or self.excitation_mode not in EXCITATION_MODES:
            raise ValueError(f"excitation_mode must be one of {EXCITATION_MODES}, got {self.excitation_mode!r}")
        reversed_layers = _normalize_reversed_layers(self.reversed_layers, n_layers)
        if self.excitation_mode == "series_current" and reversed_layers:
            raise ValueError(
                "reversed_layers must be empty when excitation_mode='series_current'; "
                "use excitation_mode='reverse_layers' to flip specific layer current directions"
            )
        if self.excitation_mode == "reverse_layers" and not reversed_layers:
            raise ValueError(
                "reversed_layers must list at least one 1-based layer index when "
                "excitation_mode='reverse_layers'"
            )
        object.__setattr__(self, "reversed_layers", reversed_layers)

        # --- per-layer currents (same convention as winding synthesis to_foil_layers) ---
        layer_magnitudes: list[float] = []
        layer_signs: list[int] = []
        for order_index, symbol in enumerate(layer_sequence):
            connection_index = 0 if symbol == "P" else 1
            divisor = counts[symbol] if connections[connection_index] == "parallel" else 1
            magnitude = abs(winding_currents[symbol]) / divisor
            sign = 1 if winding_currents[symbol] > 0.0 else -1
            if (order_index + 1) in reversed_layers:
                sign = -sign
            layer_magnitudes.append(magnitude)
            layer_signs.append(sign)
        layer_signed = tuple(sign * mag for sign, mag in zip(layer_signs, layer_magnitudes))
        net_layer_current = sum(layer_signed)
        abs_scale = sum(abs(value) for value in layer_signed)
        window_closed = abs(net_layer_current) <= max(1e-12, 1e-9 * abs_scale)
        ampere_turns = n_p_total * primary_current + n_s_total * secondary_current

        # --- material ---
        conductivity = _require_positive_real("copper_conductivity_s_per_m", self.copper_conductivity_s_per_m)
        object.__setattr__(self, "copper_conductivity_s_per_m", conductivity)

        # --- mesh / region / setup ---
        max_passes = _require_int("maximum_passes", self.maximum_passes, minimum=1)
        min_passes = _require_int("minimum_passes", self.minimum_passes, minimum=1)
        if min_passes > max_passes:
            raise ValueError(f"minimum_passes ({min_passes}) must be <= maximum_passes ({max_passes})")
        pct = _require_positive_real("percent_error", self.percent_error)
        if pct > 50.0:
            raise ValueError(f"percent_error must be in (0, 50], got {pct}")
        object.__setattr__(self, "percent_error", pct)
        padding = _require_positive_real("region_padding_percent", self.region_padding_percent)
        if padding > 1000.0:
            raise ValueError(f"region_padding_percent must be in (0, 1000], got {padding}")
        object.__setattr__(self, "region_padding_percent", padding)
        if self.mesh_max_length_m is not None:
            object.__setattr__(
                self, "mesh_max_length_m", _require_positive_real("mesh_max_length_m", self.mesh_max_length_m)
            )
        if self.mesh_max_elements is not None:
            object.__setattr__(
                self, "mesh_max_elements", _require_int("mesh_max_elements", self.mesh_max_elements, minimum=1)
            )
        if self.cores is not None:
            object.__setattr__(self, "cores", _require_int("cores", self.cores, minimum=1))

        # --- derived attributes (computed, never solver results) ---
        stack_height = n_layers * copper_t + (n_layers - 1) * dielectric_t
        object.__setattr__(self, "layer_ids", tuple(layer_ids))
        object.__setattr__(self, "layer_local_indices", tuple(local_indices))
        object.__setattr__(self, "n_primary_layers", counts["P"])
        object.__setattr__(self, "n_secondary_layers", counts["S"])
        object.__setattr__(self, "primary_total_turns", n_p_total)
        object.__setattr__(self, "secondary_total_turns", n_s_total)
        object.__setattr__(self, "secondary_current_source", secondary_source)
        object.__setattr__(self, "ampere_turn_balance_a_turns", ampere_turns)
        object.__setattr__(self, "layer_current_magnitudes_a", tuple(layer_magnitudes))
        object.__setattr__(self, "layer_current_signs", tuple(layer_signs))
        object.__setattr__(self, "layer_signed_currents_a", layer_signed)
        object.__setattr__(self, "net_layer_current_a", net_layer_current)
        object.__setattr__(self, "magnetic_window_closed_1d", bool(window_closed))
        object.__setattr__(self, "stack_height_m", stack_height)
        object.__setattr__(self, "layer_pitch_m", copper_t + dielectric_t)
        object.__setattr__(self, "frequency_step_hz", frequency_step)
        object.__setattr__(self, "effective_copper_width_m", effective_copper_width)

    # -- presentation / derived properties ----------------------------------
    @property
    def frequencies_khz(self) -> list[float]:
        return [value * 1.0e-3 for value in self.frequencies_hz]

    @property
    def stack_height_mm(self) -> float:
        return self.stack_height_m * 1.0e3

    @property
    def rho_ohm_m(self) -> float:
        return 1.0 / self.copper_conductivity_s_per_m

    @property
    def layer_winding_symbols(self) -> tuple[str, ...]:
        return tuple(self.layer_sequence)

    def live_region_pad_mm(self) -> list[float]:
        """Padding list ``[+X, -X, +Y, -Y, +Z, -Z]`` in mm for the live Region intent.

        External current terminals must border the problem region, so +/-X padding
        is clamped to 0 (the copper x faces are at x=0 and x=outer_length).  +/-Y and
        +/-Z use an Absolute Offset equal to ``region_padding_percent`` of half the
        largest coupon span.
        """
        span_mm = max(_to_mm(self.outer_length_m), _to_mm(self.outer_width_m), _to_mm(self.stack_height_m))
        pad = float(f"{0.5 * span_mm * self.region_padding_percent / 100.0:.12g}")
        return [0.0, 0.0, pad, pad, pad, pad]

    # -- serialization ------------------------------------------------------
    def to_dict(self) -> dict[str, Any]:
        """JSON-ready dict of the declared configuration fields (SI units)."""
        data = asdict(self)
        data["winding_connections"] = list(self.winding_connections)
        data["turns_per_layer"] = list(self.turns_per_layer)
        data["reversed_layers"] = list(self.reversed_layers)
        data["frequencies_hz"] = list(self.frequencies_hz)
        return _json_ready(data)

    # -- geometry -----------------------------------------------------------
    def layer_boxes(self) -> list[dict[str, Any]]:
        """Return every copper box (1 per layer for solid_plate, N strips otherwise)."""
        boxes: list[dict[str, Any]] = []
        n_strips = 1 if self.geometry_mode == "solid_plate" else self.strips_per_layer
        if self.geometry_mode == "solid_plate":
            box_width = self.outer_width_m
            gap = None
            y_start = 0.0
        else:
            assert self.strip_width_m is not None and self.strip_gap_m is not None
            box_width = self.strip_width_m
            gap = self.strip_gap_m
            total_width = n_strips * box_width + (n_strips - 1) * gap
            y_start = 0.5 * (self.outer_width_m - total_width)
        for index in range(self.n_layers):
            z_bottom = index * self.layer_pitch_m
            z_top = z_bottom + self.copper_thickness_m
            layer_id = self.layer_ids[index]
            symbol = self.layer_sequence[index]
            layer_magnitude = self.layer_current_magnitudes_a[index]
            layer_sign = self.layer_current_signs[index]
            for strip_index in range(1, n_strips + 1):
                y0 = y_start + (strip_index - 1) * (box_width + (gap or 0.0))
                if self.geometry_mode == "solid_plate":
                    object_name = f"layer_{index + 1:02d}_{layer_id}"
                    role = f"layer {index + 1} ({layer_id}) equivalent solid copper plate"
                else:
                    object_name = f"layer_{index + 1:02d}_{layer_id}_s{strip_index:02d}"
                    role = (
                        f"layer {index + 1} ({layer_id}) copper strip {strip_index}/{n_strips} "
                        "(parallel strip-array coupon, not a spiral)"
                    )
                origin_m = [0.0, y0, z_bottom]
                sizes_m = [self.outer_length_m, box_width, self.copper_thickness_m]
                strip_current = layer_magnitude / n_strips
                boxes.append(
                    {
                        "object_name": object_name,
                        "material": self.copper_material_name,
                        "role": role,
                        "layer_index": index + 1,
                        "layer_id": layer_id,
                        "winding_symbol": symbol,
                        "winding_local_index": self.layer_local_indices[index],
                        "strip_index": strip_index,
                        "strip_count": n_strips,
                        "origin_m": origin_m,
                        "sizes_m": sizes_m,
                        "origin_mm": [_to_mm(v) for v in origin_m],
                        "sizes_mm": [_to_mm(v) for v in sizes_m],
                        "z_bottom_m": z_bottom,
                        "z_top_m": z_top,
                        "current_sign": layer_sign,
                        "current_rms_magnitude_a": strip_current,
                        "current_rms_signed_a": layer_sign * strip_current,
                        "layer_current_rms_magnitude_a": layer_magnitude,
                        "layer_current_rms_signed_a": layer_sign * layer_magnitude,
                    }
                )
        return boxes

    def layer_records(self) -> list[dict[str, Any]]:
        """Per-layer stack summary (z ranges, gaps, currents, box names) in m and mm."""
        boxes = self.layer_boxes()
        records: list[dict[str, Any]] = []
        for index in range(self.n_layers):
            layer_boxes = [b for b in boxes if b["layer_index"] == index + 1]
            first = layer_boxes[0]
            z_bottom = first["z_bottom_m"]
            z_top = first["z_top_m"]
            gap = self.dielectric_thickness_m if index < self.n_layers - 1 else None
            area_m2 = self.effective_copper_width_m * self.copper_thickness_m
            records.append(
                {
                    "order_index": index,
                    "layer_index": index + 1,
                    "layer_id": self.layer_ids[index],
                    "winding_symbol": self.layer_sequence[index],
                    "winding_local_index": self.layer_local_indices[index],
                    "z_bottom_m": z_bottom,
                    "z_top_m": z_top,
                    "z_bottom_mm": _to_mm(z_bottom),
                    "z_top_mm": _to_mm(z_top),
                    "gap_to_next_m": gap,
                    "gap_to_next_mm": None if gap is None else _to_mm(gap),
                    "current_sign": self.layer_current_signs[index],
                    "layer_current_rms_magnitude_a": self.layer_current_magnitudes_a[index],
                    "layer_current_rms_signed_a": self.layer_signed_currents_a[index],
                    "box_count": len(layer_boxes),
                    "box_names": [b["object_name"] for b in layer_boxes],
                    "box_width_mm": first["sizes_mm"][1],
                    "box_length_mm": first["sizes_mm"][0],
                    "strip_centers_y_mm": (
                        [_to_mm(b["origin_m"][1] + b["sizes_m"][1] / 2.0) for b in layer_boxes]
                        if self.geometry_mode == "strip_array"
                        else None
                    ),
                    "average_current_density_a_per_mm2": (
                        self.layer_current_magnitudes_a[index] / area_m2 * 1.0e-6
                    ),
                }
            )
        return records

    def non_overlap_check(self) -> dict[str, Any]:
        """Defense-in-depth pairwise AABB separation check for all copper boxes."""
        boxes = self.layer_boxes()
        violations: list[dict[str, Any]] = []
        checked = 0
        for i in range(len(boxes)):
            for k in range(i + 1, len(boxes)):
                checked += 1
                a, b = boxes[i], boxes[k]
                gaps: list[float] = []
                for axis in range(3):
                    a0, a1 = a["origin_m"][axis], a["origin_m"][axis] + a["sizes_m"][axis]
                    b0, b1 = b["origin_m"][axis], b["origin_m"][axis] + b["sizes_m"][axis]
                    gaps.append(max(b0 - a1, a0 - b1))
                if not any(gap > _LEN_TOL_M for gap in gaps):
                    violations.append(
                        {"objects": [a["object_name"], b["object_name"]], "axis_gaps_m": gaps}
                    )
        z_intervals = [
            [record["layer_index"], record["z_bottom_m"], record["z_top_m"], record["gap_to_next_m"]]
            for record in self.layer_records()
        ]
        return {
            "ok": not violations,
            "checked_pairs": checked,
            "object_count": len(boxes),
            "violations": violations,
            "min_layer_copper_gap_m": self.dielectric_thickness_m,
            "min_strip_gap_m": self.strip_gap_m if self.geometry_mode == "strip_array" else None,
            "layer_z_intervals_columns": ["layer_index", "z_bottom_m", "z_top_m", "gap_to_next_m"],
            "layer_z_intervals": z_intervals,
            "note": (
                "Copper layers are strictly separated in z by dielectric_thickness_m > 0; "
                "strip-array bars are separated along y by strip_gap_m > 0 when >1 strip."
            ),
        }

    def terminal_descriptors(self) -> list[dict[str, Any]]:
        """Per-box current terminal face descriptors (2 per copper box, face ids unresolved)."""
        descriptors: list[dict[str, Any]] = []
        for box in self.layer_boxes():
            x_min = box["origin_m"][0]
            x_max = x_min + box["sizes_m"][0]
            y_center = box["origin_m"][1] + box["sizes_m"][1] / 2.0
            z_center = box["origin_m"][2] + box["sizes_m"][2] / 2.0
            area = box["sizes_m"][1] * box["sizes_m"][2]
            if box["current_sign"] > 0:
                in_plane, in_coord, out_plane, out_coord = "x_min", x_min, "x_max", x_max
            else:
                in_plane, in_coord, out_plane, out_coord = "x_max", x_max, "x_min", x_min
            for terminal, role, plane, coord, swap in (
                ("terminal_in", "current_in", in_plane, in_coord, False),
                ("terminal_out", "current_out", out_plane, out_coord, True),
            ):
                name = f"I_{box['object_name']}_{'in' if role == 'current_in' else 'out'}"
                descriptors.append(
                    {
                        "name": name,
                        "terminal": terminal,
                        "role": role,
                        "object_name": box["object_name"],
                        "layer_index": box["layer_index"],
                        "layer_id": box["layer_id"],
                        "strip_index": box["strip_index"],
                        "axis": "x",
                        "plane": plane,
                        "coordinate_m": coord,
                        "coordinate_mm": _to_mm(coord),
                        "normal_outward": [-1, 0, 0] if plane == "x_min" else [1, 0, 0],
                        "selector": f"{box['object_name']}:{plane}",
                        "expected_face_center_mm": [_to_mm(coord), _to_mm(y_center), _to_mm(z_center)],
                        "expected_area_m2": area,
                        "expected_area_mm2": area * 1.0e6,
                        "amplitude_a": box["current_rms_magnitude_a"],
                        "swap_direction": swap,
                        "current_sign": box["current_sign"],
                        "face_id_resolved": False,
                    }
                )
        return descriptors

    def dc_reference(self) -> dict[str, Any]:
        """L0 ideal-rectangle DC reference (NOT an AC/eddy-current loss result)."""
        rho = self.rho_ohm_m
        n_boxes = 1 if self.geometry_mode == "solid_plate" else self.strips_per_layer
        box_width = self.outer_width_m if self.geometry_mode == "solid_plate" else float(self.strip_width_m)  # type: ignore[arg-type]
        single_box_r = rho * self.outer_length_m / (box_width * self.copper_thickness_m)
        layer_r = single_box_r / n_boxes
        layers: list[dict[str, Any]] = []
        total_loss = 0.0
        for index in range(self.n_layers):
            current = self.layer_current_magnitudes_a[index]
            loss = current * current * layer_r
            total_loss += loss
            layers.append(
                {
                    "layer_index": index + 1,
                    "layer_id": self.layer_ids[index],
                    "layer_current_rms_magnitude_a": current,
                    "layer_equivalent_dc_resistance_ohm": layer_r,
                    "layer_dc_reference_loss_w": loss,
                }
            )
        return {
            "model": "ideal_rectangular_conductor R = rho*L/(w*t), parallel strips share equally",
            "rho_ohm_m": rho,
            "box_count_per_layer": n_boxes,
            "single_box_dc_resistance_ohm": single_box_r,
            "layer_equivalent_dc_resistance_ohm": layer_r,
            "total_dc_reference_loss_w": total_loss,
            "layers": layers,
            "note": (
                "L0 DC reference only (20 degC-like constant conductivity, no temperature dependence): "
                "NOT an AC/eddy-current loss result and NOT a solver output. Ignores skin/proximity "
                "effects, end effects, vias, core and manufacturing tolerances."
            ),
        }

    # -- PyAEDT plan (never executed) --------------------------------------
    def to_geometry_plan(self) -> dict[str, Any]:
        """Return the config-only PyAEDT 1.9 geometry / excitation / setup plan.

        Every operation entry has ``executed=False``; the plan contains no solve
        call at all (``solve_included_in_plan=False``).  Lengths in ``kwargs`` are
        millimetres because ``modeler.model_units='mm'``; SI values stay in
        ``si_geometry`` / ``config``.  Face ids are never fabricated: terminal face
        ids must be resolved at runtime from ``expected_face_center_mm``.
        """
        mm = _to_mm
        boxes = self.layer_boxes()
        terminals = self.terminal_descriptors()
        object_names = [b["object_name"] for b in boxes]
        live_pad_mm = self.live_region_pad_mm()
        setup_freq = _hz_to_aedt_string(self.frequencies_hz[0])
        rho = self.rho_ohm_m

        operations: list[dict[str, Any]] = []

        def push(operation: dict[str, Any]) -> None:
            entry: dict[str, Any] = {"order": len(operations) + 1, "executed": False}
            entry.update(operation)
            operations.append(entry)

        push(
            {
                "op": "construct",
                "target": "ansys.aedt.core.Maxwell3d",
                "kwargs": {
                    "project": self.project_name,
                    "design": self.design_name,
                    "solution_type": "EddyCurrent",
                    "version": self.aedt_version,
                    "non_graphical": True,
                    "new_desktop": True,
                    "close_on_exit": True,
                },
                "api_baseline_status": "adapter_baseline",
            }
        )
        push(
            {
                "op": "set_attribute",
                "target": "m3d.modeler.model_units",
                "value": "mm",
                "api_baseline_status": "property_assignment",
            }
        )
        push(
            {
                "op": "call",
                "target": "m3d.materials.add_material",
                "kwargs": {"name": self.copper_material_name},
                "api_baseline_status": "via3d_runner_pattern",
            }
        )
        push(
            {
                "op": "set_attribute",
                "target": "material.conductivity",
                "value": self.copper_conductivity_s_per_m,
                "unit": "S/m",
                "api_baseline_status": "via3d_runner_pattern",
            }
        )
        push(
            {
                "op": "call",
                "target": "material.update",
                "kwargs": {},
                "api_baseline_status": "via3d_runner_pattern",
            }
        )
        for box in boxes:
            push(
                {
                    "op": "call",
                    "target": "m3d.modeler.create_box",
                    "object_name": box["object_name"],
                    "length_unit": "mm",
                    "kwargs": {
                        "origin": box["origin_mm"],
                        "sizes": box["sizes_mm"],
                        "name": box["object_name"],
                        "material": self.copper_material_name,
                    },
                    "api_baseline_status": "adapter_baseline",
                }
            )
        region_kwargs = {
            "pad_value": self.region_padding_percent,
            "pad_type": "Percentage Offset",
            "name": REGION_NAME,
        }
        live_region_kwargs = {
            "pad_value": list(live_pad_mm),
            "pad_type": "Absolute Offset",
            "name": REGION_NAME,
        }
        push(
            {
                "op": "call",
                "target": "m3d.modeler.create_region",
                "kwargs": region_kwargs,
                "live_kwargs": live_region_kwargs,
                "api_baseline_status": "adapter_baseline",
            }
        )
        push(
            {
                "op": "call",
                "target": "m3d.eddy_effects_on",
                "kwargs": {
                    "assignment": list(object_names),
                    "enable_eddy_effects": True,
                    "enable_displacement_current": False,
                },
                "api_baseline_status": "via3d_runner_pattern",
            }
        )
        plan_terminals = [
            {
                "name": terminal["name"],
                "role": terminal["role"],
                "object_name": terminal["object_name"],
                "layer_id": terminal["layer_id"],
                "plane": terminal["plane"],
                "expected_face_center_mm": terminal["expected_face_center_mm"],
                "expected_area_m2": terminal["expected_area_m2"],
                "amplitude_a": terminal["amplitude_a"],
                "swap_direction": terminal["swap_direction"],
                "face_id_resolved": False,
            }
            for terminal in terminals
        ]
        for terminal in plan_terminals:
            push(
                {
                    "op": "call",
                    "target": "m3d.assign_current",
                    "terminal": terminal["name"],
                    "object_name": terminal["object_name"],
                    "role": terminal["role"],
                    "kwargs": {
                        "face_id": "<runtime-resolved id; see excitation_plan.terminals>",
                        "amplitude": terminal["amplitude_a"],
                        "phase": "0deg",
                        "solid": True,
                        "swap_direction": terminal["swap_direction"],
                        "name": terminal["name"],
                    },
                    "api_baseline_status": "via3d_runner_pattern",
                }
            )

        length_mesh_plan: dict[str, Any] | None = None
        if self.mesh_max_length_m is not None or self.mesh_max_elements is not None:
            mesh_kwargs = {
                "assignment": list(object_names),
                "inside_selection": True,
                "maximum_length": (
                    None
                    if self.mesh_max_length_m is None
                    else f"{mm(self.mesh_max_length_m):.12g}mm"
                ),
                "maximum_elements": self.mesh_max_elements,
                "name": MESH_OP_NAME,
            }
            length_mesh_plan = {
                "target": "m3d.mesh.assign_length_mesh",
                "kwargs": mesh_kwargs,
                "api_baseline_status": "via3d_runner_pattern",
            }
            push(
                {
                    "op": "call",
                    "target": "m3d.mesh.assign_length_mesh",
                    "kwargs": dict(mesh_kwargs),
                    "api_baseline_status": "via3d_runner_pattern",
                }
            )

        setup_kwargs = {"name": self.setup_name, "setup_type": "EddyCurrent"}
        setup_props = {
            "Frequency": setup_freq,
            "MaximumPasses": self.maximum_passes,
            "MinimumPasses": self.minimum_passes,
            "PercentError": self.percent_error,
        }
        push(
            {
                "op": "call",
                "target": "m3d.create_setup",
                "kwargs": dict(setup_kwargs),
                "api_baseline_status": "adapter_baseline",
            }
        )
        push(
            {
                "op": "set_attributes",
                "target": "setup.props",
                "values": dict(setup_props),
                "api_baseline_status": "via3d_runner_pattern",
            }
        )
        push(
            {
                "op": "call",
                "target": "setup.update",
                "kwargs": {},
                "api_baseline_status": "via3d_runner_pattern",
            }
        )
        sweep_plan: dict[str, Any] | None = None
        if len(self.frequencies_hz) > 1:
            sweep_kwargs = {
                "sweep_type": "LinearStep",
                "start_frequency": self.frequencies_hz[0],
                "stop_frequency": self.frequencies_hz[-1],
                "step_size": self.frequency_step_hz,
                "units": "Hz",
                "clear": True,
                "save_all_fields": False,
            }
            sweep_plan = {
                "target": "setup.add_eddy_current_sweep",
                "kwargs": sweep_kwargs,
                "expected_points_hz": list(self.frequencies_hz),
                "api_baseline_status": "adapter_baseline",
            }
            push(
                {
                    "op": "call",
                    "target": "setup.add_eddy_current_sweep",
                    "kwargs": dict(sweep_kwargs),
                    "expected_points_hz": list(self.frequencies_hz),
                    "api_baseline_status": "adapter_baseline",
                }
            )
        push(
            {
                "op": "call",
                "target": "m3d.save_project",
                "kwargs": {"file_name": f"<workdir>/{self.project_name}.aedt", "overwrite": True},
                "api_baseline_status": "adapter_baseline",
            }
        )
        push(
            {
                "op": "call",
                "target": "m3d.release_desktop",
                "kwargs": {"close_projects": True, "close_desktop": True},
                "always_in_finally": True,
                "api_baseline_status": "adapter_baseline",
            }
        )

        operation_counts: dict[str, int] = {}
        for operation in operations:
            target = operation["target"]
            operation_counts[target] = operation_counts.get(target, 0) + 1

        n_boxes = 1 if self.geometry_mode == "solid_plate" else self.strips_per_layer
        model_note = (
            "Equivalent solid copper plate per layer covering the outer footprint "
            f"({mm(self.outer_length_m):.12g} mm x {mm(self.outer_width_m):.12g} mm); the recorded inner "
            "window is NOT cut out; spiral turns, vias and end-windings are not represented."
            if self.geometry_mode == "solid_plate"
            else (
                f"Each layer is {self.strips_per_layer} parallel copper strip bars along x "
                f"({mm(float(self.strip_width_m)):.12g} mm wide, gap {mm(float(self.strip_gap_m)):.12g} mm) "
                "centred in the outer footprint; this is a parallel-strip coupon, NOT a spiral, and "
                "equal current sharing among strips is assumed."
            )
        )
        limits = [
            "Research simplified coupon only: stacked rectangular copper layers with dielectric gaps; NOT a complete planar transformer, NOT a magnetic core and NOT a PCB/manufacturing model.",
            model_note,
            "No core material/window, magnetizing inductance, core loss, dielectric loss, thermal model, insulation/creepage qualification, DRC or tolerance model.",
            "Layers are separate conducting bodies; series/parallel winding connections are represented only by prescribed per-layer currents from ampere-turn balance; no vias or end-windings and no current-sharing solve.",
            "Plan only: no AEDT session, no geometry built, no mesh applied and no field solve executed; nothing here is a solver result.",
            "API kwargs follow the repository PyAEDT 1.9.0 baseline and the live via3d runner patterns; live AEDT 2026 R1 behavior for this planar coupon is NOT validated.",
            "Hardware remains NOT_RELEASED.",
        ]
        if not self.magnetic_window_closed_1d:
            limits.append(
                "Reversed layer(s) make the net signed layer current non-zero (1-D closed window does not "
                "hold); the outer Region must contain the external field and 1-D Dowell comparison is invalid."
            )

        return {
            "schema_version": PLAN_SCHEMA_VERSION,
            "plan_type": "planar3d_geometry_and_setup_plan",
            "status": "PLAN_ONLY_NOT_EXECUTED",
            "model_scope": MODEL_SCOPE,
            "hardware_release_status": HARDWARE_RELEASE_STATUS,
            "is_solver_result": False,
            "executed": False,
            "solve_included_in_plan": False,
            "solve_executed": False,
            "units": {
                "config": "SI (m, S/m, Hz, A)",
                "geometry_plan": "mm (explicit _mm suffixes; modeler.model_units='mm')",
                "frequency_api_strings": "AEDT unit strings such as '100kHz'",
            },
            "value_note": (
                "kwargs lengths are mm; SI source values are in config and in layers[] (z/gap in m); "
                "every operation has executed=False and no solve call is included."
            ),
            "api_status_legend": {
                "adapter_baseline": "call signature required in repository adapter baseline (PyAEDT 1.9.0)",
                "via3d_runner_pattern": "call pattern used by the live via3d runner; not checked in adapter baseline",
                "property_assignment": "property assignment; no call signature",
            },
            "winding_layout": {
                "layer_sequence": self.layer_sequence,
                "stack_order": "bottom_to_top_z_ascending",
                "n_layers": self.n_layers,
                "layer_ids": list(self.layer_ids),
                "n_primary_layers": self.n_primary_layers,
                "n_secondary_layers": self.n_secondary_layers,
                "winding_connections": {"P": self.winding_connections[0], "S": self.winding_connections[1]},
                "turns_per_layer": {"P": self.turns_per_layer[0], "S": self.turns_per_layer[1]},
                "total_turns": {"P": self.primary_total_turns, "S": self.secondary_total_turns},
                "winding_currents_rms_a": {
                    "P": self.primary_current_rms_a,
                    "S": self.secondary_current_rms_a,
                },
                "secondary_current_source": self.secondary_current_source,
                "ampere_turn_balance_a_turns": self.ampere_turn_balance_a_turns,
                "excitation_mode": self.excitation_mode,
                "reversed_layers": list(self.reversed_layers),
                "layer_current_magnitudes_a": list(self.layer_current_magnitudes_a),
                "layer_current_signs": list(self.layer_current_signs),
                "layer_signed_currents_a": list(self.layer_signed_currents_a),
                "net_layer_current_a": self.net_layer_current_a,
                "magnetic_window_closed_1d": self.magnetic_window_closed_1d,
            },
            "geometry": {
                "geometry_mode": self.geometry_mode,
                "outer_length_mm": mm(self.outer_length_m),
                "outer_width_mm": mm(self.outer_width_m),
                "inner_length_mm": mm(self.inner_length_m),
                "inner_width_mm": mm(self.inner_width_m),
                "inner_window_modeled_as_cutout": False,
                "copper_thickness_mm": mm(self.copper_thickness_m),
                "dielectric_thickness_mm": mm(self.dielectric_thickness_m),
                "layer_pitch_mm": mm(self.layer_pitch_m),
                "stack_height_mm": mm(self.stack_height_m),
                "strips_per_layer": n_boxes,
                "strip_width_mm": None if self.strip_width_m is None else mm(self.strip_width_m),
                "strip_gap_mm": None if self.strip_gap_m is None else mm(self.strip_gap_m),
                "equivalent_copper_width_mm": mm(self.effective_copper_width_m),
                "copper_box_count": len(boxes),
                "note": model_note,
            },
            "layers": self.layer_records(),
            "non_overlap_check": self.non_overlap_check(),
            "material_plan": {
                "copper": {
                    "name": self.copper_material_name,
                    "conductivity_s_per_m": self.copper_conductivity_s_per_m,
                    "rho_ohm_m": rho,
                    "relative_permeability": "not modified by this plan (non-magnetic copper assumption; verify in AEDT)",
                    "api_targets": ["m3d.materials.add_material", "material.conductivity", "material.update"],
                    "api_targets_note": "ordered calls are in operations; nothing is executed by this plan",
                    "note": "Custom project material; displacement current disabled at the boundary step.",
                },
                "air_region": {
                    "name": REGION_NAME,
                    "material": "vacuum",
                    "padding_percent": self.region_padding_percent,
                    "live_padding_mm": live_pad_mm,
                },
            },
            "operations": operations,
            "operation_counts": operation_counts,
            "excitation_plan": {
                "type": "conduction_current_terminal_faces",
                "mode": self.excitation_mode,
                "reversed_layers": list(self.reversed_layers),
                "object_count": len(boxes),
                "terminal_count": len(plan_terminals),
                "terminals_per_object": 2,
                "terminals": plan_terminals,
                "api_calls": "see operations with target m3d.assign_current",
                "current_convention_note": (
                    "amplitude is the intended RMS current. Whether AEDT EddyCurrent treats the numeric "
                    "assign_current amplitude as RMS or peak MUST be confirmed by a real probe/run before "
                    "deriving equivalent AC resistance from P/I_rms^2."
                ),
                "face_resolution_note": (
                    "Face ids are NOT fabricated. After create_box, resolve each planar face by nearest "
                    "expected_face_center_mm on its object and verify its area against expected_area_m2."
                ),
                "swap_direction_note": (
                    "Inlet face (current_in) uses swap_direction=False and outlet face (current_out) uses "
                    "swap_direction=True, following the live via3d runner convention; verify current "
                    "direction signs on the first live probe."
                ),
            },
            "boundary_plan": {
                "eddy_effects": {
                    "target": "m3d.eddy_effects_on",
                    "kwargs": {
                        "assignment": list(object_names),
                        "enable_eddy_effects": True,
                        "enable_displacement_current": False,
                    },
                    "note": "Eddy effects on every copper body; displacement current off.",
                },
                "region": {
                    "target": "m3d.modeler.create_region",
                    "kwargs": region_kwargs,
                    "live_kwargs": live_region_kwargs,
                    "live_note": (
                        "Live intent: +/-X padding is 0 mm (Absolute Offset) so every layer/strip x-face "
                        "terminal borders the Region; +/-Y and +/-Z use absolute padding."
                    ),
                },
            },
            "mesh_and_setup_plan": {
                "model_units": "mm",
                "length_mesh_op": length_mesh_plan,
                "mesh_max_length_mm": None if self.mesh_max_length_m is None else mm(self.mesh_max_length_m),
                "mesh_max_elements": self.mesh_max_elements,
                "setup": {
                    "target": "m3d.create_setup",
                    "kwargs": dict(setup_kwargs),
                    "props_after_create": dict(setup_props),
                    "then": ["setup.update()", "read back setup.props and fail on mismatch"],
                },
                "sweep": sweep_plan,
                "frequency_points_hz": list(self.frequencies_hz),
                "frequency_points_khz": self.frequencies_khz,
                "cores": self.cores,
                "save_project": {
                    "target": "m3d.save_project",
                    "kwargs": {"file_name": f"<workdir>/{self.project_name}.aedt", "overwrite": True},
                },
                "solve_included_in_plan": False,
                "solve_note": (
                    "No solve call is part of this plan. Any live attempt requires a separate validated "
                    "runbook and explicit authorization."
                ),
            },
            "report_quantity_plan": {
                "category_candidates": ["AC Magnetic", "EddyCurrent"],
                "category_note": (
                    "PyAEDT 1.9.0 maps EddyCurrent report requests to 'AC Magnetic' on AEDT >= 2025.2; "
                    "enumerate actual categories/quantities at runtime before extracting data."
                ),
                "enumerate_call": {
                    "target": "m3d.post.available_report_quantities",
                    "kwargs": {"report_category": "<category candidate>", "display_type": "Data Table"},
                    "executed": False,
                },
                "primary_candidates": [
                    {
                        "name": "solid_loss_total_w",
                        "expression_candidates": ["SolidLoss"],
                        "unit": "W",
                        "meaning": "total solid (ohmic + eddy) loss over all copper bodies at each frequency",
                    },
                    {
                        "name": "ohmic_loss_w",
                        "expression_candidates": ["Ohmic_Loss"],
                        "unit": "W",
                        "meaning": "alternative ohmic-loss expression candidate; confirm exact name/category on AEDT 2026 R1",
                    },
                ],
                "per_layer_loss_note": (
                    "Per-layer loss breakdown requires object-scoped expression syntax confirmed by runtime "
                    "enumeration; no per-layer expression is assumed here."
                ),
                "derived_after_manual_review": [
                    {
                        "name": "R_ac_equivalent_ohm",
                        "formula": "P_total_w / I_ref_rms_a**2",
                        "preconditions": [
                            "loss integrated over all copper bodies",
                            "RMS-vs-peak excitation convention confirmed",
                            "no other loss channel mixed into P_total_w",
                            "mesh convergence checked",
                        ],
                        "computed_by_runner": False,
                    }
                ],
                "extraction_call": {
                    "target": "m3d.post.get_solution_data",
                    "kwargs": {"expressions": "<enumerated loss expression>", "report_category": "<active category>"},
                    "then": "get_expression_data(expression=..., formula='real', convert_to_SI=True)",
                    "executed": False,
                },
                "do_not_assume": [
                    "exact loss expression names on AEDT 2026 R1 (SolidLoss/Ohmic_Loss candidates only)",
                    "report category string ('AC Magnetic' vs 'EddyCurrent')",
                    "RMS vs peak meaning of assign_current amplitude",
                ],
            },
            "derived_references": {
                "rho_ohm_m": rho,
                "conductivity_s_per_m": self.copper_conductivity_s_per_m,
                "skin_depths_m": [skin_depth(freq, rho) for freq in self.frequencies_hz],
                "skin_depths_mm": [skin_depth(freq, rho) * 1.0e3 for freq in self.frequencies_hz],
                "thickness_over_skin_depth": [
                    self.copper_thickness_m / skin_depth(freq, rho) for freq in self.frequencies_hz
                ],
                "thickness_over_skin_depth_note": (
                    "mu_r=1 analytical skin depth at each frequency; skin_depth_elements mesh intent is "
                    "config-only and mesh convergence is NOT verified."
                ),
                "dc_reference": self.dc_reference(),
            },
            "required_postchecks_before_any_verified_label": [
                "solver exit status, setup.is_solved and convergence log saved",
                "mesh convergence across at least two refinement levels",
                "terminal current balance and power balance post-check",
                "RMS-vs-peak excitation convention confirmed and documented",
                "saved project, settings snapshot and raw result export with hashes and timestamps",
                "geometry/material/operating-point versions recorded",
            ],
            "limitations": limits,
        }


# ---------------------------------------------------------------------------
# Plan payload / dry run / execute scaffold
# ---------------------------------------------------------------------------
def _build_plan_payload(config: PlanarWinding3DConfig) -> dict[str, Any]:
    return {
        "schema_version": PLAN_SCHEMA_VERSION,
        "status": STATUS_DRY_RUN_PLAN,
        "solver": SOLVER_LABEL,
        "api_baseline_note": API_BASELINE_NOTE,
        "model_scope": MODEL_SCOPE,
        "executed": False,
        "solve_included_in_plan": False,
        "solve_executed": False,
        "verified_live": False,
        "is_solver_result": False,
        "hardware_release_status": HARDWARE_RELEASE_STATUS,
        "generated_at_utc": _utc_now(),
        "config": config.to_dict(),
        "geometry_plan": config.to_geometry_plan(),
    }


def _dry_run(config: PlanarWinding3DConfig, workdir: Path) -> dict[str, Any]:
    plan_payload = _build_plan_payload(config)
    plan_file: str | None = None
    plan_written = False
    plan_note: str | None = None
    if workdir.exists():
        if not workdir.is_dir():
            raise ValueError(f"workdir exists and is not a directory: {workdir}")
        plan_path = workdir / PLAN_FILENAME
        _write_json_atomic(plan_path, plan_payload)
        plan_file = str(plan_path)
        plan_written = True
    else:
        plan_note = "workdir does not exist; dry run does not create directories, so no plan file was written"
    return {
        "schema_version": RESULT_SCHEMA_VERSION,
        "status": STATUS_DRY_RUN,
        "plan_status": STATUS_DRY_RUN_PLAN,
        "executed": False,
        "solve_executed": False,
        "solve_completed": False,
        "solve_calls": 0,
        "verified_live": False,
        "is_solver_result": False,
        "hardware_release_status": HARDWARE_RELEASE_STATUS,
        "workdir": str(workdir),
        "workdir_created": False,
        "plan_file": plan_file,
        "plan_written": plan_written,
        "plan_write_note": plan_note,
        "plan": plan_payload,
        "error": None,
        "note": (
            "Dry run only: plan JSON written/serialized without importing ansys.aedt.core, "
            "starting AEDT, building a model or solving."
        ),
    }


def _execute_scaffold(config: PlanarWinding3DConfig, workdir: Path) -> dict[str, Any]:
    plan_payload = _build_plan_payload(config)
    return {
        "schema_version": RESULT_SCHEMA_VERSION,
        "status": STATUS_EXECUTE_SCAFFOLD,
        "plan_status": STATUS_DRY_RUN_PLAN,
        "execute_requested": True,
        "executed": False,
        "session_opened": False,
        "model_built": False,
        "solve_executed": False,
        "solve_completed": False,
        "solve_calls": 0,
        "verified_live": False,
        "is_solver_result": False,
        "hardware_release_status": HARDWARE_RELEASE_STATUS,
        "workdir": str(workdir),
        "workdir_created": False,
        "plan_file": None,
        "plan_written": False,
        "plan": plan_payload,
        "scaffold_steps_not_executed": [
            "import aedt client library and construct non-graphical Maxwell3d EddyCurrent design",
            "set model_units='mm' and create custom copper material",
            "create one box per layer/strip from geometry_plan operations",
            "create vacuum Region with zero +/-X padding and eddy effects on",
            "resolve terminal face ids and assign per-layer currents",
            "apply optional length mesh, create setup, set props and optional LinearStep sweep",
            "save project, run solve, check setup.is_solved, extract and post-check results",
            "release desktop in finally",
        ],
        "error": None,
        "note": (
            "execute=True is a reserved scaffold only: the live AEDT build/solve path for the planar 3D "
            "coupon is not implemented or validated in this revision. No ansys import, no AEDT session, "
            "no directory creation and no solve occurred. Use execute=False for the dry-run plan."
        ),
    }


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
def run_planar3d_simulation(
    config: PlanarWinding3DConfig,
    workdir: str | Path,
    execute: bool = False,
) -> dict[str, Any]:
    """Plan (default) or request the reserved planar 3D coupon execution scaffold.

    Parameters
    ----------
    config:
        Validated :class:`PlanarWinding3DConfig` (SI units).
    workdir:
        Directory for ``maxwell_planar3d_plan.json``.  With ``execute=False`` the
        plan JSON is written only when ``workdir`` already exists; directories are
        never created.
    execute:
        ``False`` (default): pure dry run, returns ``status='UNVERIFIED_DRY_RUN'``
        and never imports ``ansys.aedt.core`` or starts AEDT.
        ``True``: reserved, unimplemented scaffold.  Returns
        ``status='UNVERIFIED_NOT_EXECUTED'``; no import, no session, no build, no
        solve, no directory creation.

    This function never returns a solver result and never claims ``VERIFIED_LIVE``.
    """
    if not isinstance(config, PlanarWinding3DConfig):
        raise TypeError("config must be a PlanarWinding3DConfig instance")
    if not isinstance(execute, bool):
        raise ValueError(f"execute must be a bool, got {execute!r}")
    workdir_path = Path(workdir)
    if execute:
        return _execute_scaffold(config, workdir_path)
    return _dry_run(config, workdir_path)


# ---------------------------------------------------------------------------
# 4P4S study configs and artifact builder (dry-run only)
# ---------------------------------------------------------------------------
def make_4p4s_config(template: str = "block", **overrides: Any) -> PlanarWinding3DConfig:
    """Build the research 4P4S coupon config for ``template`` 'block' or 'interleaved'.

    The layer sequence is taken from ``planarmag.winding.synthesis.synthesize_winding``
    (4 primary + 4 secondary series layers, 1 turn per layer, 10 A primary current,
    secondary current derived from ampere-turn balance) so the coupon layer order is
    identical to the topological synthesis reference.
    """
    if template not in ("block", "interleaved"):
        raise ValueError(f"template must be 'block' or 'interleaved', got {template!r}")
    from planarmag.winding import WindingLayerConfig, synthesize_winding

    primary = WindingLayerConfig(
        symbol="P", winding_id="W_P", name="Primary", side="primary", layer_count=4, turns_per_layer=1, connection="series"
    )
    secondary = WindingLayerConfig(
        symbol="S", winding_id="W_S", name="Secondary", side="secondary", layer_count=4, turns_per_layer=1, connection="series"
    )
    synthesized = synthesize_winding([primary, secondary], template=template)
    params: dict[str, Any] = {
        "n_layers": 8,
        "layer_sequence": synthesized.sequence,
        "winding_connections": ("series", "series"),
        "turns_per_layer": (1, 1),
        "primary_current_rms_a": 10.0,
        "frequencies_hz": (100.0e3, 200.0e3, 300.0e3, 400.0e3),
        "copper_thickness_m": 70.0e-6,
        "dielectric_thickness_m": 100.0e-6,
        "outer_length_m": 20.0e-3,
        "outer_width_m": 10.0e-3,
        "inner_length_m": 10.0e-3,
        "inner_width_m": 2.0e-3,
        "geometry_mode": "solid_plate",
        "mesh_max_length_m": 25.0e-6,
        "maximum_passes": 12,
        "minimum_passes": 1,
        "percent_error": 1.0,
        "region_padding_percent": 100.0,
    }
    params.update(overrides)
    return PlanarWinding3DConfig(**params)


def build_4p4s_study_configs() -> dict[str, PlanarWinding3DConfig]:
    """Return the two dry-run study configs: block ``PPPPSSSS`` and interleaved ``PSPSPSPS``."""
    return {
        "block_4P4S": make_4p4s_config("block"),
        "interleaved_4P4S": make_4p4s_config("interleaved"),
    }


def build_planar3d_study_artifact() -> dict[str, Any]:
    """Build the JSON-ready 4P4S block vs interleaved dry-run study artifact.

    Nothing is executed: both entries are configuration + geometry/setup plans only.
    """
    configs = build_4p4s_study_configs()
    entries: dict[str, Any] = {}
    for study_id, template in (("block_4P4S", "block"), ("interleaved_4P4S", "interleaved")):
        cfg = configs[study_id]
        entries[study_id] = {
            "study_id": study_id,
            "template": template,
            "layer_sequence": cfg.layer_sequence,
            "winding_layer_ids": list(cfg.layer_ids),
            "layer_signed_currents_a": list(cfg.layer_signed_currents_a),
            "config": cfg.to_dict(),
            "geometry_plan": cfg.to_geometry_plan(),
        }

    block_cfg = configs["block_4P4S"]
    inter_cfg = configs["interleaved_4P4S"]
    block_layers = block_cfg.layer_records()
    inter_layers = inter_cfg.layer_records()
    block_volume_mm3 = (
        block_cfg.n_layers
        * block_cfg.outer_length_m
        * block_cfg.effective_copper_width_m
        * block_cfg.copper_thickness_m
        * 1.0e9
    )
    inter_volume_mm3 = (
        inter_cfg.n_layers
        * inter_cfg.outer_length_m
        * inter_cfg.effective_copper_width_m
        * inter_cfg.copper_thickness_m
        * 1.0e9
    )
    block_dc_loss = block_cfg.dc_reference()["total_dc_reference_loss_w"]
    inter_dc_loss = inter_cfg.dc_reference()["total_dc_reference_loss_w"]
    layer_table: list[dict[str, Any]] = []
    for index in range(block_cfg.n_layers):
        b = block_layers[index]
        s = inter_layers[index]
        layer_table.append(
            {
                "order_index": index,
                "layer_index": index + 1,
                "z_bottom_mm": b["z_bottom_mm"],
                "z_top_mm": b["z_top_mm"],
                "gap_to_next_mm": b["gap_to_next_mm"],
                "block_layer_id": b["layer_id"],
                "block_current_sign": b["current_sign"],
                "block_current_rms_signed_a": b["layer_current_rms_signed_a"],
                "block_box_names": b["box_names"],
                "interleaved_layer_id": s["layer_id"],
                "interleaved_current_sign": s["current_sign"],
                "interleaved_current_rms_signed_a": s["layer_current_rms_signed_a"],
                "interleaved_box_names": s["box_names"],
            }
        )

    shared = {
        "n_layers": block_cfg.n_layers,
        "winding_layers": {"P": block_cfg.n_primary_layers, "S": block_cfg.n_secondary_layers},
        "winding_connections": {"P": block_cfg.winding_connections[0], "S": block_cfg.winding_connections[1]},
        "turns_per_layer": {"P": block_cfg.turns_per_layer[0], "S": block_cfg.turns_per_layer[1]},
        "total_turns": {"P": block_cfg.primary_total_turns, "S": block_cfg.secondary_total_turns},
        "primary_current_rms_a": block_cfg.primary_current_rms_a,
        "secondary_current_rms_a": block_cfg.secondary_current_rms_a,
        "copper_thickness_um": round(block_cfg.copper_thickness_m * 1.0e6, 9),
        "dielectric_thickness_um": round(block_cfg.dielectric_thickness_m * 1.0e6, 9),
        "outer_length_mm": _to_mm(block_cfg.outer_length_m),
        "outer_width_mm": _to_mm(block_cfg.outer_width_m),
        "inner_length_mm": _to_mm(block_cfg.inner_length_m),
        "inner_width_mm": _to_mm(block_cfg.inner_width_m),
        "stack_height_mm": _to_mm(block_cfg.stack_height_m),
        "geometry_mode": block_cfg.geometry_mode,
        "copper_conductivity_s_per_m": block_cfg.copper_conductivity_s_per_m,
        "frequencies_hz": list(block_cfg.frequencies_hz),
        "frequencies_khz": [round(value, 9) for value in block_cfg.frequencies_khz],
        "mesh_max_length_um": (
            None if block_cfg.mesh_max_length_m is None else round(block_cfg.mesh_max_length_m * 1.0e6, 9)
        ),
        "maximum_passes": block_cfg.maximum_passes,
        "minimum_passes": block_cfg.minimum_passes,
        "percent_error": block_cfg.percent_error,
        "region_padding_percent": block_cfg.region_padding_percent,
        "live_region_pad_mm": block_cfg.live_region_pad_mm(),
    }

    return {
        "schema_version": ARTIFACT_SCHEMA_VERSION,
        "status": STATUS_DRY_RUN_PLAN,
        "solver": SOLVER_LABEL,
        "api_baseline_note": API_BASELINE_NOTE,
        "executed": False,
        "solve_executed": False,
        "verified_live": False,
        "is_solver_result": False,
        "hardware_release_status": HARDWARE_RELEASE_STATUS,
        "model_scope": MODEL_SCOPE,
        "generated_at_utc": _utc_now(),
        "generator": "planarmag.solvers.maxwell.planar3d_runner (dry-run only)",
        "study_definition": {
            "purpose": (
                "Dry-run configuration and PyAEDT 1.9 API plan for a research Maxwell 3D EddyCurrent "
                "planar multi-layer copper coupon comparing 4P4S block (PPPPSSSS) vs interleaved "
                "(PSPSPSPS) layer orders; preparation for a later, separately authorized live run."
            ),
            "coupon_scope": (
                "RESEARCH_SIMPLIFIED_COUPON: 8 stacked rectangular copper layers (one equivalent solid "
                "plate per layer) with 100 um dielectric gaps. NOT a complete planar transformer, NOT a "
                "magnetic core and NOT a manufacturing/PCB model: no core, no spiral turns, no vias, "
                "no end-windings, no insulation coordination, no thermal model."
            ),
            "layer_order_reference": {
                "source": "planarmag.winding.synthesis.synthesize_winding (4P + 4S, series, 1 turn/layer)",
                "stack_order": "bottom_to_top_z_ascending",
                "block_4P4S_sequence": block_cfg.layer_sequence,
                "interleaved_4P4S_sequence": inter_cfg.layer_sequence,
                "current_convention": (
                    "Primary layers carry +10 A (+x); secondary layers carry -10 A (-x) from equal "
                    "ampere-turns (N_p*I_p + N_s*I_s = 0); identical to to_foil_layers output."
                ),
            },
            "shared_parameters": shared,
            "analysis_approach": [
                {
                    "phase": 1,
                    "name": "plan_review_and_static_api_recheck",
                    "executed": False,
                    "detail": (
                        "Review this dry-run plan and re-check installed PyAEDT/AEDT API signatures "
                        "read-only before any live attempt; no AEDT session is opened here."
                    ),
                },
                {
                    "phase": 2,
                    "name": "build_coupon_in_non_graphical_edt",
                    "executed": False,
                    "detail": (
                        "Construct Maxwell3d EddyCurrent (non-graphical), set model_units='mm', create "
                        "custom copper material, 8 plates (create_box), vacuum Region with zero +/-X "
                        "padding so all x-face terminals border the Region, eddy effects on, "
                        "displacement current off."
                    ),
                },
                {
                    "phase": 3,
                    "name": "terminal_face_resolution_and_excitation",
                    "executed": False,
                    "detail": (
                        "Resolve each planar face id at runtime by nearest expected_face_center_mm, "
                        "verify its area, then assign_current per plate: inlet swap_direction=False, "
                        "outlet swap_direction=True; confirm RMS-vs-peak amplitude convention."
                    ),
                },
                {
                    "phase": 4,
                    "name": "mesh_setup_and_sweep",
                    "executed": False,
                    "detail": (
                        "Apply length-based mesh (25 um target on copper), create EddyCurrent setup "
                        "(max 12 / min 1 passes, 1% error), single LinearStep sweep 100 kHz -> 400 kHz "
                        "(step 100 kHz), save project under a temp directory outside the repo."
                    ),
                },
                {
                    "phase": 5,
                    "name": "solve_and_extract_under_authorization",
                    "executed": False,
                    "detail": (
                        "Only after explicit authorization and with a validated runbook: solve once, "
                        "check setup.is_solved, enumerate report categories/quantities at runtime, "
                        "extract total SolidLoss (candidate expression) at each frequency."
                    ),
                },
                {
                    "phase": 6,
                    "name": "postchecks_and_layer_order_comparison",
                    "executed": False,
                    "detail": (
                        "Before any verified label: mesh convergence at >=2 refinement levels, "
                        "current/power balance, RMS-vs-peak convention, saved settings/logs/raw hashes; "
                        "compare block vs interleaved total loss and R_ac equivalent, then compare "
                        "against L1 Dowell layer-resolved reference."
                    ),
                },
            ],
            "comparison_hypothesis_not_result": (
                "L1 1-D Dowell theory predicts interleaved 4P4S has lower AC loss / F_R than block 4P4S "
                "at the same frequency and copper thickness (same DC loss). This is a hypothesis to be "
                "tested by a future real 3D solve; the finite-width 3-D coupon includes edge/end "
                "effects and no numerical agreement is assumed. No solver result exists in this file."
            ),
        },
        "configs": entries,
        "comparison": {
            "layer_table": layer_table,
            "block_current_signs": list(block_cfg.layer_current_signs),
            "interleaved_current_signs": list(inter_cfg.layer_current_signs),
            "same_stack_height_mm": math.isclose(
                block_cfg.stack_height_mm, inter_cfg.stack_height_mm, rel_tol=0.0, abs_tol=1e-12
            ),
            "block_copper_volume_mm3": block_volume_mm3,
            "interleaved_copper_volume_mm3": inter_volume_mm3,
            "same_copper_volume_mm3": math.isclose(block_volume_mm3, inter_volume_mm3, rel_tol=1e-12, abs_tol=0.0),
            "block_dc_reference_loss_w": block_dc_loss,
            "interleaved_dc_reference_loss_w": inter_dc_loss,
            "same_dc_reference_loss_w": math.isclose(block_dc_loss, inter_dc_loss, rel_tol=1e-12, abs_tol=0.0),
            "note": (
                "Both layer orders share identical layer geometry, thicknesses, gaps, material and "
                "current magnitudes; only the stack position of P/S layers (and thus current signs) "
                "differs. DC reference loss is identical by construction; AC loss is NOT computed."
            ),
        },
        "limitations": [
            "Dry-run only: no AEDT session was started, no geometry was built, no mesh/setup was applied and no field solve was executed; this file contains no solver result.",
            "Research simplified coupon only: 8 equivalent solid copper plates with dielectric gaps; NOT a full transformer, NOT a magnetic core, NOT a PCB or manufacturing model.",
            "Inner window (10 mm x 2 mm) is recorded design intent only and is not cut out of the solid plates; spiral turns, turn-to-turn gaps, end-windings, vias and terminals are not modeled.",
            "No core loss, magnetizing inductance, dielectric loss, temperature rise, insulation/creepage/clearance qualification, DRC or tolerance model.",
            "Layer connections are represented only by prescribed per-layer currents from winding synthesis / ampere-turn balance; each plate is a separate conducting body with its own terminal pair.",
            "API kwargs follow the repository PyAEDT 1.9.0 baseline and live via3d runner patterns; live AEDT 2026 R1 behavior for this planar coupon is unverified.",
            "Hardware remains NOT_RELEASED.",
        ],
        "next_steps": [
            "Review this plan and decide whether to authorize a live Maxwell 3D build in a dedicated temp directory.",
            "Implement and validate the live planar3d execution path separately (the execute=True scaffold currently does nothing and imports no AEDT client).",
            "Run live solves without disturbing any other AEDT user session; save settings, convergence and raw outputs with SHA-256 under the repository temp-file policy.",
            "Perform mesh convergence, current/power balance and 1-D Dowell cross-checks before reporting any AC loss or R_ac number.",
        ],
    }


def write_planar3d_study_artifact(path: str | Path) -> Path:
    """Write ``build_planar3d_study_artifact()`` atomically to ``path`` (<100 KB).

    Compact JSON (no indentation) is used so the full two-configuration artifact
    stays well below the 100 KB limit; pretty-print with ``python -m json.tool`` if
    a human-readable copy is needed.
    """
    target = Path(path)
    if not target.parent.is_dir():
        raise ValueError(f"target parent directory does not exist: {target.parent}")
    artifact = build_planar3d_study_artifact()
    text = json.dumps(artifact, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n"
    size = len(text.encode("utf-8"))
    if size >= ARTIFACT_SIZE_LIMIT_BYTES:
        raise RuntimeError(
            f"planar3d artifact would be {size} bytes, exceeding the {ARTIFACT_SIZE_LIMIT_BYTES}-byte limit"
        )
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, target)
    return target


def main(argv: Sequence[str] | None = None) -> int:
    """CLI: write the dry-run 4P4S block/interleaved study artifact (no AEDT import)."""
    parser = argparse.ArgumentParser(
        description="Generate the dry-run Maxwell 3D planar winding coupon plan JSON (no AEDT, no solve)."
    )
    parser.add_argument(
        "--out",
        default=str(Path("artifacts") / ARTIFACT_FILENAME),
        help="output artifact path (default: artifacts/maxwell_planar3d_plan.json)",
    )
    args = parser.parse_args(argv)
    target = write_planar3d_study_artifact(args.out)
    size = target.stat().st_size
    print(f"WROTE {target} ({size} bytes, status={STATUS_DRY_RUN_PLAN}, executed=False, solve_executed=False)")
    return 0


__all__ = [
    "ARTIFACT_FILENAME",
    "ARTIFACT_SCHEMA_VERSION",
    "ARTIFACT_SIZE_LIMIT_BYTES",
    "EXCITATION_MODES",
    "GEOMETRY_MODES",
    "HARDWARE_RELEASE_STATUS",
    "MODEL_SCOPE",
    "PLAN_FILENAME",
    "PLAN_SCHEMA_VERSION",
    "PlanarWinding3DConfig",
    "RESULT_SCHEMA_VERSION",
    "STATUS_DRY_RUN",
    "STATUS_DRY_RUN_PLAN",
    "STATUS_EXECUTE_SCAFFOLD",
    "SUPPORTED_LAYER_COUNTS",
    "WINDING_CONNECTIONS",
    "build_4p4s_study_configs",
    "build_planar3d_study_artifact",
    "make_4p4s_config",
    "run_planar3d_simulation",
    "write_planar3d_study_artifact",
]


if __name__ == "__main__":  # pragma: no cover - CLI entry
    raise SystemExit(main())
