#!/usr/bin/env python
"""Multi-level copper-mesh convergence study for the real-FEMM 2-D AC single-foil model.

V0.1.4 (``foil_scan_v014``) used one fixed 0.020 mm copper mesh and the V0.1.3 probe
only compared two copper meshes (0.015 vs 0.025 mm, a noise check).  This script runs a
real multi-level copper-mesh refinement study on 1-2 representative isolated-foil cases
(default: 10 x 0.5 mm and 5 x 0.5 mm, both at 400 kHz and 1 A peak) with at least three
copper-mesh levels (default coarse->fine: 0.030 / 0.020 / 0.012 / 0.008 mm, air mesh
fixed at 0.500 mm and recorded).  Every level is a *real* FEMM 4.2 planar time-harmonic
magnetics solve executed by reusing
``planarmag.solvers.femm.ac_probe.simulate_ac_foil_case`` - no surrogate, no
re-implemented solver, no fabricated numbers.

Plan order / time budget
------------------------
Runs are planned case-major and coarse-to-fine: all mesh levels of the primary case
(10 x 0.5 mm, 400 kHz) first, then the second case.  Before each run the elapsed
case-phase wall time is compared with ``--time-budget-s`` (default 210 s = 3.5 min,
measured from after the FEMM session is acquired so lock waiting is reported separately).
If the budget is exhausted, the remaining runs are recorded in
``metadata.plan.skipped_runs`` and the executed levels are analysed as-is; no run is
ever dropped silently and nothing is extrapolated.

Convergence criterion (fixed before looking at the data)
--------------------------------------------------------
For each case, valid levels = solved levels whose per-level gating checks passed.

* ``relative_changes``: for every adjacent coarse->fine pair among valid levels,
  ``abs_rel_change = |R_ac(fine) - R_ac(coarse)| / R_ac(fine)`` (same convention as the
  V0.1.4 two-mesh noise check), plus signed change and node/element growth ratios.
* ``mesh_refinement_effective``: at least ``min_levels`` (3) valid levels AND nodes and
  elements both strictly increase for every adjacent coarse->fine pair.
* ``finest_two``: the two finest valid levels; meets the threshold when
  ``abs_rel_change <= convergence_tolerance_rel`` (default 1 %).
* ``converged``: every recorded level of the case is valid AND mesh refinement is
  effective AND the finest-two change meets the threshold.

Lock / raw files
----------------
All runs share ONE ``FemmSession`` context so the built-in cross-process file lock
(``D:\\Temp\\19863\\opencode\\femm.lock``) is held for the whole study; it is never
acquired manually here.  Raw ``.fem/.ans`` files go to
``D:\\Temp\\19863\\opencode\\femm_ac_mesh_conv_tmp``, are hashed (SHA-256) and
size-recorded per level, then deleted; only the compact ``raw_cleanup`` manifest survives
in the JSON.

Outputs
-------
``artifacts/data_factory/femm_ac_probe/mesh_convergence_v015.json`` (< 200 KB) and
``mesh_convergence_v015.md``.  Existing artifacts (V0.1.3 probe, V0.1.4 scan) are never
modified; ``foil_scan_v014.json`` is read only for a read-only overlap/reproducibility
check at the shared 0.020 mm level and its SHA-256 is recorded before/after.

Scope / honesty
---------------
L2_FEMM_2D_AC single-foil copper-mesh convergence study.  It is NOT a production AC
adapter, NOT a surrogate training set, has no core / proximity / vias / 3-D / thermal
model, and is NOT_RELEASED for hardware.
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
STUDY_ID = "femm_ac_mesh_convergence_v015"
KIND = "multi_level_copper_mesh_convergence_femm_2d_planar_ac_magnetics_single_foil"
STATUS_VERIFIED = "VERIFIED_LIVE_AC"
STATUS_FAILED = "FAILED"
STATUS_UNVERIFIED = "UNVERIFIED"
ALLOWED_STATUSES = (STATUS_VERIFIED, STATUS_FAILED, STATUS_UNVERIFIED)

ARTIFACT_DIR = ROOT / "artifacts" / "data_factory" / "femm_ac_probe"
DEFAULT_OUT = ARTIFACT_DIR / "mesh_convergence_v015.json"
DEFAULT_MD = ARTIFACT_DIR / "mesh_convergence_v015.md"
DEFAULT_TEMP_ROOT = Path(r"D:\Temp\19863\opencode\femm_ac_mesh_conv_tmp")
V014_JSON = ARTIFACT_DIR / "foil_scan_v014.json"

MAX_JSON_BYTES = 200 * 1024

# Per-level gating tolerances (same as the V0.1.4 foil scan)
KCL_LIMIT = 1e-5
BLOCK_KCL_LIMIT = 1e-5
POWER_LIMIT = 1e-5
# Pre-registered convergence threshold on the two finest copper mesh levels.
CONVERGENCE_TOL_REL = 0.01

CONVERGENCE_RULE = (
    "all recorded levels solved and passed per-level gating checks AND >=min_levels valid levels AND "
    "nodes and elements both strictly increase for every adjacent coarse->fine pair "
    "(mesh_refinement_effective) AND |R_ac(finest) - R_ac(second_finest)| / R_ac(finest) <= threshold_rel"
)


@dataclass(frozen=True)
class MeshConvergenceConfig:
    """Cases, copper-mesh levels and model settings of the single-foil convergence study."""

    # (width_mm, thickness_mm, frequency_khz); first entry is the primary required case.
    cases: tuple[tuple[float, float, float], ...] = ((10.0, 0.5, 400.0), (5.0, 0.5, 400.0))
    # Copper block mesh max element size per level, listed coarse -> fine (strictly decreasing).
    mesh_copper_levels_mm: tuple[float, ...] = (0.030, 0.020, 0.012, 0.008)
    mesh_air_mm: float = 0.5
    box_half_x_m: float = 15.0e-3
    box_half_y_m: float = 10.0e-3
    depth_m: float = 1.0
    current_peak_a: float = 1.0
    rho_ohm_m: float = COPPER_RHO_20_OHM_M
    temperature_c: float = 20.0
    convergence_tol_rel: float = CONVERGENCE_TOL_REL
    min_levels: int = 3
    time_budget_s: float | None = 210.0

    def __post_init__(self) -> None:
        if not isinstance(self.cases, (tuple, list)) or len(self.cases) < 1:
            raise ValueError("cases must contain at least one (width_mm, thickness_mm, frequency_khz) entry")
        if len(self.cases) > 2:
            raise ValueError("this study is scoped to 1-2 representative cases")
        seen_cases: set[tuple[float, float, float]] = set()
        for entry in self.cases:
            if not isinstance(entry, (tuple, list)) or len(entry) != 3:
                raise ValueError(f"each case must be (width_mm, thickness_mm, frequency_khz), got {entry!r}")
            for v in entry:
                if not (isinstance(v, (int, float)) and math.isfinite(v) and v > 0):
                    raise ValueError(f"case values must be positive and finite, got {entry!r}")
            key = (float(entry[0]), float(entry[1]), float(entry[2]))
            if key in seen_cases:
                raise ValueError(f"duplicate case in cases: {entry!r}")
            seen_cases.add(key)
        if not isinstance(self.mesh_copper_levels_mm, (tuple, list)) or len(self.mesh_copper_levels_mm) < 3:
            raise ValueError("mesh_copper_levels_mm must contain at least 3 copper-mesh levels")
        for v in self.mesh_copper_levels_mm:
            if not (isinstance(v, (int, float)) and math.isfinite(v) and v > 0):
                raise ValueError(f"mesh_copper_levels_mm values must be positive and finite, got {v!r}")
        levels = [float(v) for v in self.mesh_copper_levels_mm]
        if len(set(levels)) != len(levels):
            raise ValueError("mesh_copper_levels_mm must not contain duplicates")
        if any(fine >= coarse for coarse, fine in zip(levels, levels[1:])):
            raise ValueError(
                "mesh_copper_levels_mm must be listed coarse -> fine (strictly decreasing element size), "
                f"got {levels!r}"
            )
        for name in (
            "mesh_air_mm",
            "box_half_x_m",
            "box_half_y_m",
            "depth_m",
            "current_peak_a",
            "rho_ohm_m",
        ):
            v = getattr(self, name)
            if not (isinstance(v, (int, float)) and math.isfinite(v) and v > 0):
                raise ValueError(f"{name} must be positive and finite, got {v!r}")
        if not (isinstance(self.temperature_c, (int, float)) and self.temperature_c == 20.0):
            raise ValueError(
                "this study fixes rho at the 20 degC copper value; temperature_c must be 20.0 "
                f"(got {self.temperature_c!r}) and no thermal solve is performed"
            )
        if not (
            isinstance(self.convergence_tol_rel, (int, float))
            and math.isfinite(self.convergence_tol_rel)
            and 0.0 < self.convergence_tol_rel < 1.0
        ):
            raise ValueError(f"convergence_tol_rel must be in (0, 1), got {self.convergence_tol_rel!r}")
        if not (isinstance(self.min_levels, int) and 3 <= self.min_levels <= len(levels)):
            raise ValueError(f"min_levels must be an integer in [3, {len(levels)}], got {self.min_levels!r}")
        if self.time_budget_s is not None:
            if not (
                isinstance(self.time_budget_s, (int, float))
                and math.isfinite(self.time_budget_s)
                and self.time_budget_s > 0
            ):
                raise ValueError(f"time_budget_s must be positive and finite or None, got {self.time_budget_s!r}")
        half_w = 0.5 * max(float(c[0]) for c in self.cases) * 1e-3
        half_t = 0.5 * max(float(c[1]) for c in self.cases) * 1e-3
        if self.box_half_x_m <= half_w + 1e-4:
            raise ValueError("air box half-width too small: need at least 0.1 mm clearance beside the widest foil")
        if self.box_half_y_m <= half_t + 1e-4:
            raise ValueError("air box half-height too small: need at least 0.1 mm clearance above/below the thickest foil")
        min_thickness_mm = min(float(c[1]) for c in self.cases)
        if max(levels) > min_thickness_mm:
            raise ValueError("copper mesh size must not exceed the smallest foil thickness")
        if self.mesh_air_mm > self.box_half_x_m * 1e3 or self.mesh_air_mm > self.box_half_y_m * 1e3:
            raise ValueError("mesh_air_mm is larger than the air box half-size; check units (mm)")

    def case_ids(self) -> list[str]:
        return [case_id_for(w, t, f) for w, t, f in self.cases]

    def to_metadata(self) -> dict[str, Any]:
        return {
            "cases": [
                {
                    "case_id": case_id_for(w, t, f),
                    "width_mm": float(w),
                    "thickness_mm": float(t),
                    "frequency_khz": float(f),
                }
                for w, t, f in self.cases
            ],
            "mesh_copper_levels_mm": [float(v) for v in self.mesh_copper_levels_mm],
            "mesh_copper_levels_order": "coarse -> fine (strictly decreasing maximum copper block element size)",
            "mesh_air_mm": float(self.mesh_air_mm),
            "box_half_x_mm": float(self.box_half_x_m * 1e3),
            "box_half_y_mm": float(self.box_half_y_m * 1e3),
            "depth_m": float(self.depth_m),
            "depth_mm": float(self.depth_m * 1e3),
            "current_peak_a": float(self.current_peak_a),
            "rho_ohm_m": float(self.rho_ohm_m),
            "temperature_c": float(self.temperature_c),
            "mu_r": 1.0,
            "convergence_tolerance_rel": float(self.convergence_tol_rel),
            "min_levels": int(self.min_levels),
            "time_budget_s": None if self.time_budget_s is None else float(self.time_budget_s),
        }


# ---------------------------------------------------------------------------
# Pure helpers (unit-testable without FEMM)
# ---------------------------------------------------------------------------


def _num_tag(value: float) -> str:
    """Compact ASCII number tag: 0.1 -> '0p1', 0.35 -> '0p35', 100 -> '100'."""
    text = f"{float(value):g}"
    return text.replace("-", "m").replace("+", "").replace(".", "p")


def case_id_for(width_mm: float, thickness_mm: float, frequency_khz: float) -> str:
    """Deterministic ASCII case id, e.g. w10mm_t0p5mm_f400khz (same convention as V0.1.4)."""
    cid = f"w{_num_tag(width_mm)}mm_t{_num_tag(thickness_mm)}mm_f{_num_tag(frequency_khz)}khz"
    if _safe_tag(cid) != cid:
        raise ValueError(f"case id {cid!r} is not ASCII alphanumeric/._-")
    return cid


def mesh_tag(mesh_copper_mm: float) -> str:
    """Fixed three-decimal ASCII mesh tag: 0.030 -> '0p030', 0.008 -> '0p008'."""
    text = f"{float(mesh_copper_mm):.3f}"
    return text.replace("-", "m").replace("+", "").replace(".", "p")


def run_id_for(case_id: str, mesh_copper_mm: float) -> str:
    """Unique ASCII run/level id, e.g. w10mm_t0p5mm_f400khz_mc0p030mm."""
    rid = f"{case_id}_mc{mesh_tag(mesh_copper_mm)}mm"
    if _safe_tag(rid) != rid:
        raise ValueError(f"run id {rid!r} is not ASCII alphanumeric/._-")
    return rid


def plan_mesh_runs(config: MeshConvergenceConfig) -> list[dict[str, Any]]:
    """All planned (case, copper-mesh level) runs: case-major, coarse -> fine within a case."""
    plan: list[dict[str, Any]] = []
    for case_index, (w_mm, t_mm, f_khz) in enumerate(config.cases):
        w_mm, t_mm, f_khz = float(w_mm), float(t_mm), float(f_khz)
        cid = case_id_for(w_mm, t_mm, f_khz)
        for mesh_index, mesh_mm in enumerate(config.mesh_copper_levels_mm):
            mesh_mm = float(mesh_mm)
            plan.append(
                {
                    "run_id": run_id_for(cid, mesh_mm),
                    "case_id": cid,
                    "case_index": case_index,
                    "mesh_index": mesh_index,
                    "width_mm": w_mm,
                    "thickness_mm": t_mm,
                    "frequency_khz": f_khz,
                    "width_m": w_mm * 1e-3,
                    "thickness_m": t_mm * 1e-3,
                    "frequency_hz": f_khz * 1e3,
                    "mesh_copper_mm": mesh_mm,
                    "mesh_copper_m": mesh_mm * 1e-3,
                    "elements_across_thickness": t_mm / mesh_mm,
                }
            )
    ids = [p["run_id"] for p in plan]
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate run ids in mesh convergence plan")
    return plan


def spec_for_run(config: MeshConvergenceConfig, entry: Mapping[str, Any]) -> FemmAcFoilSpec:
    """Build the FemmAcFoilSpec for one (case, copper-mesh) run."""
    mesh_m = float(entry["mesh_copper_m"]) if "mesh_copper_m" in entry else float(entry["mesh_copper_mm"]) * 1e-3
    return FemmAcFoilSpec(
        spec_id=f"single_copper_foil_ac_mesh_conv_{entry['run_id']}",
        width_m=float(entry["width_m"]),
        thickness_m=float(entry["thickness_m"]),
        depth_m=float(config.depth_m),
        box_half_x_m=float(config.box_half_x_m),
        box_half_y_m=float(config.box_half_y_m),
        mesh_copper_m=mesh_m,
        mesh_copper_coarse_m=mesh_m,
        mesh_air_m=float(config.mesh_air_mm) * 1e-3,
        rho_ohm_m=float(config.rho_ohm_m),
        mu_r=1.0,
        current_peak_a=float(config.current_peak_a),
        ac_frequencies_hz=(float(entry["frequency_hz"]),),
        precision=1e-9,
        min_angle_deg=30.0,
        acsolver=0,
        circuit_name="foil",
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


def evaluate_level_checks(
    *,
    r_ac_ohm: float,
    r_dc_ohm: float,
    x_ohm: float,
    kcl_current_residual_rel: float,
    kcl_block_current_residual_rel: float,
    power_identity_rel: float,
    kcl_limit: float = KCL_LIMIT,
    block_kcl_limit: float = BLOCK_KCL_LIMIT,
    power_limit: float = POWER_LIMIT,
) -> dict[str, Any]:
    """Per-level gating checks (pure): finiteness/positivity, R_ac >= R_dc, KCL, power identity."""
    vals = (r_ac_ohm, r_dc_ohm, x_ohm, kcl_current_residual_rel, kcl_block_current_residual_rel, power_identity_rel)
    finite = all(isinstance(v, (int, float)) and math.isfinite(v) for v in vals)
    finite_positive = bool(finite and r_ac_ohm > 0 and r_dc_ohm > 0)
    r_ac_ge_r_dc = bool(finite and r_ac_ohm >= r_dc_ohm)
    kcl_current_ok = bool(finite and 0 <= kcl_current_residual_rel <= kcl_limit)
    kcl_block_ok = bool(finite and 0 <= kcl_block_current_residual_rel <= block_kcl_limit)
    power_ok = bool(finite and 0 <= power_identity_rel <= power_limit)
    return {
        "finite_positive": finite_positive,
        "r_ac_ge_r_dc": r_ac_ge_r_dc,
        "kcl_current_ok": kcl_current_ok,
        "kcl_block_current_ok": kcl_block_ok,
        "power_identity_ok": power_ok,
        "passed": bool(finite_positive and r_ac_ge_r_dc and kcl_current_ok and kcl_block_ok and power_ok),
    }


def build_level_record(entry: Mapping[str, Any], rec: Mapping[str, Any], spec: FemmAcFoilSpec) -> dict[str, Any]:
    """Compact level record derived from one real simulate_ac_foil_case() result (pure)."""
    freq = float(entry["frequency_hz"])
    mesh_mm = float(entry["mesh_copper_mm"])
    rec_mesh_mm = float(rec["mesh_copper_mm"])
    if abs(rec_mesh_mm - mesh_mm) > 1e-9:
        raise ValueError(f"solver ran copper mesh {rec_mesh_mm!r} mm but the plan requested {mesh_mm!r} mm")
    r_dc = float(spec.r_dc_analytic_ohm)
    cur = rec["circuit"]["current"]
    volts = rec["circuit"]["voltage"]
    flux = rec["circuit"]["flux_linkage"]
    current = complex(float(cur["re"]), float(cur["im"]))
    voltage = complex(float(volts["re"]), float(volts["im"]))
    if abs(current) == 0.0:
        raise ValueError("circuit current read back as zero; cannot form V/I")
    z = voltage / current
    r_ac, x = float(z.real), float(z.imag)
    z_probe = complex(float(rec["impedance"]["re_ohm"]), float(rec["impedance"]["im_ohm"]))
    vi_consistency_rel = abs(z - z_probe) / max(abs(z), 1e-300)
    f_r_femm = r_ac / r_dc
    ref = ac_reference_factors(spec, freq)
    dev = one_d_deviations(f_r_femm, ref["f_r_symmetric_slab"], ref["f_r_dowell_m1"])
    bcur = rec["losses"]["total_current_block_integral"]
    block_current = complex(float(bcur["re"]), float(bcur["im"]))
    kcl_block = abs(block_current - current) / max(abs(current), 1e-300)
    kcl_cur = float(rec["checks"]["current_residual_rel"])
    power_rel = float(rec["checks"]["power_identity_rel"])
    flags = evaluate_level_checks(
        r_ac_ohm=r_ac,
        r_dc_ohm=r_dc,
        x_ohm=x,
        kcl_current_residual_rel=kcl_cur,
        kcl_block_current_residual_rel=kcl_block,
        power_identity_rel=power_rel,
    )
    return {
        "run_id": str(entry["run_id"]),
        "mesh_copper_mm": mesh_mm,
        "mesh_air_mm": float(spec.mesh_air_m * 1e3),
        "solved": True,
        "mesh": {"nodes": int(rec["mesh"]["nodes"]), "elements": int(rec["mesh"]["elements"])},
        "circuit": {
            "current": {"re": current.real, "im": current.imag},
            "voltage": {"re": voltage.real, "im": voltage.imag},
            "flux_linkage": {"re": float(flux["re"]), "im": float(flux["im"])},
        },
        "impedance": {
            "re_ohm": r_ac,
            "im_ohm": x,
            "magnitude_ohm": float(abs(z)),
            "phase_deg": float(math.degrees(cmath.phase(z))),
        },
        "r_dc_ohm": r_dc,
        "r_ac_ohm": r_ac,
        "x_ohm": x,
        "r_ac_over_r_dc": float(f_r_femm),
        "one_d": {
            "f_r_symmetric_slab": float(ref["f_r_symmetric_slab"]),
            "f_r_dowell_m1": float(ref["f_r_dowell_m1"]),
            "rel_diff_vs_symmetric_slab": float(dev["rel_diff_vs_symmetric_slab"]),
            "rel_diff_vs_dowell_m1": float(dev["rel_diff_vs_dowell_m1"]),
            "between_1d_brackets": bool(dev["between_1d_brackets"]),
        },
        "checks": {
            "kcl_current_residual_rel": kcl_cur,
            "kcl_block_current_residual_rel": float(kcl_block),
            "power_identity_rel": power_rel,
            "vi_consistency_rel": float(vi_consistency_rel),
            "block_resistive_loss_w": float(rec["losses"]["resistive_loss_block_integral_w"]),
            "expected_power_from_circuit_w": float(rec["losses"]["expected_power_from_circuit_w"]),
            **flags,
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
        "mesh_copper_mm": float(entry["mesh_copper_mm"]),
        "mesh_air_mm": None,
        "solved": False,
        "mesh": None,
        "circuit": None,
        "impedance": None,
        "r_dc_ohm": None,
        "r_ac_ohm": None,
        "x_ohm": None,
        "r_ac_over_r_dc": None,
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


def analyze_mesh_case(
    level_records: Sequence[Mapping[str, Any]],
    *,
    threshold_rel: float = CONVERGENCE_TOL_REL,
    min_levels: int = 3,
    planned_levels: int | None = None,
) -> dict[str, Any]:
    """Pure mesh-convergence analysis of one case's recorded copper-mesh levels."""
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
            "change_definition": "abs(R_ac(fine) - R_ac(coarse)) / R_ac(fine) for adjacent coarse->fine copper mesh levels",
            "mesh_refinement_effective_rule": ">=min_levels valid levels AND nodes and elements strictly increase for every adjacent coarse->fine pair",
            "converged_rule": CONVERGENCE_RULE,
        },
    }


