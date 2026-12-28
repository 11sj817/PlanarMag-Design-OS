#!/usr/bin/env python
"""1 MHz extension of the real-FEMM 2-D planar AC single-foil probe (V0.1.6).

What this script does
---------------------
Runs real FEMM 4.2 time-harmonic planar magnetics solves (``newdocument(0)``,
time-harmonic ``mi_*``/``mo_*`` API, eddy currents included) through the existing
:func:`planarmag.solvers.femm.ac_probe.simulate_ac_foil_case` and
:class:`planarmag.solvers.femm.ac_probe.FemmAcFoilSpec`.  No surrogate, no
re-implemented solver and no fabricated numbers.

Foil sections (isolated rectangular copper foil, 1 m extrusion depth, air box
30 mm x 20 mm with A = 0 outer boundary, series circuit, 1 A peak current,
rho = 1.724e-8 ohm*m at 20 degC -> Cduct = 58.00464 MS/m):

* A ``a_3p6x0p07``: 3.6 mm x 0.07 mm.  Required by the V0.1.6 task and identical
  to the single-foil coupon section of Xie 2026 Section 2.2; it is also the same
  order of magnitude as one Li 2026 PCB layer (Li 2026 states 2.56 mm x 0.08 mm).
* B ``b_10x0p5``: 10 mm x 0.5 mm.  Same geometry as the V0.1.3 probe and several
  V0.1.4/V0.1.5 cases, giving a 1 MHz continuation of the 100/400 kHz evidence.
* C ``c_li2p56x0p08``: 2.56 mm x 0.08 mm.  Exact width/copper thickness reported
  by Li 2026 (p.7), added as a single-foil same-width/same-thickness reference
  only.  It is NOT an 8-layer/8-turn transformer and cannot validate the
  benchmark's 54.3 mOhm 3-D FEM (or 52.3 mOhm 2-D FEM) total winding resistance.

Frequencies: 100, 400 and 1000 kHz for every section (fine mesh); each section
additionally has one coarser copper mesh at 1000 kHz for a two-level mesh-noise
check.  The copper mesh is fixed per section across frequency (A: 0.006 mm,
B: 0.008 mm, C: 0.006 mm); the coarse 1 MHz mesh is 0.010 mm for all sections.

Plan order / time budget
------------------------
Required runs (A/B at 100 kHz and 1 MHz with the fine mesh, plus A/B coarse mesh
at 1 MHz) are scheduled first; 400 kHz runs and all section-C runs are supporting
evidence.  Before each run the case-phase wall time (measured after the FEMM
session has been acquired, so lock waiting is reported separately) is compared
with ``--time-budget-s`` (default 240 s = 4 min).  Runs not started in time are
listed in ``metadata.plan.skipped_runs`` with a reason; nothing is fabricated.

Lock / raw files
----------------
All solves share ONE :class:`FemmSession`, which holds the built-in cross-process
file lock (``D:\\Temp\\19863\\opencode\\femm.lock``); the lock is never acquired
manually here.  Raw ``.fem``/``.ans`` files are staged under
``D:\\Temp\\19863\\opencode\\femm_ac_1mhz_tmp``, size-recorded and SHA-256 hashed,
then deleted; the dedicated temp directory is removed if empty, and the compact
cleanup manifest is kept in the JSON/MD.  Old artifacts (V0.1.3 probe, V0.1.4
scan, literature JSONL) are read-only; their SHA-256 is recorded before/after.

Depth invariance note
---------------------
In this 2-D planar linear extrusion with prescribed total current, both the DC
resistance rho*depth/(w*t) and the AC resistance (from the time-average loss or
Re(V/I)) scale linearly with the into-page depth.  Therefore R_ac/R_dc is
independent of the chosen depth; depth = 1 m only sets the absolute ohm scale
(R_ac for a 1 m long foil, numerically equal to ohm per metre of foil length).

Scope / honesty
---------------
L2_FEMM_2D_AC single-foil research probe extension to 1 MHz.  It is NOT a
production AC adapter, NOT a surrogate training set, has no core / proximity /
vias / terminations / 3-D / thermal model, and is NOT_RELEASED for hardware.
Li 2026 remains ``CURATED_NOT_REPRODUCED``.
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
PROBE_ID = "femm_ac_1mhz_probe_v016"
KIND = "single_foil_1mhz_extension_femm_2d_planar_ac_magnetics"
STATUS_VERIFIED = "VERIFIED_LIVE_AC_1MHZ"
STATUS_FAILED = "FAILED"
STATUS_UNVERIFIED = "UNVERIFIED"
ALLOWED_STATUSES = (STATUS_VERIFIED, STATUS_FAILED, STATUS_UNVERIFIED)

ARTIFACT_DIR = ROOT / "artifacts" / "data_factory" / "femm_ac_probe"
DEFAULT_OUT = ARTIFACT_DIR / "foil_1mhz_v016.json"
DEFAULT_MD = ARTIFACT_DIR / "foil_1mhz_v016.md"
DEFAULT_TEMP_ROOT = Path(r"D:\Temp\19863\opencode\femm_ac_1mhz_tmp")
V013_JSON = ARTIFACT_DIR / "ac_magnetics_probe.json"
V014_JSON = ARTIFACT_DIR / "foil_scan_v014.json"
LI2026_JSONL = ROOT / "datasets" / "literature" / "curated_benchmark_points_v015.jsonl"
LI2026_CASE_ID = "li2026_planar_rac_3dfem_1mhz"

MAX_JSON_BYTES = 250 * 1024
KCL_LIMIT = 1e-5
BLOCK_KCL_LIMIT = 1e-5
POWER_LIMIT = 1e-5
VI_CONSISTENCY_LIMIT = 1e-9
MESH_NOISE_TOL_REL = 0.01
NOISE_FREQUENCY_KHZ = 1000.0
TIME_BUDGET_S = 240.0
REQUIRED_SECTIONS = ("a_3p6x0p07", "b_10x0p5")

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


@dataclass(frozen=True)
class FoilSection:
    """One isolated foil cross-section in the 1 MHz probe."""

    section_id: str
    width_mm: float
    thickness_mm: float
    role: str
    mesh_fine_mm: float
    mesh_coarse_mm: float

    def __post_init__(self) -> None:
        if not isinstance(self.section_id, str) or _safe_tag(self.section_id) != self.section_id:
            raise ValueError(f"section_id must be ASCII alphanumeric/._-, got {self.section_id!r}")
        for name in ("width_mm", "thickness_mm", "mesh_fine_mm", "mesh_coarse_mm"):
            v = getattr(self, name)
            if not (isinstance(v, (int, float)) and math.isfinite(v) and v > 0):
                raise ValueError(f"{name} must be positive and finite, got {v!r}")
        if self.mesh_fine_mm >= self.mesh_coarse_mm:
            raise ValueError(
                f"mesh_fine_mm must be smaller than mesh_coarse_mm for section {self.section_id!r}, "
                f"got {self.mesh_fine_mm!r} vs {self.mesh_coarse_mm!r}"
            )
        if self.mesh_coarse_mm > self.thickness_mm:
            raise ValueError(
                f"copper mesh must not exceed foil thickness for section {self.section_id!r}: "
                f"{self.mesh_coarse_mm!r} mm > {self.thickness_mm!r} mm"
            )

    def to_metadata(self) -> dict[str, Any]:
        return {
            "section_id": self.section_id,
            "width_mm": float(self.width_mm),
            "thickness_mm": float(self.thickness_mm),
            "role": self.role,
            "mesh_fine_mm": float(self.mesh_fine_mm),
            "mesh_coarse_mm": float(self.mesh_coarse_mm),
        }


DEFAULT_SECTIONS = (
    FoilSection(
        section_id="a_3p6x0p07",
        width_mm=3.6,
        thickness_mm=0.07,
        role=(
            "required representative section: 3.6 mm x 0.07 mm, identical to the Xie 2026 Section 2.2 "
            "single-foil coupon and same order of magnitude as one Li 2026 PCB layer"
        ),
        mesh_fine_mm=0.006,
        mesh_coarse_mm=0.010,
    ),
    FoilSection(
        section_id="b_10x0p5",
        width_mm=10.0,
        thickness_mm=0.5,
        role=(
            "required representative section: 10 mm x 0.5 mm, same geometry as the V0.1.3 probe and "
            "V0.1.4/V0.1.5 scans; high aspect/thickness stress case at 1 MHz"
        ),
        mesh_fine_mm=0.008,
        mesh_coarse_mm=0.010,
    ),
    FoilSection(
        section_id="c_li2p56x0p08",
        width_mm=2.56,
        thickness_mm=0.08,
        role=(
            "supporting Li 2026 single-layer same-width/same-thickness reference: 2.56 mm x 0.08 mm "
            "as reported on p.7; isolated single foil only, not an 8-layer winding"
        ),
        mesh_fine_mm=0.006,
        mesh_coarse_mm=0.010,
    ),
)


@dataclass(frozen=True)
class ProbeConfig:
    """Sections, frequencies, mesh and solver settings for the 1 MHz probe."""

    sections: tuple[FoilSection, ...] = DEFAULT_SECTIONS
    frequencies_khz: tuple[float, ...] = (100.0, 400.0, 1000.0)
    noise_frequency_khz: float = NOISE_FREQUENCY_KHZ
    mesh_air_mm: float = 0.5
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
    mesh_noise_tol_rel: float = MESH_NOISE_TOL_REL
    time_budget_s: float | None = TIME_BUDGET_S

    def __post_init__(self) -> None:
        if not isinstance(self.sections, (tuple, list)) or len(self.sections) < 2:
            raise ValueError("sections must contain at least two foil sections")
        if not all(isinstance(s, FoilSection) for s in self.sections):
            raise ValueError("sections must contain FoilSection instances")
        ids = [s.section_id for s in self.sections]
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate section_id in sections")
        if not isinstance(self.frequencies_khz, (tuple, list)) or len(self.frequencies_khz) < 2:
            raise ValueError("frequencies_khz must contain at least two frequencies")
        for f in self.frequencies_khz:
            if not (isinstance(f, (int, float)) and math.isfinite(f) and f > 0):
                raise ValueError(f"frequencies_khz values must be positive and finite, got {f!r}")
        if len(set(float(f) for f in self.frequencies_khz)) != len(self.frequencies_khz):
            raise ValueError("frequencies_khz must not contain duplicates")
        if 1000.0 not in [float(f) for f in self.frequencies_khz]:
            raise ValueError("frequencies_khz must include 1000 kHz (1 MHz)")
        if 100.0 not in [float(f) for f in self.frequencies_khz]:
            raise ValueError("frequencies_khz must include 100 kHz")
        if float(self.noise_frequency_khz) not in [float(f) for f in self.frequencies_khz]:
            raise ValueError("noise_frequency_khz must be one of frequencies_khz")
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
            isinstance(self.mesh_noise_tol_rel, (int, float))
            and math.isfinite(self.mesh_noise_tol_rel)
            and 0.0 < self.mesh_noise_tol_rel < 1.0
        ):
            raise ValueError("mesh_noise_tol_rel must be in (0, 1)")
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
        min_t_mm = min(float(s.thickness_mm) for s in self.sections)
        if max(float(s.mesh_coarse_mm) for s in self.sections) > min_t_mm:
            raise ValueError("copper mesh size must not exceed the smallest foil thickness")
        if _safe_tag(self.circuit_name) != self.circuit_name:
            raise ValueError("circuit_name must be ASCII alphanumeric/._-")

    def section_by_id(self, section_id: str) -> FoilSection:
        for s in self.sections:
            if s.section_id == section_id:
                return s
        raise KeyError(section_id)

    def to_metadata(self) -> dict[str, Any]:
        return {
            "sections": [s.to_metadata() for s in self.sections],
            "frequencies_khz": [float(f) for f in self.frequencies_khz],
            "noise_frequency_khz": float(self.noise_frequency_khz),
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
            "mesh_noise_tolerance_rel": float(self.mesh_noise_tol_rel),
            "time_budget_s": None if self.time_budget_s is None else float(self.time_budget_s),
        }


# ---------------------------------------------------------------------------
# Pure helpers (unit-testable offline, no FEMM)
# ---------------------------------------------------------------------------


def _num_tag(value: float) -> str:
    """Compact ASCII number tag: 0.07 -> '0p07', 1000 -> '1000'."""
    text = f"{float(value):g}"
    return text.replace("-", "m").replace("+", "").replace(".", "p")


def mesh_tag(mesh_copper_mm: float) -> str:
    """Fixed three-decimal ASCII mesh tag: 0.006 -> '0p006'."""
    text = f"{float(mesh_copper_mm):.3f}"
    return text.replace("-", "m").replace("+", "").replace(".", "p")


def run_id_for(section_id: str, frequency_khz: float, mesh_copper_mm: float) -> str:
    """Deterministic ASCII run id, e.g. a_3p6x0p07_f1000khz_mc0p006mm."""
    rid = f"{section_id}_f{_num_tag(frequency_khz)}khz_mc{mesh_tag(mesh_copper_mm)}mm"
    if _safe_tag(rid) != rid:
        raise ValueError(f"run id {rid!r} is not ASCII alphanumeric/._-")
    return rid


def is_required_run(section_id: str, frequency_khz: float, level: str) -> bool:
    """Required evidence: A/B at 100 kHz and 1 MHz fine mesh, plus A/B 1 MHz coarse mesh."""
    if section_id not in REQUIRED_SECTIONS:
        return False
    f = float(frequency_khz)
    if level == "fine" and f in (100.0, 1000.0):
        return True
    if level == "coarse" and f == 1000.0:
        return True
    return False


def plan_runs(config: ProbeConfig) -> list[dict[str, Any]]:
    """All planned runs: required runs first, then supporting runs (deterministic order)."""
    entries: list[dict[str, Any]] = []
    section_order = {s.section_id: i for i, s in enumerate(config.sections)}
    freq_order = {float(f): i for i, f in enumerate(config.frequencies_khz)}
    for s in config.sections:
        for f_khz in config.frequencies_khz:
            f_khz = float(f_khz)
            for level, mesh_mm in (("fine", float(s.mesh_fine_mm)), ("coarse", float(s.mesh_coarse_mm))):
                if level == "coarse" and f_khz != float(config.noise_frequency_khz):
                    continue
                f_hz = f_khz * 1e3
                delta = skin_depth(f_hz, config.rho_ohm_m, config.mu_r)
                entries.append(
                    {
                        "run_id": run_id_for(s.section_id, f_khz, mesh_mm),
                        "section_id": s.section_id,
                        "width_mm": float(s.width_mm),
                        "thickness_mm": float(s.thickness_mm),
                        "frequency_khz": f_khz,
                        "frequency_hz": f_hz,
                        "width_m": float(s.width_mm) * 1e-3,
                        "thickness_m": float(s.thickness_mm) * 1e-3,
                        "mesh_copper_mm": mesh_mm,
                        "mesh_copper_m": mesh_mm * 1e-3,
                        "mesh_air_mm": float(config.mesh_air_mm),
                        "level": level,
                        "required": bool(is_required_run(s.section_id, f_khz, level)),
                        "elements_across_thickness": float(s.thickness_mm) / mesh_mm,
                        "skin_depth_m": float(delta),
                        "penetration_ratio_delta": (float(s.thickness_mm) * 1e-3) / float(delta),
                        "mesh_over_skin_depth": (mesh_mm * 1e-3) / float(delta),
                    }
                )

    def sort_key(e: Mapping[str, Any]) -> tuple[Any, ...]:
        return (
            0 if e["required"] else 1,
            section_order[e["section_id"]],
            0 if e["level"] == "fine" else 1,
            freq_order.get(float(e["frequency_khz"]), 999),
            e["run_id"],
        )

    entries.sort(key=sort_key)
    ids = [e["run_id"] for e in entries]
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate run ids in plan")
    return entries


def spec_for_run(config: ProbeConfig, entry: Mapping[str, Any]) -> FemmAcFoilSpec:
    """Build the FemmAcFoilSpec for one planned run (reusing the V0.1.3 AC probe API)."""
    mesh_m = float(entry["mesh_copper_m"]) if "mesh_copper_m" in entry else float(entry["mesh_copper_mm"]) * 1e-3
    return FemmAcFoilSpec(
        spec_id=f"single_copper_foil_ac_1mhz_{entry['run_id']}",
        width_m=float(entry["width_m"]),
        thickness_m=float(entry["thickness_m"]),
        depth_m=float(config.depth_m),
        box_half_x_m=float(config.box_half_x_m),
        box_half_y_m=float(config.box_half_y_m),
        mesh_copper_m=mesh_m,
        mesh_copper_coarse_m=mesh_m,
        mesh_air_m=float(config.mesh_air_mm) * 1e-3,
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


def build_run_record(entry: Mapping[str, Any], rec: Mapping[str, Any], spec: FemmAcFoilSpec) -> dict[str, Any]:
    """Compact probe case record derived from one real simulate_ac_foil_case() result (pure)."""
    freq = float(entry["frequency_hz"])
    mesh_mm = float(entry["mesh_copper_mm"])
    rec_mesh_mm = float(rec["mesh_copper_mm"])
    if abs(rec_mesh_mm - mesh_mm) > 1e-9:
        raise ValueError(f"solver ran copper mesh {rec_mesh_mm!r} mm but the plan requested {mesh_mm!r} mm")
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
        "required": bool(entry.get("required", False)),
        "level": str(entry["level"]),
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


def failed_run_record(entry: Mapping[str, Any], stage: str, message: str) -> dict[str, Any]:
    """Recorded failed run (never silently dropped); numeric fields stay null."""
    return {
        "run_id": str(entry["run_id"]),
        "section_id": str(entry["section_id"]),
        "required": bool(entry.get("required", False)),
        "level": str(entry["level"]),
        "width_mm": float(entry["width_mm"]),
        "thickness_mm": float(entry["thickness_mm"]),
        "frequency_khz": float(entry["frequency_khz"]),
        "frequency_hz": float(entry["frequency_hz"]),
        "width_m": float(entry["width_m"]),
        "thickness_m": float(entry["thickness_m"]),
        "solved": False,
        "mesh_copper_mm": float(entry["mesh_copper_mm"]),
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


def mesh_noise_for_pair(
    fine: Mapping[str, Any], coarse: Mapping[str, Any], *, tolerance: float = MESH_NOISE_TOL_REL
) -> dict[str, Any]:
    """Compare fine vs coarse copper mesh at the same section/frequency (both solved)."""
    r_f = float(fine["r_ac_ohm"])
    r_c = float(coarse["r_ac_ohm"])
    if not (r_f > 0 and math.isfinite(r_f) and math.isfinite(r_c)):
        raise ValueError("mesh noise comparison needs finite positive R_ac values")
    rel = abs(r_f - r_c) / abs(r_f)
    return {
        "section_id": str(fine["section_id"]),
        "frequency_khz": float(fine["frequency_khz"]),
        "fine_run_id": str(fine["run_id"]),
        "coarse_run_id": str(coarse["run_id"]),
        "fine_mesh_copper_mm": float(fine["mesh_copper_mm"]),
        "coarse_mesh_copper_mm": float(coarse["mesh_copper_mm"]),
        "fine_mesh_over_skin_depth": float(fine["mesh_over_skin_depth"]),
        "coarse_mesh_over_skin_depth": float(coarse["mesh_over_skin_depth"]),
        "fine_nodes": int(fine["mesh"]["nodes"]),
        "fine_elements": int(fine["mesh"]["elements"]),
        "coarse_nodes": int(coarse["mesh"]["nodes"]),
        "coarse_elements": int(coarse["mesh"]["elements"]),
        "r_ac_fine_ohm": r_f,
        "r_ac_coarse_ohm": float(r_c),
        "relative_difference": float(rel),
        "signed_relative_difference": float((r_f - r_c) / r_f),
        "tolerance": float(tolerance),
        "meets_tolerance": bool(rel <= tolerance),
        "note": "two-level copper-mesh noise check only (fine vs coarse, same air mesh); not a multi-level convergence study",
    }


def evaluate_mesh_noise(
    cases: Sequence[Mapping[str, Any]], config: ProbeConfig
) -> list[dict[str, Any]]:
    """Mesh-noise records for every section at the configured noise frequency."""
    out: list[dict[str, Any]] = []
    for s in config.sections:
        matching = [
            c
            for c in cases
            if c.get("solved") is True
            and c.get("section_id") == s.section_id
            and abs(float(c["frequency_khz"]) - float(config.noise_frequency_khz)) <= 1e-9
        ]
        fine = next((c for c in matching if c["level"] == "fine"), None)
        coarse = next((c for c in matching if c["level"] == "coarse"), None)
        fine_id = run_id_for(s.section_id, config.noise_frequency_khz, s.mesh_fine_mm)
        coarse_id = run_id_for(s.section_id, config.noise_frequency_khz, s.mesh_coarse_mm)
        if fine is None or coarse is None:
            out.append(
                {
                    "section_id": s.section_id,
                    "frequency_khz": float(config.noise_frequency_khz),
                    "fine_run_id": fine_id,
                    "coarse_run_id": coarse_id,
                    "available": False,
                    "meets_tolerance": False,
                    "error": "fine and/or coarse mesh case missing or unsolved",
                }
            )
            continue
        rec = mesh_noise_for_pair(fine, coarse, tolerance=config.mesh_noise_tol_rel)
        out.append({"available": True, **rec})
    return out


def evaluate_frequency_monotonic(cases: Sequence[Mapping[str, Any]], config: ProbeConfig) -> dict[str, Any]:
    """For each section, fine-mesh R_ac/R_dc must strictly increase with frequency."""
    pairs: list[dict[str, Any]] = []
    for s in config.sections:
        fine = sorted(
            [
                c
                for c in cases
                if c.get("solved") is True
                and c.get("section_id") == s.section_id
                and c.get("level") == "fine"
            ],
            key=lambda c: float(c["frequency_khz"]),
        )
        for lo, hi in zip(fine, fine[1:]):
            r_lo = float(lo["r_ac_over_r_dc"])
            r_hi = float(hi["r_ac_over_r_dc"])
            pairs.append(
                {
                    "section_id": s.section_id,
                    "f_lo_khz": float(lo["frequency_khz"]),
                    "f_hi_khz": float(hi["frequency_khz"]),
                    "ratio_lo": r_lo,
                    "ratio_hi": r_hi,
                    "ordered": bool(r_hi > r_lo),
                }
            )
    return {
        "pairs": pairs,
        "pairs_checked": len(pairs),
        "pairs_ordered": sum(1 for p in pairs if p["ordered"]),
        "all_ok": bool(pairs and all(p["ordered"] for p in pairs)),
        "failing": [p for p in pairs if not p["ordered"]],
        "definition": "same section, fine mesh only: R_ac/R_dc(f_hi) > R_ac/R_dc(f_lo) for every adjacent frequency pair",
    }


def summarize_probe(
    cases: Sequence[Mapping[str, Any]],
    plan: Sequence[Mapping[str, Any]],
    *,
    config: ProbeConfig,
    mesh_noise: Sequence[Mapping[str, Any]],
    frequency_monotonic: Mapping[str, Any],
    skipped_runs: Sequence[Mapping[str, Any]],
    raw_cleanup: Mapping[str, Any] | None = None,
    limitations: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Aggregate counts, check maxima, mesh noise and trends from recorded cases (pure)."""
    solved = [c for c in cases if c.get("solved") is True]
    passed = [c for c in solved if (c.get("checks") or {}).get("passed") is True]
    by_id = {str(c["run_id"]): c for c in cases}
    required_ids = [str(p["run_id"]) for p in plan if p.get("required")]

    def max_check(key: str) -> float | None:
        vals = [
            float(c["checks"][key])
            for c in solved
            if (c.get("checks") or {}).get(key) is not None and math.isfinite(float(c["checks"][key]))
        ]
        return max(vals) if vals else None

    noise_available = [dict(m) for m in mesh_noise if m.get("available") is True]
    noise_required_ids = set()
    for p in plan:
        if p.get("required") and p.get("level") == "coarse":
            noise_required_ids.add(str(p["section_id"]))
    noise_required_present = all(
        any(m.get("available") is True and m.get("section_id") == sid for m in mesh_noise)
        for sid in sorted(noise_required_ids)
    )
    mesh_noise_all_ok = bool(
        noise_required_present and noise_available and all(m.get("meets_tolerance") is True for m in noise_available)
    )

    required_present = [rid for rid in required_ids if rid in by_id and by_id[rid].get("solved") is True]
    required_passed = [
        rid for rid in required_ids if rid in by_id and (by_id[rid].get("checks") or {}).get("passed") is True
    ]
    missing_required = [rid for rid in required_ids if rid not in by_id or by_id[rid].get("solved") is not True]

    return {
        "runs_planned": len(plan),
        "runs_recorded": len(cases),
        "runs_solved": len(solved),
        "runs_passed_checks": len(passed),
        "required_run_ids": required_ids,
        "required_runs_present": len(required_present),
        "required_runs_passed": len(required_passed),
        "missing_required_run_ids": missing_required,
        "skipped_run_ids": [str(s["run_id"]) for s in skipped_runs],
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
        "mesh": {
            "nodes_min": min((int(c["mesh"]["nodes"]) for c in solved), default=None),
            "nodes_max": max((int(c["mesh"]["nodes"]) for c in solved), default=None),
            "elements_min": min((int(c["mesh"]["elements"]) for c in solved), default=None),
            "elements_max": max((int(c["mesh"]["elements"]) for c in solved), default=None),
        },
        "mesh_noise": noise_available,
        "mesh_noise_summary": {
            "required_sections": sorted(noise_required_ids),
            "required_pairs_available": bool(noise_required_present),
            "available_pairs": len(noise_available),
            "max_relative_difference": max(
                (float(m["relative_difference"]) for m in noise_available), default=None
            ),
            "tolerance_rel": float(config.mesh_noise_tol_rel),
            "all_available_within_tolerance": bool(
                noise_available and all(m.get("meets_tolerance") is True for m in noise_available)
            ),
            "mesh_noise_gating_ok": mesh_noise_all_ok,
        },
        "frequency_monotonic": dict(frequency_monotonic),
        "skipped_runs": [dict(s) for s in skipped_runs],
        "raw_cleanup": dict(raw_cleanup) if raw_cleanup is not None else None,
        "limitations": list(limitations) if limitations is not None else [],
    }


