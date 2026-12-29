"""V0.1.8 staged Maxwell 3D winding/core plan - pure geometry, port and budget SPEC helpers.

Offline / dry-run only.  This module imports no ``ansys``/``pyaedt`` module, opens no
AEDT session, builds no model and calls no solver.  It provides validated, immutable
specification objects for the four planned stages:

* Stage A - :class:`TwoViaPadAntipadSpec`: 2via coupon with capture pads and a floating
  antipad (clearance-hole) reference plane.
* Stage B - :class:`PlanarWinding4LayerSpec`: 4-layer / multi-turn planar winding
  port & current spec covering series and parallel winding connections, excitation
  and return (ampere-turn-balanced) current definitions and terminal KCL.
* Stage C - :class:`PlanarCoreSpec`: planar core geometry draft (E+E halves) plus an
  explicitly UNFILLED core material card placeholder and EddyCurrent vs Magnetic
  Transient applicability notes.  No material numbers are invented here.
* Stage D - :class:`ThermalCouplingRequirements`: thermal coupling requirements only
  (loss-map inputs, boundary-condition inputs, weak electro-thermal iteration rule).
  It is NOT a thermal FEA model and produces no temperature result.

Every object here is a plan/spec, never a solver result.  ``is_solver_result`` is
always False, ``hardware_release_status`` is always ``NOT_RELEASED`` and all plan
operations carry ``executed=False``.

Units: strict SI in Python fields and calculations; geometry plans expose millimetre
values with explicit ``_mm`` suffixes for presentation/PyAEDT calls.
"""

from __future__ import annotations

import copy
import math
from dataclasses import dataclass, field, fields
from typing import Any

from planarmag.solvers.maxwell.via3d_runner import (
    REGION_NAME,
    TOP_COPPER_NAME,
    Via3DConfig,
)

# ---------------------------------------------------------------------------
# Public constants
# ---------------------------------------------------------------------------
PLAN_SCHEMA_VERSION = "maxwell_winding_core_plan_v018_v1"
ARTIFACT_SCHEMA_VERSION = "maxwell_winding_core_plan_v018_artifact_v1"
ARTIFACT_FILENAME = "maxwell_winding_core_plan_v018.json"
MARKDOWN_FILENAME = "maxwell_winding_core_plan_v018.md"
ARTIFACT_SIZE_LIMIT_BYTES = 150 * 1024
CAMPAIGN_LABEL = "V0.1.8"

STATUS_DRY_RUN = "UNVERIFIED_DRY_RUN"
STATUS_PLAN = "UNVERIFIED_DRY_RUN_NOT_EXECUTED"
STATUS_GATE = "NOT_EVALUATED_PLAN_ONLY"
HARDWARE_RELEASE_STATUS = "NOT_RELEASED"

STAGE_IDS = ("A", "B", "C", "D")
STAGE_TITLES = {
    "A": "2via coupon with capture pads and antipad reference plane",
    "B": "4-layer / multi-turn planar winding with series/parallel ports and return definition",
    "C": "Planar core material/geometry and eddy-current applicability",
    "D": "Thermal coupling requirements only (no thermal FEA)",
}

_TOL_M = 1e-12
_AMPERE_TURN_RTOL = 1e-6
_CURRENT_ABS_TOL_A = 1e-9
_CURRENT_REL_TOL = 1e-9


class SpecStatus:
    """Non-instantiable namespace for spec status strings (documentation helper)."""

    NOT_EVALUATED = STATUS_GATE


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def to_mm(value_m: float) -> float:
    """Convert metres to a clean millimetre float for presentation/API calls."""
    return float(f"{value_m * 1e3:.12g}")


