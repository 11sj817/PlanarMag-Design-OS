"""Maxwell 3D 2via coupon DC/low-frequency anchor and power-balance PLAN (offline only).

Scope
-----
This module closes the *planning* gap identified by the V0.1.5 independent analytical
review of the V0.1.4 100 kHz 2via coupon result:

* V0.1.4 solved one 100 kHz point on a two-strip + two-plated-via coupon and stayed
  ``UNVERIFIED_LIVE`` because there was no DC / low-frequency anchor, no terminal
  current or power balance postprocessing, and only one frequency.
* V0.1.5's validation campaign ended ``FAILED`` (three solver-stage failures; the
  optional same-mesh 100 kHz reproduction solved and matched V0.1.4 exactly).

This module produces **offline, unexecuted plan JSON only**:

1. ``dc_conduction_anchor`` - Maxwell 3D DC Conduction plan for a real 3D ``R_dc``.
2. ``lowfreq_eddy_current_anchor`` - low-frequency linear-band EddyCurrent plan
   (default 100 Hz and 1 kHz) where ``SolidLoss -> R_ac(f) ~ R_dc``.
3. ``balance_100k_postprocess`` - 100 kHz terminal current-surface / via-share /
   voltage-drop / power-integration / energy-error postprocessing plan.

It reuses the strict geometry validation and geometry primitives of
:class:`planarmag.solvers.maxwell.via3d_runner.Via3DConfig` (12 x 3 x 0.035 mm
double copper, two plated vias d=0.3 mm / 25 um plating / 1.6 mm barrel by default).
Nothing here launches AEDT, imports ``ansys``/``pyaedt``, builds a model or solves.

Status vocabulary
-----------------
* ``UNVERIFIED_DRY_RUN`` - return value of :func:`run_anchor_plan_dry_run`; pure
  in-memory result, no file or directory is created.
* ``UNVERIFIED_DRY_RUN_NOT_EXECUTED`` - status stored in the plan/artifact JSON.
* ``NOT_RELEASED`` - hardware release status, always.

No result in this module is an ``R_dc`` value, a low-frequency anchor result, a
power-balance check or a solver result.  Existing V0.1.4 / V0.1.5 statuses are quoted
read-only and unchanged.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
from collections.abc import Sequence
from dataclasses import dataclass, field, fields
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from planarmag.analytical.conductor import skin_depth
from planarmag.solvers.maxwell.via3d_runner import (
    MESH_OP_NAME,
    REGION_NAME,
    TERMINAL_IN_NAME,
    TERMINAL_OUT_NAME,
    TOP_COPPER_NAME,
    Via3DConfig,
)

# ---------------------------------------------------------------------------
# Public constants
# ---------------------------------------------------------------------------
PLAN_SCHEMA_VERSION = "maxwell_via_anchor_plan_v1"
RESULT_SCHEMA_VERSION = "maxwell_via_anchor_plan_result_v1"
ARTIFACT_SCHEMA_VERSION = "maxwell_via_anchor_plan_artifact_v1"
PLAN_FILENAME = "maxwell_via_anchor_plan.json"
ARTIFACT_FILENAME = "maxwell_via_anchor_plan_v016.json"
ARTIFACT_SIZE_LIMIT_BYTES = 150 * 1024

V014_EVIDENCE_RELPATH = "artifacts/maxwell_via3d/via3d_live_summary.json"
V015_EVIDENCE_RELPATH = "artifacts/maxwell_via3d_validation/via3d_validation_summary.json"
V015_REVIEW_RELPATH = "docs/research/via_3d_result_review_v015.md"

STATUS_DRY_RUN = "UNVERIFIED_DRY_RUN"
STATUS_PLAN = "UNVERIFIED_DRY_RUN_NOT_EXECUTED"
HARDWARE_RELEASE_STATUS = "NOT_RELEASED"
SOLVER_CONTEXT_LABEL = (
    "Ansys Maxwell 3D on AEDT 2026 R1 / PyAEDT 1.9.0 (future live execution; "
    "NOT run by this module)"
)
API_BASELINE_NOTE = (
    "Geometry, region, solid current terminal, length-mesh and EddyCurrent setup calls follow "
    "the repository PyAEDT 1.9.0 / via3d_runner patterns used by the real V0.1.4 run. "
    "DC Conduction solution/setup/report names, multi-point sweep behavior and fields-calculator "
    "expressions are candidates that MUST be confirmed by runtime enumeration before any live attempt."
)

DEFAULT_LOWFREQ_FREQUENCIES_HZ = (100.0, 1000.0)
DEFAULT_BALANCE_FREQUENCY_HZ = 100_000.0
LOWFREQ_MIN_HZ = 1.0
LOWFREQ_BAND_LIMIT_HZ = 5_000.0
LOWFREQ_MAX_THICKNESS_OVER_SKIN_DEPTH = 0.1
BALANCE_FREQUENCY_MAX_HZ = 100.0e6

DC_PLAN_ID = "dc_conduction_anchor"
LOWFREQ_PLAN_ID = "lowfreq_eddy_current_anchor"
BALANCE_PLAN_ID = "balance_100k_postprocess"

_IDENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
_VERSION_RE = re.compile(r"^\d{4}\.\d$")
_RESERVED_MATERIALS = {"vacuum", "air", "copper"}
_STEP_RTOL = 1.0e-9
_LEN_TOL_M = 1.0e-12

#: Proposed acceptance gates for a FUTURE real solve + postprocess.  None of these
#: gates has been evaluated; they are plan criteria, not validation results.
PROPOSED_ACCEPTANCE_THRESHOLDS: dict[str, float] = {
    "kcl_relative_imbalance_max": 0.01,
    "stub_cut_net_current_abs_max_a": 0.01,
    "via_split_sum_relative_imbalance_max": 0.01,
    "terminal_power_vs_solid_loss_relative_diff_max": 0.02,
    "terminal_power_target_relative_diff": 0.01,
    "r_from_voltage_vs_r_from_loss_relative_diff_max": 0.01,
    "dc_r_loss_vs_r_voltage_relative_diff_max": 0.01,
    "dc_vs_lowfreq_r_relative_diff_max": 0.01,
    "lowfreq_r_variation_relative_max": 0.01,
    "lowfreq_peak_phasor_loss_ratio_target": 0.5,
    "lowfreq_peak_phasor_loss_ratio_relative_diff_max": 0.01,
    "energy_error_pct_max": 1.0,
    "delta_energy_pct_max": 1.0,
    "mesh_convergence_rel_change_max": 0.03,
}


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _to_mm(value_m: float) -> float:
    """Convert metres to a clean millimetre float for presentation/API calls."""
    return float(f"{value_m * 1e3:.12g}")


def _hz_to_aedt_string(freq_hz: float) -> str:
    for scale, unit in ((1e9, "GHz"), (1e6, "MHz"), (1e3, "kHz"), (1.0, "Hz")):
        if freq_hz >= scale:
            return f"{freq_hz / scale:.12g}{unit}"
    return f"{freq_hz:.12g}Hz"


def _json_ready(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _json_ready(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_ready(item) for item in value]
    return value


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[4]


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


def _normalize_lowfrequencies(value: Any) -> tuple[tuple[float, ...], float | None]:
    if isinstance(value, (str, bytes)) or not isinstance(value, (tuple, list)):
        raise ValueError(
            f"lowfreq_frequencies_hz must be a non-empty sequence of Hz values, got {value!r}"
        )
    if len(value) == 0:
        raise ValueError("lowfreq_frequencies_hz must contain at least one frequency")
    freqs: list[float] = []
    for index, item in enumerate(value):
        freq = _require_positive_real(f"lowfreq_frequencies_hz[{index}]", item)
        if freq < LOWFREQ_MIN_HZ or freq > LOWFREQ_BAND_LIMIT_HZ:
            raise ValueError(
                f"lowfreq_frequencies_hz[{index}]={freq} Hz is outside the low-frequency anchor "
                f"band [{LOWFREQ_MIN_HZ}, {LOWFREQ_BAND_LIMIT_HZ}] Hz"
            )
        freqs.append(freq)
    normalized = tuple(freqs)
    for index in range(1, len(normalized)):
        if normalized[index] <= normalized[index - 1]:
            raise ValueError(
                f"lowfreq_frequencies_hz must be strictly increasing, got {list(normalized)}"
            )
    step: float | None = None
    if len(normalized) > 1:
        step = (normalized[-1] - normalized[0]) / (len(normalized) - 1)
        for index in range(len(normalized) - 1):
            delta = normalized[index + 1] - normalized[index]
            if not math.isclose(delta, step, rel_tol=_STEP_RTOL, abs_tol=0.0):
                raise ValueError(
                    "lowfreq_frequencies_hz must be uniformly spaced when more than one frequency "
                    f"is given (single LinearStep sweep), got {list(normalized)}"
                )
    return normalized, step


def _equivalent(left: Any, right: Any, *, rel_tol: float = 1e-9, abs_tol: float = 1e-15) -> bool:
    """Numeric-tolerant recursive equality for quoted geometry/operating point checks."""
    if isinstance(left, bool) or isinstance(right, bool):
        return left is right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return math.isclose(float(left), float(right), rel_tol=rel_tol, abs_tol=abs_tol)
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(
            _equivalent(left[key], right[key], rel_tol=rel_tol, abs_tol=abs_tol) for key in left
        )
    if isinstance(left, (list, tuple)) and isinstance(right, (list, tuple)):
        return len(left) == len(right) and all(
            _equivalent(a, b, rel_tol=rel_tol, abs_tol=abs_tol) for a, b in zip(left, right)
        )
    return left == right


def _dig(data: Any, *keys: Any, default: Any = None) -> Any:
    current = data
    for key in keys:
        if isinstance(current, dict) and key in current:
            current = current[key]
        elif isinstance(current, list) and isinstance(key, int) and 0 <= key < len(current):
            current = current[key]
        else:
            return default
        if current is None:
            return default
    return current


def _mohm(ohm: float | None) -> float | None:
    if ohm is None:
        return None
    return float(f"{ohm * 1e3:.12g}")


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class ViaAnchorPlanConfig:
    """Strict SI configuration for the V0.1.6 2via anchor / power-balance plan.

    Geometry and material fields mirror :class:`Via3DConfig`; validation is delegated
    to a real ``Via3DConfig`` instance built in ``__post_init__`` so the coupon is
    bit-for-bit the same geometry definition as the V0.1.4 live runner.

    ``current_a`` is used as the DC current (DC Conduction plan) and as the numeric
    ``assign_current`` amplitude (EddyCurrent plans).  V0.1.4 treated the numeric
    EddyCurrent amplitude as a peak phasor and computed ``R_ac = 2*P_solid/I_peak**2``;
    the low-frequency anchor and DC plan exist to confirm this convention.

    ``lowfreq_frequencies_hz`` must lie in ``[LOWFREQ_MIN_HZ, LOWFREQ_BAND_LIMIT_HZ]``,
    be strictly increasing and uniformly spaced, and keep the thickest copper layer
    electrically thin (t / skin_depth <= 0.1).  ``balance_frequency_hz`` must exceed
    the highest low-frequency anchor and stay <= 100 MHz.
    """

    # Identification (each design/setup name must be a legal, distinct AEDT identifier)
    project_name: str = "pmdos_via_anchor_v016"
    dc_design_name: str = "via3d_dc_anchor"
    lowfreq_design_name: str = "via3d_lowfreq_anchor"
    balance_design_name: str = "via3d_balance_100k"
    dc_setup_name: str = "Setup_DC_anchor"
    lowfreq_setup_name: str = "Setup_EC_lowfreq"
    balance_setup_name: str = "Setup_EC_balance"
    aedt_version: str | None = None
    non_graphical: bool = True

    # Copper strips (SI metres) - same defaults as Via3DConfig
    top_copper_thickness_m: float = 35.0e-6
    top_copper_width_m: float = 3.0e-3
    top_copper_length_m: float = 12.0e-3
    bottom_copper_thickness_m: float = 35.0e-6
    bottom_copper_width_m: float = 3.0e-3
    bottom_copper_length_m: float = 12.0e-3

    # Via geometry (SI metres) - 2via coupon scope of V0.1.6
    via_finished_diameter_m: float = 0.3e-3
    via_plating_thickness_m: float = 25.0e-6
    via_barrel_length_m: float = 1.6e-3
    via_layout: str = "2via"
    via_pitch_m: float = 1.0e-3
    via_pitch_y_m: float | None = None
    via_centers_m: tuple[tuple[float, float], ...] | None = None

    # Material / excitation
    copper_material_name: str = "copper_via3d"
    copper_conductivity_s_per_m: float = 58.0e6
    current_a: float = 1.0

    # Anchor frequencies (Hz)
    lowfreq_frequencies_hz: tuple[float, ...] = DEFAULT_LOWFREQ_FREQUENCIES_HZ
    balance_frequency_hz: float = DEFAULT_BALANCE_FREQUENCY_HZ

    # Mesh / adaptive setup settings (defaults match V0.1.4 coarse run)
    maximum_passes: int = 12
    minimum_passes: int = 1
    percent_error: float = 1.0
    region_padding_percent: float = 100.0
    mesh_max_length_m: float | None = 0.2e-3
    mesh_max_elements: int | None = 150000
    cores: int | None = 4

    _via3d: Via3DConfig = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        name_fields = (
            "project_name",
            "dc_design_name",
            "lowfreq_design_name",
            "balance_design_name",
            "dc_setup_name",
            "lowfreq_setup_name",
            "balance_setup_name",
            "copper_material_name",
        )
        for name in name_fields:
            _require_ident(name, getattr(self, name))
        if self.copper_material_name.casefold() in _RESERVED_MATERIALS:
            raise ValueError(
                "copper_material_name must be a custom project material name, not "
                f"{self.copper_material_name!r}"
            )
        if len({self.dc_design_name, self.lowfreq_design_name, self.balance_design_name}) != 3:
            raise ValueError(
                "dc_design_name, lowfreq_design_name and balance_design_name must be distinct"
            )
        if len({self.dc_setup_name, self.lowfreq_setup_name, self.balance_setup_name}) != 3:
            raise ValueError(
                "dc_setup_name, lowfreq_setup_name and balance_setup_name must be distinct"
            )
        if self.aedt_version is not None:
            if not isinstance(self.aedt_version, str) or not _VERSION_RE.match(self.aedt_version):
                raise ValueError(
                    f"aedt_version must look like '2026.1' or be None, got {self.aedt_version!r}"
                )
        if not isinstance(self.non_graphical, bool) or self.non_graphical is not True:
            raise ValueError("non_graphical must be True; interactive/GUI AEDT runs are not supported")
        if self.via_layout != "2via":
            raise ValueError(
                "V0.1.6 anchor plan is scoped to the 2via coupon: via_layout must be '2via', "
                f"got {self.via_layout!r}"
            )

        lowfreq, _ = _normalize_lowfrequencies(self.lowfreq_frequencies_hz)
        object.__setattr__(self, "lowfreq_frequencies_hz", lowfreq)

        balance = _require_positive_real("balance_frequency_hz", self.balance_frequency_hz)
        if balance > BALANCE_FREQUENCY_MAX_HZ:
            raise ValueError(
                f"balance_frequency_hz={balance} Hz exceeds the supported upper bound "
                f"{BALANCE_FREQUENCY_MAX_HZ} Hz"
            )
        if balance <= lowfreq[-1]:
            raise ValueError(
                f"balance_frequency_hz ({balance} Hz) must be greater than the highest "
                f"low-frequency anchor frequency ({lowfreq[-1]} Hz)"
            )
        object.__setattr__(self, "balance_frequency_hz", balance)

        # Delegate all geometry / material / mesh / name validation to Via3DConfig.
        base = Via3DConfig(
            project_name=self.project_name,
            design_name=self.lowfreq_design_name,
            solution_type="EddyCurrent",
            setup_name=self.lowfreq_setup_name,
            aedt_version=self.aedt_version,
            non_graphical=self.non_graphical,
            top_copper_thickness_m=self.top_copper_thickness_m,
            top_copper_width_m=self.top_copper_width_m,
            top_copper_length_m=self.top_copper_length_m,
            bottom_copper_thickness_m=self.bottom_copper_thickness_m,
            bottom_copper_width_m=self.bottom_copper_width_m,
            bottom_copper_length_m=self.bottom_copper_length_m,
            via_finished_diameter_m=self.via_finished_diameter_m,
            via_plating_thickness_m=self.via_plating_thickness_m,
            via_barrel_length_m=self.via_barrel_length_m,
            via_layout=self.via_layout,
            via_pitch_m=self.via_pitch_m,
            via_pitch_y_m=self.via_pitch_y_m,
            via_centers_m=self.via_centers_m,
            copper_material_name=self.copper_material_name,
            copper_conductivity_s_per_m=self.copper_conductivity_s_per_m,
            frequencies_hz=(balance,),
            current_rms_a=self.current_a,
            maximum_passes=self.maximum_passes,
            minimum_passes=self.minimum_passes,
            percent_error=self.percent_error,
            region_padding_percent=self.region_padding_percent,
            mesh_max_length_m=self.mesh_max_length_m,
            mesh_max_elements=self.mesh_max_elements,
            cores=self.cores,
        )
        object.__setattr__(self, "_via3d", base)

        # Low-frequency anchor must stay in the electrically thin (quasi-DC) band.
        rho = 1.0 / base.copper_conductivity_s_per_m
        thickest = max(base.top_copper_thickness_m, base.bottom_copper_thickness_m)
        for freq in lowfreq:
            delta = skin_depth(freq, rho)
            ratio = thickest / delta
            if ratio > LOWFREQ_MAX_THICKNESS_OVER_SKIN_DEPTH + 1.0e-12:
                raise ValueError(
                    f"lowfreq_frequencies_hz contains {freq} Hz where max copper thickness / skin "
                    f"depth = {ratio:.6g} > {LOWFREQ_MAX_THICKNESS_OVER_SKIN_DEPTH} (thickness "
                    f"{thickest} m, skin depth {delta} m); lower the low-frequency anchor frequency "
                    "so the anchor stays quasi-DC"
                )

    # -- derived properties -------------------------------------------------
    @property
    def base_via3d_config(self) -> Via3DConfig:
        """The validated Via3DConfig carrying the shared coupon geometry."""
        return self._via3d

    @property
    def rho_ohm_m(self) -> float:
        return 1.0 / self._via3d.copper_conductivity_s_per_m

    @property
    def lowfreq_step_hz(self) -> float | None:
        freqs = self.lowfreq_frequencies_hz
        if len(freqs) < 2:
            return None
        return (freqs[-1] - freqs[0]) / (len(freqs) - 1)

    @property
    def balance_frequency_khz(self) -> float:
        return self.balance_frequency_hz * 1.0e-3

    def skin_depth_checks(self) -> list[dict[str, Any]]:
        """L0 skin-depth table at every anchor frequency (analytical, not a solver output)."""
        rho = self.rho_ohm_m
        thickest = max(self._via3d.top_copper_thickness_m, self._via3d.bottom_copper_thickness_m)
        rows: list[dict[str, Any]] = []
        for role, freqs in (
            ("lowfreq_anchor", self.lowfreq_frequencies_hz),
            ("balance_100k", (self.balance_frequency_hz,)),
        ):
            for freq in freqs:
                delta = skin_depth(freq, rho)
                rows.append(
                    {
                        "role": role,
                        "frequency_hz": freq,
                        "frequency_khz": freq * 1.0e-3,
                        "skin_depth_m": delta,
                        "skin_depth_mm": _to_mm(delta),
                        "thickest_copper_m": thickest,
                        "thickest_copper_mm": _to_mm(thickest),
                        "thickness_over_skin_depth": thickest / delta,
                    }
                )
        return rows

    # -- serialization ------------------------------------------------------
    def to_dict(self) -> dict[str, Any]:
        """JSON-ready dict of declared configuration fields (SI units)."""
        data: dict[str, Any] = {}
        for item in fields(self):
            if not item.init:
                continue
            data[item.name] = getattr(self, item.name)
        return _json_ready(data)

    @classmethod
    def from_via3d_config(cls, base: Via3DConfig, **overrides: Any) -> "ViaAnchorPlanConfig":
        """Build an anchor plan config reusing geometry/material/mesh fields of ``base``."""
        if not isinstance(base, Via3DConfig):
            raise TypeError("base must be a Via3DConfig instance")
        kwargs: dict[str, Any] = {
            "aedt_version": base.aedt_version,
            "non_graphical": base.non_graphical,
            "top_copper_thickness_m": base.top_copper_thickness_m,
            "top_copper_width_m": base.top_copper_width_m,
            "top_copper_length_m": base.top_copper_length_m,
            "bottom_copper_thickness_m": base.bottom_copper_thickness_m,
            "bottom_copper_width_m": base.bottom_copper_width_m,
            "bottom_copper_length_m": base.bottom_copper_length_m,
            "via_finished_diameter_m": base.via_finished_diameter_m,
            "via_plating_thickness_m": base.via_plating_thickness_m,
            "via_barrel_length_m": base.via_barrel_length_m,
            "via_layout": base.via_layout,
            "via_pitch_m": base.via_pitch_m,
            "via_pitch_y_m": base.via_pitch_y_m,
            "via_centers_m": base.via_centers_m,
            "copper_material_name": base.copper_material_name,
            "copper_conductivity_s_per_m": base.copper_conductivity_s_per_m,
            "current_a": base.current_rms_a,
            "maximum_passes": base.maximum_passes,
            "minimum_passes": base.minimum_passes,
            "percent_error": base.percent_error,
            "region_padding_percent": base.region_padding_percent,
            "mesh_max_length_m": base.mesh_max_length_m,
            "mesh_max_elements": base.mesh_max_elements,
            "cores": base.cores,
        }
        kwargs.update(overrides)
        return cls(**kwargs)


# ---------------------------------------------------------------------------
# L0 analytical references (never solver results)
# ---------------------------------------------------------------------------
def naive_dc_reference(config: ViaAnchorPlanConfig) -> dict[str, Any]:
    """Reproduce the V0.1.4 ``R_dc_naive`` 1-D segment reference from geometry.

    ``R = R_strip_top(x_mean) + R_strip_bottom(x_mean) + R_barrel_single / n_vias``
    where ``x_mean`` is the mean via x coordinate.  This ignores current crowding,
    spreading and dead-end stubs; it is a scale reference only, never an anchor.
    """
    base = config.base_via3d_config
    rho = config.rho_ohm_m
    centers = base.via_centers_resolved_m
    x_mean = sum(cx for cx, _ in centers) / len(centers)
    strip_top = rho * x_mean / (base.top_copper_width_m * base.top_copper_thickness_m)
    strip_bottom = rho * x_mean / (base.bottom_copper_width_m * base.bottom_copper_thickness_m)
    barrel_single = base.via_barrel_length_m / (
        base.copper_conductivity_s_per_m
        * math.pi
        * (base.via_outer_radius_m**2 - base.via_inner_radius_m**2)
    )
    barrels_parallel = barrel_single / len(centers)
    total = strip_top + strip_bottom + barrels_parallel
    return {
        "kind": "L0_naive_1d_segment_reference_not_a_solver_result",
        "model": "R_dc_naive = R_strip_top(x_mean) + R_strip_bottom(x_mean) + R_barrel_single / n_vias",
        "mean_via_x_m": x_mean,
        "mean_via_x_mm": _to_mm(x_mean),
        "strip_top_ohm": strip_top,
        "strip_bottom_ohm": strip_bottom,
        "strips_two_way_ohm": strip_top + strip_bottom,
        "barrel_single_ohm": barrel_single,
        "barrels_parallel_ohm": barrels_parallel,
        "r_dc_naive_total_ohm": total,
        "r_dc_naive_total_mohm": _mohm(total),
        "matches_v014_naive_definition": True,
        "note": (
            "Same 1-D series/parallel segment estimate as V0.1.4 r_dc_naive_reference; it charges "
            "the full current along the mean via x in both strips and assumes equal barrel sharing. "
            "It is a scale reference only, NOT a validated via R_dc and NOT an acceptance anchor."
        ),
    }


def ladder_dc_references(config: ViaAnchorPlanConfig) -> dict[str, Any]:
    """Improved 1-D series/parallel references (optimised split, forced 50/50, optimistic lower bound)."""
    base = config.base_via3d_config
    rho = config.rho_ohm_m
    centers = base.via_centers_resolved_m
    in_line = all(abs(cy) <= _LEN_TOL_M for _, cy in centers) and len(centers) == 2
    x0, x1 = sorted(cx for cx, _ in centers)
    length_m_span = x1 - x0
    r_top = rho / (base.top_copper_width_m * base.top_copper_thickness_m)
    r_bot = rho / (base.bottom_copper_width_m * base.bottom_copper_thickness_m)
    r2 = r_top + r_bot
    r_barrel = base.via_barrel_length_m / (
        base.copper_conductivity_s_per_m
        * math.pi
        * (base.via_outer_radius_m**2 - base.via_inner_radius_m**2)
    )
    applicable = bool(in_line and x0 > 0.0 and x1 > x0)
    if not applicable:
        return {
            "kind": "L0_1d_series_parallel_reference_not_a_solver_result",
            "applicable": False,
            "reason": (
                "1-D ladder reference assumes exactly two vias on the strip centreline y=0 "
                "with distinct x positions > 0; got centres "
                f"{[[_to_mm(cx), _to_mm(cy)] for cx, cy in centers]} mm"
            ),
            "r_barrel_single_ohm": r_barrel,
            "r_dc_ladder_opt_ohm": None,
            "r_dc_ladder_opt_mohm": None,
            "forced_equal_split_ohm": None,
            "forced_equal_split_mohm": None,
            "optimistic_lower_bound_ohm": None,
            "optimistic_lower_bound_mohm": None,
            "via0_share_opt": None,
            "via1_share_opt": None,
        }
    share_opt = (r_barrel + r2 * length_m_span) / (r2 * length_m_span + 2.0 * r_barrel)
    r_opt = (
        r2 * x0
        + r2 * length_m_span * (1.0 - share_opt) ** 2
        + r_barrel * (share_opt**2 + (1.0 - share_opt) ** 2)
    )
    r_equal = r2 * x0 + r2 * length_m_span * 0.25 + 0.5 * r_barrel
    near_edge_start = x0 - base.via_outer_radius_m
    r_lower = (r2 * near_edge_start + 0.5 * r_barrel) if near_edge_start >= 0.0 else None
    share_by_index = {
        f"via_{idx}": (share_opt if cx == x0 else 1.0 - share_opt)
        for idx, (cx, _) in enumerate(centers)
    }
    return {
        "kind": "L0_1d_series_parallel_reference_not_a_solver_result",
        "applicable": True,
        "formula_optimised": (
            "R(u) = r2*x0 + r2*(x1-x0)*(1-u)^2 + R_barrel*(u^2+(1-u)^2); "
            "u* = (R_barrel + r2*(x1-x0)) / (r2*(x1-x0) + 2*R_barrel); "
            "r2 = rho/(w_top*t_top) + rho/(w_bot*t_bot)"
        ),
        "formula_forced_equal_split": "R = r2*x0 + 0.25*r2*(x1-x0) + 0.5*R_barrel",
        "formula_optimistic_lower_bound": "R = r2*(x0 - r_out) + 0.5*R_barrel",
        "via_x_sorted_m": [x0, x1],
        "via_x_sorted_mm": [_to_mm(x0), _to_mm(x1)],
        "r_per_length_loop_ohm_per_m": r2,
        "r_barrel_single_ohm": r_barrel,
        "via0_share_opt": share_opt,
        "via1_share_opt": 1.0 - share_opt,
        "via_shares_by_index_opt": share_by_index,
        "r_dc_ladder_opt_ohm": r_opt,
        "r_dc_ladder_opt_mohm": _mohm(r_opt),
        "forced_equal_split_ohm": r_equal,
        "forced_equal_split_mohm": _mohm(r_equal),
        "optimistic_lower_bound_ohm": r_lower,
        "optimistic_lower_bound_mohm": _mohm(r_lower),
        "note": (
            "1-D ladder reference from docs/research/via_3d_result_review_v015.md (recomputed from "
            "geometry). Ignores 3-D spreading/constriction, via-entry crowding, finite width, "
            "dead-end stub fields and pads. It is an L0 plausibility reference only, NOT a "
            "substitute for the DC Conduction anchor and NOT an acceptance gate."
        ),
    }


def build_analytical_l0_references(config: ViaAnchorPlanConfig) -> dict[str, Any]:
    """Bundle L0 analytical references, skin-depth table and review screening band."""
    return {
        "kind": "L0_analytical_references_not_solver_results",
        "conductivity_s_per_m": config.copper_conductivity_s_per_m,
        "rho_ohm_m": config.rho_ohm_m,
        "naive_v014_style": naive_dc_reference(config),
        "ladder_1d_series_parallel": ladder_dc_references(config),
        "skin_depth_checks": config.skin_depth_checks(),
        "review_screening_band_mohm": {
            "band": [2.3, 2.9],
            "wide_band": [2.0, 3.2],
            "source": "docs/research/via_3d_result_review_v015.md (engineering screening band)",
            "status": "engineering_screening_only_not_acceptance_gate",
        },
        "usage_note": (
            "Use these L0 numbers only to judge plausibility/scale after a real solve. A real 3-D "
            "R_dc may exceed the 1-D ladder reference because of spreading/constriction around vias; "
            "no value in this section is a measured or solved R_dc."
        ),
    }


# ---------------------------------------------------------------------------
# Existing evidence (read-only, tolerant of missing files)
# ---------------------------------------------------------------------------
def _read_evidence_file(root: Path, relpath: str) -> dict[str, Any]:
    path = root / relpath
    if not path.is_file():
        return {"available": False, "relpath": relpath, "error": "file not found"}
    try:
        raw = path.read_bytes()
    except Exception as exc:  # pragma: no cover - filesystem dependent
        return {"available": False, "relpath": relpath, "error": f"{type(exc).__name__}: {exc}"}
    # Canonicalise line endings for text evidence so recorded SHA-256/size are
    # stable across Windows CRLF and Linux LF checkouts (deterministic artifact).
    if path.suffix.lower() in {".json", ".jsonl", ".md", ".txt", ".csv"}:
        raw = raw.replace(b"\r\n", b"\n")
    entry: dict[str, Any] = {
        "available": True,
        "relpath": relpath,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "size_bytes": len(raw),
    }
    return entry


def load_existing_evidence(root: str | Path | None = None) -> dict[str, Any]:
    """Load read-only hashes and parsed JSON of V0.1.4 / V0.1.5 evidence artifacts.

    Missing/unparseable files are reported with ``available=False``; no values are
    invented.  Returned ``data`` blocks are only used to quote summary fields.
    """
    root_path = Path(root) if root is not None else _repo_root()

    def _load(relpath: str, *, parse_json: bool) -> dict[str, Any]:
        entry = _read_evidence_file(root_path, relpath)
        if not entry["available"] or not parse_json:
            return entry
        try:
            parsed = json.loads((root_path / relpath).read_text(encoding="utf-8"))
        except Exception as exc:
            entry["available"] = False
            entry["error"] = f"JSON parse failed: {type(exc).__name__}: {exc}"
            return entry
        if not isinstance(parsed, dict):
            entry["available"] = False
            entry["error"] = "JSON root is not an object"
            return entry
        entry["data"] = parsed
        return entry

    return {
        "policy": (
            "read-only summary quotes from compact repository artifacts; source files are "
            "untouched and only relative repository paths are recorded"
        ),
        "v014": _load(V014_EVIDENCE_RELPATH, parse_json=True),
        "v015": _load(V015_EVIDENCE_RELPATH, parse_json=True),
        "v015_review_doc": _load(V015_REVIEW_RELPATH, parse_json=False),
    }


_V014_GEOMETRY_FIELDS = (
    "top_copper_thickness_m",
    "top_copper_width_m",
    "top_copper_length_m",
    "bottom_copper_thickness_m",
    "bottom_copper_width_m",
    "bottom_copper_length_m",
    "via_finished_diameter_m",
    "via_plating_thickness_m",
    "via_barrel_length_m",
    "via_layout",
    "via_pitch_m",
    "via_pitch_y_m",
    "via_centers_m",
    "copper_material_name",
    "copper_conductivity_s_per_m",
)


def _summarize_v014(
    entry: dict[str, Any], config: ViaAnchorPlanConfig, geometry_plan: dict[str, Any]
) -> dict[str, Any]:
    if not entry.get("available") or not isinstance(entry.get("data"), dict):
        return {
            "available": False,
            "relpath": entry.get("relpath", V014_EVIDENCE_RELPATH),
            "error": entry.get("error", "unavailable"),
            "quoted_values": None,
        }
    data = entry["data"]
    v014_config = _dig(data, "model", "config", default={})
    our_centers = [
        [cx, cy] for cx, cy in config.base_via3d_config.via_centers_resolved_m
    ]
    plan_cmp = config.to_dict()
    plan_cmp["via_centers_m"] = our_centers
    mismatches: list[dict[str, Any]] = []
    for name in _V014_GEOMETRY_FIELDS:
        ours = plan_cmp.get(name)
        theirs = v014_config.get(name)
        if not _equivalent(ours, theirs):
            mismatches.append({"field": name, "plan": ours, "v014": theirs})
    stackup_match = (
        _equivalent(geometry_plan.get("stackup_mm"), _dig(data, "model", "stackup_mm"))
        if v014_config
        else None
    )
    via_array_match = (
        _equivalent(geometry_plan.get("via_array"), _dig(data, "model", "via_array"))
        if v014_config
        else None
    )

    op_pairs = {
        "balance_frequency_hz": (config.balance_frequency_hz, _dig(data, "results", 0, "frequency_hz")),
        "current_a": (config.current_a, v014_config.get("current_rms_a")),
        "mesh_max_length_m": (config.mesh_max_length_m, v014_config.get("mesh_max_length_m")),
        "mesh_max_elements": (config.mesh_max_elements, v014_config.get("mesh_max_elements")),
        "maximum_passes": (config.maximum_passes, v014_config.get("maximum_passes")),
        "minimum_passes": (config.minimum_passes, v014_config.get("minimum_passes")),
        "percent_error": (config.percent_error, v014_config.get("percent_error")),
        "cores": (config.cores, v014_config.get("cores")),
    }
    op_mismatches: list[dict[str, Any]] = []
    if v014_config:
        for name, (ours, theirs) in op_pairs.items():
            if not _equivalent(ours, theirs):
                op_mismatches.append({"field": name, "plan": ours, "v014": theirs})

    r_ac = _dig(data, "results", 0, "r_ac_equivalent_ohm")
    naive_total = _dig(data, "r_dc_naive_reference", "r_dc_naive_total_ohm")
    mesh_stats = _dig(data, "mesh_and_convergence", "statistics", "objects", "top_copper", default={})
    adaptive = _dig(data, "mesh_and_convergence", "adaptive_passes", default=[])
    return {
        "available": True,
        "relpath": entry.get("relpath"),
        "sha256": entry.get("sha256"),
        "size_bytes": entry.get("size_bytes"),
        "quoted_read_only": True,
        "status": data.get("status"),
        "run_id": data.get("run_id"),
        "source_tier": data.get("source_tier"),
        "verified_live": data.get("verified_live"),
        "is_solver_result": data.get("is_solver_result"),
        "has_live_loss_result": data.get("has_live_loss_result"),
        "hardware_release_status": data.get("hardware_release_status"),
        "frequency_hz": _dig(data, "results", 0, "frequency_hz"),
        "frequency_khz": (
            None if _dig(data, "results", 0, "frequency_hz") is None
            else float(f"{_dig(data, 'results', 0, 'frequency_hz') * 1e-3:.12g}")
        ),
        "r_ac_equivalent_ohm": r_ac,
        "r_ac_mohm": _mohm(r_ac),
        "raw_solid_loss_w": _dig(data, "results", 0, "raw_solid_loss_w"),
        "amplitude_convention": _dig(data, "results", 0, "amplitude_convention"),
        "loss_convention": _dig(data, "results", 0, "loss_convention"),
        "naive_r_dc_reference_ohm": naive_total,
        "naive_r_dc_reference_mohm": _mohm(naive_total),
        "r_ac_over_r_dc_naive": _dig(data, "results", 0, "r_ac_over_r_dc_naive"),
        "observed_terminal_face_ids": _dig(data, "model", "terminal_face_ids", default={}),
        "mesh": {
            "mesh_max_length_mm": (
                None
                if v014_config.get("mesh_max_length_m") is None
                else _to_mm(v014_config["mesh_max_length_m"])
            ),
            "mesh_max_elements": v014_config.get("mesh_max_elements"),
            "started_from_config_max_length_m": v014_config.get("mesh_max_length_m"),
            "total_mesh_elements": _dig(
                data, "mesh_and_convergence", "statistics", "total_mesh_elements"
            ),
            "top_copper_tets": mesh_stats.get("num_tets") if isinstance(mesh_stats, dict) else None,
            "top_copper_max_edge_length_mm_reported": (
                mesh_stats.get("max_edge_length") if isinstance(mesh_stats, dict) else None
            ),
            "adaptive_passes": adaptive,
            "mesh_convergence_study_performed": _dig(
                data, "mesh_and_convergence", "mesh_convergence_study_performed"
            ),
        },
        "setup_props_readback": _dig(data, "setup", "props_readback", default={}),
        "postchecks_not_performed": _dig(data, "postchecks_not_performed", default=[]),
        "geometry_match": {
            "matches": (not mismatches) if v014_config else None,
            "mismatches": mismatches,
            "compared_fields": list(_V014_GEOMETRY_FIELDS),
            "stackup_mm_matches_plan": stackup_match,
            "via_array_matches_plan": via_array_match,
        },
        "operating_point_match": {
            "matches": (not op_mismatches) if v014_config else None,
            "mismatches": op_mismatches,
        },
        "note": (
            "Quoted from V0.1.4 summary for traceability only; V0.1.4 remains UNVERIFIED_LIVE and "
            "is not upgraded by this plan."
        ),
    }


def _summarize_v015(entry: dict[str, Any]) -> dict[str, Any]:
    if not entry.get("available") or not isinstance(entry.get("data"), dict):
        return {
            "available": False,
            "relpath": entry.get("relpath", V015_EVIDENCE_RELPATH),
            "error": entry.get("error", "unavailable"),
            "quoted_values": None,
        }
    data = entry["data"]
    cases_summary: list[dict[str, Any]] = []
    for case in data.get("cases", []) or []:
        if not isinstance(case, dict):
            continue
        r_ac = _dig(case, "results", 0, "r_ac_equivalent_ohm")
        cases_summary.append(
            {
                "case_id": case.get("case_id"),
                "case_status": case.get("case_status"),
                "solved": case.get("solved"),
                "required": case.get("required"),
                "frequency_hz": case.get("frequency_hz"),
                "mesh_max_length_mm": case.get("mesh_max_length_mm"),
                "mesh_max_elements": case.get("mesh_max_elements"),
                "r_ac_equivalent_ohm": r_ac,
                "r_ac_mohm": _mohm(r_ac),
                "explicit_solver_error": case.get("explicit_solver_error"),
                "postchecks_passed": case.get("postchecks_passed"),
            }
        )
    repro = _dig(data, "reproducibility", default={}) or {}
    return {
        "available": True,
        "relpath": entry.get("relpath"),
        "sha256": entry.get("sha256"),
        "size_bytes": entry.get("size_bytes"),
        "quoted_read_only": True,
        "status": data.get("status"),
        "status_reason": data.get("status_reason"),
        "run_id": data.get("run_id"),
        "source_tier": data.get("source_tier"),
        "verified_live": data.get("verified_live"),
        "verified_live_benchmark": data.get("verified_live_benchmark"),
        "is_solver_result": data.get("is_solver_result"),
        "has_live_loss_result": data.get("has_live_loss_result"),
        "hardware_release_status": data.get("hardware_release_status"),
        "campaign": {
            key: _dig(data, "campaign", key)
            for key in (
                "executed_case_count",
                "solved_case_count",
                "failed_case_count",
                "skipped_case_count",
                "required_case_ids",
                "optional_case_ids",
            )
        },
        "cases": cases_summary,
        "solved_case_ids": [c["case_id"] for c in cases_summary if c.get("solved") is True],
        "failed_case_ids": [c["case_id"] for c in cases_summary if c.get("solved") is False],
        "reproducibility": {
            key: repro.get(key)
            for key in (
                "case_id",
                "performed",
                "passed",
                "tolerance_relative",
                "reference_r_ac_mohm",
                "repro_r_ac_mohm",
                "relative_difference",
                "same_geometry_signature",
                "same_mesh_settings",
            )
        },
        "frequency_trend": {
            "direction": _dig(data, "frequency_trend", "direction"),
            "passed": _dig(data, "frequency_trend", "passed"),
        },
        "mesh_convergence_passed": _dig(data, "mesh_convergence", "all_passed"),
        "criteria_all_passed": _dig(data, "criteria", "all_passed"),
        "failed_criteria": _dig(data, "criteria", "failed_criteria", default=[]),
        "failure_note": (
            "Failed cases ended with an explicit solver error; raw error text is not copied here "
            "(see the source artifact). No convergence claim follows from this plan."
        ),
        "note": (
            "Quoted from the V0.1.5 validation summary for traceability only; V0.1.5 remains FAILED "
            "and is not re-judged by this plan."
        ),
    }


# ---------------------------------------------------------------------------
# Geometry block (shared, copied from Via3DConfig.to_geometry_plan)
# ---------------------------------------------------------------------------
_GEOMETRY_API_TARGETS = {
    "box": "m3d.modeler.create_box",
    "cylinder": "m3d.modeler.create_cylinder",
    "subtract": "m3d.modeler.subtract",
    "unite": "m3d.modeler.unite",
}


def _geometry_block(
    config: ViaAnchorPlanConfig, geometry_plan: dict[str, Any]
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    objects = geometry_plan.get("objects", [])
    geometry_ops: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    for item in objects:
        op_name = item.get("op")
        counts[str(op_name)] = counts.get(str(op_name), 0) + 1
        if op_name == "region":
            continue
        entry = dict(item)
        entry["api_target"] = _GEOMETRY_API_TARGETS.get(str(op_name), f"modeler.{op_name}")
        entry["executed"] = False
        entry["source"] = "via3d_runner.Via3DConfig.to_geometry_plan().objects (copied; region handled per plan)"
        geometry_ops.append(entry)
    live_region = geometry_plan["boundary_plan"]["region"]["live_kwargs"]
    summary = {
        "source": (
            "Via3DConfig.to_geometry_plan() from via3d_runner.py (strict geometry validation reused; "
            "primitives copied verbatim, nothing executed)"
        ),
        "model_scope": geometry_plan["model_scope"],
        "units": geometry_plan["units"],
        "stackup_mm": geometry_plan["stackup_mm"],
        "via_array": geometry_plan["via_array"],
        "material": {
            "name": config.copper_material_name,
            "conductivity_s_per_m": config.copper_conductivity_s_per_m,
            "rho_ohm_m": config.rho_ohm_m,
            "relative_permeability": geometry_plan["material_plan"]["copper"]["relative_permeability"],
        },
        "region": {
            "name": REGION_NAME,
            "material": "vacuum",
            "live_pad_type": live_region["pad_type"],
            "live_pad_value_mm": list(live_region["pad_value"]),
            "live_note": geometry_plan["boundary_plan"]["region"]["live_note"],
        },
        "terminals": geometry_plan["excitation_plan"]["terminals"],
        "object_operation_counts": counts,
        "geometry_operation_count_excluding_region": len(geometry_ops),
        "united_copper_object": TOP_COPPER_NAME,
        "capture_pads_modeled": False,
        "antipads_modeled": False,
        "operation_mapping_note": (
            "box origin_mm/size_mm -> m3d.modeler.create_box(origin=..., sizes=..., name=..., material=...); "
            "cylinder base_center_mm/radius_mm/height_mm -> m3d.modeler.create_cylinder(orientation='Z', "
            "origin=..., radius=..., height=..., num_sides=0, name=..., material=...); subtract/unite "
            "arguments are listed verbatim in geometry_operations. Lengths are mm because "
            "modeler.model_units='mm'."
        ),
    }
    return summary, geometry_ops


# ---------------------------------------------------------------------------
# Plan section helpers
# ---------------------------------------------------------------------------
def _op(operations: list[dict[str, Any]], **payload: Any) -> dict[str, Any]:
    entry: dict[str, Any] = {"order": len(operations) + 1, "executed": False}
    entry.update(payload)
    operations.append(entry)
    return entry


def _construct_kwargs(config: ViaAnchorPlanConfig, design_name: str, solution_type: str) -> dict[str, Any]:
    return {
        "project": f"<workdir>/{config.project_name}.aedt",
        "design": design_name,
        "solution_type": solution_type,
        "version": config.aedt_version,
        "non_graphical": True,
        "new_desktop": True,
        "close_on_exit": True,
    }


def _plan_header(
    config: ViaAnchorPlanConfig,
    *,
    plan_id: str,
    plan_kind: str,
    design_name: str,
    setup_name: str,
    purpose: str,
    solution_type: str,
    solution_type_candidates: Sequence[str],
    solution_type_status: str,
) -> dict[str, Any]:
    return {
        "plan_id": plan_id,
        "plan_kind": plan_kind,
        "status": STATUS_PLAN,
        "executed": False,
        "solve_executed": False,
        "is_solver_result": False,
        "purpose": purpose,
        "solver_context": {
            "tool": "Ansys Maxwell 3D",
            "solution_type": solution_type,
            "solution_type_candidates": list(solution_type_candidates),
            "solution_type_status": solution_type_status,
            "project_name": config.project_name,
            "design_name": design_name,
            "setup_name": setup_name,
            "aedt_version": config.aedt_version,
            "non_graphical": True,
        },
        "workdir_placeholder": f"<TEMP>/<run>_tmp/{plan_id}",
    }


def _boundary_region_block(config: ViaAnchorPlanConfig, geometry_plan: dict[str, Any]) -> dict[str, Any]:
    live = geometry_plan["boundary_plan"]["region"]["live_kwargs"]
    return {
        "name": REGION_NAME,
        "material": "vacuum",
        "target": "m3d.modeler.create_region",
        "kwargs": {
            "pad_value": list(live["pad_value"]),
            "pad_type": live["pad_type"],
            "name": live["name"],
        },
        "live_pad_mm": list(live["pad_value"]),
        "api_baseline_status": "v014_live_runner_pattern",
        "note": (
            "Zero +/-X padding so both x-min current terminal faces border the Region; +/-Y and "
            "+/-Z use Absolute Offset; same region pattern as the successful V0.1.4 live run."
        ),
    }


def _mesh_block(config: ViaAnchorPlanConfig) -> dict[str, Any]:
    max_len_m = config.mesh_max_length_m
    max_len_mm = None if max_len_m is None else _to_mm(max_len_m)
    return {
        "target": "m3d.mesh.assign_length_mesh",
        "assignment": [TOP_COPPER_NAME],
        "inside_selection": True,
        "operation_name": MESH_OP_NAME,
        "mesh_max_length_m": max_len_m,
        "mesh_max_length_mm": max_len_mm,
        "mesh_max_elements": config.mesh_max_elements,
        "length_mesh_configured": max_len_m is not None or config.mesh_max_elements is not None,
        "matches_v014_coarse_settings": bool(
            max_len_m is not None
            and abs(max_len_m - 0.2e-3) <= 1e-12
            and config.mesh_max_elements == 150000
        ),
        "v014_observed_mesh_note": (
            "V0.1.4 requested Length_Copper maximum_length=0.2 mm (maximum_elements=150000); meshstats "
            "reported copper max edge 0.253156 mm, RMS 0.158448 mm, 31085 copper tets. The length "
            "control semantics vs observed edge length remain an open mesh check item."
        ),
        "note": "Plan input only; no mesh is created and no convergence is claimed.",
    }


def _excitation_block(
    config: ViaAnchorPlanConfig, terminals: Sequence[dict[str, Any]], *, current_meaning: str
) -> dict[str, Any]:
    calls = []
    for terminal in terminals:
        calls.append(
            {
                "target": "m3d.assign_current",
                "kwargs": {
                    "assignment": [
                        "<runtime-resolved planar face id nearest expected_face_center_mm>"
                    ],
                    "expected_face_center_mm": list(terminal["expected_face_center_mm"]),
                    "amplitude": config.current_a,
                    "phase": "0deg",
                    "solid": True,
                    "swap_direction": terminal["swap_direction"],
                    "name": terminal["name"],
                },
                "terminal": terminal["name"],
                "role": terminal["role"],
                "face_id_resolved": False,
            }
        )
    return {
        "type": "conduction_current_terminal_faces",
        "current_a": config.current_a,
        "current_meaning": current_meaning,
        "phase": "0deg",
        "solid": True,
        "terminals": [dict(terminal) for terminal in terminals],
        "face_resolution_rule": (
            "Resolve the planar face of the united copper body nearest expected_face_center_mm at "
            "runtime; face ids are never assumed. V0.1.4 observed face ids 10 (top inlet) and 38 "
            "(bottom outlet) are quoted reference only."
        ),
        "api_calls": calls,
        "swap_direction_note": (
            f"{TERMINAL_IN_NAME} uses swap_direction=False at the top x-min face; {TERMINAL_OUT_NAME} "
            "uses swap_direction=True at the bottom x-min face (V0.1.4 live pattern); verify current "
            "direction signs from extracted quantities."
        ),
    }


def _terminal_ops(
    operations: list[dict[str, Any]], config: ViaAnchorPlanConfig, terminals: Sequence[dict[str, Any]]
) -> None:
    for terminal in terminals:
        _op(
            operations,
            op="call",
            target="m3d.assign_current",
            terminal=terminal["name"],
            kwargs={
                "assignment": ["<runtime-resolved planar face id nearest expected_face_center_mm>"],
                "expected_face_center_mm": list(terminal["expected_face_center_mm"]),
                "amplitude": config.current_a,
                "phase": "0deg",
                "solid": True,
                "swap_direction": terminal["swap_direction"],
                "name": terminal["name"],
            },
            face_id_resolved=False,
            api_baseline_status="v014_live_runner_pattern",
        )


def _mesh_ops(operations: list[dict[str, Any]], config: ViaAnchorPlanConfig) -> None:
    if config.mesh_max_length_m is None and config.mesh_max_elements is None:
        return
    _op(
        operations,
        op="call",
        target="m3d.mesh.assign_length_mesh",
        kwargs={
            "assignment": [TOP_COPPER_NAME],
            "inside_selection": True,
            "maximum_length": (
                None
                if config.mesh_max_length_m is None
                else f"{_to_mm(config.mesh_max_length_m):.12g}mm"
            ),
            "maximum_elements": config.mesh_max_elements,
            "name": MESH_OP_NAME,
        },
        api_baseline_status="v014_live_runner_pattern",
    )


def _material_geometry_prefix_ops(
    operations: list[dict[str, Any]],
    config: ViaAnchorPlanConfig,
    *,
    construct_kwargs: dict[str, Any],
    construct_kwargs_candidates: list[dict[str, Any]] | None,
    construct_status: str,
    region_kwargs: dict[str, Any],
) -> None:
    construct_entry: dict[str, Any] = {
        "op": "construct",
        "target": "ansys.aedt.core.Maxwell3d",
        "kwargs": construct_kwargs,
        "api_baseline_status": construct_status,
    }
    if construct_kwargs_candidates is not None:
        construct_entry["kwargs_candidates"] = construct_kwargs_candidates
    _op(operations, **construct_entry)
    _op(
        operations,
        op="set_attribute",
        target="m3d.modeler.model_units",
        value="mm",
        api_baseline_status="v014_live_runner_pattern",
    )
    _op(
        operations,
        op="call",
        target="m3d.materials.add_material",
        kwargs={"name": config.copper_material_name},
        api_baseline_status="v014_live_runner_pattern",
    )
    _op(
        operations,
        op="set_attribute",
        target="material.conductivity",
        value=config.copper_conductivity_s_per_m,
        unit="S/m",
        api_baseline_status="v014_live_runner_pattern",
    )
    _op(
        operations,
        op="call",
        target="material.update",
        kwargs={},
        api_baseline_status="v014_live_runner_pattern",
    )
    _op(
        operations,
        op="reuse",
        target="geometry_operations",
        note=(
            "Replay geometry_operations (box/cylinder/subtract/unite entries, all executed=False) in "
            "listed order to build the united copper body top_copper; then create the Region below."
        ),
    )
    _op(
        operations,
        op="call",
        target="m3d.modeler.create_region",
        kwargs=dict(region_kwargs),
        api_baseline_status="v014_live_runner_pattern",
    )


def _save_release_ops(operations: list[dict[str, Any]], config: ViaAnchorPlanConfig) -> None:
    _op(
        operations,
        op="call",
        target="m3d.save_project",
        kwargs={"file_name": f"<workdir>/{config.project_name}.aedt", "overwrite": True},
        api_baseline_status="v014_live_runner_pattern",
    )
    _op(
        operations,
        op="call",
        target="m3d.release_desktop",
        kwargs={"close_projects": True, "close_desktop": True},
        always_in_finally=True,
        api_baseline_status="v014_live_runner_pattern",
    )


def _report_enumeration_call() -> dict[str, Any]:
    return {
        "target": "m3d.post.available_report_quantities",
        "kwargs": {"report_category": "<category candidate>", "display_type": "Data Table"},
        "executed": False,
        "note": "Enumerate categories/quantities at runtime; do not assume expression names.",
    }


def _report_extraction_call() -> dict[str, Any]:
    return {
        "target": "m3d.post.get_solution_data",
        "kwargs": {
            "expressions": "<enumerated expression>",
            "report_category": "<active category>",
        },
        "then": "get_expression_data(expression=..., formula='real', convert_to_SI=True)",
        "executed": False,
    }


# ---------------------------------------------------------------------------
# Plan 1: DC Conduction anchor
# ---------------------------------------------------------------------------
def _build_dc_plan(
    config: ViaAnchorPlanConfig,
    geometry_plan: dict[str, Any],
    geometry_summary: dict[str, Any],
    terminals: Sequence[dict[str, Any]],
) -> dict[str, Any]:
    plan = _plan_header(
        config,
        plan_id=DC_PLAN_ID,
        plan_kind="dc_conduction_anchor",
        design_name=config.dc_design_name,
        setup_name=config.dc_setup_name,
        purpose=(
            "Real 3D DC resistance anchor R_dc on the same 2via coupon geometry: the missing "
            "benchmark identified by the V0.1.5 analytical review."
        ),
        solution_type="DCConduction",
        solution_type_candidates=("DCConduction", "DC Conduction"),
        solution_type_status=(
            "candidate strings; enumerate valid Maxwell 3D solution types on the installed "
            "PyAEDT/AEDT at runtime before any live attempt"
        ),
    )
    region = _boundary_region_block(config, geometry_plan)
    setup_props = {
        "MaximumPasses": config.maximum_passes,
        "MinimumPasses": config.minimum_passes,
        "PercentError": config.percent_error,
    }
    setup_kwargs_candidates = [
        {"name": config.dc_setup_name, "setup_type": "DCConduction"},
        {"name": config.dc_setup_name, "setup_type": "DC Conduction"},
    ]
    operations: list[dict[str, Any]] = []
    _material_geometry_prefix_ops(
        operations,
        config,
        construct_kwargs=_construct_kwargs(config, config.dc_design_name, "DCConduction"),
        construct_kwargs_candidates=[
            _construct_kwargs(config, config.dc_design_name, "DCConduction"),
            _construct_kwargs(config, config.dc_design_name, "DC Conduction"),
        ],
        construct_status="candidate_requires_runtime_validation",
        region_kwargs=region["kwargs"],
    )
    _terminal_ops(operations, config, terminals)
    _mesh_ops(operations, config)
    _op(
        operations,
        op="call",
        target="m3d.create_setup",
        kwargs=setup_kwargs_candidates[0],
        kwargs_candidates=setup_kwargs_candidates,
        api_baseline_status="candidate_requires_runtime_validation",
    )
    _op(
        operations,
        op="set_attributes",
        target="setup.props",
        values=dict(setup_props),
        note="DC Conduction setup property names are candidates; confirm on runtime enumeration",
        api_baseline_status="candidate_requires_runtime_validation",
    )
    _op(
        operations,
        op="call",
        target="setup.update",
        kwargs={},
        api_baseline_status="candidate_requires_runtime_validation",
    )
    _op(
        operations,
        op="readback",
        target="setup.props + solver status",
        note=(
            "After setup.update, read back props and fail on mismatch; confirm the solver status "
            "flag for DC Conduction before accepting any value."
        ),
        api_baseline_status="candidate_requires_runtime_validation",
    )
    _save_release_ops(operations, config)

    plan["operating_point"] = {
        "mode": "DC",
        "frequency_hz": 0.0,
        "current_a": config.current_a,
        "current_meaning": "DC current in amperes (not a phasor; no peak/RMS ambiguity)",
        "loss_law": "P_dc = I_dc**2 * R_dc; R_dc = P_dc / I_dc**2 (NO peak-phasor factor 2)",
    }
    plan["geometry_reference"] = {
        "shared_operations": "geometry_operations",
        "geometry_operation_count_excluding_region": geometry_summary[
            "geometry_operation_count_excluding_region"
        ],
        "same_coupon_as_v014": "same geometry parameters as configured; see relation_to_existing_v014_v015",
    }
    plan["mesh"] = _mesh_block(config)
    plan["boundary"] = {
        "region": region,
        "eddy_effects": {
            "applicable": False,
            "enable_eddy_effects": None,
            "reason": "DC conduction: no induced eddy currents; eddy_effects_on is not part of this plan",
        },
        "other_boundaries": (
            "Only the two solid Current terminals on the x-min faces; remaining copper surfaces are "
            "natural insulating boundaries. Confirm DC Conduction terminal/insulation defaults at runtime."
        ),
    }
    plan["excitation"] = _excitation_block(
        config, terminals, current_meaning="DC current in amperes (not a phasor)"
    )
    plan["setup"] = {
        "create_setup_kwargs_candidates": setup_kwargs_candidates,
        "props_after_create_candidates": dict(setup_props),
        "props_status": "property names for DC Conduction setup are candidates; confirm at runtime",
        "then": ["setup.update()", "read back setup.props and fail on mismatch"],
        "frequency_string": None,
        "sweep": None,
        "cores": config.cores,
    }
    plan["report_quantity_candidates"] = [
        {
            "name": "ohmic_loss_total_w",
            "category_candidates": ["DC Conduction", "Electric", "DCConduction"],
            "expression_candidates": ["OhmicLoss", "Ohmic_Loss", "SolidLoss"],
            "unit": "W",
            "meaning": "Total ohmic loss in the united copper body for the DC current excitation.",
            "status": "candidate_category_and_expression_names_not_verified",
        },
        {
            "name": "terminal_voltage_drop_v",
            "category_candidates": ["DC Conduction", "Electric", "DCConduction"],
            "method_candidates": [
                "fields calculator line integral of E between the two terminal faces (DC: conservative field, path-independent)",
                "electrostatic potential difference between terminal faces if exposed as a report quantity",
            ],
            "unit": "V",
            "meaning": "DC potential drop between top inlet and bottom outlet along the current path.",
            "status": "candidate_method_not_verified",
        },
    ]
    plan["report_enumeration_call"] = _report_enumeration_call()
    plan["report_extraction_call"] = _report_extraction_call()
    plan["derived_quantities"] = [
        {
            "name": "R_dc_from_loss_ohm",
            "formula": "P_dc_w / current_a**2",
            "computed_by_this_plan": False,
            "preconditions": [
                "loss integrated over the whole united copper body",
                "DC current convention confirmed (no factor 2)",
                "convergence and KCL checks passed",
            ],
        },
        {
            "name": "R_dc_from_voltage_ohm",
            "formula": "abs(V_in - V_out) / current_a",
            "computed_by_this_plan": False,
            "preconditions": ["terminal voltage defined unambiguously in DC Conduction"],
        },
        {
            "name": "R_dc_loss_vs_voltage_relative_diff",
            "formula": "abs(R_dc_from_loss_ohm - R_dc_from_voltage_ohm) / R_dc_from_loss_ohm",
            "computed_by_this_plan": False,
        },
    ]
    plan["acceptance_criterion_ids"] = ["KCL-01", "DC-01", "CONV-01", "PROV-01"]
    plan["api_uncertainty_notes"] = [
        "Solution-type string ('DCConduction' vs 'DC Conduction') must be enumerated at runtime.",
        "Setup type and setup property names for DC Conduction are candidates.",
        "Report category/quantity names (OhmicLoss/Ohmic_Loss/SolidLoss) and voltage extraction method are candidates.",
        "No DC Conduction call in this module has been executed or checked against a live AEDT session.",
    ]
    plan["fallback_if_dc_api_unavailable"] = (
        "If the DC Conduction API cannot be confirmed, the 100 Hz low-frequency EddyCurrent anchor "
        "remains the quasi-DC fallback; record the missing DC Conduction solve as a gap instead of "
        "labelling R_ac(100 Hz) as a DC Conduction result."
    )
    plan["operations"] = operations
    return plan


# ---------------------------------------------------------------------------
# Plan 2: low-frequency EddyCurrent anchor
# ---------------------------------------------------------------------------
def _build_lowfreq_plan(
    config: ViaAnchorPlanConfig,
    geometry_plan: dict[str, Any],
    geometry_summary: dict[str, Any],
    terminals: Sequence[dict[str, Any]],
) -> dict[str, Any]:
    freqs = list(config.lowfreq_frequencies_hz)
    plan = _plan_header(
        config,
        plan_id=LOWFREQ_PLAN_ID,
        plan_kind="lowfreq_eddy_current_anchor",
        design_name=config.lowfreq_design_name,
        setup_name=config.lowfreq_setup_name,
        purpose=(
            "Low-frequency linear-band EddyCurrent anchor points (default 100 Hz and 1 kHz) where "
            "SolidLoss -> R_ac(f) should approach the same-geometry R_dc and confirm the amplitude convention."
        ),
        solution_type="EddyCurrent",
        solution_type_candidates=("EddyCurrent",),
        solution_type_status=(
            "same solution type as the successful V0.1.4 run (requested 'EddyCurrent', runtime 'AC Magnetic')"
        ),
    )
    region = _boundary_region_block(config, geometry_plan)
    setup_props = {
        "Frequency": _hz_to_aedt_string(freqs[0]),
        "MaximumPasses": config.maximum_passes,
        "MinimumPasses": config.minimum_passes,
        "PercentError": config.percent_error,
    }
    sweep_block: dict[str, Any] | None = None
    if len(freqs) > 1:
        sweep_block = {
            "target": "setup.add_eddy_current_sweep",
            "kwargs": {
                "sweep_type": "LinearStep",
                "start_frequency": freqs[0],
                "stop_frequency": freqs[-1],
                "step_size": config.lowfreq_step_hz,
                "units": "Hz",
                "clear": True,
                "save_all_fields": False,
            },
            "expected_points_hz": list(freqs),
            "api_baseline_status": (
                "pyaedt_1_9_runner_pattern_not_live_exercised_for_multi_point_sweep"
            ),
            "fallback": (
                "If add_eddy_current_sweep is rejected, create one single-frequency EddyCurrent setup "
                "per anchor frequency on the same geometry."
            ),
            "executed": False,
        }
    eddy_kwargs = {
        "assignment": [TOP_COPPER_NAME],
        "enable_eddy_effects": True,
        "enable_displacement_current": False,
    }
    operations: list[dict[str, Any]] = []
    _material_geometry_prefix_ops(
        operations,
        config,
        construct_kwargs=_construct_kwargs(config, config.lowfreq_design_name, "EddyCurrent"),
        construct_kwargs_candidates=None,
        construct_status="v014_live_runner_pattern",
        region_kwargs=region["kwargs"],
    )
    _op(
        operations,
        op="call",
        target="m3d.eddy_effects_on",
        kwargs=dict(eddy_kwargs),
        api_baseline_status="v014_live_runner_pattern",
    )
    _terminal_ops(operations, config, terminals)
    _mesh_ops(operations, config)
    _op(
        operations,
        op="call",
        target="m3d.create_setup",
        kwargs={"name": config.lowfreq_setup_name, "setup_type": "EddyCurrent"},
        api_baseline_status="v014_live_runner_pattern",
    )
    _op(
        operations,
        op="set_attributes",
        target="setup.props",
        values=dict(setup_props),
        api_baseline_status="v014_live_runner_pattern",
    )
    _op(
        operations,
        op="call",
        target="setup.update",
        kwargs={},
        api_baseline_status="v014_live_runner_pattern",
    )
    if sweep_block is not None:
        _op(
            operations,
            op="call",
            target="setup.add_eddy_current_sweep",
            kwargs=dict(sweep_block["kwargs"]),
            expected_points_hz=list(freqs),
            api_baseline_status=sweep_block["api_baseline_status"],
        )
    _op(
        operations,
        op="readback",
        target="setup.props + sweep + solver status",
        note=(
            "After setup.update and optional sweep creation, read back setup.props/sweep points and "
            "fail on mismatch; solver status must be confirmed before accepting losses."
        ),
        api_baseline_status="v014_live_runner_pattern",
    )
    _save_release_ops(operations, config)

    plan["operating_point"] = {
        "mode": "EddyCurrent",
        "frequencies_hz": freqs,
        "frequencies_khz": [freq * 1.0e-3 for freq in freqs],
        "lowfreq_step_hz": config.lowfreq_step_hz,
        "current_a": config.current_a,
        "current_meaning": (
            "numeric assign_current amplitude; V0.1.4 convention is peak phasor (to be confirmed "
            "by comparing this low-frequency anchor with the DC Conduction R_dc)"
        ),
        "loss_convention": "SolidLoss is time-average power; R_ac(f) = 2 * P_solid(f) / I_peak**2",
        "r_ac_formula": "R_ac(f) = 2 * P_solid(f) / I_peak**2",
        "r_dc_comparison_formula": "R_ac(f_low) / R_dc -> expected ~1 in the electrically thin band",
    }
    plan["geometry_reference"] = {
        "shared_operations": "geometry_operations",
        "geometry_operation_count_excluding_region": geometry_summary[
            "geometry_operation_count_excluding_region"
        ],
    }
    plan["mesh"] = _mesh_block(config)
    plan["boundary"] = {
        "region": region,
        "eddy_effects": {
            "applicable": True,
            "target": "m3d.eddy_effects_on",
            "kwargs": dict(eddy_kwargs),
            "api_baseline_status": "v014_live_runner_pattern",
            "note": "united copper conductor with eddy effects on and displacement current off",
        },
        "other_boundaries": "natural boundaries (no symmetry/PMC); terminals border the Region at x=0",
    }
    plan["excitation"] = _excitation_block(
        config,
        terminals,
        current_meaning="numeric assign_current amplitude; peak phasor per V0.1.4 convention (to be confirmed)",
    )
    plan["setup"] = {
        "create_setup_kwargs": {"name": config.lowfreq_setup_name, "setup_type": "EddyCurrent"},
        "props_after_create": dict(setup_props),
        "then": ["setup.update()", "read back setup.props and fail on mismatch"],
        "sweep": sweep_block,
        "fallback_single_frequency_setups": (
            None
            if len(freqs) < 2
            else [f"Setup_EC_{_hz_to_aedt_string(freq).replace('.', 'p')}" for freq in freqs]
        ),
        "frequency_points_hz": list(freqs),
        "cores": config.cores,
    }
    plan["lowfreq_band_checks"] = {
        "band_limits_hz": [LOWFREQ_MIN_HZ, LOWFREQ_BAND_LIMIT_HZ],
        "max_thickness_over_skin_depth_allowed": LOWFREQ_MAX_THICKNESS_OVER_SKIN_DEPTH,
        "skin_depth_rows": [row for row in config.skin_depth_checks() if row["role"] == "lowfreq_anchor"],
        "status": "L0 analytical check passed by config validation; not a solver result",
    }
    plan["report_quantity_candidates"] = [
        {
            "name": "solid_loss_total_w",
            "category_candidates": ["AC Magnetic", "EddyCurrent"],
            "expression_candidates": ["SolidLoss"],
            "unit": "W",
            "meaning": "time-average solid (ohmic + eddy) loss over the united copper body at each anchor frequency",
            "status": "expression observed in V0.1.4 live run; raw .sd SL(<W>) is authoritative",
        },
        {
            "name": "core_loss_sanity_w",
            "category_candidates": ["AC Magnetic", "EddyCurrent"],
            "expression_candidates": ["CoreLoss"],
            "unit": "W",
            "expected": "~0 for this copper-only non-magnetic coupon (V0.1.4 observed 0.0)",
        },
        {
            "name": "stranded_loss_sanity_w",
            "category_candidates": ["AC Magnetic", "EddyCurrent"],
            "expression_candidates": ["StrandedLoss", "StrandedLossAC", "StrandedLossR"],
            "unit": "W",
            "expected": "~0; excitation is solid, V0.1.4 observed 0.0 for all three",
        },
    ]
    plan["report_enumeration_call"] = _report_enumeration_call()
    plan["report_extraction_call"] = _report_extraction_call()
    plan["derived_quantities"] = [
        {
            "name": "R_ac_lowfreq_ohm",
            "formula": "2 * P_solid_w(f) / current_a**2",
            "per_frequency_hz": list(freqs),
            "computed_by_this_plan": False,
        },
        {
            "name": "R_ac_lowfreq_over_R_dc",
            "formula": "R_ac_lowfreq_ohm / R_dc_from_dc_conduction_ohm",
            "computed_by_this_plan": False,
        },
        {
            "name": "lowfreq_loss_ratio_vs_dc",
            "formula": "P_solid_w(f_low) / P_dc_w (expected ~0.5 under peak-phasor time-average convention)",
            "computed_by_this_plan": False,
        },
    ]
    plan["acceptance_criterion_ids"] = ["KCL-01", "LF-01", "PHYS-01", "PHYS-02", "CONV-01", "PROV-01"]
    plan["api_uncertainty_notes"] = [
        "EddyCurrent setup/Frequency/props/SolidLoss extraction follow the V0.1.4 live pattern.",
        "Multi-point add_eddy_current_sweep was NOT live-exercised by V0.1.4 (single frequency); fallback is separate single-frequency setups.",
        "Low-frequency solver conditioning and achievable convergence at 100 Hz / 1 kHz are unverified for this coupon.",
    ]
    plan["operations"] = operations
    return plan


# ---------------------------------------------------------------------------
# Plan 3: 100 kHz terminal / power balance postprocess
# ---------------------------------------------------------------------------
def _integration_surfaces(
    config: ViaAnchorPlanConfig, l0_references: dict[str, Any]
) -> dict[str, Any]:
    base = config.base_via3d_config
    centers = base.via_centers_resolved_m
    xs = sorted(cx for cx, _ in centers)
    x_first = xs[0]
    x_last = xs[-1]
    x_cut = 0.5 * x_first
    x_stub = 0.5 * ((x_last + base.via_outer_radius_m) + min(base.top_copper_length_m, base.bottom_copper_length_m))
    ladder = l0_references["ladder_1d_series_parallel"]
    shares = ladder.get("via_shares_by_index_opt") if ladder.get("applicable") else None
    via_sections = []
    for index, (cx, cy) in enumerate(centers):
        share = None if shares is None else shares.get(f"via_{index}")
        via_sections.append(
            {
                "via_index": index,
                "plane": "z",
                "z_mm": _to_mm(base.via_barrel_length_m / 2.0),
                "center_xy_mm": [_to_mm(cx), _to_mm(cy)],
                "annulus_inner_radius_mm": _to_mm(base.via_inner_radius_m),
                "annulus_outer_radius_mm": _to_mm(base.via_outer_radius_m),
                "normal": [0, 0, 1],
                "expected_sign": "negative for +z normal (current flows top to bottom)",
                "expected_abs_current_a_1d_ladder_reference": (
                    None if share is None else share * config.current_a
                ),
                "reference_only": True,
            }
        )
    return {
        "sign_convention_note": (
            "Signs assume the V0.1.4 terminal polarity: current enters the top x-min face (+x inside "
            "top strip), flows down the vias and returns along the bottom strip to the bottom x-min "
            "face. Verify all signs from extracted quantities; compare magnitudes for KCL gates."
        ),
        "surfaces": [
            {
                "surface_id": "terminal_top_xmin",
                "object": TOP_COPPER_NAME,
                "plane": "x",
                "x_mm": 0.0,
                "normal": [-1, 0, 0],
                "expected_outward_normal_current_a": -config.current_a,
                "role": "top current inlet face (I_in)",
            },
            {
                "surface_id": "terminal_bottom_xmin",
                "object": TOP_COPPER_NAME,
                "plane": "x",
                "x_mm": 0.0,
                "normal": [-1, 0, 0],
                "expected_outward_normal_current_a": config.current_a,
                "role": "bottom current outlet face (I_out)",
            },
            {
                "surface_id": "cut_top_before_via",
                "object": TOP_COPPER_NAME,
                "plane": "x",
                "x_mm": _to_mm(x_cut),
                "normal": [1, 0, 0],
                "expected_outward_normal_current_a": config.current_a,
                "role": "top strip cross-section between terminal and first via",
            },
            {
                "surface_id": "cut_bottom_before_via",
                "object": TOP_COPPER_NAME,
                "plane": "x",
                "x_mm": _to_mm(x_cut),
                "normal": [1, 0, 0],
                "expected_outward_normal_current_a": -config.current_a,
                "role": "bottom strip cross-section between terminal and first via",
            },
            {
                "surface_id": "cut_dead_end_stub",
                "object": TOP_COPPER_NAME,
                "plane": "x",
                "x_mm": _to_mm(x_stub),
                "normal": [1, 0, 0],
                "expected_outward_normal_current_a": 0.0,
                "role": "dead-end stub cross-section beyond the last via; net current must vanish",
            },
        ],
        "via_midplane_sections": via_sections,
        "derivation_note": (
            "x_cut = 0.5*min(via_x); x_stub = 0.5*((max(via_x)+r_out)+min(strip_lengths)); via mid-plane "
            "z = barrel_length/2. All positions are derived from the configured geometry and are mm."
        ),
    }


def _build_balance_plan(
    config: ViaAnchorPlanConfig,
    geometry_plan: dict[str, Any],
    geometry_summary: dict[str, Any],
    terminals: Sequence[dict[str, Any]],
    l0_references: dict[str, Any],
) -> dict[str, Any]:
    freq = config.balance_frequency_hz
    plan = _plan_header(
        config,
        plan_id=BALANCE_PLAN_ID,
        plan_kind="balance_100k_postprocess",
        design_name=config.balance_design_name,
        setup_name=config.balance_setup_name,
        purpose=(
            "100 kHz terminal current-surface / via-share / voltage-drop / power-integration / "
            "energy-error postprocessing plan on the V0.1.4-equivalent coupon, closing the missing "
            "power-balance postcheck."
        ),
        solution_type="EddyCurrent",
        solution_type_candidates=("EddyCurrent",),
        solution_type_status=(
            "same solution type as the successful V0.1.4 run (requested 'EddyCurrent', runtime 'AC Magnetic')"
        ),
    )
    region = _boundary_region_block(config, geometry_plan)
    setup_props = {
        "Frequency": _hz_to_aedt_string(freq),
        "MaximumPasses": config.maximum_passes,
        "MinimumPasses": config.minimum_passes,
        "PercentError": config.percent_error,
    }
    eddy_kwargs = {
        "assignment": [TOP_COPPER_NAME],
        "enable_eddy_effects": True,
        "enable_displacement_current": False,
    }
    operations: list[dict[str, Any]] = []
    _material_geometry_prefix_ops(
        operations,
        config,
        construct_kwargs=_construct_kwargs(config, config.balance_design_name, "EddyCurrent"),
        construct_kwargs_candidates=None,
        construct_status="v014_live_runner_pattern",
        region_kwargs=region["kwargs"],
    )
    _op(
        operations,
        op="call",
        target="m3d.eddy_effects_on",
        kwargs=dict(eddy_kwargs),
        api_baseline_status="v014_live_runner_pattern",
    )
    _terminal_ops(operations, config, terminals)
    _mesh_ops(operations, config)
    _op(
        operations,
        op="call",
        target="m3d.create_setup",
        kwargs={"name": config.balance_setup_name, "setup_type": "EddyCurrent"},
        api_baseline_status="v014_live_runner_pattern",
    )
    _op(
        operations,
        op="set_attributes",
        target="setup.props",
        values=dict(setup_props),
        api_baseline_status="v014_live_runner_pattern",
    )
    _op(
        operations,
        op="call",
        target="setup.update",
        kwargs={},
        api_baseline_status="v014_live_runner_pattern",
    )
    _op(
        operations,
        op="readback",
        target="setup.props + solver status",
        note=(
            "After setup.update, read back setup.props and fail on mismatch; confirm solver status "
            "before any postprocessing value is accepted."
        ),
        api_baseline_status="v014_live_runner_pattern",
    )
    _save_release_ops(operations, config)

    surfaces = _integration_surfaces(config, l0_references)
    steps = [
        {
            "step_id": "P0_enumerate_report_quantities",
            "executed": False,
            "target": "m3d.post.available_report_quantities",
            "kwargs": {"report_category": "<AC Magnetic|EddyCurrent>", "display_type": "Data Table"},
            "expected_quantities_observed_v014": [
                "CoreLoss",
                "SolidLoss",
                "StrandedLoss",
                "StrandedLossAC",
                "StrandedLossR",
            ],
            "note": "Enumerate categories/quantities at runtime; do not assume report names.",
        },
        {
            "step_id": "P1_extract_total_solid_loss",
            "executed": False,
            "target": "m3d.post.get_solution_data",
            "kwargs": {"expressions": "<enumerated SolidLoss>", "report_category": "<active category>"},
            "then": "get_expression_data(expression=..., formula='real', convert_to_SI=True); cross-check raw .sd SL(<W>) (authoritative)",
            "quantity": "SolidLoss",
            "unit": "W",
            "convention": "time-average power; R_from_P = 2*P_solid/I_peak**2",
            "note": "V0.1.4: PyAEDT value 0.001208164069 W matched raw .sd SL(W) with ratio 1.0.",
        },
        {
            "step_id": "P2_current_surface_integral_kcl",
            "executed": False,
            "method": "surface integral of normal current density J over terminal faces and internal cut planes",
            "integration_surfaces": surfaces["surfaces"],
            "sign_convention_note": surfaces["sign_convention_note"],
            "outputs": [
                "I_terminal_top_outward_a",
                "I_terminal_bottom_outward_a",
                "I_cut_top_a",
                "I_cut_bottom_a",
                "I_cut_stub_net_a",
                "kcl_relative_imbalance",
            ],
            "expression_status": (
                "fields-calculator / report expression syntax is a candidate; confirm exact J normal "
                "surface-integral syntax at runtime"
            ),
        },
        {
            "step_id": "P3_via_current_split",
            "executed": False,
            "method": "surface integral of normal J over each annular barrel cross-section at mid-height",
            "via_midplane_sections": surfaces["via_midplane_sections"],
            "outputs": ["I_via_0_a", "I_via_1_a", "via_share_sum_a"],
            "reference_note": (
                "1-D ladder reference shares are plausibility references only (not an acceptance gate); "
                "3-D crowding can change the split."
            ),
        },
        {
            "step_id": "P4_voltage_drop",
            "executed": False,
            "method_candidates": [
                "fields calculator line integral of E along an explicitly recorded conductor path between inlet and outlet terminal faces",
                "alternative potential/terminal-voltage extraction exposed by the solver, confirmed at runtime",
            ],
            "outputs": ["V_drop_complex_v", "R_from_V_ohm = Re(V_drop / I_peak)", "X_from_V_ohm = Im(V_drop / I_peak)"],
            "caveat": (
                "In EddyCurrent the line integral of E is path-dependent because of induced EMF; the "
                "path waypoints/object must be recorded and lie inside the copper. If a reliable path "
                "cannot be extracted, record the gap honestly and rely on the DC voltage check plus "
                "loss/KCL criteria; do not fabricate a terminal voltage."
            ),
        },
        {
            "step_id": "P5_terminal_and_poynting_power_balance",
            "executed": False,
            "method": "terminal complex power S = 0.5 * V_drop * conj(I_peak) (peak phasor); compare Re(S) with total SolidLoss",
            "optional_independent_check": (
                "closed-surface integral of time-average Poynting flux (E x H).n over a vacuum box "
                "enclosing the copper body; compare with P_solid (candidate, requires fields calculator)"
            ),
            "outputs": [
                "P_terminal_w",
                "S_terminal_va",
                "P_solid_w",
                "power_relative_difference = abs(P_terminal_w - P_solid_w) / P_solid_w",
                "power_phase_deg",
            ],
            "note": "If both terminal and Poynting routes are available, report both; neither is assumed.",
        },
        {
            "step_id": "P6_loss_decomposition_optional",
            "executed": False,
            "method": "volume integral of loss density over geometric sub-regions: top strip, bottom strip, via barrel annuli, dead-end stub",
            "outputs": ["P_top_strip_w", "P_bottom_strip_w", "P_via_barrels_w", "P_dead_end_stub_w"],
            "status": "optional diagnostic candidate; exact expression names and sub-region selection must be confirmed at runtime",
        },
        {
            "step_id": "P7_energy_error_and_convergence",
            "executed": False,
            "method": "export convergence profile after solve; verify final pass Energy Error (%) and Delta Energy (%) against PercentError; record adaptive passes",
            "target": "m3d.export_convergence",
            "api_baseline_status": "v014_live_runner_pattern (v014 captured convergence.prop: 2 passes, Energy Error 0.029817%, Delta Energy 0.10037%)",
            "criterion_ids": ["CONV-01"],
        },
    ]

    plan["operating_point"] = {
        "mode": "EddyCurrent",
        "frequency_hz": freq,
        "frequency_khz": config.balance_frequency_khz,
        "current_a": config.current_a,
        "current_meaning": (
            "numeric assign_current amplitude; V0.1.4 treated it as peak phasor and computed "
            "R_ac = 2*P_solid/I_peak**2 (to be confirmed by the DC/low-frequency anchor)"
        ),
        "loss_convention": "SolidLoss is time-average power under the peak-phasor convention",
        "r_ac_formula": "R_ac(100 kHz) = 2 * P_solid / I_peak**2",
    }
    plan["geometry_reference"] = {
        "shared_operations": "geometry_operations",
        "geometry_operation_count_excluding_region": geometry_summary[
            "geometry_operation_count_excluding_region"
        ],
    }
    plan["mesh"] = _mesh_block(config)
    plan["boundary"] = {
        "region": region,
        "eddy_effects": {
            "applicable": True,
            "target": "m3d.eddy_effects_on",
            "kwargs": dict(eddy_kwargs),
            "api_baseline_status": "v014_live_runner_pattern",
            "note": "united copper conductor with eddy effects on and displacement current off",
        },
        "other_boundaries": "natural boundaries (no symmetry/PMC); terminals border the Region at x=0",
    }
    plan["excitation"] = _excitation_block(
        config,
        terminals,
        current_meaning="numeric assign_current amplitude; peak phasor per V0.1.4 convention (to be confirmed)",
    )
    plan["setup"] = {
        "create_setup_kwargs": {"name": config.balance_setup_name, "setup_type": "EddyCurrent"},
        "props_after_create": dict(setup_props),
        "then": ["setup.update()", "read back setup.props and fail on mismatch"],
        "sweep": None,
        "frequency_points_hz": [freq],
        "cores": config.cores,
        "reproducibility_note": (
            "Single 100 kHz point; with the default coarse mesh (0.2 mm / 150000 elements) this is "
            "the same setup as V0.1.4 / V0.1.5 100k_coarse_repro, which reproduced V0.1.4 R_ac "
            "exactly (relative difference 0.0). It is a new run because V0.1.4 raw field data were "
            "deleted after cleanup; required for any new field-integral postprocessing."
        ),
    }
    plan["postprocess_prerequisites"] = [
        "A real solved 100 kHz solution with solver status confirmed and field data retained long enough for extraction.",
        "V0.1.4 raw .aedt/.aedtresults/field files were deleted after SHA-256 manifests; compact JSON alone cannot supply field integrals, so a new 100 kHz solve (or explicitly authorized regeneration) is required.",
        "Report category/quantity names and fields-calculator syntax enumerated at runtime on installed PyAEDT/AEDT.",
        "Amplitude/loss convention documented before computing R from P or V.",
    ]
    plan["postprocess_steps"] = steps
    plan["integration_surfaces"] = surfaces
    plan["report_quantity_candidates"] = [
        {
            "name": "solid_loss_total_w",
            "category_candidates": ["AC Magnetic", "EddyCurrent"],
            "expression_candidates": ["SolidLoss"],
            "unit": "W",
            "meaning": "time-average solid (ohmic + eddy) loss over the united copper body",
            "status": "expression observed in V0.1.4 live run; raw .sd SL(<W>) is authoritative",
        },
        {
            "name": "sanity_zero_loss_quantities_w",
            "category_candidates": ["AC Magnetic", "EddyCurrent"],
            "expression_candidates": ["CoreLoss", "StrandedLoss", "StrandedLossAC", "StrandedLossR"],
            "unit": "W",
            "expected": "~0 for copper-only solid-excitation coupon (V0.1.4 observed 0.0)",
        },
        {
            "name": "terminal_current_surface_integrals_a",
            "method": "surface integral of normal J over surfaces listed in integration_surfaces",
            "unit": "A",
            "status": "candidate_fields_calculator_method_not_verified",
        },
        {
            "name": "voltage_drop_complex_v",
            "method": "fields calculator line integral of E along a recorded conductor path (AC path-dependent; record path) or alternative solver voltage extraction",
            "unit": "V (complex phasor)",
            "status": "candidate_method_not_verified",
        },
        {
            "name": "poynting_flux_power_w",
            "method": "closed-surface integral of time-average Poynting flux over a vacuum box enclosing the copper (optional independent check)",
            "unit": "W",
            "status": "candidate_method_not_verified",
        },
        {
            "name": "loss_decomposition_w",
            "method": "volume integral of loss density over top strip, bottom strip, via barrel annuli and dead-end stub",
            "unit": "W",
            "status": "optional_candidate_method_not_verified",
        },
    ]
    plan["report_enumeration_call"] = _report_enumeration_call()
    plan["report_extraction_call"] = _report_extraction_call()
    plan["derived_quantities"] = [
        {
            "name": "R_ac_from_loss_ohm",
            "formula": "2 * P_solid_w / current_a**2",
            "computed_by_this_plan": False,
        },
        {
            "name": "R_from_V_ohm",
            "formula": "Re(V_drop / (current_a * exp(j*0))) = Re(V_drop)/current_a under the peak-phasor convention",
            "computed_by_this_plan": False,
        },
        {
            "name": "terminal_power_relative_difference",
            "formula": "abs(P_terminal_w - P_solid_w) / P_solid_w",
            "computed_by_this_plan": False,
        },
        {
            "name": "kcl_relative_imbalance",
            "formula": "abs(I_top_outward + I_bottom_outward) / current_a",
            "computed_by_this_plan": False,
        },
    ]
    plan["acceptance_criterion_ids"] = [
        "KCL-01",
        "KCL-02",
        "KCL-03",
        "PWR-01",
        "PWR-02",
        "PHYS-01",
        "CONV-01",
        "MESH-01",
        "PROV-01",
    ]
    plan["api_uncertainty_notes"] = [
        "SolidLoss extraction and convergence export follow the V0.1.4 live pattern.",
        "Current-surface integrals, via mid-plane integrals, E line integral, Poynting flux and loss decomposition are fields-calculator candidates; exact report/expression/API syntax is NOT verified.",
        "AC voltage drop along a path is path-dependent because of induced EMF; record the path or record the gap.",
    ]
    plan["operations"] = operations
    return plan


# ---------------------------------------------------------------------------
# Proposed acceptance gates (static plan content, never evaluated)
# ---------------------------------------------------------------------------
def _acceptance_block() -> dict[str, Any]:
    t = dict(PROPOSED_ACCEPTANCE_THRESHOLDS)
    criteria = [
        {
            "id": "KCL-01",
            "applies_to": ["dc_conduction_anchor", "lowfreq_eddy_current_anchor", "balance_100k_postprocess"],
            "rule": "Terminal current balance: abs(I_top_outward + I_bottom_outward) / I_ref <= kcl_relative_imbalance_max and each terminal current magnitude within 1% of I_ref.",
            "thresholds": {"kcl_relative_imbalance_max": t["kcl_relative_imbalance_max"]},
            "status": "not_evaluated_plan_only",
        },
        {
            "id": "KCL-02",
            "applies_to": ["balance_100k_postprocess"],
            "rule": "Internal cut planes before the first via carry full current in both strips with opposite signs (each within 1%); dead-end stub cut net current <= stub_cut_net_current_abs_max_a.",
            "thresholds": {
                "internal_cut_relative_tolerance": 0.01,
                "stub_cut_net_current_abs_max_a": t["stub_cut_net_current_abs_max_a"],
            },
            "status": "not_evaluated_plan_only",
        },
        {
            "id": "KCL-03",
            "applies_to": ["balance_100k_postprocess"],
            "rule": "Via mid-plane current shares are both positive and sum to I_ref within via_split_sum_relative_imbalance_max; the 1-D ladder shares are reported as reference only, not a gate.",
            "thresholds": {"via_split_sum_relative_imbalance_max": t["via_split_sum_relative_imbalance_max"]},
            "status": "not_evaluated_plan_only",
        },
        {
            "id": "PWR-01",
            "applies_to": ["balance_100k_postprocess"],
            "rule": "Terminal active power vs total SolidLoss: abs(P_terminal - P_solid) / P_solid <= terminal_power_vs_solid_loss_relative_diff_max (target <= terminal_power_target_relative_diff). If an independent Poynting-flux power is extracted, apply the same gate.",
            "thresholds": {
                "terminal_power_vs_solid_loss_relative_diff_max": t["terminal_power_vs_solid_loss_relative_diff_max"],
                "terminal_power_target_relative_diff": t["terminal_power_target_relative_diff"],
            },
            "status": "not_evaluated_plan_only",
        },
        {
            "id": "PWR-02",
            "applies_to": ["balance_100k_postprocess"],
            "rule": "R from voltage drop vs R from loss agree: abs(Re(V_drop/I) - 2*P_solid/I**2) / (2*P_solid/I**2) <= r_from_voltage_vs_r_from_loss_relative_diff_max; reactance X is recorded, not gated here.",
            "thresholds": {
                "r_from_voltage_vs_r_from_loss_relative_diff_max": t["r_from_voltage_vs_r_from_loss_relative_diff_max"]
            },
            "status": "not_evaluated_plan_only",
        },
        {
            "id": "DC-01",
            "applies_to": ["dc_conduction_anchor"],
            "rule": "DC R_dc from P_dc/I_dc**2 and from abs(V_in - V_out)/I_dc are finite, positive and agree within dc_r_loss_vs_r_voltage_relative_diff_max (DC current, no factor 2); KCL-01 must also hold.",
            "thresholds": {
                "dc_r_loss_vs_r_voltage_relative_diff_max": t["dc_r_loss_vs_r_voltage_relative_diff_max"]
            },
            "status": "not_evaluated_plan_only",
        },
        {
            "id": "LF-01",
            "applies_to": ["lowfreq_eddy_current_anchor"],
            "rule": "For every low-frequency anchor point: abs(R_ac(f_low) - R_dc) / R_dc <= dc_vs_lowfreq_r_relative_diff_max and variation across low-frequency points <= lowfreq_r_variation_relative_max, with R_ac(f) = 2*P_solid/I_peak**2.",
            "thresholds": {
                "dc_vs_lowfreq_r_relative_diff_max": t["dc_vs_lowfreq_r_relative_diff_max"],
                "lowfreq_r_variation_relative_max": t["lowfreq_r_variation_relative_max"],
            },
            "status": "not_evaluated_plan_only",
        },
        {
            "id": "PHYS-01",
            "applies_to": ["dc_conduction_anchor", "lowfreq_eddy_current_anchor", "balance_100k_postprocess"],
            "rule": "Linear passive consistency, no relaxation: R_ac(100 kHz) >= R_dc for the same geometry; R_ac(f) must not decrease from the low-frequency band to 100 kHz (a decrease > 0.5% is flagged as an anomaly). A violation of R_ac(100 kHz) >= R_dc must be investigated as a convention/geometry/mesh failure, not tuned away.",
            "thresholds": {"monotonic_flag_decrease_relative": 0.005},
            "status": "not_evaluated_plan_only",
        },
        {
            "id": "PHYS-02",
            "applies_to": ["dc_conduction_anchor", "lowfreq_eddy_current_anchor"],
            "rule": "Peak-phasor convention consistency: at the same numeric current, low-frequency time-average P_solid should equal 0.5 * P_dc within relative tolerance (0.5 target); treating the EddyCurrent amplitude as RMS would give R = P/I**2 ~ 0.5*R_dc and violate PHYS-01.",
            "thresholds": {
                "lowfreq_peak_phasor_loss_ratio_target": t["lowfreq_peak_phasor_loss_ratio_target"],
                "lowfreq_peak_phasor_loss_ratio_relative_diff_max": t["lowfreq_peak_phasor_loss_ratio_relative_diff_max"],
            },
            "status": "not_evaluated_plan_only",
        },
        {
            "id": "CONV-01",
            "applies_to": ["dc_conduction_anchor", "lowfreq_eddy_current_anchor", "balance_100k_postprocess"],
            "rule": "Final adaptive pass Energy Error (%) <= energy_error_pct_max and Delta Energy (%) <= delta_energy_pct_max; adaptive pass count and convergence log archived.",
            "thresholds": {
                "energy_error_pct_max": t["energy_error_pct_max"],
                "delta_energy_pct_max": t["delta_energy_pct_max"],
            },
            "status": "not_evaluated_plan_only",
        },
        {
            "id": "MESH-01",
            "applies_to": ["dc_conduction_anchor", "lowfreq_eddy_current_anchor", "balance_100k_postprocess"],
            "rule": "At least two (target three) copper mesh refinement levels: abs(R_fine - R_coarse) / R_coarse <= mesh_convergence_rel_change_max at the anchor frequencies, and SolidLoss trend is reported. V0.1.4/V0.1.5 did not achieve this.",
            "thresholds": {"mesh_convergence_rel_change_max": t["mesh_convergence_rel_change_max"]},
            "status": "not_evaluated_plan_only",
        },
        {
            "id": "PROV-01",
            "applies_to": ["dc_conduction_anchor", "lowfreq_eddy_current_anchor", "balance_100k_postprocess"],
            "rule": "Before any status upgrade: record solver version, geometry/material/operating-point identity, settings snapshot, raw outputs with SHA-256 + timestamps, convergence/status logs and cleanup manifest; independent review required.",
            "thresholds": {},
            "status": "not_evaluated_plan_only",
        },
    ]
    return {
        "status": "PROPOSED_PLAN_CRITERIA_NOT_YET_EVALUATED",
        "evaluated": False,
        "evaluated_by_this_plan": False,
        "thresholds": t,
        "criteria": criteria,
        "overall_gate": [
            "All mandatory criteria (KCL-*, PWR-*, DC-01, LF-01, PHYS-*, CONV-01, MESH-01, PROV-01) must pass on real solved data.",
            "V0.1.4 status UNVERIFIED_LIVE and V0.1.5 status FAILED remain unchanged until a future live campaign and independent validator say otherwise.",
            "Even a full pass would remain L3 research evidence; hardware stays NOT_RELEASED.",
        ],
        "note": (
            "These thresholds are proposed plan gates derived from docs/research/via_3d_result_review_v015.md "
            "recommendations (KCL <= 0.5-1%, power relative difference <= 1-2%, mesh change <= 2-3%). "
            "They have NOT been applied to any solve and are not validation results."
        ),
    }


def _mesh_refinement_plan() -> dict[str, Any]:
    return {
        "status": "proposed_candidates_not_executed",
        "executed": False,
        "baseline_v014_coarse": {
            "mesh_max_length_m": 0.2e-3,
            "mesh_max_length_mm": 0.2,
            "mesh_max_elements": 150000,
            "cores": 4,
            "source": V014_EVIDENCE_RELPATH,
            "notes": (
                "V0.1.4 coarse run: 2 adaptive passes, 179101 tets total, 31085 tets in top_copper, "
                "copper max edge 0.253156 mm and RMS 0.158448 mm vs requested maximum_length 0.2 mm."
            ),
        },
        "levels": [
            {
                "level_id": "coarse",
                "mesh_max_length_m": 0.2e-3,
                "mesh_max_length_mm": 0.2,
                "mesh_max_elements": 150000,
                "status": "reference_baseline_matching_v014",
            },
            {
                "level_id": "fine",
                "mesh_max_length_m": 0.15e-3,
                "mesh_max_length_mm": 0.15,
                "mesh_max_elements": 300000,
                "status": "candidate_not_run",
                "risk_note": (
                    "V0.1.5 fine cases failed in the solver stage (solver error / memory); resource risk "
                    "must be assessed before any live attempt."
                ),
            },
            {
                "level_id": "finer",
                "mesh_max_length_m": 0.1e-3,
                "mesh_max_length_mm": 0.1,
                "mesh_max_elements": 600000,
                "status": "candidate_not_run",
                "risk_note": "higher element count; only if coarse/fine pass and budget allows.",
            },
        ],
        "local_refinement_candidate": (
            "Add local length mesh around via barrel walls, via entrances and the via-to-strip junction; "
            "the exact PyAEDT local-mesh call and face/object selection must be verified at runtime."
        ),
        "open_issue": (
            "Length_Copper maximum_length=0.2 mm did not bound observed copper max edge (0.253156 mm); "
            "verify mesh-control semantics and SolidLoss/R convergence, not only adaptive energy error."
        ),
        "proposed_gate": {
            "mesh_convergence_rel_change_max": PROPOSED_ACCEPTANCE_THRESHOLDS["mesh_convergence_rel_change_max"],
            "note": "proposed from the V0.1.5 review suggestion (<=2-3%); not yet evaluated",
        },
        "recommended_sequence": [
            "coarse baseline with all anchor points (DC, low-frequency points, 100 kHz balance)",
            "fine level at least for DC, 1 kHz and 100 kHz if budget and memory allow",
            "finer or local via refinement only after coarse/fine results and budget review",
        ],
        "note": "No mesh refinement is executed or claimed by this plan.",
    }


def _top_level_report_candidates() -> dict[str, Any]:
    return {
        "enumeration_call": _report_enumeration_call(),
        "extraction_call": _report_extraction_call(),
        "ac_eddy_current": [
            {
                "name": "solid_loss_total_w",
                "expression_candidates": ["SolidLoss"],
                "category_candidates": ["AC Magnetic", "EddyCurrent"],
                "unit": "W",
                "meaning": "time-average solid (ohmic + eddy) loss over the united copper body",
                "status": "expression observed in V0.1.4 live run; raw .sd SL(<W>) authoritative",
            },
            {
                "name": "zero_loss_sanity_w",
                "expression_candidates": ["CoreLoss", "StrandedLoss", "StrandedLossAC", "StrandedLossR"],
                "category_candidates": ["AC Magnetic", "EddyCurrent"],
                "unit": "W",
                "expected": "~0 for copper-only solid-excitation coupon (V0.1.4 observed 0.0)",
            },
        ],
        "dc_conduction": [
            {
                "name": "ohmic_loss_total_w",
                "expression_candidates": ["OhmicLoss", "Ohmic_Loss", "SolidLoss"],
                "category_candidates": ["DC Conduction", "Electric", "DCConduction"],
                "unit": "W",
                "status": "candidate_names_not_verified",
            },
            {
                "name": "terminal_voltage_drop_v",
                "method_candidates": [
                    "fields calculator line integral of E between terminal faces (DC: conservative field)",
                    "electrostatic potential difference between terminal faces",
                ],
                "unit": "V",
                "status": "candidate_method_not_verified",
            },
        ],
        "field_calculator_candidates_100k": [
            {
                "name": "terminal_and_cutplane_currents_a",
                "method": "surface integral of normal J over terminal faces and internal cut planes",
                "unit": "A",
                "status": "candidate_method_not_verified",
            },
            {
                "name": "via_current_split_a",
                "method": "surface integral of normal J over annular barrel cross-section at barrel mid-height",
                "unit": "A",
                "status": "candidate_method_not_verified",
            },
            {
                "name": "voltage_drop_100k_v",
                "method": "line integral of E along an explicitly recorded conductor path between terminal faces (AC path-dependent) or alternative solver voltage extraction",
                "unit": "V (complex phasor)",
                "status": "candidate_method_not_verified",
            },
            {
                "name": "poynting_flux_power_w",
                "method": "closed-surface integral of time-average Poynting flux over a vacuum box enclosing the copper body (optional independent check)",
                "unit": "W",
                "status": "candidate_method_not_verified",
            },
            {
                "name": "loss_decomposition_w",
                "method": "volume integral of loss density over top strip, bottom strip, via barrel annuli and dead-end stub",
                "unit": "W",
                "status": "optional_candidate_method_not_verified",
            },
        ],
        "do_not_assume": [
            "exact DC Conduction solution-type / setup / report-category strings on AEDT 2026 R1",
            "exact fields-calculator expression syntax or PyAEDT post API for surface/line/volume integrals",
            "that a line integral of E between terminals is path-independent in EddyCurrent",
            "that any report quantity here has been extracted or checked by this plan",
        ],
    }


def _limitations() -> list[str]:
    return [
        "PLAN ONLY: every operation/step has executed=False; no Ansys/AEDT session was started, no ansys/pyaedt import occurred, no model was built, no mesh/setup was applied and no solve was run.",
        "This artifact is NOT an R_dc value, NOT a low-frequency anchor result, NOT a terminal/power-balance validation and NOT a solver output; it cannot be cited as evidence that R_dc, R_ac or any acceptance gate has been validated.",
        "Existing statuses are quoted read-only and unchanged: V0.1.4 2via 100 kHz result remains UNVERIFIED_LIVE; V0.1.5 validation campaign remains FAILED; hardware remains NOT_RELEASED.",
        "DC Conduction solution-type/setup-property/report names, multi-point add_eddy_current_sweep behavior and fields-calculator expressions are candidates that must be enumerated on installed PyAEDT 1.9.0 / AEDT 2026 R1 before any live attempt.",
        "V0.1.4 raw .aedt/.aedtresults/field data were deleted after SHA-256 manifests; the 100 kHz terminal/power integrals require a new solved 100 kHz case with field data retained for extraction (or explicitly authorized regeneration). Compact JSON alone cannot supply field integrals.",
        "AC voltage drop from a line integral of E is path-dependent because of induced EMF; the path must be recorded and lies inside copper, otherwise the gap must be recorded honestly. DC Conduction voltage drop is unambiguous.",
        "L0 1-D naive/ladder/optimistic values are plausibility references only; they ignore 3-D spreading/constriction, via-entry crowding, finite width, dead-end stub fields and pads; they are not a validated R_dc and not an acceptance gate.",
        "Proposed acceptance thresholds and mesh ladder are plan gates, not validated criteria; V0.1.5 fine-mesh cases already failed in the solver stage, so memory/runtime risk is real.",
        "Coupon scope only: two 12 x 3 x 0.035 mm copper strips + two plated via barrels (d=0.3 mm, 25 um plating, 1.6 mm barrel by default); no capture pads/antipads, no core, no dielectric loss, no roughness, fixed conductivity, no temperature dependence; NOT a transformer or PCB stackup.",
        "No absolute host paths are stored in the plan/artifact; future live work must use a dedicated temp workdir under the approved temp root and clean raw files with SHA-256 manifests per the V0.1.3 policy.",
        "Proposed acceptance thresholds and plan content were authored offline and have not been reviewed or executed against a solver.",
    ]


# ---------------------------------------------------------------------------
# Public builders
# ---------------------------------------------------------------------------
def _build_relation(
    config: ViaAnchorPlanConfig,
    geometry_plan: dict[str, Any],
    evidence: dict[str, Any],
) -> dict[str, Any]:
    review_entry = evidence.get("v015_review_doc", {}) if isinstance(evidence, dict) else {}
    review_summary: dict[str, Any] = {
        "available": bool(review_entry.get("available")),
        "relpath": review_entry.get("relpath", V015_REVIEW_RELPATH),
        "sha256": review_entry.get("sha256"),
        "size_bytes": review_entry.get("size_bytes"),
        "role": (
            "Independent L0 analytical review identifying the missing DC/low-frequency anchor, "
            "terminal current/power balance and multi-point frequency evidence."
        ),
    }
    if review_entry.get("error"):
        review_summary["error"] = review_entry["error"]
    return {
        "evidence_policy": evidence.get("policy", "read-only summary quotes; no values invented"),
        "v014_100k_live": _summarize_v014(evidence.get("v014", {}), config, geometry_plan),
        "v015_validation_campaign": _summarize_v015(evidence.get("v015", {})),
        "v015_review_document": review_summary,
        "gaps_addressed_by_this_plan": [
            "No DC anchor: dc_conduction_anchor defines a Maxwell 3D DC Conduction plan for a real 3-D R_dc on the same coupon geometry.",
            "Only 100 kHz: lowfreq_eddy_current_anchor adds low-frequency linear-band EddyCurrent points (default 100 Hz, 1 kHz) where SolidLoss -> R_ac(f) ~ R_dc.",
            "No terminal current/power postprocess: balance_100k_postprocess_plan defines current-surface integrals (KCL, cut planes, via shares), voltage drop, terminal/Poynting power balance, loss decomposition and energy-error checks.",
            "Amplitude convention inherited only: DC R_dc vs low-frequency R_ac(f) + the 0.5 loss-ratio check provide a direct way to re-confirm the peak-phasor convention on the via coupon.",
        ],
        "gaps_not_closed_by_this_plan": [
            "Nothing is executed: no DC, low-frequency or 100 kHz value is produced here.",
            "Multi-level mesh convergence is only listed as candidate levels, not solved.",
            "Region/boundary sensitivity, pad/antipad geometry, 400 kHz-1 MHz frequency trend and L4 experiment remain outside this plan.",
            "All acceptance criteria remain unevaluated.",
        ],
        "status_unchanged": {
            "v014_100k_live": "UNVERIFIED_LIVE (quoted; not re-judged)",
            "v015_validation_campaign": "FAILED (quoted; not re-judged)",
            "hardware_release_status": HARDWARE_RELEASE_STATUS,
        },
    }


def build_anchor_plan(
    config: ViaAnchorPlanConfig,
    *,
    root: str | Path | None = None,
    existing_evidence: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build the complete unexecuted V0.1.6 anchor / power-balance plan payload."""
    if not isinstance(config, ViaAnchorPlanConfig):
        raise TypeError("config must be a ViaAnchorPlanConfig instance")
    base = config.base_via3d_config
    geometry_plan = base.to_geometry_plan()
    geometry_summary, geometry_operations = _geometry_block(config, geometry_plan)
    terminals = geometry_plan["excitation_plan"]["terminals"]
    l0 = build_analytical_l0_references(config)
    evidence = existing_evidence if existing_evidence is not None else load_existing_evidence(root)
    if not isinstance(evidence, dict):
        raise TypeError("existing_evidence must be a dict from load_existing_evidence()")
    dc_plan = _build_dc_plan(config, geometry_plan, geometry_summary, terminals)
    lowfreq_plan = _build_lowfreq_plan(config, geometry_plan, geometry_summary, terminals)
    balance_plan = _build_balance_plan(config, geometry_plan, geometry_summary, terminals, l0)
    relation = _build_relation(config, geometry_plan, evidence)
    acceptance = _acceptance_block()
    return {
        "schema_version": PLAN_SCHEMA_VERSION,
        "status": STATUS_PLAN,
        "plan_only": True,
        "executed": False,
        "solve_included_in_plan": False,
        "solve_executed": False,
        "verified_live": False,
        "is_solver_result": False,
        "is_rdc_result": False,
        "is_validation_result": False,
        "hardware_release_status": HARDWARE_RELEASE_STATUS,
        "solver_context": SOLVER_CONTEXT_LABEL,
        "api_baseline_note": API_BASELINE_NOTE,
        "generated_at_utc": _utc_now(),
        "config": config.to_dict(),
        "geometry_summary": geometry_summary,
        "geometry_operations": geometry_operations,
        "dc_anchor_plan": dc_plan,
        "lowfreq_anchor_plan": lowfreq_plan,
        "balance_100k_postprocess_plan": balance_plan,
        "mesh_refinement_plan": _mesh_refinement_plan(),
        "report_quantity_candidates": _top_level_report_candidates(),
        "terminal_power_balance_acceptance": acceptance,
        "analytical_l0_references": l0,
        "relation_to_existing_v014_v015": relation,
        "limitations": _limitations(),
        "plan_summary": {
            "dc_plan_id": DC_PLAN_ID,
            "lowfreq_plan_id": LOWFREQ_PLAN_ID,
            "balance_plan_id": BALANCE_PLAN_ID,
            "lowfreq_frequencies_hz": list(config.lowfreq_frequencies_hz),
            "balance_frequency_hz": config.balance_frequency_hz,
            "balance_frequency_khz": config.balance_frequency_khz,
            "current_a": config.current_a,
            "all_operations_executed_false": True,
            "solve_call_included": False,
            "evaluated_acceptance_criteria": 0,
            "proposed_acceptance_criteria": len(acceptance["criteria"]),
        },
    }


