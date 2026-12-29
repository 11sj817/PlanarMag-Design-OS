#!/usr/bin/env python
"""1 MHz single-foil three-level copper-mesh convergence study with real FEMM 2-D AC (V0.1.7).

What this script does
---------------------
Advances the V0.1.6 1 MHz two-level mesh-noise check (``foil_1mhz_v016.json``) to a
multi-level copper-mesh convergence study at 1 MHz for the same three isolated foil
sections, reusing :class:`planarmag.solvers.femm.ac_probe.FemmAcFoilSpec` and
:func:`planarmag.solvers.femm.ac_probe.simulate_ac_foil_case` unchanged (no surrogate,
no re-implemented solver, no fabricated numbers):

* A ``a_3p6x0p07``: 3.6 mm x 0.07 mm, copper levels 0.010 / 0.008 / 0.006 mm
* C ``c_li2p56x0p08``: 2.56 mm x 0.08 mm, copper levels 0.010 / 0.008 / 0.006 mm
* B ``b_10x0p5``: 10 mm x 0.5 mm, copper levels 0.015 / 0.010 / 0.008 / 0.006 mm

All levels: 1 MHz, 1 A peak real series current, rho = 1.724e-8 ohm*m (20 degC),
depth = 1 m, air box 30 mm x 20 mm with A = 0 outer boundary, baseline air mesh
0.5 mm.  Optional thin-foil air-mesh sensitivity: one extra run per thin section
(A, C) at the finest copper level (0.006 mm) with air mesh 0.25 mm.

Per-run gating checks
---------------------
All recorded runs: finite positive R_ac/R_dc, loss non-negative, R_ac >= R_dc,
prescribed-current KCL, block-current KCL, power identity and complex V-I
consistency.  Same limits as V0.1.6 (1e-5 for KCL/block KCL/power, 1e-9 for the
complex V-I read-back consistency).

Pre-registered convergence criterion (fixed before any V0.1.7 solve)
--------------------------------------------------------------------
Copper series per section (valid = solved level whose gating checks passed):

* adjacent coarse->fine change: ``|R_ac(fine) - R_ac(coarse)| / |R_ac(fine)|``;
* ``mesh_refinement_effective``: >= 3 valid levels AND nodes and elements both
  strictly increase for every adjacent coarse->fine pair;
* ``finest_two``: the two finest valid levels agree within ``threshold_rel`` =
  1 % (``<= 0.01``);
* ``converged``: every planned copper level recorded and valid AND mesh refinement
  effective AND finest-two change <= 1 %.

Air-mesh sensitivity (supporting, optional): ``|R_ac(air 0.25) - R_ac(air 0.5)| /
|R_ac(air 0.25)| <= 1 %`` at the same finest copper mesh, with node/element growth
recorded.  Overlap reproduction: every V0.1.6 1 MHz baseline run that is repeated
here must reproduce its R_ac, X, R_ac/R_dc (relative difference <= 1e-9) and its
node/element counts exactly.

Plan order / time budget
------------------------
Copper runs first (section-major A -> C -> B, coarse -> fine), then the optional
thin-foil air-mesh sensitivity runs.  Before each run the elapsed case-phase wall
time (measured after the FEMM session has been acquired, so lock waiting is
reported separately) is compared with ``--time-budget-s`` (default 240 s = 4 min).
Runs not started in time are listed in ``metadata.plan.skipped_runs`` with a
reason; nothing is fabricated or extrapolated.

Lock / raw files
----------------
All solves share ONE :class:`FemmSession` (built-in cross-process file lock
``D:\\Temp\\19863\\opencode\\femm.lock``; never locked manually here).  Raw
``.fem``/``.ans`` files go to ``D:\\Temp\\19863\\opencode\\femm_ac_1mhz_mesh_tmp``,
are size-recorded and SHA-256 hashed per file, then deleted; the temp root is
removed if empty and its non-existence is recorded.  Old artifacts
(``foil_1mhz_v016.json/.md``, ``ac_magnetics_probe.json``, ``foil_scan_v014.json``)
are read-only; their SHA-256 is recorded before/after.

Scope / honesty
---------------
L2_FEMM_2D_AC single-foil research probe extension: 1 MHz copper-mesh convergence
only.  It is NOT a production AC adapter, NOT surrogate training data, has no
core / proximity / vias / terminations / 3-D / thermal model, and is NOT_RELEASED
for hardware.  Convergence at the pre-registered 1 % level is a practical study
criterion, not a universal accuracy guarantee.
"""

from __future__ import annotations

import argparse
import cmath
import importlib.metadata
import json
import math
import sys
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.analytical.conductor import skin_depth  # noqa: E402
from planarmag.core.constants import COPPER_RHO_20_OHM_M  # noqa: E402
from planarmag.core.io import sha256_file, write_json, write_text  # noqa: E402
from planarmag.solvers.femm.ac_probe import (  # noqa: E402
    FemmAcFoilSpec,
    FemmAcProbeError,
    _cleanup_run_dir,
    _collect_manifest,
    _md_cell,
    _safe_tag,
    ac_reference_factors,
    simulate_ac_foil_case,
)
from planarmag.solvers.femm.adapter import FemmSession, femm_environment  # noqa: E402

SCHEMA_VERSION = "1.0"
STUDY_ID = "femm_ac_1mhz_mesh_v017"
KIND = "single_foil_1mhz_multilevel_copper_mesh_convergence_femm_2d_planar_ac_magnetics"
STATUS_VERIFIED = "VERIFIED_LIVE_AC_1MHZ_MESH"
STATUS_FAILED = "FAILED"
STATUS_UNVERIFIED = "UNVERIFIED"
ALLOWED_STATUSES = (STATUS_VERIFIED, STATUS_FAILED, STATUS_UNVERIFIED)

ARTIFACT_DIR = ROOT / "artifacts" / "data_factory" / "femm_ac_probe"
DEFAULT_OUT = ARTIFACT_DIR / "foil_1mhz_mesh_v017.json"
DEFAULT_MD = ARTIFACT_DIR / "foil_1mhz_mesh_v017.md"
DEFAULT_TEMP_ROOT = Path(r"D:\Temp\19863\opencode\femm_ac_1mhz_mesh_tmp")
V016_JSON = ARTIFACT_DIR / "foil_1mhz_v016.json"
V016_MD = ARTIFACT_DIR / "foil_1mhz_v016.md"
V013_JSON = ARTIFACT_DIR / "ac_magnetics_probe.json"
V014_JSON = ARTIFACT_DIR / "foil_scan_v014.json"

MAX_JSON_BYTES = 250 * 1024
KCL_LIMIT = 1e-5
BLOCK_KCL_LIMIT = 1e-5
POWER_LIMIT = 1e-5
VI_CONSISTENCY_LIMIT = 1e-9
CONVERGENCE_TOL_REL = 0.01
AIR_MESH_TOL_REL = 0.01
OVERLAP_REL_TOL = 1e-9
MIN_LEVELS = 3
FREQUENCY_KHZ = 1000.0
BASELINE_AIR_MESH_MM = 0.5
TIME_BUDGET_S = 240.0

ONE_D_DEFINITION = (
    "signed relative difference (f_r_femm_2d - f_r_1d) / f_r_1d with f_r = R_ac / R_dc_analytic; "
    "symmetric double-sided slab Re[(z/2)*coth(z/2)], one-sided Dowell m=1 Re[z*coth(z)], "
    "z = (1+j)*t/delta; 1-D slabs assume an infinite-width foil and are reference brackets only"
)

DEPTH_INVARIANCE_NOTE = (
    "2-D planar linear extrusion with prescribed total current: R_dc = rho*depth/(w*t) and the AC "
    "resistance both scale linearly with depth, so R_ac/R_dc is independent of depth. depth = 1 m "
    "only fixes the absolute ohm scale (R_ac for a 1 m long foil = ohm per metre)."
)

CONVERGENCE_RULE = (
    "all planned copper-mesh levels recorded, solved in real FEMM and passing per-level gating checks "
    "AND >=min_levels valid levels AND nodes and elements both strictly increase for every adjacent "
    "coarse->fine pair (mesh_refinement_effective) AND |R_ac(finest) - R_ac(second_finest)| / "
    "|R_ac(finest)| <= threshold_rel (1%)"
)


@dataclass(frozen=True)
class MeshSection:
    """One isolated foil cross-section with its copper-mesh levels and optional air sensitivity."""

    section_id: str
    width_mm: float
    thickness_mm: float
    role: str
    copper_mesh_levels_mm: tuple[float, ...]
    air_mesh_sensitivity_mm: tuple[float, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.section_id, str) or _safe_tag(self.section_id) != self.section_id:
            raise ValueError(f"section_id must be ASCII alphanumeric/._-, got {self.section_id!r}")
        for name in ("width_mm", "thickness_mm"):
            v = getattr(self, name)
            if not (isinstance(v, (int, float)) and math.isfinite(v) and v > 0):
                raise ValueError(f"{name} must be positive and finite, got {v!r}")
        levels = self.copper_mesh_levels_mm
        if not isinstance(levels, (tuple, list)) or len(levels) < 3:
            raise ValueError("copper_mesh_levels_mm must contain at least 3 copper-mesh levels")
        for v in levels:
            if not (isinstance(v, (int, float)) and math.isfinite(v) and v > 0):
                raise ValueError(f"copper_mesh_levels_mm values must be positive and finite, got {v!r}")
        lv = [float(v) for v in levels]
        if len(set(lv)) != len(lv):
            raise ValueError("copper_mesh_levels_mm must not contain duplicates")
        if any(fine >= coarse for coarse, fine in zip(lv, lv[1:])):
            raise ValueError(
                "copper_mesh_levels_mm must be listed coarse -> fine (strictly decreasing element size), "
                f"got {lv!r}"
            )
        if max(lv) > float(self.thickness_mm):
            raise ValueError(
                f"copper mesh must not exceed foil thickness for section {self.section_id!r}: "
                f"{max(lv)!r} mm > {self.thickness_mm!r} mm"
            )
        airs = self.air_mesh_sensitivity_mm
        if not isinstance(airs, (tuple, list)):
            raise ValueError("air_mesh_sensitivity_mm must be a tuple/list of positive sizes")
        for v in airs:
            if not (isinstance(v, (int, float)) and math.isfinite(v) and v > 0):
                raise ValueError(f"air_mesh_sensitivity_mm values must be positive and finite, got {v!r}")
        if len(set(float(v) for v in airs)) != len(airs):
            raise ValueError("air_mesh_sensitivity_mm must not contain duplicates")

    @property
    def copper_levels(self) -> tuple[float, ...]:
        return tuple(float(v) for v in self.copper_mesh_levels_mm)

    @property
    def air_sensitivities(self) -> tuple[float, ...]:
        return tuple(float(v) for v in self.air_mesh_sensitivity_mm)

    def to_metadata(self) -> dict[str, Any]:
        return {
            "section_id": self.section_id,
            "width_mm": float(self.width_mm),
            "thickness_mm": float(self.thickness_mm),
            "role": self.role,
            "copper_mesh_levels_mm": [float(v) for v in self.copper_mesh_levels_mm],
            "air_mesh_sensitivity_mm": [float(v) for v in self.air_mesh_sensitivity_mm],
        }


DEFAULT_SECTIONS = (
    MeshSection(
        section_id="a_3p6x0p07",
        width_mm=3.6,
        thickness_mm=0.07,
        role=(
            "V0.1.6 section A: 3.6 mm x 0.07 mm thin foil (Xie 2026 Section 2.2 single-foil coupon size), "
            "1 MHz copper-mesh convergence + optional 0.25 mm air-mesh sensitivity at the finest copper mesh"
        ),
        copper_mesh_levels_mm=(0.010, 0.008, 0.006),
        air_mesh_sensitivity_mm=(0.25,),
    ),
    MeshSection(
        section_id="c_li2p56x0p08",
        width_mm=2.56,
        thickness_mm=0.08,
        role=(
            "V0.1.6 section C: 2.56 mm x 0.08 mm thin foil (Li 2026 same-width/same-thickness single-layer "
            "reference only), 1 MHz copper-mesh convergence + optional 0.25 mm air-mesh sensitivity at the finest copper mesh"
        ),
        copper_mesh_levels_mm=(0.010, 0.008, 0.006),
        air_mesh_sensitivity_mm=(0.25,),
    ),
    MeshSection(
        section_id="b_10x0p5",
        width_mm=10.0,
        thickness_mm=0.5,
        role=(
            "V0.1.6 section B: 10 mm x 0.5 mm thick foil (V0.1.3 probe / V0.1.4-V0.1.5 geometry), "
            "high t/delta stress case; 4 copper-mesh levels covering the V0.1.6 0.008 and 0.010 mm points"
        ),
        copper_mesh_levels_mm=(0.015, 0.010, 0.008, 0.006),
        air_mesh_sensitivity_mm=(),
    ),
)