def _require_positive(name: str, value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite real number, got {value!r}")
    number = float(value)
    if not math.isfinite(number) or number <= 0.0:
        raise ValueError(f"{name} must be finite and > 0, got {value!r}")
    return number


def _require_nonnegative(name: str, value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite real number, got {value!r}")
    number = float(value)
    if not math.isfinite(number) or number < 0.0:
        raise ValueError(f"{name} must be finite and >= 0, got {value!r}")
    return number


def _require_nonzero(name: str, value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite real number, got {value!r}")
    number = float(value)
    if not math.isfinite(number) or number == 0.0:
        raise ValueError(f"{name} must be finite and non-zero, got {value!r}")
    return number


def _require_int(name: str, value: Any, *, minimum: int = 1, maximum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer, got {value!r}")
    if value < minimum:
        raise ValueError(f"{name} must be >= {minimum}, got {value!r}")
    if maximum is not None and value > maximum:
        raise ValueError(f"{name} must be <= {maximum}, got {value!r}")
    return value


def _require_pair_str(name: str, value: Any, allowed: tuple[str, ...]) -> tuple[str, str]:
    if isinstance(value, (str, bytes)) or not isinstance(value, (tuple, list)) or len(value) != 2:
        raise ValueError(f"{name} must be a 2-entry sequence, got {value!r}")
    out: list[str] = []
    for index, item in enumerate(value):
        if not isinstance(item, str) or item not in allowed:
            raise ValueError(f"{name}[{index}] must be one of {allowed}, got {item!r}")
        out.append(item)
    return out[0], out[1]


# ---------------------------------------------------------------------------
# Budget model (planning estimates only; anchored to real 2via history)
# ---------------------------------------------------------------------------
#: Historical 2via coupon mesh/solve observations quoted read-only from the
#: repository summaries.  These are the ONLY empirical anchors; nothing here is
#: a measurement for the new pad/winding/core models.
BUDGET_REFERENCE_COARSE = {
    "label": "2via coupon coarse copper length mesh (0.20 mm, 2 adaptive passes)",
    "mesh_max_length_m": 0.20e-3,
    "mesh_max_length_mm": 0.20,
    "total_mesh_elements": 179100,
    "top_copper_tets": 31085,
    "adaptive_passes": 2,
    "observed_solve_s_min": 110.8,
    "observed_solve_s_max": 144.77,
    "observed_case_elapsed_s": [182.5, 205.34],
    "observed_available_memory_gb_min": 4.222,
    "observed_available_memory_gb_max": 6.104,
    "sources": [
        "artifacts/maxwell_via3d/via3d_live_summary.json (100 kHz coarse, 179101 elements, UNVERIFIED_LIVE)",
        "artifacts/maxwell_via3d_validation_v016_complete/via3d_validation_summary.json (400k_coarse, 179100 elements)",
        "artifacts/maxwell_via3d_lowfreq_v017/via3d_lowfreq_summary.json (100 Hz coarse, 179096 elements)",
    ],
}
BUDGET_REFERENCE_FINE = {
    "label": "2via coupon fine copper length mesh (0.15 mm, 2 adaptive passes)",
    "mesh_max_length_m": 0.15e-3,
    "mesh_max_length_mm": 0.15,
    "total_mesh_elements": 303940,
    "top_copper_tets": 52799,
    "adaptive_passes": 2,
    "observed_solve_s_min": 227.63,
    "observed_solve_s_max": 370.42,
    "observed_case_elapsed_s": [275.05, 411.57],
    "observed_available_memory_gb_min": 4.99,
    "observed_available_memory_gb_max": 5.10,
    "sources": [
        "artifacts/maxwell_via3d_validation_v016_complete/via3d_validation_summary.json (100k_fine 303938 elements, 400k_fine 303941 elements)",
    ],
}
#: Empirical mesh scaling: 179100 -> 303940 elements for 0.20 -> 0.15 mm gives
#: exponent ln(303940/179100)/ln(0.20/0.15) = 1.8385; rounded to 1.84.
ELEMENT_MESH_EXPONENT = 1.84
MEMORY_GB_PER_MILLION_ELEMENTS = 10.0  # planning assumption; peak process memory never recorded
MEMORY_HEADROOM_GB = 2.0
MEMORY_GATE_MIN_GB = 5.0  # matches the 5.0 GB gate used by the V0.1.6 campaign
OBSERVED_ADAPTIVE_PASSES = 2
DEFAULT_MAX_PASSES = 12
#: Observed solve seconds per element-pass with 2 adaptive passes: 110.8-370.42 s
#: for 179096-303941 elements -> ~0.00031 to 0.00061 s/(element*pass).
SOLVE_S_PER_ELEMENT_PASS = {"low": 0.00032, "base": 0.00045, "high": 0.00065}
CASE_OVERHEAD_S = {"low": 40.0, "base": 60.0, "high": 120.0}
BUDGET_ASSUMPTIONS = {
    "status": "PLANNING_ESTIMATE_NOT_MEASURED",
    "element_scaling_rule": (
        "elements(level) = 179100 * geometry_factor(level) * (0.20e-3 / mesh_max_length_m) ** 1.84"
    ),
    "element_scaling_basis": (
        "two historical 2via coupon points: 0.20 mm -> 179100 total elements; 0.15 mm -> 303940 total "
        "elements (ratio 1.697). Exponent 1.84 reproduces the observed refinement ratio. Geometry "
        "factors for pads/antipad, 4-layer winding and core are engineering planning multipliers, not "
        "measured values."
    ),
    "memory_rule": (
        "peak_gb(level) = elements(level) / 1e6 * 10.0 GB (planning assumption; process peak memory was "
        "never recorded in V0.1.4-V0.1.7); memory_gate_gb = max(5.0, base_peak_gb + 2.0 GB headroom)"
    ),
    "time_rule": (
        "solve_s(level) = elements(level) * 2 adaptive passes * rate(level) + overhead(level); "
        "rates low/base/high = 0.32/0.45/0.65 ms per element-pass; overhead low/base/high = "
        "40/60/120 s per case. Observed history: 131.8-144.8 s solve at ~179k elements, "
        "227.6-370.4 s solve at ~304k elements, total case 182.5-411.6 s."
    ),
    "worst_case_passes": (
        "adaptive pass count is capped at 12; observed runs converged in 2 passes. Worst-case time "
        "assumes all 12 passes and scales linearly; it is reported for budgeting, not expected."
    ),
    "known_risk": (
        "V0.1.5 recorded one 'Memory allocation error' on 400k_fine (0.15 mm, 303941 elements) on the "
        "same 15.788 GB host, so element-count estimates alone do not guarantee memory availability; "
        "a runtime available-memory gate is mandatory before any future live attempt."
    ),
    "history": {"coarse": BUDGET_REFERENCE_COARSE, "fine": BUDGET_REFERENCE_FINE},
}


def estimate_case_budget(
    case_id: str,
    geometry_factor: float | dict[str, float],
    mesh_max_length_m: float,
    *,
    max_passes: int = DEFAULT_MAX_PASSES,
    mesh_max_elements: int | None = None,
    observed_passes: int = OBSERVED_ADAPTIVE_PASSES,
) -> dict[str, Any]:
    """Plan a mesh/memory/time budget for one future live case (never executed here).

    ``geometry_factor`` is a scalar multiplier or a ``{"low", "base", "high"}``
    mapping applied to the 179100-element 0.20 mm 2via coarse reference at the same
    mesh length.  All outputs are explicitly labelled planning estimates.
    """
    if isinstance(geometry_factor, dict):
        factor = {
            level: _require_positive(f"geometry_factor[{level}]", geometry_factor[level])
            for level in ("low", "base", "high")
        }
        if not (factor["low"] <= factor["base"] <= factor["high"]):
            raise ValueError(f"geometry_factor must satisfy low <= base <= high, got {factor}")
    else:
        scalar = _require_positive("geometry_factor", geometry_factor)
        factor = {"low": scalar, "base": scalar, "high": scalar}
    h_m = _require_positive("mesh_max_length_m", mesh_max_length_m)
    passes_max = _require_int("max_passes", max_passes, minimum=1, maximum=50)
    passes_obs = _require_int("observed_passes", observed_passes, minimum=1, maximum=passes_max)
    if mesh_max_elements is not None:
        mesh_max_elements = _require_int("mesh_max_elements", mesh_max_elements, minimum=1)

    mesh_scale = (BUDGET_REFERENCE_COARSE["mesh_max_length_m"] / h_m) ** ELEMENT_MESH_EXPONENT
    elements = {
        level: int(round(BUDGET_REFERENCE_COARSE["total_mesh_elements"] * factor[level] * mesh_scale))
        for level in ("low", "base", "high")
    }
    peak_gb = {level: elements[level] / 1.0e6 * MEMORY_GB_PER_MILLION_ELEMENTS for level in elements}
    memory_gate_gb = max(MEMORY_GATE_MIN_GB, peak_gb["base"] + MEMORY_HEADROOM_GB)
    solve_s = {}
    elapsed_s = {}
    for level in ("low", "base", "high"):
        solve_s[level] = elements[level] * passes_obs * SOLVE_S_PER_ELEMENT_PASS[level]
        elapsed_s[level] = solve_s[level] + CASE_OVERHEAD_S[level]
    worst_s = elements["base"] * passes_max * SOLVE_S_PER_ELEMENT_PASS["high"] + CASE_OVERHEAD_S["high"]
    timebox_s = int(math.ceil(elapsed_s["high"] * 1.5 / 300.0) * 300)
    timebox_s = max(600, timebox_s)
    return {
        "case_id": case_id,
        "status": STATUS_PLAN,
        "executed": False,
        "estimate_kind": "planning_estimate_not_measured",
        "geometry_factor": factor,
        "mesh_max_length_m": h_m,
        "mesh_max_length_mm": to_mm(h_m),
        "mesh_max_elements": mesh_max_elements,
        "observed_passes_assumed": passes_obs,
        "max_passes": passes_max,
        "elements_low": elements["low"],
        "elements_base": elements["base"],
        "elements_high": elements["high"],
        "memory_peak_gb_low": round(peak_gb["low"], 3),
        "memory_peak_gb_base": round(peak_gb["base"], 3),
        "memory_peak_gb_high": round(peak_gb["high"], 3),
        "memory_gate_gb": round(memory_gate_gb, 3),
        "memory_gate_rule": "max(5.0 GB, base_peak_gb + 2.0 GB headroom); planning rule only",
        "solve_s_low": round(solve_s["low"], 1),
        "solve_s_base": round(solve_s["base"], 1),
        "solve_s_high": round(solve_s["high"], 1),
        "case_elapsed_s_low": round(elapsed_s["low"], 1),
        "case_elapsed_s_base": round(elapsed_s["base"], 1),
        "case_elapsed_s_high": round(elapsed_s["high"], 1),
        "solve_s_worst_case_max_passes_base": round(worst_s, 1),
        "recommended_case_timebox_s": timebox_s,
        "assumptions": {
            "reference_coarse_elements": BUDGET_REFERENCE_COARSE["total_mesh_elements"],
            "element_mesh_exponent": ELEMENT_MESH_EXPONENT,
            "memory_gb_per_million_elements": MEMORY_GB_PER_MILLION_ELEMENTS,
            "solve_s_per_element_pass": dict(SOLVE_S_PER_ELEMENT_PASS),
            "case_overhead_s": dict(CASE_OVERHEAD_S),
        },
    }


# ---------------------------------------------------------------------------
# Stage A: 2via coupon + capture pads + floating antipad reference plane
# ---------------------------------------------------------------------------
ANTIPAD_PLANE_NAME = "antipad_reference_plane"
STAGE_A_PAD_PLACEMENT = ("outer_face_land",)


def default_stage_a_baseline() -> Via3DConfig:
    """Baseline V0.1.4/V0.1.6 coarse 2via coupon geometry (same material/current)."""
    return Via3DConfig(
        project_name="pmdos_via_pad_v018",
        design_name="via_pad_antipad_EC",
        setup_name="Setup_EC_via_pad",
        frequencies_hz=(100.0e3,),
        maximum_passes=12,
        minimum_passes=1,
        percent_error=1.0,
        mesh_max_length_m=0.20e-3,
        mesh_max_elements=150_000,
        cores=2,
    )


def _pad_name(index: int, side: str) -> str:
    return f"via_{index}_pad_{side}"


def _antipad_hole_name(index: int) -> str:
    return f"via_{index}_antipad_hole"


@dataclass(frozen=True)
class TwoViaPadAntipadSpec:
    """Stage A spec: 2via coupon + outer-face capture pads + floating antipad plane.

    The baseline coupon is the exact validated :class:`Via3DConfig` 2via geometry
    (two 12 x 3 x 0.035 mm copper strips, two plated via barrels d_fin=0.3 mm,
    25 um plating, 1.6 mm barrel, 1.0 mm pitch, 58 MS/m copper).

    Additions (draft geometry, NOT executed):

    * Capture pads: circular copper lands of ``pad_diameter_m`` and
      ``pad_thickness_m`` placed on the outer faces of the top and bottom strips,
      concentric with each via centre (``pad_placement="outer_face_land"``).
      They sit above ``z = via_barrel_length_m`` and below ``z = 0``.
    * Antipad test vehicle: one floating copper sheet (``antipad_reference_plane``)
      at ``antipad_plane_z_center_m`` inside the dielectric gap, with circular
      clearance holes (antipads) of ``antipad_diameter_m`` around each via.  The
      sheet is NOT connected to any terminal; it is a separate conducting body
      that can carry induced eddy currents.
    """

    baseline: Via3DConfig = field(default_factory=default_stage_a_baseline)
    pad_diameter_m: float = 0.8e-3
    pad_thickness_m: float = 35.0e-6
    pad_placement: str = "outer_face_land"
    antipad_plane_thickness_m: float = 35.0e-6
    antipad_plane_z_center_m: float = 0.8e-3
    antipad_plane_length_m: float = 10.0e-3
    antipad_plane_width_m: float = 5.5e-3
    antipad_diameter_m: float = 0.7e-3

    def __post_init__(self) -> None:
        if not isinstance(self.baseline, Via3DConfig):
            raise ValueError("baseline must be a Via3DConfig instance")
        if self.baseline.via_layout != "2via":
            raise ValueError(
                "Stage A pad/antipad spec is scoped to the 2via coupon: baseline.via_layout must be "
                f"'2via', got {self.baseline.via_layout!r}"
            )
        if not isinstance(self.pad_placement, str) or self.pad_placement not in STAGE_A_PAD_PLACEMENT:
            raise ValueError(
                f"pad_placement must be one of {STAGE_A_PAD_PLACEMENT}, got {self.pad_placement!r}"
            )
        pad_d = _require_positive("pad_diameter_m", self.pad_diameter_m)
        pad_t = _require_positive("pad_thickness_m", self.pad_thickness_m)
        plane_t = _require_positive("antipad_plane_thickness_m", self.antipad_plane_thickness_m)
        plane_zc = _require_positive("antipad_plane_z_center_m", self.antipad_plane_z_center_m)
        plane_l = _require_positive("antipad_plane_length_m", self.antipad_plane_length_m)
        plane_w = _require_positive("antipad_plane_width_m", self.antipad_plane_width_m)
        antipad_d = _require_positive("antipad_diameter_m", self.antipad_diameter_m)

        for name, value in (
            ("pad_diameter_m", pad_d),
            ("pad_thickness_m", pad_t),
            ("antipad_plane_thickness_m", plane_t),
            ("antipad_plane_z_center_m", plane_zc),
            ("antipad_plane_length_m", plane_l),
            ("antipad_plane_width_m", plane_w),
            ("antipad_diameter_m", antipad_d),
        ):
            object.__setattr__(self, name, value)

        base = self.baseline
        outer_d = base.via_outer_diameter_m
        outer_r = base.via_outer_radius_m
        if pad_d <= outer_d + _TOL_M:
            raise ValueError(
                f"pad_diameter_m ({pad_d} m) must exceed the via barrel outer diameter ({outer_d} m) "
                "so a positive capture-pad annular ring exists"
            )
        if antipad_d <= outer_d + _TOL_M:
            raise ValueError(
                f"antipad_diameter_m ({antipad_d} m) must exceed the via barrel outer diameter "
                f"({outer_d} m) so a positive antipad clearance exists"
            )

        # Antipad plane must sit strictly inside the dielectric gap, clear of both strips.
        plane_z_min = plane_zc - plane_t / 2.0
        plane_z_max = plane_zc + plane_t / 2.0
        if plane_z_min <= base.bottom_copper_thickness_m + _TOL_M:
            raise ValueError(
                f"antipad plane bottom z ({plane_z_min} m) must be above the bottom strip top "
                f"({base.bottom_copper_thickness_m} m)"
            )
        if plane_z_max >= base.top_copper_z_min_m - _TOL_M:
            raise ValueError(
                f"antipad plane top z ({plane_z_max} m) must be below the top strip bottom "
                f"({base.top_copper_z_min_m} m)"
            )
        # Plane footprint centred on the strip footprint; must stay strictly inside the Region x bounds.
        length = base.top_copper_length_m
        width = base.top_copper_width_m
        plane_x_min = length / 2.0 - plane_l / 2.0
        plane_x_max = length / 2.0 + plane_l / 2.0
        if plane_l >= length - _TOL_M:
            raise ValueError(
                f"antipad_plane_length_m ({plane_l} m) must be < top strip length ({length} m) so the "
                "floating plane stays strictly inside the zero-padded +/-X Region bounds"
            )
        region_pad_mm = base.live_region_pad_mm()
        pad_y_m = region_pad_mm[2] * 1e-3
        region_y_half = width / 2.0 + pad_y_m
        if plane_l <= 0.0 or plane_x_min <= _TOL_M or plane_x_max >= length - _TOL_M:
            raise ValueError("antipad plane x footprint must be strictly inside (0, strip length)")
        if plane_w / 2.0 >= region_y_half - _TOL_M:
            raise ValueError(
                f"antipad_plane_width_m ({plane_w} m) does not fit inside the Region y half-width "
                f"({region_y_half} m)"
            )

        centers = base.via_centers_resolved_m
        hole_r = antipad_d / 2.0
        for idx, (cx, cy) in enumerate(centers):
            if (
                cx - hole_r <= plane_x_min + _TOL_M
                or cx + hole_r >= plane_x_max - _TOL_M
                or cy - hole_r <= -plane_w / 2.0 + _TOL_M
                or cy + hole_r >= plane_w / 2.0 - _TOL_M
            ):
                raise ValueError(
                    f"antipad hole {idx} around ({cx}, {cy}) m (radius {hole_r} m) must lie strictly "
                    "inside the floating plane footprint with positive edge margin"
                )
        if len(centers) == 2:
            dist = math.hypot(centers[0][0] - centers[1][0], centers[0][1] - centers[1][1])
            if dist <= antipad_d + _TOL_M:
                raise ValueError(
                    f"antipad holes overlap or touch: centre distance {dist} m <= antipad diameter "
                    f"{antipad_d} m"
                )
        # Pads must fit inside the Region x/y footprint.
        pad_r = pad_d / 2.0
        for idx, (cx, cy) in enumerate(centers):
            if cx - pad_r <= _TOL_M or cx + pad_r >= length - _TOL_M:
                raise ValueError(
                    f"capture pad {idx} (radius {pad_r} m at x={cx} m) must fit strictly inside the "
                    f"strip x range (0, {length} m); otherwise it would cross a Region x boundary"
                )
            if cy - pad_r <= -region_y_half + _TOL_M or cy + pad_r >= region_y_half - _TOL_M:
                raise ValueError(
                    f"capture pad {idx} (radius {pad_r} m at y={cy} m) must fit inside the Region y "
                    f"half-width ({region_y_half} m)"
                )
        # Pads sit on outer faces; plane sits between strips -> z disjoint (defense in depth).
        pad_z_ranges = (
            (base.via_barrel_length_m, base.via_barrel_length_m + pad_t),
            (-pad_t, 0.0),
        )
        for z0, z1 in pad_z_ranges:
            if z0 < plane_z_max and z1 > plane_z_min:
                raise ValueError("capture pads overlap the antipad plane in z")
        # Store derived attributes.
        object.__setattr__(self, "barrel_outer_diameter_m", outer_d)
        object.__setattr__(self, "barrel_inner_radius_m", base.via_inner_radius_m)
        object.__setattr__(self, "barrel_outer_radius_m", outer_r)
        object.__setattr__(self, "pad_outer_radius_m", pad_r)
        object.__setattr__(self, "pad_annular_ring_width_m", pad_r - outer_r)
        object.__setattr__(self, "antipad_clearance_m", hole_r - outer_r)
        object.__setattr__(self, "antipad_plane_z_min_m", plane_z_min)
        object.__setattr__(self, "antipad_plane_z_max_m", plane_z_max)
        object.__setattr__(self, "antipad_plane_x_min_m", plane_x_min)
        object.__setattr__(self, "antipad_plane_x_max_m", plane_x_max)
        object.__setattr__(self, "antipad_plane_y_min_m", -plane_w / 2.0)
        object.__setattr__(self, "antipad_plane_y_max_m", plane_w / 2.0)

    # -- serialization ------------------------------------------------------
    def to_dict(self) -> dict[str, Any]:
        return {
            "baseline_config": self.baseline.to_dict(),
            "pad_diameter_m": self.pad_diameter_m,
            "pad_diameter_mm": to_mm(self.pad_diameter_m),
            "pad_thickness_m": self.pad_thickness_m,
            "pad_thickness_mm": to_mm(self.pad_thickness_m),
            "pad_placement": self.pad_placement,
            "antipad_plane_thickness_m": self.antipad_plane_thickness_m,
            "antipad_plane_thickness_mm": to_mm(self.antipad_plane_thickness_m),
            "antipad_plane_z_center_m": self.antipad_plane_z_center_m,
            "antipad_plane_z_center_mm": to_mm(self.antipad_plane_z_center_m),
            "antipad_plane_length_m": self.antipad_plane_length_m,
            "antipad_plane_length_mm": to_mm(self.antipad_plane_length_m),
            "antipad_plane_width_m": self.antipad_plane_width_m,
            "antipad_plane_width_mm": to_mm(self.antipad_plane_width_m),
            "antipad_diameter_m": self.antipad_diameter_m,
            "antipad_diameter_mm": to_mm(self.antipad_diameter_m),
        }

    def summary_mm(self) -> dict[str, Any]:
        """Compact geometry draft in mm with derived clearances."""
        base = self.baseline
        return {
            "baseline_scope": (
                "same copper strips/vias/material/current as V0.1.4/V0.1.6/V0.1.7 2via coupon; "
                "only pads, floating antipad plane and mesh settings differ"
            ),
            "strip_length_mm": to_mm(base.top_copper_length_m),
            "strip_width_mm": to_mm(base.top_copper_width_m),
            "strip_thickness_mm": to_mm(base.top_copper_thickness_m),
            "barrel_length_mm": to_mm(base.via_barrel_length_m),
            "via_finished_diameter_mm": to_mm(base.via_finished_diameter_m),
            "via_plating_thickness_mm": to_mm(base.via_plating_thickness_m),
            "via_outer_diameter_mm": to_mm(self.barrel_outer_diameter_m),
            "via_pitch_mm": to_mm(base.via_pitch_m),
            "via_centers_xy_mm": [[to_mm(cx), to_mm(cy)] for cx, cy in base.via_centers_resolved_m],
            "pad_diameter_mm": to_mm(self.pad_diameter_m),
            "pad_thickness_mm": to_mm(self.pad_thickness_m),
            "pad_annular_ring_width_mm": to_mm(self.pad_annular_ring_width_m),
            "pad_placement": self.pad_placement,
            "pad_z_ranges_mm": [
                [0.0, to_mm(self.pad_thickness_m)],
                [to_mm(base.via_barrel_length_m), to_mm(base.via_barrel_length_m + self.pad_thickness_m)],
            ],
            "antipad_plane": {
                "object_name": ANTIPAD_PLANE_NAME,
                "material": base.copper_material_name,
                "floating_conductor": True,
                "terminated": False,
                "current_terminal_assigned": False,
                "thickness_mm": to_mm(self.antipad_plane_thickness_m),
                "z_range_mm": [to_mm(self.antipad_plane_z_min_m), to_mm(self.antipad_plane_z_max_m)],
                "x_range_mm": [to_mm(self.antipad_plane_x_min_m), to_mm(self.antipad_plane_x_max_m)],
                "y_range_mm": [to_mm(self.antipad_plane_y_min_m), to_mm(self.antipad_plane_y_max_m)],
                "antipad_diameter_mm": to_mm(self.antipad_diameter_m),
                "antipad_radial_clearance_mm": to_mm(self.antipad_clearance_m),
                "hole_centers_xy_mm": [[to_mm(cx), to_mm(cy)] for cx, cy in base.via_centers_resolved_m],
                "role": (
                    "floating copper sheet with two circular clearance holes (antipads); carries induced "
                    "eddy currents only, no prescribed terminal current"
                ),
            },
        }

    # -- checks -------------------------------------------------------------
    def check_geometry(self) -> dict[str, Any]:
        """Defense-in-depth pad/antipad clearance and boundary check (spec-level only)."""
        base = self.baseline
        checks: list[dict[str, Any]] = []

        def add(check_id: str, passed: bool, detail: str) -> None:
            checks.append({"check_id": check_id, "passed": bool(passed), "detail": detail})

        add(
            "A-PAD-01",
            self.pad_annular_ring_width_m > _TOL_M,
            f"pad annular ring radial width {to_mm(self.pad_annular_ring_width_m):.6g} mm > 0",
        )
        add(
            "A-PAD-02",
            self.antipad_clearance_m > _TOL_M,
            f"antipad radial clearance {to_mm(self.antipad_clearance_m):.6g} mm > 0",
        )
        bottom_clear = self.antipad_plane_z_min_m - base.bottom_copper_thickness_m
        top_clear = base.top_copper_z_min_m - self.antipad_plane_z_max_m
        add(
            "A-ANTIPAD-Z-01",
            bottom_clear > _TOL_M and top_clear > _TOL_M,
            f"plane z clearance to bottom strip {to_mm(bottom_clear):.6g} mm and top strip "
            f"{to_mm(top_clear):.6g} mm are both > 0",
        )
        region_pad_mm = base.live_region_pad_mm()
        span = max(
            to_mm(base.top_copper_length_m),
            to_mm(base.top_copper_width_m),
            to_mm(base.via_barrel_length_m),
        )
        pad_y_mm = 0.5 * span * base.region_padding_percent / 100.0
        region_x = (0.0, to_mm(base.top_copper_length_m))
        region_y_half_mm = to_mm(base.top_copper_width_m) / 2.0 + pad_y_mm
        add(
            "A-REGION-X-01",
            to_mm(self.antipad_plane_x_min_m) > region_x[0] and to_mm(self.antipad_plane_x_max_m) < region_x[1],
            f"floating plane x range [{to_mm(self.antipad_plane_x_min_m):.6g}, "
            f"{to_mm(self.antipad_plane_x_max_m):.6g}] mm strictly inside Region x {list(region_x)} mm",
        )
        add(
            "A-REGION-Y-01",
            abs(to_mm(self.antipad_plane_y_min_m)) < region_y_half_mm
            and abs(to_mm(self.antipad_plane_y_max_m)) < region_y_half_mm,
            f"floating plane |y| max {to_mm(max(abs(self.antipad_plane_y_min_m), abs(self.antipad_plane_y_max_m))):.6g} mm "
            f"< Region y half-width {region_y_half_mm:.6g} mm (live pad {region_pad_mm})",
        )
        hole_r = self.antipad_diameter_m / 2.0
        holes_inside = all(
            cx - hole_r > self.antipad_plane_x_min_m + _TOL_M
            and cx + hole_r < self.antipad_plane_x_max_m - _TOL_M
            and cy - hole_r > self.antipad_plane_y_min_m + _TOL_M
            and cy + hole_r < self.antipad_plane_y_max_m - _TOL_M
            for cx, cy in base.via_centers_resolved_m
        )
        add("A-ANTIPAD-HOLE-01", holes_inside, "all antipad clearance holes lie strictly inside the plane footprint")
        pad_r = self.pad_outer_radius_m
        pad_r_mm = to_mm(pad_r)
        pads_inside = all(
            to_mm(cx) - pad_r_mm > region_x[0]
            and to_mm(cx) + pad_r_mm < region_x[1]
            and abs(to_mm(cy)) + pad_r_mm < region_y_half_mm
            for cx, cy in base.via_centers_resolved_m
        )
        add(
            "A-PAD-REGION-01",
            pads_inside,
            f"all capture pads lie inside the Region x {list(region_x)} mm and |y| < {region_y_half_mm:.6g} mm",
        )
        pad_z_disjoint = all(
            not (z0 < self.antipad_plane_z_max_m and z1 > self.antipad_plane_z_min_m)
            for z0, z1 in (
                (base.via_barrel_length_m, base.via_barrel_length_m + self.pad_thickness_m),
                (-self.pad_thickness_m, 0.0),
            )
        )
        add("A-PAD-PLANE-Z-01", pad_z_disjoint, "capture pads (outer faces) and antipad plane (inner gap) are z-disjoint")
        return {
            "ok": all(item["passed"] for item in checks),
            "checks": checks,
            "region_x_mm": list(region_x),
            "region_y_half_width_mm": round(region_y_half_mm, 6),
            "antipad_plane_z_clearance_bottom_mm": to_mm(bottom_clear),
            "antipad_plane_z_clearance_top_mm": to_mm(top_clear),
        }

    def check_excitation_balance(self) -> dict[str, Any]:
        """Terminal current balance of the baseline 2-terminal excitation (A; spec only)."""
        geometry_plan = self.baseline.to_geometry_plan()
        terminals = geometry_plan["excitation_plan"]["terminals"]
        amplitude = float(self.baseline.current_rms_a)
        signed = []
        for terminal in terminals:
            signed.append(-amplitude if terminal["swap_direction"] else amplitude)
        residual = sum(signed)
        return {
            "terminals": [
                {
                    "name": terminal["name"],
                    "swap_direction": bool(terminal["swap_direction"]),
                    "current_into_conductor_a": signed[index],
                    "expected_face_center_mm": list(terminal["expected_face_center_mm"]),
                }
                for index, terminal in enumerate(terminals)
            ],
            "terminal_count": len(terminals),
            "net_current_into_conductor_a": residual,
            "kcl_residual_a": residual,
            "kcl_ok": len(terminals) == 2 and abs(residual) <= _CURRENT_ABS_TOL_A,
            "antipad_plane_has_terminal": False,
            "note": (
                "antipad_reference_plane is a floating conductor with no current terminal; only the "
                "united top_copper body is current-driven (+I at top x-min, -I at bottom x-min)."
            ),
        }

    # -- geometry plan draft (never executed) -------------------------------
    def geometry_plan_draft(self) -> dict[str, Any]:
        """Ordered PyAEDT-style geometry draft with pads/antipad; every op is unexecuted."""
        base = self.baseline
        base_plan = base.to_geometry_plan()
        objects: list[dict[str, Any]] = []
        for item in base_plan["objects"]:
            if item.get("op") == "region":
                continue
            entry = copy.deepcopy(item)
            entry["executed"] = False
            entry["source"] = "via3d_runner.Via3DConfig.to_geometry_plan().objects (replayed read-only)"
            objects.append(entry)

        r_out_mm = to_mm(self.barrel_outer_radius_m)
        pad_r_mm = to_mm(self.pad_outer_radius_m)
        pad_t_mm = to_mm(self.pad_thickness_m)
        barrel_mm = to_mm(base.via_barrel_length_m)
        mat = base.copper_material_name
        centers = base.via_centers_resolved_m
        pad_names: list[str] = []
        hole_names: list[str] = []

        def push(op: dict[str, Any]) -> None:
            entry = {"order": len(objects) + 1, "executed": False}
            entry.update(op)
            objects.append(entry)

        for idx, (cx, cy) in enumerate(centers):
            for side, z_base_m, role in (
                ("top", base.via_barrel_length_m, "top outer-face capture pad land (touches barrel top face)"),
                ("bottom", -self.pad_thickness_m, "bottom outer-face capture pad land (touches barrel bottom face)"),
            ):
                name = _pad_name(idx, side)
                pad_names.append(name)
                push(
                    {
                        "op": "cylinder",
                        "name": name,
                        "material": mat,
                        "orientation": "Z",
                        "base_center_mm": [to_mm(cx), to_mm(cy), to_mm(z_base_m)],
                        "radius_mm": pad_r_mm,
                        "height_mm": pad_t_mm,
                        "num_sides": 0,
                        "role": f"via {idx} {role}",
                    }
                )
        push(
            {
                "op": "unite",
                "assignment": [TOP_COPPER_NAME, *pad_names],
                "purge": False,
                "keep_originals": False,
                "result_name": TOP_COPPER_NAME,
                "role": "merge united copper body with capture pads (pads contact barrel/strip faces only)",
                "risk_note": (
                    "Pad-to-barrel and pad-to-strip contact is face contact at z=0 / z=barrel_length. "
                    "AEDT boolean union robustness for face-contact solids is UNVERIFIED; if union does not "
                    "produce one conducting body, enlarge pad thickness slightly into the barrel/strip or "
                    "extend the barrel through the pad and re-check geometry."
                ),
            }
        )
        plane_origin_mm = [
            to_mm(self.antipad_plane_x_min_m),
            to_mm(self.antipad_plane_y_min_m),
            to_mm(self.antipad_plane_z_min_m),
        ]
        plane_size_mm = [
            to_mm(self.antipad_plane_length_m),
            to_mm(self.antipad_plane_width_m),
            to_mm(self.antipad_plane_thickness_m),
        ]
        push(
            {
                "op": "box",
                "name": ANTIPAD_PLANE_NAME,
                "material": mat,
                "origin_mm": plane_origin_mm,
                "size_mm": plane_size_mm,
                "role": "floating copper reference-plane blank (separate conducting body, no terminal)",
            }
        )
        plane_z0_mm = to_mm(self.antipad_plane_z_min_m)
        for idx, (cx, cy) in enumerate(centers):
            name = _antipad_hole_name(idx)
            hole_names.append(name)
            push(
                {
                    "op": "cylinder",
                    "name": name,
                    "material": "vacuum",
                    "orientation": "Z",
                    "base_center_mm": [to_mm(cx), to_mm(cy), plane_z0_mm],
                    "radius_mm": to_mm(self.antipad_diameter_m / 2.0),
                    "height_mm": to_mm(self.antipad_plane_thickness_m),
                    "num_sides": 0,
                    "role": f"via {idx} antipad clearance-hole tool",
                }
            )
        push(
            {
                "op": "subtract",
                "blank": [ANTIPAD_PLANE_NAME],
                "tool": list(hole_names),
                "keep_originals": False,
                "result": (
                    f"{ANTIPAD_PLANE_NAME} becomes floating copper sheet with {len(hole_names)} circular "
                    f"antipad clearance holes (r_out barrel {r_out_mm} mm < antipad radius "
                    f"{to_mm(self.antipad_diameter_m / 2.0)} mm)"
                ),
            }
        )
        live_pad_mm = base.live_region_pad_mm()
        push(
            {
                "op": "region",
                "name": REGION_NAME,
                "material": "vacuum",
                "pad_value": base.region_padding_percent,
                "pad_type": "Percentage Offset",
                "live_pad_type": "Absolute Offset",
                "live_pad_value_mm": list(live_pad_mm),
                "live_note": (
                    "Same live region pattern as V0.1.4: +/-X padding 0 mm so the two x-min terminal faces "
                    "border the Region; +/-Y and +/-Z use Absolute Offset. The Region automatically encloses "
                    "the outer-face pads below z=0 and above z=barrel_length."
                ),
                "role": "bounding vacuum region around copper body, pads and floating antipad plane",
            }
        )
        terminals = []
        for terminal in base_plan["excitation_plan"]["terminals"]:
            entry = copy.deepcopy(terminal)
            entry["face_id_resolved"] = False
            entry["executed"] = False
            terminals.append(entry)
        return {
            "schema_version": "maxwell_winding_core_stage_a_geometry_v018",
            "status": STATUS_PLAN,
            "executed": False,
            "units": "mm in *_mm fields (model_units='mm'); SI metres in config fields",
            "objects": objects,
            "object_count": len(objects),
            "united_copper_body": TOP_COPPER_NAME,
            "floating_conducting_bodies": [ANTIPAD_PLANE_NAME],
            "eddy_effects_assignment_suggestion": [TOP_COPPER_NAME, ANTIPAD_PLANE_NAME],
            "terminals": terminals,
            "region": {
                "name": REGION_NAME,
                "live_pad_mm": list(live_pad_mm),
                "note": "terminals remain on the x=0 top/bottom strip faces; pads are at x=5.5/6.5 mm, far from x=0",
            },
            "excitation_balance": self.check_excitation_balance(),
            "notes": [
                "All operations are UNEXECUTED draft specifications; no AEDT session or model was created.",
                "Pad outer-face placement adds copper volume outside the original strip z-range; update mesh/region measurements accordingly.",
                "Face-contact union and per-body loss extraction APIs are UNVERIFIED (see stage API items).",
            ],
        }


# ---------------------------------------------------------------------------
# Stage B: 4-layer / multi-turn planar winding port and geometry spec
# ---------------------------------------------------------------------------
SUPPORTED_WINDING_LAYER_COUNT = 4
WINDING_SYMBOLS = ("P", "S")
WINDING_CONNECTIONS = ("series", "parallel")
WINDING_GEOMETRY_MODES = ("equivalent_plate", "spiral_turns")


def evaluate_current_conservation(
    terminals: list[dict[str, Any]],
    layer_current_signed_a: tuple[float, ...] | list[float],
    *,
    ampere_turn_residual_a_turns: float,
    ampere_turn_scale: float,
) -> dict[str, Any]:
    """Pure KCL / per-layer / ampere-turn evaluator for winding terminal specs.

    Each terminal dict must carry ``layer_index`` and ``current_into_conductor_a``
    (positive = current injected into the copper at that face).  This function is
    deliberately tolerant of inconsistent input so tests can prove that tampered
    terminal tables are rejected (``ok=False``); it never raises on numeric values.
    """
    per_layer: dict[int, float] = {}
    total = 0.0
    abs_total = 0.0
    for terminal in terminals:
        layer_index = int(terminal["layer_index"])
        current = float(terminal["current_into_conductor_a"])
        per_layer[layer_index] = per_layer.get(layer_index, 0.0) + current
        total += current
        abs_total += abs(current)
    max_layer_abs = max((abs(value) for value in per_layer.values()), default=0.0)
    layer_ok = bool(per_layer) and max_layer_abs <= max(_CURRENT_ABS_TOL_A, _CURRENT_REL_TOL * abs_total)
    kcl_abs_tol = max(_CURRENT_ABS_TOL_A, _CURRENT_REL_TOL * abs_total)
    kcl_ok = abs(total) <= kcl_abs_tol
    at_tol = max(1e-12, _AMPERE_TURN_RTOL * max(abs(ampere_turn_scale), 1e-30))
    at_ok = abs(ampere_turn_residual_a_turns) <= at_tol
    layer_sum_a = sum(float(value) for value in layer_current_signed_a)
    return {
        "terminals_checked": len(terminals),
        "per_layer_current_into_conductor_a": {str(key): value for key, value in sorted(per_layer.items())},
        "max_layer_abs_imbalance_a": max_layer_abs,
        "layer_inlet_outlet_balance_ok": layer_ok,
        "total_current_into_all_conductors_a": total,
        "terminal_kcl_abs_tolerance_a": kcl_abs_tol,
        "terminal_kcl_ok": kcl_ok,
        "net_layer_current_a": layer_sum_a,
        "ampere_turn_residual_a_turns": float(ampere_turn_residual_a_turns),
        "ampere_turn_scale": float(ampere_turn_scale),
        "ampere_turn_tolerance_a_turns": at_tol,
        "ampere_turn_balance_ok": at_ok,
        "ok": layer_ok and kcl_ok and at_ok,
    }


@dataclass(frozen=True)
class PlanarWinding4LayerSpec:
    """Stage B spec: 4-layer / multi-turn planar winding ports, currents and geometry draft.

    Layers are stacked bottom-to-top along +z: layer k occupies
    ``z in [(k-1)*(t_cu+t_diel), (k-1)*(t_cu+t_diel) + t_cu]``.

    Electrical definition
    ---------------------
    * ``layer_sequence`` has 4 symbols from ``{"P", "S"}`` (both present); symbol
      index within the winding gives the layer id (``P1``, ``P2``, ...).
    * ``turns_per_layer`` (>= 1; default 2) is the number of series turns carried
      by each winding layer branch.  The effective winding turns are
      ``n_layers * turns_per_layer`` for a ``series`` winding and
      ``turns_per_layer`` for a ``parallel`` winding.
    * ``winding_connections`` = (P connection, S connection), each ``"series"`` or
      ``"parallel"``.  Series layers carry the full signed winding current; parallel
      layers share the winding current equally (prescribed current, not a solved
      natural current sharing).  Secondary current is derived from ampere-turn
      balance ``Np*Ip + Ns*Is = 0`` unless given explicitly (then checked).
    * P is the excitation (source) winding; S is the ampere-turn-balanced return
      winding (return sink).  Every modeled layer has two terminal faces on the
      x=0 / x=L planes: current enters the copper at its current_in face (+I_branch)
      and leaves at its current_out face (-I_branch), so per-layer and global
      terminal KCL hold by construction and the ampere-turn sum is zero.

    Geometry
    --------
    * ``geometry_mode="equivalent_plate"``: one equivalent solid copper plate per
      layer covering the outer footprint (20 x 10 mm default); the inner window
      (10 x 2 mm default) is recorded but NOT cut out; no spiral turns, vias,
      turn-arounds or end-windings are represented.  This is the B1 coupon that can
      be described with the existing PyAEDT box/terminal API baseline.
    * ``geometry_mode="spiral_turns"``: declares the intent to build physical
      multi-turn spiral layers with turn-arounds; this spec module deliberately
      generates NO spiral geometry (``spiral_geometry_generated=False``) and
      requires a future geometry API verification step.
    """

    layer_sequence: str = "PPSS"
    turns_per_layer: int = 2
    winding_connections: tuple[str, str] = ("series", "series")
    primary_current_rms_a: float = 10.0
    secondary_current_rms_a: float | None = None
    geometry_mode: str = "equivalent_plate"
    copper_thickness_m: float = 70.0e-6
    dielectric_thickness_m: float = 100.0e-6
    outer_length_m: float = 20.0e-3
    outer_width_m: float = 10.0e-3
    inner_length_m: float = 10.0e-3
    inner_width_m: float = 2.0e-3
    region_padding_percent: float = 100.0
    frequencies_hz: tuple[float, ...] = (100.0e3,)

    def __post_init__(self) -> None:
        # --- layer sequence ---
        if not isinstance(self.layer_sequence, str) or len(self.layer_sequence) != SUPPORTED_WINDING_LAYER_COUNT:
            raise ValueError(
                f"layer_sequence must be a {SUPPORTED_WINDING_LAYER_COUNT}-character string of 'P'/'S', "
                f"got {self.layer_sequence!r}"
            )
        unknown = sorted({ch for ch in self.layer_sequence if ch not in WINDING_SYMBOLS})
        if unknown:
            raise ValueError(f"layer_sequence contains unknown symbol(s) {unknown}; allowed: {WINDING_SYMBOLS}")
        counts = {sym: self.layer_sequence.count(sym) for sym in WINDING_SYMBOLS}
        if counts["P"] < 1 or counts["S"] < 1:
            raise ValueError(
                f"layer_sequence {self.layer_sequence!r} must contain at least one 'P' and one 'S' layer"
            )
        turns = _require_int("turns_per_layer", self.turns_per_layer, minimum=1, maximum=20)
        object.__setattr__(self, "turns_per_layer", turns)

        connections = _require_pair_str("winding_connections", self.winding_connections, WINDING_CONNECTIONS)
        object.__setattr__(self, "winding_connections", connections)

        # --- mode / geometry validation ---
        if not isinstance(self.geometry_mode, str) or self.geometry_mode not in WINDING_GEOMETRY_MODES:
            raise ValueError(f"geometry_mode must be one of {WINDING_GEOMETRY_MODES}, got {self.geometry_mode!r}")
        copper_t = _require_positive("copper_thickness_m", self.copper_thickness_m)
        diel_t = _require_positive("dielectric_thickness_m", self.dielectric_thickness_m)
        outer_l = _require_positive("outer_length_m", self.outer_length_m)
        outer_w = _require_positive("outer_width_m", self.outer_width_m)
        inner_l = _require_nonnegative("inner_length_m", self.inner_length_m)
        inner_w = _require_nonnegative("inner_width_m", self.inner_width_m)
        if inner_l >= outer_l:
            raise ValueError(f"inner_length_m ({inner_l}) must be < outer_length_m ({outer_l})")
        if inner_w >= outer_w:
            raise ValueError(f"inner_width_m ({inner_w}) must be < outer_width_m ({outer_w})")
        if (inner_l == 0.0) != (inner_w == 0.0):
            raise ValueError(
                "inner window must be fully unset (both 0) or a proper rectangle; got "
                f"({inner_l}, {inner_w})"
            )
        if self.geometry_mode == "spiral_turns" and (inner_l == 0.0 or inner_w == 0.0):
            raise ValueError("geometry_mode='spiral_turns' requires a positive inner window (inner_length_m/inner_width_m)")
        for name, value in (
            ("copper_thickness_m", copper_t),
            ("dielectric_thickness_m", diel_t),
            ("outer_length_m", outer_l),
            ("outer_width_m", outer_w),
            ("inner_length_m", inner_l),
            ("inner_width_m", inner_w),
        ):
            object.__setattr__(self, name, value)
        padding = _require_positive("region_padding_percent", self.region_padding_percent)
        if padding > 1000.0:
            raise ValueError(f"region_padding_percent must be in (0, 1000], got {padding}")
        object.__setattr__(self, "region_padding_percent", padding)

        # --- frequencies ---
        if isinstance(self.frequencies_hz, (str, bytes)) or not isinstance(self.frequencies_hz, (tuple, list)):
            raise ValueError("frequencies_hz must be a non-empty sequence of positive Hz values")
        if len(self.frequencies_hz) == 0:
            raise ValueError("frequencies_hz must not be empty")
        freqs = tuple(_require_positive(f"frequencies_hz[{i}]", f) for i, f in enumerate(self.frequencies_hz))
        for index in range(1, len(freqs)):
            if freqs[index] <= freqs[index - 1]:
                raise ValueError(f"frequencies_hz must be strictly increasing, got {list(freqs)}")
        object.__setattr__(self, "frequencies_hz", freqs)

        # --- effective turns / secondary current ---
        n_p_layers, n_s_layers = counts["P"], counts["S"]
        n_p_total = (n_p_layers * turns) if connections[0] == "series" else turns
        n_s_total = (n_s_layers * turns) if connections[1] == "series" else turns
        primary = _require_nonzero("primary_current_rms_a", self.primary_current_rms_a)
        object.__setattr__(self, "primary_current_rms_a", primary)
        if self.secondary_current_rms_a is None:
            secondary = -(n_p_total * primary) / n_s_total
            secondary_source = "derived_from_ampere_turn_balance"
        else:
            secondary = _require_nonzero("secondary_current_rms_a", self.secondary_current_rms_a)
            residual = n_p_total * primary + n_s_total * secondary
            scale = abs(n_p_total * primary) + abs(n_s_total * secondary)
            if abs(residual) > max(1e-12, _AMPERE_TURN_RTOL * scale):
                raise ValueError(
                    "winding currents do not satisfy ampere-turn balance Np*Ip + Ns*Is = 0: "
                    f"Np={n_p_total}, Ip={primary}, Ns={n_s_total}, Is={secondary}, "
                    f"residual={residual} A-turns"
                )
            secondary_source = "explicit_checked_against_ampere_turn_balance"
        object.__setattr__(self, "secondary_current_rms_a", secondary)

        # --- layer ids / branch currents (series full, parallel equal share) ---
        layer_ids: list[str] = []
        layer_windings: list[str] = []
        layer_local: list[int] = []
        layer_currents: list[float] = []
        counter = {"P": 0, "S": 0}
        winding_currents = {"P": primary, "S": secondary}
        for symbol in self.layer_sequence:
            counter[symbol] += 1
            layer_ids.append(f"{symbol}{counter[symbol]}")
            layer_windings.append(symbol)
            layer_local.append(counter[symbol])
            connection_index = 0 if symbol == "P" else 1
            if connections[connection_index] == "parallel":
                branch = winding_currents[symbol] / counts[symbol]
            else:
                branch = winding_currents[symbol]
            layer_currents.append(branch)
        ampere_turns = n_p_total * primary + n_s_total * secondary
        at_scale = abs(n_p_total * primary) + abs(n_s_total * secondary)
        net_layer_current = sum(layer_currents)
        layer_signed = tuple(layer_currents)
        abs_layer_sum = sum(abs(value) for value in layer_signed)

        stack_height = SUPPORTED_WINDING_LAYER_COUNT * copper_t + (SUPPORTED_WINDING_LAYER_COUNT - 1) * diel_t
        object.__setattr__(self, "n_primary_layers", n_p_layers)
        object.__setattr__(self, "n_secondary_layers", n_s_layers)
        object.__setattr__(self, "primary_total_turns", n_p_total)
        object.__setattr__(self, "secondary_total_turns", n_s_total)
        object.__setattr__(self, "secondary_current_source", secondary_source)
        object.__setattr__(self, "ampere_turn_balance_a_turns", ampere_turns)
        object.__setattr__(self, "ampere_turn_scale", at_scale)
        object.__setattr__(self, "layer_ids", tuple(layer_ids))
        object.__setattr__(self, "layer_windings", tuple(layer_windings))
        object.__setattr__(self, "layer_local_indices", tuple(layer_local))
        object.__setattr__(self, "layer_current_signed_a", layer_signed)
        object.__setattr__(self, "layer_current_magnitudes_a", tuple(abs(value) for value in layer_signed))
        object.__setattr__(self, "layer_current_signs", tuple(1 if value > 0 else -1 for value in layer_signed))
        object.__setattr__(self, "net_layer_current_a", net_layer_current)
        object.__setattr__(
            self,
            "magnetic_window_closed_1d",
            abs(net_layer_current) <= max(1e-12, 1e-9 * abs_layer_sum),
        )
        object.__setattr__(self, "layer_pitch_m", copper_t + diel_t)
        object.__setattr__(self, "stack_height_m", stack_height)
        object.__setattr__(self, "spiral_geometry_generated", False)

    # -- serialization ------------------------------------------------------
    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {}
        for item in fields(self):
            data[item.name] = getattr(self, item.name)
        data["winding_connections"] = list(self.winding_connections)
        data["frequencies_hz"] = list(self.frequencies_hz)
        return data

    # -- geometry -----------------------------------------------------------
    def layer_records(self) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        for index in range(SUPPORTED_WINDING_LAYER_COUNT):
            z0 = index * self.layer_pitch_m
            z1 = z0 + self.copper_thickness_m
            current = self.layer_current_signed_a[index]
            records.append(
                {
                    "layer_index": index + 1,
                    "layer_id": self.layer_ids[index],
                    "winding": self.layer_windings[index],
                    "winding_local_index": self.layer_local_indices[index],
                    "turns_per_layer": self.turns_per_layer,
                    "z_bottom_m": z0,
                    "z_top_m": z1,
                    "z_bottom_mm": to_mm(z0),
                    "z_top_mm": to_mm(z1),
                    "gap_to_next_m": self.dielectric_thickness_m if index < SUPPORTED_WINDING_LAYER_COUNT - 1 else None,
                    "gap_to_next_mm": (
                        to_mm(self.dielectric_thickness_m) if index < SUPPORTED_WINDING_LAYER_COUNT - 1 else None
                    ),
                    "origin_mm": [0.0, to_mm(-self.outer_width_m / 2.0), to_mm(z0)],
                    "size_mm": [
                        to_mm(self.outer_length_m),
                        to_mm(self.outer_width_m),
                        to_mm(self.copper_thickness_m),
                    ],
                    "current_sign": self.layer_current_signs[index],
                    "branch_current_rms_signed_a": current,
                    "branch_current_rms_magnitude_a": abs(current),
                    "current_flow_direction": "+x" if current > 0 else "-x",
                    "ampere_turns_contribution_a_turns": current * self.turns_per_layer,
                    "object_name": f"layer_{index + 1:02d}_{self.layer_ids[index]}",
                }
            )
        return records

    def terminal_table(self) -> list[dict[str, Any]]:
        """Per-layer current terminal faces (2 per layer; face ids unresolved)."""
        terminals: list[dict[str, Any]] = []
        for index, record in enumerate(self.layer_records()):
            z_center_m = 0.5 * (record["z_bottom_m"] + record["z_top_m"])
            area_m2 = self.outer_width_m * self.copper_thickness_m
            positive = record["branch_current_rms_signed_a"] > 0.0
            in_plane, in_coord = ("x_min", 0.0) if positive else ("x_max", self.outer_length_m)
            out_plane, out_coord = ("x_max", self.outer_length_m) if positive else ("x_min", 0.0)
            magnitude = abs(record["branch_current_rms_signed_a"])
            for role, plane, coord, signed_current, swap in (
                ("current_in", in_plane, in_coord, +magnitude, False),
                ("current_out", out_plane, out_coord, -magnitude, True),
            ):
                suffix = "in" if role == "current_in" else "out"
                name = f"I_L{index + 1:02d}_{record['layer_id']}_{suffix}"
                terminals.append(
                    {
                        "name": name,
                        "layer_index": record["layer_index"],
                        "layer_id": record["layer_id"],
                        "winding": record["winding"],
                        "terminal": "terminal_in" if role == "current_in" else "terminal_out",
                        "role": role,
                        "axis": "x",
                        "plane": plane,
                        "coordinate_m": coord,
                        "coordinate_mm": to_mm(coord),
                        "expected_face_center_mm": [to_mm(coord), 0.0, to_mm(z_center_m)],
                        "expected_area_m2": area_m2,
                        "expected_area_mm2": round(area_m2 * 1e6, 9),
                        "amplitude_a": magnitude,
                        "current_into_conductor_a": signed_current,
                        "swap_direction": swap,
                        "face_id_resolved": False,
                    }
                )
        return terminals

    def port_table(self) -> list[dict[str, Any]]:
        """Winding-level port definitions (excitation P source, return S sink)."""
        terminals = self.terminal_table()
        ports: list[dict[str, Any]] = []
        for symbol, role, connection_index in (("P", "excitation_source", 0), ("S", "return_sink", 1)):
            layers = [i for i, s in enumerate(self.layer_sequence) if s == symbol]
            connection = self.winding_connections[connection_index]
            effective_turns = (len(layers) * self.turns_per_layer) if connection == "series" else self.turns_per_layer
            winding_current = (
                self.primary_current_rms_a if symbol == "P" else float(self.secondary_current_rms_a)  # type: ignore[arg-type]
            )
            branch_currents = []
            for layer_index in layers:
                branch = self.layer_current_signed_a[layer_index]
                branch_currents.append(
                    {
                        "layer_index": layer_index + 1,
                        "layer_id": self.layer_ids[layer_index],
                        "branch_current_rms_signed_a": branch,
                        "current_share_of_winding": branch / winding_current if winding_current else None,
                    }
                )
            layer_terminals = [t for t in terminals if t["layer_index"] in {i + 1 for i in layers}]
            ports.append(
                {
                    "port_id": f"PORT_{symbol}",
                    "winding": symbol,
                    "role": role,
                    "connection": connection,
                    "n_layers": len(layers),
                    "layer_ids": [self.layer_ids[i] for i in layers],
                    "turns_per_layer": self.turns_per_layer,
                    "effective_turns": effective_turns,
                    "net_port_current_into_winding_signed_a": winding_current,
                    "net_port_current_magnitude_a": abs(winding_current),
                    "phase_deg": 0.0 if winding_current > 0 else 180.0,
                    "n_branches": 1 if connection == "series" else len(layers),
                    "branch_current_definition": (
                        "series layers carry the full winding current (same current through each layer)"
                        if connection == "series"
                        else "parallel layers share the winding current equally (prescribed, not solved)"
                    ),
                    "branches": branch_currents,
                    "current_in_terminals": [
                        {"terminal": t["name"], "layer_index": t["layer_index"], "face": t["plane"]}
                        for t in layer_terminals
                        if t["role"] == "current_in"
                    ],
                    "current_out_terminals": [
                        {"terminal": t["name"], "layer_index": t["layer_index"], "face": t["plane"]}
                        for t in layer_terminals
                        if t["role"] == "current_out"
                    ],
                    "turns_contribution_a_turns": effective_turns * winding_current,
                    "return_definition": (
                        "primary excitation winding: prescribed current I_p at phase 0 deg enters at its "
                        "current_in terminals; secondary winding current I_s = -(Np/Ns)*I_p is the "
                        "ampere-turn-balanced return current of the modeled domain"
                        if symbol == "S"
                        else "excitation source winding: prescribed current enters at current_in terminals and "
                        "returns to the source at current_out terminals"
                    ),
                }
            )
        return ports

    # -- checks -------------------------------------------------------------
    def check_current_conservation(
        self, terminal_override: list[dict[str, Any]] | None = None
    ) -> dict[str, Any]:
        terminals = self.terminal_table() if terminal_override is None else terminal_override
        result = evaluate_current_conservation(
            terminals,
            self.layer_current_signed_a,
            ampere_turn_residual_a_turns=self.ampere_turn_balance_a_turns,
            ampere_turn_scale=self.ampere_turn_scale,
        )
        result["secondary_current_source"] = self.secondary_current_source
        result["winding_port_currents_a"] = {
            "P": self.primary_current_rms_a,
            "S": self.secondary_current_rms_a,
        }
        result["magnetic_window_closed_1d"] = bool(self.magnetic_window_closed_1d)
        result["secondary_current_override_hint"] = (
            "ampere-turn balance is enforced at construction; pass terminal_override to test tampered "
            "terminal currents"
        )
        return result

    def check_boundary_conditions(self) -> dict[str, Any]:
        """Region/terminal-boundary and layer-separation checks (spec-level only)."""
        checks: list[dict[str, Any]] = []

        def add(check_id: str, passed: bool, detail: str) -> None:
            checks.append({"check_id": check_id, "passed": bool(passed), "detail": detail})

        span_mm = max(to_mm(self.outer_length_m), to_mm(self.outer_width_m), to_mm(self.stack_height_m))
        pad_mm = 0.5 * span_mm * self.region_padding_percent / 100.0
        live_pad_mm = [0.0, 0.0, pad_mm, pad_mm, pad_mm, pad_mm]
        region_x = (0.0, to_mm(self.outer_length_m))
        region_y = (-to_mm(self.outer_width_m) / 2.0 - pad_mm, to_mm(self.outer_width_m) / 2.0 + pad_mm)
        region_z = (-pad_mm, to_mm(self.stack_height_m) + pad_mm)
        checks.append(
            {
                "check_id": "B-REGION-X-01",
                "passed": region_x[0] == 0.0 and abs(region_x[1] - to_mm(self.outer_length_m)) <= 1e-9,
                "detail": f"Region x = {list(region_x)} mm with zero +/-X padding (live pad {live_pad_mm})",
            }
        )
        add(
            "B-REGION-PAD-01",
            pad_mm > 0.0 and region_y[0] < -to_mm(self.outer_width_m) / 2.0 and region_z[0] < 0.0,
            f"+/-Y and +/-Z Region padding {pad_mm:g} mm > 0; region z {[round(v, 6) for v in region_z]} mm",
        )
        records = self.layer_records()
        gaps = [records[i + 1]["z_bottom_m"] - records[i]["z_top_m"] for i in range(len(records) - 1)]
        add(
            "B-LAYER-GAP-01",
            all(gap > _TOL_M for gap in gaps),
            f"adjacent copper-layer gaps {[to_mm(g) for g in gaps]} mm are all > 0 (no overlap/touch)",
        )
        terminals = self.terminal_table()
        faces_on_planes = all(
            (t["plane"] == "x_min" and abs(t["coordinate_m"]) <= _TOL_M)
            or (t["plane"] == "x_max" and abs(t["coordinate_m"] - self.outer_length_m) <= _TOL_M)
            for t in terminals
        )
        add(
            "B-TERMINAL-BOUNDARY-01",
            faces_on_planes and len(terminals) == 2 * SUPPORTED_WINDING_LAYER_COUNT,
            f"{len(terminals)} terminal faces lie on the Region x=0 / x=L planes",
        )
        footprint_ok = all(
            record["origin_mm"][0] == 0.0
            and abs(record["origin_mm"][1] + to_mm(self.outer_width_m) / 2.0) <= 1e-9
            and abs(record["z_top_mm"] - to_mm(record["z_top_m"])) <= 1e-9
            and record["z_top_mm"] <= to_mm(self.stack_height_m) + 1e-9
            for record in records
        )
        add("B-ENVELOPE-01", footprint_ok, "all 4 layer boxes lie inside the outer 20 x 10 mm x stack envelope")
        window_ok = True
        window_note = "no inner window (inner_length_m == inner_width_m == 0)"
        if self.inner_length_m > 0.0 and self.inner_width_m > 0.0:
            window_ok = self.inner_length_m < self.outer_length_m and self.inner_width_m < self.outer_width_m
            window_note = (
                f"inner window {to_mm(self.inner_length_m):g} x {to_mm(self.inner_width_m):g} mm recorded "
                f"({self.geometry_mode}); cut_out="
                f"{self.geometry_mode == 'spiral_turns'}"
            )
        add("B-WINDOW-01", window_ok, window_note)
        add(
            "B-SYMMETRY-01",
            True,
            "no electromagnetic symmetry boundary is used in the first pass; full 4-layer + Region model",
        )
        return {
            "ok": all(item["passed"] for item in checks),
            "checks": checks,
            "live_region_pad_mm": live_pad_mm,
            "region_bounds_mm": {
                "x": list(region_x),
                "y": [round(region_y[0], 6), round(region_y[1], 6)],
                "z": [round(region_z[0], 6), round(region_z[1], 6)],
            },
            "terminal_faces_on_region_x_planes": faces_on_planes,
            "layer_z_gaps_mm": [to_mm(gap) for gap in gaps],
            "symmetry_used": False,
        }

    def excitation_return_definition(self) -> dict[str, Any]:
        return {
            "primary_excitation": {
                "port_id": "PORT_P",
                "winding": "P",
                "connection": self.winding_connections[0],
                "net_current_rms_signed_a": self.primary_current_rms_a,
                "effective_turns": self.primary_total_turns,
                "convention": (
                    "current enters the winding at its current_in terminal faces and leaves at its "
                    "current_out faces; positive current flows +x in the layers"
                ),
            },
            "secondary_return": {
                "port_id": "PORT_S",
                "winding": "S",
                "connection": self.winding_connections[1],
                "net_current_rms_signed_a": self.secondary_current_rms_a,
                "effective_turns": self.secondary_total_turns,
                "ampere_turn_balance": "Np*Ip + Ns*Is = 0",
                "current_source": self.secondary_current_source,
                "convention": (
                    "I_s is the ampere-turn-balanced return current of the modeled domain. Series S "
                    "layers carry I_s through every S layer; parallel S layers each carry I_s/n_S "
                    "(equal share prescribed, not solved). Negative I_s means net current leaves the S "
                    "winding at its current_in terminals (reverse direction to P)."
                ),
            },
            "layer_terminal_kcl": (
                "every modeled layer has one current_in (+|I_branch|) and one current_out (-|I_branch|) "
                "terminal; the global sum over all terminal currents is zero by construction"
            ),
            "external_circuit_coupling": (
                "NOT modeled: no external circuit, no lumped RL/mutual coupling and no circuit co-simulation; "
                "terminal currents are prescribed (current-driven) per layer face"
            ),
        }

    def geometry_port_spec(self) -> dict[str, Any]:
        """Compact JSON-ready Stage B spec record (all unexecuted)."""
        conservation = self.check_current_conservation()
        boundaries = self.check_boundary_conditions()
        return {
            "schema_version": "maxwell_winding_core_stage_b_spec_v018",
            "status": STATUS_PLAN,
            "executed": False,
            "config": self.to_dict(),
            "derived": {
                "n_primary_layers": self.n_primary_layers,
                "n_secondary_layers": self.n_secondary_layers,
                "primary_total_turns": self.primary_total_turns,
                "secondary_total_turns": self.secondary_total_turns,
                "secondary_current_source": self.secondary_current_source,
                "secondary_current_rms_a": self.secondary_current_rms_a,
                "ampere_turn_balance_a_turns": self.ampere_turn_balance_a_turns,
                "layer_current_signed_a": list(self.layer_current_signed_a),
                "net_layer_current_a": self.net_layer_current_a,
                "magnetic_window_closed_1d": self.magnetic_window_closed_1d,
                "stack_height_mm": to_mm(self.stack_height_m),
                "spiral_geometry_generated": self.spiral_geometry_generated,
                "requires_unverified_spiral_geometry_api": self.geometry_mode == "spiral_turns",
            },
            "layers": self.layer_records(),
            "ports": self.port_table(),
            "terminals": self.terminal_table(),
            "current_conservation": conservation,
            "boundary_conditions": boundaries,
            "excitation_return_definition": self.excitation_return_definition(),
            "limitations": [
                "Equivalent solid plate per layer in geometry_mode='equivalent_plate': the inner window is recorded, not cut; no spiral turns, vias, turn-arounds or end-windings are modeled.",
                "Multi-turn turns_per_layer enters the electrical (turns, ampere-turn, port) definition only; physical spiral turn-around geometry is NOT generated by this spec (spiral_turns mode is a declaration only).",
                "Parallel current sharing is prescribed equally, not solved; natural sharing needs a circuit-coupled model outside this scope.",
                "No core, no external circuit, no thermal coupling, no manufacturing/DRC checks; hardware NOT_RELEASED.",
            ],
        }


# ---------------------------------------------------------------------------
# Stage C: planar core geometry draft + unfilled material card + solution type
# ---------------------------------------------------------------------------
CORE_SHAPES = ("planar_E_plus_E_symmetric_halves_draft",)
CORE_MATERIAL_STATUS = "NOT_FILLED_REQUIRES_QUALIFIED_VENDOR_DATASHEET_OR_MATERIAL_CARD"


def core_material_card_placeholder() -> dict[str, Any]:
    """Explicitly unfilled core material card; no numeric material values are invented."""
    return {
        "status": CORE_MATERIAL_STATUS,
        "validated_for_stage_c": False,
        "material_name": None,
        "relative_permeability_initial": None,
        "saturation_flux_density_t": None,
        "electrical_conductivity_s_per_m": None,
        "core_loss_model": None,
        "core_loss_coefficients": None,
        "temperature_range_c": None,
        "provenance": None,
        "required_fields": [
            "material_name + vendor/datasheet revision",
            "relative_permeability_initial (or full B-H curve for transient)",
            "saturation_flux_density_t and its temperature dependence",
            "electrical_conductivity_s_per_m (for eddy-current core loss treatment)",
            "core_loss_model + coefficients with frequency/flux/temperature validity range",
            "temperature_range_c and provenance/source hash",
        ],
        "note": (
            "No core material numeric data is supplied in V0.1.18. Repository Steinmetz extracts and "
            "curated literature points are NOT automatically validated material cards; do not use "
            "synthetic or placeholder values as material data."
        ),
    }


def core_solution_type_applicability() -> list[dict[str, Any]]:
    """EddyCurrent vs Magnetic Transient applicability for the Stage C core study."""
    return [
        {
            "solution_type": "EddyCurrent",
            "display_name": "Maxwell 3D EddyCurrent (time-harmonic, runtime category AC Magnetic)",
            "executed": False,
            "planned_role": "primary candidate for frequency-domain core loss / inductance study once a material card is validated",
            "formulation": "linear frequency-domain time-harmonic solver with eddy currents and loss models",
            "applicable_when": [
                "linear core operating region with no DC-bias saturation",
                "steady-state sinusoidal excitation evaluated one frequency point at a time",
                "core loss representable by a validated loss model (CoreLoss) over the frequency/flux range",
                "core conductivity / lamination homogenisation is part of the qualified material card",
            ],
            "not_applicable_when": [
                "saturation, DC bias or nonlinear B-H behaviour is significant",
                "non-sinusoidal waveforms with significant harmonics drive the loss question",
                "material properties must vary with temperature within one solve",
            ],
            "core_eddy_notes": (
                "Ferrite conductivity and any lamination/homogenisation must come from the qualified card; "
                "if a solid core is given conductivity with eddy effects on, eddy loss appears in SolidLoss "
                "and must be separated from CoreLoss. CoreLoss vs SolidLoss attribution must be verified "
                "per body (core halves vs copper windings)."
            ),
            "api_status": (
                "Core material setup and nonzero CoreLoss were NOT exercised in V0.1.4-V0.1.7: CoreLoss was "
                "enumerated as an available AC Magnetic quantity and returned 0.0 with no core present. "
                "Core material property calls and loss-model setup remain UNVERIFIED."
            ),
            "budget_estimate_status": "estimated from element scaling (Stage C coarse/fine cases)",
        },
        {
            "solution_type": "Magnetic Transient",
            "display_name": "Maxwell 3D Magnetic Transient (time-domain, nonlinear)",
            "executed": False,
            "planned_role": "conditional escalation only if Stage C/operating point shows saturation, DC bias or non-sinusoidal excitation",
            "formulation": "time-domain transient solver supporting nonlinear B-H curves, hysteresis and eddy currents",
            "applicable_when": [
                "nonlinear B-H / saturation / DC bias / remanence must be represented",
                "arbitrary time-domain current waveforms and harmonics are required",
                "inrush, start-up or fault transient flux excursions are studied",
            ],
            "not_applicable_when": [
                "linear sinusoidal steady state is sufficient (time stepping is far more expensive)",
                "no validated nonlinear B-H / loss curves are available",
            ],
            "core_eddy_notes": (
                "Requires full B-H data (and hysteresis/loss model), waveform/time-step/stop-time definition, "
                "and substantially larger memory/time than a 2-pass EddyCurrent run; no numeric budget is "
                "claimed until material card and waveform are defined."
            ),
            "api_status": (
                "PyAEDT/AEDT transient solution type, setup properties, nonlinear material setup and loss "
                "report names are entirely UNVERIFIED in this repository; no transient solve is planned in V0.1.18."
            ),
            "budget_estimate_status": "NOT_BUDGETED_REQUIRES_TRANSIENT_PLAN_AFTER_MATERIAL_CARD",
        },
    ]


@dataclass(frozen=True)
class PlanarCoreSpec:
    """Stage C planar E+E core geometry DRAFT around the Stage B winding envelope.

    Coordinate frame: core midplane at z=0; the winding stack spans
    ``[-winding_stack_height/2, +winding_stack_height/2]`` (shift Stage B z by
    +stack/2 when mapping).  Each core half is a symmetric E-shape with a back
    plate and an outer side wall around the winding footprint plus a center leg
    passing through the winding inner window.

    All dimensions are PLANNING DRAFT values (not a core datasheet and not
    manufacturing geometry).  Material properties are deliberately NOT part of this
    dataclass; see :func:`core_material_card_placeholder` (unfilled).
    """

    winding_outer_length_m: float = 20.0e-3
    winding_outer_width_m: float = 10.0e-3
    winding_inner_length_m: float = 10.0e-3
    winding_inner_width_m: float = 2.0e-3
    winding_stack_height_m: float = 0.58e-3
    core_outer_x_m: float = 26.6e-3
    core_outer_y_m: float = 16.6e-3
    side_wall_thickness_m: float = 3.0e-3
    center_leg_x_m: float = 9.4e-3
    center_leg_y_m: float = 1.4e-3
    winding_clearance_m: float = 0.3e-3
    back_plate_thickness_m: float = 3.0e-3
    half_height_m: float = 6.0e-3
    air_gap_m: float = 0.0
    core_shape: str = "planar_E_plus_E_symmetric_halves_draft"
    material_status: str = "UNFILLED_PLACEHOLDER_NO_NUMERIC_MATERIAL_VALUES"

    def __post_init__(self) -> None:
        if not isinstance(self.core_shape, str) or self.core_shape not in CORE_SHAPES:
            raise ValueError(f"core_shape must be one of {CORE_SHAPES}, got {self.core_shape!r}")
        if self.material_status != "UNFILLED_PLACEHOLDER_NO_NUMERIC_MATERIAL_VALUES":
            raise ValueError(
                "PlanarCoreSpec carries geometry only; material_status must stay "
                "'UNFILLED_PLACEHOLDER_NO_NUMERIC_MATERIAL_VALUES' (use a separate validated material "
                "card before any Stage C live attempt)"
            )
        positive_fields = (
            "winding_outer_length_m",
            "winding_outer_width_m",
            "winding_inner_length_m",
            "winding_inner_width_m",
            "winding_stack_height_m",
            "core_outer_x_m",
            "core_outer_y_m",
            "side_wall_thickness_m",
            "center_leg_x_m",
            "center_leg_y_m",
            "back_plate_thickness_m",
            "half_height_m",
        )
        for name in positive_fields:
            object.__setattr__(self, name, _require_positive(name, getattr(self, name)))
        object.__setattr__(self, "winding_clearance_m", _require_nonnegative("winding_clearance_m", self.winding_clearance_m))
        object.__setattr__(self, "air_gap_m", _require_nonnegative("air_gap_m", self.air_gap_m))
        if self.winding_inner_length_m >= self.winding_outer_length_m or self.winding_inner_width_m >= self.winding_outer_width_m:
            raise ValueError("winding inner window must be smaller than the winding outer footprint")
        window_x = self.core_outer_x_m - 2.0 * self.side_wall_thickness_m
        window_y = self.core_outer_y_m - 2.0 * self.side_wall_thickness_m
        if window_x <= 0.0 or window_y <= 0.0:
            raise ValueError("core side walls consume the whole core footprint; no window remains")
        if window_x + _TOL_M < self.winding_outer_length_m + 2.0 * self.winding_clearance_m:
            raise ValueError(
                f"core window x ({window_x} m) must be >= winding outer length ({self.winding_outer_length_m} m) "
                f"+ 2*clearance ({2 * self.winding_clearance_m} m)"
            )
        if window_y + _TOL_M < self.winding_outer_width_m + 2.0 * self.winding_clearance_m:
            raise ValueError(
                f"core window y ({window_y} m) must be >= winding outer width ({self.winding_outer_width_m} m) "
                f"+ 2*clearance ({2 * self.winding_clearance_m} m)"
            )
        if self.center_leg_x_m + 2.0 * self.winding_clearance_m > self.winding_inner_length_m + _TOL_M:
            raise ValueError(
                f"center leg x ({self.center_leg_x_m} m) + 2*clearance exceeds winding inner window length "
                f"({self.winding_inner_length_m} m)"
            )
        if self.center_leg_y_m + 2.0 * self.winding_clearance_m > self.winding_inner_width_m + _TOL_M:
            raise ValueError(
                f"center leg y ({self.center_leg_y_m} m) + 2*clearance exceeds winding inner window width "
                f"({self.winding_inner_width_m} m)"
            )
        if self.back_plate_thickness_m >= self.half_height_m:
            raise ValueError(
                f"back_plate_thickness_m ({self.back_plate_thickness_m} m) must be < half_height_m "
                f"({self.half_height_m} m) so legs have positive height"
            )
        back_plate_z_min = self.half_height_m - self.back_plate_thickness_m
        half_stack = self.winding_stack_height_m / 2.0
        if back_plate_z_min <= half_stack + _TOL_M:
            raise ValueError(
                f"core back plate starts at z={back_plate_z_min} m from the core midplane, which overlaps "
                f"or touches the winding stack top at z={half_stack} m"
            )
        object.__setattr__(self, "window_x_m", window_x)
        object.__setattr__(self, "window_y_m", window_y)
        object.__setattr__(self, "back_plate_z_min_m", back_plate_z_min)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {}
        for item in fields(self):
            data[item.name] = getattr(self, item.name)
        data.update(
            {
                "core_outer_x_mm": to_mm(self.core_outer_x_m),
                "core_outer_y_mm": to_mm(self.core_outer_y_m),
                "side_wall_thickness_mm": to_mm(self.side_wall_thickness_m),
                "center_leg_x_mm": to_mm(self.center_leg_x_m),
                "center_leg_y_mm": to_mm(self.center_leg_y_m),
                "winding_clearance_mm": to_mm(self.winding_clearance_m),
                "back_plate_thickness_mm": to_mm(self.back_plate_thickness_m),
                "half_height_mm": to_mm(self.half_height_m),
                "air_gap_mm": to_mm(self.air_gap_m),
                "window_x_mm": to_mm(self.window_x_m),
                "window_y_mm": to_mm(self.window_y_m),
                "back_plate_z_min_mm": to_mm(self.back_plate_z_min_m),
                "winding_stack_height_mm": to_mm(self.winding_stack_height_m),
                "draft_dimension_note": (
                    "planning draft dimensions only - NOT a vendor core datasheet; replace with a real "
                    "core drawing before any Stage C build"
                ),
            }
        )
        return data

    def check_geometry(self) -> dict[str, Any]:
        checks: list[dict[str, Any]] = []

        def add(check_id: str, passed: bool, detail: str) -> None:
            checks.append({"check_id": check_id, "passed": bool(passed), "detail": detail})

        clr_x = (self.window_x_m - self.winding_outer_length_m) / 2.0
        clr_y = (self.window_y_m - self.winding_outer_width_m) / 2.0
        leg_clr_x = (self.winding_inner_length_m - self.center_leg_x_m) / 2.0
        leg_clr_y = (self.winding_inner_width_m - self.center_leg_y_m) / 2.0
        z_clr = self.back_plate_z_min_m - self.winding_stack_height_m / 2.0
        add(
            "C-WINDOW-01",
            clr_x + _TOL_M >= self.winding_clearance_m and clr_y + _TOL_M >= self.winding_clearance_m,
            f"window-to-winding clearance x={to_mm(clr_x):.6g} mm, y={to_mm(clr_y):.6g} mm >= required "
            f"{to_mm(self.winding_clearance_m):.6g} mm",
        )
        add(
            "C-CENTERLEG-01",
            leg_clr_x + _TOL_M >= self.winding_clearance_m and leg_clr_y + _TOL_M >= self.winding_clearance_m,
            f"center-leg-to-winding clearance x={to_mm(leg_clr_x):.6g} mm, y={to_mm(leg_clr_y):.6g} mm >= "
            f"required {to_mm(self.winding_clearance_m):.6g} mm",
        )
        add(
            "C-ZCLEARANCE-01",
            z_clr > _TOL_M,
            f"back plate to winding top z-clearance {to_mm(z_clr):.6g} mm > 0",
        )
        add(
            "C-HALVES-01",
            self.air_gap_m >= 0.0 and self.core_outer_x_m > self.winding_outer_length_m and self.core_outer_y_m > self.winding_outer_width_m,
            f"two E halves span z=0..+/-{to_mm(self.half_height_m):g} mm around the winding midplane; air_gap "
            f"{to_mm(self.air_gap_m):g} mm; core outer footprint encloses winding",
        )
        add(
            "C-MATERIAL-01",
            False,
            "BLOCKED: core material card is an unfilled placeholder; Stage C cannot pass this gate until a "
            "qualified material card with provenance is provided",
        )
        return {
            "ok_geometry_only": all(item["passed"] for item in checks if item["check_id"] != "C-MATERIAL-01"),
            "material_gate_passed": False,
            "checks": checks,
            "window_to_winding_clearance_mm": {"x": to_mm(clr_x), "y": to_mm(clr_y)},
            "center_leg_clearance_mm": {"x": to_mm(leg_clr_x), "y": to_mm(leg_clr_y)},
            "back_plate_to_winding_z_clearance_mm": to_mm(z_clr),
            "core_midplane_frame_note": (
                "core frame z=0 at winding midplane; Stage B layer z coordinates shift by "
                f"+{to_mm(self.winding_stack_height_m / 2.0):g} mm"
            ),
        }


# ---------------------------------------------------------------------------
# Stage D: thermal coupling requirements only (no thermal FEA)
# ---------------------------------------------------------------------------
THERMAL_MODES = ("sequential_one_way_with_optional_weak_two_way_iteration",)


@dataclass(frozen=True)
class ThermalCouplingRequirements:
    """Stage D thermal coupling requirements/scheme ONLY - never a thermal FEA result.

    Defines the required loss-map and boundary-condition inputs, the optional weak
    electro-thermal iteration rule using the L0 copper temperature coefficient, and
    convergence/margin gates.  It computes no temperature field and claims no
    temperature rise.
    """

    mode: str = "sequential_one_way_with_optional_weak_two_way_iteration"
    ambient_temperature_c: float = 25.0
    max_iterations: int = 3
    temperature_convergence_k: float = 1.0
    loss_convergence_relative: float = 0.01
    max_temperature_margin_k: float = 10.0
    copper_temperature_coefficient_per_k: float = 0.00393
    copper_reference_temperature_c: float = 20.0

    def __post_init__(self) -> None:
        if not isinstance(self.mode, str) or self.mode not in THERMAL_MODES:
            raise ValueError(f"mode must be one of {THERMAL_MODES}, got {self.mode!r}")
        ambient = _require_positive("ambient_temperature_c_absolute", self.ambient_temperature_c + 273.15) - 273.15
        object.__setattr__(self, "ambient_temperature_c", ambient)
        object.__setattr__(self, "max_iterations", _require_int("max_iterations", self.max_iterations, minimum=1, maximum=20))
        object.__setattr__(
            self, "temperature_convergence_k", _require_positive("temperature_convergence_k", self.temperature_convergence_k)
        )
        loss_rel = _require_positive("loss_convergence_relative", self.loss_convergence_relative)
        if loss_rel >= 1.0:
            raise ValueError(f"loss_convergence_relative must be < 1, got {loss_rel}")
        object.__setattr__(self, "loss_convergence_relative", loss_rel)
        object.__setattr__(
            self, "max_temperature_margin_k", _require_nonnegative("max_temperature_margin_k", self.max_temperature_margin_k)
        )
        object.__setattr__(
            self,
            "copper_temperature_coefficient_per_k",
            _require_positive("copper_temperature_coefficient_per_k", self.copper_temperature_coefficient_per_k),
        )
        object.__setattr__(
            self,
            "copper_reference_temperature_c",
            _require_positive("copper_reference_temperature_absolute", self.copper_reference_temperature_c + 273.15) - 273.15,
        )

    def to_dict(self) -> dict[str, Any]:
        data = {item.name: getattr(self, item.name) for item in fields(self)}
        data["status"] = STATUS_PLAN
        data["executed"] = False
        data["is_thermal_fea_model"] = False
        return data

    def required_loss_inputs(self) -> list[dict[str, Any]]:
        return [
            {
                "input_id": "D-LOSS-01",
                "name": "per-body time-average SolidLoss map",
                "detail": (
                    "SolidLoss split per conducting body (top/bottom copper/pads/barrels/antipad plane; later "
                    "per winding layer) at each validated operating frequency from Stage A/B; total plus "
                    "spatial loss-density distribution for hotspots"
                ),
                "source_stage": "A/B (C for core body)",
                "status": "NOT_COLLECTED",
                "executed": False,
            },
            {
                "input_id": "D-LOSS-02",
                "name": "core loss density distribution",
                "detail": (
                    "CoreLoss total and loss density (W/m^3) on core halves from a Stage C solve with a "
                    "validated core loss model and qualified material card"
                ),
                "source_stage": "C",
                "status": "NOT_COLLECTED",
                "executed": False,
            },
            {
                "input_id": "D-LOSS-03",
                "name": "operating current / phase / harmonic definition",
                "detail": (
                    "RMS winding currents, frequency points and waveform/harmonic content associated with "
                    "the loss map (sinusoidal steady state vs PWM/non-sinusoidal)"
                ),
                "source_stage": "system operating point (not defined here)",
                "status": "NOT_DEFINED",
                "executed": False,
            },
            {
                "input_id": "D-LOSS-04",
                "name": "surface loss flux map for coupling",
                "detail": (
                    "Optional spatially resolved surface/volume loss flux exported on the conductor/core "
                    "boundaries to map losses onto a thermal mesh; mapping interpolation error to be bounded"
                ),
                "source_stage": "A/B/C field export",
                "status": "NOT_DEFINED",
                "executed": False,
            },
        ]

    def required_boundary_inputs(self) -> list[dict[str, Any]]:
        return [
            {
                "input_id": "D-BC-01",
                "name": "ambient temperature and cooling concept",
                "detail": "ambient temperature, natural/forced convection, enclosure and mounting orientation",
                "status": "NOT_DEFINED",
                "executed": False,
            },
            {
                "input_id": "D-BC-02",
                "name": "convection/radiation coefficients with provenance and uncertainty",
                "detail": "surface h and emissivity sources; sensitivity range required, no default assumed",
                "status": "NOT_DEFINED",
                "executed": False,
            },
            {
                "input_id": "D-BC-03",
                "name": "PCB/insulation/core conduction stack",
                "detail": (
                    "copper thickness, prepreg/dielectric thermal conductivity and thickness with provenance, "
                    "thermal interface materials, core-to-ambient path"
                ),
                "status": "NOT_DEFINED",
                "executed": False,
            },
            {
                "input_id": "D-BC-04",
                "name": "via-array / spreading thermal resistance model",
                "detail": (
                    "L0 analytical via-array steady R_th and PCB spreading assumptions are inputs only; "
                    "they are NOT an FEA thermal result and carry no qualification status"
                ),
                "status": "NOT_DEFINED",
                "executed": False,
            },
            {
                "input_id": "D-BC-05",
                "name": "loss-temperature coupling rule",
                "detail": (
                    "sigma(T) = sigma_ref / (1 + alpha*(T - T_ref)) with alpha = "
                    f"{self.copper_temperature_coefficient_per_k} 1/K at T_ref = {self.copper_reference_temperature_c} degC "
                    "(L0 copper rule); weak iteration: solve fields at T -> map losses -> solve thermal -> update "
                    "sigma(T) and repeat until |dT| <= temperature_convergence_k and |dLoss|/Loss <= loss_convergence_relative "
                    f"(max {self.max_iterations} iterations)"
                ),
                "status": "DEFINED_L0_RULE_ONLY",
                "executed": False,
            },
        ]

    def coupling_scheme(self) -> list[dict[str, Any]]:
        return [
            {
                "step": 1,
                "name": "one-way sequential loss-to-thermal",
                "executed": False,
                "detail": (
                    "take validated Stage A/B/C loss map at a fixed temperature, run an independently "
                    "selected thermal solver/calculator, obtain temperature field/rise; no feedback yet"
                ),
                "required_before_start": ["D-LOSS-01", "D-LOSS-02", "D-LOSS-03", "D-BC-01..04"],
            },
            {
                "step": 2,
                "name": "optional weak two-way electro-thermal iteration",
                "executed": False,
                "detail": (
                    "update copper conductivity with the L0 alpha rule at the updated temperature, re-run "
                    "the field model, remap losses and repeat until temperature and loss convergence; "
                    "explicitly a weak (not monolithic) coupling; convergence and iteration count recorded"
                ),
                "required_before_start": ["step 1 complete", "thermal tool selected and settings saved"],
            },
            {
                "step": 3,
                "name": "thermal acceptance and margin review",
                "executed": False,
                "detail": (
                    "compare computed temperatures against qualified insulation/ambient limits with the "
                    "required margin; record that no thermal qualification exists until an actual thermal "
                    "solver run passes and is independently checked"
                ),
                "required_before_start": ["step 2 complete", "qualified temperature limits defined"],
            },
        ]

    def claim_flags(self) -> dict[str, Any]:
        return {
            "thermal_fea_executed": False,
            "thermal_solver_selected": False,
            "temperature_field_available": False,
            "temperature_rise_result_available": False,
            "thermally_qualified": False,
            "design_release_usable": False,
            "hardware_release_status": HARDWARE_RELEASE_STATUS,
            "note": (
                "Stage D is a requirements/coupling plan only: no thermal solver was run and no temperature "
                "value, thermal resistance result or qualification claim is produced."
            ),
        }

    def check_requirements(self) -> dict[str, Any]:
        loss_inputs = self.required_loss_inputs()
        boundary_inputs = self.required_boundary_inputs()
        flags = self.claim_flags()
        checks = [
            {"check_id": "D-MODE-01", "passed": self.mode in THERMAL_MODES, "detail": f"coupling mode {self.mode}"},
            {
                "check_id": "D-INPUTS-01",
                "passed": len(loss_inputs) >= 3 and len(boundary_inputs) >= 4,
                "detail": f"{len(loss_inputs)} loss inputs and {len(boundary_inputs)} boundary inputs listed",
            },
            {
                "check_id": "D-CLAIMS-01",
                "passed": not any(
                    flags[key]
                    for key in (
                        "thermal_fea_executed",
                        "temperature_field_available",
                        "temperature_rise_result_available",
                        "thermally_qualified",
                        "design_release_usable",
                    )
                ),
                "detail": "all thermal result/qualification claim flags are False (plan-only stage)",
            },
        ]
        return {
            "ok": all(item["passed"] for item in checks),
            "checks": checks,
            "claim_flags": flags,
            "inputs_not_collected": sum(1 for item in [*loss_inputs, *boundary_inputs] if item["status"] in ("NOT_COLLECTED", "NOT_DEFINED")),
        }


def stage_d_budget_placeholder() -> dict[str, Any]:
    """Explicit no-budget block for Stage D (no Maxwell mesh, no thermal solver chosen)."""
    return {
        "applicable": False,
        "status": "NOT_BUDGETED_NO_THERMAL_SOLVER_SELECTED",
        "executed": False,
        "estimated": False,
        "estimated_total_solve_time_s": None,
        "estimated_memory_gate_gb": None,
        "planned_cases": [],
        "reason": (
            "Stage D is a thermal coupling requirements plan only. No thermal FEA tool/method has been "
            "selected, no thermal mesh is defined and no temperature-dependent material card exists; "
            "therefore no mesh, memory or time number is estimated and no thermal solve is scheduled."
        ),
    }


# ---------------------------------------------------------------------------
# Markdown-free validation helpers for Stage D / generic plan hygiene
# ---------------------------------------------------------------------------
def summarize_stage_budgets(cases: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate per-case planning budgets into stage totals (required cases only)."""
    required = [case for case in cases if case.get("required") is True]
    optional = [case for case in cases if case.get("required") is not True]

    def total(field_name: str) -> float:
        return round(sum(float(case[field_name]) for case in required), 1)

    return {
        "required_case_ids": [case["case_id"] for case in required],
        "optional_case_ids": [case["case_id"] for case in optional],
        "required_case_count": len(required),
        "optional_case_count": len(optional),
        "required_elements_base_total": sum(int(case["elements_base"]) for case in required),
        "required_elements_high_total": sum(int(case["elements_high"]) for case in required),
        "required_case_elapsed_s_low_total": total("case_elapsed_s_low"),
        "required_case_elapsed_s_base_total": total("case_elapsed_s_base"),
        "required_case_elapsed_s_high_total": total("case_elapsed_s_high"),
        "memory_gate_gb_max": max((float(case["memory_gate_gb"]) for case in required), default=None),
        "recommended_case_timebox_s": max((int(case["recommended_case_timebox_s"]) for case in cases), default=None),
        "estimate_kind": "planning_estimate_not_measured",
    }