def build_anchor_artifact(
    config: ViaAnchorPlanConfig | None = None,
    *,
    root: str | Path | None = None,
) -> dict[str, Any]:
    """Wrap :func:`build_anchor_plan` into the compact V0.1.6 artifact payload."""
    cfg = config if config is not None else ViaAnchorPlanConfig()
    plan = build_anchor_plan(cfg, root=root)
    artifact: dict[str, Any] = {
        "schema_version": ARTIFACT_SCHEMA_VERSION,
        "plan_schema_version": PLAN_SCHEMA_VERSION,
        "artifact_kind": "offline_dry_run_plan_only",
        "artifact_filename": ARTIFACT_FILENAME,
        "artifact_size_limit_bytes": ARTIFACT_SIZE_LIMIT_BYTES,
    }
    artifact.update({key: value for key, value in plan.items() if key != "schema_version"})
    return artifact


def serialize_json(payload: dict[str, Any], *, indent: int = 2) -> str:
    """Serialize with strict JSON (no NaN/Infinity) and a trailing newline."""
    return json.dumps(payload, ensure_ascii=False, indent=indent, allow_nan=False) + "\n"


def write_anchor_artifact(
    path: str | Path,
    artifact: dict[str, Any],
    *,
    size_limit_bytes: int | None = ARTIFACT_SIZE_LIMIT_BYTES,
) -> Path:
    """Atomically write an unexecuted anchor artifact; never creates parent directories."""
    if not isinstance(artifact, dict):
        raise TypeError("artifact must be a dict")
    if artifact.get("executed") is not False or artifact.get("status") != STATUS_PLAN:
        raise ValueError(
            "only an unexecuted dry-run plan artifact (status="
            f"{STATUS_PLAN!r}, executed=False) may be written"
        )
    target = Path(path)
    parent = target.parent
    if not parent.exists():
        raise FileNotFoundError(f"parent directory does not exist (not created): {parent}")
    if not parent.is_dir():
        raise NotADirectoryError(f"parent path is not a directory: {parent}")
    if target.exists() and target.is_dir():
        raise IsADirectoryError(f"target path is a directory: {target}")
    text = serialize_json(artifact)
    size = len(text.encode("utf-8"))
    if size_limit_bytes is not None and size > size_limit_bytes:
        raise ValueError(
            f"artifact size {size} bytes exceeds limit {size_limit_bytes} bytes"
        )
    tmp = target.with_name(target.name + ".tmp")
    try:
        with tmp.open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        os.replace(tmp, target)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:  # pragma: no cover - best effort cleanup
                pass
    return target


