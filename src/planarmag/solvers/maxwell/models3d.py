"""Config-only Maxwell 3D eddy-current geometry primitives (pure Python, no PyAEDT import).

This module provides reusable, validated data models and JSON-serializable geometry
descriptions for later Maxwell 3D ``EddyCurrent`` modelling:

* :class:`CopperSlab3D` - one rectangular copper slab coupon with DC reference
  quantities, skin depth, mesh intent, terminal-face descriptors and bounding box.
* :class:`ParallelFoilStack3D` - an ideal stack of 2 or 4 parallel copper foils with
  insulation gaps, per-layer box corners (m and mm), opposite/same current pattern
  and a frequency list.  It is structurally compatible with the analytical 1-D Dowell
  ``FoilLayer`` interface and contains **no** terminations, vias, end-windings or 3-D
  edge corrections.
* :class:`ViaArray3D` - a clearly-marked **configuration draft** for a simplified
  via/pad copper array (coaxial cylinders).  It is NOT a real PCB layout, has no
  substrate/traces/antipads and is not DRC-checked or fabrication-ready.
* :func:`pyaedt_geometry_plan` - returns a plain dictionary of planned PyAEDT API
  operations (``create_box`` parameters, and draft ``create_cylinder``/boolean
  operations for the via draft) for consumption by a separate script.  It never
  imports ``ansys``/``pyaedt``, never starts AEDT and never calls ``analyze``.

Status and unit rules
---------------------
* SI units internally; engineering units are presentation-only properties/keys with
  explicit ``_mm`` / ``_mm2`` / ``_mm3`` / ``_mohm`` suffixes.  Note that ``_mohm``
  follows the repository convention for milliohm (1e-3 ohm), not megaohm.
* Every geometry object is a configuration/plan, never a solver result:
  ``is_solver_result=False`` and ``hardware_release_status="NOT_RELEASED"``.
* Importing this module has no side effects and imports only the standard library,
  the dependency-free analytical conductor module and pure-Python adapter constants.

Coordinate convention
---------------------
* A box is defined by its lower corner ``origin`` plus ``sizes`` (all SI metres).
* Conduction is along x (``+x`` or ``-x``), width along y, thickness/stacking along z.
* The 8 box corners are returned in deterministic order: all combinations of
  (x_min|x_max, y_min|y_max, z_min|z_max) with x varying fastest, then y, then z.
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, cast

from planarmag.analytical.conductor import (
    foil_dc_resistance,
    skin_depth,
    via_barrel_area,
    via_dc_resistance,
)
from planarmag.core.constants import COPPER_RHO_20_OHM_M
from planarmag.solvers.maxwell.adapter import API_BASELINE, HARDWARE_RELEASE_STATUS

SCHEMA_VERSION = "maxwell_models3d_v1"
PLAN_SCHEMA_VERSION = "maxwell_3d_geometry_plan_v1"
SUPPORTED_STACK_LAYER_COUNTS = (2, 4)
CURRENT_DIRECTIONS = ("+x", "-x")
CURRENT_PATTERNS = ("opposite", "same")

_VERSION_RE = re.compile(r"^\d{4}\.\d$")
_BOX_CORNER_ORDER_NOTE = (
    "8 corners ordered with x varying fastest, then y, then z: "
    "(x0,y0,z0), (x1,y0,z0), (x0,y1,z0), (x1,y1,z0), "
    "(x0,y0,z1), (x1,y0,z1), (x0,y1,z1), (x1,y1,z1)"
)
_DEFAULT_MATERIAL_NOTE = (
    "If neither conductivity_s_per_m nor rho_ohm_m is supplied, annealed copper at "
    "20 degC (COPPER_RHO_20_OHM_M) is assumed as an L0 material convention, not a "
    "manufacturer material data point."
)


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------
def _require_nonempty_str(name: str, value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string, got {value!r}")
    return value


def _require_finite_real(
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
    if positive and number <= 0.0:
        raise ValueError(f"{name} must be > 0, got {value!r}")
    if nonnegative and number < 0.0:
        raise ValueError(f"{name} must be >= 0, got {value!r}")
    return number


def _require_int(name: str, value: Any, *, minimum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer, got {value!r}")
    if value < minimum:
        raise ValueError(f"{name} must be >= {minimum}, got {value}")
    return value


def _require_bool(name: str, value: Any) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a bool, got {value!r}")
    return value


def _require_vec3(name: str, value: Any) -> tuple[float, float, float]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence) or len(value) != 3:
        raise ValueError(f"{name} must be a 3-element sequence, got {value!r}")
    x, y, z = (_require_finite_real(f"{name}[{i}]", item) for i, item in enumerate(value))
    return (x, y, z)


def _resolve_conduction(
    conductivity_s_per_m: Any,
    rho_ohm_m: Any,
) -> tuple[float, float]:
    """Resolve (conductivity_s_per_m, rho_ohm_m) from either, both or neither input."""
    sigma: float | None = None
    rho: float | None = None
    if conductivity_s_per_m is not None:
        sigma = _require_finite_real("conductivity_s_per_m", conductivity_s_per_m, positive=True)
    if rho_ohm_m is not None:
        rho = _require_finite_real("rho_ohm_m", rho_ohm_m, positive=True)
    if sigma is None and rho is None:
        rho = COPPER_RHO_20_OHM_M
        sigma = 1.0 / rho
    elif sigma is None:
        assert rho is not None
        sigma = 1.0 / rho
    elif rho is None:
        rho = 1.0 / sigma
    else:
        reciprocal = 1.0 / sigma
        if not math.isclose(rho, reciprocal, rel_tol=1.0e-6, abs_tol=0.0):
            raise ValueError(
                f"conductivity_s_per_m ({sigma!r}) and rho_ohm_m ({rho!r}) are inconsistent: "
                f"1/conductivity = {reciprocal!r} differs from rho_ohm_m "
                "(relative tolerance 1e-6)"
            )
    return sigma, rho


def _normalize_per_layer_positive(name: str, value: Any, n_layers: int) -> tuple[float, ...]:
    """Accept a positive scalar (broadcast) or a length-n_layers sequence; return floats."""
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        return (_require_finite_real(name, value, positive=True),) * n_layers
    items = tuple(value)
    if len(items) != n_layers:
        raise ValueError(f"{name} must have exactly n_layers={n_layers} entries, got {len(items)}")
    return tuple(_require_finite_real(f"{name}[{i}]", item, positive=True) for i, item in enumerate(items))


def _normalize_frequencies(value: Any) -> tuple[float, ...]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise ValueError(f"frequencies_hz must be a non-empty sequence of positive frequencies, got {value!r}")
    items = tuple(value)
    if not items:
        raise ValueError("frequencies_hz must not be empty")
    return tuple(_require_finite_real(f"frequencies_hz[{i}]", item, positive=True) for i, item in enumerate(items))


def _require_mesh(value: Any) -> "MeshSettings3D":
    if not isinstance(value, MeshSettings3D):
        raise ValueError(f"mesh must be a MeshSettings3D instance, got {type(value).__name__}")
    return value


def _require_material_name(value: Any) -> str:
    material_name = _require_nonempty_str("material_name", value)
    if material_name == "Region":
        raise ValueError("material_name must not be 'Region'")
    return material_name


def _box_corners(
    origin: Sequence[float],
    sizes: Sequence[float],
) -> tuple[tuple[float, float, float], ...]:
    x0, y0, z0 = float(origin[0]), float(origin[1]), float(origin[2])
    x1, y1, z1 = x0 + float(sizes[0]), y0 + float(sizes[1]), z0 + float(sizes[2])
    return (
        (x0, y0, z0),
        (x1, y0, z0),
        (x0, y1, z0),
        (x1, y1, z0),
        (x0, y0, z1),
        (x1, y0, z1),
        (x0, y1, z1),
        (x1, y1, z1),
    )


def _to_lists(points: Sequence[Sequence[float]]) -> list[list[float]]:
    return [[float(component) for component in point] for point in points]


def _vec_mm(vec_m: Sequence[float]) -> list[float]:
    return [float(component) * 1.0e3 for component in vec_m]


def _validate_aedt_version(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not _VERSION_RE.match(value):
        raise ValueError(f"aedt_version must look like '2026.1' or be None, got {value!r}")
    return value


# ---------------------------------------------------------------------------
# Mesh settings
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class MeshSettings3D:
    """Mesh intent for a 3-D eddy-current model (configuration only, not applied).

    ``max_element_length_m`` / ``min_element_length_m`` are length targets for the
    bulk conductor mesh; ``skin_depth_elements`` is the desired number of elements
    across one skin depth in the conductor at the lowest frequency of interest.
    These are planning values only: no mesh API call is executed by this module and
    no mesh convergence is claimed.
    """

    max_element_length_m: float = 1.0e-3
    min_element_length_m: float | None = None
    skin_depth_elements: int = 2

    def __post_init__(self) -> None:
        max_length = _require_finite_real("max_element_length_m", self.max_element_length_m, positive=True)
        object.__setattr__(self, "max_element_length_m", max_length)
        if self.min_element_length_m is not None:
            min_length = _require_finite_real("min_element_length_m", self.min_element_length_m, positive=True)
            if min_length > max_length:
                raise ValueError(
                    f"min_element_length_m ({min_length}) must be <= max_element_length_m ({max_length})"
                )
            object.__setattr__(self, "min_element_length_m", min_length)
        object.__setattr__(
            self,
            "skin_depth_elements",
            _require_int("skin_depth_elements", self.skin_depth_elements, minimum=1),
        )

    @property
    def max_element_length_mm(self) -> float:
        return self.max_element_length_m * 1.0e3

    @property
    def min_element_length_mm(self) -> float | None:
        if self.min_element_length_m is None:
            return None
        return self.min_element_length_m * 1.0e3

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION,
            "model_type": "MeshSettings3D",
            "max_element_length_m": self.max_element_length_m,
            "max_element_length_mm": self.max_element_length_mm,
            "min_element_length_m": self.min_element_length_m,
            "min_element_length_mm": self.min_element_length_mm,
            "skin_depth_elements": self.skin_depth_elements,
            "note": (
                "Mesh targets are configuration intent only; no mesh API call is executed by models3d "
                "and no mesh convergence is verified."
            ),
        }


# ---------------------------------------------------------------------------
# Copper slab coupon
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class CopperSlab3D:
    """One rectangular copper slab for a Maxwell 3D eddy-current coupon study.

    Geometry: length along x, width along y, thickness along z, lower corner at
    ``origin_m``.  Current is carried along ``current_direction`` (``"+x"`` or
    ``"-x"``) with RMS magnitude ``current_rms_a``.  Supply either
    ``conductivity_s_per_m`` or ``rho_ohm_m`` (if both are supplied they must be
    reciprocal within a relative tolerance of 1e-6); if neither is supplied annealed
    copper at 20 degC (``COPPER_RHO_20_OHM_M``) is assumed as an L0 convention.

    Derived quantities are analytical/config references only.  ``dc_resistance_ohm``
    is ``L / (sigma * w * t)``; ``dc_reference_loss_w`` is an I^2 R DC reference and
    is NOT an AC/eddy-current loss result.  No end/contact resistance, skin-effect
    AC resistance, temperature rise or termination geometry is included.
    """

    name: str = "copper_slab"
    length_m: float = 10.0e-3
    width_m: float = 3.0e-3
    thickness_m: float = 35.0e-6
    conductivity_s_per_m: float | None = None
    rho_ohm_m: float | None = None
    frequency_hz: float = 100.0e3
    current_rms_a: float = 1.0
    origin_m: tuple[float, float, float] = (0.0, 0.0, 0.0)
    current_direction: str = "+x"
    mesh: MeshSettings3D = field(default_factory=MeshSettings3D)
    material_name: str = "copper"

    def __post_init__(self) -> None:
        name = _require_nonempty_str("name", self.name)
        if name == "Region":
            raise ValueError("name must not collide with the air region name 'Region'")
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "material_name", _require_material_name(self.material_name))

        length = _require_finite_real("length_m", self.length_m, positive=True)
        width = _require_finite_real("width_m", self.width_m, positive=True)
        thickness = _require_finite_real("thickness_m", self.thickness_m, positive=True)
        object.__setattr__(self, "length_m", length)
        object.__setattr__(self, "width_m", width)
        object.__setattr__(self, "thickness_m", thickness)

        sigma, rho = _resolve_conduction(self.conductivity_s_per_m, self.rho_ohm_m)
        object.__setattr__(self, "conductivity_s_per_m", sigma)
        object.__setattr__(self, "rho_ohm_m", rho)

        object.__setattr__(
            self, "frequency_hz", _require_finite_real("frequency_hz", self.frequency_hz, positive=True)
        )
        object.__setattr__(
            self, "current_rms_a", _require_finite_real("current_rms_a", self.current_rms_a, positive=True)
        )
        object.__setattr__(self, "origin_m", _require_vec3("origin_m", self.origin_m))
        if self.current_direction not in CURRENT_DIRECTIONS:
            raise ValueError(
                f"current_direction must be one of {CURRENT_DIRECTIONS}, got {self.current_direction!r}"
            )
        _require_mesh(self.mesh)

    # -- presentation unit conversions -------------------------------------
    @property
    def length_mm(self) -> float:
        return self.length_m * 1.0e3

    @property
    def width_mm(self) -> float:
        return self.width_m * 1.0e3

    @property
    def thickness_mm(self) -> float:
        return self.thickness_m * 1.0e3

    # -- derived analytical quantities -------------------------------------
    @property
    def cross_section_area_m2(self) -> float:
        return self.width_m * self.thickness_m

    @property
    def volume_m3(self) -> float:
        return self.length_m * self.width_m * self.thickness_m

    @property
    def volume_mm3(self) -> float:
        return self.volume_m3 * 1.0e9

    @property
    def dc_resistance_ohm(self) -> float:
        """R_dc = L / (sigma * w * t) = rho * L / (w * t)."""
        return self.length_m / (cast(float, self.conductivity_s_per_m) * self.width_m * self.thickness_m)

    @property
    def dc_resistance_mohm(self) -> float:
        return self.dc_resistance_ohm * 1.0e3

    @property
    def current_sign(self) -> int:
        return 1 if self.current_direction == "+x" else -1

    @property
    def current_direction_vector(self) -> tuple[float, float, float]:
        return (float(self.current_sign), 0.0, 0.0)

    @property
    def current_density_magnitude_a_per_m2(self) -> float:
        return self.current_rms_a / self.cross_section_area_m2

    @property
    def skin_depth_m(self) -> float:
        """Skin depth at ``frequency_hz`` for mu_r = 1 (analytical conductor helper)."""
        return skin_depth(self.frequency_hz, cast(float, self.rho_ohm_m))

    @property
    def skin_depth_mm(self) -> float:
        return self.skin_depth_m * 1.0e3

    @property
    def thickness_over_skin_depth(self) -> float:
        return self.thickness_m / self.skin_depth_m

    @property
    def dc_reference_voltage_v(self) -> float:
        """I_rms * R_dc: DC reference only, not an AC impedance voltage."""
        return self.current_rms_a * self.dc_resistance_ohm

    @property
    def dc_reference_loss_w(self) -> float:
        """I_rms^2 * R_dc: DC reference only, NOT an AC/eddy-current loss result."""
        return self.current_rms_a**2 * self.dc_resistance_ohm

    # -- geometry -----------------------------------------------------------
    def corners_m(self) -> list[list[float]]:
        return _to_lists(_box_corners(self.origin_m, (self.length_m, self.width_m, self.thickness_m)))

    def corners_mm(self) -> list[list[float]]:
        return [[component * 1.0e3 for component in corner] for corner in self.corners_m()]

    def bounding_box_m(self) -> dict[str, list[float]]:
        x0, y0, z0 = self.origin_m
        return {
            "min_m": [x0, y0, z0],
            "max_m": [x0 + self.length_m, y0 + self.width_m, z0 + self.thickness_m],
            "size_m": [self.length_m, self.width_m, self.thickness_m],
        }

    def bounding_box_mm(self) -> dict[str, list[float]]:
        box = self.bounding_box_m()
        return {
            "min_mm": _vec_mm(box["min_m"]),
            "max_mm": _vec_mm(box["max_m"]),
            "size_mm": _vec_mm(box["size_m"]),
        }

    def _terminal_face(
        self,
        terminal: str,
        role: str,
        plane: str,
        coordinate_m: float,
        normal_outward: list[int],
    ) -> dict[str, Any]:
        verb = "current enters" if role == "current_in" else "current leaves"
        return {
            "terminal": terminal,
            "role": role,
            "object_name": self.name,
            "axis": "x",
            "plane": plane,
            "coordinate_m": coordinate_m,
            "coordinate_mm": coordinate_m * 1.0e3,
            "normal_outward": list(normal_outward),
            "selector": f"{self.name}:{plane}",
            "expected_area_m2": self.cross_section_area_m2,
            "expected_area_mm2": self.cross_section_area_m2 * 1.0e6,
            "face_id_resolved": False,
            "description": (
                f"End face of object {self.name!r} on plane {plane} (x = {coordinate_m:.12g} m); "
                f"{verb} the conductor through this face."
            ),
            "selection_note": (
                "Geometric face descriptor only. Resolve the actual AEDT face id at runtime after "
                "create_box and verify its area against expected_area_m2; no face id is fabricated here."
            ),
        }

    def terminal_faces(self) -> list[dict[str, Any]]:
        """Return face/terminal selection descriptors for current inlet and outlet faces."""
        x_min = self.origin_m[0]
        x_max = x_min + self.length_m
        if self.current_sign > 0:
            in_plane, in_coord = "x_min", x_min
            out_plane, out_coord = "x_max", x_max
        else:
            in_plane, in_coord = "x_max", x_max
            out_plane, out_coord = "x_min", x_min
        in_normal = [-1, 0, 0] if in_plane == "x_min" else [1, 0, 0]
        out_normal = [-1, 0, 0] if out_plane == "x_min" else [1, 0, 0]
        return [
            self._terminal_face("terminal_in", "current_in", in_plane, in_coord, in_normal),
            self._terminal_face("terminal_out", "current_out", out_plane, out_coord, out_normal),
        ]

    def to_dict(self) -> dict[str, Any]:
        x0, y0, z0 = self.origin_m
        return {
            "schema_version": SCHEMA_VERSION,
            "model_type": "CopperSlab3D",
            "name": self.name,
            "material_name": self.material_name,
            "dimensions": {
                "length_m": self.length_m,
                "length_mm": self.length_mm,
                "width_m": self.width_m,
                "width_mm": self.width_mm,
                "thickness_m": self.thickness_m,
                "thickness_mm": self.thickness_mm,
            },
            "material": {
                "conductivity_s_per_m": self.conductivity_s_per_m,
                "rho_ohm_m": self.rho_ohm_m,
                "relative_permeability": 1.0,
                "note": _DEFAULT_MATERIAL_NOTE,
            },
            "operating_point": {
                "frequency_hz": self.frequency_hz,
                "frequency_khz": self.frequency_hz * 1.0e-3,
                "current_rms_a": self.current_rms_a,
                "current_direction": self.current_direction,
                "current_sign": self.current_sign,
                "current_direction_vector": list(self.current_direction_vector),
            },
            "mesh": self.mesh.to_dict(),
            "geometry": {
                "convention": (
                    "Lower corner origin; length along x, width along y, thickness along z; "
                    "SI metres internally. " + _BOX_CORNER_ORDER_NOTE
                ),
                "origin_m": [x0, y0, z0],
                "origin_mm": _vec_mm((x0, y0, z0)),
                "sizes_m": [self.length_m, self.width_m, self.thickness_m],
                "sizes_mm": [self.length_mm, self.width_mm, self.thickness_mm],
                "bounding_box_m": self.bounding_box_m(),
                "bounding_box_mm": self.bounding_box_mm(),
                "corners_m": self.corners_m(),
                "corners_mm": self.corners_mm(),
            },
            "derived": {
                "cross_section_area_m2": self.cross_section_area_m2,
                "cross_section_area_mm2": self.cross_section_area_m2 * 1.0e6,
                "volume_m3": self.volume_m3,
                "volume_mm3": self.volume_mm3,
                "dc_resistance_ohm": self.dc_resistance_ohm,
                "dc_resistance_mohm": self.dc_resistance_mohm,
                "dc_reference_voltage_v": self.dc_reference_voltage_v,
                "dc_reference_loss_w": self.dc_reference_loss_w,
                "current_density_magnitude_a_per_m2": self.current_density_magnitude_a_per_m2,
                "current_density_magnitude_a_per_mm2": self.current_density_magnitude_a_per_m2 * 1.0e-6,
                "skin_depth_m": self.skin_depth_m,
                "skin_depth_mm": self.skin_depth_mm,
                "thickness_over_skin_depth": self.thickness_over_skin_depth,
                "thickness_over_mesh_max_element_length": self.thickness_m / self.mesh.max_element_length_m,
                "skin_depth_over_mesh_max_element_length": self.skin_depth_m / self.mesh.max_element_length_m,
            },
            "terminal_faces": self.terminal_faces(),
            "geometry_scope": "ideal_rectangular_copper_slab_config_only_not_a_pcb_or_winding",
            "includes_termination_geometry": False,
            "is_solver_result": False,
            "hardware_release_status": HARDWARE_RELEASE_STATUS,
            "limitations": [
                "Config/geometry description only; no AEDT session, model build or solve is performed.",
                "Ideal rectangular slab: no contacts, vias, core, insulation or PCB stackup.",
                "DC reference quantities (I^2*R_dc) are not AC/eddy-current loss results; no thermal or tolerance model.",
                "Hardware remains NOT_RELEASED.",
            ],
        }

    def pyaedt_geometry_plan(self, **kwargs: Any) -> dict[str, Any]:
        """Convenience wrapper for :func:`pyaedt_geometry_plan`."""
        return pyaedt_geometry_plan(self, **kwargs)


# ---------------------------------------------------------------------------
# Parallel foil stack
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class ParallelFoilStack3D:
    """Ideal stack of 2 or 4 parallel rectangular copper foils along +z.

    ``n_layers`` must be 2 or 4 (the supported reference stack sizes).
    ``thickness_m``, ``width_m``, ``length_m`` and ``current_rms_a`` accept either a
    positive scalar (broadcast to every layer) or a per-layer sequence of length
    ``n_layers``; after construction they are normalized to per-layer tuples and
    exposed as ``thicknesses_m`` / ``widths_m`` / ``lengths_m`` / ``currents_rms_a``.
    ``insulation_thickness_m`` is the copper-to-copper gap between adjacent layers
    along z and must be > 0 so that copper boxes never touch or overlap.

    Current pattern: layer 1 (lowest z) has sign +1.  ``"opposite"`` alternates
    ``+I, -I, +I, -I, ...`` (closed magnetic window when layer sheet currents
    balance); ``"same"`` gives ``+I`` on every layer (non-zero net sheet current;
    the 1-D Dowell reference rejects such a stack unless a return layer is added
    outside this geometry).

    Reference interface: the layer list is in bottom-to-top stack order in SI
    units with signed RMS currents.  ``to_dowell_foil_layers()`` returns dictionaries
    with exactly the fields of ``planarmag.solvers.dowell.engine.FoilLayer``
    (``layer_id``, ``thickness_m``, ``width_m``, ``current_rms_a``), and
    ``reference_stack()`` provides the same layers plus ``length_m``.  Terminations,
    end-windings, vias, core and 3-D edge/end corrections are deliberately excluded.
    """

    name: str = "foil_stack"
    n_layers: int = 2
    thickness_m: float | Sequence[float] = 70.0e-6
    width_m: float | Sequence[float] = 3.0e-3
    length_m: float | Sequence[float] = 10.0e-3
    insulation_thickness_m: float = 70.0e-6
    current_pattern: str = "opposite"
    current_rms_a: float | Sequence[float] = 1.0
    frequencies_hz: Sequence[float] = (100.0e3, 200.0e3)
    origin_m: tuple[float, float, float] = (0.0, 0.0, 0.0)
    conductivity_s_per_m: float | None = None
    rho_ohm_m: float | None = None
    mesh: MeshSettings3D = field(default_factory=MeshSettings3D)
    material_name: str = "copper"

    def __post_init__(self) -> None:
        name = _require_nonempty_str("name", self.name)
        if name == "Region":
            raise ValueError("name must not collide with the air region name 'Region'")
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "material_name", _require_material_name(self.material_name))

        n_layers = _require_int("n_layers", self.n_layers, minimum=1)
        if n_layers not in SUPPORTED_STACK_LAYER_COUNTS:
            raise ValueError(
                f"n_layers must be 2 or 4 (supported parallel foil stack sizes), got {n_layers}"
            )
        object.__setattr__(self, "n_layers", n_layers)

        object.__setattr__(self, "thickness_m", _normalize_per_layer_positive("thickness_m", self.thickness_m, n_layers))
        object.__setattr__(self, "width_m", _normalize_per_layer_positive("width_m", self.width_m, n_layers))
        object.__setattr__(self, "length_m", _normalize_per_layer_positive("length_m", self.length_m, n_layers))
        object.__setattr__(self, "current_rms_a", _normalize_per_layer_positive("current_rms_a", self.current_rms_a, n_layers))

        insulation = _require_finite_real("insulation_thickness_m", self.insulation_thickness_m, positive=True)
        object.__setattr__(self, "insulation_thickness_m", insulation)

        if self.current_pattern not in CURRENT_PATTERNS:
            raise ValueError(f"current_pattern must be one of {CURRENT_PATTERNS}, got {self.current_pattern!r}")
        object.__setattr__(self, "frequencies_hz", _normalize_frequencies(self.frequencies_hz))
        object.__setattr__(self, "origin_m", _require_vec3("origin_m", self.origin_m))

        sigma, rho = _resolve_conduction(self.conductivity_s_per_m, self.rho_ohm_m)
        object.__setattr__(self, "conductivity_s_per_m", sigma)
        object.__setattr__(self, "rho_ohm_m", rho)
        _require_mesh(self.mesh)

        # Defense in depth: copper z-intervals must be strictly separated.
        self._validate_non_overlap(self._layer_z_ranges())

    # -- normalized per-layer accessors ------------------------------------
    @property
    def layer_ids(self) -> tuple[str, ...]:
        return tuple(f"{self.name}_L{i + 1}" for i in range(self.n_layers))

    @property
    def thicknesses_m(self) -> tuple[float, ...]:
        return cast(tuple[float, ...], self.thickness_m)

    @property
    def widths_m(self) -> tuple[float, ...]:
        return cast(tuple[float, ...], self.width_m)

    @property
    def lengths_m(self) -> tuple[float, ...]:
        return cast(tuple[float, ...], self.length_m)

    @property
    def currents_rms_a(self) -> tuple[float, ...]:
        """Per-layer current RMS magnitudes (always positive)."""
        return cast(tuple[float, ...], self.current_rms_a)

    @property
    def thicknesses_mm(self) -> list[float]:
        return [value * 1.0e3 for value in self.thicknesses_m]

    @property
    def widths_mm(self) -> list[float]:
        return [value * 1.0e3 for value in self.widths_m]

    @property
    def lengths_mm(self) -> list[float]:
        return [value * 1.0e3 for value in self.lengths_m]

    @property
    def insulation_thickness_mm(self) -> float:
        return self.insulation_thickness_m * 1.0e3

    @property
    def frequencies_khz(self) -> list[float]:
        return [value * 1.0e-3 for value in self.frequencies_hz]

    @property
    def origin_mm(self) -> list[float]:
        return _vec_mm(self.origin_m)

    @property
    def current_signs(self) -> tuple[int, ...]:
        if self.current_pattern == "same":
            return (1,) * self.n_layers
        return tuple(1 if index % 2 == 0 else -1 for index in range(self.n_layers))

    @property
    def signed_currents_rms_a(self) -> tuple[float, ...]:
        return tuple(sign * magnitude for sign, magnitude in zip(self.current_signs, self.currents_rms_a))

    # -- stack geometry -----------------------------------------------------
    def _layer_z_ranges(self) -> list[tuple[float, float]]:
        z = self.origin_m[2]
        ranges: list[tuple[float, float]] = []
        for thickness in self.thicknesses_m:
            ranges.append((z, z + thickness))
            z = z + thickness + self.insulation_thickness_m
        return ranges

    def _validate_non_overlap(self, ranges: Sequence[tuple[float, float]]) -> None:
        ids = self.layer_ids
        for index in range(len(ranges) - 1):
            lower_top = ranges[index][1]
            upper_bottom = ranges[index + 1][0]
            if lower_top >= upper_bottom:
                raise ValueError(
                    f"copper layer overlap/touch detected between {ids[index]!r} (z_top={lower_top} m) and "
                    f"{ids[index + 1]!r} (z_bottom={upper_bottom} m); insulation_thickness_m must be > 0"
                )

    @property
    def stack_height_m(self) -> float:
        return sum(self.thicknesses_m) + (self.n_layers - 1) * self.insulation_thickness_m

    @property
    def stack_height_mm(self) -> float:
        return self.stack_height_m * 1.0e3

    @property
    def net_sheet_current_a_per_m(self) -> float:
        """Signed sum of layer sheet currents ``sum(I_k / w_k)`` (zero closes the 1-D window)."""
        return sum(
            sign * magnitude / width
            for sign, magnitude, width in zip(self.current_signs, self.currents_rms_a, self.widths_m)
        )

    @property
    def magnetic_window_closed(self) -> bool:
        """True when the signed layer sheet currents balance (Dowell closed-window condition)."""
        scale = sum(abs(magnitude / width) for magnitude, width in zip(self.currents_rms_a, self.widths_m))
        return abs(self.net_sheet_current_a_per_m) <= max(1.0e-12, 1.0e-9 * scale)

    def non_overlap_check(self) -> dict[str, Any]:
        """Return pairwise non-overlap evidence for the copper layer z-intervals."""
        ranges = self._layer_z_ranges()
        ids = self.layer_ids
        overlaps: list[dict[str, Any]] = []
        for lower in range(len(ranges)):
            for upper in range(lower + 1, len(ranges)):
                gap = ranges[upper][0] - ranges[lower][1]
                if gap <= 0.0:
                    overlaps.append({"layers": [ids[lower], ids[upper]], "gap_m": gap})
        adjacent_gaps = [ranges[index + 1][0] - ranges[index][1] for index in range(len(ranges) - 1)]
        return {
            "ok": not overlaps,
            "checked_pairs": len(ranges) * (len(ranges) - 1) // 2,
            "adjacent_gaps_m": adjacent_gaps,
            "adjacent_gaps_mm": [gap * 1.0e3 for gap in adjacent_gaps],
            "minimum_adjacent_gap_m": min(adjacent_gaps) if adjacent_gaps else None,
            "overlaps": overlaps,
            "intervals": [
                {
                    "layer_index": index + 1,
                    "layer_id": ids[index],
                    "z_bottom_m": ranges[index][0],
                    "z_top_m": ranges[index][1],
                }
                for index in range(len(ranges))
            ],
        }

    def box_layers(self) -> list[dict[str, Any]]:
        """Return per-layer box geometry (origin, size, 8 corners) in both m and mm."""
        x0, y0, _ = self.origin_m
        z_ranges = self._layer_z_ranges()
        records: list[dict[str, Any]] = []
        for index in range(self.n_layers):
            z_bottom, z_top = z_ranges[index]
            length = self.lengths_m[index]
            width = self.widths_m[index]
            thickness = self.thicknesses_m[index]
            sign = self.current_signs[index]
            magnitude = self.currents_rms_a[index]
            origin = (x0, y0, z_bottom)
            sizes = (length, width, thickness)
            corners_m = _to_lists(_box_corners(origin, sizes))
            corners_mm = [[component * 1.0e3 for component in corner] for corner in corners_m]
            gap_to_next = self.insulation_thickness_m if index < self.n_layers - 1 else None
            dc_resistance = foil_dc_resistance(length, width, thickness, cast(float, self.rho_ohm_m))
            records.append(
                {
                    "layer_index": index + 1,
                    "layer_id": self.layer_ids[index],
                    "name": self.layer_ids[index],
                    "thickness_m": thickness,
                    "thickness_mm": thickness * 1.0e3,
                    "width_m": width,
                    "width_mm": width * 1.0e3,
                    "length_m": length,
                    "length_mm": length * 1.0e3,
                    "origin_m": [x0, y0, z_bottom],
                    "origin_mm": _vec_mm((x0, y0, z_bottom)),
                    "sizes_m": [length, width, thickness],
                    "sizes_mm": _vec_mm((length, width, thickness)),
                    "max_m": [x0 + length, y0 + width, z_top],
                    "max_mm": _vec_mm((x0 + length, y0 + width, z_top)),
                    "z_bottom_m": z_bottom,
                    "z_top_m": z_top,
                    "z_bottom_mm": z_bottom * 1.0e3,
                    "z_top_mm": z_top * 1.0e3,
                    "gap_to_next_m": gap_to_next,
                    "gap_to_next_mm": None if gap_to_next is None else gap_to_next * 1.0e3,
                    "current_sign": sign,
                    "current_rms_magnitude_a": magnitude,
                    "current_rms_signed_a": sign * magnitude,
                    "volume_m3": length * width * thickness,
                    "volume_mm3": length * width * thickness * 1.0e9,
                    "dc_resistance_ohm": dc_resistance,
                    "dc_resistance_mohm": dc_resistance * 1.0e3,
                    "corners_m": corners_m,
                    "corners_mm": corners_mm,
                }
            )
        return records

    def corners_m(self) -> list[list[list[float]]]:
        """Per-layer box corner coordinates in metres (8 corners per layer)."""
        return [record["corners_m"] for record in self.box_layers()]

    def corners_mm(self) -> list[list[list[float]]]:
        """Per-layer box corner coordinates in millimetres (8 corners per layer)."""
        return [record["corners_mm"] for record in self.box_layers()]

    def bounding_box_m(self) -> dict[str, list[float]]:
        x0, y0, z0 = self.origin_m
        length = max(self.lengths_m)
        width = max(self.widths_m)
        height = self.stack_height_m
        return {
            "min_m": [x0, y0, z0],
            "max_m": [x0 + length, y0 + width, z0 + height],
            "size_m": [length, width, height],
        }

    def bounding_box_mm(self) -> dict[str, list[float]]:
        box = self.bounding_box_m()
        return {
            "min_mm": _vec_mm(box["min_m"]),
            "max_mm": _vec_mm(box["max_m"]),
            "size_mm": _vec_mm(box["size_m"]),
        }

    def terminal_faces(self) -> list[dict[str, Any]]:
        """Per-layer inlet/outlet face descriptors (2 faces per layer, no resolved face ids)."""
        x0 = self.origin_m[0]
        faces: list[dict[str, Any]] = []
        for record in self.box_layers():
            sign = record["current_sign"]
            x_min = x0
            x_max = x0 + record["length_m"]
            if sign > 0:
                in_plane, in_coord = "x_min", x_min
                out_plane, out_coord = "x_max", x_max
            else:
                in_plane, in_coord = "x_max", x_max
                out_plane, out_coord = "x_min", x_min
            area = record["width_m"] * record["thickness_m"]
            for terminal, role, plane, coord in (
                ("terminal_in", "current_in", in_plane, in_coord),
                ("terminal_out", "current_out", out_plane, out_coord),
            ):
                normal = [-1, 0, 0] if plane == "x_min" else [1, 0, 0]
                verb = "current enters" if role == "current_in" else "current leaves"
                faces.append(
                    {
                        "layer_index": record["layer_index"],
                        "layer_id": record["layer_id"],
                        "object_name": record["layer_id"],
                        "terminal": terminal,
                        "role": role,
                        "axis": "x",
                        "plane": plane,
                        "coordinate_m": coord,
                        "coordinate_mm": coord * 1.0e3,
                        "normal_outward": normal,
                        "selector": f"{record['layer_id']}:{plane}",
                        "expected_area_m2": area,
                        "expected_area_mm2": area * 1.0e6,
                        "face_id_resolved": False,
                        "description": (
                            f"End face of layer {record['layer_id']!r} on plane {plane} "
                            f"(x = {coord:.12g} m); {verb} the layer through this face."
                        ),
                        "selection_note": (
                            "Geometric face descriptor only (termination hardware is NOT modelled). Resolve "
                            "the actual AEDT face id at runtime after create_box and verify its area against "
                            "expected_area_m2; no face id is fabricated here."
                        ),
                    }
                )
        return faces

    def skin_depths_m(self) -> list[float]:
        """Skin depth at each frequency in ``frequencies_hz`` for mu_r = 1."""
        return [skin_depth(frequency, cast(float, self.rho_ohm_m)) for frequency in self.frequencies_hz]

    # -- reference-compatible interfaces -----------------------------------
    def reference_stack(self) -> dict[str, Any]:
        """Reference-compatible stack description (SI, stack order, signed RMS currents).

        The layer dictionaries contain exactly the fields used by the analytical
        1-D Dowell ``FoilLayer`` plus ``length_m`` for 3-D/FEM coupon geometry.
        Includes no termination or 3-D edge corrections.
        """
        layers = [
            {
                "layer_id": record["layer_id"],
                "thickness_m": record["thickness_m"],
                "width_m": record["width_m"],
                "length_m": record["length_m"],
                "current_rms_a": record["current_rms_signed_a"],
            }
            for record in self.box_layers()
        ]
        return {
            "units": "SI",
            "stack_order": "bottom_to_top_z_ascending",
            "layer_ids": list(self.layer_ids),
            "layers": layers,
            "frequencies_hz": list(self.frequencies_hz),
            "frequencies_khz": self.frequencies_khz,
            "rho_ohm_m": self.rho_ohm_m,
            "conductivity_s_per_m": self.conductivity_s_per_m,
            "magnetic_window_closed": self.magnetic_window_closed,
            "net_sheet_current_a_per_m": self.net_sheet_current_a_per_m,
            "includes_termination": False,
            "includes_3d_edge_correction": False,
            "note": (
                "Reference-compatible layer stack: same layer order, SI geometry and signed RMS "
                "currents as planarmag.solvers.dowell.engine.FoilLayer. Terminations, vias, "
                "end-windings and 3-D edge corrections are excluded."
            ),
        }

    def to_dowell_foil_layers(self) -> list[dict[str, Any]]:
        """Return dicts unpackable as ``FoilLayer(**row)`` for the 1-D Dowell reference."""
        return [
            {
                "layer_id": row["layer_id"],
                "thickness_m": row["thickness_m"],
                "width_m": row["width_m"],
                "current_rms_a": row["current_rms_a"],
            }
            for row in self.reference_stack()["layers"]
        ]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION,
            "model_type": "ParallelFoilStack3D",
            "name": self.name,
            "material_name": self.material_name,
            "n_layers": self.n_layers,
            "layer_ids": list(self.layer_ids),
            "dimensions": {
                "thickness_m": list(self.thicknesses_m),
                "thickness_mm": self.thicknesses_mm,
                "width_m": list(self.widths_m),
                "width_mm": self.widths_mm,
                "length_m": list(self.lengths_m),
                "length_mm": self.lengths_mm,
                "insulation_thickness_m": self.insulation_thickness_m,
                "insulation_thickness_mm": self.insulation_thickness_mm,
                "stack_height_m": self.stack_height_m,
                "stack_height_mm": self.stack_height_mm,
            },
            "electrical": {
                "current_pattern": self.current_pattern,
                "current_rms_magnitude_a": list(self.currents_rms_a),
                "current_signs": list(self.current_signs),
                "current_rms_signed_a": list(self.signed_currents_rms_a),
                "frequencies_hz": list(self.frequencies_hz),
                "frequencies_khz": self.frequencies_khz,
                "skin_depths_m": self.skin_depths_m(),
                "skin_depths_mm": [value * 1.0e3 for value in self.skin_depths_m()],
                "net_sheet_current_a_per_m": self.net_sheet_current_a_per_m,
                "magnetic_window_closed": self.magnetic_window_closed,
            },
            "material": {
                "conductivity_s_per_m": self.conductivity_s_per_m,
                "rho_ohm_m": self.rho_ohm_m,
                "relative_permeability": 1.0,
                "note": _DEFAULT_MATERIAL_NOTE,
            },
            "mesh": self.mesh.to_dict(),
            "origin_m": list(self.origin_m),
            "origin_mm": self.origin_mm,
            "geometry_convention": (
                "Conduction along x (sign per layer), width along y, copper layers stacked along +z "
                "with insulation_thickness_m copper-to-copper gaps. " + _BOX_CORNER_ORDER_NOTE
            ),
            "layers": self.box_layers(),
            "terminal_faces": self.terminal_faces(),
            "non_overlap_check": self.non_overlap_check(),
            "bounding_box_m": self.bounding_box_m(),
            "bounding_box_mm": self.bounding_box_mm(),
            "reference_interface": self.reference_stack(),
            "geometry_scope": "ideal_parallel_foil_stack_config_only_no_termination_no_3d_edge_correction_not_a_pcb",
            "includes_termination": False,
            "includes_3d_edge_correction": False,
            "is_solver_result": False,
            "hardware_release_status": HARDWARE_RELEASE_STATUS,
            "limitations": [
                "Config/geometry description only; no AEDT session, model build or solve is performed.",
                "Ideal rectangular foils only: no terminations, vias, end-windings, core, substrate or insulation qualification.",
                "No 3-D edge, end-effect, proximity/termination or current-sharing correction is included.",
                "Same-direction stacks carry a non-zero net sheet current and do not close the 1-D magnetic window on their own.",
                "Frequency list is configuration data for later studies; no sweep or field solution is set up here.",
                "Hardware remains NOT_RELEASED.",
            ],
        }

    def pyaedt_geometry_plan(self, **kwargs: Any) -> dict[str, Any]:
        """Convenience wrapper for :func:`pyaedt_geometry_plan`."""
        return pyaedt_geometry_plan(self, **kwargs)


# ---------------------------------------------------------------------------
# Via array configuration draft
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class ViaArray3D:
    """CONFIGURATION DRAFT of a simplified via/pad copper array - NOT a real PCB.

    Each via is represented by coaxial copper cylinders: a hollow barrel (outer
    radius ``finished_diameter_m/2 + plating_thickness_m``, inner bore radius
    ``finished_diameter_m/2``) spanning ``barrel_length_m`` along z, plus a bottom
    and a top pad disk of thickness ``pad_thickness_m`` and diameter
    ``pad_diameter_m`` (defaults to the barrel outer diameter).  Only these simplified
    dimensions and positions are generated; substrate, traces, antipads, solder mask,
    clearance/creepage, DRC, thermal and manufacturing checks are NOT modelled and
    this is NOT a real PCB layout.  ``dc_barrel_resistance_ohm`` ignores pad spreading
    and current crowding.
    """

    name: str = "via_array_draft"
    n_rows: int = 1
    n_cols: int = 2
    pitch_x_m: float = 2.0e-3
    pitch_y_m: float = 2.0e-3
    finished_diameter_m: float = 0.3e-3
    plating_thickness_m: float = 35.0e-6
    pad_diameter_m: float | None = None
    pad_thickness_m: float = 35.0e-6
    barrel_length_m: float = 1.6e-3
    min_pad_clearance_m: float = 0.0
    origin_m: tuple[float, float, float] = (0.0, 0.0, 0.0)
    conductivity_s_per_m: float | None = None
    rho_ohm_m: float | None = None
    material_name: str = "copper"
    mesh: MeshSettings3D = field(default_factory=MeshSettings3D)

    def __post_init__(self) -> None:
        name = _require_nonempty_str("name", self.name)
        if name == "Region":
            raise ValueError("name must not collide with the air region name 'Region'")
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "material_name", _require_material_name(self.material_name))

        n_rows = _require_int("n_rows", self.n_rows, minimum=1)
        n_cols = _require_int("n_cols", self.n_cols, minimum=1)
        object.__setattr__(self, "n_rows", n_rows)
        object.__setattr__(self, "n_cols", n_cols)

        pitch_x = _require_finite_real("pitch_x_m", self.pitch_x_m, positive=True)
        pitch_y = _require_finite_real("pitch_y_m", self.pitch_y_m, positive=True)
        finished = _require_finite_real("finished_diameter_m", self.finished_diameter_m, positive=True)
        plating = _require_finite_real("plating_thickness_m", self.plating_thickness_m, positive=True)
        pad_thickness = _require_finite_real("pad_thickness_m", self.pad_thickness_m, positive=True)
        barrel_length = _require_finite_real("barrel_length_m", self.barrel_length_m, positive=True)
        clearance = _require_finite_real("min_pad_clearance_m", self.min_pad_clearance_m, nonnegative=True)
        origin = _require_vec3("origin_m", self.origin_m)
        sigma, rho = _resolve_conduction(self.conductivity_s_per_m, self.rho_ohm_m)
        _require_mesh(self.mesh)

        outer_diameter = finished + 2.0 * plating
        if self.pad_diameter_m is None:
            pad_diameter = outer_diameter
        else:
            pad_diameter = _require_finite_real("pad_diameter_m", self.pad_diameter_m, positive=True)
            if pad_diameter < outer_diameter:
                raise ValueError(
                    f"pad_diameter_m ({pad_diameter}) must be >= barrel outer diameter "
                    f"finished_diameter_m + 2*plating_thickness_m ({outer_diameter})"
                )
        if 2.0 * pad_thickness >= barrel_length:
            raise ValueError(
                f"pad_thickness_m ({pad_thickness}) overlaps or touches the opposite pad for "
                f"barrel_length_m ({barrel_length}): requires 2*pad_thickness_m < barrel_length_m"
            )
        if n_cols > 1 and pitch_x < pad_diameter + clearance:
            raise ValueError(
                f"insufficient pad spacing along x: pitch_x_m ({pitch_x}) < pad_diameter_m + "
                f"min_pad_clearance_m ({pad_diameter + clearance}); via pads would overlap"
            )
        if n_rows > 1 and pitch_y < pad_diameter + clearance:
            raise ValueError(
                f"insufficient pad spacing along y: pitch_y_m ({pitch_y}) < pad_diameter_m + "
                f"min_pad_clearance_m ({pad_diameter + clearance}); via pads would overlap"
            )

        object.__setattr__(self, "pitch_x_m", pitch_x)
        object.__setattr__(self, "pitch_y_m", pitch_y)
        object.__setattr__(self, "finished_diameter_m", finished)
        object.__setattr__(self, "plating_thickness_m", plating)
        object.__setattr__(self, "pad_diameter_m", pad_diameter)
        object.__setattr__(self, "pad_thickness_m", pad_thickness)
        object.__setattr__(self, "barrel_length_m", barrel_length)
        object.__setattr__(self, "min_pad_clearance_m", clearance)
        object.__setattr__(self, "origin_m", origin)
        object.__setattr__(self, "conductivity_s_per_m", sigma)
        object.__setattr__(self, "rho_ohm_m", rho)

    # -- presentation unit conversions -------------------------------------
    @property
    def pitch_x_mm(self) -> float:
        return self.pitch_x_m * 1.0e3

    @property
    def pitch_y_mm(self) -> float:
        return self.pitch_y_m * 1.0e3

    @property
    def finished_diameter_mm(self) -> float:
        return self.finished_diameter_m * 1.0e3

    @property
    def plating_thickness_mm(self) -> float:
        return self.plating_thickness_m * 1.0e3

    @property
    def pad_thickness_mm(self) -> float:
        return self.pad_thickness_m * 1.0e3

    @property
    def barrel_length_mm(self) -> float:
        return self.barrel_length_m * 1.0e3

    @property
    def origin_mm(self) -> list[float]:
        return _vec_mm(self.origin_m)

    # -- derived dimensions ------------------------------------------------
    @property
    def n_vias(self) -> int:
        return self.n_rows * self.n_cols

    @property
    def barrel_inner_diameter_m(self) -> float:
        return self.finished_diameter_m

    @property
    def barrel_outer_diameter_m(self) -> float:
        return self.finished_diameter_m + 2.0 * self.plating_thickness_m

    @property
    def barrel_inner_radius_m(self) -> float:
        return 0.5 * self.finished_diameter_m

    @property
    def barrel_outer_radius_m(self) -> float:
        return 0.5 * self.barrel_outer_diameter_m

    @property
    def pad_diameter_mm(self) -> float:
        return cast(float, self.pad_diameter_m) * 1.0e3

    @property
    def barrel_outer_diameter_mm(self) -> float:
        return self.barrel_outer_diameter_m * 1.0e3

    @property
    def pad_radius_m(self) -> float:
        return 0.5 * cast(float, self.pad_diameter_m)

    @property
    def barrel_copper_area_m2(self) -> float:
        """Annular barrel copper area; matches analytical ``via_barrel_area``."""
        return via_barrel_area(self.finished_diameter_m, self.plating_thickness_m)

    @property
    def dc_barrel_resistance_ohm(self) -> float:
        """Single straight-barrel DC resistance; excludes pads, spreading and crowding."""
        return via_dc_resistance(
            self.finished_diameter_m,
            self.plating_thickness_m,
            self.barrel_length_m,
            cast(float, self.rho_ohm_m),
        )

    def via_entries(self) -> list[dict[str, Any]]:
        """Return per-via simplified cylinder geometry (centre, radii, z-ranges) in m and mm."""
        x0, y0, z0 = self.origin_m
        z_top = z0 + self.barrel_length_m
        area = self.barrel_copper_area_m2
        resistance = self.dc_barrel_resistance_ohm
        entries: list[dict[str, Any]] = []
        index = 0
        for row in range(self.n_rows):
            for col in range(self.n_cols):
                index += 1
                x = x0 + col * self.pitch_x_m
                y = y0 + row * self.pitch_y_m
                via_id = f"{self.name}_r{row + 1}c{col + 1}"
                bottom_pad_z = [z0, z0 + self.pad_thickness_m]
                top_pad_z = [z_top - self.pad_thickness_m, z_top]
                entries.append(
                    {
                        "via_id": via_id,
                        "row": row,
                        "col": col,
                        "index": index,
                        "center_xy_m": [x, y],
                        "center_xy_mm": [x * 1.0e3, y * 1.0e3],
                        "barrel_origin_m": [x, y, z0],
                        "barrel_origin_mm": [x * 1.0e3, y * 1.0e3, z0 * 1.0e3],
                        "barrel_outer_radius_m": self.barrel_outer_radius_m,
                        "barrel_outer_radius_mm": self.barrel_outer_radius_m * 1.0e3,
                        "barrel_inner_radius_m": self.barrel_inner_radius_m,
                        "barrel_inner_radius_mm": self.barrel_inner_radius_m * 1.0e3,
                        "barrel_height_m": self.barrel_length_m,
                        "barrel_height_mm": self.barrel_length_mm,
                        "pad_radius_m": self.pad_radius_m,
                        "pad_radius_mm": self.pad_radius_m * 1.0e3,
                        "pad_thickness_m": self.pad_thickness_m,
                        "pad_thickness_mm": self.pad_thickness_mm,
                        "bottom_pad_origin_m": [x, y, bottom_pad_z[0]],
                        "bottom_pad_origin_mm": [x * 1.0e3, y * 1.0e3, bottom_pad_z[0] * 1.0e3],
                        "top_pad_origin_m": [x, y, top_pad_z[0]],
                        "top_pad_origin_mm": [x * 1.0e3, y * 1.0e3, top_pad_z[0] * 1.0e3],
                        "z_range_m": [z0, z_top],
                        "z_range_mm": [z0 * 1.0e3, z_top * 1.0e3],
                        "bottom_pad_z_range_m": bottom_pad_z,
                        "bottom_pad_z_range_mm": [bottom_pad_z[0] * 1.0e3, bottom_pad_z[1] * 1.0e3],
                        "top_pad_z_range_m": top_pad_z,
                        "top_pad_z_range_mm": [top_pad_z[0] * 1.0e3, top_pad_z[1] * 1.0e3],
                        "barrel_copper_area_m2": area,
                        "barrel_copper_area_mm2": area * 1.0e6,
                        "dc_barrel_resistance_ohm": resistance,
                        "dc_barrel_resistance_mohm": resistance * 1.0e3,
                    }
                )
        return entries

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION,
            "model_type": "ViaArray3D",
            "config_status": "CONFIG_DRAFT_NOT_A_REAL_PCB",
            "is_real_pcb": False,
            "drc_checked": False,
            "fabrication_ready": False,
            "name": self.name,
            "material_name": self.material_name,
            "array": {
                "n_rows": self.n_rows,
                "n_cols": self.n_cols,
                "n_vias": self.n_vias,
                "layout": "rectangular_grid",
                "pitch_x_m": self.pitch_x_m,
                "pitch_x_mm": self.pitch_x_mm,
                "pitch_y_m": self.pitch_y_m,
                "pitch_y_mm": self.pitch_y_mm,
                "min_pad_clearance_m": self.min_pad_clearance_m,
                "min_pad_clearance_mm": self.min_pad_clearance_m * 1.0e3,
            },
            "dimensions": {
                "finished_diameter_m": self.finished_diameter_m,
                "finished_diameter_mm": self.finished_diameter_mm,
                "plating_thickness_m": self.plating_thickness_m,
                "plating_thickness_mm": self.plating_thickness_mm,
                "barrel_inner_diameter_m": self.barrel_inner_diameter_m,
                "barrel_outer_diameter_m": self.barrel_outer_diameter_m,
                "barrel_outer_diameter_mm": self.barrel_outer_diameter_mm,
                "pad_diameter_m": self.pad_diameter_m,
                "pad_diameter_mm": self.pad_diameter_mm,
                "pad_thickness_m": self.pad_thickness_m,
                "pad_thickness_mm": self.pad_thickness_mm,
                "barrel_length_m": self.barrel_length_m,
                "barrel_length_mm": self.barrel_length_mm,
            },
            "material": {
                "conductivity_s_per_m": self.conductivity_s_per_m,
                "rho_ohm_m": self.rho_ohm_m,
                "relative_permeability": 1.0,
                "note": _DEFAULT_MATERIAL_NOTE,
            },
            "mesh": self.mesh.to_dict(),
            "origin_m": list(self.origin_m),
            "origin_mm": self.origin_mm,
            "derived": {
                "barrel_copper_area_m2": self.barrel_copper_area_m2,
                "barrel_copper_area_mm2": self.barrel_copper_area_m2 * 1.0e6,
                "single_barrel_dc_resistance_ohm": self.dc_barrel_resistance_ohm,
                "single_barrel_dc_resistance_mohm": self.dc_barrel_resistance_ohm * 1.0e3,
            },
            "vias": self.via_entries(),
            "geometry_scope": "CONFIG_DRAFT_simplified_coaxial_via_and_pad_cylinders_NOT_A_REAL_PCB",
            "modeling_convention": (
                "Rectangular grid: centre(x,y) = origin(x,y) + (col*pitch_x, row*pitch_y). "
                "Barrel is a hollow copper cylinder along z; bottom and top pads are copper disks "
                "of pad_thickness_m at the barrel ends. Substrate, traces, antipads and solder mask "
                "are not modelled."
            ),
            "is_solver_result": False,
            "hardware_release_status": HARDWARE_RELEASE_STATUS,
            "limitations": [
                "CONFIGURATION DRAFT only: simplified coaxial cylinders, NOT a real PCB layout.",
                "No substrate, traces, antipads, solder mask, clearance/creepage or DRC check.",
                "Not validated for fabrication, insulation, thermal or current-crowding behaviour; barrel DC resistance excludes pad spreading.",
                "Hardware remains NOT_RELEASED.",
            ],
        }

    def pyaedt_geometry_plan(self, **kwargs: Any) -> dict[str, Any]:
        """Convenience wrapper for :func:`pyaedt_geometry_plan`."""
        return pyaedt_geometry_plan(self, **kwargs)


# ---------------------------------------------------------------------------
# Config-only PyAEDT geometry plan (never executed, never imports PyAEDT)
# ---------------------------------------------------------------------------
_API_SIGNATURE_BASIS = {
    "ansys.aedt.core.Maxwell3d": "constructor signature required by adapter._SIGNATURE_CHECKS (PyAEDT 1.9.0 baseline)",
    "m3d.modeler.create_box": "signature required by adapter._SUPPORT_SIGNATURE_CHECKS (PyAEDT 1.9.0 baseline)",
    "m3d.modeler.create_region": "signature required by adapter._SUPPORT_SIGNATURE_CHECKS (PyAEDT 1.9.0 baseline)",
    "m3d.modeler.model_units": "property assignment; no call signature checked",
    "m3d.modeler.create_cylinder": "documented for PyAEDT 1.9.0 in docs/research/github_maxwell_plecs_sources.md but NOT checked by adapter baseline; verify at runtime",
    "m3d.modeler.subtract": "NOT signature-verified; draft operands only, kwargs intentionally left unresolved",
}


def pyaedt_geometry_plan(
    model: CopperSlab3D | ParallelFoilStack3D | ViaArray3D,
    *,
    project_name: str = "pmdos_maxwell_3d_models",
    design_name: str | None = None,
    aedt_version: str | None = None,
    include_region: bool = True,
    region_padding_percent: float = 50.0,
) -> dict[str, Any]:
    """Return a config-only PyAEDT geometry operation plan; nothing is executed.

    The returned dictionary lists the proposed API sequence (``Maxwell3d``
    construction, ``model_units='mm'``, ``create_box`` per geometry object and an
    optional ``create_region``).  For :class:`ViaArray3D` the operations are a draft
    (``create_cylinder`` and an unresolved ``subtract`` operand record).  All lengths
    in ``kwargs`` are in millimetres to match ``modeler.model_units='mm'``; the
    original SI values are kept in ``si_geometry`` and in ``config``.

    Top-level and per-operation ``executed`` flags are always ``False``.  ``analyze``
    is never included (``solve_call`` is ``None``).  This function imports no AEDT /
    PyAEDT module and starts no process.
    """
    if not isinstance(model, (CopperSlab3D, ParallelFoilStack3D, ViaArray3D)):
        raise TypeError("model must be a CopperSlab3D, ParallelFoilStack3D or ViaArray3D instance")
    project_name = _require_nonempty_str("project_name", project_name)
    if design_name is None:
        design_name = f"{model.name}_EC"
    design_name = _require_nonempty_str("design_name", design_name)
    aedt_version = _validate_aedt_version(aedt_version)
    _require_bool("include_region", include_region)
    padding = _require_finite_real("region_padding_percent", region_padding_percent, positive=True)
    if padding > 1000.0:
        raise ValueError(f"region_padding_percent must be in (0, 1000], got {padding}")

    is_via = isinstance(model, ViaArray3D)
    operations: list[dict[str, Any]] = []

    def push(operation: dict[str, Any]) -> None:
        entry = {"order": len(operations) + 1, "executed": False}
        entry.update(operation)
        operations.append(entry)

    push(
        {
            "op": "construct",
            "target": "ansys.aedt.core.Maxwell3d",
            "kwargs": {
                "project": project_name,
                "design": design_name,
                "solution_type": "EddyCurrent",
                "version": aedt_version,
                "non_graphical": True,
                "new_desktop": True,
                "close_on_exit": True,
            },
            "draft": False,
            "api_signature_in_adapter_baseline": True,
        }
    )
    push(
        {
            "op": "set_attribute",
            "target": "m3d.modeler.model_units",
            "value": "mm",
            "draft": False,
            "api_signature_in_adapter_baseline": None,
            "note": "Sets the modeler length unit; every create_box/create_cylinder op below uses mm.",
        }
    )

    if isinstance(model, CopperSlab3D):
        push(
            {
                "op": "call",
                "target": "m3d.modeler.create_box",
                "object_name": model.name,
                "length_unit": "mm",
                "kwargs": {
                    "origin": _vec_mm(model.origin_m),
                    "sizes": [model.length_mm, model.width_mm, model.thickness_mm],
                    "name": model.name,
                    "material": model.material_name,
                },
                "si_geometry": {
                    "origin_m": list(model.origin_m),
                    "sizes_m": [model.length_m, model.width_m, model.thickness_m],
                },
                "draft": False,
                "api_signature_in_adapter_baseline": True,
            }
        )
    elif isinstance(model, ParallelFoilStack3D):
        for record in model.box_layers():
            push(
                {
                    "op": "call",
                    "target": "m3d.modeler.create_box",
                    "object_name": record["layer_id"],
                    "layer_index": record["layer_index"],
                    "current_rms_signed_a": record["current_rms_signed_a"],
                    "length_unit": "mm",
                    "kwargs": {
                        "origin": record["origin_mm"],
                        "sizes": record["sizes_mm"],
                        "name": record["layer_id"],
                        "material": model.material_name,
                    },
                    "si_geometry": {
                        "origin_m": record["origin_m"],
                        "sizes_m": record["sizes_m"],
                    },
                    "draft": False,
                    "api_signature_in_adapter_baseline": True,
                }
            )
    else:
        for via in model.via_entries():
            outer_name = f"{via['via_id']}_barrel_outer"
            push(
                {
                    "op": "call",
                    "target": "m3d.modeler.create_cylinder",
                    "object_name": outer_name,
                    "via_id": via["via_id"],
                    "role": "barrel_outer_copper",
                    "length_unit": "mm",
                    "kwargs": {
                        "orientation": "Z",
                        "origin": via["barrel_origin_mm"],
                        "radius": via["barrel_outer_radius_mm"],
                        "height": via["barrel_height_mm"],
                        "num_sides": 0,
                        "name": outer_name,
                        "material": model.material_name,
                    },
                    "si_geometry": {
                        "origin_m": via["barrel_origin_m"],
                        "radius_m": via["barrel_outer_radius_m"],
                        "height_m": via["barrel_height_m"],
                    },
                    "draft": True,
                    "api_signature_in_adapter_baseline": False,
                }
            )
            bore_name = f"{via['via_id']}_barrel_bore_tool"
            push(
                {
                    "op": "call",
                    "target": "m3d.modeler.create_cylinder",
                    "object_name": bore_name,
                    "via_id": via["via_id"],
                    "role": "barrel_bore_subtract_tool",
                    "length_unit": "mm",
                    "kwargs": {
                        "orientation": "Z",
                        "origin": via["barrel_origin_mm"],
                        "radius": via["barrel_inner_radius_mm"],
                        "height": via["barrel_height_mm"],
                        "num_sides": 0,
                        "name": bore_name,
                        "material": None,
                    },
                    "si_geometry": {
                        "origin_m": via["barrel_origin_m"],
                        "radius_m": via["barrel_inner_radius_m"],
                        "height_m": via["barrel_height_m"],
                    },
                    "draft": True,
                    "api_signature_in_adapter_baseline": False,
                }
            )
            push(
                {
                    "op": "call_with_unresolved_kwargs",
                    "target": "m3d.modeler.subtract",
                    "object_name": f"{via['via_id']}_barrel",
                    "via_id": via["via_id"],
                    "role": "barrel_bore_subtract",
                    "kwargs": None,
                    "operand_names": {"assignment": outer_name, "tool": bore_name},
                    "kwargs_unresolved_reason": (
                        "PyAEDT Modeler3D.subtract signature is not verified in the adapter baseline; "
                        "resolve the exact argument names from the installed PyAEDT source before execution."
                    ),
                    "draft": True,
                    "api_signature_in_adapter_baseline": False,
                }
            )
            for role, origin_mm, origin_m in (
                ("bottom_pad", via["bottom_pad_origin_mm"], via["bottom_pad_origin_m"]),
                ("top_pad", via["top_pad_origin_mm"], via["top_pad_origin_m"]),
            ):
                pad_name = f"{via['via_id']}_{role}"
                push(
                    {
                        "op": "call",
                        "target": "m3d.modeler.create_cylinder",
                        "object_name": pad_name,
                        "via_id": via["via_id"],
                        "role": role,
                        "length_unit": "mm",
                        "kwargs": {
                            "orientation": "Z",
                            "origin": origin_mm,
                            "radius": via["pad_radius_mm"],
                            "height": via["pad_thickness_mm"],
                            "num_sides": 0,
                            "name": pad_name,
                            "material": model.material_name,
                        },
                        "si_geometry": {
                            "origin_m": origin_m,
                            "radius_m": via["pad_radius_m"],
                            "height_m": via["pad_thickness_m"],
                        },
                        "draft": True,
                        "api_signature_in_adapter_baseline": False,
                    }
                )

    if include_region:
        push(
            {
                "op": "call",
                "target": "m3d.modeler.create_region",
                "kwargs": {"pad_value": padding, "pad_type": "Percentage Offset", "name": "Region"},
                "draft": False,
                "api_signature_in_adapter_baseline": True,
            }
        )

    if isinstance(model, (CopperSlab3D, ParallelFoilStack3D)):
        terminal_plan: dict[str, Any] = {
            "status": "descriptor_only_face_ids_unresolved",
            "faces": model.terminal_faces(),
            "note": (
                "Geometric face descriptors for later excitation assignment only. Resolve face ids at "
                "runtime after geometry creation and verify areas; no face id is fabricated and no "
                "boundary/excitation is assigned by this geometry plan."
            ),
        }
    else:
        terminal_plan = {
            "status": "not_defined_in_via_draft",
            "faces": [],
            "note": "Via barrel/pad terminal assignment is outside this geometry configuration draft.",
        }

    operation_counts: dict[str, int] = {}
    for operation in operations:
        target = operation["target"]
        operation_counts[target] = operation_counts.get(target, 0) + 1

    limitations: list[str] = [
        "Config-only geometry plan: no AEDT session, geometry build or analyze call is executed; no solver result exists.",
        "Save/release lifecycle, excitation/boundary assignment, setup, sweep and solve are NOT included in this geometry plan.",
        "Mesh settings are configuration intent only and are not applied by this plan.",
        "API signature basis is the PyAEDT 1.9.0 baseline recorded in adapter.py; only signatures listed as verified there are baseline-checked.",
        "Hardware remains NOT_RELEASED.",
    ]
    if isinstance(model, CopperSlab3D):
        limitations.insert(
            1, "Single rectangular copper slab only; no contacts, vias, core, insulation or PCB stackup."
        )
    elif isinstance(model, ParallelFoilStack3D):
        limitations.insert(
            1,
            "Ideal rectangular foil stack: no termination hardware, vias, core, substrate or 3-D edge/end corrections; "
            "frequency list is config data only (no sweep/setup created).",
        )
    else:
        limitations.insert(
            1,
            "CONFIG DRAFT: simplified cylinders/pads, NOT a real PCB layout; create_cylinder/subtract ops are draft "
            "and the subtract kwargs are intentionally unresolved.",
        )

    plan: dict[str, Any] = {
        "schema_version": PLAN_SCHEMA_VERSION,
        "plan_type": "pyaedt_geometry_plan",
        "status": "PLAN_ONLY_NOT_EXECUTED",
        "executed": False,
        "is_solver_result": False,
        "solve_executed": False,
        "config_only": True,
        "draft": is_via,
        "hardware_release_status": HARDWARE_RELEASE_STATUS,
        "solver": "Ansys Maxwell 3D EddyCurrent",
        "api_baseline": API_BASELINE,
        "api_signature_basis": _API_SIGNATURE_BASIS,
        "model_type": type(model).__name__,
        "model_name": model.name,
        "project_name": project_name,
        "design_name": design_name,
        "aedt_version": aedt_version,
        "solution_type": "EddyCurrent",
        "model_units": "mm",
        "unit_note": (
            "origin/sizes/radius/height values in op kwargs are in mm because the plan sets "
            "modeler.model_units='mm'; SI values are retained in each op's si_geometry and in config."
        ),
        "operations": operations,
        "operation_counts": operation_counts,
        "materials": [
            {
                "name": model.material_name,
                "conductivity_s_per_m": model.conductivity_s_per_m,
                "rho_ohm_m": model.rho_ohm_m,
                "relative_permeability": 1.0,
                "created_or_updated_in_aedt": False,
                "note": (
                    "Plan data only. A consuming script must create/update a material with this conductivity "
                    "or verify that the named library material matches it; built-in 'copper' conductivity "
                    "is not assumed equal."
                ),
            }
        ],
        "mesh_settings": model.mesh.to_dict(),
        "mesh_applied": False,
        "terminal_face_plan": terminal_plan,
        "region": (
            {"pad_value": padding, "pad_type": "Percentage Offset", "name": "Region"}
            if include_region
            else None
        ),
        "solve_call": None,
        "lifecycle_ops_included": False,
        "config": model.to_dict(),
        "note": (
            "Config-only PyAEDT geometry plan: nothing here starts AEDT, imports PyAEDT, builds geometry or "
            "calls analyze. Every operation has executed=False. No solver result exists."
        ),
        "limitations": limitations,
    }
    return plan


__all__ = [
    "CURRENT_DIRECTIONS",
    "CURRENT_PATTERNS",
    "CopperSlab3D",
    "HARDWARE_RELEASE_STATUS",
    "MeshSettings3D",
    "PLAN_SCHEMA_VERSION",
    "ParallelFoilStack3D",
    "SCHEMA_VERSION",
    "SUPPORTED_STACK_LAYER_COUNTS",
    "ViaArray3D",
    "pyaedt_geometry_plan",
]