@dataclass(frozen=True)
class StudyConfig:
    """Sections, mesh levels, convergence thresholds and solver settings for V0.1.7."""

    sections: tuple[MeshSection, ...] = DEFAULT_SECTIONS
    frequency_khz: float = FREQUENCY_KHZ
    mesh_air_mm: float = BASELINE_AIR_MESH_MM
    box_half_x_m: float = 15.0e-3
    box_half_y_m: float = 10.0e-3
    depth_m: float = 1.0
    current_peak_a: float = 1.0
    rho_ohm_m: float = COPPER_RHO_20_OHM_M
    mu_r: float = 1.0
    temperature_c: float = 20.0
    precision: float = 1e-9
    min_angle_deg: float = 30.0
    acsolver: int = 0
    circuit_name: str = "foil"
    convergence_tol_rel: float = CONVERGENCE_TOL_REL
    air_mesh_tol_rel: float = AIR_MESH_TOL_REL
    min_levels: int = MIN_LEVELS
    time_budget_s: float | None = TIME_BUDGET_S

    def __post_init__(self) -> None:
        if not isinstance(self.sections, (tuple, list)) or len(self.sections) < 1:
            raise ValueError("sections must contain at least one MeshSection")
        if not all(isinstance(s, MeshSection) for s in self.sections):
            raise ValueError("sections must be MeshSection instances")
        ids = [s.section_id for s in self.sections]
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate section_id in sections")
        if not (isinstance(self.frequency_khz, (int, float)) and math.isfinite(self.frequency_khz) and self.frequency_khz > 0):
            raise ValueError(f"frequency_khz must be positive and finite, got {self.frequency_khz!r}")
        if abs(float(self.frequency_khz) - FREQUENCY_KHZ) > 1e-9:
            raise ValueError(f"this V0.1.7 study is fixed at 1 MHz (1000 kHz), got {self.frequency_khz!r} kHz")
        for name in (
            "mesh_air_mm",
            "box_half_x_m",
            "box_half_y_m",
            "depth_m",
            "current_peak_a",
            "rho_ohm_m",
            "mu_r",
            "precision",
        ):
            v = getattr(self, name)
            if not (isinstance(v, (int, float)) and math.isfinite(v) and v > 0):
                raise ValueError(f"{name} must be positive and finite, got {v!r}")
        if abs(float(self.mesh_air_mm) - BASELINE_AIR_MESH_MM) > 1e-12:
            raise ValueError(
                f"baseline air mesh is fixed at {BASELINE_AIR_MESH_MM} mm for V0.1.6 API compatibility, "
                f"got {self.mesh_air_mm!r}"
            )
        if self.precision >= 1.0:
            raise ValueError("precision must be < 1")
        if not (isinstance(self.min_angle_deg, (int, float)) and 10.0 <= self.min_angle_deg <= 34.0):
            raise ValueError(f"min_angle_deg must be within [10, 34], got {self.min_angle_deg!r}")
        if self.acsolver not in (0, 1):
            raise ValueError(f"acsolver must be 0 or 1, got {self.acsolver!r}")
        if not (isinstance(self.temperature_c, (int, float)) and self.temperature_c == 20.0):
            raise ValueError(
                "this probe fixes rho at the 20 degC copper value; temperature_c must be 20.0 "
                f"(got {self.temperature_c!r}) and no thermal solve is performed"
            )
        if not (
            isinstance(self.convergence_tol_rel, (int, float))
            and math.isfinite(self.convergence_tol_rel)
            and 0.0 < self.convergence_tol_rel < 1.0
        ):
            raise ValueError("convergence_tol_rel must be in (0, 1)")
        if not (
            isinstance(self.air_mesh_tol_rel, (int, float))
            and math.isfinite(self.air_mesh_tol_rel)
            and 0.0 < self.air_mesh_tol_rel < 1.0
        ):
            raise ValueError("air_mesh_tol_rel must be in (0, 1)")
        min_planned = min(len(s.copper_mesh_levels_mm) for s in self.sections)
        if not (isinstance(self.min_levels, int) and 3 <= self.min_levels <= min_planned):
            raise ValueError(f"min_levels must be an integer in [3, {min_planned}], got {self.min_levels!r}")
        if self.time_budget_s is not None:
            if not (
                isinstance(self.time_budget_s, (int, float))
                and math.isfinite(self.time_budget_s)
                and self.time_budget_s > 0
            ):
                raise ValueError("time_budget_s must be positive and finite or None")
        max_w_m = max(float(s.width_mm) for s in self.sections) * 1e-3
        max_t_m = max(float(s.thickness_mm) for s in self.sections) * 1e-3
        if self.box_half_x_m <= 0.5 * max_w_m + 1e-4:
            raise ValueError("air box half-width too small: need at least 0.1 mm clearance beside the widest foil")
        if self.box_half_y_m <= 0.5 * max_t_m + 1e-4:
            raise ValueError("air box half-height too small: need at least 0.1 mm clearance above/below the thickest foil")
        if self.mesh_air_mm > self.box_half_x_m * 1e3 or self.mesh_air_mm > self.box_half_y_m * 1e3:
            raise ValueError("mesh_air_mm is larger than the air box half-size; check units (mm)")
        for s in self.sections:
            for a in s.air_sensitivities:
                if a >= float(self.mesh_air_mm):
                    raise ValueError(
                        f"air sensitivity mesh for {s.section_id!r} must be finer than the {self.mesh_air_mm} mm "
                        f"baseline, got {a!r}"
                    )
        if _safe_tag(self.circuit_name) != self.circuit_name:
            raise ValueError("circuit_name must be ASCII alphanumeric/._-")

    def to_metadata(self) -> dict[str, Any]:
        return {
            "sections": [s.to_metadata() for s in self.sections],
            "frequency_khz": float(self.frequency_khz),
            "frequency_hz": float(self.frequency_khz) * 1e3,
            "mesh_air_mm": float(self.mesh_air_mm),
            "box_half_x_mm": float(self.box_half_x_m * 1e3),
            "box_half_y_mm": float(self.box_half_y_m * 1e3),
            "air_box_full_mm": [float(2 * self.box_half_x_m * 1e3), float(2 * self.box_half_y_m * 1e3)],
            "depth_m": float(self.depth_m),
            "depth_mm": float(self.depth_m * 1e3),
            "current_peak_a": float(self.current_peak_a),
            "rho_ohm_m": float(self.rho_ohm_m),
            "sigma_s_per_m": 1.0 / float(self.rho_ohm_m),
            "sigma_ms_per_m": 1.0 / float(self.rho_ohm_m) / 1e6,
            "mu_r": float(self.mu_r),
            "temperature_c": float(self.temperature_c),
            "precision": float(self.precision),
            "min_angle_deg": float(self.min_angle_deg),
            "acsolver": int(self.acsolver),
            "circuit_name": self.circuit_name,
            "convergence_tolerance_rel": float(self.convergence_tol_rel),
            "air_mesh_tolerance_rel": float(self.air_mesh_tol_rel),
            "min_levels": int(self.min_levels),
            "time_budget_s": None if self.time_budget_s is None else float(self.time_budget_s),
        }


# ---------------------------------------------------------------------------
# Pure helpers (unit-testable offline, no FEMM)
# ---------------------------------------------------------------------------


def _num_tag(value: float) -> str:
    """Compact ASCII number tag: 0.07 -> '0p07', 1000 -> '1000'."""
    text = f"{float(value):g}"
    return text.replace("-", "m").replace("+", "").replace(".", "p")


def mesh_tag(mesh_mm: float) -> str:
    """Fixed three-decimal ASCII mesh tag: 0.006 -> '0p006', 0.25 -> '0p250'."""
    text = f"{float(mesh_mm):.3f}"
    return text.replace("-", "m").replace("+", "").replace(".", "p")


def run_id_for(
    section_id: str,
    frequency_khz: float,
    mesh_copper_mm: float,
    mesh_air_mm: float = BASELINE_AIR_MESH_MM,
) -> str:
    """ASCII run id; identical to V0.1.6 when the air mesh is the 0.5 mm baseline."""
    rid = f"{section_id}_f{_num_tag(frequency_khz)}khz_mc{mesh_tag(mesh_copper_mm)}mm"
    if abs(float(mesh_air_mm) - BASELINE_AIR_MESH_MM) > 1e-12:
        rid += f"_ma{mesh_tag(mesh_air_mm)}mm"
    if _safe_tag(rid) != rid:
        raise ValueError(f"run id {rid!r} is not ASCII alphanumeric/._-")
    return rid


def level_label(index: int, total: int) -> str:
    """Coarse->fine label: 3 levels -> coarse/mid/fine; 4 -> coarse/mid1/mid2/fine."""
    if not (isinstance(total, int) and total >= 3 and isinstance(index, int) and 0 <= index < total):
        raise ValueError(f"invalid copper level index {index!r} for total {total!r}")
    if index == 0:
        return "coarse"
    if index == total - 1:
        return "fine"
    if total == 3:
        return "mid"
    return f"mid{index}"


def plan_runs(config: StudyConfig) -> list[dict[str, Any]]:
    """All planned runs: copper levels (section-major, coarse->fine) first, air sensitivity last."""
    entries: list[dict[str, Any]] = []
    f_khz = float(config.frequency_khz)
    f_hz = f_khz * 1e3
    delta = skin_depth(f_hz, config.rho_ohm_m, config.mu_r)

    def build(section: MeshSection, mesh_mm: float, air_mm: float, series: str, level_index: int,
              required: bool, paired: str | None) -> dict[str, Any]:
        rid = run_id_for(section.section_id, f_khz, mesh_mm, air_mm)
        return {
            "run_id": rid,
            "section_id": section.section_id,
            "series": series,
            "required": bool(required),
            "level_label": level_label(level_index, len(section.copper_levels)),
            "copper_level_index": int(level_index),
            "copper_levels_total": int(len(section.copper_levels)),
            "is_coarsest": bool(level_index == 0),
            "is_finest_copper": bool(level_index == len(section.copper_levels) - 1),
            "paired_baseline_run_id": paired,
            "width_mm": float(section.width_mm),
            "thickness_mm": float(section.thickness_mm),
            "frequency_khz": f_khz,
            "frequency_hz": f_hz,
            "width_m": float(section.width_mm) * 1e-3,
            "thickness_m": float(section.thickness_mm) * 1e-3,
            "mesh_copper_mm": float(mesh_mm),
            "mesh_copper_m": float(mesh_mm) * 1e-3,
            "mesh_air_mm": float(air_mm),
            "mesh_air_m": float(air_mm) * 1e-3,
            "elements_across_thickness": float(section.thickness_mm) / float(mesh_mm),
            "skin_depth_m": float(delta),
            "penetration_ratio_delta": (float(section.thickness_mm) * 1e-3) / float(delta),
            "mesh_over_skin_depth": (float(mesh_mm) * 1e-3) / float(delta),
            "air_mesh_over_skin_depth": (float(air_mm) * 1e-3) / float(delta),
        }

    for section in config.sections:
        levels = section.copper_levels
        for idx, mesh_mm in enumerate(levels):
            entries.append(build(section, mesh_mm, float(config.mesh_air_mm), "copper", idx, True, None))
    for section in config.sections:
        levels = section.copper_levels
        finest_idx = len(levels) - 1
        finest_mesh = levels[-1]
        base_id = run_id_for(section.section_id, f_khz, finest_mesh, float(config.mesh_air_mm))
        for air_mm in section.air_sensitivities:
            entries.append(build(section, finest_mesh, float(air_mm), "air_sensitivity", finest_idx, False, base_id))

    ids = [e["run_id"] for e in entries]
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate run ids in mesh study plan")
    return entries


def spec_for_run(config: StudyConfig, entry: Mapping[str, Any]) -> FemmAcFoilSpec:
    """Build the FemmAcFoilSpec for one planned run (reusing the ac_probe API)."""
    mesh_m = float(entry["mesh_copper_m"]) if "mesh_copper_m" in entry else float(entry["mesh_copper_mm"]) * 1e-3
    air_m = float(entry["mesh_air_m"]) if "mesh_air_m" in entry else float(entry["mesh_air_mm"]) * 1e-3
    return FemmAcFoilSpec(
        spec_id=f"single_copper_foil_ac_1mhz_mesh_v017_{entry['run_id']}",
        width_m=float(entry["width_m"]),
        thickness_m=float(entry["thickness_m"]),
        depth_m=float(config.depth_m),
        box_half_x_m=float(config.box_half_x_m),
        box_half_y_m=float(config.box_half_y_m),
        mesh_copper_m=mesh_m,
        mesh_copper_coarse_m=mesh_m,
        mesh_air_m=air_m,
        rho_ohm_m=float(config.rho_ohm_m),
        mu_r=float(config.mu_r),
        current_peak_a=float(config.current_peak_a),
        ac_frequencies_hz=(float(entry["frequency_hz"]),),
        precision=float(config.precision),
        min_angle_deg=float(config.min_angle_deg),
        acsolver=int(config.acsolver),
        circuit_name=config.circuit_name,
    )


def one_d_deviations(f_r_femm: float, f_r_symmetric_slab: float, f_r_dowell_m1: float) -> dict[str, Any]:
    """Signed relative deviations of the 2-D FEMM factor from the two 1-D slab references."""
    for name, v in (
        ("f_r_femm", f_r_femm),
        ("f_r_symmetric_slab", f_r_symmetric_slab),
        ("f_r_dowell_m1", f_r_dowell_m1),
    ):
        if not (isinstance(v, (int, float)) and math.isfinite(v) and v > 0):
            raise ValueError(f"{name} must be positive and finite, got {v!r}")
    a, b, c = float(f_r_femm), float(f_r_symmetric_slab), float(f_r_dowell_m1)
    return {
        "rel_diff_vs_symmetric_slab": (a - b) / b,
        "rel_diff_vs_dowell_m1": (a - c) / c,
        "between_1d_brackets": bool(min(b, c) < a < max(b, c)),
    }


def evaluate_run_checks(
    *,
    r_ac_ohm: float,
    r_dc_ohm: float,
    x_ohm: float,
    kcl_current_residual_rel: float,
    kcl_block_current_residual_rel: float,
    power_identity_rel: float,
    vi_consistency_rel: float,
    block_resistive_loss_w: float,
    expected_power_w: float,
    kcl_limit: float = KCL_LIMIT,
    block_kcl_limit: float = BLOCK_KCL_LIMIT,
    power_limit: float = POWER_LIMIT,
    vi_limit: float = VI_CONSISTENCY_LIMIT,
) -> dict[str, Any]:
    """Per-run gating checks (pure): finiteness/non-negativity, R_ac>=R_dc, KCL, power, complex V-I."""
    vals = (
        r_ac_ohm,
        r_dc_ohm,
        x_ohm,
        kcl_current_residual_rel,
        kcl_block_current_residual_rel,
        power_identity_rel,
        vi_consistency_rel,
        block_resistive_loss_w,
        expected_power_w,
    )
    finite = all(isinstance(v, (int, float)) and math.isfinite(v) for v in vals)
    finite_positive = bool(finite and r_ac_ohm > 0 and r_dc_ohm > 0)
    loss_nonnegative = bool(finite and block_resistive_loss_w >= 0 and expected_power_w >= 0)
    r_ac_ge_r_dc = bool(finite and r_ac_ohm >= r_dc_ohm)
    kcl_current_ok = bool(finite and 0 <= kcl_current_residual_rel <= kcl_limit)
    kcl_block_ok = bool(finite and 0 <= kcl_block_current_residual_rel <= block_kcl_limit)
    power_ok = bool(finite and 0 <= power_identity_rel <= power_limit)
    vi_ok = bool(finite and 0 <= vi_consistency_rel <= vi_limit)
    return {
        "finite_positive": finite_positive,
        "loss_nonnegative": loss_nonnegative,
        "r_ac_ge_r_dc": r_ac_ge_r_dc,
        "kcl_current_ok": kcl_current_ok,
        "kcl_block_current_ok": kcl_block_ok,
        "power_identity_ok": power_ok,
        "complex_vi_consistency_ok": vi_ok,
        "passed": bool(
            finite_positive
            and loss_nonnegative
            and r_ac_ge_r_dc
            and kcl_current_ok
            and kcl_block_ok
            and power_ok
            and vi_ok
        ),
    }


def _pair(value: Any) -> dict[str, float]:
    if isinstance(value, Mapping):
        return {"re": float(value["re"]), "im": float(value["im"])}
    c = complex(value)
    return {"re": float(c.real), "im": float(c.imag)}