def run_anchor_plan_dry_run(
    config: ViaAnchorPlanConfig,
    workdir: str | Path | None = None,
    *,
    root: str | Path | None = None,
) -> dict[str, Any]:
    """Pure in-memory dry run: returns status ``UNVERIFIED_DRY_RUN`` and creates nothing.

    ``workdir`` is accepted only for traceability: if it exists it must be a directory;
    it is never created, no plan file is written and no directory is created.
    """
    if not isinstance(config, ViaAnchorPlanConfig):
        raise TypeError("config must be a ViaAnchorPlanConfig instance")
    workdir_path: Path | None = None
    workdir_exists: bool | None = None
    if workdir is not None:
        workdir_path = Path(workdir)
        if workdir_path.exists():
            if not workdir_path.is_dir():
                raise ValueError(f"workdir exists and is not a directory: {workdir_path}")
            workdir_exists = True
        else:
            workdir_exists = False
    plan = build_anchor_plan(config, root=root)
    return {
        "schema_version": RESULT_SCHEMA_VERSION,
        "status": STATUS_DRY_RUN,
        "plan_status": STATUS_PLAN,
        "executed": False,
        "solve_executed": False,
        "solve_completed": False,
        "solve_calls": 0,
        "verified_live": False,
        "is_solver_result": False,
        "is_rdc_result": False,
        "is_validation_result": False,
        "hardware_release_status": HARDWARE_RELEASE_STATUS,
        "workdir": None if workdir_path is None else str(workdir_path),
        "workdir_exists": workdir_exists,
        "workdir_created": False,
        "plan_file": None,
        "plan_written": False,
        "files_written": [],
        "directories_created": [],
        "plan": plan,
        "error": None,
        "note": (
            "Dry run only: pure in-memory plan returned. No file or directory was created or "
            "written; no ansys/pyaedt import, no AEDT session, no model build and no solve."
        ),
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Build the offline Maxwell 3D 2via anchor/power-balance plan artifact (V0.1.6). "
            "Never starts AEDT and never imports ansys/pyaedt."
        )
    )
    parser.add_argument(
        "--output",
        default=str(_repo_root() / "artifacts" / ARTIFACT_FILENAME),
        help="artifact output path (default: artifacts/maxwell_via_anchor_plan_v016.json)",
    )
    parser.add_argument(
        "--root",
        default=None,
        help="evidence root directory (default: repository root)",
    )
    args = parser.parse_args(argv)
    artifact = build_anchor_artifact(ViaAnchorPlanConfig(), root=args.root)
    out = write_anchor_artifact(args.output, artifact)
    summary = {
        "status": artifact["status"],
        "executed": artifact["executed"],
        "output": str(out),
        "size_bytes": out.stat().st_size,
        "limit_bytes": ARTIFACT_SIZE_LIMIT_BYTES,
        "plans": [
            artifact["dc_anchor_plan"]["plan_id"],
            artifact["lowfreq_anchor_plan"]["plan_id"],
            artifact["balance_100k_postprocess_plan"]["plan_id"],
        ],
    }
    print(json.dumps(summary, ensure_ascii=False))
    return 0