def classify_probe_status(
    cases: Sequence[Mapping[str, Any]],
    plan: Sequence[Mapping[str, Any]],
    *,
    session_error: str | None = None,
    extra_checks: Mapping[str, bool] | None = None,
) -> str:
    """Three-state classification: VERIFIED_LIVE_AC_1MHZ / FAILED / UNVERIFIED."""
    if not cases:
        return STATUS_UNVERIFIED
    by_id = {str(c["run_id"]): c for c in cases}
    required_ids = [str(p["run_id"]) for p in plan if p.get("required")]
    for c in cases:
        if c.get("solved") is not True:
            return STATUS_FAILED
        if (c.get("checks") or {}).get("passed") is not True:
            return STATUS_FAILED
    missing_required = [rid for rid in required_ids if rid not in by_id or by_id[rid].get("solved") is not True]
    if missing_required:
        if session_error and not cases:
            return STATUS_UNVERIFIED
        return STATUS_UNVERIFIED
    if extra_checks and not all(bool(v) for v in extra_checks.values()):
        return STATUS_FAILED
    return STATUS_VERIFIED


def load_li2026_reference(path: str | Path = LI2026_JSONL) -> dict[str, Any]:
    """Read-only extraction of the Li 2026 curated benchmark row (no modification)."""
    p = Path(path)
    if not p.exists():
        return {"available": False, "source_jsonl": "datasets/literature/curated_benchmark_points_v015.jsonl"}
    rows = [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]
    row = next((r for r in rows if r.get("case_id") == LI2026_CASE_ID), None)
    if row is None:
        return {
            "available": False,
            "source_jsonl": "datasets/literature/curated_benchmark_points_v015.jsonl",
            "source_jsonl_sha256": sha256_file(p),
        }
    cond = row.get("conditions") or {}
    return {
        "available": True,
        "source_jsonl": "datasets/literature/curated_benchmark_points_v015.jsonl",
        "source_jsonl_sha256": sha256_file(p),
        "case_id": row.get("case_id"),
        "title": row.get("title"),
        "doi": row.get("doi"),
        "source_url": row.get("source_url"),
        "page": row.get("page"),
        "year": row.get("year"),
        "status": row.get("status"),
        "source_kind": row.get("source_kind"),
        "value_mohm": row.get("value"),
        "value_si_ohm": row.get("value_si"),
        "conditions": {
            "frequency_hz": cond.get("frequency_hz"),
            "winding_width_mm": cond.get("winding_width_mm"),
            "copper_thickness_mm": cond.get("copper_thickness_mm"),
            "turns": cond.get("turns"),
            "pcb_stack": cond.get("pcb_stack"),
            "simulation": cond.get("simulation"),
            "simulation_2d_rac_mohm": cond.get("simulation_2d_rac_mohm"),
            "simulation_2d_rac_mohm_at_100khz": cond.get("simulation_2d_rac_mohm_at_100khz"),
            "simulation_3d_rac_mohm_at_100khz": cond.get("simulation_3d_rac_mohm_at_100khz"),
        },
        "scope_limits": row.get("scope_limits"),
    }