def build_level_record(entry: Mapping[str, Any], rec: Mapping[str, Any], spec: FemmAcFoilSpec) -> dict[str, Any]:
    """Compact level record derived from one real simulate_ac_foil_case() result (pure)."""
    freq = float(entry["frequency_hz"])
    mesh_mm = float(entry["mesh_copper_mm"])
    air_mm = float(entry["mesh_air_mm"])
    rec_mesh_mm = float(rec["mesh_copper_mm"])
    if abs(rec_mesh_mm - mesh_mm) > 1e-9:
        raise ValueError(f"solver ran copper mesh {rec_mesh_mm!r} mm but the plan requested {mesh_mm!r} mm")
    rec_air_mm = float(rec.get("mesh_air_mm", spec.mesh_air_m * 1e3))
    if abs(rec_air_mm - air_mm) > 1e-9:
        raise ValueError(f"solver ran air mesh {rec_air_mm!r} mm but the plan requested {air_mm!r} mm")
    if abs(float(rec["frequency_hz"]) - freq) > 1e-6:
        raise ValueError(f"solver ran frequency {rec['frequency_hz']!r} Hz but the plan requested {freq!r} Hz")

    cur = rec["circuit"]["current"]
    volts = rec["circuit"]["voltage"]
    flux = rec["circuit"]["flux_linkage"]
    current = complex(float(cur["re"]), float(cur["im"]))
    voltage = complex(float(volts["re"]), float(volts["im"]))
    flux_c = complex(float(flux["re"]), float(flux["im"]))
    if abs(current) == 0.0:
        raise ValueError("circuit current read back as zero; cannot form V/I")
    z = voltage / current
    r_ac, x = float(z.real), float(z.imag)
    z_probe = complex(float(rec["impedance"]["re_ohm"]), float(rec["impedance"]["im_ohm"]))
    vi_consistency_rel = abs(z - z_probe) / max(abs(z), 1e-300)

    r_dc = float(spec.r_dc_analytic_ohm)
    f_r_femm = r_ac / r_dc
    ref = ac_reference_factors(spec, freq)
    dev = one_d_deviations(f_r_femm, ref["f_r_symmetric_slab"], ref["f_r_dowell_m1"])

    i_set = float(spec.current_peak_a)
    kcl_current = abs(current - i_set) / abs(i_set)
    block_cur = rec["losses"]["total_current_block_integral"]
    block_current = complex(float(block_cur["re"]), float(block_cur["im"]))
    kcl_block = abs(block_current - current) / max(abs(current), 1e-300)
    p_block = float(rec["losses"]["resistive_loss_block_integral_w"])
    p_expected = 0.5 * (voltage * current.conjugate()).real
    power_rel = abs(p_block - p_expected) / max(abs(p_expected), 1e-30)

    checks_flags = evaluate_run_checks(
        r_ac_ohm=r_ac,
        r_dc_ohm=r_dc,
        x_ohm=x,
        kcl_current_residual_rel=kcl_current,
        kcl_block_current_residual_rel=kcl_block,
        power_identity_rel=power_rel,
        vi_consistency_rel=vi_consistency_rel,
        block_resistive_loss_w=p_block,
        expected_power_w=p_expected,
    )

    l_eq = x / (2.0 * math.pi * freq) if freq > 0 else None
    l_flux = (flux_c / current).real if freq > 0 else None
    delta = float(ref["skin_depth_m"])
    return {
        "run_id": str(entry["run_id"]),
        "section_id": str(entry["section_id"]),
        "series": str(entry["series"]),
        "required": bool(entry.get("required", False)),
        "level_label": str(entry["level_label"]),
        "copper_level_index": int(entry["copper_level_index"]),
        "copper_levels_total": int(entry["copper_levels_total"]),
        "is_coarsest": bool(entry["is_coarsest"]),
        "is_finest_copper": bool(entry["is_finest_copper"]),
        "paired_baseline_run_id": entry.get("paired_baseline_run_id"),
        "width_mm": float(entry["width_mm"]),
        "thickness_mm": float(entry["thickness_mm"]),
        "frequency_khz": float(entry["frequency_khz"]),
        "frequency_hz": freq,
        "width_m": float(entry["width_m"]),
        "thickness_m": float(entry["thickness_m"]),
        "solved": True,
        "mesh_copper_mm": mesh_mm,
        "mesh_air_mm": float(rec.get("mesh_air_mm", spec.mesh_air_m * 1e3)),
        "mesh": {"nodes": int(rec["mesh"]["nodes"]), "elements": int(rec["mesh"]["elements"])},
        "skin_depth_m": delta,
        "penetration_ratio_delta": float(ref["penetration_ratio_delta"]),
        "mesh_over_skin_depth": (mesh_mm * 1e-3) / delta,
        "air_mesh_over_skin_depth": (air_mm * 1e-3) / delta,
        "elements_across_thickness": float(entry["thickness_mm"]) / mesh_mm,
        "r_dc_ohm": r_dc,
        "r_dc_basis": "analytic 0 Hz: rho*depth/(w*t); R_ac/R_dc is independent of extrusion depth in 2-D",
        "r_ac_ohm": r_ac,
        "x_ohm": x,
        "r_ac_over_r_dc": float(f_r_femm),
        "circuit_excitation": {
            "circuit_name": spec.circuit_name,
            "connection": "series",
            "turns": 1,
            "prescribed_current_peak_a": i_set,
        },
        "circuit": {
            "current": _pair(current),
            "voltage": _pair(voltage),
            "flux_linkage": _pair(flux_c),
        },
        "impedance": {
            "re_ohm": r_ac,
            "im_ohm": x,
            "magnitude_ohm": float(abs(z)),
            "phase_deg": float(math.degrees(cmath.phase(z))),
            "equivalent_inductance_from_X_h": None if l_eq is None else float(l_eq),
            "equivalent_inductance_from_flux_h": None if l_flux is None else float(l_flux),
        },
        "losses": {
            "resistive_loss_block_integral_w": p_block,
            "expected_power_from_circuit_w": float(p_expected),
            "total_loss_block_integral_w": float(rec["losses"]["total_loss_block_integral_w"]),
            "magnetic_energy_block_integral_j": float(rec["losses"]["magnetic_energy_block_integral_j"]),
            "block_total_current": _pair(block_current),
            "copper_area_m2": float(rec["losses"]["copper_area_m2"]),
            "aj_block_integral": _pair(rec["losses"]["aj_block_integral"]) if isinstance(rec["losses"].get("aj_block_integral"), Mapping) else None,
            "power_basis": "time-average 0.5*Re(V*I*) for peak-current excitation; block integral type 4",
        },
        "one_d": {
            "frequency_hz": float(ref["frequency_hz"]),
            "skin_depth_m": float(ref["skin_depth_m"]),
            "penetration_ratio_delta": float(ref["penetration_ratio_delta"]),
            "f_r_symmetric_slab": float(ref["f_r_symmetric_slab"]),
            "f_r_symmetric_slab_layer_solver": float(ref["f_r_symmetric_slab_layer_solver"]),
            "f_r_dowell_m1": float(ref["f_r_dowell_m1"]),
            "f_r_femm_2d": float(f_r_femm),
            "rel_diff_vs_symmetric_slab": float(dev["rel_diff_vs_symmetric_slab"]),
            "rel_diff_vs_dowell_m1": float(dev["rel_diff_vs_dowell_m1"]),
            "between_1d_brackets": bool(dev["between_1d_brackets"]),
        },
        "checks": {
            "kcl_current_residual_rel": float(kcl_current),
            "kcl_block_current_residual_rel": float(kcl_block),
            "power_identity_rel": float(power_rel),
            "complex_vi_consistency_rel": float(vi_consistency_rel),
            "block_resistive_loss_w": p_block,
            "expected_power_from_circuit_w": float(p_expected),
            "limits": {
                "kcl_current_rel": KCL_LIMIT,
                "kcl_block_current_rel": BLOCK_KCL_LIMIT,
                "power_identity_rel": POWER_LIMIT,
                "complex_vi_consistency_rel": VI_CONSISTENCY_LIMIT,
            },
            **checks_flags,
        },
        "raw_files": [],
        "timings_s": {
            "setup": float(rec["timings_s"]["setup"]),
            "solve": float(rec["timings_s"]["solve"]),
            "total": float(rec["timings_s"]["total"]),
        },
        "error": None,
    }


def failed_level_record(entry: Mapping[str, Any], stage: str, message: str) -> dict[str, Any]:
    """Recorded failed run (never silently dropped); numeric fields stay null."""
    return {
        "run_id": str(entry["run_id"]),
        "section_id": str(entry["section_id"]),
        "series": str(entry["series"]),
        "required": bool(entry.get("required", False)),
        "level_label": str(entry["level_label"]),
        "copper_level_index": int(entry["copper_level_index"]),
        "copper_levels_total": int(entry["copper_levels_total"]),
        "is_coarsest": bool(entry["is_coarsest"]),
        "is_finest_copper": bool(entry["is_finest_copper"]),
        "paired_baseline_run_id": entry.get("paired_baseline_run_id"),
        "width_mm": float(entry["width_mm"]),
        "thickness_mm": float(entry["thickness_mm"]),
        "frequency_khz": float(entry["frequency_khz"]),
        "frequency_hz": float(entry["frequency_hz"]),
        "solved": False,
        "mesh_copper_mm": float(entry["mesh_copper_mm"]),
        "mesh_air_mm": float(entry["mesh_air_mm"]),
        "mesh": None,
        "r_dc_ohm": None,
        "r_ac_ohm": None,
        "x_ohm": None,
        "r_ac_over_r_dc": None,
        "circuit": None,
        "impedance": None,
        "losses": None,
        "one_d": None,
        "checks": None,
        "raw_files": [],
        "timings_s": None,
        "error": {"stage": str(stage), "message": str(message)},
    }


def _is_valid_level(rec: Mapping[str, Any] | None) -> bool:
    """Solved level whose gating checks passed and whose mesh/R_ac fields are usable."""
    if not isinstance(rec, Mapping) or rec.get("solved") is not True:
        return False
    checks = rec.get("checks") or {}
    if not isinstance(checks, Mapping) or checks.get("passed") is not True:
        return False
    mesh = rec.get("mesh") or {}
    if not isinstance(mesh, Mapping):
        return False
    nodes, elems = mesh.get("nodes"), mesh.get("elements")
    if not (isinstance(nodes, int) and isinstance(elems, int) and nodes > 0 and elems > 0):
        return False
    mesh_mm = rec.get("mesh_copper_mm")
    r_ac = rec.get("r_ac_ohm")
    if not (isinstance(mesh_mm, (int, float)) and math.isfinite(mesh_mm) and mesh_mm > 0):
        return False
    if not (isinstance(r_ac, (int, float)) and math.isfinite(r_ac) and r_ac > 0):
        return False
    return True


def analyze_copper_series(
    level_records: Sequence[Mapping[str, Any]],
    *,
    threshold_rel: float = CONVERGENCE_TOL_REL,
    min_levels: int = MIN_LEVELS,
    planned_levels: int | None = None,
) -> dict[str, Any]:
    """Pure copper-mesh convergence analysis of one section's recorded copper levels."""
    if not (isinstance(threshold_rel, (int, float)) and math.isfinite(threshold_rel) and threshold_rel > 0):
        raise ValueError(f"threshold_rel must be positive and finite, got {threshold_rel!r}")
    if not (isinstance(min_levels, int) and min_levels >= 2):
        raise ValueError(f"min_levels must be an integer >= 2, got {min_levels!r}")
    records = list(level_records or [])
    valid = [r for r in records if _is_valid_level(r)]
    # coarse -> fine = strictly decreasing copper mesh size
    valid.sort(key=lambda r: -float(r["mesh_copper_mm"]))
    meshes = [float(r["mesh_copper_mm"]) for r in valid]
    if len(set(meshes)) != len(meshes):
        raise ValueError(f"duplicate copper mesh sizes among valid levels: {meshes!r}")

    relative_changes: list[dict[str, Any]] = []
    for coarse, fine in zip(valid, valid[1:]):
        mc, mf = float(coarse["mesh_copper_mm"]), float(fine["mesh_copper_mm"])
        rc, rf = float(coarse["r_ac_ohm"]), float(fine["r_ac_ohm"])
        nc, nf = int(coarse["mesh"]["nodes"]), int(fine["mesh"]["nodes"])
        ec, ef = int(coarse["mesh"]["elements"]), int(fine["mesh"]["elements"])
        relative_changes.append(
            {
                "from_mesh_mm": mc,
                "to_mesh_mm": mf,
                "from_nodes": nc,
                "to_nodes": nf,
                "from_elements": ec,
                "to_elements": ef,
                "nodes_ratio": nf / nc,
                "elements_ratio": ef / ec,
                "from_r_ac_ohm": rc,
                "to_r_ac_ohm": rf,
                "from_r_ac_over_r_dc": float(coarse["r_ac_over_r_dc"]),
                "to_r_ac_over_r_dc": float(fine["r_ac_over_r_dc"]),
                "abs_rel_change": abs(rf - rc) / abs(rf),
                "signed_rel_change": (rf - rc) / abs(rf),
                "mesh_grown": bool(nf > nc and ef > ec),
            }
        )

    pairs_checked = len(relative_changes)
    pairs_grown = sum(1 for c in relative_changes if c["mesh_grown"])
    nodes_strictly_increasing = bool(pairs_checked > 0 and all(c["to_nodes"] > c["from_nodes"] for c in relative_changes))
    elements_strictly_increasing = bool(
        pairs_checked > 0 and all(c["to_elements"] > c["from_elements"] for c in relative_changes)
    )
    all_pairs_grown = bool(pairs_checked > 0 and pairs_grown == pairs_checked)
    mesh_refinement_effective = bool(
        len(valid) >= min_levels and pairs_checked >= min_levels - 1 and all_pairs_grown
    )

    finest_two: dict[str, Any] | None = None
    if len(valid) >= 2:
        coarse, fine = valid[-2], valid[-1]
        rc, rf = float(coarse["r_ac_ohm"]), float(fine["r_ac_ohm"])
        abs_rel = abs(rf - rc) / abs(rf)
        finest_two = {
            "from_mesh_mm": float(coarse["mesh_copper_mm"]),
            "to_mesh_mm": float(fine["mesh_copper_mm"]),
            "from_nodes": int(coarse["mesh"]["nodes"]),
            "to_nodes": int(fine["mesh"]["nodes"]),
            "from_elements": int(coarse["mesh"]["elements"]),
            "to_elements": int(fine["mesh"]["elements"]),
            "from_r_ac_ohm": rc,
            "to_r_ac_ohm": rf,
            "from_r_ac_over_r_dc": float(coarse["r_ac_over_r_dc"]),
            "to_r_ac_over_r_dc": float(fine["r_ac_over_r_dc"]),
            "abs_rel_change": abs_rel,
            "signed_rel_change": (rf - rc) / abs(rf),
            "threshold_rel": float(threshold_rel),
            "meets_threshold": bool(abs_rel <= float(threshold_rel)),
        }

    all_recorded_valid = bool(records) and len(valid) == len(records)
    converged = bool(
        all_recorded_valid
        and mesh_refinement_effective
        and finest_two is not None
        and finest_two["meets_threshold"]
    )
    return {
        "levels_planned": int(planned_levels) if planned_levels is not None else len(records),
        "levels_recorded": len(records),
        "levels_solved": sum(1 for r in records if isinstance(r, Mapping) and r.get("solved") is True),
        "levels_valid": len(valid),
        "all_recorded_levels_valid": all_recorded_valid,
        "mesh_copper_levels_valid_mm": meshes,
        "relative_changes": relative_changes,
        "mesh_growth": {
            "pairs_checked": pairs_checked,
            "pairs_grown": pairs_grown,
            "nodes_strictly_increasing": nodes_strictly_increasing,
            "elements_strictly_increasing": elements_strictly_increasing,
            "all_pairs_grown": all_pairs_grown,
        },
        "mesh_refinement_effective": mesh_refinement_effective,
        "finest_two": finest_two,
        "converged": converged,
        "criteria": {
            "threshold_rel": float(threshold_rel),
            "min_levels": int(min_levels),
            "change_definition": "abs(R_ac(fine) - R_ac(coarse)) / abs(R_ac(fine)) for adjacent coarse->fine copper mesh levels",
            "mesh_refinement_effective_rule": ">=min_levels valid levels AND nodes and elements strictly increase for every adjacent coarse->fine pair",
            "converged_rule": CONVERGENCE_RULE,
        },
    }