__all__ = [
    "ViaAnchorPlanConfig",
    "build_anchor_plan",
    "build_anchor_artifact",
    "write_anchor_artifact",
    "run_anchor_plan_dry_run",
    "load_existing_evidence",
    "build_analytical_l0_references",
    "naive_dc_reference",
    "ladder_dc_references",
    "serialize_json",
    "PLAN_SCHEMA_VERSION",
    "RESULT_SCHEMA_VERSION",
    "ARTIFACT_SCHEMA_VERSION",
    "PLAN_FILENAME",
    "ARTIFACT_FILENAME",
    "ARTIFACT_SIZE_LIMIT_BYTES",
    "STATUS_DRY_RUN",
    "STATUS_PLAN",
    "HARDWARE_RELEASE_STATUS",
    "DEFAULT_LOWFREQ_FREQUENCIES_HZ",
    "DEFAULT_BALANCE_FREQUENCY_HZ",
    "LOWFREQ_MIN_HZ",
    "LOWFREQ_BAND_LIMIT_HZ",
    "LOWFREQ_MAX_THICKNESS_OVER_SKIN_DEPTH",
    "BALANCE_FREQUENCY_MAX_HZ",
    "PROPOSED_ACCEPTANCE_THRESHOLDS",
]


if __name__ == "__main__":
    raise SystemExit(main())