def build_li2026_relationship(
    cases: Sequence[Mapping[str, Any]],
    reference: Mapping[str, Any],
    *,
    section_id: str = "c_li2p56x0p08",
    frequency_khz: float = 1000.0,
) -> dict[str, Any]:
    """Explicit scope relationship between this single-foil probe and the Li 2026 benchmark."""
    fine = next(
        (
            c
            for c in cases
            if c.get("solved") is True
            and c.get("section_id") == section_id
            and c.get("level") == "fine"
            and abs(float(c["frequency_khz"]) - float(frequency_khz)) <= 1e-9
        ),
        None,
    )
    ref_bench = None
    if reference.get("available"):
        ref_bench = {
            "case_id": reference.get("case_id"),
            "value_mohm": reference.get("value_mohm"),
            "value_si_ohm": reference.get("value_si_ohm"),
            "simulation_2d_rac_mohm": (reference.get("conditions") or {}).get("simulation_2d_rac_mohm"),
            "frequency_hz": (reference.get("conditions") or {}).get("frequency_hz"),
            "winding_width_mm": (reference.get("conditions") or {}).get("winding_width_mm"),
            "copper_thickness_mm": (reference.get("conditions") or {}).get("copper_thickness_mm"),
            "turns": (reference.get("conditions") or {}).get("turns"),
            "pcb_stack": (reference.get("conditions") or {}).get("pcb_stack"),
            "status": reference.get("status"),
            "source_kind": reference.get("source_kind"),
            "doi": reference.get("doi"),
            "page": reference.get("page"),
        }
    same_geom = None
    if fine is not None:
        same_geom = {
            "run_id": fine["run_id"],
            "section_id": fine["section_id"],
            "frequency_khz": fine["frequency_khz"],
            "width_mm": fine["width_mm"],
            "thickness_mm": fine["thickness_mm"],
            "mesh_copper_mm": fine["mesh_copper_mm"],
            "extrusion_depth_m": 1.0,
            "r_dc_ohm": fine["r_dc_ohm"],
            "r_ac_ohm": fine["r_ac_ohm"],
            "r_ac_over_r_dc": fine["r_ac_over_r_dc"],
            "one_d_f_r_symmetric_slab": fine["one_d"]["f_r_symmetric_slab"],
            "one_d_f_r_dowell_m1": fine["one_d"]["f_r_dowell_m1"],
            "interpretation": (
                "R_ac of one isolated 2.56 mm x 0.08 mm foil with 1 m extrusion (numerically ohm per metre "
                "of foil length); it is a per-layer single-foil reference, not a transformer winding resistance"
            ),
        }
    section_a_note = (
        "Section A (3.6 mm x 0.07 mm) is the single-foil coupon size of Xie 2026 Section 2.2 and the task's "
        "order-of-magnitude Li 2026 layer proxy. The curated Li 2026 row states layer width 2.56 mm and copper "
        "thickness 0.08 mm (p.7), so section C (2.56 mm x 0.08 mm) is added as the exact same-width/same-thickness "
        "single-foil reference. Neither section A nor section C is an 8-layer transformer."
    )
    return {
        "benchmark": ref_bench,
        "same_width_thickness_single_foil_reference": same_geom,
        "section_a_note": section_a_note,
        "relationship": (
            "Only a single isolated foil coupon reference at the same layer width/copper thickness (section C) or "
            "same order of magnitude (section A). The Li 2026 54.3 mOhm (3-D FEM) / 52.3 mOhm (2-D FEM) values are "
            "total AC resistance of an 8-turn, 8-layer (two 4-layer PCBs) planar transformer winding in an ECW16.8 "
            "core window and include multi-layer proximity, core/window, terminations and 3-D effects. This probe has "
            "no core, no adjacent layers, no vias/terminations and no winding length, so it cannot validate or "
            "reproduce 54.3 mOhm and does not alter the benchmark status CURATED_NOT_REPRODUCED."
        ),
        "what_cannot_be_claimed": [
            "cannot reproduce or validate Li 2026 total winding R_ac = 54.3 mOhm (3-D FEM) or 52.3 mOhm (2-D FEM)",
            "cannot substitute for multi-layer proximity / core-window / termination / 3-D modelling",
            "benchmark point remains CURATED_NOT_REPRODUCED and research-only; not a design rule or hardware release evidence",
        ],
    }