def summarize_convergence(
    cases: Sequence[Mapping[str, Any]],
    *,
    threshold_rel: float = CONVERGENCE_TOL_REL,
    min_levels: int = 3,
    skipped_runs: Sequence[Mapping[str, Any]] = (),
    raw_cleanup: Mapping[str, Any] | None = None,
    limitations: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Aggregate per-case convergence verdicts and check/timing summaries (pure)."""
    by_case: dict[str, Any] = {}
    all_levels: list[Mapping[str, Any]] = []
    per_case_timings: dict[str, Any] = {}
    for c in cases:
        cid = str(c["case_id"])
        lv = list(c.get("levels") or [])
        all_levels.extend(lv)
        an = c.get("analysis")
        if an is None:
            an = analyze_mesh_case(lv, threshold_rel=threshold_rel, min_levels=min_levels)
        valid = sorted([r for r in lv if _is_valid_level(r)], key=lambda r: -float(r["mesh_copper_mm"]))
        ft = an.get("finest_two")
        by_case[cid] = {
            "levels_planned": int(an.get("levels_planned", len(lv))),
            "levels_recorded": len(lv),
            "levels_solved": int(an["levels_solved"]),
            "levels_valid": int(an["levels_valid"]),
            "mesh_copper_levels_mm": [float(r["mesh_copper_mm"]) for r in valid],
            "nodes": [int(r["mesh"]["nodes"]) for r in valid],
            "elements": [int(r["mesh"]["elements"]) for r in valid],
            "r_ac_ohm": [float(r["r_ac_ohm"]) for r in valid],
            "r_ac_over_r_dc": [float(r["r_ac_over_r_dc"]) for r in valid],
            "finest_two_from_mesh_mm": None if ft is None else float(ft["from_mesh_mm"]),
            "finest_two_to_mesh_mm": None if ft is None else float(ft["to_mesh_mm"]),
            "finest_two_abs_rel_change": None if ft is None else float(ft["abs_rel_change"]),
            "finest_two_signed_rel_change": None if ft is None else float(ft["signed_rel_change"]),
            "meets_threshold": None if ft is None else bool(ft["meets_threshold"]),
            "mesh_refinement_effective": bool(an["mesh_refinement_effective"]),
            "converged": bool(an["converged"]),
        }
        timed = [r for r in lv if isinstance(r, Mapping) and r.get("solved") is True and r.get("timings_s")]
        per_case_timings[cid] = {
            "solve_s_sum": float(sum(float(r["timings_s"]["solve"]) for r in timed)),
            "run_total_s_sum": float(sum(float(r["timings_s"]["total"]) for r in timed)),
        }

    solved = [r for r in all_levels if isinstance(r, Mapping) and r.get("solved") is True]
    passed = [r for r in solved if (r.get("checks") or {}).get("passed") is True]

    def max_check(key: str) -> float | None:
        vals = []
        for r in solved:
            v = (r.get("checks") or {}).get(key)
            if isinstance(v, (int, float)) and math.isfinite(v):
                vals.append(float(v))
        return max(vals) if vals else None

    rel_changes = [
        by_case[k]["finest_two_abs_rel_change"]
        for k in by_case
        if by_case[k]["finest_two_abs_rel_change"] is not None
    ]
    converged_count = sum(1 for k in by_case if by_case[k]["converged"])
    effective_count = sum(1 for k in by_case if by_case[k]["mesh_refinement_effective"])
    solve_sum = float(sum(float(r["timings_s"]["solve"]) for r in solved if r.get("timings_s")))
    run_total_sum = float(sum(float(r["timings_s"]["total"]) for r in solved if r.get("timings_s")))
    run_totals = [float(r["timings_s"]["total"]) for r in solved if r.get("timings_s")]
    return {
        "cases": len(cases),
        "cases_converged": converged_count,
        "cases_mesh_refinement_effective": effective_count,
        "all_cases_converged": bool(len(cases) > 0 and converged_count == len(cases)),
        "all_cases_mesh_refinement_effective": bool(len(cases) > 0 and effective_count == len(cases)),
        "convergence_threshold_rel": float(threshold_rel),
        "convergence_rule": CONVERGENCE_RULE,
        "max_finest_two_abs_rel_change": max(rel_changes) if rel_changes else None,
        "by_case": by_case,
        "checks": {
            "max_kcl_current_residual_rel": max_check("kcl_current_residual_rel"),
            "max_kcl_block_current_residual_rel": max_check("kcl_block_current_residual_rel"),
            "max_power_identity_rel": max_check("power_identity_rel"),
            "max_vi_consistency_rel": max_check("vi_consistency_rel"),
            "limits": {
                "kcl_current_rel": KCL_LIMIT,
                "kcl_block_current_rel": BLOCK_KCL_LIMIT,
                "power_identity_rel": POWER_LIMIT,
            },
            "all_solved_levels_passed": bool(len(solved) > 0 and len(passed) == len(solved)),
        },
        "timings_s": {
            "levels_solved": len(solved),
            "solve_s_sum": solve_sum,
            "run_total_s_sum": run_total_sum,
            "max_run_total_s": max(run_totals) if run_totals else None,
            "per_case": per_case_timings,
        },
        "skipped_runs": [dict(s) for s in skipped_runs],
        "raw_cleanup": dict(raw_cleanup) if raw_cleanup is not None else None,
        "limitations": list(limitations) if limitations is not None else [],
    }


def classify_convergence_status(
    levels: Sequence[Mapping[str, Any]],
    case_analyses: Sequence[Mapping[str, Any]],
    *,
    session_failed: bool = False,
    extra_checks: Mapping[str, bool] | None = None,
) -> str:
    """VERIFIED_LIVE_AC only when every recorded level passed and every case converged."""
    if session_failed:
        return STATUS_UNVERIFIED
    if not levels:
        return STATUS_UNVERIFIED
    for r in levels:
        if not isinstance(r, Mapping) or r.get("solved") is not True:
            return STATUS_FAILED
        if (r.get("checks") or {}).get("passed") is not True:
            return STATUS_FAILED
    if not case_analyses:
        return STATUS_UNVERIFIED
    for a in case_analyses:
        if a.get("converged") is not True:
            return STATUS_FAILED
    if extra_checks and not all(bool(v) for v in extra_checks.values()):
        return STATUS_FAILED
    return STATUS_VERIFIED


def _limitations(cfg: MeshConvergenceConfig) -> list[str]:
    levels_txt = " / ".join(f"{float(v):g}" for v in cfg.mesh_copper_levels_mm)
    cases_txt = "; ".join(
        f"{case_id_for(w, t, f)} = {float(w):g} mm x {float(t):g} mm at {float(f):g} kHz" for w, t, f in cfg.cases
    )
    return [
        "2-D planar extrusion (depth = %.3f m) of one isolated rectangular foil; no 3-D terminations, vias, leads or end effects."
        % cfg.depth_m,
        "No magnetic core, no neighbouring turns/layers and no explicit return conductor; the A = 0 air-box boundary closes the return flux, so winding-window proximity effect is not represented.",
        "Only the copper block mesh is refined (%s mm, coarse -> fine); the air mesh is fixed at %.3f mm and the air-box / outer-boundary discretisation is NOT part of this convergence study. "
        "FEMM automesh (automesh=0, max element size) adapts locally, so node/element growth is not a uniform h-refinement ratio."
        % (levels_txt, cfg.mesh_air_mm),
        "Convergence threshold %.2f%% on |R_ac(finest) - R_ac(second_finest)| / R_ac(finest) is a pre-registered practical study criterion, not a universal FEMM accuracy guarantee; "
        "no Richardson extrapolation or grid-convergence index (GCI) is computed, and a flat two-finest curve does not prove the exact continuum value."
        % (cfg.convergence_tol_rel * 100.0),
        "Only %d representative single-frequency case(s) at 400 kHz / 0.5 mm thickness family (%s); no convergence claim is made for 100 kHz, 0.1 mm thin foils, 20 mm widths or other geometries."
        % (len(cfg.cases), cases_txt),
        "R_dc is the 0 Hz analytic value rho*depth/(w*t) (rho fixed at the 20 degC copper constant); no separate FEMM 0 Hz anchor is solved per mesh level and no thermal or temperature-rise effect is modeled.",
        "1-D references assume infinite width (symmetric double-sided slab Re[(z/2)coth(z/2)] and one-sided Dowell m=1 Re[z coth z]); the 2-D finite-width foil also carries edge current crowding, so deviations from 1-D are expected and the 1-D comparison is informational, not a gating condition.",
        "Raw .fem/.ans files for every level were hashed and deleted after the study; only the manifest in raw_cleanup (and each level's raw_files) is kept, so re-inspection needs a script rerun.",
        "L2_FEMM_2D_AC single-foil copper-mesh convergence study only: NOT a production AC adapter, NOT surrogate training data (no train/test split is defined here), NOT 3-D, and NOT_RELEASED for hardware.",
    ]


def _overlap_with_v014(cases: Sequence[Mapping[str, Any]], v014_path: Path) -> dict[str, Any]:
    """Read-only comparison against foil_scan_v014 at the shared 0.020 mm copper mesh."""
    if not v014_path.exists():
        return {"available": False, "note": f"reference scan not found: {v014_path.name}"}
    try:
        d = json.loads(v014_path.read_text(encoding="utf-8"))
        v014_cases = {c["case_id"]: c for c in d.get("cases", []) if c.get("solved") is True}
        items: list[dict[str, Any]] = []
        for c in cases:
            cid = str(c["case_id"])
            v = v014_cases.get(cid)
            if v is None:
                continue
            mesh_v = float(v["mesh_copper_mm"])
            for lv in c.get("levels") or []:
                if lv.get("solved") is not True:
                    continue
                if abs(float(lv["mesh_copper_mm"]) - mesh_v) > 1e-9:
                    continue
                r_new, r_old = float(lv["r_ac_ohm"]), float(v["r_ac_ohm"])
                items.append(
                    {
                        "case_id": cid,
                        "run_id": str(lv["run_id"]),
                        "mesh_copper_mm": float(lv["mesh_copper_mm"]),
                        "r_ac_v015_ohm": r_new,
                        "r_ac_v014_ohm": r_old,
                        "rel_diff": (r_new - r_old) / r_old,
                        "nodes_v015": int(lv["mesh"]["nodes"]),
                        "nodes_v014": int(v["mesh"]["nodes"]),
                        "elements_v015": int(lv["mesh"]["elements"]),
                        "elements_v014": int(v["mesh"]["elements"]),
                        "mesh_counts_match": bool(
                            int(lv["mesh"]["nodes"]) == int(v["mesh"]["nodes"])
                            and int(lv["mesh"]["elements"]) == int(v["mesh"]["elements"])
                        ),
                    }
                )
        return {
            "available": bool(items),
            "v014_status": d.get("status"),
            "note": (
                "same (w, t, f) and same 0.020 mm copper / 0.5 mm air mesh as foil_scan_v014; "
                "reproducibility check of the reused ac_probe model, not a convergence proof"
            ),
            "cases": items,
            "max_abs_rel_diff": max((abs(i["rel_diff"]) for i in items), default=None),
            "all_mesh_counts_match": bool(items) and all(i["mesh_counts_match"] for i in items),
        }
    except Exception as exc:
        return {"available": False, "error": f"{type(exc).__name__}: {exc}"}


def _write_outputs(result: dict[str, Any], out_path: Path, md_path: Path) -> None:
    write_json(out_path, result)
    write_text(md_path, render_markdown(result, json_path=out_path))


def run_mesh_convergence(
    config: MeshConvergenceConfig | None = None,
    *,
    out_path: str | Path = DEFAULT_OUT,
    md_path: str | Path = DEFAULT_MD,
    temp_root: str | Path = DEFAULT_TEMP_ROOT,
    write_artifacts: bool = True,
    v014_json_path: str | Path = V014_JSON,
) -> dict[str, Any]:
    """Run the real multi-level copper-mesh convergence study, clean raw files, write JSON + MD."""
    cfg = config or MeshConvergenceConfig()
    started = datetime.now(timezone.utc)
    t_all = time.perf_counter()
    out_file, md_file = Path(out_path), Path(md_path)
    tmp_root = Path(temp_root)
    if not str(tmp_root).isascii():
        raise ValueError(f"temp_root must be an ASCII path for FEMM, got {tmp_root}")
    plan = plan_mesh_runs(cfg)
    v014_path = Path(v014_json_path)
    v014_sha_before = sha256_file(v014_path) if v014_path.exists() else None

    env = femm_environment()
    try:
        pyfemm_version = importlib.metadata.version("pyfemm")
    except Exception:
        pyfemm_version = None

    tmp_root.mkdir(parents=True, exist_ok=True)
    preexisting = sorted(p.name for p in tmp_root.iterdir())
    run_dir = Path(tempfile.mkdtemp(prefix="run_", dir=str(tmp_root)))

    levels_by_case: dict[str, list[dict[str, Any]]] = {cid: [] for cid in cfg.case_ids()}
    skipped: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    session_error: str | None = None
    session_enter_s = 0.0
    cases_phase_s = 0.0

    if not env.get("available"):
        errors.append(
            {"stage": "environment", "case_id": None, "message": f"FEMM/pyfemm environment unavailable: {env.get('error')}"}
        )
        for entry in plan:
            skipped.append(
                {
                    "run_id": entry["run_id"],
                    "case_id": entry["case_id"],
                    "mesh_copper_mm": float(entry["mesh_copper_mm"]),
                    "reason": "femm_environment_unavailable",
                }
            )
    else:
        try:
            t_enter = time.perf_counter()
            with FemmSession() as session:  # one shared session; built-in lock held throughout
                session_enter_s = time.perf_counter() - t_enter
                t_cases = time.perf_counter()
                for entry in plan:
                    elapsed_cases = time.perf_counter() - t_cases
                    if cfg.time_budget_s is not None and elapsed_cases > float(cfg.time_budget_s):
                        skipped.append(
                            {
                                "run_id": entry["run_id"],
                                "case_id": entry["case_id"],
                                "mesh_copper_mm": float(entry["mesh_copper_mm"]),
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
                            mesh_copper_m=float(entry["mesh_copper_m"]),
                        )
                        levels_by_case[entry["case_id"]].append(build_level_record(entry, rec, spec))
                    except FemmAcProbeError as exc:
                        levels_by_case[entry["case_id"]].append(failed_level_record(entry, exc.stage, str(exc)))
                        errors.append(
                            {"stage": exc.stage, "case_id": entry["case_id"], "run_id": entry["run_id"], "message": str(exc)}
                        )
                    except Exception as exc:  # unexpected real failure; recorded, never fabricated
                        levels_by_case[entry["case_id"]].append(
                            failed_level_record(entry, "unexpected", f"{type(exc).__name__}: {exc}")
                        )
                        errors.append(
                            {
                                "stage": "unexpected",
                                "case_id": entry["case_id"],
                                "run_id": entry["run_id"],
                                "message": f"{type(exc).__name__}: {exc}",
                            }
                        )
                cases_phase_s = time.perf_counter() - t_cases
        except Exception as exc:  # FemmSession open/close failure (e.g. lock timeout)
            session_error = f"FemmSession failure: {type(exc).__name__}: {exc}"
            errors.append({"stage": "session", "case_id": None, "message": session_error})
            done_ids = {r["run_id"] for lv in levels_by_case.values() for r in lv}
            skipped_ids = {s["run_id"] for s in skipped}
            for entry in plan:
                if entry["run_id"] not in done_ids and entry["run_id"] not in skipped_ids:
                    skipped.append(
                        {
                            "run_id": entry["run_id"],
                            "case_id": entry["case_id"],
                            "mesh_copper_mm": float(entry["mesh_copper_mm"]),
                            "reason": "femm_session_unavailable",
                        }
                    )

    # ---- raw artifact manifest, per-level attachment and cleanup (always attempted) ----
    manifest = _collect_manifest(run_dir)
    for lv in levels_by_case.values():
        for r in lv:
            rid = str(r["run_id"])
            r["raw_files"] = [e for e in manifest if e["name"] in (f"{rid}.fem", f"{rid}.ans")]
    cleanup = _cleanup_run_dir(run_dir, manifest)
    temp_root_removed = False
    if tmp_root.exists() and not any(tmp_root.iterdir()):
        try:
            tmp_root.rmdir()
            temp_root_removed = True
        except OSError:
            temp_root_removed = False
    raw_cleanup: dict[str, Any] = {
        "policy": "raw .fem/.ans written under an ASCII temp dir, hashed (SHA-256) and size-recorded per level, then deleted; only this manifest is kept",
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
        and not raw_cleanup["temp_dir_exists_after_cleanup"]
    )
    summary_raw = {k: v for k, v in raw_cleanup.items() if k != "files"}

    # ---- per-case records + convergence analysis ----
    cases: list[dict[str, Any]] = []
    for case_index, (w_mm, t_mm, f_khz) in enumerate(cfg.cases):
        w_mm, t_mm, f_khz = float(w_mm), float(t_mm), float(f_khz)
        cid = case_id_for(w_mm, t_mm, f_khz)
        first_entry = next(e for e in plan if e["case_id"] == cid)
        ref_spec = spec_for_run(cfg, first_entry)
        ref = ac_reference_factors(ref_spec, f_khz * 1e3)
        levels = levels_by_case[cid]
        analysis = analyze_mesh_case(
            levels,
            threshold_rel=cfg.convergence_tol_rel,
            min_levels=cfg.min_levels,
            planned_levels=len(cfg.mesh_copper_levels_mm),
        )
        cases.append(
            {
                "case_id": cid,
                "case_index": case_index,
                "representative": bool(case_index == 0),
                "width_mm": w_mm,
                "thickness_mm": t_mm,
                "frequency_khz": f_khz,
                "width_m": w_mm * 1e-3,
                "thickness_m": t_mm * 1e-3,
                "frequency_hz": f_khz * 1e3,
                "r_dc_ohm": float(ref_spec.r_dc_analytic_ohm),
                "r_dc_basis": "analytic rho*depth/(w*t) at 0 Hz (rho fixed at 20 degC copper value)",
                "skin_depth_m": float(ref["skin_depth_m"]),
                "penetration_ratio_delta": float(ref["penetration_ratio_delta"]),
                "one_d_reference": {
                    "f_r_symmetric_slab": float(ref["f_r_symmetric_slab"]),
                    "f_r_dowell_m1": float(ref["f_r_dowell_m1"]),
                },
                "levels": levels,
                "analysis": analysis,
            }
        )

    limitations = _limitations(cfg)
    summary = summarize_convergence(
        cases,
        threshold_rel=cfg.convergence_tol_rel,
        min_levels=cfg.min_levels,
        skipped_runs=skipped,
        raw_cleanup=summary_raw,
        limitations=limitations,
    )
    all_levels = [r for c in cases for r in c["levels"]]

    # ---- status / rationale ----
    if not env.get("available"):
        status = STATUS_UNVERIFIED
        rationale = (
            "No real FEMM AC run was possible (environment unavailable); only failure evidence is recorded, "
            "no mesh-convergence numbers are claimed."
        )
    else:
        extra_checks = {
            "all_cases_converged": bool(summary["all_cases_converged"]),
            "all_cases_mesh_refinement_effective": bool(summary["all_cases_mesh_refinement_effective"]),
        }
        status = classify_convergence_status(
            all_levels,
            [c["analysis"] for c in cases],
            session_failed=session_error is not None,
            extra_checks=extra_checks,
        )
        n_solved = sum(1 for r in all_levels if r.get("solved") is True)
        if status == STATUS_VERIFIED:
            rationale = (
                f"Real FEMM 4.2 planar AC magnetics solved {n_solved}/{len(plan)} planned copper-mesh run(s) across "
                f"{len(cases)} representative case(s) (skipped={len(skipped)}); every recorded level passed per-level gating "
                "checks (finite positive values, R_ac >= R_dc, prescribed-current KCL, block-current KCL, power identity), "
                f"nodes and elements strictly grew at every adjacent coarse->fine copper-mesh level, and on the finest two "
                f"executed copper meshes |dR_ac|/R_ac <= {cfg.convergence_tol_rel * 100:g}% for every case. "
                "VERIFIED_LIVE_AC covers only this bounded 2-D single-foil copper-mesh convergence study."
            )
            if skipped:
                rationale += " Runs were reduced under the documented time-budget rule (see metadata.plan.skipped_runs)."
        elif status == STATUS_FAILED:
            failed_ids = [
                str(r["run_id"])
                for r in all_levels
                if r.get("solved") is not True or (r.get("checks") or {}).get("passed") is not True
            ]
            not_converged = [c["case_id"] for c in cases if c["analysis"]["converged"] is not True]
            not_effective = [c["case_id"] for c in cases if c["analysis"]["mesh_refinement_effective"] is not True]
            parts: list[str] = []
            if failed_ids:
                parts.append("failed level runs: " + ", ".join(failed_ids))
            if not_converged:
                parts.append("cases not converged at the pre-registered criterion: " + ", ".join(not_converged))
            if not_effective and not not_converged:
                parts.append("mesh refinement not effective: " + ", ".join(not_effective))
            rationale = "Real FEMM runs completed but gating/convergence expectations were not met: " + "; ".join(parts)
        else:
            rationale = (
                "The real FEMM session failed before a complete study could run; see errors. "
                "No convergence numbers are claimed for failed runs."
            )

    # ---- v014 read-only overlap/reproducibility sanity check ----
    v014_sha_after = sha256_file(v014_path) if v014_path.exists() else None
    overlap = _overlap_with_v014(cases, v014_path)
    v014_ref = {
        "path": "artifacts/data_factory/femm_ac_probe/foil_scan_v014.json",
        "read_only": True,
        "sha256_before": v014_sha_before,
        "sha256_after": v014_sha_after,
        "unchanged": bool(
            v014_sha_before is not None and v014_sha_before == v014_sha_after
        ),
        "overlap_check": overlap,
        "note": "V0.1.4 foil scan is kept unmodified and only read for provenance and a 0.020 mm reproducibility check.",
    }

    timings = {
        "session_enter_s": float(session_enter_s),
        "cases_phase_s": float(cases_phase_s),
        "total_s": float(time.perf_counter() - t_all),
    }
    finished = datetime.now(timezone.utc)
    meta: dict[str, Any] = {
        "timestamps_utc": {
            "started": started.isoformat(),
            "finished": finished.isoformat(),
            "elapsed_s": float((finished - started).total_seconds()),
        },
        "solver": {
            "name": "FEMM 4.2 22Oct2023 (fkern magnetics, time-harmonic planar)",
            "interface": (
                "pyfemm mi_*/mo_* API via ac_probe.simulate_ac_foil_case inside one "
                "planarmag.solvers.femm.adapter.FemmSession (built-in cross-process lock + ASCII staging)"
            ),
            "femm_environment": env,
            "pyfemm_version": pyfemm_version,
            "tier_tag": "L2_FEMM_2D_AC_MESH_CONVERGENCE",
            "model_scope": "2-D planar time-harmonic magnetics with eddy currents; one isolated solid copper foil in a series circuit; copper block mesh refined, air mesh fixed",
            "reused_api": {
                "FemmAcFoilSpec": "planarmag.solvers.femm.ac_probe",
                "simulate_ac_foil_case": "planarmag.solvers.femm.ac_probe",
                "ac_reference_factors": "planarmag.solvers.femm.ac_probe",
            },
        },
        "model": {
            "settings": cfg.to_metadata(),
            "geometry": {
                "foil_center_mm": [0.0, 0.0],
                "air_box_half_x_mm": float(cfg.box_half_x_m * 1e3),
                "air_box_half_y_mm": float(cfg.box_half_y_m * 1e3),
                "depth_m": float(cfg.depth_m),
                "depth_mm": float(cfg.depth_m * 1e3),
                "outer_boundary": "A = 0 on all four box sides (Prescribed A, A0=0)",
            },
            "material": {
                "rho_ohm_m": float(cfg.rho_ohm_m),
                "sigma_s_per_m": 1.0 / float(cfg.rho_ohm_m),
                "sigma_ms_per_m": 1.0 / float(cfg.rho_ohm_m) / 1e6,
                "mu_r": 1.0,
                "temperature_c": float(cfg.temperature_c),
                "note": "copper rho fixed at the 20 degC constant; FEMM Cduct is passed in MS/m",
            },
            "excitation": {
                "circuit_name": "foil",
                "connection": "series",
                "turns": 1,
                "current_peak_a": float(cfg.current_peak_a),
            },
            "mesh": {
                "copper_block_mesh_levels_mm": [float(v) for v in cfg.mesh_copper_levels_mm],
                "air_mesh_mm": float(cfg.mesh_air_mm),
                "rule": (
                    "copper block max element size varies over the listed coarse->fine levels (automesh=0); "
                    "air block mesh and air box are identical at every level"
                ),
            },
            "solver_settings": {
                "precision": 1e-9,
                "min_angle_deg": 30.0,
                "acsolver": 0,
                "units": "millimeters",
                "problem_type": "planar",
                "frequency_hz": sorted({float(f) * 1e3 for _, _, f in cfg.cases}),
            },
            "r_dc_basis": "analytic 0 Hz: rho_ohm_m * depth_m / (width_m * thickness_m)",
            "convergence_criterion": {
                "threshold_rel": float(cfg.convergence_tol_rel),
                "min_levels": int(cfg.min_levels),
                "change_definition": "abs(R_ac(fine) - R_ac(coarse)) / R_ac(fine) for adjacent coarse->fine copper mesh levels",
                "mesh_refinement_effective_rule": ">=min_levels valid levels AND nodes and elements strictly increase for every adjacent coarse->fine pair",
                "converged_rule": CONVERGENCE_RULE,
                "pre_registered": True,
            },
        },
        "plan": {
            "planned_run_count": len(plan),
            "planned_runs": [
                {
                    "run_id": p["run_id"],
                    "case_id": p["case_id"],
                    "mesh_copper_mm": float(p["mesh_copper_mm"]),
                    "elements_across_thickness": float(p["elements_across_thickness"]),
                }
                for p in plan
            ],
            "run_order": "case-major, copper mesh coarse->fine within each case (primary 10 x 0.5 mm case first)",
            "executed_run_ids": [r["run_id"] for c in cases for r in c["levels"]],
            "skipped_runs": skipped,
            "reduced_due_to_time_budget": bool(skipped),
            "reduction_note": (
                None
                if not skipped
                else (
                    f"{len(skipped)} of {len(plan)} planned copper-mesh run(s) were not executed "
                    f"(time_budget_s={cfg.time_budget_s}, measured from after the FEMM session is acquired; "
                    "see skipped_runs). No numbers are extrapolated for skipped levels."
                )
            ),
        },
        "reference_artifacts": {"foil_scan_v014": v014_ref},
    }

    result: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "study_id": STUDY_ID,
        "kind": KIND,
        "status": status,
        "status_meaning": {
            STATUS_VERIFIED: (
                "every recorded copper-mesh level solved in real FEMM and passed per-level gating post-checks, "
                "nodes and elements strictly grew at every adjacent coarse->fine level, and the finest two levels "
                "agree in R_ac within the recorded threshold for every case"
            ),
            STATUS_FAILED: (
                "real FEMM runs completed but at least one recorded level failed a gating post-check, or at least one "
                "case did not meet the mesh-growth / finest-two convergence criterion (see cases[].analysis, errors)"
            ),
            STATUS_UNVERIFIED: (
                "FEMM/pyfemm unavailable or the FEMM session failed before a complete study could run; no convergence "
                "numbers are claimed for failed runs"
            ),
        },
        "metadata": meta,
        "cases": cases,
        "summary": summary,
        "raw_cleanup": raw_cleanup,
        "errors": errors,
        "status_rationale": rationale,
        "limitations": limitations,
        "artifacts_written": {"json": None, "md": None},
        "timings_s": timings,
    }

    if write_artifacts:
        result["artifacts_written"] = {"json": str(out_file), "md": str(md_file)}
        _write_outputs(result, out_file, md_file)
    return result


# ---------------------------------------------------------------------------
# Markdown rendering (strictly from the result dictionary)
# ---------------------------------------------------------------------------


def _pct(value: float | None, digits: int = 3) -> str:
    if value is None:
        return "-"
    return f"{float(value) * 100:+.{digits}f}%"


def _pct_abs(value: float | None, digits: int = 3) -> str:
    if value is None:
        return "-"
    return f"{abs(float(value)) * 100:.{digits}f}%"


def _sci(value: float | None) -> str:
    if value is None:
        return "-"
    return f"{float(value):.2e}"


def _opt_g(value: float | None) -> str:
    if value is None:
        return "-"
    return f"{float(value):g}"


def _finite_opt(value: float | None, fmt: str = ".6g") -> str:
    if value is None:
        return "-"
    return format(float(value), fmt)


def render_markdown(result: Mapping[str, Any], *, json_path: str | Path | None = None) -> str:
    """Short human-readable summary generated strictly from the result dictionary."""
    meta = result["metadata"]
    summary = result["summary"]
    cases = result["cases"]
    plan = meta["plan"]
    model = meta["model"]
    settings = model["settings"]
    raw = result["raw_cleanup"]
    timings = result.get("timings_s", {})
    levels = [float(v) for v in settings["mesh_copper_levels_mm"]]
    tol = float(settings["convergence_tolerance_rel"])
    lines: list[str] = []

    lines.append("# FEMM 2-D 交流单铜箔多档铜网格收敛研究（mesh_convergence_v015，L2）")
    lines.append("")
    lines.append(f"- **状态：`{result['status']}`** — {result['status_rationale']}")
    lines.append(
        f"- 生成时间（UTC）：`{meta['timestamps_utc']['finished']}`；总耗时 {meta['timestamps_utc']['elapsed_s']:.1f} s"
        f"（case 求解阶段 {timings.get('cases_phase_s', 0.0):.1f} s；会话/锁等待及 FEMM 启动 {timings.get('session_enter_s', 0.0):.1f} s）"
    )
    solver = meta["solver"]
    lines.append(
        f"- 求解器：{solver['name']}；pyfemm `{solver.get('pyfemm_version')}`；每个档位调用真实 "
        f"`ac_probe.simulate_ac_foil_case`（单个 `FemmSession` 内置跨进程锁）"
    )
    lines.append(
        "- 口径：2-D planar 时谐磁问题（`newdocument(0)` + `mi_*`/`mo_*`），含涡流；单根孤立铜箔截面、外侧 `A = 0`；"
        "**L2 研究网格收敛数据，不是生产 AC 适配器、不是代理模型训练集、不是 3-D、不是硬件发布（NOT_RELEASED）**"
    )
    lines.append("- 数据：`mesh_convergence_v015.json`（同目录）；本文件由 `scripts/run_femm_ac_mesh_convergence.py` 根据该 JSON 自动生成")
    lines.append("")

    lines.append("## 模型、网格档位与收敛判据")
    lines.append("")
    case_txt = "；".join(
        f"{c['case_id']}（w = {c['width_mm']:g} mm × t = {c['thickness_mm']:g} mm，f = {c['frequency_khz']:g} kHz）"
        for c in cases
    )
    lines.append(f"- 代表 case：{case_txt}")
    lines.append(
        f"- 铜箔块网格档位（粗→细，逐档细化）：{' / '.join(f'{v:g}' for v in levels)} mm；"
        f"空气网格固定 {settings['mesh_air_mm']:g} mm（不参与收敛判定，所有档位相同）；"
        f"FEMM automesh=0、最大单元尺寸法、最小角 {model['solver_settings']['min_angle_deg']:g}°、精度 {model['solver_settings']['precision']:g}"
    )
    if cases:
        c0 = cases[0]
        delta_mm = float(c0["skin_depth_m"]) * 1e3
        t_mm0 = float(c0["thickness_mm"])
        per_level = " / ".join(
            f"{v / delta_mm:.3f}δ（≈{t_mm0 / v:.1f} 单元/厚度）" for v in levels
        )
        lines.append(
            f"- 参考趋肤深度（{c0['frequency_khz']:g} kHz，ρ = {settings['rho_ohm_m']:g} Ω·m，μr = 1）：δ = {delta_mm * 1e3:.2f} µm；"
            f"各档最大单元尺寸 = {per_level}"
        )
    geo = model["geometry"]
    mat = model["material"]
    lines.append(
        f"- 几何：铜箔居中于 {2 * geo['air_box_half_x_mm']:g} mm × {2 * geo['air_box_half_y_mm']:g} mm 空气盒；"
        f"挤出深度 depth = {geo['depth_m']:g} m（深度 {geo['depth_mm']:g} mm）；外边界 A = 0"
    )
    lines.append(
        f"- 材料/激励：ρ = {mat['rho_ohm_m']:g} Ω·m（{mat['temperature_c']:g} °C 固定值，无热求解）→ σ = {mat['sigma_ms_per_m']:.4f} MS/m；"
        f"μr = {mat['mu_r']:g}；串联单匝、峰值电流 {model['excitation']['current_peak_a']:g} A；R_dc 取 0 Hz 解析式 ρ·depth/(w·t)"
    )
    lines.append(
        f"- 预注册判据：最细两档 R_ac 相对变化 |R_ac(细) − R_ac(较粗)| / R_ac(细) ≤ {tol * 100:g}%；"
        "网格增长有效 = 至少 "
        f"{settings['min_levels']} 档有效结果且每对相邻粗→细档的节点数与单元数都严格增长；"
        "converged = 该 case 所有已记录档位求解且校验通过 且 网格增长有效 且 最细两档满足阈值"
    )
    lines.append(
        f"- 计划/执行：计划 {plan['planned_run_count']} 个档位运行，实际记录 {len(plan['executed_run_ids'])} 个，"
        f"跳过 {len(plan['skipped_runs'])} 个；时间盒 {_opt_g(settings['time_budget_s'])} s（从取得 FEMM 会话后计时，锁等待单独记录）；"
        f"运行顺序：{plan['run_order']}"
    )
    if plan.get("reduction_note"):
        lines.append(f"- 缩减说明：{plan['reduction_note']}")
    lines.append("")

    lines.append("## 逐档真实 FEMM 求解结果")
    lines.append("")
    hdr = [
        "case",
        "铜网格(mm)",
        "节点/单元",
        "Re(Z)=R_ac (Ω)",
        "Im(Z)=X (Ω)",
        "R_ac/R_dc",
        "1-D 对称平板",
        "Dowell m=1",
        "vs 对称1-D",
        "vs Dowell",
        "KCL残差",
        "功率残差",
        "solve(s)",
        "total(s)",
    ]
    lines.append("| " + " | ".join(hdr) + " |")
    lines.append("|---|" + "---:|" * (len(hdr) - 1))
    any_level = False
    for c in cases:
        for lv in c["levels"]:
            if lv.get("solved") is not True:
                lines.append(
                    f"| {lv['run_id']} | {lv['mesh_copper_mm']:g} | FAILED: {_md_cell(lv['error'])} |"
                    + " |" * (len(hdr) - 3)
                )
                continue
            any_level = True
            o = lv["one_d"]
            ch = lv["checks"]
            t = lv["timings_s"]
            row = [
                c["case_id"],
                f"{lv['mesh_copper_mm']:g}",
                f"{lv['mesh']['nodes']}/{lv['mesh']['elements']}",
                f"{lv['r_ac_ohm']:.6g}",
                f"{lv['x_ohm']:.6g}",
                f"{lv['r_ac_over_r_dc']:.4f}",
                f"{o['f_r_symmetric_slab']:.4f}",
                f"{o['f_r_dowell_m1']:.4f}",
                _pct(o["rel_diff_vs_symmetric_slab"], 2),
                _pct(o["rel_diff_vs_dowell_m1"], 2),
                _sci(ch["kcl_current_residual_rel"]),
                _sci(ch["power_identity_rel"]),
                f"{t['solve']:.2f}",
                f"{t['total']:.2f}",
            ]
            lines.append("| " + " | ".join(row) + " |")
    if not any_level:
        lines.append("本次没有获得任何真实 FEMM 求解结果；未编造任何数值。")
    lines.append("")
    lines.append(
        "约定：`mo_getcircuitproperties` 返回 `[I, V, flux]`（复相量，峰值电流 1 A）；`R_ac = Re(V/I)`，`X = Im(V/I)`；"
        "每档原始复 V/I 见 JSON 的 `cases[].levels[].circuit`。AC 下 FEMM 电阻损耗块积分（类型 4）为峰值电流对应的时间平均损耗 `0.5·Re(V·I*)`。"
        "1-D 参考为无限宽平板：对称双面场 `Re[(z/2)coth(z/2)]` 与单面 Dowell m=1 `Re[z·coth z]`，`z = (1+j)·t/δ`；仅作信息性对照，不作门控。"
    )
    lines.append("")

    lines.append("## 相邻档相对变化与网格增长（粗→细）")
    lines.append("")
    hdr2 = [
        "case",
        "粗→细 (mm)",
        "R_ac 粗 (Ω)",
        "R_ac 细 (Ω)",
        "abs(ΔR_ac)/R_ac(细)",
        "带符号变化",
        "节点增长",
        "单元增长",
        "逐档增长",
    ]
    lines.append("| " + " | ".join(hdr2) + " |")
    lines.append("|---|---:|" + "---:|" * (len(hdr2) - 2))
    for c in cases:
        rc_list = c["analysis"]["relative_changes"]
        if not rc_list:
            lines.append(f"| {c['case_id']} | 有效档位不足（{c['analysis']['levels_valid']} 档） |" + " - |" * (len(hdr2) - 1))
            continue
        for rc in rc_list:
            row = [
                c["case_id"],
                f"{rc['from_mesh_mm']:g} → {rc['to_mesh_mm']:g}",
                f"{rc['from_r_ac_ohm']:.7g}",
                f"{rc['to_r_ac_ohm']:.7g}",
                _pct_abs(rc["abs_rel_change"]),
                _pct(rc["signed_rel_change"]),
                f"{rc['from_nodes']} → {rc['to_nodes']} (×{rc['nodes_ratio']:.3f})",
                f"{rc['from_elements']} → {rc['to_elements']} (×{rc['elements_ratio']:.3f})",
                "是" if rc["mesh_grown"] else "否",
            ]
            lines.append("| " + " | ".join(row) + " |")
    lines.append("")

    lines.append(f"## 收敛判定（最细两档，阈值 {tol * 100:g}%）")
    lines.append("")
    hdr3 = [
        "case",
        "最细两档 (mm)",
        "节点 粗→细",
        "单元 粗→细",
        "R_ac 粗 (Ω)",
        "R_ac 细 (Ω)",
        "最细两档相对变化",
        "满足阈值",
        "网格增长有效",
        "收敛 converged",
    ]
    lines.append("| " + " | ".join(hdr3) + " |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|---|---|---|")
    for c in cases:
        an = c["analysis"]
        ft = an["finest_two"]
        if ft is None:
            lines.append(
                f"| {c['case_id']} | 有效档位不足（{an['levels_valid']} 档） | - | - | - | - | - | - | {an['mesh_refinement_effective']} | {an['converged']} |"
            )
            continue
        row = [
            c["case_id"],
            f"{ft['from_mesh_mm']:g} → {ft['to_mesh_mm']:g}",
            f"{ft['from_nodes']} → {ft['to_nodes']}",
            f"{ft['from_elements']} → {ft['to_elements']}",
            f"{ft['from_r_ac_ohm']:.7g}",
            f"{ft['to_r_ac_ohm']:.7g}",
            _pct_abs(ft["abs_rel_change"]),
            "是" if ft["meets_threshold"] else "否",
            "是" if an["mesh_refinement_effective"] else "否",
            "是" if an["converged"] else "否",
        ]
        lines.append("| " + " | ".join(row) + " |")
    lines.append("")
    lines.append(
        f"- 汇总：{summary['cases_converged']}/{summary['cases']} 个 case 收敛（all_cases_converged={summary['all_cases_converged']}）；"
        f"网格增长有效 {summary['cases_mesh_refinement_effective']}/{summary['cases']}；"
        f"最细两档最大相对变化 {_pct_abs(summary['max_finest_two_abs_rel_change'])}（阈值 {tol * 100:g}%）"
    )
    for c in cases:
        an = c["analysis"]
        mg = an["mesh_growth"]
        lines.append(
            f"- {c['case_id']}：有效档位 {an['levels_valid']}/{an['levels_recorded']}（计划 {an['levels_planned']}）；"
            f"相邻档 {mg['pairs_grown']}/{mg['pairs_checked']} 对节点与单元均严格增长"
            f"（nodes_strictly_increasing={mg['nodes_strictly_increasing']}，elements_strictly_increasing={mg['elements_strictly_increasing']}）；"
            f"mesh_refinement_effective={an['mesh_refinement_effective']}，converged={an['converged']}"
        )
        rcs = an.get("relative_changes") or []
        if len(rcs) >= 2:
            seq = [float(r["abs_rel_change"]) for r in rcs]
            signed = [float(r["signed_rel_change"]) for r in rcs]
            dec = all(b < a for a, b in zip(seq, seq[1:]))
            same_dir = all(s < 0.0 for s in signed) or all(s > 0.0 for s in signed)
            note = (
                f"  - 相邻档相对变化幅度序列：{' → '.join(_pct_abs(v) for v in seq)}（幅度严格递减={dec}）；"
                f"R_ac 随网格细化方向一致={same_dir}（signed: {' → '.join(_pct(v, 3) for v in signed)}）"
            )
            if not dec:
                note += "；幅度并非严格递减，收敛判定只依据预注册的最细两档阈值与逐档网格增长，不作外推"
            lines.append(note)
    lines.append("")

    lines.append("## 与 1-D 参考的偏差（信息性，不作门控）")
    lines.append("")
    for c in cases:
        valid = [lv for lv in c["levels"] if lv.get("solved") is True]
        if not valid:
            lines.append(f"- {c['case_id']}：无已解档位")
            continue
        finest = sorted(valid, key=lambda lv: float(lv["mesh_copper_mm"]))[0]
        o = finest["one_d"]
        lines.append(
            f"- {c['case_id']}（最细档 {finest['mesh_copper_mm']:g} mm）：R_ac/R_dc = {finest['r_ac_over_r_dc']:.4f}；"
            f"相对双面对称 1-D 平板 {o['f_r_symmetric_slab']:.4f} 偏高 {_pct(o['rel_diff_vs_symmetric_slab'], 2)}，"
            f"相对单面 Dowell m=1 {o['f_r_dowell_m1']:.4f} 偏差 {_pct(o['rel_diff_vs_dowell_m1'], 2)}；"
            f"between_1d_brackets={o['between_1d_brackets']}"
        )
    lines.append("")
    lines.append(
        "解读：有限宽孤立铜箔存在 2-D 边缘电流拥挤，而 1-D 平板参考假设无限宽、场沿宽度均匀，因此与 1-D 的偏差是预期现象；"
        "这些 1-D 数值只作物理合理性旁证，不参与收敛或状态判定。"
    )
    lines.append("")

    lines.append("## 校验汇总（决定状态的门控项）")
    lines.append("")
    chk = summary["checks"]
    lim = chk["limits"]
    lines.append(
        f"- 已解档位逐档门控通过：{summary['cases_converged']}/{summary['cases']} 个 case 收敛，"
        f"all_solved_levels_passed={chk['all_solved_levels_passed']}（共 {summary['timings_s']['levels_solved']} 个已解档位）"
    )
    lines.append(
        f"- 最大 KCL 电流残差 {_sci(chk['max_kcl_current_residual_rel'])}（限值 {lim['kcl_current_rel']:g}）；"
        f"最大块电流 KCL 残差 {_sci(chk['max_kcl_block_current_residual_rel'])}（限值 {lim['kcl_block_current_rel']:g}）；"
        f"最大功率恒等式残差 {_sci(chk['max_power_identity_rel'])}（限值 {lim['power_identity_rel']:g}）；"
        f"最大 V/I 复读数一致性残差 {_sci(chk['max_vi_consistency_rel'])}"
    )
    tsum = summary["timings_s"]
    lines.append(
        f"- 耗时：已解档位 FEMM solve 合计 {tsum['solve_s_sum']:.2f} s，单档 run total 合计 {tsum['run_total_s_sum']:.2f} s，"
        f"单档最大 total {_finite_opt(tsum['max_run_total_s'], '.2f')} s；"
        f"会话/锁等待 {timings.get('session_enter_s', 0.0):.2f} s，case 阶段 {timings.get('cases_phase_s', 0.0):.2f} s，"
        f"总耗时 {timings.get('total_s', 0.0):.2f} s"
    )
    for cid, tc in tsum["per_case"].items():
        lines.append(f"  - {cid}：solve 合计 {tc['solve_s_sum']:.2f} s，run total 合计 {tc['run_total_s_sum']:.2f} s")
    lines.append("")

    lines.append("## 与 foil_scan_v014 的重叠复现检查（0.020 mm 档，只读）")
    lines.append("")
    vref = meta["reference_artifacts"]["foil_scan_v014"]
    ov = vref.get("overlap_check") or {}
    lines.append(
        f"- `foil_scan_v014.json` 只读：sha256 前/后一致 unchanged={vref['unchanged']}；"
        f"v014 状态 `{ov.get('v014_status')}`；overlap available={ov.get('available')}"
    )
    if ov.get("cases"):
        lines.append("")
        hdr4 = ["case", "run", "网格(mm)", "R_ac v015 (Ω)", "R_ac v014 (Ω)", "相对差", "节点 v015/v014", "单元 v015/v014", "网格计数一致"]
        lines.append("| " + " | ".join(hdr4) + " |")
        lines.append("|---|---|---:|---:|---:|---:|---:|---:|---|")
        for it in ov["cases"]:
            row = [
                it["case_id"],
                it["run_id"],
                f"{it['mesh_copper_mm']:g}",
                f"{it['r_ac_v015_ohm']:.8g}",
                f"{it['r_ac_v014_ohm']:.8g}",
                _pct(it["rel_diff"], 4),
                f"{it['nodes_v015']}/{it['nodes_v014']}",
                f"{it['elements_v015']}/{it['elements_v014']}",
                "是" if it["mesh_counts_match"] else "否",
            ]
            lines.append("| " + " | ".join(row) + " |")
        lines.append("")
    if ov.get("note"):
        lines.append(f"- 说明：{ov['note']}；max_abs_rel_diff = {_finite_opt(ov.get('max_abs_rel_diff'), '.3e')}，all_mesh_counts_match={ov.get('all_mesh_counts_match')}")
    elif ov.get("error"):
        lines.append(f"- 重叠检查读取失败：{ov['error']}")
    lines.append("")

    lines.append("## 原始文件与清理")
    lines.append("")
    lines.append(
        f"- 临时目录 `{raw['temp_root']}`（运行子目录 `{Path(raw['run_dir']).name}`）：{raw['file_count']} 个 .fem/.ans 文件，"
        f"共 {raw['total_bytes']} 字节（{raw['total_bytes'] / (1024 * 1024):.2f} MiB）；全部删除：`{raw['all_deleted']}`；"
        f"运行目录仍存在：`{raw['run_dir_exists_after_cleanup']}`；临时根目录已删除：`{raw['temp_root_removed']}`；"
        f"临时根目录仍存在：`{raw['temp_dir_exists_after_cleanup']}`；completed：`{raw['completed']}`"
    )
    lines.append("- 每个档位的 `.fem/.ans` 文件名、字节数、SHA-256 与删除标记见 JSON 的 `cases[].levels[].raw_files` 及 `raw_cleanup.files`。")
    lines.append("")

    if result.get("errors"):
        lines.append("## 错误记录")
        lines.append("")
        for e in result["errors"]:
            lines.append(f"- stage=`{e.get('stage')}` case=`{e.get('case_id')}` run=`{e.get('run_id')}`: {e.get('message')}")
        lines.append("")

    lines.append("## 局限与边界")
    lines.append("")
    for lim_txt in result.get("limitations", summary.get("limitations", [])):
        lines.append(f"- {lim_txt}")
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _parse_floats(text: str, name: str) -> tuple[float, ...]:
    try:
        vals = tuple(float(x.strip()) for x in str(text).split(",") if x.strip())
    except ValueError as exc:
        raise ValueError(f"{name}: {exc}") from exc
    if not vals:
        raise ValueError(f"{name} must not be empty")
    return vals


def _parse_cases(text: str) -> tuple[tuple[float, float, float], ...]:
    """Parse '10x0.5x400,5x0.5x400' into ((10.0, 0.5, 400.0), (5.0, 0.5, 400.0))."""
    cases: list[tuple[float, float, float]] = []
    for part in str(text).split(","):
        part = part.strip().lower()
        if not part:
            continue
        pieces = part.split("x")
        if len(pieces) != 3:
            raise ValueError(f"--cases entry {part!r} must be <width_mm>x<thickness_mm>x<frequency_khz>")
        try:
            w, t, f = (float(piece.strip()) for piece in pieces)
        except ValueError as exc:
            raise ValueError(f"--cases entry {part!r}: {exc}") from exc
        cases.append((w, t, f))
    if not cases:
        raise ValueError("--cases must not be empty")
    return tuple(cases)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Multi-level copper-mesh convergence study for the real-FEMM 2-D AC single-foil model."
    )
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--md", default=str(DEFAULT_MD))
    parser.add_argument("--tmp-dir", default=str(DEFAULT_TEMP_ROOT))
    parser.add_argument("--cases", default="10x0.5x400,5x0.5x400", help="comma list of <width_mm>x<thickness_mm>x<frequency_khz>")
    parser.add_argument("--levels-mm", default="0.030,0.020,0.012,0.008", help="copper mesh levels in mm, coarse -> fine")
    parser.add_argument("--air-mesh-mm", type=float, default=0.5)
    parser.add_argument("--tol-rel", type=float, default=CONVERGENCE_TOL_REL, help="finest-two |dR_ac|/R_ac threshold (default 0.01)")
    parser.add_argument("--time-budget-s", type=float, default=210.0, help="case-phase budget in seconds (<=0 disables)")
    parser.add_argument("--no-write", action="store_true", help="run without writing JSON/MD artifacts")
    args = parser.parse_args(argv)
    budget = None if args.time_budget_s <= 0 else float(args.time_budget_s)
    try:
        cfg = MeshConvergenceConfig(
            cases=_parse_cases(args.cases),
            mesh_copper_levels_mm=_parse_floats(args.levels_mm, "--levels-mm"),
            mesh_air_mm=float(args.air_mesh_mm),
            convergence_tol_rel=float(args.tol_rel),
            time_budget_s=budget,
        )
    except ValueError as exc:
        print(f"invalid mesh convergence configuration: {exc}", file=sys.stderr)
        return 2
    res = run_mesh_convergence(cfg, out_path=args.out, md_path=args.md, temp_root=args.tmp_dir, write_artifacts=not args.no_write)
    raw = res["raw_cleanup"]
    out_info = {"json": args.out, "json_bytes": None, "md": args.md, "md_bytes": None}
    if not args.no_write:
        out_info["json_bytes"] = Path(args.out).stat().st_size if Path(args.out).exists() else None
        out_info["md_bytes"] = Path(args.md).stat().st_size if Path(args.md).exists() else None
    print(
        json.dumps(
            {
                "status": res["status"],
                "cases": res["summary"]["cases"],
                "cases_converged": res["summary"]["cases_converged"],
                "all_cases_converged": res["summary"]["all_cases_converged"],
                "max_finest_two_abs_rel_change": res["summary"]["max_finest_two_abs_rel_change"],
                "levels_executed": len(res["metadata"]["plan"]["executed_run_ids"]),
                "levels_planned": res["metadata"]["plan"]["planned_run_count"],
                "skipped": len(res["metadata"]["plan"]["skipped_runs"]),
                "raw_files": raw["file_count"],
                "raw_total_bytes": raw["total_bytes"],
                "raw_all_deleted": raw["all_deleted"],
                "raw_completed": raw["completed"],
                "elapsed_s": res["timings_s"]["total_s"],
                "out": out_info,
            },
            ensure_ascii=False,
        )
    )
    return 0 if res["status"] == STATUS_VERIFIED else 1


if __name__ == "__main__":  # pragma: no cover - CLI entry
    raise SystemExit(main())
