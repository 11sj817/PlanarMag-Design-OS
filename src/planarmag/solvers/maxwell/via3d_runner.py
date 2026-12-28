"""Maxwell 3D EddyCurrent via/pad/double-layer-copper coupon runner (plan-first).

Scope
-----
A simplified **coupon**, NOT a transformer model: two parallel copper strips (top and
bottom layer) connected by vertical plated via barrels (2-via pair or 3x3 array).
Current enters the top strip at its x-min face and leaves the bottom strip at its
x-min face; the vias therefore share the current and carry eddy/proximity effects.
Capture pads, antipads, solder mask, core/dielectric loss and transformer windings are
deliberately NOT modelled.

Status vocabulary (an unexecuted plan must never read like a solver result):

* ``UNVERIFIED_DRY_RUN`` - return value of :func:`run_via3d_simulation` with
  ``execute=False`` (the default).  No ``ansys.aedt.core`` import, no AEDT session,
  no model build, no solve.
* ``UNVERIFIED_DRY_RUN_NOT_EXECUTED`` - status stored inside the written plan JSON.
* ``UNVERIFIED_LIVE`` - only returned by ``execute=True`` when a real PyAEDT session
  built the model, called ``analyze`` exactly once and ``setup.is_solved`` was True.
  No mesh convergence, current/power balance or loss validation is performed here, so
  this is still NOT a verified result (never ``VERIFIED_LIVE``).
* ``FAILED`` - a live attempt raised or returned a falsy result.  The real error is
  recorded; nothing is fabricated.

Units: all configuration fields are strict SI (m, S/m, Hz, A).  The geometry plan
exposes mm coordinates with explicit ``_mm`` suffixes for presentation/API calls.
Hardware remains ``NOT_RELEASED``.

PyAEDT API baseline (read-only checked against the installed 1.9.0 sources):
``Maxwell3d(..., solution_type="EddyCurrent", non_graphical=True, new_desktop=True,
close_on_exit=True)``, ``modeler.model_units="mm"``, ``create_box``,
``create_cylinder(orientation="Z", origin=base_center, radius, height, ...)``,
``modeler.subtract``, ``modeler.unite``, ``modeler.create_region``,
``materials.add_material`` + ``material.conductivity`` + ``material.update()``,
``eddy_effects_on(enable_eddy_effects=True, enable_displacement_current=False)``,
``assign_current(..., solid=True, swap_direction=...)`` on planar face IDs,
``mesh.assign_length_mesh``, ``create_setup(setup_type="EddyCurrent")`` +
``setup.props`` + ``setup.update()``, ``setup.add_eddy_current_sweep``,
``save_project``, ``analyze(setup=..., blocking=True)``, ``setup.is_solved``,
``release_desktop(close_projects=True, close_desktop=True)``.  Nothing here proves
that a live solve works on the installed AEDT version.
"""

from __future__ import annotations

import json
import math
import os
import re
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PLAN_SCHEMA_VERSION = "maxwell_via3d_plan_v1"
RESULT_SCHEMA_VERSION = "maxwell_via3d_result_v1"
PLAN_FILENAME = "maxwell_via3d_plan.json"
RESULT_FILENAME = "maxwell_via3d_result.json"

STATUS_DRY_RUN = "UNVERIFIED_DRY_RUN"
STATUS_DRY_RUN_PLAN = "UNVERIFIED_DRY_RUN_NOT_EXECUTED"
STATUS_UNVERIFIED_LIVE = "UNVERIFIED_LIVE"
STATUS_FAILED = "FAILED"

HARDWARE_RELEASE_STATUS = "NOT_RELEASED"
SOLVER_LABEL = "Ansys Maxwell 3D EddyCurrent (PyAEDT)"
API_BASELINE_NOTE = (
    "Call signatures checked statically against PyAEDT 1.9.0 / ansys.aedt.core 1.9.0 "
    "sources; live AEDT 2026 R1 behavior has NOT been validated by this runner."
)
MODEL_SCOPE = (
    "TWO_LAYER_COPPER_STRIPS_WITH_VERTICAL_PLATED_VIA_BARRELS_COUPON_"
    "NOT_A_TRANSFORMER_NO_CAPTURE_PADS"
)

# Fixed object / terminal names so plans and results are unambiguous.
TOP_COPPER_NAME = "top_copper"
BOTTOM_COPPER_NAME = "bottom_copper"
REGION_NAME = "Region"
TERMINAL_IN_NAME = "I_in"
TERMINAL_OUT_NAME = "I_out"
MESH_OP_NAME = "Length_Copper"

_VERSION_RE = re.compile(r"^\d{4}\.\d$")
_IDENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
_RESERVED_MATERIALS = {"vacuum", "air", "copper"}
_POSITIVE_REAL_FIELDS = (
    "top_copper_thickness_m",
    "top_copper_width_m",
    "top_copper_length_m",
    "bottom_copper_thickness_m",
    "bottom_copper_width_m",
    "bottom_copper_length_m",
    "via_finished_diameter_m",
    "via_plating_thickness_m",
    "via_barrel_length_m",
    "copper_conductivity_s_per_m",
    "current_rms_a",
)
_LEN_TOL_M = 1e-12


def _via_barrel_name(index: int) -> str:
    return f"via_{index}_barrel_outer"


def _via_hole_name(index: int) -> str:
    return f"via_{index}_hole"


def _via_cutout_name(index: int) -> str:
    return f"via_{index}_plate_cutout"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _elapsed_since(started_iso: str) -> float:
    try:
        return (datetime.now(timezone.utc) - datetime.fromisoformat(started_iso)).total_seconds()
    except Exception:
        return 0.0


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


def _emit_progress(progress: Any | None, stage: str, **details: Any) -> None:
    """Best-effort stage callback for checkpointing; never raises into the live run."""
    if progress is None:
        return
    try:
        progress(str(stage), _json_ready(details))
    except Exception:
        pass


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