def _limitations(config: ProbeConfig) -> list[str]:
    return [
        "2-D planar extrusion (depth = %.3f m) of one isolated rectangular foil; no 3-D terminations, vias, leads, core or end effects."
        % config.depth_m,
        "No magnetic core, no neighbouring turns/layers and no explicit return conductor; the A = 0 air-box boundary (%.0f mm x %.0f mm) closes the return flux, so winding-window proximity effect of a real multi-layer transformer is not represented."
        % (2 * config.box_half_x_m * 1e3, 2 * config.box_half_y_m * 1e3),
        "Single series circuit with real prescribed peak current (1 A); only the self impedance Re(V/I), Im(V/I) of this isolated extrusion is read.",
        DEPTH_INVARIANCE_NOTE,
        "Finite-width edge crowding is included in 2-D, so the 2-D R_ac/R_dc need not equal either infinite-width 1-D slab value; the 1-D factors are reference brackets only, not truth and not a gating condition.",
        "Mesh-noise check is two copper mesh levels at 1 MHz per section with a fixed 0.5 mm air mesh; it is not a multi-level convergence study and says nothing about 3-D accuracy.",
        "1 MHz is at the upper edge of this first 1 MHz FEMM AC extension: results are verified only for the executed cases, meshes and geometry recorded here; no claim is made for other sections/frequencies.",
        "Section C (2.56 mm x 0.08 mm) is a single-foil same-width/same-thickness reference for Li 2026 only; it is not an 8-layer 8-turn winding and cannot validate the Li 2026 54.3 mOhm total winding AC resistance benchmark (which stays CURATED_NOT_REPRODUCED).",
        "Copper rho is fixed at the 20 degC value 1.724e-8 ohm*m; no thermal solve, temperature rise or temperature-dependent resistivity is modeled.",
        "L2_FEMM_2D_AC research probe only: NOT a production AC adapter, NOT surrogate training data and NOT_RELEASED for hardware.",
    ]


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------