def analyze_air_pair(
    baseline: Mapping[str, Any] | None,
    air_fine: Mapping[str, Any] | None,
    *,
    threshold_rel: float = AIR_MESH_TOL_REL,
    section_id: str | None = None,
    copper_mesh_mm: float | None = None,
) -> dict[str, Any]:
    """Compare the 0.5 mm baseline air mesh with a finer air mesh at the same copper mesh (pure)."""
    if not (isinstance(threshold_rel, (int, float)) and math.isfinite(threshold_rel) and threshold_rel > 0):
        raise ValueError(f"threshold_rel must be positive and finite, got {threshold_rel!r}")
    sid = section_id if section_id is not None else (air_fine or baseline or {}).get("section_id")
    mc = copper_mesh_mm if copper_mesh_mm is not None else (air_fine or baseline or {}).get("mesh_copper_mm")
    if not _is_valid_level(baseline) or not _is_valid_level(air_fine):
        return {
            "available": False,
            "section_id": sid,
            "copper_mesh_mm": None if mc is None else float(mc),
            "meets_tolerance": False,
            "error": "baseline and/or air-refined run missing or invalid",
        }
    b, f = baseline, air_fine
    if str(b["section_id"]) != str(f["section_id"]):
        raise ValueError("air sensitivity pair must share the same section_id")
    if abs(float(b["mesh_copper_mm"]) - float(f["mesh_copper_mm"])) > 1e-9:
        raise ValueError("air sensitivity pair must share the same copper mesh size")
    air_base, air_fine_mm = float(b["mesh_air_mm"]), float(f["mesh_air_mm"])
    if not (air_fine_mm < air_base):
        raise ValueError(f"air-fine mesh {air_fine_mm!r} mm must be finer than baseline {air_base!r} mm")
    r_b, r_f = float(b["r_ac_ohm"]), float(f["r_ac_ohm"])
    nc, nf = int(b["mesh"]["nodes"]), int(f["mesh"]["nodes"])
    ec, ef = int(b["mesh"]["elements"]), int(f["mesh"]["elements"])
    rel = abs(r_f - r_b) / abs(r_f)
    return {
        "available": True,
        "section_id": str(f["section_id"]),
        "copper_mesh_mm": float(f["mesh_copper_mm"]),
        "air_mesh_coarse_mm": air_base,
        "air_mesh_fine_mm": air_fine_mm,
        "baseline_run_id": str(b["run_id"]),
        "air_refined_run_id": str(f["run_id"]),
        "baseline_nodes": nc,
        "air_refined_nodes": nf,
        "baseline_elements": ec,
        "air_refined_elements": ef,
        "nodes_ratio": nf / nc,
        "elements_ratio": ef / ec,
        "mesh_grown": bool(nf > nc and ef > ec),
        "r_ac_baseline_ohm": r_b,
        "r_ac_air_refined_ohm": r_f,
        "r_ac_over_r_dc_baseline": float(b["r_ac_over_r_dc"]),
        "r_ac_over_r_dc_air_refined": float(f["r_ac_over_r_dc"]),
        "relative_difference": float(rel),
        "signed_relative_difference": float((r_f - r_b) / abs(r_f)),
        "tolerance": float(threshold_rel),
        "meets_tolerance": bool(rel <= float(threshold_rel)),
        "note": (
            "supporting air-mesh check only (copper mesh fixed at the finest level): relative difference "
            "|R_ac(air-fine) - R_ac(air-baseline)| / |R_ac(air-fine)|; not part of the copper convergence criterion"
        ),
    }


def overlap_with_v016(
    cases: Sequence[Mapping[str, Any]],
    v016_path: str | Path = V016_JSON,
    *,
    plan_ids: Sequence[str] | None = None,
    rel_tol: float = OVERLAP_REL_TOL,
) -> dict[str, Any]:
    """Read-only overlap / reproducibility check of repeated 1 MHz runs against foil_1mhz_v016.json."""
    p = Path(v016_path)
    if not p.exists():
        return {"available": False, "note": f"V0.1.6 probe artifact not found: {p.name}"}
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        v016_cases = [c for c in d.get("cases", []) if c.get("solved") is True]
        v016_by_id = {str(c["run_id"]): c for c in v016_cases}
        v016_1mhz_ids = sorted(
            str(c["run_id"]) for c in v016_cases if abs(float(c.get("frequency_khz", 0.0)) - 1000.0) <= 1e-9
        )
        base_cases = [
            c for c in cases
            if c.get("series") == "copper" and c.get("solved") is True and "_ma" not in str(c["run_id"])
        ]
        if plan_ids is not None:
            planned_baseline = {str(i) for i in plan_ids}
        else:
            planned_baseline = {str(c["run_id"]) for c in base_cases}
        expected_ids = sorted(i for i in v016_1mhz_ids if i in planned_baseline)
        comparisons: list[dict[str, Any]] = []
        for c in base_cases:
            rid = str(c["run_id"])
            v = v016_by_id.get(rid)
            if v is None:
                continue
            r_new, r_old = float(c["r_ac_ohm"]), float(v["r_ac_ohm"])
            x_new, x_old = float(c["x_ohm"]), float(v["x_ohm"])
            fr_new, fr_old = float(c["r_ac_over_r_dc"]), float(v["r_ac_over_r_dc"])
            r_rel = (r_new - r_old) / r_old
            x_rel = (x_new - x_old) / x_old
            fr_rel = (fr_new - fr_old) / fr_old
            nodes_new, nodes_old = int(c["mesh"]["nodes"]), int(v["mesh"]["nodes"])
            elems_new, elems_old = int(c["mesh"]["elements"]), int(v["mesh"]["elements"])
            nodes_match = bool(nodes_new == nodes_old)
            elems_match = bool(elems_new == elems_old)
            r_ok = bool(abs(r_rel) <= float(rel_tol))
            x_ok = bool(abs(x_rel) <= float(rel_tol))
            fr_ok = bool(abs(fr_rel) <= float(rel_tol))
            numeric_match = bool(r_ok and x_ok and fr_ok)
            comparisons.append(
                {
                    "run_id": rid,
                    "section_id": str(c["section_id"]),
                    "mesh_copper_mm": float(c["mesh_copper_mm"]),
                    "mesh_air_mm": float(c["mesh_air_mm"]),
                    "r_ac_v017_ohm": r_new,
                    "r_ac_v016_ohm": r_old,
                    "r_ac_rel_diff": float(r_rel),
                    "x_v017_ohm": x_new,
                    "x_v016_ohm": x_old,
                    "x_rel_diff": float(x_rel),
                    "r_ac_over_r_dc_v017": fr_new,
                    "r_ac_over_r_dc_v016": fr_old,
                    "r_ac_over_r_dc_rel_diff": float(fr_rel),
                    "p_block_v017_w": float(c["losses"]["resistive_loss_block_integral_w"]),
                    "p_block_v016_w": float(v["losses"]["resistive_loss_block_integral_w"]),
                    "nodes_v017": nodes_new,
                    "nodes_v016": nodes_old,
                    "elements_v017": elems_new,
                    "elements_v016": elems_old,
                    "nodes_match": nodes_match,
                    "elements_match": elems_match,
                    "mesh_counts_match": bool(nodes_match and elems_match),
                    "r_ac_within_tol": r_ok,
                    "x_within_tol": x_ok,
                    "r_ac_over_r_dc_within_tol": fr_ok,
                    "numeric_match": numeric_match,
                    "exact_numeric_match": bool(r_new == r_old and x_new == x_old and fr_new == fr_old),
                    "reproduced": bool(numeric_match and nodes_match and elems_match),
                }
            )
        present = {c["run_id"] for c in comparisons}
        missing_expected = [i for i in expected_ids if i not in present]
        all_expected_present = bool(expected_ids) and not missing_expected
        rel_diffs = [abs(c["r_ac_rel_diff"]) for c in comparisons] + [abs(c["x_rel_diff"]) for c in comparisons]
        return {
            "available": True,
            "v016_status": d.get("status"),
            "v016_1mhz_run_ids": v016_1mhz_ids,
            "v016_1mhz_run_ids_not_in_v017_plan": sorted(i for i in v016_1mhz_ids if i not in planned_baseline),
            "expected_overlap_run_ids": expected_ids,
            "missing_expected_run_ids": missing_expected,
            "matched_count": len(comparisons),
            "expected_count": len(expected_ids),
            "all_expected_present": all_expected_present,
            "comparisons": comparisons,
            "max_abs_rel_diff": max(rel_diffs) if rel_diffs else None,
            "max_abs_r_ac_rel_diff": max((abs(c["r_ac_rel_diff"]) for c in comparisons), default=None),
            "all_mesh_counts_match": bool(comparisons) and all(c["mesh_counts_match"] for c in comparisons),
            "all_reproduced": bool(all_expected_present and all(c["reproduced"] for c in comparisons)),
            "rel_tol": float(rel_tol),
            "note": (
                "same section/frequency/copper-mesh/0.5-mm-air-mesh as V0.1.6: checks that the reused ac_probe model "
                "reproduces V0.1.6 R_ac, X, R_ac/R_dc (rel tol 1e-9) and node/element counts exactly; "
                "read-only comparison, not a convergence proof"
            ),
        }
    except Exception as exc:  # pragma: no cover - defensive
        return {"available": False, "error": f"{type(exc).__name__}: {exc}"}


def overlap_gating_ok(overlap: Mapping[str, Any]) -> bool:
    return bool(
        overlap.get("available") is True
        and overlap.get("all_expected_present") is True
        and overlap.get("all_reproduced") is True
    )