def _require_int(name: str, value: Any, *, minimum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer, got {value!r}")
    if value < minimum:
        raise ValueError(f"{name} must be >= {minimum}, got {value!r}")
    return value


def _parse_centers(raw: Any) -> tuple[tuple[float, float], ...]:
    if isinstance(raw, (str, bytes)) or not isinstance(raw, (tuple, list)):
        raise ValueError(f"via_centers_m must be a sequence of (x, y) pairs, got {raw!r}")
    parsed: list[tuple[float, float]] = []
    for idx, item in enumerate(raw):
        if isinstance(item, (str, bytes)) or not isinstance(item, (tuple, list)) or len(item) != 2:
            raise ValueError(f"via_centers_m[{idx}] must be an (x, y) pair in metres, got {item!r}")
        coords: list[float] = []
        for axis, coord in enumerate(item):
            if isinstance(coord, bool) or not isinstance(coord, (int, float)):
                raise ValueError(f"via_centers_m[{idx}][{axis}] must be a finite real number, got {coord!r}")
            number = float(coord)
            if not math.isfinite(number):
                raise ValueError(f"via_centers_m[{idx}][{axis}] must be finite, got {coord!r}")
            coords.append(number)
        parsed.append((coords[0], coords[1]))
    return tuple(parsed)


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Via3DConfig:
    """Strict SI configuration for a two-layer copper + plated-via coupon.

    Stack (z axis, metres)::

        z = via_barrel_length_m  +---------------------+  top copper: thickness top_copper_thickness_m
                                 |   top copper strip  |  (z_min = barrel_length - top_thickness)
                                 +---------------------+
                                 : dielectric gap      :  gap = barrel_length - top_t - bottom_t > 0
                                 +---------------------+
                                 | bottom copper strip |  bottom copper: z in [0, bottom_copper_thickness_m]
        z = 0                    +---------------------+

    Each via is an annular copper barrel: inner radius = via_finished_diameter_m / 2
    (finished hole) and outer radius = inner radius + via_plating_thickness_m.  The
    barrel spans the full ``[0, via_barrel_length_m]`` range; the copper strips are
    opened to the barrel outer radius so the copper parts can be united into one
    conducting body.  Via XY centres are either explicit (``via_centers_m``) or
    auto-generated around the top copper strip centre from the pitch fields.

    Multi-frequency lists are accepted only when uniformly spaced, because the live
    runner can call ``analyze`` at most once and maps the list to one LinearStep sweep.
    """

    # Identification / solver options
    project_name: str = "pmdos_via3d_coupon"
    design_name: str = "via3d_coupon_EC"
    solution_type: str = "EddyCurrent"
    setup_name: str = "Setup_EC_via3d"
    aedt_version: str | None = None
    non_graphical: bool = True

    # Copper strips (SI metres)
    top_copper_thickness_m: float = 35.0e-6
    top_copper_width_m: float = 3.0e-3
    top_copper_length_m: float = 12.0e-3
    bottom_copper_thickness_m: float = 35.0e-6
    bottom_copper_width_m: float = 3.0e-3
    bottom_copper_length_m: float = 12.0e-3

    # Via geometry (SI metres)
    via_finished_diameter_m: float = 0.3e-3
    via_plating_thickness_m: float = 25.0e-6
    via_barrel_length_m: float = 1.6e-3
    via_layout: str = "2via"  # "2via" or "3x3"
    via_pitch_m: float = 1.0e-3
    via_pitch_y_m: float | None = None  # required for "3x3", must be None for "2via"
    via_centers_m: tuple[tuple[float, float], ...] | None = None

    # Material / operating point
    copper_material_name: str = "copper_via3d"
    copper_conductivity_s_per_m: float = 58.0e6
    frequencies_hz: tuple[float, ...] = (100.0e3,)
    current_rms_a: float = 1.0

    # Mesh / setup settings
    maximum_passes: int = 12
    minimum_passes: int = 1
    percent_error: float = 1.0
    region_padding_percent: float = 100.0
    mesh_max_length_m: float | None = None
    mesh_max_elements: int | None = None
    cores: int | None = None

    def __post_init__(self) -> None:
        # --- identifiers / options ---
        _require_ident("project_name", self.project_name)
        _require_ident("design_name", self.design_name)
        _require_ident("setup_name", self.setup_name)
        _require_ident("copper_material_name", self.copper_material_name)
        if self.copper_material_name.casefold() in _RESERVED_MATERIALS:
            raise ValueError(
                f"copper_material_name must be a custom project material name, not {self.copper_material_name!r}"
            )
        if self.solution_type != "EddyCurrent":
            raise ValueError(f"solution_type must be 'EddyCurrent' for a real 3D EddyCurrent solve, got {self.solution_type!r}")
        if self.aedt_version is not None:
            if not isinstance(self.aedt_version, str) or not _VERSION_RE.match(self.aedt_version):
                raise ValueError(f"aedt_version must look like '2026.1' or be None, got {self.aedt_version!r}")
        if not isinstance(self.non_graphical, bool) or self.non_graphical is not True:
            raise ValueError("non_graphical must be True; interactive/GUI AEDT runs are not supported")

        # --- positive real geometry/material/operating fields ---
        for name in _POSITIVE_REAL_FIELDS:
            value = _require_positive_real(name, getattr(self, name))
            object.__setattr__(self, name, value)

        # --- stripe stack fit ---
        gap = self.via_barrel_length_m - self.top_copper_thickness_m - self.bottom_copper_thickness_m
        if gap <= 0.0:
            raise ValueError(
                "via_barrel_length_m "
                f"({self.via_barrel_length_m} m) must exceed top_copper_thickness_m + "
                f"bottom_copper_thickness_m ({self.top_copper_thickness_m + self.bottom_copper_thickness_m} m) "
                "so a positive dielectric gap remains"
            )

        # --- via layout / pitch / centres ---
        if self.via_layout not in ("2via", "3x3"):
            raise ValueError(f"via_layout must be '2via' or '3x3', got {self.via_layout!r}")
        pitch_x = _require_positive_real("via_pitch_m", self.via_pitch_m)
        object.__setattr__(self, "via_pitch_m", pitch_x)
        if self.via_layout == "3x3":
            if self.via_pitch_y_m is None:
                raise ValueError("via_pitch_y_m is required when via_layout='3x3'")
            pitch_y: float | None = _require_positive_real("via_pitch_y_m", self.via_pitch_y_m)
            object.__setattr__(self, "via_pitch_y_m", pitch_y)
        else:
            if self.via_pitch_y_m is not None:
                raise ValueError("via_pitch_y_m must be None when via_layout='2via'")
            pitch_y = None

        expected_count = 2 if self.via_layout == "2via" else 9
        if self.via_centers_m is None:
            cx0 = self.top_copper_length_m / 2.0
            if self.via_layout == "2via":
                centers = ((cx0 - pitch_x / 2.0, 0.0), (cx0 + pitch_x / 2.0, 0.0))
            else:
                assert pitch_y is not None
                centers = tuple(
                    (cx0 + col * pitch_x, row * pitch_y)
                    for row in (-1, 0, 1)
                    for col in (-1, 0, 1)
                )
            source = "auto_from_pitch"
        else:
            centers = _parse_centers(self.via_centers_m)
            if len(centers) != expected_count:
                raise ValueError(
                    f"via_centers_m must contain {expected_count} centres for via_layout={self.via_layout!r}, got {len(centers)}"
                )
            source = "explicit"
        object.__setattr__(self, "via_centers_m", centers)

        inner_r = self.via_finished_diameter_m / 2.0
        outer_r = inner_r + self.via_plating_thickness_m
        outer_d = 2.0 * outer_r

        # --- vias must stay inside BOTH copper strips (annulus included) ---
        for idx, (cx, cy) in enumerate(centers):
            for layer, length, width in (
                ("top", self.top_copper_length_m, self.top_copper_width_m),
                ("bottom", self.bottom_copper_length_m, self.bottom_copper_width_m),
            ):
                inside = (
                    cx - outer_r >= -_LEN_TOL_M
                    and cx + outer_r <= length + _LEN_TOL_M
                    and cy - outer_r >= -width / 2.0 - _LEN_TOL_M
                    and cy + outer_r <= width / 2.0 + _LEN_TOL_M
                )
                if not inside:
                    raise ValueError(
                        f"via {idx} at ({cx}, {cy}) m with outer radius {outer_r} m does not fit inside the "
                        f"{layer} copper strip (length {length} m, width {width} m)"
                    )

        # --- non-overlap / no touching between barrels ---
        for i in range(len(centers)):
            for j in range(i + 1, len(centers)):
                dist = math.hypot(centers[i][0] - centers[j][0], centers[i][1] - centers[j][1])
                if dist <= outer_d + _LEN_TOL_M:
                    raise ValueError(
                        f"vias {i} and {j} overlap or touch: centre distance {dist} m <= outer diameter {outer_d} m"
                    )

        # --- frequencies: non-empty, positive, strictly increasing, uniformly spaced ---
        if isinstance(self.frequencies_hz, (str, bytes)) or not isinstance(self.frequencies_hz, (tuple, list)):
            raise ValueError(f"frequencies_hz must be a non-empty sequence of Hz values, got {self.frequencies_hz!r}")
        if len(self.frequencies_hz) == 0:
            raise ValueError("frequencies_hz must contain at least one positive frequency")
        freqs = tuple(
            _require_positive_real(f"frequencies_hz[{idx}]", f) for idx, f in enumerate(self.frequencies_hz)
        )
        for idx in range(1, len(freqs)):
            if freqs[idx] <= freqs[idx - 1]:
                raise ValueError(f"frequencies_hz must be strictly increasing, got {list(freqs)}")
        step: float | None = None
        if len(freqs) > 1:
            step = (freqs[-1] - freqs[0]) / (len(freqs) - 1)
            for idx in range(len(freqs) - 1):
                delta = freqs[idx + 1] - freqs[idx]
                if not math.isclose(delta, step, rel_tol=1e-9, abs_tol=0.0):
                    raise ValueError(
                        "frequencies_hz must be uniformly spaced when more than one frequency is given "
                        f"(single LinearStep sweep limit), got {list(freqs)}"
                    )
        object.__setattr__(self, "frequencies_hz", freqs)

        # --- mesh / solver tolerances ---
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
            max_len = _require_positive_real("mesh_max_length_m", self.mesh_max_length_m)
            object.__setattr__(self, "mesh_max_length_m", max_len)
        if self.mesh_max_elements is not None:
            max_elem = _require_int("mesh_max_elements", self.mesh_max_elements, minimum=1)
            object.__setattr__(self, "mesh_max_elements", max_elem)
        if self.cores is not None:
            cores = _require_int("cores", self.cores, minimum=1)
            object.__setattr__(self, "cores", cores)

        # --- derived (non-field) geometry attributes ---
        object.__setattr__(self, "via_inner_radius_m", inner_r)
        object.__setattr__(self, "via_outer_radius_m", outer_r)
        object.__setattr__(self, "via_outer_diameter_m", outer_d)
        object.__setattr__(self, "dielectric_gap_m", gap)
        object.__setattr__(self, "top_copper_z_min_m", self.via_barrel_length_m - self.top_copper_thickness_m)
        object.__setattr__(self, "top_copper_z_max_m", self.via_barrel_length_m)
        object.__setattr__(self, "bottom_copper_z_min_m", 0.0)
        object.__setattr__(self, "bottom_copper_z_max_m", self.bottom_copper_thickness_m)
        object.__setattr__(self, "via_centers_resolved_m", centers)
        object.__setattr__(self, "via_positions_source", source)
        object.__setattr__(self, "frequency_step_hz", step)

    def live_region_pad_mm(self) -> list[float]:
        """Padding list ``[+X, -X, +Y, -Y, +Z, -Z]`` in mm for the live Region.

        Live AEDT external current terminals must border the problem region (the
        block benchmark recorded ``Illegal external terminal ... must border the
        edge of the problem region`` for padded +/-X).  The live runner therefore
        clamps +/-X padding to zero and uses an ``Absolute Offset`` on +/-Y and
        +/-Z equal to ``region_padding_percent`` of half the largest copper span
        (default: 100 % of 6 mm -> 6 mm on each Y/Z side).
        """
        span_mm = max(
            _to_mm(self.top_copper_length_m),
            _to_mm(self.bottom_copper_length_m),
            _to_mm(self.top_copper_width_m),
            _to_mm(self.bottom_copper_width_m),
            _to_mm(self.via_barrel_length_m),
        )
        pad = float(f"{0.5 * span_mm * self.region_padding_percent / 100.0:.12g}")
        return [0.0, 0.0, pad, pad, pad, pad]

    # -- serialization ------------------------------------------------------
    def to_dict(self) -> dict[str, Any]:
        """JSON-ready dict of the declared configuration fields (SI units)."""
        data = asdict(self)
        data["via_centers_m"] = _json_ready(data["via_centers_m"])
        data["frequencies_hz"] = list(data["frequencies_hz"])
        return data

    # -- geometry / API plan -------------------------------------------------
    def to_geometry_plan(self) -> dict[str, Any]:
        """Pure geometry + material/excitation/boundary/report plan in mm.

        The returned dict never claims execution.  It lists the ordered box/cylinder
        primitives with mm coordinates, the boolean operations that turn them into a
        single copper conductor with annular via barrels, and the PyAEDT plan for
        materials, terminals, eddy-effect boundary, mesh/setup/sweep and report
        quantities.
        """
        mm = _to_mm
        mat = self.copper_material_name
        r_in = self.via_inner_radius_m
        r_out = self.via_outer_radius_m
        barrel_len = self.via_barrel_length_m
        centers = self.via_centers_resolved_m

        z_bottom_min = 0.0
        z_bottom_max = mm(self.bottom_copper_thickness_m)
        z_top_min = mm(self.top_copper_z_min_m)
        z_top_max = mm(self.top_copper_z_max_m)

        objects: list[dict[str, Any]] = [
            {
                "order": 1,
                "op": "box",
                "name": TOP_COPPER_NAME,
                "material": mat,
                "origin_mm": [0.0, mm(-self.top_copper_width_m / 2.0), z_top_min],
                "size_mm": [
                    mm(self.top_copper_length_m),
                    mm(self.top_copper_width_m),
                    mm(self.top_copper_thickness_m),
                ],
                "role": "top copper strip; current inlet terminal on its x-min (x=0) face",
            },
            {
                "order": 2,
                "op": "box",
                "name": BOTTOM_COPPER_NAME,
                "material": mat,
                "origin_mm": [0.0, mm(-self.bottom_copper_width_m / 2.0), z_bottom_min],
                "size_mm": [
                    mm(self.bottom_copper_length_m),
                    mm(self.bottom_copper_width_m),
                    mm(self.bottom_copper_thickness_m),
                ],
                "role": "bottom copper strip; current outlet terminal on its x-min (x=0) face",
            },
        ]
        order = 3
        barrel_names: list[str] = []
        for idx, (cx, cy) in enumerate(centers):
            outer_name = _via_barrel_name(idx)
            hole_name = _via_hole_name(idx)
            cutout_name = _via_cutout_name(idx)
            base = [mm(cx), mm(cy), 0.0]
            barrel_names.append(outer_name)
            objects.append(
                {
                    "order": order,
                    "op": "cylinder",
                    "name": outer_name,
                    "material": mat,
                    "orientation": "Z",
                    "base_center_mm": list(base),
                    "radius_mm": mm(r_out),
                    "height_mm": mm(barrel_len),
                    "num_sides": 0,
                    "role": f"via {idx} outer copper barrel blank (full stack height)",
                }
            )
            order += 1
            objects.append(
                {
                    "order": order,
                    "op": "cylinder",
                    "name": hole_name,
                    "material": "vacuum",
                    "orientation": "Z",
                    "base_center_mm": list(base),
                    "radius_mm": mm(r_in),
                    "height_mm": mm(barrel_len),
                    "num_sides": 0,
                    "role": f"via {idx} finished-hole subtraction tool (inner radius)",
                }
            )
            order += 1
            objects.append(
                {
                    "order": order,
                    "op": "subtract",
                    "blank": [outer_name],
                    "tool": [hole_name],
                    "keep_originals": False,
                    "result": f"{outer_name} becomes annular plated barrel (r_in={mm(r_in)} mm, r_out={mm(r_out)} mm)",
                }
            )
            order += 1
            objects.append(
                {
                    "order": order,
                    "op": "cylinder",
                    "name": cutout_name,
                    "material": "vacuum",
                    "orientation": "Z",
                    "base_center_mm": list(base),
                    "radius_mm": mm(r_out),
                    "height_mm": mm(barrel_len),
                    "num_sides": 0,
                    "role": f"via {idx} clearance-hole tool for top and bottom strips (radius = barrel outer radius)",
                }
            )
            order += 1
            objects.append(
                {
                    "order": order,
                    "op": "subtract",
                    "blank": [TOP_COPPER_NAME, BOTTOM_COPPER_NAME],
                    "tool": [cutout_name],
                    "keep_originals": False,
                    "result": f"top and bottom strips opened to barrel outer radius at via {idx}; through-hole stays clear after unite",
                }
            )
            order += 1

        unite_names = [TOP_COPPER_NAME, BOTTOM_COPPER_NAME] + barrel_names
        objects.append(
            {
                "order": order,
                "op": "unite",
                "assignment": unite_names,
                "purge": False,
                "keep_originals": False,
                "result_name": TOP_COPPER_NAME,
                "role": "merge strips and annular barrels into one conducting copper body",
            }
        )
        order += 1
        live_region_pad_mm = self.live_region_pad_mm()
        objects.append(
            {
                "order": order,
                "op": "region",
                "name": REGION_NAME,
                "material": "vacuum",
                "pad_value": self.region_padding_percent,
                "pad_type": "Percentage Offset",
                "live_pad_type": "Absolute Offset",
                "live_pad_value_mm": list(live_region_pad_mm),
                "live_note": (
                    "The live runner clamps +/-X padding to 0 mm and uses Absolute Offset "
                    "on +/-Y and +/-Z so the two x-min current terminal faces border the Region."
                ),
                "role": "bounding air/vacuum region around all copper",
            }
        )

        top_terminal_center = [0.0, 0.0, mm(self.top_copper_z_min_m + self.top_copper_thickness_m / 2.0)]
        bottom_terminal_center = [0.0, 0.0, mm(self.bottom_copper_thickness_m / 2.0)]
        setup_freq = _hz_to_aedt_string(self.frequencies_hz[0])
        sweep_plan: dict[str, Any] | None = None
        if len(self.frequencies_hz) > 1:
            sweep_plan = {
                "target": "setup.add_eddy_current_sweep",
                "kwargs": {
                    "sweep_type": "LinearStep",
                    "start_frequency": self.frequencies_hz[0],
                    "stop_frequency": self.frequencies_hz[-1],
                    "step_size": self.frequency_step_hz,
                    "units": "Hz",
                    "clear": True,
                    "save_all_fields": False,
                },
                "expected_points_hz": list(self.frequencies_hz),
            }

        length_mesh_plan: dict[str, Any] | None = None
        if self.mesh_max_length_m is not None or self.mesh_max_elements is not None:
            length_mesh_plan = {
                "target": "m3d.mesh.assign_length_mesh",
                "kwargs": {
                    "assignment": [TOP_COPPER_NAME],
                    "inside_selection": True,
                    "maximum_length": (
                        None
                        if self.mesh_max_length_m is None
                        else f"{mm(self.mesh_max_length_m):.12g}mm"
                    ),
                    "maximum_elements": self.mesh_max_elements,
                    "name": MESH_OP_NAME,
                },
            }

        return {
            "schema_version": PLAN_SCHEMA_VERSION,
            "model_scope": MODEL_SCOPE,
            "hardware_release_status": HARDWARE_RELEASE_STATUS,
            "units": {
                "config": "SI (m, S/m, Hz, A)",
                "geometry_plan": "mm (explicit _mm suffixes; AEDT model_units set to 'mm')",
                "frequency_api_strings": "AEDT unit strings such as '100kHz' / '1MHz'",
            },
            "stackup_mm": {
                "bottom_copper_z_min_mm": z_bottom_min,
                "bottom_copper_z_max_mm": z_bottom_max,
                "dielectric_gap_mm": mm(self.dielectric_gap_m),
                "top_copper_z_min_mm": z_top_min,
                "top_copper_z_max_mm": z_top_max,
                "via_barrel_z_min_mm": 0.0,
                "via_barrel_z_max_mm": mm(barrel_len),
                "top_copper_length_mm": mm(self.top_copper_length_m),
                "top_copper_width_mm": mm(self.top_copper_width_m),
                "top_copper_thickness_mm": mm(self.top_copper_thickness_m),
                "bottom_copper_length_mm": mm(self.bottom_copper_length_m),
                "bottom_copper_width_mm": mm(self.bottom_copper_width_m),
                "bottom_copper_thickness_mm": mm(self.bottom_copper_thickness_m),
            },
            "via_array": {
                "layout": self.via_layout,
                "via_count": len(centers),
                "positions_source": self.via_positions_source,
                "pitch_x_mm": mm(self.via_pitch_m),
                "pitch_y_mm": None if self.via_pitch_y_m is None else mm(self.via_pitch_y_m),
                "finished_inner_diameter_mm": mm(self.via_finished_diameter_m),
                "plating_thickness_mm": mm(self.via_plating_thickness_m),
                "outer_diameter_mm": mm(self.via_outer_diameter_m),
                "inner_radius_mm": mm(r_in),
                "outer_radius_mm": mm(r_out),
                "barrel_length_mm": mm(barrel_len),
                "centers_xy_mm": [[mm(cx), mm(cy)] for cx, cy in centers],
                "capture_pads_modeled": False,
                "antipads_modeled": False,
                "centers_order_note": "2via: [-x, +x]; 3x3: rows y=-pitch,0,+pitch, columns x=-pitch,0,+pitch",
            },
            "material_plan": {
                "copper": {
                    "name": mat,
                    "conductivity_s_per_m": self.copper_conductivity_s_per_m,
                    "relative_permeability": "not modified by runner (non-magnetic copper assumption; verify in AEDT)",
                    "api_calls": [
                        {"target": "m3d.materials.add_material", "kwargs": {"name": mat}},
                        {"target": "material.conductivity", "kwargs": {"value_s_per_m": self.copper_conductivity_s_per_m}},
                        {"target": "material.update", "kwargs": {}},
                    ],
                    "note": "custom project material; solver dielectric/displacement current disabled at boundary step",
                },
                "air_region": {"name": REGION_NAME, "material": "vacuum", "padding_percent": self.region_padding_percent},
            },
            "objects": objects,
            "post_geometry_phases": [
                "region",
                "eddy_effects",
                "terminals",
                "optional_mesh",
                "setup",
                "optional_sweep",
                "save_project",
                "analyze_once",
                "post_solve_check",
                "save_after_solve",
                "best_effort_postprocess",
                "release_desktop_in_finally",
            ],
            "excitation_plan": {
                "type": "conduction_current_terminal_faces",
                "current_rms_a": self.current_rms_a,
                "phase": "0deg",
                "solid": True,
                "terminals": [
                    {
                        "name": TERMINAL_IN_NAME,
                        "object_after_unite": TOP_COPPER_NAME,
                        "face_rule": "planar face of united copper body whose centre is nearest the expected point",
                        "expected_face_center_mm": top_terminal_center,
                        "swap_direction": False,
                        "role": "current enters top strip at x-min face",
                    },
                    {
                        "name": TERMINAL_OUT_NAME,
                        "object_after_unite": TOP_COPPER_NAME,
                        "face_rule": "planar face of united copper body whose centre is nearest the expected point",
                        "expected_face_center_mm": bottom_terminal_center,
                        "swap_direction": True,
                        "role": "current leaves bottom strip at x-min face",
                    },
                ],
                "api_calls": [
                    {
                        "target": "m3d.assign_current",
                        "kwargs": {
                            "face_select": "nearest planar face centre to expected top point",
                            "expected_face_center_mm": top_terminal_center,
                            "amplitude_a": self.current_rms_a,
                            "phase": "0deg",
                            "solid": True,
                            "swap_direction": False,
                            "name": TERMINAL_IN_NAME,
                        },
                    },
                    {
                        "target": "m3d.assign_current",
                        "kwargs": {
                            "face_select": "nearest planar face centre to expected bottom point",
                            "expected_face_center_mm": bottom_terminal_center,
                            "amplitude_a": self.current_rms_a,
                            "phase": "0deg",
                            "solid": True,
                            "swap_direction": True,
                            "name": TERMINAL_OUT_NAME,
                        },
                    },
                ],
                "current_convention_note": (
                    "current_rms_a is the intended RMS current. Whether AEDT EddyCurrent treats the numeric "
                    "assign_current amplitude as RMS or peak MUST be confirmed by a real probe/run before using "
                    "P/I_rms^2 to derive an equivalent AC resistance."
                ),
            },
            "boundary_plan": {
                "eddy_effects": {
                    "target": "m3d.eddy_effects_on",
                    "kwargs": {
                        "assignment": [TOP_COPPER_NAME],
                        "enable_eddy_effects": True,
                        "enable_displacement_current": False,
                    },
                    "note": "single united copper conductor: eddy effects on, displacement current off",
                },
                "region": {
                    "target": "m3d.modeler.create_region",
                    "kwargs": {
                        "pad_value": self.region_padding_percent,
                        "pad_type": "Percentage Offset",
                        "name": REGION_NAME,
                    },
                    "live_kwargs": {
                        "pad_value": list(live_region_pad_mm),
                        "pad_type": "Absolute Offset",
                        "name": REGION_NAME,
                    },
                    "live_note": (
                        "Live override: +/-X padding is zero so x-min terminal faces border the Region "
                        "(AEDT external terminal requirement); +/-Y/+-Z padding is Absolute Offset."
                    ),
                },
            },
            "mesh_and_setup_plan": {
                "model_units": "mm",
                "length_mesh_op": length_mesh_plan,
                "setup": {
                    "target": "m3d.create_setup",
                    "kwargs": {"name": self.setup_name, "setup_type": "EddyCurrent"},
                    "props_after_create": {
                        "Frequency": setup_freq,
                        "MaximumPasses": self.maximum_passes,
                        "MinimumPasses": self.minimum_passes,
                        "PercentError": self.percent_error,
                    },
                    "then": ["setup.update()", "read back setup.props and fail on mismatch"],
                },
                "sweep": sweep_plan,
                "frequency_points_hz": list(self.frequencies_hz),
                "cores": self.cores,
                "save_project": {
                    "target": "m3d.save_project",
                    "kwargs": {"file_name": "<workdir>/<project_name>.aedt", "overwrite": True},
                },
                "solve": {
                    "target": "m3d.analyze",
                    "kwargs": {"setup": self.setup_name, "blocking": True, "cores": self.cores},
                    "max_calls": 1,
                    "executed_in_plan": False,
                    "requires_explicit_execute_true": True,
                },
                "post_solve_check": "setup.is_solved must be True; otherwise the run is FAILED",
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
                },
                "primary_candidates": [
                    {
                        "name": "solid_loss_total_w",
                        "expression_candidates": ["SolidLoss"],
                        "unit": "W",
                        "meaning": "total solid (ohmic + eddy) loss over the united copper body at each frequency",
                    },
                    {
                        "name": "ohmic_loss_w",
                        "expression_candidates": ["Ohmic_Loss"],
                        "unit": "W",
                        "meaning": "alternative ohmic-loss expression name; confirm exact name and category on AEDT 2026 R1",
                    },
                ],
                "derived_after_manual_review": [
                    {
                        "name": "R_ac_equivalent_ohm",
                        "formula": "P_total_w / I_rms_a**2",
                        "preconditions": [
                            "loss integrated over the full united copper body",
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
                },
                "do_not_assume": [
                    "exact loss expression names on AEDT 2026 R1 (SolidLoss/Ohmic_Loss candidates only)",
                    "report category string ('AC Magnetic' vs 'EddyCurrent')",
                    "RMS vs peak meaning of assign_current amplitude",
                ],
            },
            "required_postchecks_before_any_verified_label": [
                "solver exit status, setup.is_solved and convergence log saved",
                "mesh convergence across at least two refinement levels",
                "terminal current balance (inlet = outlet) and power balance post-check",
                "RMS-vs-peak excitation convention confirmed and documented",
                "saved project, settings snapshot, raw field/result export with hashes and timestamps",
                "geometry/material/operating-point versions recorded",
            ],
            "limitations": [
                "Coupon model only: two copper strips + vertical plated via barrels; NOT a transformer, winding or full PCB stackup.",
                "No capture pads, antipads, solder mask, dielectric loss, core, temperature dependence or roughness.",
                "Barrel/strip geometry is simplified as a single unified copper body with coaxial barrels.",
                "Plan/API signatures are UNVERIFIED on live AEDT 2026 R1; no solve or mesh convergence exists yet.",
                "Hardware remains NOT_RELEASED.",
            ],
        }


# ---------------------------------------------------------------------------
# Plan payload / dry run
# ---------------------------------------------------------------------------
def _build_plan_payload(config: Via3DConfig) -> dict[str, Any]:
    return {
        "schema_version": PLAN_SCHEMA_VERSION,
        "status": STATUS_DRY_RUN_PLAN,
        "solver": SOLVER_LABEL,
        "api_baseline_note": API_BASELINE_NOTE,
        "executed": False,
        "solve_executed": False,
        "verified_live": False,
        "is_solver_result": False,
        "hardware_release_status": HARDWARE_RELEASE_STATUS,
        "generated_at_utc": _utc_now(),
        "config": config.to_dict(),
        "geometry_plan": config.to_geometry_plan(),
    }


def _dry_run(config: Via3DConfig, workdir: Path) -> dict[str, Any]:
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
        "analyze_calls": 0,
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


# ---------------------------------------------------------------------------
# Live helpers (only reached with execute=True; driven offline with fakes in tests)
# ---------------------------------------------------------------------------
def _select_face_id_near(m3d: Any, object_name: str, target_mm: list[float], *, tol_mm: float = 1e-4) -> int:
    """Return the ID of the planar face whose centre is nearest ``target_mm``."""
    try:
        obj = m3d.modeler[object_name]
    except Exception as exc:
        raise RuntimeError(f"cannot access modeler object {object_name!r}: {exc!r}") from exc
    faces = getattr(obj, "faces", None)
    if not faces:
        raise RuntimeError(f"object {object_name!r} exposes no faces")
    candidates: list[tuple[float, int]] = []
    for face in faces:
        if getattr(face, "is_planar", True) is False:
            continue
        center = getattr(face, "center", None)
        if not isinstance(center, (list, tuple)) or len(center) != 3:
            continue
        try:
            center_f = [float(c) for c in center]
            face_id = int(getattr(face, "id"))
        except (TypeError, ValueError):
            continue
        dist = math.dist(center_f, [float(v) for v in target_mm])
        candidates.append((dist, face_id))
    if not candidates:
        raise RuntimeError(f"no planar face with a numeric centre found on {object_name!r}")
    candidates.sort(key=lambda item: item[0])
    best_dist, best_id = candidates[0]
    if best_dist > tol_mm:
        raise RuntimeError(
            f"no planar face of {object_name!r} near {target_mm} mm (nearest face {best_id} at {best_dist} mm)"
        )
    return best_id


def _to_float_list(values: Any) -> list[float]:
    return [float(v) for v in list(values)]


def _collect_postprocess(m3d: Any, config: Via3DConfig) -> dict[str, Any]:
    """Best-effort enumeration/extraction of loss report quantities (never raises)."""
    out: dict[str, Any] = {
        "attempted": True,
        "ok": False,
        "active_category": None,
        "categories": {},
        "available_quantities": [],
        "loss_expression_candidates": [],
        "extracted": {},
        "errors": [],
        "note": (
            "Best-effort report enumeration/extraction only. Expression names and report categories "
            "vary across AEDT versions; extracted values are UNVERIFIED raw outputs until post-checks pass."
        ),
    }
    post = getattr(m3d, "post", None)
    if post is None:
        out["errors"].append("m3d.post unavailable")
        return out
    for category in ("AC Magnetic", "EddyCurrent"):
        try:
            quantities = post.available_report_quantities(report_category=category, display_type="Data Table")
            qlist = [str(q) for q in list(quantities or [])]
        except Exception as exc:
            out["categories"][category] = {"error": repr(exc)}
            continue
        out["categories"][category] = {"quantities": qlist}
        if qlist and out["active_category"] is None:
            out["active_category"] = category
            out["available_quantities"] = qlist
    if not out["available_quantities"]:
        out["errors"].append("no report quantities returned for 'AC Magnetic' or 'EddyCurrent'")
        return out
    loss_like = [
        q
        for q in out["available_quantities"]
        if any(tok in q.lower() for tok in ("solidloss", "ohmic", "loss"))
    ]
    out["loss_expression_candidates"] = loss_like
    for expr in loss_like[:6]:
        try:
            data = post.get_solution_data(expressions=expr, report_category=out["active_category"])
            if not data:
                out["extracted"][expr] = {"error": "get_solution_data returned falsy"}
                continue
            x_vals, y_vals = data.get_expression_data(expression=expr, formula="real", convert_to_SI=True)
            out["extracted"][expr] = {
                "x_as_returned": _to_float_list(x_vals),
                "value_as_returned": _to_float_list(y_vals),
                "axis_note": (
                    "arrays as returned by get_expression_data(convert_to_SI=True); confirm x-axis units "
                    "(expected Hz) and loss units before use"
                ),
            }
        except Exception as exc:
            out["extracted"][expr] = {"error": repr(exc)}
    out["ok"] = any("value_as_returned" in item for item in out["extracted"].values())
    return out


def _object_names(m3d: Any) -> list[str] | None:
    names = getattr(getattr(m3d, "modeler", None), "object_names", None)
    if names is None:
        return None
    try:
        return [str(x) for x in names]
    except Exception:
        return None


def _capture_aedt_messages(m3d: Any, result: dict[str, Any]) -> bool:
    """Best-effort ``odesktop.GetMessages`` capture before desktop release."""
    odesktop = getattr(m3d, "odesktop", None)
    if odesktop is None or not hasattr(odesktop, "GetMessages"):
        return False
    try:
        raw = odesktop.GetMessages(m3d.project_name, m3d.design_name, 0)
        result["aedt_messages"] = [str(x) for x in (raw or [])]
        result["messages_error"] = None
        return True
    except Exception as exc:  # pragma: no cover - depends on live AEDT
        result["messages_error"] = f"{type(exc).__name__}: {exc}"
        return False


def _capture_profile_entries(m3d: Any, setup_name: str, result: dict[str, Any]) -> None:
    """Best-effort solver profile status capture (does not fail the run)."""
    getter = getattr(m3d, "get_profile", None)
    if getter is None:
        return
    try:
        profiles = getter(setup_name)
        entries: list[dict[str, Any]] = []
        for key in list(profiles):
            entry = profiles[key]
            status = getattr(entry, "status", None)
            entries.append({"key": str(key), "status": None if status is None else str(status)})
        result["profile_entries"] = entries
    except Exception as exc:  # pragma: no cover - depends on live AEDT
        result["profile_error"] = f"{type(exc).__name__}: {exc}"


def _capture_solved_diagnostics(
    m3d: Any, config: Via3DConfig, workdir: Path, result: dict[str, Any]
) -> None:
    """Best-effort mesh stats and convergence export after a confirmed solve."""
    if hasattr(m3d, "export_mesh_stats"):
        ms_path = workdir / f"{config.project_name}_meshstats.ms"
        try:
            exported = m3d.export_mesh_stats(setup=config.setup_name, variations="", output_file=str(ms_path))
            ms_file = Path(exported or ms_path)
            if ms_file.exists():
                result["mesh_stats_file"] = str(ms_file)
                result["mesh_stats_text"] = ms_file.read_text(encoding="utf-8", errors="replace")[:50000]
            else:
                result["mesh_stats_error"] = f"export_mesh_stats wrote no file at {ms_file}"
        except Exception as exc:  # pragma: no cover - depends on live AEDT
            result["mesh_stats_error"] = f"{type(exc).__name__}: {exc}"
    if hasattr(m3d, "export_convergence"):
        conv_path = workdir / "convergence.prop"
        try:
            exported = m3d.export_convergence(config.setup_name, variations="", output_file=str(conv_path))
            conv_file = Path(exported or conv_path)
            if conv_file.exists():
                result["convergence_file"] = str(conv_file)
                result["convergence_text"] = conv_file.read_text(encoding="utf-8", errors="replace")[:50000]
            else:
                result["convergence_error"] = f"export_convergence wrote no file at {conv_file}"
        except Exception as exc:  # pragma: no cover - depends on live AEDT
            result["convergence_error"] = f"{type(exc).__name__}: {exc}"


def _execute_live(config: Via3DConfig, workdir: Path, progress: Any | None = None) -> dict[str, Any]:
    """Live AEDT path.  Only called with ``execute=True``; never claims VERIFIED."""
    started = _utc_now()
    result: dict[str, Any] = {
        "schema_version": RESULT_SCHEMA_VERSION,
        "status": STATUS_FAILED,
        "solver": SOLVER_LABEL,
        "api_baseline_note": API_BASELINE_NOTE,
        "execute_requested": True,
        "executed": True,
        "session_opened": False,
        "model_built": False,
        "project_saved": False,
        "project_saved_after_solve": False,
        "solve_executed": False,
        "solve_completed": False,
        "analyze_called": False,
        "analyze_calls": 0,
        "analyze_returned": None,
        "is_solved": None,
        "desktop_released": None,
        "verified_live": False,
        "is_solver_result": False,
        "hardware_release_status": HARDWARE_RELEASE_STATUS,
        "workdir": str(workdir),
        "workdir_created": False,
        "plan_file": None,
        "plan_written": False,
        "result_file": None,
        "result_file_written": False,
        "project_file": str(workdir / f"{config.project_name}.aedt"),
        "settings": config.to_dict(),
        "runtime_solution_type": None,
        "pyaedt_version": None,
        "aedt_version_id_runtime": None,
        "aedt_process_id": None,
        "model_units_readback": None,
        "material_conductivity_readback_s_per_m": None,
        "united_copper_object": None,
        "object_names_after_unite": None,
        "object_names_after_region": None,
        "region": None,
        "terminal_face_ids": {},
        "terminal_props": {},
        "setup_props_readback": {},
        "postprocess": None,
        "aedt_messages": [],
        "messages_error": None,
        "profile_entries": [],
        "profile_error": None,
        "mesh_stats_file": None,
        "mesh_stats_text": None,
        "mesh_stats_error": None,
        "convergence_file": None,
        "convergence_text": None,
        "convergence_error": None,
        "calls": [],
        "warnings": [],
        "error": None,
        "error_stage": None,
        "release_error": None,
        "started_at_utc": started,
        "finished_at_utc": None,
        "note": "",
    }

    # --- workdir preparation (only in execute mode) ---
    existed = workdir.exists()
    try:
        workdir.mkdir(parents=True, exist_ok=True)
        if not workdir.is_dir():
            raise NotADirectoryError(str(workdir))
        result["workdir_created"] = not existed
    except Exception as exc:
        result["error_stage"] = "workdir"
        result["error"] = f"{type(exc).__name__}: {exc}"
        result["finished_at_utc"] = _utc_now()
        result["note"] = "FAILED before any AEDT interaction: workdir could not be prepared."
        return result

    # --- plan snapshot written before launching AEDT ---
    try:
        plan_payload = _build_plan_payload(config)
        plan_path = workdir / PLAN_FILENAME
        _write_json_atomic(plan_path, plan_payload)
        result["plan_file"] = str(plan_path)
        result["plan_written"] = True
    except Exception as exc:
        result["warnings"].append(f"plan write failed: {type(exc).__name__}: {exc}")

    calls: list[dict[str, Any]] = result["calls"]
    m3d: Any = None
    setup: Any = None
    messages_captured = False
    stage = "import"
    try:
        # Lazy import: only execute=True may touch ansys.aedt.core.
        import ansys.aedt.core as aedt_core  # type: ignore

        result["pyaedt_version"] = str(getattr(aedt_core, "__version__", None))
        # --- construct non-graphical Maxwell 3D EddyCurrent session ---
        stage = "construct"
        init_kwargs = {
            "project": result["project_file"],
            "design": config.design_name,
            "solution_type": "EddyCurrent",
            "version": config.aedt_version,
            "non_graphical": True,
            "new_desktop": True,
            "close_on_exit": True,
        }
        m3d = aedt_core.Maxwell3d(**init_kwargs)
        calls.append({"target": "ansys.aedt.core.Maxwell3d", "kwargs": _json_ready(init_kwargs)})
        if m3d is None:
            raise RuntimeError("Maxwell3d(...) returned None")
        result["session_opened"] = True
        try:
            result["runtime_solution_type"] = str(getattr(m3d, "solution_type", None))
        except Exception as exc:  # pragma: no cover - depends on live PyAEDT
            result["warnings"].append(f"reading m3d.solution_type failed: {exc!r}")
        desktop = getattr(m3d, "desktop_class", None)
        try:
            pid_raw = getattr(desktop, "aedt_process_id", None)
            result["aedt_process_id"] = int(pid_raw) if pid_raw is not None else None
        except (TypeError, ValueError):
            result["aedt_process_id"] = None
        if desktop is not None:
            result["aedt_version_id_runtime"] = str(getattr(desktop, "aedt_version_id", None) or "") or None
        _emit_progress(
            progress,
            "session_constructed",
            runtime_solution_type=result["runtime_solution_type"],
            aedt_process_id=result["aedt_process_id"],
            elapsed_s=round(_elapsed_since(started), 2),
        )

        # --- model units mm ---
        stage = "model_units"
        m3d.modeler.model_units = "mm"
        calls.append({"target": "m3d.modeler.model_units", "kwargs": {"value": "mm"}})
        units_readback = str(getattr(m3d.modeler, "model_units", ""))
        result["model_units_readback"] = units_readback
        if units_readback != "mm":
            raise RuntimeError(f"modeler.model_units readback is {units_readback!r}, expected 'mm'")

        # --- custom copper material ---
        stage = "material"
        material = m3d.materials.add_material(config.copper_material_name)
        calls.append({"target": "m3d.materials.add_material", "kwargs": {"name": config.copper_material_name}})
        if material is None or material is False:
            raise RuntimeError("materials.add_material returned falsy")
        material.conductivity = config.copper_conductivity_s_per_m
        calls.append(
            {
                "target": "material.conductivity",
                "kwargs": {"value_s_per_m": config.copper_conductivity_s_per_m},
            }
        )
        mat_updated = material.update()
        calls.append({"target": "material.update", "kwargs": {}})
        if mat_updated is False:
            raise RuntimeError("material.update returned False")
        cond_probe = getattr(material, "conductivity", None)
        cond_probe = getattr(cond_probe, "value", cond_probe)
        try:
            cond_readback: float | None = float(cond_probe)
        except (TypeError, ValueError):
            cond_readback = None
        result["material_conductivity_readback_s_per_m"] = cond_readback
        if cond_readback is not None and not math.isclose(
            cond_readback, config.copper_conductivity_s_per_m, rel_tol=1e-9
        ):
            raise RuntimeError(
                f"material conductivity readback {cond_readback} S/m != requested "
                f"{config.copper_conductivity_s_per_m} S/m"
            )
        _emit_progress(
            progress,
            "material_ready",
            conductivity_readback_s_per_m=cond_readback,
            elapsed_s=round(_elapsed_since(started), 2),
        )

        # --- geometry: boxes, via barrels, clearance holes, unite ---
        mm = _to_mm
        stage = "geometry:top_copper"
        top_origin = [0.0, mm(-config.top_copper_width_m / 2.0), mm(config.top_copper_z_min_m)]
        top_sizes = [
            mm(config.top_copper_length_m),
            mm(config.top_copper_width_m),
            mm(config.top_copper_thickness_m),
        ]
        box = m3d.modeler.create_box(
            origin=top_origin, sizes=top_sizes, name=TOP_COPPER_NAME, material=config.copper_material_name
        )
        calls.append(
            {
                "target": "m3d.modeler.create_box",
                "kwargs": {
                    "origin": top_origin,
                    "sizes": top_sizes,
                    "name": TOP_COPPER_NAME,
                    "material": config.copper_material_name,
                },
            }
        )
        if not box:
            raise RuntimeError("modeler.create_box(top_copper) returned falsy")

        stage = "geometry:bottom_copper"
        bottom_origin = [0.0, mm(-config.bottom_copper_width_m / 2.0), 0.0]
        bottom_sizes = [
            mm(config.bottom_copper_length_m),
            mm(config.bottom_copper_width_m),
            mm(config.bottom_copper_thickness_m),
        ]
        box = m3d.modeler.create_box(
            origin=bottom_origin, sizes=bottom_sizes, name=BOTTOM_COPPER_NAME, material=config.copper_material_name
        )
        calls.append(
            {
                "target": "m3d.modeler.create_box",
                "kwargs": {
                    "origin": bottom_origin,
                    "sizes": bottom_sizes,
                    "name": BOTTOM_COPPER_NAME,
                    "material": config.copper_material_name,
                },
            }
        )
        if not box:
            raise RuntimeError("modeler.create_box(bottom_copper) returned falsy")

        barrel_height = mm(config.via_barrel_length_m)
        barrel_names: list[str] = []
        for idx, (cx, cy) in enumerate(config.via_centers_resolved_m):
            base = [mm(cx), mm(cy), 0.0]
            outer_name = _via_barrel_name(idx)
            hole_name = _via_hole_name(idx)
            cutout_name = _via_cutout_name(idx)
            barrel_names.append(outer_name)

            stage = f"geometry:via_{idx}_barrel_outer"
            outer_kwargs = {
                "orientation": "Z",
                "origin": list(base),
                "radius": mm(config.via_outer_radius_m),
                "height": barrel_height,
                "num_sides": 0,
                "name": outer_name,
                "material": config.copper_material_name,
            }
            outer_cyl = m3d.modeler.create_cylinder(**outer_kwargs)
            calls.append({"target": "m3d.modeler.create_cylinder", "kwargs": dict(outer_kwargs)})
            if not outer_cyl:
                raise RuntimeError(f"modeler.create_cylinder({outer_name}) returned falsy")

            stage = f"geometry:via_{idx}_hole"
            hole_kwargs = {
                "orientation": "Z",
                "origin": list(base),
                "radius": mm(config.via_inner_radius_m),
                "height": barrel_height,
                "num_sides": 0,
                "name": hole_name,
                "material": "vacuum",
            }
            hole_cyl = m3d.modeler.create_cylinder(**hole_kwargs)
            calls.append({"target": "m3d.modeler.create_cylinder", "kwargs": dict(hole_kwargs)})
            if not hole_cyl:
                raise RuntimeError(f"modeler.create_cylinder({hole_name}) returned falsy")

            stage = f"geometry:via_{idx}_subtract_hole"
            subtract_kwargs = {"blank_list": [outer_name], "tool_list": [hole_name], "keep_originals": False}
            ok = m3d.modeler.subtract(**subtract_kwargs)
            calls.append({"target": "m3d.modeler.subtract", "kwargs": dict(subtract_kwargs)})
            if not ok:
                raise RuntimeError(f"modeler.subtract(hole from {outer_name}) returned falsy")

            stage = f"geometry:via_{idx}_plate_cutout"
            cutout_kwargs = {
                "orientation": "Z",
                "origin": list(base),
                "radius": mm(config.via_outer_radius_m),
                "height": barrel_height,
                "num_sides": 0,
                "name": cutout_name,
                "material": "vacuum",
            }
            cutout_cyl = m3d.modeler.create_cylinder(**cutout_kwargs)
            calls.append({"target": "m3d.modeler.create_cylinder", "kwargs": dict(cutout_kwargs)})
            if not cutout_cyl:
                raise RuntimeError(f"modeler.create_cylinder({cutout_name}) returned falsy")

            stage = f"geometry:via_{idx}_subtract_plate_cutout"
            cut_kwargs = {
                "blank_list": [TOP_COPPER_NAME, BOTTOM_COPPER_NAME],
                "tool_list": [cutout_name],
                "keep_originals": False,
            }
            ok = m3d.modeler.subtract(**cut_kwargs)
            calls.append({"target": "m3d.modeler.subtract", "kwargs": dict(cut_kwargs)})
            if not ok:
                raise RuntimeError(f"modeler.subtract(plate cutout for via {idx}) returned falsy")
            _emit_progress(
                progress,
                f"geometry_via_{idx}_done",
                via_index=idx,
                object_names=_object_names(m3d),
                elapsed_s=round(_elapsed_since(started), 2),
            )

        stage = "geometry:unite"
        unite_assignment = [TOP_COPPER_NAME, BOTTOM_COPPER_NAME] + barrel_names
        united = m3d.modeler.unite(assignment=unite_assignment, purge=False, keep_originals=False)
        calls.append(
            {
                "target": "m3d.modeler.unite",
                "kwargs": {"assignment": list(unite_assignment), "purge": False, "keep_originals": False},
            }
        )
        if not united:
            raise RuntimeError("modeler.unite returned falsy")
        result["united_copper_object"] = str(united)
        result["object_names_after_unite"] = _object_names(m3d)
        copper_object_names = [TOP_COPPER_NAME]
        _emit_progress(
            progress,
            "geometry_united",
            united_copper_object=result["united_copper_object"],
            object_names=result["object_names_after_unite"],
            elapsed_s=round(_elapsed_since(started), 2),
        )

        # --- bounding air/vacuum region ---
        # Live AEDT external Current terminals must border the problem region; use
        # zero +/-X padding (Absolute Offset) exactly like the successful block/foil
        # benchmark.  The legacy Percentage Offset plan stays available above.
        stage = "region"
        region_kwargs = {
            "pad_value": config.live_region_pad_mm(),
            "pad_type": "Absolute Offset",
            "name": REGION_NAME,
        }
        region = m3d.modeler.create_region(**region_kwargs)
        calls.append({"target": "m3d.modeler.create_region", "kwargs": _json_ready(region_kwargs)})
        if not region:
            raise RuntimeError("modeler.create_region returned falsy")
        region_info: dict[str, Any] = {
            "name": REGION_NAME,
            "pad_type": "Absolute Offset",
            "pad_value_mm": list(region_kwargs["pad_value"]),
            "bounding_box_mm": None,
            "bounding_box_error": None,
        }
        try:
            region_info["bounding_box_mm"] = _json_ready(region.bounding_box)
        except Exception as exc:
            region_info["bounding_box_error"] = f"{type(exc).__name__}: {exc}"
        result["region"] = region_info
        result["object_names_after_region"] = _object_names(m3d)
        _emit_progress(
            progress,
            "region_created",
            region_bounding_box_mm=region_info["bounding_box_mm"],
            object_names=result["object_names_after_region"],
            elapsed_s=round(_elapsed_since(started), 2),
        )

        # --- eddy effects on the united copper body ---
        stage = "eddy_effects"
        eddy_kwargs = {
            "assignment": list(copper_object_names),
            "enable_eddy_effects": True,
            "enable_displacement_current": False,
        }
        eddy_ok = m3d.eddy_effects_on(**eddy_kwargs)
        calls.append({"target": "m3d.eddy_effects_on", "kwargs": dict(eddy_kwargs)})
        if not eddy_ok:
            raise RuntimeError("eddy_effects_on returned falsy")
        _emit_progress(progress, "eddy_effects_set", elapsed_s=round(_elapsed_since(started), 2))

        # --- current terminals on x-min faces of top and bottom strips ---
        stage = "terminals"
        top_center = [0.0, 0.0, mm(config.top_copper_z_min_m + config.top_copper_thickness_m / 2.0)]
        bottom_center = [0.0, 0.0, mm(config.bottom_copper_thickness_m / 2.0)]
        top_face_id = _select_face_id_near(m3d, TOP_COPPER_NAME, top_center)
        bottom_face_id = _select_face_id_near(m3d, TOP_COPPER_NAME, bottom_center)
        if top_face_id == bottom_face_id:
            raise RuntimeError("top and bottom terminal face selection returned the same face id")
        result["terminal_face_ids"] = {"top_in": top_face_id, "bottom_out": bottom_face_id}

        in_kwargs = {
            "assignment": [top_face_id],
            "amplitude": config.current_rms_a,
            "phase": "0deg",
            "solid": True,
            "swap_direction": False,
            "name": TERMINAL_IN_NAME,
        }
        b_in = m3d.assign_current(**in_kwargs)
        calls.append({"target": "m3d.assign_current", "kwargs": _json_ready(in_kwargs)})
        if not b_in:
            raise RuntimeError("assign_current(I_in) returned falsy")

        out_kwargs = {
            "assignment": [bottom_face_id],
            "amplitude": config.current_rms_a,
            "phase": "0deg",
            "solid": True,
            "swap_direction": True,
            "name": TERMINAL_OUT_NAME,
        }
        b_out = m3d.assign_current(**out_kwargs)
        calls.append({"target": "m3d.assign_current", "kwargs": _json_ready(out_kwargs)})
        if not b_out:
            raise RuntimeError("assign_current(I_out) returned falsy")
        try:
            result["terminal_props"] = {
                "I_in": _json_ready(getattr(b_in, "props", None)),
                "I_out": _json_ready(getattr(b_out, "props", None)),
            }
        except Exception:
            result["terminal_props"] = {}
        _emit_progress(
            progress,
            "terminals_assigned",
            terminal_face_ids=result["terminal_face_ids"],
            elapsed_s=round(_elapsed_since(started), 2),
        )

        # --- optional length-based mesh operation ---
        if config.mesh_max_length_m is not None or config.mesh_max_elements is not None:
            stage = "mesh"
            mesh_kwargs = {
                "assignment": list(copper_object_names),
                "inside_selection": True,
                "maximum_length": (
                    None
                    if config.mesh_max_length_m is None
                    else f"{mm(config.mesh_max_length_m):.12g}mm"
                ),
                "maximum_elements": config.mesh_max_elements,
                "name": MESH_OP_NAME,
            }
            mesh_op = m3d.mesh.assign_length_mesh(**mesh_kwargs)
            calls.append({"target": "m3d.mesh.assign_length_mesh", "kwargs": dict(mesh_kwargs)})
            if mesh_op is None or mesh_op is False:
                raise RuntimeError("mesh.assign_length_mesh returned falsy")
            _emit_progress(progress, "mesh_assigned", elapsed_s=round(_elapsed_since(started), 2))

        # --- EddyCurrent setup, explicit props, readback ---
        stage = "setup"
        setup_kwargs = {"name": config.setup_name, "setup_type": "EddyCurrent"}
        setup = m3d.create_setup(**setup_kwargs)
        calls.append({"target": "m3d.create_setup", "kwargs": dict(setup_kwargs)})
        if not setup:
            raise RuntimeError("create_setup returned falsy")
        props = setup.props
        setup_values = {
            "Frequency": _hz_to_aedt_string(config.frequencies_hz[0]),
            "MaximumPasses": config.maximum_passes,
            "MinimumPasses": config.minimum_passes,
            "PercentError": config.percent_error,
        }
        for key, value in setup_values.items():
            props[key] = value
        calls.append({"target": "setup.props", "kwargs": dict(setup_values)})
        setup.update()
        calls.append({"target": "setup.update", "kwargs": {}})

        readback = {key: props.get(key) for key in ("Frequency", "MaximumPasses", "MinimumPasses", "PercentError")}
        result["setup_props_readback"] = _json_ready(readback)
        if readback.get("Frequency") is None:
            raise RuntimeError("setup.props['Frequency'] is missing after setup.update()")
        for key, expected_int in (("MaximumPasses", config.maximum_passes), ("MinimumPasses", config.minimum_passes)):
            try:
                actual_int = int(float(readback.get(key)))
            except (TypeError, ValueError) as exc:
                raise RuntimeError(f"setup readback {key}={readback.get(key)!r} is not numeric") from exc
            if actual_int != expected_int:
                raise RuntimeError(f"setup readback {key}={actual_int} != requested {expected_int}")
        try:
            actual_pct = float(readback.get("PercentError"))
        except (TypeError, ValueError) as exc:
            raise RuntimeError(f"setup readback PercentError={readback.get('PercentError')!r} is not numeric") from exc
        if not math.isclose(actual_pct, config.percent_error, rel_tol=1e-9, abs_tol=0.0):
            raise RuntimeError(f"setup readback PercentError={actual_pct} != requested {config.percent_error}")
        _emit_progress(
            progress,
            "setup_updated",
            setup_props_readback=result.get("setup_props_readback"),
            elapsed_s=round(_elapsed_since(started), 2),
        )

        # --- optional frequency sweep (uniform list -> one LinearStep subrange) ---
        if len(config.frequencies_hz) > 1:
            stage = "sweep"
            sweep_kwargs = {
                "sweep_type": "LinearStep",
                "start_frequency": config.frequencies_hz[0],
                "stop_frequency": config.frequencies_hz[-1],
                "step_size": config.frequency_step_hz,
                "units": "Hz",
                "clear": True,
                "save_all_fields": False,
            }
            sweep = setup.add_eddy_current_sweep(**sweep_kwargs)
            calls.append({"target": "setup.add_eddy_current_sweep", "kwargs": _json_ready(sweep_kwargs)})
            if sweep is None or sweep is False:
                raise RuntimeError("setup.add_eddy_current_sweep returned falsy")
            _emit_progress(progress, "sweep_added", elapsed_s=round(_elapsed_since(started), 2))

        # --- save before solve ---
        stage = "save_before_solve"
        save_kwargs = {"file_name": result["project_file"], "overwrite": True}
        saved = m3d.save_project(**save_kwargs)
        calls.append({"target": "m3d.save_project", "kwargs": dict(save_kwargs)})
        if not saved:
            raise RuntimeError("save_project returned falsy before analyze")
        result["project_saved"] = True
        result["model_built"] = True
        _emit_progress(progress, "saved_before_solve", elapsed_s=round(_elapsed_since(started), 2))

        # --- the ONLY analyze call in this module ---
        stage = "analyze"
        analyze_kwargs = {"setup": config.setup_name, "blocking": True, "cores": config.cores}
        result["analyze_called"] = True
        result["analyze_calls"] = result["analyze_calls"] + 1
        result["solve_executed"] = True
        _emit_progress(
            progress,
            "analyze_started",
            analyze_kwargs=dict(analyze_kwargs),
            elapsed_s=round(_elapsed_since(started), 2),
        )
        analyze_ret = m3d.analyze(**analyze_kwargs)
        calls.append({"target": "m3d.analyze", "kwargs": dict(analyze_kwargs)})
        result["analyze_returned"] = bool(analyze_ret)
        messages_captured = _capture_aedt_messages(m3d, result)
        _emit_progress(
            progress,
            "analyze_returned",
            analyze_returned=bool(analyze_ret),
            elapsed_s=round(_elapsed_since(started), 2),
        )
        if not analyze_ret:
            raise RuntimeError(f"m3d.analyze returned falsy ({analyze_ret!r})")

        stage = "post_solve_check"
        is_solved_value = bool(setup.is_solved)
        result["is_solved"] = is_solved_value
        if not is_solved_value:
            raise RuntimeError("setup.is_solved is False after analyze(); no solution data to accept")
        result["solve_completed"] = True
        _emit_progress(progress, "solve_confirmed", is_solved=True, elapsed_s=round(_elapsed_since(started), 2))

        # --- solved-state diagnostics (best effort; live methods only) ---
        _capture_profile_entries(m3d, config.setup_name, result)
        _capture_solved_diagnostics(m3d, config, workdir, result)

        # --- save after solve (non-fatal warning if it fails) ---
        stage = "save_after_solve"
        save2_kwargs = {"file_name": result["project_file"], "overwrite": True}
        try:
            saved2 = m3d.save_project(**save2_kwargs)
            calls.append({"target": "m3d.save_project", "kwargs": dict(save2_kwargs)})
            result["project_saved_after_solve"] = bool(saved2)
            if not saved2:
                result["warnings"].append("save_project after solve returned falsy")
        except Exception as exc:
            calls.append({"target": "m3d.save_project", "kwargs": dict(save2_kwargs), "error": repr(exc)})
            result["warnings"].append(f"save_project after solve failed: {exc!r}")

        # --- best-effort report enumeration/extraction ---
        try:
            result["postprocess"] = _collect_postprocess(m3d, config)
        except Exception as exc:  # pragma: no cover - defensive, helper catches internally
            result["postprocess"] = {"attempted": True, "ok": False, "errors": [repr(exc)]}
        _emit_progress(progress, "postprocess_done", elapsed_s=round(_elapsed_since(started), 2))
    except Exception as exc:
        result["error_stage"] = stage
        result["error"] = f"{type(exc).__name__}: {exc}"
        _emit_progress(
            progress,
            "runner_exception",
            error_stage=stage,
            error=result["error"],
            elapsed_s=round(_elapsed_since(started), 2),
        )
    finally:
        if m3d is not None:
            if not messages_captured:
                _capture_aedt_messages(m3d, result)
            _emit_progress(progress, "releasing_desktop", elapsed_s=round(_elapsed_since(started), 2))
            release_kwargs = {"close_projects": True, "close_desktop": True}
            try:
                released = m3d.release_desktop(**release_kwargs)
                calls.append({"target": "m3d.release_desktop", "kwargs": dict(release_kwargs)})
                result["desktop_released"] = bool(released)
                if not released:
                    if result["error"] is None:
                        result["error_stage"] = "release_desktop"
                        result["error"] = "release_desktop returned falsy"
                    else:
                        result["release_error"] = "release_desktop returned falsy"
            except Exception as exc:
                calls.append({"target": "m3d.release_desktop", "kwargs": dict(release_kwargs), "error": repr(exc)})
                result["desktop_released"] = False
                result["release_error"] = f"{type(exc).__name__}: {exc}"
                if result["error"] is None:
                    result["error_stage"] = "release_desktop"
                    result["error"] = result["release_error"]
            _emit_progress(
                progress,
                "desktop_released",
                desktop_released=result.get("desktop_released"),
                elapsed_s=round(_elapsed_since(started), 2),
            )
        else:
            result["desktop_released"] = None

    if result["error"] is None and result["solve_completed"]:
        result["status"] = STATUS_UNVERIFIED_LIVE
        result["note"] = (
            "Live attempt reached analyze() once and setup.is_solved was True. No post-checks "
            "(mesh convergence, current/power balance, RMS-vs-peak excitation, loss validation) were "
            "performed. Status is UNVERIFIED_LIVE at most: never VERIFIED_LIVE, never a hardware result."
        )
    else:
        result["status"] = STATUS_FAILED
        if result["error"] is None:
            result["error"] = "live attempt ended without a completed, confirmed solve"
            result["error_stage"] = result["error_stage"] or "unknown"
        result["note"] = "Live attempt FAILED; the recorded error is real. No solver result is claimed."
    result["finished_at_utc"] = _utc_now()

    # --- persist raw structured result next to the project ---
    result_path = workdir / RESULT_FILENAME
    result["result_file"] = str(result_path)
    result["result_file_written"] = True
    try:
        _write_json_atomic(result_path, result)
    except Exception as exc:
        result["result_file_written"] = False
        result["warnings"].append(f"result write failed: {type(exc).__name__}: {exc}")
    return result


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
def run_via3d_simulation(
    config: Via3DConfig,
    workdir: str | Path,
    execute: bool = False,
    *,
    progress: Any | None = None,
) -> dict[str, Any]:
    """Plan (default) or explicitly attempt a Maxwell 3D EddyCurrent via coupon run.

    Parameters
    ----------
    config:
        Validated :class:`Via3DConfig` (SI units).
    workdir:
        Directory for ``maxwell_via3d_plan.json`` (dry run writes only when the
        directory already exists, and never creates directories) and, in live mode,
        the ``.aedt`` project plus ``maxwell_via3d_result.json``.
    execute:
        ``False`` (default): write the plan JSON if ``workdir`` exists and return
        ``status='UNVERIFIED_DRY_RUN'``.  No ``ansys.aedt.core`` import, no AEDT
        session, no directory creation, no solve.
        ``True``: lazy-import ``ansys.aedt.core``, build the coupon in a
        non-graphical Maxwell 3D ``EddyCurrent`` design, call ``analyze`` at most
        once, check ``setup.is_solved`` and release the desktop in ``finally``.
        Success is at most ``UNVERIFIED_LIVE``; any error returns ``FAILED``.
    """
    if not isinstance(config, Via3DConfig):
        raise TypeError("config must be a Via3DConfig instance")
    if not isinstance(execute, bool):
        raise ValueError(f"execute must be a bool, got {execute!r}")
    workdir_path = Path(workdir)
    if execute:
        return _execute_live(config, workdir_path, progress=progress)
    return _dry_run(config, workdir_path)


__all__ = [
    "Via3DConfig",
    "run_via3d_simulation",
    "PLAN_FILENAME",
    "RESULT_FILENAME",
    "PLAN_SCHEMA_VERSION",
    "RESULT_SCHEMA_VERSION",
    "STATUS_DRY_RUN",
    "STATUS_DRY_RUN_PLAN",
    "STATUS_UNVERIFIED_LIVE",
    "STATUS_FAILED",
    "HARDWARE_RELEASE_STATUS",
    "MODEL_SCOPE",
]