def _reference_sha(path: Path) -> str | None:
    return sha256_file(path) if path.exists() else None


def _reference_metadata(before: Mapping[str, str | None], after: Mapping[str, str | None], keys: Sequence[str]) -> dict[str, Any]:
    return {
        k: {
            "sha256_before": before.get(k),
            "sha256_after": after.get(k),
            "unchanged": bool(before.get(k) is not None and before.get(k) == after.get(k)),
        }
        for k in keys
    }


def run_probe(
    config: ProbeConfig | None = None,
    *,
    out_path: str | Path = DEFAULT_OUT,
    md_path: str | Path = DEFAULT_MD,
    temp_root: str | Path = DEFAULT_TEMP_ROOT,
    write_artifacts: bool = True,
) -> dict[str, Any]:
    """Run the real-FEMM 1 MHz single-foil probe, clean raw files and optionally write JSON + MD."""
    cfg = config or ProbeConfig()
    started = datetime.now(timezone.utc)
    t_all = time.perf_counter()
    out_file, md_file = Path(out_path), Path(md_path)
    tmp_root = Path(temp_root)
    if not str(tmp_root).isascii():
        raise ValueError(f"temp_root must be an ASCII path for FEMM, got {tmp_root}")

    plan = plan_runs(cfg)
    ref_paths = {
        "v013_probe_json": V013_JSON,
        "v014_scan_json": V014_JSON,
        "li2026_curated_jsonl": LI2026_JSONL,
    }
    sha_before = {k: _reference_sha(p) for k, p in ref_paths.items()}
    env = femm_environment()
    try:
        pyfemm_version = importlib.metadata.version("pyfemm")
    except Exception:
        pyfemm_version = None
    li_reference = load_li2026_reference(LI2026_JSONL)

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
        err = f"FEMM/pyfemm environment unavailable: {env.get('error')}"
        errors.append({"stage": "environment", "run_id": None, "message": err})
        for entry in plan:
            skipped.append({"run_id": entry["run_id"], "reason": "femm_environment_unavailable"})
    else:
        try:
            t_enter = time.perf_counter()
            with FemmSession() as session:  # built-in cross-process lock held for the whole probe
                session_enter_s = time.perf_counter() - t_enter
                t_cases = time.perf_counter()
                for entry in plan:
                    elapsed_cases = time.perf_counter() - t_cases
                    if cfg.time_budget_s is not None and elapsed_cases > float(cfg.time_budget_s):
                        skipped.append(
                            {
                                "run_id": entry["run_id"],
                                "required": bool(entry["required"]),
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
                        cases.append(failed_run_record(entry, exc.stage, str(exc)))
                        errors.append({"stage": exc.stage, "run_id": exc.case_id, "message": str(exc)})
                        continue
                    except Exception as exc:  # unexpected real failure; recorded, never fabricated
                        cases.append(failed_run_record(entry, "unexpected", f"{type(exc).__name__}: {exc}"))
                        errors.append(
                            {"stage": "unexpected", "run_id": entry["run_id"], "message": f"{type(exc).__name__}: {exc}"}
                        )
                        continue
                    try:
                        cases.append(build_run_record(entry, rec, spec))
                    except Exception as exc:
                        cases.append(failed_run_record(entry, "record", f"{type(exc).__name__}: {exc}"))
                        errors.append(
                            {"stage": "record", "run_id": entry["run_id"], "message": f"{type(exc).__name__}: {exc}"}
                        )
                cases_phase_s = time.perf_counter() - t_cases
        except Exception as exc:  # FemmSession open/close failure (e.g. lock timeout)
            session_error = f"FemmSession failure: {type(exc).__name__}: {exc}"
            errors.append({"stage": "session", "run_id": None, "message": session_error})
            done_ids = {c["run_id"] for c in cases}
            for entry in plan:
                if entry["run_id"] not in done_ids and not any(s["run_id"] == entry["run_id"] for s in skipped):
                    skipped.append(
                        {"run_id": entry["run_id"], "required": bool(entry["required"]), "reason": "femm_session_unavailable"}
                    )

    # ---- raw artifact manifest, per-case attachment and cleanup (always attempted) ----
    manifest = _collect_manifest(run_dir)
    for c in cases:
        rid = c["run_id"]
        c["raw_files"] = [e for e in manifest if e["name"] in (f"{rid}.fem", f"{rid}.ans")]
    cleanup = _cleanup_run_dir(run_dir, manifest)
    temp_root_removed = False
    if tmp_root.exists() and not any(tmp_root.iterdir()):
        try:
            tmp_root.rmdir()
            temp_root_removed = True
        except OSError:
            temp_root_removed = False
    raw_cleanup = {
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

    # ---- summary / checks / status ----
    mesh_noise = evaluate_mesh_noise(cases, cfg)
    freq_mono = evaluate_frequency_monotonic(cases, cfg)
    limitations = _limitations(cfg)
    summary = summarize_probe(
        cases,
        plan,
        config=cfg,
        mesh_noise=mesh_noise,
        frequency_monotonic=freq_mono,
        skipped_runs=skipped,
        raw_cleanup=raw_summary,
        limitations=limitations,
    )
    extra_checks = {
        "mesh_noise_gating_ok": bool(summary["mesh_noise_summary"]["mesh_noise_gating_ok"]),
        "frequency_monotonic_all": bool(freq_mono["all_ok"]),
    }
    status = classify_probe_status(cases, plan, session_error=session_error, extra_checks=extra_checks)
    required_ids = summary["required_run_ids"]
    if not env.get("available"):
        rationale = "No real FEMM AC run was possible (environment unavailable); only failure evidence is recorded, no 1 MHz numbers are claimed."
    elif status == STATUS_VERIFIED:
        rationale = (
            f"Real FEMM 4.2 planar time-harmonic magnetics solved {summary['runs_solved']}/{len(plan)} planned run(s) "
            f"(required {summary['required_runs_passed']}/{len(required_ids)} passed; skipped={len(skipped)}); every recorded "
            "run passed finite/non-negative, R_ac >= R_dc, prescribed-current KCL, block-current KCL, power identity and "
            "complex V-I consistency gating checks; 1 MHz mesh-noise check passed for all available pairs and fine-mesh "
            "R_ac/R_dc increased monotonically with frequency. VERIFIED_LIVE_AC_1MHZ covers only this bounded 2-D single-foil "
            "research probe at the executed sections/frequencies, not Li 2026 8-layer total winding resistance."
        )
    elif status == STATUS_FAILED:
        bad = [c["run_id"] for c in cases if c.get("solved") is not True or (c.get("checks") or {}).get("passed") is not True]
        extra_bad = [k for k, v in extra_checks.items() if not v]
        rationale = "Real FEMM probe ran but failed/contradicted expectations: " + ", ".join(bad + extra_bad)
    else:
        rationale = (
            "Real FEMM probe is incomplete or the session could not run (missing required runs or session error); "
            "see errors/skipped_runs and required_run_ids; no missing numbers are claimed."
        )

    li_relationship = build_li2026_relationship(cases, li_reference)

    sha_after = {k: _reference_sha(p) for k, p in ref_paths.items()}
    reference_artifacts = _reference_metadata(sha_before, sha_after, tuple(ref_paths.keys()))
    reference_artifacts["v013_probe_json"]["read_only"] = True
    reference_artifacts["v014_scan_json"]["read_only"] = True
    reference_artifacts["li2026_curated_jsonl"]["read_only"] = True

    settings_meta = cfg.to_metadata()
    result: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "probe_id": PROBE_ID,
        "kind": KIND,
        "status": status,
        "status_meaning": {
            STATUS_VERIFIED: (
                "required 1 MHz single-foil runs solved in real FEMM and all gating checks passed: finite/non-negative, "
                "R_ac >= R_dc, prescribed-current KCL, block KCL, power identity, complex V-I consistency, 1 MHz mesh-noise "
                "tolerance, and fine-mesh frequency monotonicity for the executed plan"
            ),
            STATUS_FAILED: "real FEMM probe ran but at least one recorded run or gating check contradicted expectations",
            STATUS_UNVERIFIED: "FEMM/pyfemm unavailable, session failed, or required runs missing; missing numbers are not claimed",
        },
        "timestamps_utc": {"started": started.isoformat(), "finished": None, "elapsed_s": None},
        "metadata": {
            "solver": {
                "name": "FEMM 4.2 22Oct2023 (fkern magnetics, time-harmonic planar)",
                "interface": "pyfemm mi_*/mo_* via ac_probe.simulate_ac_foil_case inside one planarmag.solvers.femm.adapter.FemmSession (built-in cross-process lock + ASCII staging)",
                "femm_environment": env,
                "pyfemm_version": pyfemm_version,
                "tier_tag": "L2_FEMM_2D_AC_1MHZ_PROBE",
                "model_scope": "2-D planar time-harmonic magnetics with eddy currents; one isolated solid copper foil per run in a series circuit",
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
                },
                "r_dc_basis": "analytic 0 Hz: rho_ohm_m * depth_m / (width_m * thickness_m)",
                "depth_invariance_note": DEPTH_INVARIANCE_NOTE,
                "jacobian": {
                    "width_m": [float(s.width_mm) * 1e-3 for s in cfg.sections],
                    "thickness_m": [float(s.thickness_mm) * 1e-3 for s in cfg.sections],
                    "shape": "trimmed-probe 1 MHz build from ac_probe.simulate_ac_foil_case; no new material or solver model",
                },
            },
            "plan": {
                "planned_run_ids": [p["run_id"] for p in plan],
                "required_run_ids": required_ids,
                "supporting_run_ids": [p["run_id"] for p in plan if not p["required"]],
                "run_order": "required runs first (A/B fine 100 & 1000 kHz, A/B coarse 1000 kHz), then supporting runs (400 kHz, section C)",
                "planned_runs": [
                    {
                        "run_id": p["run_id"],
                        "section_id": p["section_id"],
                        "width_mm": p["width_mm"],
                        "thickness_mm": p["thickness_mm"],
                        "frequency_khz": p["frequency_khz"],
                        "level": p["level"],
                        "mesh_copper_mm": p["mesh_copper_mm"],
                        "required": p["required"],
                        "skin_depth_m": p["skin_depth_m"],
                        "penetration_ratio_delta": p["penetration_ratio_delta"],
                        "mesh_over_skin_depth": p["mesh_over_skin_depth"],
                        "elements_across_thickness": p["elements_across_thickness"],
                    }
                    for p in plan
                ],
                "executed_run_ids": [c["run_id"] for c in cases],
                "skipped_runs": skipped,
            },
            "reference_artifacts": reference_artifacts,
            "li2026_reference": li_reference,
            "li2026_relationship": li_relationship,
        },
        "cases": cases,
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
    result["metadata"]["timings_s"] = dict(result["timings_s"])

    if write_artifacts:
        out_file.parent.mkdir(parents=True, exist_ok=True)
        md_file.parent.mkdir(parents=True, exist_ok=True)
        result["artifacts_written"] = {"json": str(out_file), "md": str(md_file)}
        write_json(out_file, result)
        write_text(md_file, render_markdown(result, json_path=out_file))
    return result


# ---------------------------------------------------------------------------
# Markdown rendering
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


def render_markdown(result: Mapping[str, Any], *, json_path: str | Path | None = None) -> str:
    """Human-readable summary generated strictly from the result dictionary."""
    meta = result["metadata"]
    settings = meta["model"]["settings"]
    plan = meta["plan"]
    summary = result["summary"]
    raw = result["raw_cleanup"]
    cases = result["cases"]
    li = meta["li2026_relationship"]
    lines: list[str] = []
    lines.append("# FEMM 2-D 交流单箔 1 MHz 扩展探针（V0.1.6）")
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
        "- 物理口径：2-D planar 时谐磁问题（`newdocument(0)` + `mi_*`/`mo_*`，含涡流），单个孤立矩形铜箔，串联 1 匝、prescribed 1 A 峰值电流、复 V/I、`mo_blockintegral(4)` 时间平均损耗"
    )
    if json_path is not None:
        lines.append(f"- 数据：`{Path(json_path).name}`（同目录，小于 250 KB），本文件由其自动生成")
    lines.append("")
    lines.append("## 模型与设置")
    lines.append("")
    lines.append(
        f"- 材料：铜 μr = {settings['mu_r']:g}，ρ = {settings['rho_ohm_m']:g} Ω·m → σ = {settings['sigma_ms_per_m']:.5f} MS/m（`mi_addmaterial` 的 Cduct 单位 MS/m）；空气 σ = 0；温度固定 20 °C（无热求解）"
    )
    lines.append(
        f"- 激励与边界：串联电路 `{settings['circuit_name']}`（circuittype = 1），turns = 1，峰值电流 {settings['current_peak_a']:g} A；"
        f"空气盒 {settings['air_box_full_mm'][0]:g} mm × {settings['air_box_full_mm'][1]:g} mm（半尺寸 {settings['box_half_x_mm']:g} × {settings['box_half_y_mm']:g} mm），外边界 A = 0；"
        f"挤出深度 depth = {settings['depth_m']:g} m"
    )
    lines.append(
        "- 求解设置：precision = {0:g}，minangle = {1:g}°，acsolver = {2}；空气网格 {3:g} mm；频率 {4}".format(
            settings["precision"],
            settings["min_angle_deg"],
            settings["acsolver"],
            settings["mesh_air_mm"],
            "、".join(f"{float(f):g} kHz" for f in settings["frequencies_khz"]),
        )
    )
    lines.append(f"- 深度口径：{meta['model']['depth_invariance_note']}")
    lines.append("")
    lines.append("### 代表截面与网格相对趋肤深度")
    lines.append("")
    lines.append("| section | 宽×厚 (mm) | 角色 | 细网格 (mm) | 粗网格 (mm) | f (kHz) | δ (µm) | t/δ | 细网格/δ | 细网格穿过厚度单元数 | 粗网格/δ |")
    lines.append("|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|")
    for s in settings["sections"]:
        fine_plan = sorted(
            [p for p in plan["planned_runs"] if p["section_id"] == s["section_id"] and p["level"] == "fine"],
            key=lambda p: float(p["frequency_khz"]),
        )
        for p in fine_plan:
            lines.append(
                f"| {s['section_id']} | {s['width_mm']:g} × {s['thickness_mm']:g} | {_md_cell(s['role'])} | "
                f"{s['mesh_fine_mm']:g} | {s['mesh_coarse_mm']:g} | {p['frequency_khz']:g} | {p['skin_depth_m'] * 1e6:.2f} | "
                f"{p['penetration_ratio_delta']:.3f} | {p['mesh_over_skin_depth']:.3f} | {p['elements_across_thickness']:.2f} | "
                f"{(s['mesh_coarse_mm'] * 1e-3) / p['skin_depth_m']:.3f} |"
            )
    lines.append("")
    lines.append(
        "网格说明：1 MHz、20 °C 铜的 δ = 66.08 µm。细网格 0.006 mm（A/C）= 0.091δ（约 11 个单元/δ，0.07 mm 箔厚约 11.7 层单元），"
        "0.008 mm（B）= 0.121δ（约 8.3 个单元/δ，0.5 mm 箔约 62.5 层单元）；1 MHz 粗网格 0.010 mm = 0.151δ（约 6.6 个单元/δ）。"
    )
    lines.append("")
    lines.append("## 真实 FEMM 复电路读数（复 V/I、损耗、R_ac）")
    lines.append("")
    if cases:
        lines.append("| run_id | level | f (kHz) | 铜网格 (mm) | 节点/单元 | I (A peak) | V (V) | 电阻损耗积分 (W) | R_ac=Re(V/I) (Ω) | X=Im(V/I) (Ω) | R_ac/R_dc |")
        lines.append("|---|---|---:|---:|---:|---|---|---:|---:|---:|---:|")
        for c in cases:
            if c.get("solved") is not True:
                continue
            lines.append(
                f"| {c['run_id']} | {c['level']} | {c['frequency_khz']:g} | {c['mesh_copper_mm']:g} | "
                f"{c['mesh']['nodes']}/{c['mesh']['elements']} | {_complex_cell(c['circuit']['current'])} | "
                f"{_complex_cell(c['circuit']['voltage'])} | {c['losses']['resistive_loss_block_integral_w']:.6e} | "
                f"{c['r_ac_ohm']:.6g} | {c['x_ohm']:.6g} | {c['r_ac_over_r_dc']:.4f} |"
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
        f"- 通过情况：solved {summary['runs_solved']}/{summary['runs_planned']}，checks 通过 {summary['runs_passed_checks']}，"
        f"required 通过 {summary['required_runs_passed']}/{len(summary['required_run_ids'])}；"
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
    lines.append("## 与 1-D 解析/层求解器对照（参考，不作为门控）")
    lines.append("")
    solved_cases = [c for c in cases if c.get("solved") is True]
    if solved_cases:
        lines.append("| run_id | f (kHz) | δ (µm) | t/δ | FEMM R_ac/R_dc | 对称双面 1-D Re[(z/2)coth(z/2)] | L1 层求解器对称值 | 单面 Dowell m=1 Re[z·coth z] | 相对对称 1-D | 相对 Dowell m=1 | 夹在两 1-D 之间 |")
        lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|")
        for c in solved_cases:
            od = c["one_d"]
            lines.append(
                f"| {c['run_id']} | {c['frequency_khz']:g} | {od['skin_depth_m'] * 1e6:.2f} | {od['penetration_ratio_delta']:.3f} | "
                f"{od['f_r_femm_2d']:.4f} | {od['f_r_symmetric_slab']:.4f} | {od['f_r_symmetric_slab_layer_solver']:.4f} | "
                f"{od['f_r_dowell_m1']:.4f} | {_pct(od['rel_diff_vs_symmetric_slab'], 2)} | "
                f"{_pct(od['rel_diff_vs_dowell_m1'], 2)} | {od['between_1d_brackets']} |"
            )
        lines.append("")
        lines.append(
            "解读：1-D 参考假设无限宽箔；本模型是有限宽孤立铜箔，2-D 边缘电流拥挤使 R_ac/R_dc 通常高于对称双面 1-D 平板，"
            "可能高于或低于单面 Dowell m=1（后者边界场强为对称场的两倍）。因此“是否夹在两 1-D 之间”仅作物理参考，不作门控；"
            f"偏差定义：{ONE_D_DEFINITION}。"
        )
    else:
        lines.append("无 AC 结果，未计算 1-D 对比。")
    lines.append("")
    lines.append("## 1 MHz 两档铜网格噪声")
    lines.append("")
    if summary["mesh_noise"]:
        lines.append("| section | f (kHz) | 细网格 (mm) | 细网格/δ | 粗网格 (mm) | 粗网格/δ | 细 节点/单元 | 粗 节点/单元 | R_ac 细 (Ω) | R_ac 粗 (Ω) | 相对差 | 限值 | 满足 |")
        lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|")
        for m in summary["mesh_noise"]:
            lines.append(
                f"| {m['section_id']} | {m['frequency_khz']:g} | {m['fine_mesh_copper_mm']:g} | {m['fine_mesh_over_skin_depth']:.3f} | "
                f"{m['coarse_mesh_copper_mm']:g} | {m['coarse_mesh_over_skin_depth']:.3f} | "
                f"{m['fine_nodes']}/{m['fine_elements']} | {m['coarse_nodes']}/{m['coarse_elements']} | "
                f"{m['r_ac_fine_ohm']:.6g} | {m['r_ac_coarse_ohm']:.6g} | {m['relative_difference'] * 100:.3f}% | "
                f"{m['tolerance'] * 100:g}% | {m['meets_tolerance']} |"
            )
        lines.append("")
        ms = summary["mesh_noise_summary"]
        lines.append(
            f"- 细-粗网格差定义 `|R_ac(fine) - R_ac(coarse)| / R_ac(fine)`；最大相对差 {_pct_abs(ms['max_relative_difference'])}，"
            f"限值 {ms['tolerance_rel'] * 100:g}%；required 截面均有成对网格：{ms['required_pairs_available']}；"
            f"门控结果：{ms['mesh_noise_gating_ok']}（两档网格噪声检查，不是多级收敛研究）。"
        )
    else:
        lines.append("无可用 1 MHz 成对网格结果。")
    fm = summary["frequency_monotonic"]
    lines.append(
        f"- 细网格频率单调性：检查 {fm['pairs_checked']} 对（同截面相邻频率 R_ac/R_dc 严格递增），满足 {fm['pairs_ordered']} 对，all_ok={fm['all_ok']}。"
    )
    if result["metadata"]["plan"]["skipped_runs"]:
        lines.append("")
        lines.append("### 未执行（时间盒/会话原因，如实记录）")
        lines.append("")
        for s in result["metadata"]["plan"]["skipped_runs"]:
            lines.append(f"- `{s['run_id']}`: {s.get('reason')}（elapsed_cases_s={_fmt_opt(s.get('elapsed_cases_s'))}）")
    lines.append("")
    lines.append("## 与 Li 2026 基准的口径关系")
    lines.append("")
    bench = li.get("benchmark") or {}
    if bench:
        lines.append(
            f"- 基准条目：`{bench['case_id']}`，1 MHz 3-D FEM 总绕组 R_ac = {bench['value_mohm']} mΩ（2-D FEM {bench['simulation_2d_rac_mohm']} mΩ）；"
            f"状态 `{bench['status']}`（{bench['source_kind']}）；DOI `{bench['doi']}` p.{bench['page']}；"
            f"线宽 {bench['winding_width_mm']} mm × 铜厚 {bench['copper_thickness_mm']} mm；{bench['turns']}；{bench['pcb_stack']}"
        )
    else:
        lines.append("- Li 2026 curated 基准条目未读取到（见 metadata.li2026_reference）。")
    same = li.get("same_width_thickness_single_foil_reference")
    if same:
        lines.append(
            f"- 同宽同厚单箔参照（section C，`{same['run_id']}`）：1 MHz、{same['width_mm']:g} mm × {same['thickness_mm']:g} mm、"
            f"细网格 {same['mesh_copper_mm']:g} mm、1 m 挤出：R_dc = {same['r_dc_ohm']:.6g} Ω，R_ac = {same['r_ac_ohm']:.6g} Ω，"
            f"R_ac/R_dc = {same['r_ac_over_r_dc']:.4f}；1-D 对称 {same['one_d_f_r_symmetric_slab']:.4f}，Dowell m=1 {same['one_d_f_r_dowell_m1']:.4f}。"
        )
        lines.append(
            f"- 口径解释：{same['interpretation']}。"
        )
    else:
        lines.append("- 本次没有可用的 section C 1 MHz 单箔结果，不能给出同宽同厚单箔参照。")
    lines.append(f"- section A 说明：{li['section_a_note']}")
    lines.append(f"- 关系结论：{li['relationship']}")
    for item in li["what_cannot_be_claimed"]:
        lines.append(f"- 不能声称：{item}")
    lines.append("")
    lines.append("## 旧 artifact 未修改（只读校验）")
    lines.append("")
    lines.append("| 文件 | SHA-256 前 | SHA-256 后 | 未修改 |")
    lines.append("|---|---|---|---|")
    for k, v in meta["reference_artifacts"].items():
        lines.append(f"| {k} | `{_fmt_opt(v['sha256_before'])}` | `{_fmt_opt(v['sha256_after'])}` | {v['unchanged']} |")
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
    parser = argparse.ArgumentParser(description="Run the real-FEMM 2-D planar 1 MHz single-foil AC probe (V0.1.6).")
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--md", default=str(DEFAULT_MD))
    parser.add_argument("--temp-root", default=str(DEFAULT_TEMP_ROOT))
    parser.add_argument("--time-budget-s", type=float, default=TIME_BUDGET_S)
    parser.add_argument("--no-write", action="store_true", help="run without writing the JSON/MD artifacts")
    args = parser.parse_args(argv)
    cfg = ProbeConfig(time_budget_s=None if args.time_budget_s is None else float(args.time_budget_s))
    result = run_probe(
        cfg,
        out_path=args.out,
        md_path=args.md,
        temp_root=args.temp_root,
        write_artifacts=not args.no_write,
    )
    summary = {
        "status": result["status"],
        "runs_solved": result["summary"]["runs_solved"],
        "runs_planned": result["summary"]["runs_planned"],
        "required_passed": result["summary"]["required_runs_passed"],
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