def summarize_study(
    cases: Sequence[Mapping[str, Any]],
    plan: Sequence[Mapping[str, Any]],
    sections_meta: Sequence[Mapping[str, Any]],
    overlap: Mapping[str, Any],
    *,
    config: StudyConfig,
    skipped_runs: Sequence[Mapping[str, Any]] = (),
    raw_cleanup: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Aggregate counts, per-section convergence, checks, air sensitivity and timings (pure)."""
    copper_cases = [c for c in cases if c.get("series") == "copper"]
    solved = [c for c in cases if c.get("solved") is True]
    passed = [c for c in solved if (c.get("checks") or {}).get("passed") is True]
    by_id = {str(c["run_id"]): c for c in cases}
    required_ids = [str(p["run_id"]) for p in plan if p.get("required")]
    supporting_ids = [str(p["run_id"]) for p in plan if not p.get("required")]
    required_present = [rid for rid in required_ids if rid in by_id and by_id[rid].get("solved") is True]
    required_passed = [
        rid for rid in required_ids if rid in by_id and (by_id[rid].get("checks") or {}).get("passed") is True
    ]
    missing_required = [rid for rid in required_ids if rid not in by_id or by_id[rid].get("solved") is not True]

    def max_check(key: str) -> float | None:
        vals = []
        for c in solved:
            v = (c.get("checks") or {}).get(key)
            if isinstance(v, (int, float)) and math.isfinite(v):
                vals.append(float(v))
        return max(vals) if vals else None

    by_section: dict[str, Any] = {}
    for s in sections_meta:
        sid = str(s["section_id"])
        an = s.get("copper_analysis")
        if an is None:
            levels = [c for c in copper_cases if c.get("section_id") == sid]
            an = analyze_copper_series(levels, threshold_rel=config.convergence_tol_rel, min_levels=config.min_levels)
        valid = sorted(
            [c for c in copper_cases if c.get("section_id") == sid and _is_valid_level(c)],
            key=lambda r: -float(r["mesh_copper_mm"]),
        )
        ft = an.get("finest_two")
        by_section[sid] = {
            "levels_planned": int(an.get("levels_planned", len(valid))),
            "levels_recorded": int(an["levels_recorded"]),
            "levels_solved": int(an["levels_solved"]),
            "levels_valid": int(an["levels_valid"]),
            "copper_mesh_levels_mm": [float(r["mesh_copper_mm"]) for r in valid],
            "mesh_copper_levels_valid_mm": [float(v) for v in an["mesh_copper_levels_valid_mm"]],
            "nodes": [int(r["mesh"]["nodes"]) for r in valid],
            "elements": [int(r["mesh"]["elements"]) for r in valid],
            "r_ac_ohm": [float(r["r_ac_ohm"]) for r in valid],
            "x_ohm": [float(r["x_ohm"]) for r in valid],
            "r_ac_over_r_dc": [float(r["r_ac_over_r_dc"]) for r in valid],
            "adjacent_abs_rel_changes": [float(c["abs_rel_change"]) for c in an.get("relative_changes", [])],
            "adjacent_signed_rel_changes": [float(c["signed_rel_change"]) for c in an.get("relative_changes", [])],
            "finest_two_from_mesh_mm": None if ft is None else float(ft["from_mesh_mm"]),
            "finest_two_to_mesh_mm": None if ft is None else float(ft["to_mesh_mm"]),
            "finest_two_abs_rel_change": None if ft is None else float(ft["abs_rel_change"]),
            "finest_two_signed_rel_change": None if ft is None else float(ft["signed_rel_change"]),
            "meets_threshold": None if ft is None else bool(ft["meets_threshold"]),
            "mesh_refinement_effective": bool(an["mesh_refinement_effective"]),
            "converged": bool(an["converged"]),
        }

    air_planned = sum(len(s.air_mesh_sensitivity_mm) for s in config.sections)
    air_pairs = [dict(p) for s in sections_meta for p in (s.get("air_sensitivity") or [])]
    air_avail = [p for p in air_pairs if p.get("available") is True]
    air_all_available = bool(air_planned > 0 and len(air_avail) == air_planned)
    air_summary = {
        "pairs_planned": int(air_planned),
        "pairs_available": len(air_avail),
        "all_pairs_available": air_all_available,
        "max_relative_difference": max((float(p["relative_difference"]) for p in air_avail), default=None),
        "tolerance_rel": float(config.air_mesh_tol_rel),
        "all_available_within_tolerance": bool(
            air_all_available and all(p.get("meets_tolerance") is True for p in air_avail)
        ),
        "note": "optional supporting air-mesh check at the finest copper mesh for thin foils (0.5 vs 0.25 mm); not part of the copper convergence criterion",
    }

    def section_timing(sid: str) -> dict[str, float]:
        timed = [
            r for r in solved
            if r.get("section_id") == sid and isinstance(r.get("timings_s"), Mapping)
        ]
        return {
            "solve_s_sum": float(sum(float(r["timings_s"]["solve"]) for r in timed)),
            "run_total_s_sum": float(sum(float(r["timings_s"]["total"]) for r in timed)),
        }

    timed_all = [r for r in solved if isinstance(r.get("timings_s"), Mapping)]
    ft_vals = [by_section[k]["finest_two_abs_rel_change"] for k in by_section if by_section[k]["finest_two_abs_rel_change"] is not None]
    converged_count = sum(1 for k in by_section if by_section[k]["converged"])
    effective_count = sum(1 for k in by_section if by_section[k]["mesh_refinement_effective"])
    run_totals = [float(r["timings_s"]["total"]) for r in timed_all]
    return {
        "cases_planned": len(plan),
        "cases_recorded": len(cases),
        "cases_solved": len(solved),
        "cases_passed_checks": len(passed),
        "required_case_ids": required_ids,
        "required_cases_present": len(required_present),
        "required_cases_passed": len(required_passed),
        "missing_required_case_ids": missing_required,
        "supporting_case_ids": supporting_ids,
        "skipped_run_ids": [str(s["run_id"]) for s in skipped_runs],
        "sections": len(sections_meta),
        "sections_converged": converged_count,
        "sections_mesh_refinement_effective": effective_count,
        "all_sections_converged": bool(len(sections_meta) > 0 and converged_count == len(sections_meta)),
        "all_sections_mesh_refinement_effective": bool(
            len(sections_meta) > 0 and effective_count == len(sections_meta)
        ),
        "convergence_threshold_rel": float(config.convergence_tol_rel),
        "convergence_rule": CONVERGENCE_RULE,
        "max_finest_two_abs_rel_change": max(ft_vals) if ft_vals else None,
        "by_section": by_section,
        "checks": {
            "max_kcl_current_residual_rel": max_check("kcl_current_residual_rel"),
            "max_kcl_block_current_residual_rel": max_check("kcl_block_current_residual_rel"),
            "max_power_identity_rel": max_check("power_identity_rel"),
            "max_complex_vi_consistency_rel": max_check("complex_vi_consistency_rel"),
            "limits": {
                "kcl_current_rel": KCL_LIMIT,
                "kcl_block_current_rel": BLOCK_KCL_LIMIT,
                "power_identity_rel": POWER_LIMIT,
                "complex_vi_consistency_rel": VI_CONSISTENCY_LIMIT,
            },
            "all_solved_cases_passed": bool(len(solved) > 0 and len(passed) == len(solved)),
        },
        "air_sensitivity": air_summary,
        "overlap_v016": {
            "available": bool(overlap.get("available")),
            "matched_count": overlap.get("matched_count"),
            "expected_count": overlap.get("expected_count"),
            "all_expected_present": overlap.get("all_expected_present"),
            "all_reproduced": overlap.get("all_reproduced"),
            "all_mesh_counts_match": overlap.get("all_mesh_counts_match"),
            "max_abs_rel_diff": overlap.get("max_abs_rel_diff"),
        },
        "timings_s": {
            "cases_solved": len(timed_all),
            "solve_s_sum": float(sum(float(r["timings_s"]["solve"]) for r in timed_all)),
            "run_total_s_sum": float(sum(float(r["timings_s"]["total"]) for r in timed_all)),
            "max_run_total_s": max(run_totals) if run_totals else None,
            "per_section": {str(s["section_id"]): section_timing(str(s["section_id"])) for s in sections_meta},
        },
        "skipped_runs": [dict(s) for s in skipped_runs],
        "raw_cleanup": dict(raw_cleanup) if raw_cleanup is not None else None,
    }


def classify_study_status(
    cases: Sequence[Mapping[str, Any]],
    plan: Sequence[Mapping[str, Any]],
    section_analyses: Sequence[Mapping[str, Any]],
    *,
    session_failed: bool = False,
    extra_checks: Mapping[str, bool] | None = None,
) -> str:
    """Three-state classification: VERIFIED_LIVE_AC_1MHZ_MESH / FAILED / UNVERIFIED."""
    if session_failed:
        return STATUS_UNVERIFIED
    if not cases:
        return STATUS_UNVERIFIED
    for c in cases:
        if not isinstance(c, Mapping) or c.get("solved") is not True:
            return STATUS_FAILED
        if (c.get("checks") or {}).get("passed") is not True:
            return STATUS_FAILED
    by_id = {str(c["run_id"]): c for c in cases}
    required_ids = [str(p["run_id"]) for p in plan if p.get("required")]
    missing_required = [rid for rid in required_ids if rid not in by_id]
    if missing_required:
        return STATUS_UNVERIFIED
    if not section_analyses:
        return STATUS_UNVERIFIED
    for a in section_analyses:
        if a.get("converged") is not True:
            return STATUS_FAILED
    if extra_checks and not all(bool(v) for v in extra_checks.values()):
        return STATUS_FAILED
    return STATUS_VERIFIED


def _limitations(config: StudyConfig) -> list[str]:
    level_txt = "; ".join(
        f"{s.section_id}: " + " / ".join(f"{float(v):g}" for v in s.copper_mesh_levels_mm) + " mm"
        for s in config.sections
    )
    return [
        "2-D planar extrusion (depth = %.3f m) of one isolated rectangular foil; no 3-D terminations, vias, leads, core or end effects."
        % config.depth_m,
        "No magnetic core, no neighbouring turns/layers and no explicit return conductor; the A = 0 air-box boundary (%.0f mm x %.0f mm) closes the return flux, so winding-window proximity effect of a multi-layer transformer is not represented."
        % (2 * config.box_half_x_m * 1e3, 2 * config.box_half_y_m * 1e3),
        "Single series circuit with real prescribed peak current (%.1f A) at 1 MHz only; only the self impedance Re(V/I), Im(V/I) of this isolated extrusion is read." % config.current_peak_a,
        DEPTH_INVARIANCE_NOTE,
        "Copper mesh levels per section (%s): FEMM automesh (automesh=0, maximum element size) adapts locally, so node/element growth is not a uniform h-refinement ratio and no Richardson extrapolation or GCI is computed." % level_txt,
        "Copper convergence is judged only on the executed 1 MHz levels with the pre-registered practical criterion (finest-two |dR_ac|/R_ac <= %.2f%% and node/element growth at every adjacent pair); it is not a universal FEMM accuracy guarantee and says nothing about 3-D accuracy." % (config.convergence_tol_rel * 100.0),
        "Baseline air mesh is fixed at %.2f mm for the copper convergence series; the optional 0.5 vs 0.25 mm air-mesh sensitivity is checked only at the finest copper mesh of the thin sections (A, C) and is supporting evidence, not a joint copper+air convergence study." % config.mesh_air_mm,
        "Copper rho is fixed at the 20 degC value 1.724e-8 ohm*m; R_dc is the analytic 0 Hz value rho*depth/(w*t) (no separate 0 Hz FEMM anchor per level) and no thermal solve, temperature rise or temperature-dependent resistivity is modeled.",
        "Finite-width 2-D edge crowding is included, so R_ac/R_dc need not equal either infinite-width 1-D slab value; symmetric double-sided slab and Dowell m=1 factors are reference brackets only, not truth and not a gating condition.",
        "Section C (2.56 mm x 0.08 mm) is a single-foil same-width/same-thickness reference for Li 2026 only; it is not an 8-layer 8-turn winding and cannot validate the Li 2026 54.3 mOhm total winding AC resistance benchmark (which stays CURATED_NOT_REPRODUCED).",
        "Raw .fem/.ans files for every executed level were hashed and deleted; only the manifest in raw_cleanup (and each case's raw_files) is kept, so re-inspection needs a script rerun.",
        "L2_FEMM_2D_AC research probe only: NOT a production AC adapter, NOT surrogate training data and NOT_RELEASED for hardware.",
    ]


def _reference_sha(path: Path) -> str | None:
    return sha256_file(path) if path.exists() else None


def run_study(
    config: StudyConfig | None = None,
    *,
    out_path: str | Path = DEFAULT_OUT,
    md_path: str | Path = DEFAULT_MD,
    temp_root: str | Path = DEFAULT_TEMP_ROOT,
    write_artifacts: bool = True,
    v016_json_path: str | Path = V016_JSON,
    v016_md_path: str | Path = V016_MD,
    v013_json_path: str | Path = V013_JSON,
    v014_json_path: str | Path = V014_JSON,
) -> dict[str, Any]:
    """Run the real-FEMM 1 MHz mesh study, clean raw files and optionally write JSON + MD."""
    cfg = config or StudyConfig()
    started = datetime.now(timezone.utc)
    t_all = time.perf_counter()
    out_file, md_file = Path(out_path), Path(md_path)
    tmp_root = Path(temp_root)
    if not str(tmp_root).isascii():
        raise ValueError(f"temp_root must be an ASCII path for FEMM, got {tmp_root}")

    plan = plan_runs(cfg)
    ref_paths = {
        "v016_json": Path(v016_json_path),
        "v016_md": Path(v016_md_path),
        "v013_probe_json": Path(v013_json_path),
        "v014_scan_json": Path(v014_json_path),
    }
    ref_labels = {
        "v016_json": "artifacts/data_factory/femm_ac_probe/foil_1mhz_v016.json",
        "v016_md": "artifacts/data_factory/femm_ac_probe/foil_1mhz_v016.md",
        "v013_probe_json": "artifacts/data_factory/femm_ac_probe/ac_magnetics_probe.json",
        "v014_scan_json": "artifacts/data_factory/femm_ac_probe/foil_scan_v014.json",
    }
    sha_before = {k: _reference_sha(p) for k, p in ref_paths.items()}
    env = femm_environment()
    try:
        pyfemm_version = importlib.metadata.version("pyfemm")
    except Exception:
        pyfemm_version = None

    tmp_root.mkdir(parents=True, exist_ok=True)
    preexisting = sorted(p.name for p in tmp_root.iterdir())
    run_dir = Path(tempfile.mkdtemp(prefix="run_", dir=str(tmp_root)))

    cases: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    session_error: str | None = None
    session_enter_s = 0.0
    cases_phase_s = 0.0

    if not env.get("available"):
        errors.append(
            {"stage": "environment", "run_id": None, "message": f"FEMM/pyfemm environment unavailable: {env.get('error')}"}
        )
        for entry in plan:
            skipped.append(
                {
                    "run_id": entry["run_id"],
                    "section_id": entry["section_id"],
                    "series": entry["series"],
                    "required": bool(entry["required"]),
                    "mesh_copper_mm": float(entry["mesh_copper_mm"]),
                    "mesh_air_mm": float(entry["mesh_air_mm"]),
                    "reason": "femm_environment_unavailable",
                }
            )
    else:
        try:
            t_enter = time.perf_counter()
            with FemmSession() as session:  # built-in cross-process lock held for the whole study
                session_enter_s = time.perf_counter() - t_enter
                t_cases = time.perf_counter()
                for entry in plan:
                    elapsed_cases = time.perf_counter() - t_cases
                    if cfg.time_budget_s is not None and elapsed_cases > float(cfg.time_budget_s):
                        skipped.append(
                            {
                                "run_id": entry["run_id"],
                                "section_id": entry["section_id"],
                                "series": entry["series"],
                                "required": bool(entry["required"]),
                                "mesh_copper_mm": float(entry["mesh_copper_mm"]),
                                "mesh_air_mm": float(entry["mesh_air_mm"]),
                                "reason": "time_budget_exceeded_before_start",
                                "elapsed_cases_s": float(elapsed_cases),
                            }
                        )
                        continue
                    spec = spec_for_run(cfg, entry)
                    try:
                        rec = simulate_ac_foil_case(
                            spec,
                            float(entry["frequency_hz"]),
                            run_dir,
                            session=session,
                            case_id=str(entry["run_id"]),
                            mesh_copper_m=float(entry["mesh_copper_mm"]) * 1e-3,
                        )
                    except FemmAcProbeError as exc:
                        cases.append(failed_level_record(entry, exc.stage, str(exc)))
                        errors.append({"stage": exc.stage, "run_id": exc.case_id, "message": str(exc)})
                        continue
                    except Exception as exc:  # unexpected real failure; recorded, never fabricated
                        cases.append(failed_level_record(entry, "unexpected", f"{type(exc).__name__}: {exc}"))
                        errors.append(
                            {"stage": "unexpected", "run_id": entry["run_id"], "message": f"{type(exc).__name__}: {exc}"}
                        )
                        continue
                    try:
                        cases.append(build_level_record(entry, rec, spec))
                    except Exception as exc:
                        cases.append(failed_level_record(entry, "record", f"{type(exc).__name__}: {exc}"))
                        errors.append(
                            {"stage": "record", "run_id": entry["run_id"], "message": f"{type(exc).__name__}: {exc}"}
                        )
                cases_phase_s = time.perf_counter() - t_cases
        except Exception as exc:  # FemmSession open/close failure (e.g. lock timeout)
            session_error = f"FemmSession failure: {type(exc).__name__}: {exc}"
            errors.append({"stage": "session", "run_id": None, "message": session_error})
            done_ids = {c["run_id"] for c in cases}
            skipped_ids = {s["run_id"] for s in skipped}
            for entry in plan:
                if entry["run_id"] not in done_ids and entry["run_id"] not in skipped_ids:
                    skipped.append(
                        {
                            "run_id": entry["run_id"],
                            "section_id": entry["section_id"],
                            "series": entry["series"],
                            "required": bool(entry["required"]),
                            "mesh_copper_mm": float(entry["mesh_copper_mm"]),
                            "mesh_air_mm": float(entry["mesh_air_mm"]),
                            "reason": "femm_session_unavailable",
                        }
                    )

    # ---- raw artifact manifest, per-case attachment and cleanup (always attempted) ----
    manifest = _collect_manifest(run_dir)
    for c in cases:
        rid = str(c["run_id"])
        c["raw_files"] = [e for e in manifest if e["name"] in (f"{rid}.fem", f"{rid}.ans")]
    cleanup = _cleanup_run_dir(run_dir, manifest)
    temp_root_removed = False
    if tmp_root.exists() and not any(tmp_root.iterdir()):
        try:
            tmp_root.rmdir()
            temp_root_removed = True
        except OSError:
            temp_root_removed = False
    raw_cleanup: dict[str, Any] = {
        "policy": "raw .fem/.ans written under an ASCII temp dir, hashed (SHA-256) and size-recorded per run, then deleted; only this manifest is kept",
        "temp_root": str(tmp_root),
        "run_dir": str(run_dir),
        "preexisting_entries_before_run": preexisting,
        "files": manifest,
        "file_count": int(cleanup["file_count"]),
        "total_bytes": int(cleanup["total_bytes"]),
        "all_deleted": bool(cleanup["all_deleted"]),
        "run_dir_exists_after_cleanup": bool(run_dir.exists()),
        "temp_root_removed": bool(temp_root_removed),
        "temp_dir_exists_after_cleanup": bool(tmp_root.exists()),
    }
    raw_cleanup["completed"] = bool(
        raw_cleanup["all_deleted"]
        and not raw_cleanup["run_dir_exists_after_cleanup"]
        and (not raw_cleanup["temp_dir_exists_after_cleanup"] or bool(preexisting))
    )
    raw_summary = {k: v for k, v in raw_cleanup.items() if k != "files"}

    # ---- per-section copper convergence + air sensitivity ----
    by_id = {str(c["run_id"]): c for c in cases}
    freq_hz = float(cfg.frequency_khz) * 1e3
    sections_meta: list[dict[str, Any]] = []
    for section in cfg.sections:
        base_entry = next(
            p for p in plan if p["section_id"] == section.section_id and p["series"] == "copper"
        )
        ref_spec = spec_for_run(cfg, base_entry)
        ref = ac_reference_factors(ref_spec, freq_hz)
        levels = [c for c in cases if c.get("section_id") == section.section_id and c.get("series") == "copper"]
        analysis = analyze_copper_series(
            levels,
            threshold_rel=cfg.convergence_tol_rel,
            min_levels=cfg.min_levels,
            planned_levels=len(section.copper_mesh_levels_mm),
        )
        finest_mesh = float(section.copper_levels[-1])
        base_air_id = run_id_for(section.section_id, cfg.frequency_khz, finest_mesh, float(cfg.mesh_air_mm))
        air_items: list[dict[str, Any]] = []
        for air_mm in section.air_sensitivities:
            air_id = run_id_for(section.section_id, cfg.frequency_khz, finest_mesh, float(air_mm))
            item = analyze_air_pair(
                by_id.get(base_air_id),
                by_id.get(air_id),
                threshold_rel=cfg.air_mesh_tol_rel,
                section_id=section.section_id,
                copper_mesh_mm=finest_mesh,
            )
            item["baseline_run_id"] = base_air_id
            item["air_refined_run_id"] = air_id
            item["target_air_mesh_mm"] = float(air_mm)
            air_items.append(item)
        sections_meta.append(
            {
                "section_id": section.section_id,
                "width_mm": float(section.width_mm),
                "thickness_mm": float(section.thickness_mm),
                "role": section.role,
                "r_dc_ohm": float(ref_spec.r_dc_analytic_ohm),
                "r_dc_basis": "analytic 0 Hz: rho*depth/(w*t); R_ac/R_dc is independent of extrusion depth in 2-D",
                "skin_depth_m": float(ref["skin_depth_m"]),
                "penetration_ratio_delta": float(ref["penetration_ratio_delta"]),
                "copper_mesh_levels_planned_mm": [float(v) for v in section.copper_levels],
                "mesh_air_mm": float(cfg.mesh_air_mm),
                "air_mesh_sensitivity_mm": [float(v) for v in section.air_sensitivities],
                "one_d_reference": {
                    "frequency_hz": freq_hz,
                    "skin_depth_m": float(ref["skin_depth_m"]),
                    "penetration_ratio_delta": float(ref["penetration_ratio_delta"]),
                    "f_r_symmetric_slab": float(ref["f_r_symmetric_slab"]),
                    "f_r_symmetric_slab_layer_solver": float(ref["f_r_symmetric_slab_layer_solver"]),
                    "f_r_dowell_m1": float(ref["f_r_dowell_m1"]),
                },
                "copper_analysis": analysis,
                "air_sensitivity": air_items,
            }
        )

    plan_copper_ids = [p["run_id"] for p in plan if p["series"] == "copper"]
    overlap = overlap_with_v016(cases, ref_paths["v016_json"], plan_ids=plan_copper_ids)
    limitations = _limitations(cfg)
    summary = summarize_study(
        cases,
        plan,
        sections_meta,
        overlap,
        config=cfg,
        skipped_runs=skipped,
        raw_cleanup=raw_summary,
    )

    air_planned = int(summary["air_sensitivity"]["pairs_planned"])
    air_all_avail = bool(summary["air_sensitivity"]["all_pairs_available"])
    extra_checks: dict[str, bool] = {
        "all_sections_converged": bool(summary["all_sections_converged"]),
        "all_sections_mesh_refinement_effective": bool(summary["all_sections_mesh_refinement_effective"]),
        "v016_overlap_reproduced": overlap_gating_ok(overlap),
    }
    if air_planned > 0 and air_all_avail:
        extra_checks["air_sensitivity_within_tolerance"] = bool(
            summary["air_sensitivity"]["all_available_within_tolerance"]
        )
    status = classify_study_status(
        cases,
        plan,
        [s["copper_analysis"] for s in sections_meta],
        session_failed=session_error is not None,
        extra_checks=extra_checks,
    )
    required_ids = summary["required_case_ids"]
    if not env.get("available"):
        rationale = (
            "No real FEMM AC run was possible (environment unavailable); only failure evidence is recorded, "
            "no 1 MHz mesh-convergence numbers are claimed."
        )
    elif status == STATUS_VERIFIED:
        parts = [
            f"Real FEMM 4.2 planar time-harmonic magnetics solved {summary['cases_solved']}/{len(plan)} planned run(s) "
            f"(required {summary['required_cases_passed']}/{len(required_ids)} passed; skipped={len(skipped)})",
            "every recorded run passed finite/non-negative, R_ac >= R_dc, prescribed-current KCL, block-current KCL, "
            "power identity and complex V-I consistency gating checks",
            f"all {summary['sections']} sections show effective copper-mesh refinement (nodes and elements strictly "
            f"increase at every adjacent coarse->fine pair) and finest-two R_ac change <= "
            f"{cfg.convergence_tol_rel * 100:g}% (max {summary['max_finest_two_abs_rel_change'] * 100:.3f}%)",
            f"V0.1.6 overlap reproduction {overlap.get('matched_count')}/{overlap.get('expected_count')} identical "
            f"(max |rel diff| {0.0 if overlap.get('max_abs_rel_diff') is None else overlap.get('max_abs_rel_diff'):.3e})",
        ]
        air_sum = summary["air_sensitivity"]
        if air_planned > 0 and air_all_avail:
            parts.append(
                f"optional air-mesh sensitivity (0.5 vs 0.25 mm) passed for {air_sum['pairs_available']}/{air_planned} "
                f"thin-foil pair(s) (max {air_sum['max_relative_difference'] * 100:.3f}%)"
            )
        elif air_planned > 0:
            parts.append(
                f"optional air-mesh sensitivity executed for {air_sum['pairs_available']}/{air_planned} thin-foil pair(s); "
                "unexecuted optional runs are recorded in skipped_runs"
            )
        rationale = "; ".join(parts) + (
            ". VERIFIED_LIVE_AC_1MHZ_MESH covers only this bounded 2-D single-foil 1 MHz mesh-convergence study; "
            "it is not 3-D accuracy, not Li 2026 total winding resistance, not a production AC adapter and not surrogate training data."
        )
        if skipped:
            rationale += " Some planned runs were skipped under the documented time-budget rule (see metadata.plan.skipped_runs)."
    elif status == STATUS_FAILED:
        bad_runs = [
            str(c["run_id"]) for c in cases
            if c.get("solved") is not True or (c.get("checks") or {}).get("passed") is not True
        ]
        not_conv = [str(s["section_id"]) for s in sections_meta if s["copper_analysis"]["converged"] is not True]
        not_eff = [
            str(s["section_id"]) for s in sections_meta
            if s["copper_analysis"]["mesh_refinement_effective"] is not True
        ]
        failed_extra = [k for k, v in extra_checks.items() if not v]
        parts: list[str] = []
        if bad_runs:
            parts.append("failed/unsolved runs: " + ", ".join(bad_runs))
        if not_conv:
            parts.append("sections not converged at the pre-registered criterion: " + ", ".join(not_conv))
        if not_eff and not not_conv:
            parts.append("mesh refinement not effective: " + ", ".join(not_eff))
        if failed_extra:
            parts.append("failed checks: " + ", ".join(failed_extra))
        rationale = "Real FEMM runs completed but gating/convergence expectations were not met: " + "; ".join(parts)
    else:
        rationale = (
            "The real FEMM study is incomplete or the session could not run (missing required runs or session error); "
            "see errors/skipped_runs and required_case_ids; no missing numbers are claimed."
        )

    sha_after = {k: _reference_sha(p) for k, p in ref_paths.items()}
    reference_artifacts: dict[str, Any] = {}
    for k in ref_paths:
        reference_artifacts[k] = {
            "path": ref_labels[k],
            "read_only": True,
            "sha256_before": sha_before.get(k),
            "sha256_after": sha_after.get(k),
            "unchanged": bool(sha_before.get(k) is not None and sha_before.get(k) == sha_after.get(k)),
        }
    reference_artifacts["v016_json"]["overlap_check"] = overlap
    reference_artifacts["v016_json"]["note"] = (
        "V0.1.6 1 MHz probe artifact is kept unmodified and only read for provenance and overlap/reproduction checks."
    )

    settings_meta = cfg.to_metadata()
    result: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "study_id": STUDY_ID,
        "kind": KIND,
        "status": status,
        "status_meaning": {
            STATUS_VERIFIED: (
                "all required 1 MHz copper-mesh runs solved in real FEMM and passed per-level gating checks; every "
                "section's copper mesh grew (nodes and elements) at every adjacent coarse->fine pair with >=3 valid "
                "levels and finest-two |dR_ac|/R_ac <= 1%; repeated V0.1.6 overlap runs reproduced R_ac/X and "
                "node/element counts; executed air-mesh sensitivity pairs passed"
            ),
            STATUS_FAILED: (
                "real FEMM runs completed but at least one recorded run failed a gating check, a section did not meet "
                "the mesh-growth / finest-two convergence criterion, an overlap reproduction failed, or an executed "
                "air-mesh check failed (see summary/errors/sections)"
            ),
            STATUS_UNVERIFIED: (
                "FEMM/pyfemm unavailable, session failed, or required copper-mesh runs missing (e.g. time budget); "
                "missing numbers are not claimed"
            ),
        },
        "timestamps_utc": {"started": started.isoformat(), "finished": None, "elapsed_s": None},
        "metadata": {
            "solver": {
                "name": "FEMM 4.2 22Oct2023 (fkern magnetics, time-harmonic planar)",
                "interface": "pyfemm mi_*/mo_* via ac_probe.simulate_ac_foil_case inside one planarmag.solvers.femm.adapter.FemmSession (built-in cross-process lock + ASCII staging)",
                "femm_environment": env,
                "pyfemm_version": pyfemm_version,
                "tier_tag": "L2_FEMM_2D_AC_1MHZ_MESH_V017",
                "model_scope": "2-D planar time-harmonic magnetics with eddy currents; one isolated solid copper foil per run in a series circuit; copper block mesh refined, baseline air mesh fixed",
                "reused_api": {
                    "FemmAcFoilSpec": "planarmag.solvers.femm.ac_probe",
                    "simulate_ac_foil_case": "planarmag.solvers.femm.ac_probe",
                    "ac_reference_factors": "planarmag.solvers.femm.ac_probe",
                },
            },
            "model": {
                "settings": settings_meta,
                "geometry_mm": {
                    "foil_center_mm": [0.0, 0.0],
                    "air_box_half_x_mm": float(cfg.box_half_x_m * 1e3),
                    "air_box_half_y_mm": float(cfg.box_half_y_m * 1e3),
                    "air_box_full_mm": [float(2 * cfg.box_half_x_m * 1e3), float(2 * cfg.box_half_y_m * 1e3)],
                    "depth_into_page_mm": float(cfg.depth_m * 1e3),
                    "outer_boundary": "A = 0 on all four box sides (Prescribed A, A0=0)",
                },
                "material": {
                    "rho_ohm_m": float(cfg.rho_ohm_m),
                    "sigma_s_per_m": 1.0 / float(cfg.rho_ohm_m),
                    "sigma_ms_per_m": 1.0 / float(cfg.rho_ohm_m) / 1e6,
                    "mu_r": float(cfg.mu_r),
                    "temperature_c": float(cfg.temperature_c),
                    "note": "copper rho fixed at the 20 degC constant; FEMM Cduct is passed in MS/m",
                },
                "excitation": {
                    "circuit_name": cfg.circuit_name,
                    "connection": "series",
                    "turns": 1,
                    "current_peak_a": float(cfg.current_peak_a),
                    "convention": "real peak current; complex phasor V/I read back; mo_blockintegral(4) is time-average loss 0.5*Re(V*I*)",
                },
                "solver_settings": {
                    "precision": float(cfg.precision),
                    "min_angle_deg": float(cfg.min_angle_deg),
                    "acsolver": int(cfg.acsolver),
                    "units": "millimeters",
                    "problem_type": "planar",
                    "frequency_hz": float(cfg.frequency_khz) * 1e3,
                },
                "r_dc_basis": "analytic 0 Hz: rho_ohm_m * depth_m / (width_m * thickness_m)",
                "depth_invariance_note": DEPTH_INVARIANCE_NOTE,
                "mesh": {
                    "copper_mesh_levels_by_section_mm": {
                        s.section_id: [float(v) for v in s.copper_levels] for s in cfg.sections
                    },
                    "copper_mesh_levels_order": "coarse -> fine (strictly decreasing maximum copper block element size)",
                    "air_mesh_baseline_mm": float(cfg.mesh_air_mm),
                    "air_mesh_sensitivity_by_section_mm": {
                        s.section_id: [float(v) for v in s.air_sensitivities] for s in cfg.sections
                    },
                    "rule": (
                        "copper block max element size varies over the listed coarse->fine levels (automesh=0); "
                        "air mesh and air box are identical (0.5 mm) across the copper convergence series; the "
                        "optional air-mesh sensitivity runs refine only the air mesh (0.25 mm) at the finest copper mesh"
                    ),
                },
                "convergence_criterion": {
                    "threshold_rel": float(cfg.convergence_tol_rel),
                    "air_mesh_threshold_rel": float(cfg.air_mesh_tol_rel),
                    "min_levels": int(cfg.min_levels),
                    "pre_registered": True,
                    "change_definition": "abs(R_ac(fine) - R_ac(coarse)) / abs(R_ac(fine)) for adjacent coarse->fine copper mesh levels",
                    "mesh_refinement_effective_rule": ">=min_levels valid levels AND nodes and elements strictly increase for every adjacent coarse->fine pair",
                    "converged_rule": CONVERGENCE_RULE,
                    "air_mesh_rule": "at the finest copper mesh, abs(R_ac(air 0.25 mm) - R_ac(air 0.5 mm)) / abs(R_ac(air 0.25 mm)) <= air_mesh_threshold_rel",
                    "overlap_rule": "repeated V0.1.6 1 MHz run must match R_ac, X and R_ac/R_dc within rel tol 1e-9 and match node/element counts exactly",
                    "overlap_rel_tol": float(OVERLAP_REL_TOL),
                    "note": "thresholds fixed in the script before any V0.1.7 FEMM run; not tuned to the observed results",
                },
            },
            "plan": {
                "planned_run_count": len(plan),
                "planned_run_ids": [p["run_id"] for p in plan],
                "required_case_ids": required_ids,
                "supporting_case_ids": [p["run_id"] for p in plan if not p["required"]],
                "run_order": "copper levels first (section-major A -> C -> B, coarse -> fine), then optional thin-foil air-mesh sensitivity runs at the finest copper mesh",
                "planned_runs": [
                    {
                        "run_id": p["run_id"],
                        "section_id": p["section_id"],
                        "series": p["series"],
                        "required": p["required"],
                        "level_label": p["level_label"],
                        "copper_level_index": p["copper_level_index"],
                        "is_finest_copper": p["is_finest_copper"],
                        "paired_baseline_run_id": p["paired_baseline_run_id"],
                        "width_mm": p["width_mm"],
                        "thickness_mm": p["thickness_mm"],
                        "frequency_khz": p["frequency_khz"],
                        "mesh_copper_mm": p["mesh_copper_mm"],
                        "mesh_air_mm": p["mesh_air_mm"],
                        "skin_depth_m": p["skin_depth_m"],
                        "penetration_ratio_delta": p["penetration_ratio_delta"],
                        "mesh_over_skin_depth": p["mesh_over_skin_depth"],
                        "elements_across_thickness": p["elements_across_thickness"],
                    }
                    for p in plan
                ],
                "executed_run_ids": [c["run_id"] for c in cases],
                "skipped_runs": skipped,
                "reduced_due_to_time_budget": bool(skipped),
                "reduction_note": (
                    None
                    if not skipped
                    else (
                        f"{len(skipped)} of {len(plan)} planned run(s) were not executed "
                        f"(time_budget_s={cfg.time_budget_s}, measured from after the FEMM session is acquired; "
                        "see skipped_runs). No numbers are extrapolated for skipped runs."
                    )
                ),
            },
            "reference_artifacts": reference_artifacts,
        },
        "cases": cases,
        "sections": sections_meta,
        "summary": summary,
        "raw_cleanup": raw_cleanup,
        "errors": errors,
        "status_rationale": rationale,
        "limitations": limitations,
        "artifacts_written": {"json": None, "md": None},
        "timings_s": {
            "session_enter_s": float(session_enter_s),
            "cases_phase_s": float(cases_phase_s),
            "total_s": float(time.perf_counter() - t_all),
        },
    }

    finished = datetime.now(timezone.utc)
    result["timestamps_utc"]["finished"] = finished.isoformat()
    result["timestamps_utc"]["elapsed_s"] = float((finished - started).total_seconds())

    if write_artifacts:
        out_file.parent.mkdir(parents=True, exist_ok=True)
        md_file.parent.mkdir(parents=True, exist_ok=True)
        result["artifacts_written"] = {"json": str(out_file), "md": str(md_file)}
        write_json(out_file, result)
        write_text(md_file, render_markdown(result, json_path=out_file))
    return result


# ---------------------------------------------------------------------------
# Markdown rendering (strictly from the result dictionary)
# ---------------------------------------------------------------------------


def _fmt_opt(value: Any, fmt: str = ".6g") -> str:
    if value is None:
        return "-"
    if isinstance(value, (int, float)):
        if not math.isfinite(float(value)):
            return "-"
        return format(float(value), fmt)
    return str(value)


def _pct(value: Any, digits: int = 3) -> str:
    if value is None:
        return "-"
    return f"{float(value) * 100:+.{digits}f}%"


def _pct_abs(value: Any, digits: int = 3) -> str:
    if value is None:
        return "-"
    return f"{abs(float(value)) * 100:.{digits}f}%"


def _complex_cell(pair: Mapping[str, Any]) -> str:
    return f"{float(pair['re']):.6e} {'+' if float(pair['im']) >= 0 else '-'} j{abs(float(pair['im'])):.6e}"


def _mesh_list(levels: Sequence[float]) -> str:
    return " / ".join(f"{float(v):g}" for v in levels)


def render_markdown(result: Mapping[str, Any], *, json_path: str | Path | None = None) -> str:
    """Human-readable summary generated strictly from the result dictionary."""
    meta = result["metadata"]
    settings = meta["model"]["settings"]
    plan = meta["plan"]
    summary = result["summary"]
    raw = result["raw_cleanup"]
    cases = result["cases"]
    sections = result.get("sections", [])
    overlap = meta["reference_artifacts"]["v016_json"].get("overlap_check", {})
    lines: list[str] = []

    lines.append("# FEMM 2-D 交流单箔 1 MHz 多档铜网格收敛研究（V0.1.7）")
    lines.append("")
    lines.append(f"- **状态：`{result['status']}`** — {result['status_rationale']}")
    lines.append(
        f"- 生成时间（UTC）：`{result['timestamps_utc']['finished']}`；总耗时 {result['timestamps_utc']['elapsed_s']:.1f} s"
        f"（进入 FemmSession 等待锁 {result['timings_s']['session_enter_s']:.2f} s；case 阶段 {result['timings_s']['cases_phase_s']:.1f} s）"
    )
    lines.append(
        f"- 求解器：{meta['solver']['name']}；pyfemm `{meta['solver'].get('pyfemm_version')}`；经 `FemmSession` 内置跨进程锁调用（未手动重复加锁）"
    )
    lines.append(
        "- 物理口径：2-D planar 时谐磁问题（`newdocument(0)` + `mi_*`/`mo_*`，含涡流），单个孤立矩形铜箔，串联 1 匝、prescribed 1 A 峰值电流、复 V/I、`mo_blockintegral(4)` 时间平均损耗；"
        f"1 MHz、ρ = {settings['rho_ohm_m']:g} Ω·m、depth = {settings['depth_m']:g} m、空气盒 {settings['air_box_full_mm'][0]:g} mm × {settings['air_box_full_mm'][1]:g} mm、外边界 A = 0"
    )
    if json_path is not None:
        lines.append(f"- 数据：`{Path(json_path).name}`（同目录，小于 250 KB），本文件由其自动生成")
    lines.append("")
    lines.append("## 模型与设置")
    lines.append("")
    lines.append(
        f"- 材料：铜 μr = {settings['mu_r']:g}，ρ = {settings['rho_ohm_m']:g} Ω·m → σ = {settings['sigma_ms_per_m']:.5f} MS/m"
        "（`mi_addmaterial` 的 Cduct 单位 MS/m）；空气 σ = 0；温度固定 20 °C（无热求解）"
    )
    lines.append(
        f"- 激励与边界：串联电路 `{settings['circuit_name']}`（circuittype = 1），turns = 1，峰值电流 {settings['current_peak_a']:g} A（实数相量）；"
        f"空气盒 {settings['air_box_full_mm'][0]:g} mm × {settings['air_box_full_mm'][1]:g} mm（半尺寸 {settings['box_half_x_mm']:g} × {settings['box_half_y_mm']:g} mm），外边界 A = 0；"
        f"挤出深度 depth = {settings['depth_m']:g} m"
    )
    lines.append(
        f"- 求解设置：precision = {settings['precision']:g}，minangle = {settings['min_angle_deg']:g}°，acsolver = {settings['acsolver']}；"
        f"频率 {settings['frequency_khz']:g} kHz；基线空气网格 {settings['mesh_air_mm']:g} mm"
    )
    lines.append(f"- 深度口径：{meta['model']['depth_invariance_note']}")
    crit = meta["model"]["convergence_criterion"]
    lines.append(
        f"- 预注册收敛判据（求解前固定在脚本中）：每截面铜网格至少 {crit['min_levels']} 个有效档位、相邻由粗到细节点与单元数均严格增长（mesh_refinement_effective），"
        f"且最细两档 `|R_ac(finest) - R_ac(second_finest)| / |R_ac(finest)| <= {crit['threshold_rel'] * 100:g}%`；"
        f"空气网格敏感性（支撑项）阈值 {crit['air_mesh_threshold_rel'] * 100:g}%；与 V0.1.6 重叠点数值容差 {crit['overlap_rel_tol']:g}（节点/单元需完全一致）。"
    )
    lines.append("")
    lines.append("### 截面、铜网格档位与空气网格")
    lines.append("")
    lines.append("| section | 宽×厚 (mm) | δ (µm) | t/δ | 铜网格档位 coarse→fine (mm) | 每档 mesh/δ | 每档厚度单元数 | 基线空气网格 (mm) | 空气网格敏感性 (mm) |")
    lines.append("|---|---|---:|---:|---|---|---|---:|---|")
    for s in sections:
        levels = [float(v) for v in s["copper_mesh_levels_planned_mm"]]
        delta_um = float(s["skin_depth_m"]) * 1e6
        over_delta = " / ".join(f"{(v * 1e-3) / float(s['skin_depth_m']):.3f}" for v in levels)
        across = " / ".join(f"{float(s['thickness_mm']) / v:.2f}" for v in levels)
        air_s = _mesh_list(s["air_mesh_sensitivity_mm"]) if s["air_mesh_sensitivity_mm"] else "-"
        lines.append(
            f"| {s['section_id']} | {s['width_mm']:g} × {s['thickness_mm']:g} | {delta_um:.2f} | "
            f"{s['penetration_ratio_delta']:.3f} | {_mesh_list(levels)} | {over_delta} | {across} | "
            f"{s['mesh_air_mm']:g} | {air_s} |"
        )
    lines.append("")
    lines.append(
        "网格说明：1 MHz、20 °C 铜的 δ = 66.08 µm。铜网格按箔厚/δ 选择：薄箔（A/C）0.010/0.008/0.006 mm = 0.151/0.121/0.091 δ；"
        "厚箔（B）0.015/0.010/0.008/0.006 mm = 0.227/0.151/0.121/0.091 δ。基线空气网格 0.5 mm 固定用于铜收敛序列；"
        "薄箔最细铜网格（0.006 mm）另加一档 0.25 mm 空气网格（可选，支撑项）。0.010 mm 与 0.006 mm（B 另含 0.008 mm）为 V0.1.6 重叠点。"
    )
    lines.append("")
    lines.append("## 真实 FEMM 复电路读数（每档复 V/I、损耗、R_ac、耗时）")
    lines.append("")
    if cases:
        lines.append("| run_id | series | 铜网格 (mm) | 气网格 (mm) | 节点/单元 | I (A peak) | V (V) | 电阻损耗积分 (W) | R_ac=Re(V/I) (Ω) | X=Im(V/I) (Ω) | R_ac/R_dc | 耗时 setup/solve/total (s) |")
        lines.append("|---|---|---:|---:|---:|---|---|---:|---:|---:|---:|---|")
        for c in cases:
            if c.get("solved") is not True:
                lines.append(
                    f"| {c['run_id']} | {c['series']} | {c['mesh_copper_mm']:g} | {c['mesh_air_mm']:g} | - | - | - | - | - | - | - | - |"
                )
                continue
            t = c["timings_s"]
            lines.append(
                f"| {c['run_id']} | {c['series']} | {c['mesh_copper_mm']:g} | {c['mesh_air_mm']:g} | "
                f"{c['mesh']['nodes']}/{c['mesh']['elements']} | {_complex_cell(c['circuit']['current'])} | "
                f"{_complex_cell(c['circuit']['voltage'])} | {c['losses']['resistive_loss_block_integral_w']:.6e} | "
                f"{c['r_ac_ohm']:.6g} | {c['x_ohm']:.6g} | {c['r_ac_over_r_dc']:.4f} | "
                f"{t['setup']:.2f}/{t['solve']:.2f}/{t['total']:.2f} |"
            )
        lines.append("")
        lines.append(
            "约定：`mo_getcircuitproperties` 返回 `[I, V, flux]`（f > 0 为复相量）；`R_ac = Re(V/I)`，`X = Im(V/I)`；"
            "峰值 1 A 时 FEMM 电阻损耗块积分（类型 4）为时间平均损耗 `0.5·Re(V·I*)`。`R_dc = ρ·depth/(w·t)` 为 0 Hz 解析值；"
            "2-D 中 R_ac 与 R_dc 均正比于 depth，故 R_ac/R_dc 与深度无关；depth = 1 m 时 R_ac 数值即每米箔长欧姆数。"
        )
    else:
        lines.append("本次没有获得任何真实 FEMM 1 MHz 求解结果；未编造任何数值。")
    if result["errors"]:
        lines.append("")
        lines.append("## 错误 / API 失败记录")
        lines.append("")
        for e in result["errors"]:
            lines.append(f"- stage=`{e['stage']}` run=`{e['run_id']}`: {e['message']}")
    lines.append("")
    lines.append("## 校验（复 V-I / KCL / 功率恒等 / 非负）")
    lines.append("")
    chk = summary["checks"]
    limits = chk["limits"]
    lines.append(
        f"- 最大值：KCL 电流残差 `{_fmt_opt(chk['max_kcl_current_residual_rel'], '.3e')}`（限 {limits['kcl_current_rel']:g}）；"
        f"块电流 KCL `{_fmt_opt(chk['max_kcl_block_current_residual_rel'], '.3e')}`（限 {limits['kcl_block_current_rel']:g}）；"
        f"功率恒等 `{_fmt_opt(chk['max_power_identity_rel'], '.3e')}`（限 {limits['power_identity_rel']:g}）；"
        f"复 V-I 一致性 `{_fmt_opt(chk['max_complex_vi_consistency_rel'], '.3e')}`（限 {limits['complex_vi_consistency_rel']:g}）"
    )
    lines.append(
        f"- 通过情况：solved {summary['cases_solved']}/{summary['cases_planned']}，checks 通过 {summary['cases_passed_checks']}，"
        f"required 通过 {summary['required_cases_passed']}/{len(summary['required_case_ids'])}；"
        f"`solved` 非负/正定与 `R_ac >= R_dc` 为每个 case 的门控项（见下表 passed）。"
    )
    lines.append(
        "- 残差定义：KCL 电流残差 = |I_FEMM - I_set|/I_set；块 KCL = |I_block - I_FEMM|/|I_FEMM|；"
        "功率恒等 = |P_block4 - 0.5·Re(V·I*)| / |0.5·Re(V·I*)|；"
        "复 V-I 一致性 = |V/I - Z_recorded| / |V/I|（V、I 为 `mo_getcircuitproperties` 复相量，Z_recorded 为同次读回的 Re/Im 阻抗）。"
    )
    if cases:
        lines.append("")
        lines.append("| run_id | solved | passed | KCL 电流残差 | 块 KCL | 功率恒等 | 复 V-I | R_ac≥R_dc | 损耗非负 | 有限正定 |")
        lines.append("|---|---|---|---:|---:|---:|---:|---|---|---|")
        for c in cases:
            if c.get("solved") is not True:
                lines.append(f"| {c['run_id']} | False | False | - | - | - | - | - | - | - |")
                continue
            cc = c["checks"]
            lines.append(
                f"| {c['run_id']} | True | {cc['passed']} | {cc['kcl_current_residual_rel']:.2e} | "
                f"{cc['kcl_block_current_residual_rel']:.2e} | {cc['power_identity_rel']:.2e} | "
                f"{cc['complex_vi_consistency_rel']:.2e} | {cc['r_ac_ge_r_dc']} | {cc['loss_nonnegative']} | {cc['finite_positive']} |"
            )
    lines.append("")
    lines.append("## 铜网格收敛分析（预注册阈值 %g%%）" % (summary["convergence_threshold_rel"] * 100.0))
    lines.append("")
    lines.append(f"- 判定规则：{summary['convergence_rule']}。")
    lines.append(
        "- 变化定义：相邻由粗到细两档 `abs_rel_change = |R_ac(fine) - R_ac(coarse)| / abs(R_ac(fine))`，"
        "`signed_rel_change = (R_ac(fine) - R_ac(coarse)) / abs(R_ac(fine))`；节点/单元增长指两档节点数与单元数均严格增加。"
    )
    lines.append("")
    lines.append("### 各截面逐档结果（coarse → fine）")
    lines.append("")
    lines.append("| section | level | copper_level_index | 铜网格 (mm) | 气网格 (mm) | mesh/δ | 厚度单元数 | 节点/单元 | R_ac (Ω) | X (Ω) | R_ac/R_dc |")
    lines.append("|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for s in sections:
        sid = s["section_id"]
        sec_cases = [c for c in cases if c.get("section_id") == sid and c.get("series") == "copper"]
        sec_cases.sort(key=lambda c: int(c["copper_level_index"]))
        for c in sec_cases:
            if c.get("solved") is not True:
                lines.append(
                    f"| {sid} | {c['level_label']} | {c['copper_level_index']} | {c['mesh_copper_mm']:g} | "
                    f"{c['mesh_air_mm']:g} | - | - | - | - | - | - |"
                )
                continue
            lines.append(
                f"| {sid} | {c['level_label']} | {c['copper_level_index']} | {c['mesh_copper_mm']:g} | "
                f"{c['mesh_air_mm']:g} | {c['mesh_over_skin_depth']:.3f} | {c['elements_across_thickness']:.2f} | "
                f"{c['mesh']['nodes']}/{c['mesh']['elements']} | {c['r_ac_ohm']:.6g} | {c['x_ohm']:.6g} | {c['r_ac_over_r_dc']:.4f} |"
            )
    lines.append("")
    lines.append("### 相邻档位相对变化与网格增长")
    lines.append("")
    lines.append("| section | coarse→fine (mm) | 节点 粗→细 | 单元 粗→细 | 节点比 | 单元比 | mesh_grown | abs(ΔR_ac)/R_ac | 带符号 ΔR_ac/R_ac |")
    lines.append("|---|---|---:|---:|---:|---:|---|---:|---:|")
    for s in sections:
        sid = s["section_id"]
        changes = s["copper_analysis"].get("relative_changes") or []
        if not changes:
            lines.append(f"| {sid} | - | - | - | - | - | - | - | - |")
            continue
        for ch in changes:
            lines.append(
                f"| {sid} | {ch['from_mesh_mm']:g}→{ch['to_mesh_mm']:g} | {ch['from_nodes']}→{ch['to_nodes']} | "
                f"{ch['from_elements']}→{ch['to_elements']} | {ch['nodes_ratio']:.3f} | {ch['elements_ratio']:.3f} | "
                f"{ch['mesh_grown']} | {ch['abs_rel_change'] * 100:.4f}% | {_pct(ch['signed_rel_change'], 4)} |"
            )
    lines.append("")
    lines.append("### 各截面收敛判定")
    lines.append("")
    lines.append("| section | 有效档/计划 | 记录/求解 | mesh 增长有效 | 节点严格增 | 单元严格增 | 最细两档 (mm) | 最细两档 abs(ΔR_ac)/R_ac | 阈值 | 满足阈值 | converged |")
    lines.append("|---|---:|---:|---|---|---|---:|---:|---:|---|---|")
    for s in sections:
        sid = s["section_id"]
        an = s["copper_analysis"]
        mg = an["mesh_growth"]
        ft = an.get("finest_two")
        ft_txt = "-" if ft is None else f"{ft['from_mesh_mm']:g}→{ft['to_mesh_mm']:g}"
        rel_txt = "-" if ft is None else f"{ft['abs_rel_change'] * 100:.4f}%"
        meet_txt = "-" if ft is None else str(ft["meets_threshold"])
        lines.append(
            f"| {sid} | {an['levels_valid']}/{an['levels_planned']} | {an['levels_recorded']}/{an['levels_solved']} | "
            f"{an['mesh_refinement_effective']} | {mg['nodes_strictly_increasing']} | {mg['elements_strictly_increasing']} | "
            f"{ft_txt} | {rel_txt} | {summary['convergence_threshold_rel'] * 100:g}% | {meet_txt} | {an['converged']} |"
        )
    lines.append("")
    lines.append(
        f"- 汇总：收敛截面 {summary['sections_converged']}/{summary['sections']}；mesh 增长有效截面 "
        f"{summary['sections_mesh_refinement_effective']}/{summary['sections']}；最细两档最大相对变化 "
        f"{_pct_abs(summary['max_finest_two_abs_rel_change'], 4)}（阈值 {summary['convergence_threshold_rel'] * 100:g}%）；"
        f"全部截面收敛：{summary['all_sections_converged']}。"
    )
    lines.append("")
    lines.append("## 与 1-D 解析/层求解器对照（Dowell / 对称平板，最细铜网格，参考不作门控）")
    lines.append("")
    lines.append("| section | run_id | f (kHz) | δ (µm) | t/δ | FEMM R_ac/R_dc | 对称双面 1-D Re[(z/2)coth(z/2)] | L1 层求解器对称值 | 单面 Dowell m=1 Re[z·coth z] | 相对对称 1-D | 相对 Dowell m=1 | 夹在两 1-D 之间 |")
    lines.append("|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|")
    for s in sections:
        sid = s["section_id"]
        fine_cases = [
            c for c in cases
            if c.get("section_id") == sid and c.get("series") == "copper" and c.get("solved") is True
            and c.get("is_finest_copper") is True
        ]
        if not fine_cases:
            lines.append(f"| {sid} | - | - | - | - | - | - | - | - | - | - | - |")
            continue
        c = fine_cases[0]
        od = c["one_d"]
        lines.append(
            f"| {sid} | {c['run_id']} | {c['frequency_khz']:g} | {od['skin_depth_m'] * 1e6:.2f} | "
            f"{od['penetration_ratio_delta']:.3f} | {od['f_r_femm_2d']:.4f} | {od['f_r_symmetric_slab']:.4f} | "
            f"{od['f_r_symmetric_slab_layer_solver']:.4f} | {od['f_r_dowell_m1']:.4f} | "
            f"{_pct(od['rel_diff_vs_symmetric_slab'], 2)} | {_pct(od['rel_diff_vs_dowell_m1'], 2)} | "
            f"{od['between_1d_brackets']} |"
        )
    lines.append("")
    lines.append(
        "解读：1-D 参考假设无限宽箔；本模型是有限宽孤立铜箔，2-D 边缘电流拥挤使 R_ac/R_dc 通常高于对称双面 1-D 平板，"
        "可能高于或低于单面 Dowell m=1（后者边界场强为对称场的两倍）。因此“是否夹在两 1-D 之间”仅作物理参考，不作门控；"
        f"偏差定义：{ONE_D_DEFINITION}。"
    )
    lines.append("")
    lines.append("## 空气网格敏感性（0.5 vs 0.25 mm，最细铜网格，可选支撑项）")
    lines.append("")
    air = summary["air_sensitivity"]
    air_pairs = [p for s in sections for p in (s.get("air_sensitivity") or [])]
    if air_pairs:
        lines.append("| section | 铜网格 (mm) | 粗气网格 (mm) | 细气网格 (mm) | 节点 粗→细 | 单元 粗→细 | R_ac 粗 (Ω) | R_ac 细 (Ω) | 相对差 | 阈值 | 网格增长 | 满足 |")
        lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|")
        for p in air_pairs:
            if p.get("available") is not True:
                lines.append(
                    f"| {p.get('section_id')} | {_fmt_opt(p.get('copper_mesh_mm'))} | - | {_fmt_opt(p.get('target_air_mesh_mm'))} | "
                    "- | - | - | - | - | - | - | unavailable |"
                )
                continue
            lines.append(
                f"| {p['section_id']} | {p['copper_mesh_mm']:g} | {p['air_mesh_coarse_mm']:g} | {p['air_mesh_fine_mm']:g} | "
                f"{p['baseline_nodes']}→{p['air_refined_nodes']} | {p['baseline_elements']}→{p['air_refined_elements']} | "
                f"{p['r_ac_baseline_ohm']:.6g} | {p['r_ac_air_refined_ohm']:.6g} | {p['relative_difference'] * 100:.4f}% | "
                f"{p['tolerance'] * 100:g}% | {p['mesh_grown']} | {p['meets_tolerance']} |"
            )
        lines.append("")
        lines.append(
            f"- 可用对数 {air['pairs_available']}/{air['pairs_planned']}；最大相对差 {_pct_abs(air['max_relative_difference'], 4)}，"
            f"阈值 {air['tolerance_rel'] * 100:g}%；全部可用对满足阈值：{air['all_available_within_tolerance']}。"
            "空气网格敏感性只在最细铜网格上单独改变空气网格，是支撑项，不替代铜网格收敛判据。"
        )
    else:
        lines.append("未计划空气网格敏感性。")
    lines.append("")
    lines.append("## 与 V0.1.6 的重叠点复现核对（只读）")
    lines.append("")
    if overlap.get("available") is True:
        lines.append("| run_id | 铜/气 (mm) | R_ac v017 (Ω) | R_ac v016 (Ω) | R_ac 相对差 | X v017 (Ω) | X v016 (Ω) | 节点 v017/v016 | 单元 v017/v016 | 节点/单元一致 | 复现 |")
        lines.append("|---|---|---:|---:|---:|---:|---:|---:|---:|---|---|")
        for cp in overlap.get("comparisons", []):
            lines.append(
                f"| {cp['run_id']} | {cp['mesh_copper_mm']:g}/{cp['mesh_air_mm']:g} | {cp['r_ac_v017_ohm']:.10g} | "
                f"{cp['r_ac_v016_ohm']:.10g} | {cp['r_ac_rel_diff']:+.3e} | {cp['x_v017_ohm']:.10g} | {cp['x_v016_ohm']:.10g} | "
                f"{cp['nodes_v017']}/{cp['nodes_v016']} | {cp['elements_v017']}/{cp['elements_v016']} | "
                f"{cp['mesh_counts_match']} | {cp['reproduced']} |"
            )
        lines.append("")
        lines.append(
            f"- 重叠点 {overlap['matched_count']}/{overlap['expected_count']}（V0.1.6 全部 1 MHz 基准点 ID：{len(overlap['v016_1mhz_run_ids'])}；"
            f"未纳入本计划的 V0.1.6 1 MHz 点：{len(overlap['v016_1mhz_run_ids_not_in_v017_plan'])}）；"
            f"最大相对差 {_fmt_opt(overlap['max_abs_rel_diff'], '.3e')}（容差 {overlap['rel_tol']:g}）；"
            f"节点/单元全部一致：{overlap['all_mesh_counts_match']}；全部复现：{overlap['all_reproduced']}。"
        )
    else:
        lines.append("- V0.1.6 重叠核对不可用：" + str(overlap.get("note")))
    lines.append("")
    lines.append("## 旧 artifact 只读校验")
    lines.append("")
    lines.append("| key | 路径 | SHA-256 前 | SHA-256 后 | 未修改 |")
    lines.append("|---|---|---|---|---|")
    for k, v in meta["reference_artifacts"].items():
        lines.append(
            f"| {k} | `{v['path']}` | `{_fmt_opt(v['sha256_before'])}` | `{_fmt_opt(v['sha256_after'])}` | {v['unchanged']} |"
        )
    if result["metadata"]["plan"]["skipped_runs"]:
        lines.append("")
        lines.append("### 未执行（时间盒/会话原因，如实记录）")
        lines.append("")
        for sk in result["metadata"]["plan"]["skipped_runs"]:
            lines.append(
                f"- `{sk['run_id']}` ({sk.get('series')}, required={sk.get('required')}): {sk.get('reason')}"
                f"（elapsed_cases_s={_fmt_opt(sk.get('elapsed_cases_s'))}）"
            )
    lines.append("")
    lines.append("## 原始文件与清理")
    lines.append("")
    lines.append(
        f"- 暂存目录：`{raw['temp_root']}`；运行子目录 `{raw['run_dir']}`；共 {raw['file_count']} 个文件 / {raw['total_bytes']} 字节；"
        f"全部删除：`{raw['all_deleted']}`；run 子目录仍存在：`{raw['run_dir_exists_after_cleanup']}`；"
        f"临时根目录已删除：`{raw['temp_root_removed']}`；临时根目录仍存在：`{raw['temp_dir_exists_after_cleanup']}`；清理完成：`{raw['completed']}`"
    )
    if raw["files"]:
        lines.append("")
        lines.append("| 文件 | 字节 | SHA-256 | 已删除 |")
        lines.append("|---|---:|---|---|")
        for f in raw["files"]:
            lines.append(f"| {f['name']} | {f['bytes']} | `{f['sha256']}` | {f['deleted']} |")
    lines.append("")
    lines.append("## 局限与边界")
    lines.append("")
    for lim in result["limitations"]:
        lines.append(f"- {lim}")
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run the real-FEMM 2-D planar 1 MHz single-foil multi-level copper-mesh convergence study (V0.1.7)."
    )
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--md", default=str(DEFAULT_MD))
    parser.add_argument("--temp-root", default=str(DEFAULT_TEMP_ROOT))
    parser.add_argument("--time-budget-s", type=float, default=TIME_BUDGET_S)
    parser.add_argument("--no-write", action="store_true", help="run without writing the JSON/MD artifacts")
    args = parser.parse_args(argv)
    cfg = StudyConfig(time_budget_s=None if args.time_budget_s is None else float(args.time_budget_s))
    result = run_study(
        cfg,
        out_path=args.out,
        md_path=args.md,
        temp_root=args.temp_root,
        write_artifacts=not args.no_write,
    )
    summary = {
        "status": result["status"],
        "cases_solved": result["summary"]["cases_solved"],
        "cases_planned": result["summary"]["cases_planned"],
        "sections_converged": result["summary"]["sections_converged"],
        "max_finest_two_abs_rel_change": result["summary"]["max_finest_two_abs_rel_change"],
        "overlap_all_reproduced": result["summary"]["overlap_v016"]["all_reproduced"],
        "air_all_within": result["summary"]["air_sensitivity"]["all_available_within_tolerance"],
        "errors": result["errors"],
        "skipped": result["summary"]["skipped_run_ids"],
        "raw_files_deleted": result["raw_cleanup"].get("all_deleted"),
        "raw_total_bytes": result["raw_cleanup"].get("total_bytes"),
        "temp_root_removed": result["raw_cleanup"].get("temp_root_removed"),
        "json": result["artifacts_written"].get("json"),
    }
    print(json.dumps(summary, ensure_ascii=False))
    return 0 if result["status"] == STATUS_VERIFIED else 1


if __name__ == "__main__":  # pragma: no cover - CLI entry
    raise SystemExit(main())
