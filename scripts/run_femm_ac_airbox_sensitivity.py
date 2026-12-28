#!/usr/bin/env python
"""Real-FEMM 2-D AC single-foil air-box size sensitivity study (v015).

Question
--------
``foil_scan_v014.json`` used ONE fixed air box (30 mm x 20 mm, outer boundary
``A = 0``) for every foil width.  For w = 20 mm that leaves only 5 mm lateral
clearance, while w = 5 mm has 12.5 mm; v014 observed R_ac/R_dc *increasing* with
width.  This script re-solves a small set of representative cases in the standard
box and in progressively larger boxes at the SAME copper/air mesh settings to test
whether the width trend and the absolute R_ac/R_dc values depend on the box size.

Plan / execution
----------------
* Default cases (4, matched width pairs): w = 5 and 20 mm at t = 0.5 mm and
  f = 100 kHz and 400 kHz (the thickest foil / largest v014 ratios and width gaps).
* Default boxes (3): 30 x 20 mm (standard, identical to v014), 60 x 40 mm
  (expanded) and 80 x 50 mm (extra-large).
* Every (case, box) pair is a real FEMM 4.2 planar time-harmonic magnetics solve
  executed through ``ac_probe.simulate_ac_foil_case`` inside ONE
  ``FemmSession`` (built-in cross-process lock + ASCII staging; no manual lock).
* Copper mesh 0.02 mm, air mesh 0.5 mm, depth 1 m, 1 A peak series current,
  rho = 1.724e-8 ohm*m (20 degC) - identical to v014; only the box half-widths
  change.  A case-phase time budget (default 180 s after the session is acquired)
  can skip remaining solves, which is recorded in ``skipped`` and never silent.

Outputs
-------
``artifacts/data_factory/femm_ac_probe/airbox_sensitivity_v015.json`` (< 200 KB)
and ``airbox_sensitivity_v015.md``.  The existing ``foil_scan_v014.json/.md`` are
read-only: their SHA-256 is recorded before/after and never modified.  Raw
``.fem/.ans`` files go to ``D:\\Temp\\19863\\opencode\\femm_ac_airbox_tmp``, are
SHA-256/size-recorded per solve and then deleted.

Scope / honesty
---------------
L2_FEMM_2D_AC research sensitivity study for one isolated foil only: NOT a
production AC adapter, NOT a surrogate training set, NOT 3-D, no core/proximity/
vias/thermal model, NOT_RELEASED for hardware.  Every number comes from a real
FEMM solve or is re-derived from ``foil_scan_v014.json``.
"""

from __future__ import annotations

import argparse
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
STUDY_ID = "femm_ac_airbox_sensitivity_v015"
KIND = "compact_airbox_sensitivity_femm_2d_planar_ac_magnetics_single_foil"
STATUS_VERIFIED = "VERIFIED_LIVE_AC"
STATUS_PARTIAL = "PARTIAL_LIVE_AC"
STATUS_FAILED = "FAILED"
STATUS_UNVERIFIED = "UNVERIFIED"
ALLOWED_STATUSES = (STATUS_VERIFIED, STATUS_PARTIAL, STATUS_FAILED, STATUS_UNVERIFIED)

ARTIFACT_DIR = ROOT / "artifacts" / "data_factory" / "femm_ac_probe"
DEFAULT_OUT = ARTIFACT_DIR / "airbox_sensitivity_v015.json"
DEFAULT_MD = ARTIFACT_DIR / "airbox_sensitivity_v015.md"
DEFAULT_TEMP_ROOT = Path(r"D:\Temp\19863\opencode\femm_ac_airbox_tmp")
V014_JSON = ARTIFACT_DIR / "foil_scan_v014.json"
V014_MD = ARTIFACT_DIR / "foil_scan_v014.md"
MAX_JSON_BYTES = 200 * 1024
MAX_MD_BYTES = 64 * 1024

# Gating tolerances, identical to run_femm_ac_foil_scan.py
KCL_LIMIT = 1e-5
BLOCK_KCL_LIMIT = 1e-5
POWER_LIMIT = 1e-5
WIDTH_ORDER_TOL_REL = 1e-6

# Reporting conventions for "how large is the box effect" (not accuracy limits)
MINOR_REL_THRESHOLD = 0.01
MATERIAL_REL_THRESHOLD = 0.05

ONE_D_DEFINITION = (
    "signed relative difference (f_r_femm_2d - f_r_1d) / f_r_1d, with f_r = R_ac / R_dc_analytic; "
    "symmetric double-sided slab Re[(z/2)*coth(z/2)], one-sided Dowell m=1 Re[z*coth(z)], z=(1+j)*t/delta"
)

BOX_ROLES = ("standard", "expanded", "extra_large")

# Matched (w, t, f) pairs: narrow/wide at the same t, f; thickest foil, both frequencies.
DEFAULT_CASES: tuple[tuple[float, float, float], ...] = (
    (5.0, 0.5, 400.0),
    (20.0, 0.5, 400.0),
    (5.0, 0.5, 100.0),
    (20.0, 0.5, 100.0),
)


def _num_tag(value: float) -> str:
    """Compact ASCII number tag: 0.1 -> '0p1', 0.35 -> '0p35', 100 -> '100'."""
    text = f"{float(value):g}"
    return text.replace("-", "m").replace("+", "").replace(".", "p")


def case_id_for(width_mm: float, thickness_mm: float, frequency_khz: float) -> str:
    """Deterministic ASCII case id identical to run_femm_ac_foil_scan.case_id_for."""
    cid = f"w{_num_tag(width_mm)}mm_t{_num_tag(thickness_mm)}mm_f{_num_tag(frequency_khz)}khz"
    if _safe_tag(cid) != cid:
        raise ValueError(f"case id {cid!r} is not ASCII alphanumeric/._-")
    return cid


@dataclass(frozen=True)
class AirBoxSpec:
    """One square-cornered rectangular A = 0 air box (full width x full height, mm)."""

    box_id: str
    width_mm: float
    height_mm: float
    role: str = "expanded"

    def __post_init__(self) -> None:
        for name in ("width_mm", "height_mm"):
            v = getattr(self, name)
            if not (isinstance(v, (int, float)) and math.isfinite(v) and v > 0):
                raise ValueError(f"{name} must be positive and finite, got {v!r}")
        if self.role not in BOX_ROLES:
            raise ValueError(f"role must be one of {BOX_ROLES}, got {self.role!r}")
        if not isinstance(self.box_id, str) or _safe_tag(self.box_id) != self.box_id or not self.box_id:
            raise ValueError(f"box_id must be non-empty ASCII alphanumeric/._-, got {self.box_id!r}")

    @property
    def half_x_m(self) -> float:
        return 0.5 * float(self.width_mm) * 1e-3

    @property
    def half_y_m(self) -> float:
        return 0.5 * float(self.height_mm) * 1e-3

    def to_metadata(self) -> dict[str, Any]:
        return {
            "box_id": self.box_id,
            "role": self.role,
            "width_mm": float(self.width_mm),
            "height_mm": float(self.height_mm),
            "half_x_mm": float(self.width_mm) * 0.5,
            "half_y_mm": float(self.height_mm) * 0.5,
            "width_m": float(self.width_mm) * 1e-3,
            "height_m": float(self.height_mm) * 1e-3,
            "area_mm2": float(self.width_mm) * float(self.height_mm),
        }


def make_box_id(width_mm: float, height_mm: float) -> str:
    return f"box{_num_tag(width_mm)}x{_num_tag(height_mm)}"


DEFAULT_BOXES: tuple[AirBoxSpec, ...] = (
    AirBoxSpec(make_box_id(30.0, 20.0), 30.0, 20.0, "standard"),
    AirBoxSpec(make_box_id(60.0, 40.0), 60.0, 40.0, "expanded"),
    AirBoxSpec(make_box_id(80.0, 50.0), 80.0, 50.0, "extra_large"),
)


@dataclass(frozen=True)
class AirboxStudyConfig:
    """Case list, box chain and shared solver/mesh/material settings."""

    cases: tuple[tuple[float, float, float], ...] = DEFAULT_CASES
    boxes: tuple[AirBoxSpec, ...] = DEFAULT_BOXES
    mesh_copper_mm: float = 0.02
    mesh_air_mm: float = 0.5
    depth_m: float = 1.0
    current_peak_a: float = 1.0
    rho_ohm_m: float = COPPER_RHO_20_OHM_M
    temperature_c: float = 20.0
    time_budget_s: float | None = 180.0

    def __post_init__(self) -> None:
        if not isinstance(self.cases, (tuple, list)) or len(self.cases) < 1:
            raise ValueError("cases must contain at least one (width_mm, thickness_mm, frequency_khz) triple")
        if len(self.cases) > 12:
            raise ValueError("this compact sensitivity study allows at most 12 cases")
        seen_ids: set[str] = set()
        for entry in self.cases:
            if not isinstance(entry, (tuple, list)) or len(entry) != 3:
                raise ValueError(f"each case must be a (width_mm, thickness_mm, frequency_khz) triple, got {entry!r}")
            w, t, f = entry
            for name, v in (("width_mm", w), ("thickness_mm", t), ("frequency_khz", f)):
                if not (isinstance(v, (int, float)) and math.isfinite(v) and v > 0):
                    raise ValueError(f"case {name} must be positive and finite, got {v!r}")
            cid = case_id_for(float(w), float(t), float(f))
            if cid in seen_ids:
                raise ValueError(f"duplicate case {cid!r}")
            seen_ids.add(cid)
        if not isinstance(self.boxes, (tuple, list)) or len(self.boxes) < 2:
            raise ValueError("at least two air boxes (standard + expanded) are required")
        if len(self.boxes) > len(BOX_ROLES):
            raise ValueError(f"at most {len(BOX_ROLES)} air boxes are supported")
        box_ids: list[str] = []
        dims: list[tuple[float, float]] = []
        roles: list[str] = []
        for box in self.boxes:
            if not isinstance(box, AirBoxSpec):
                raise ValueError(f"boxes must be AirBoxSpec instances, got {box!r}")
            box_ids.append(box.box_id)
            dims.append((float(box.width_mm), float(box.height_mm)))
            roles.append(box.role)
        if len(set(box_ids)) != len(box_ids):
            raise ValueError("duplicate box_id in boxes")
        if len(set(dims)) != len(dims):
            raise ValueError("duplicate box dimensions in boxes")
        if len(set(roles)) != len(roles):
            raise ValueError("duplicate box role in boxes")
        if roles[0] != "standard":
            raise ValueError("the first box must have role 'standard'")
        if not any(r == "expanded" for r in roles):
            raise ValueError("boxes must include one box with role 'expanded'")
        for name in ("mesh_copper_mm", "mesh_air_mm", "depth_m", "current_peak_a", "rho_ohm_m"):
            v = getattr(self, name)
            if not (isinstance(v, (int, float)) and math.isfinite(v) and v > 0):
                raise ValueError(f"{name} must be positive and finite, got {v!r}")
        if not (isinstance(self.temperature_c, (int, float)) and self.temperature_c == 20.0):
            raise ValueError(
                "this study fixes rho at the 20 degC copper value; temperature_c must be 20.0 "
                f"(got {self.temperature_c!r}) and no thermal solve is performed"
            )
        if self.time_budget_s is not None:
            if not (
                isinstance(self.time_budget_s, (int, float))
                and math.isfinite(self.time_budget_s)
                and self.time_budget_s > 0
            ):
                raise ValueError(f"time_budget_s must be positive and finite or None, got {self.time_budget_s!r}")
        min_t_m = min(float(c[1]) for c in self.cases) * 1e-3
        max_w_m = max(float(c[0]) for c in self.cases) * 1e-3
        max_t_m = max(float(c[1]) for c in self.cases) * 1e-3
        if float(self.mesh_copper_mm) * 1e-3 > min_t_m:
            raise ValueError("copper mesh size must not exceed the smallest foil thickness")
        for box in self.boxes:
            if box.half_x_m <= 0.5 * max_w_m + 1e-4:
                raise ValueError(
                    f"air box {box.box_id} too narrow for the widest foil {max_w_m * 1e3:g} mm: "
                    "need at least 0.1 mm clearance on each side"
                )
            if box.half_y_m <= 0.5 * max_t_m + 1e-4:
                raise ValueError(
                    f"air box {box.box_id} too short for the thickest foil {max_t_m * 1e3:g} mm: "
                    "need at least 0.1 mm clearance above/below"
                )

    def to_metadata(self) -> dict[str, Any]:
        return {
            "cases": [
                {
                    "case_id": case_id_for(float(w), float(t), float(f)),
                    "width_mm": float(w),
                    "thickness_mm": float(t),
                    "frequency_khz": float(f),
                }
                for w, t, f in self.cases
            ],
            "boxes": [box.to_metadata() for box in self.boxes],
            "mesh_copper_mm": float(self.mesh_copper_mm),
            "mesh_air_mm": float(self.mesh_air_mm),
            "depth_m": float(self.depth_m),
            "depth_mm": float(self.depth_m * 1e3),
            "current_peak_a": float(self.current_peak_a),
            "rho_ohm_m": float(self.rho_ohm_m),
            "temperature_c": float(self.temperature_c),
            "time_budget_s": None if self.time_budget_s is None else float(self.time_budget_s),
        }


# ---------------------------------------------------------------------------
# Pure helpers (unit-testable without FEMM)
# ---------------------------------------------------------------------------


def plan_cases(case_triples: Sequence[Sequence[float]]) -> list[dict[str, Any]]:
    """Expand (w, t, f) triples into plan entries with matched-width group metadata."""
    plan: list[dict[str, Any]] = []
    for entry in case_triples:
        if len(entry) != 3:
            raise ValueError(f"each case must be a (w, t, f) triple, got {entry!r}")
        w, t, f = (float(v) for v in entry)
        if not all(math.isfinite(v) and v > 0 for v in (w, t, f)):
            raise ValueError(f"case values must be positive and finite, got {entry!r}")
        plan.append(
            {
                "case_id": case_id_for(w, t, f),
                "width_mm": w,
                "thickness_mm": t,
                "frequency_khz": f,
                "width_m": w * 1e-3,
                "thickness_m": t * 1e-3,
                "frequency_hz": f * 1e3,
            }
        )
    ids = [p["case_id"] for p in plan]
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate case ids in case plan")
    groups: dict[tuple[float, float], list[dict[str, Any]]] = {}
    for p in plan:
        groups.setdefault((float(p["thickness_mm"]), float(p["frequency_khz"])), []).append(p)
    for (t, f), grp in groups.items():
        ordered = sorted(grp, key=lambda p: (float(p["width_mm"]), str(p["case_id"])))
        size = len(ordered)
        for i, p in enumerate(ordered):
            p["width_group_key"] = f"t{_num_tag(t)}_f{_num_tag(f)}khz" if size >= 2 else None
            p["width_group_size"] = size
            p["width_order_index"] = i
            if size >= 2:
                p["width_role"] = "narrow" if i == 0 else ("wide" if i == size - 1 else "intermediate")
            else:
                p["width_role"] = None
    return plan


def solve_tag(case_id: str, box_id: str) -> str:
    tag = f"{case_id}__{box_id}"
    if _safe_tag(tag) != tag:
        raise ValueError(f"solve tag {tag!r} is not ASCII alphanumeric/._-")
    return tag


def spec_for_case(cfg: AirboxStudyConfig, case: Mapping[str, Any], box: AirBoxSpec) -> FemmAcFoilSpec:
    """Build the FemmAcFoilSpec for one (case, box): only the box half-widths vary."""
    mesh_m = float(cfg.mesh_copper_mm) * 1e-3
    return FemmAcFoilSpec(
        spec_id=f"single_copper_foil_airbox_{case['case_id']}_{box.box_id}",
        width_m=float(case["width_m"]),
        thickness_m=float(case["thickness_m"]),
        depth_m=float(cfg.depth_m),
        box_half_x_m=box.half_x_m,
        box_half_y_m=box.half_y_m,
        mesh_copper_m=mesh_m,
        mesh_copper_coarse_m=mesh_m,
        mesh_air_m=float(cfg.mesh_air_mm) * 1e-3,
        rho_ohm_m=float(cfg.rho_ohm_m),
        mu_r=1.0,
        current_peak_a=float(cfg.current_peak_a),
        ac_frequencies_hz=(float(case["frequency_hz"]),),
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


def evaluate_run_checks(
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
    """Per-solve gating checks (pure): finiteness/positivity, R_ac >= R_dc, KCL, power identity."""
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


def relative_box_change(ref_r_ac_ohm: float, ref_ratio: float, other_r_ac_ohm: float, other_ratio: float) -> dict[str, float]:
    """Relative change of R_ac and R_ac/R_dc when moving from the reference box to another box."""
    for name, v in (
        ("ref_r_ac_ohm", ref_r_ac_ohm),
        ("ref_ratio", ref_ratio),
        ("other_r_ac_ohm", other_r_ac_ohm),
        ("other_ratio", other_ratio),
    ):
        if not (isinstance(v, (int, float)) and math.isfinite(v) and v > 0):
            raise ValueError(f"{name} must be positive and finite, got {v!r}")
    r0, q0, r1, q1 = float(ref_r_ac_ohm), float(ref_ratio), float(other_r_ac_ohm), float(other_ratio)
    return {
        "r_ac_ref_ohm": r0,
        "r_ac_other_ohm": r1,
        "rel_change_r_ac": (r1 - r0) / r0,
        "abs_change_r_ac_ohm": r1 - r0,
        "ratio_ref": q0,
        "ratio_other": q1,
        "rel_change_ratio": (q1 - q0) / q0,
        "abs_change_ratio": q1 - q0,
    }


def build_run_record(case: Mapping[str, Any], box: AirBoxSpec, rec: Mapping[str, Any], spec: FemmAcFoilSpec) -> dict[str, Any]:
    """Compact run record derived from one real simulate_ac_foil_case() result (pure)."""
    freq = float(case["frequency_hz"])
    r_dc = float(spec.r_dc_analytic_ohm)
    r_ac = float(rec["impedance"]["re_ohm"])
    x = float(rec["impedance"]["im_ohm"])
    f_r = r_ac / r_dc
    ref = ac_reference_factors(spec, freq)
    dev = one_d_deviations(f_r, ref["f_r_symmetric_slab"], ref["f_r_dowell_m1"])
    cur = rec["circuit"]["current"]
    bcur = rec["losses"]["total_current_block_integral"]
    current = complex(cur["re"], cur["im"])
    block_current = complex(bcur["re"], bcur["im"])
    kcl_block = abs(block_current - current) / max(abs(current), 1e-300)
    kcl_cur = float(rec["checks"]["current_residual_rel"])
    power_rel = float(rec["checks"]["power_identity_rel"])
    checks = evaluate_run_checks(
        r_ac_ohm=r_ac,
        r_dc_ohm=r_dc,
        x_ohm=x,
        kcl_current_residual_rel=kcl_cur,
        kcl_block_current_residual_rel=kcl_block,
        power_identity_rel=power_rel,
    )
    return {
        "box_id": box.box_id,
        "box_role": box.role,
        "box_width_mm": float(box.width_mm),
        "box_height_mm": float(box.height_mm),
        "residual_clearance_x_mm": float((box.half_x_m - 0.5 * spec.width_m) * 1e3),
        "residual_clearance_y_mm": float((box.half_y_m - 0.5 * spec.thickness_m) * 1e3),
        "solved": True,
        "mesh_copper_mm": float(rec["mesh_copper_mm"]),
        "mesh_air_mm": float(rec["mesh_air_mm"]),
        "mesh": {"nodes": int(rec["mesh"]["nodes"]), "elements": int(rec["mesh"]["elements"])},
        "skin_depth_m": float(ref["skin_depth_m"]),
        "penetration_ratio_delta": float(ref["penetration_ratio_delta"]),
        "r_dc_ohm": r_dc,
        "r_dc_basis": "analytic rho*depth/(w*t) at 0 Hz (rho fixed at 20 degC copper value; box independent)",
        "r_ac_ohm": r_ac,
        "x_ohm": x,
        "r_ac_over_r_dc": float(f_r),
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
            "block_resistive_loss_w": float(rec["losses"]["resistive_loss_block_integral_w"]),
            "expected_power_from_circuit_w": float(rec["losses"]["expected_power_from_circuit_w"]),
            **checks,
        },
        "raw_files": [],
        "timings_s": {
            "setup": float(rec["timings_s"]["setup"]),
            "solve": float(rec["timings_s"]["solve"]),
            "total": float(rec["timings_s"]["total"]),
        },
        "error": None,
    }


def failed_run_record(case: Mapping[str, Any], box: AirBoxSpec, stage: str, message: str) -> dict[str, Any]:
    """Recorded failed solve (never silently dropped); numeric fields stay null."""
    return {
        "box_id": box.box_id,
        "box_role": box.role,
        "box_width_mm": float(box.width_mm),
        "box_height_mm": float(box.height_mm),
        "residual_clearance_x_mm": float((box.half_x_m - 0.5 * float(case["width_m"])) * 1e3),
        "residual_clearance_y_mm": float((box.half_y_m - 0.5 * float(case["thickness_m"])) * 1e3),
        "solved": False,
        "mesh": None,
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


def _run_usable(run: Mapping[str, Any] | None) -> bool:
    if not isinstance(run, Mapping) or run.get("solved") is not True:
        return False
    r_ac, ratio = run.get("r_ac_ohm"), run.get("r_ac_over_r_dc")
    return bool(
        isinstance(r_ac, (int, float))
        and isinstance(ratio, (int, float))
        and math.isfinite(float(r_ac))
        and math.isfinite(float(ratio))
        and float(r_ac) > 0
        and float(ratio) > 0
    )


def box_change_between_runs(ref_run: Mapping[str, Any] | None, other_run: Mapping[str, Any] | None) -> dict[str, Any]:
    """Relative change between two run records; unavailable (never fabricated) if either is missing/failed."""
    ref_id = (ref_run or {}).get("box_id") if isinstance(ref_run, Mapping) else None
    other_id = (other_run or {}).get("box_id") if isinstance(other_run, Mapping) else None
    if not (_run_usable(ref_run) and _run_usable(other_run)):
        return {
            "available": False,
            "reason": "missing_or_failed_solve",
            "ref_box_id": ref_id,
            "other_box_id": other_id,
        }
    change = relative_box_change(
        float(ref_run["r_ac_ohm"]),  # type: ignore[index]
        float(ref_run["r_ac_over_r_dc"]),  # type: ignore[index]
        float(other_run["r_ac_ohm"]),  # type: ignore[index]
        float(other_run["r_ac_over_r_dc"]),  # type: ignore[index]
    )
    return {"available": True, "ref_box_id": ref_id, "other_box_id": other_id, **change}


def _v014_block(v014_entry: Mapping[str, Any] | None) -> dict[str, Any]:
    if v014_entry is None:
        return {
            "available": False,
            "solved": False,
            "reason": "v014_reference_unavailable_or_case_missing",
            "r_dc_ohm": None,
            "r_ac_ohm": None,
            "x_ohm": None,
            "r_ac_over_r_dc": None,
            "mesh": None,
            "mesh_copper_mm": None,
            "one_d": None,
        }
    solved = bool(v014_entry.get("solved") is True)
    return {
        "available": True,
        "solved": solved,
        "r_dc_ohm": float(v014_entry["r_dc_ohm"]) if solved else None,
        "r_ac_ohm": float(v014_entry["r_ac_ohm"]) if solved else None,
        "x_ohm": float(v014_entry["x_ohm"]) if solved else None,
        "r_ac_over_r_dc": float(v014_entry["r_ac_over_r_dc"]) if solved else None,
        "mesh": {"nodes": int(v014_entry["mesh"]["nodes"]), "elements": int(v014_entry["mesh"]["elements"])}
        if solved and v014_entry.get("mesh")
        else None,
        "mesh_copper_mm": float(v014_entry["mesh_copper_mm"]) if solved and v014_entry.get("mesh_copper_mm") is not None else None,
        "one_d": dict(v014_entry["one_d"]) if solved and isinstance(v014_entry.get("one_d"), Mapping) else None,
    }


def build_case_record(
    case: Mapping[str, Any],
    runs: Mapping[str, Mapping[str, Any]],
    v014_entry: Mapping[str, Any] | None,
    boxes: Sequence[AirBoxSpec],
) -> dict[str, Any]:
    """Assemble one case with per-box runs, v014 reference and box-change comparisons (pure)."""
    if not boxes:
        raise ValueError("boxes must not be empty")
    std_box = next((b for b in boxes if b.role == "standard"), boxes[0])
    std_run = runs.get(std_box.box_id)
    v014_block = _v014_block(v014_entry)
    if v014_block["available"] and v014_block["solved"]:
        v014_pseudo = {
            "box_id": "v014_reference_30x20",
            "solved": True,
            "r_ac_ohm": v014_block["r_ac_ohm"],
            "r_ac_over_r_dc": v014_block["r_ac_over_r_dc"],
        }
        standard_vs_v014 = box_change_between_runs(v014_pseudo, std_run)
    else:
        standard_vs_v014 = box_change_between_runs(None, std_run)
    by_box_vs_standard: dict[str, Any] = {}
    for box in boxes:
        if box.box_id == std_box.box_id:
            continue
        by_box_vs_standard[box.box_id] = box_change_between_runs(std_run, runs.get(box.box_id))
    return {
        "case_id": str(case["case_id"]),
        "width_mm": float(case["width_mm"]),
        "thickness_mm": float(case["thickness_mm"]),
        "frequency_khz": float(case["frequency_khz"]),
        "width_m": float(case["width_m"]),
        "thickness_m": float(case["thickness_m"]),
        "frequency_hz": float(case["frequency_hz"]),
        "width_group_key": case.get("width_group_key"),
        "width_group_size": case.get("width_group_size"),
        "width_order_index": case.get("width_order_index"),
        "width_role": case.get("width_role"),
        "v014": v014_block,
        "runs": {box.box_id: dict(runs[box.box_id]) for box in boxes if box.box_id in runs},
        "comparisons": {
            "standard_box_id": std_box.box_id,
            "standard_vs_v014": standard_vs_v014,
            "by_box_vs_standard": by_box_vs_standard,
        },
    }


def read_v014_cases(path: str | Path = V014_JSON) -> tuple[dict[str, dict[str, Any]] | None, str | None]:
    """Read the solved cases of foil_scan_v014.json read-only; never raises on missing/corrupt data."""
    p = Path(path)
    if not p.exists():
        return None, f"v014 reference not found: {p}"
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception as exc:  # recorded, never fatal
        return None, f"v014 reference unreadable: {type(exc).__name__}: {exc}"
    out: dict[str, dict[str, Any]] = {}
    for c in data.get("cases", []) or []:
        if not isinstance(c, Mapping):
            continue
        cid = c.get("case_id")
        if not isinstance(cid, str):
            continue
        solved = c.get("solved") is True
        entry: dict[str, Any] = {"solved": solved}
        if solved:
            try:
                entry.update(
                    {
                        "r_dc_ohm": float(c["r_dc_ohm"]),
                        "r_ac_ohm": float(c["r_ac_ohm"]),
                        "x_ohm": float(c["x_ohm"]),
                        "r_ac_over_r_dc": float(c["r_ac_over_r_dc"]),
                        "mesh": {
                            "nodes": int(c["mesh"]["nodes"]),
                            "elements": int(c["mesh"]["elements"]),
                        },
                        "mesh_copper_mm": float(c.get("mesh_copper_mm")) if c.get("mesh_copper_mm") is not None else None,
                        "one_d": dict(c["one_d"]) if isinstance(c.get("one_d"), Mapping) else None,
                    }
                )
            except Exception:
                entry = {"solved": False}
        out[cid] = entry
    return out, None


def summarize_box_change(cases: Sequence[Mapping[str, Any]], ref_box: AirBoxSpec, other_box: AirBoxSpec) -> dict[str, Any]:
    """Aggregate relative R_ac change from ref_box to other_box over all solved case pairs (pure)."""
    per_case: dict[str, float] = {}
    vals: list[tuple[float, str]] = []
    for c in cases:
        runs = c.get("runs") or {}
        ch = box_change_between_runs(runs.get(ref_box.box_id), runs.get(other_box.box_id))
        if ch.get("available") is True:
            v = float(ch["rel_change_r_ac"])
            per_case[str(c["case_id"])] = v
            vals.append((v, str(c["case_id"])))
    base: dict[str, Any] = {
        "ref_box_id": ref_box.box_id,
        "other_box_id": other_box.box_id,
        "ref_box_width_mm": float(ref_box.width_mm),
        "ref_box_height_mm": float(ref_box.height_mm),
        "other_box_width_mm": float(other_box.width_mm),
        "other_box_height_mm": float(other_box.height_mm),
        "cases_available": len(vals),
        "per_case_rel_change_r_ac": per_case,
    }
    if vals:
        mx_v, mx_c = max(vals, key=lambda t: (abs(t[0]), t[1]))
        base.update(
            {
                "max_abs_rel_change_r_ac": abs(mx_v),
                "max_abs_rel_change_r_ac_case": mx_c,
                "signed_rel_change_r_ac_at_max_abs": mx_v,
                "mean_rel_change_r_ac": sum(v for v, _ in vals) / len(vals),
                "min_rel_change_r_ac": min(v for v, _ in vals),
                "max_rel_change_r_ac": max(v for v, _ in vals),
            }
        )
    else:
        base.update(
            {
                "max_abs_rel_change_r_ac": None,
                "max_abs_rel_change_r_ac_case": None,
                "signed_rel_change_r_ac_at_max_abs": None,
                "mean_rel_change_r_ac": None,
                "min_rel_change_r_ac": None,
                "max_rel_change_r_ac": None,
            }
        )
    return base


def compute_width_pairs(entries: Sequence[Mapping[str, Any]], width_tol_rel: float = WIDTH_ORDER_TOL_REL) -> list[dict[str, Any]]:
    """Adjacent-width R_ac/R_dc pairs for solved entries sharing (t, f), sorted by width (pure)."""
    groups: dict[tuple[float, float], list[Mapping[str, Any]]] = {}
    for e in entries:
        if e.get("solved") is not True:
            continue
        r = e.get("r_ac_over_r_dc")
        if not (isinstance(r, (int, float)) and math.isfinite(float(r)) and float(r) > 0):
            continue
        key = (float(e["thickness_mm"]), float(e["frequency_khz"]))
        groups.setdefault(key, []).append(e)
    pairs: list[dict[str, Any]] = []
    for t, f in sorted(groups):
        grp = sorted(groups[(t, f)], key=lambda e: (float(e["width_mm"]), str(e["case_id"])))
        for narrow, wide in zip(grp, grp[1:]):
            wn, ww = float(narrow["width_mm"]), float(wide["width_mm"])
            if not ww > wn:
                continue
            rn, rw = float(narrow["r_ac_over_r_dc"]), float(wide["r_ac_over_r_dc"])
            pairs.append(
                {
                    "case_id_narrow": str(narrow["case_id"]),
                    "case_id_wide": str(wide["case_id"]),
                    "thickness_mm": t,
                    "frequency_khz": f,
                    "w_narrow_mm": wn,
                    "w_wide_mm": ww,
                    "ratio_narrow": rn,
                    "ratio_wide": rw,
                    "gap_abs": rw - rn,
                    "gap_rel": (rw - rn) / rn,
                    "wider_higher": bool(rw >= rn * (1.0 - width_tol_rel)),
                    "narrower_higher": bool(rn >= rw * (1.0 - width_tol_rel)),
                }
            )
    return pairs


def _width_entry(case: Mapping[str, Any], run: Mapping[str, Any] | None) -> dict[str, Any]:
    solved = _run_usable(run)
    return {
        "case_id": str(case["case_id"]),
        "width_mm": float(case["width_mm"]),
        "thickness_mm": float(case["thickness_mm"]),
        "frequency_khz": float(case["frequency_khz"]),
        "solved": solved,
        "r_ac_over_r_dc": float(run["r_ac_over_r_dc"]) if solved and run is not None else None,
    }


def expected_width_pair_count(cases: Sequence[Mapping[str, Any]]) -> int:
    """Number of adjacent-width (t, f) matched pairs implied by the planned case metadata."""
    groups: dict[tuple[float, float], set[float]] = {}
    for c in cases:
        key = (float(c["thickness_mm"]), float(c["frequency_khz"]))
        groups.setdefault(key, set()).add(float(c["width_mm"]))
    return sum(max(0, len(ws) - 1) for ws in groups.values())


def _v014_width_entry(case: Mapping[str, Any]) -> dict[str, Any]:
    v = case.get("v014") or {}
    solved = bool(
        v.get("available") is True
        and v.get("solved") is True
        and isinstance(v.get("r_ac_over_r_dc"), (int, float))
        and math.isfinite(float(v["r_ac_over_r_dc"]))
        and float(v["r_ac_over_r_dc"]) > 0
    )
    return {
        "case_id": str(case["case_id"]),
        "width_mm": float(case["width_mm"]),
        "thickness_mm": float(case["thickness_mm"]),
        "frequency_khz": float(case["frequency_khz"]),
        "solved": solved,
        "r_ac_over_r_dc": float(v["r_ac_over_r_dc"]) if solved else None,
    }


def _threshold_block(change: Mapping[str, Any] | None, minor_rel: float, material_rel: float) -> dict[str, Any] | None:
    if change is None:
        return None
    per = change.get("per_case_rel_change_r_ac") or {}
    if not per:
        return {
            "max_abs_rel_change_r_ac": None,
            "max_abs_rel_change_r_ac_case": None,
            "cases_abs_gt_minor": [],
            "cases_abs_gt_material": [],
            "any_abs_gt_minor": False,
            "any_abs_gt_material": False,
        }
    return {
        "max_abs_rel_change_r_ac": change.get("max_abs_rel_change_r_ac"),
        "max_abs_rel_change_r_ac_case": change.get("max_abs_rel_change_r_ac_case"),
        "cases_abs_gt_minor": sorted(cid for cid, v in per.items() if abs(float(v)) > minor_rel),
        "cases_abs_gt_material": sorted(cid for cid, v in per.items() if abs(float(v)) > material_rel),
        "any_abs_gt_minor": any(abs(float(v)) > minor_rel for v in per.values()),
        "any_abs_gt_material": any(abs(float(v)) > material_rel for v in per.values()),
    }


def summarize_study(
    cases: Sequence[Mapping[str, Any]],
    boxes: Sequence[AirBoxSpec],
    *,
    raw_cleanup: Mapping[str, Any] | None = None,
    skipped: Sequence[Mapping[str, Any]] = (),
    limitations: Sequence[str] | None = None,
    width_tol_rel: float = WIDTH_ORDER_TOL_REL,
    minor_rel: float = MINOR_REL_THRESHOLD,
    material_rel: float = MATERIAL_REL_THRESHOLD,
) -> dict[str, Any]:
    """Aggregate box changes, width-trend robustness, checks and cleanup manifest (pure)."""
    case_list = list(cases)
    box_list = list(boxes)
    std_box = next((b for b in box_list if b.role == "standard"), box_list[0] if box_list else None)
    expanded_box = next((b for b in box_list if b.role == "expanded"), None)
    extra_box = next((b for b in box_list if b.role == "extra_large"), None)

    recorded = 0
    solved: list[tuple[Mapping[str, Any], AirBoxSpec, Mapping[str, Any]]] = []
    passed = 0
    for c in case_list:
        runs = c.get("runs") or {}
        for b in box_list:
            r = runs.get(b.box_id)
            if r is None:
                continue
            recorded += 1
            if r.get("solved") is True:
                solved.append((c, b, r))
                if (r.get("checks") or {}).get("passed") is True:
                    passed += 1

    # ---- box-size changes vs standard box ----
    box_changes: dict[str, Any] = {}
    if std_box is not None:
        for b in box_list:
            if b.box_id == std_box.box_id:
                continue
            box_changes[b.box_id] = summarize_box_change(case_list, std_box, b)
    expanded_change = box_changes.get(expanded_box.box_id) if expanded_box is not None else None
    extra_change = box_changes.get(extra_box.box_id) if extra_box is not None else None
    xl_vs_exp = summarize_box_change(case_list, expanded_box, extra_box) if (expanded_box and extra_box) else None

    expanded_block = _threshold_block(expanded_change, minor_rel, material_rel)
    extra_block = _threshold_block(extra_change, minor_rel, material_rel)
    xl_exp_block = _threshold_block(xl_vs_exp, minor_rel, material_rel)

    best_any: tuple[float, str, str] | None = None
    for bid, ch in box_changes.items():
        if ch.get("max_abs_rel_change_r_ac") is not None:
            cand = (
                float(ch["max_abs_rel_change_r_ac"]),
                str(ch["max_abs_rel_change_r_ac_case"]),
                bid,
            )
            if best_any is None or (cand[0], cand[1], cand[2]) > (best_any[0], best_any[1], best_any[2]):
                best_any = cand
    any_gt_minor = bool(best_any is not None and best_any[0] > minor_rel)
    any_gt_material = bool(best_any is not None and best_any[0] > material_rel)

    # ---- width trend (same t, f; adjacent widths) ----
    expected_pairs = expected_width_pair_count(case_list)
    v014_entries = [_v014_width_entry(c) for c in case_list]
    v014_pairs = compute_width_pairs(v014_entries, width_tol_rel)
    v014_summary = {
        "available_cases": sum(1 for e in v014_entries if e["solved"]),
        "pairs_expected": expected_pairs,
        "pairs_checked": len(v014_pairs),
        "pairs_wider_higher": sum(1 for p in v014_pairs if p["wider_higher"]),
        "all_pairs_wider_higher": bool(
            expected_pairs > 0 and len(v014_pairs) == expected_pairs and all(p["wider_higher"] for p in v014_pairs)
        ),
        "pairs": v014_pairs,
    }
    v014_index = {
        (p["thickness_mm"], p["frequency_khz"], p["w_narrow_mm"], p["w_wide_mm"]): p for p in v014_pairs
    }
    by_box_trend: dict[str, Any] = {}
    all_boxes_wider = bool(box_list)
    for b in box_list:
        entries = [_width_entry(c, (c.get("runs") or {}).get(b.box_id)) for c in case_list]
        pairs = compute_width_pairs(entries, width_tol_rel)
        gap_changes: list[float] = []
        for p in pairs:
            ref = v014_index.get((p["thickness_mm"], p["frequency_khz"], p["w_narrow_mm"], p["w_wide_mm"]))
            if ref is not None:
                p["v014_gap_abs"] = ref["gap_abs"]
                p["v014_gap_rel"] = ref["gap_rel"]
                p["gap_abs_change_vs_v014"] = p["gap_abs"] - ref["gap_abs"]
                p["gap_rel_change_vs_v014"] = p["gap_rel"] - ref["gap_rel"]
                p["v014_wider_higher"] = ref["wider_higher"]
                gap_changes.append(abs(float(p["gap_rel_change_vs_v014"])))
            else:
                p["v014_gap_abs"] = None
                p["v014_gap_rel"] = None
                p["gap_abs_change_vs_v014"] = None
                p["gap_rel_change_vs_v014"] = None
                p["v014_wider_higher"] = None
        box_ok = bool(
            expected_pairs > 0 and len(pairs) == expected_pairs and all(p["wider_higher"] for p in pairs)
        )
        by_box_trend[b.box_id] = {
            "box_id": b.box_id,
            "role": b.role,
            "width_mm": float(b.width_mm),
            "height_mm": float(b.height_mm),
            "pairs_expected": expected_pairs,
            "pairs_checked": len(pairs),
            "pairs_wider_higher": sum(1 for p in pairs if p["wider_higher"]),
            "all_pairs_wider_higher": box_ok,
            "max_abs_gap_rel_change_vs_v014": max(gap_changes) if gap_changes else None,
            "pairs": pairs,
        }
        if not box_ok:
            all_boxes_wider = False
    v014_available = v014_summary["pairs_checked"] > 0
    width_trend_robust = bool(
        all_boxes_wider and (v014_summary["all_pairs_wider_higher"] if v014_available else True)
    )

    # ---- standard box re-solve vs read-only v014 reference ----
    std_vs: list[tuple[float, str, float]] = []
    for c in case_list:
        ch = ((c.get("comparisons") or {}).get("standard_vs_v014")) or {}
        if ch.get("available") is True:
            v = float(ch["rel_change_r_ac"])
            std_vs.append((abs(v), str(c["case_id"]), v))
    if std_vs:
        mx = max(std_vs, key=lambda t: (t[0], t[1]))
        std_vs_block = {
            "cases_compared": len(std_vs),
            "max_abs_rel_diff_r_ac": mx[0],
            "max_abs_rel_diff_case": mx[1],
            "signed_rel_diff_at_max_abs": mx[2],
            "per_case_rel_diff_r_ac": {cid: v for _, cid, v in std_vs},
            "all_cases_within_1pct": bool(len(std_vs) == len(case_list) and mx[0] <= 0.01),
        }
    else:
        std_vs_block = {
            "cases_compared": 0,
            "max_abs_rel_diff_r_ac": None,
            "max_abs_rel_diff_case": None,
            "signed_rel_diff_at_max_abs": None,
            "per_case_rel_diff_r_ac": {},
            "all_cases_within_1pct": False,
        }

    # ---- checks / mesh aggregates ----
    def max_check(key: str) -> float | None:
        vals = []
        for _, _, r in solved:
            chk = r.get("checks") or {}
            v = chk.get(key)
            if isinstance(v, (int, float)) and math.isfinite(float(v)):
                vals.append(float(v))
        return max(vals) if vals else None

    nodes = [int(r["mesh"]["nodes"]) for _, _, r in solved if isinstance(r.get("mesh"), Mapping)]
    elems = [int(r["mesh"]["elements"]) for _, _, r in solved if isinstance(r.get("mesh"), Mapping)]
    mesh_by_box: dict[str, Any] = {}
    for b in box_list:
        sub = [r for _, bb, r in solved if bb.box_id == b.box_id and isinstance(r.get("mesh"), Mapping)]
        nvals = [int(r["mesh"]["nodes"]) for r in sub]
        evals = [int(r["mesh"]["elements"]) for r in sub]
        mesh_by_box[b.box_id] = {
            "solves": len(sub),
            "nodes_min": min(nvals) if nvals else None,
            "nodes_max": max(nvals) if nvals else None,
            "elements_min": min(evals) if evals else None,
            "elements_max": max(evals) if evals else None,
        }

    conclusion = {
        "v014_available": v014_available,
        "v014_pairs_checked": v014_summary["pairs_checked"],
        "v014_width_trend_wider_higher": v014_summary["all_pairs_wider_higher"] if v014_available else None,
        "width_trend_preserved_in_all_boxes": all_boxes_wider,
        "width_trend_robust_to_airbox": width_trend_robust,
        "standard_vs_v014_max_abs_rel_diff_r_ac": std_vs_block["max_abs_rel_diff_r_ac"],
        "standard_vs_v014_all_within_1pct": std_vs_block["all_cases_within_1pct"],
        "expanded_vs_standard_max_abs_rel_change_r_ac": expanded_block["max_abs_rel_change_r_ac"] if expanded_block else None,
        "expanded_vs_standard_max_case_id": expanded_block["max_abs_rel_change_r_ac_case"] if expanded_block else None,
        "expanded_vs_standard_any_gt_1pct": expanded_block["any_abs_gt_minor"] if expanded_block else None,
        "expanded_vs_standard_any_gt_5pct": expanded_block["any_abs_gt_material"] if expanded_block else None,
        "extra_large_vs_standard_max_abs_rel_change_r_ac": extra_block["max_abs_rel_change_r_ac"] if extra_block else None,
        "extra_large_vs_standard_any_gt_1pct": extra_block["any_abs_gt_minor"] if extra_block else None,
        "extra_large_vs_standard_any_gt_5pct": extra_block["any_abs_gt_material"] if extra_block else None,
        "extra_large_vs_expanded_max_abs_rel_change_r_ac": xl_exp_block["max_abs_rel_change_r_ac"] if xl_exp_block else None,
        "extra_large_vs_expanded_any_gt_1pct": xl_exp_block["any_abs_gt_minor"] if xl_exp_block else None,
        "extra_large_vs_expanded_any_gt_5pct": xl_exp_block["any_abs_gt_material"] if xl_exp_block else None,
        "airbox_effect_on_r_ac_gt_1pct_any_box": any_gt_minor,
        "airbox_effect_on_r_ac_gt_5pct_any_box": any_gt_material,
        "max_abs_change_any_box_vs_standard": {
            "max_abs_rel_change_r_ac": best_any[0] if best_any else None,
            "case_id": best_any[1] if best_any else None,
            "box_id": best_any[2] if best_any else None,
        },
    }

    return {
        "cases_planned": len(case_list),
        "solves_planned": len(case_list) * len(box_list),
        "solves_recorded": recorded,
        "solves_solved": len(solved),
        "solves_passed_checks": passed,
        "skipped": [dict(s) for s in skipped],
        "box_chain": [b.to_metadata() for b in box_list],
        "box_changes_vs_standard": box_changes,
        "extra_large_vs_expanded": xl_vs_exp,
        "box_sensitivity": {
            "definition": (
                "rel_change_r_ac = (R_ac(other_box) - R_ac(reference_box)) / R_ac(reference_box); "
                "0 means the air box does not affect R_ac"
            ),
            "thresholds_rel": {"minor": float(minor_rel), "material": float(material_rel)},
            "expanded_vs_standard": expanded_block,
            "extra_large_vs_standard": extra_block,
            "extra_large_vs_expanded": xl_exp_block,
        },
        "width_trend": {
            "definition": (
                "same (t, f), matched widths sorted ascending: wider foil higher if "
                "R_ac/R_dc(w_wide) >= R_ac/R_dc(w_narrow) * (1 - tolerance_rel)"
            ),
            "tolerance_rel": float(width_tol_rel),
            "pairs_expected": expected_pairs,
            "v014": v014_summary,
            "by_box": by_box_trend,
            "all_boxes_all_pairs_wider_higher": all_boxes_wider,
            "width_trend_robust_to_airbox": width_trend_robust,
        },
        "standard_vs_v014": std_vs_block,
        "checks": {
            "max_kcl_current_residual_rel": max_check("kcl_current_residual_rel"),
            "max_kcl_block_current_residual_rel": max_check("kcl_block_current_residual_rel"),
            "max_power_identity_rel": max_check("power_identity_rel"),
            "limits": {
                "kcl_current_rel": KCL_LIMIT,
                "kcl_block_current_rel": BLOCK_KCL_LIMIT,
                "power_identity_rel": POWER_LIMIT,
            },
            "all_solved_runs_passed": bool(len(solved) > 0 and passed == len(solved)),
        },
        "mesh": {
            "solves": len(solved),
            "nodes_min": min(nodes) if nodes else None,
            "nodes_max": max(nodes) if nodes else None,
            "elements_min": min(elems) if elems else None,
            "elements_max": max(elems) if elems else None,
            "by_box": mesh_by_box,
        },
        "raw_cleanup": dict(raw_cleanup) if raw_cleanup is not None else None,
        "limitations": list(limitations) if limitations is not None else [],
        "conclusion": conclusion,
    }


def classify_study_status(
    cases: Sequence[Mapping[str, Any]],
    boxes: Sequence[AirBoxSpec],
    *,
    skipped: Sequence[Mapping[str, Any]] = (),
    live_error: str | None = None,
    env_available: bool = True,
) -> str:
    """Three/four-state classification: VERIFIED / PARTIAL / FAILED / UNVERIFIED."""
    if not env_available:
        return STATUS_UNVERIFIED
    box_list = list(boxes)
    cases_list = list(cases)
    all_runs = [run for c in cases_list for run in (c.get("runs") or {}).values() if isinstance(run, Mapping)]
    solved = [r for r in all_runs if r.get("solved") is True]
    if not solved:
        return STATUS_UNVERIFIED
    for r in all_runs:
        if r.get("solved") is not True or (r.get("checks") or {}).get("passed") is not True:
            return STATUS_FAILED
    if skipped:
        primary = box_list[:2] if len(box_list) >= 2 else box_list
        ok_primary = bool(cases_list and primary) and all(
            all(
                (c.get("runs") or {}).get(b.box_id, {}).get("solved") is True
                and ((c.get("runs") or {}).get(b.box_id, {}).get("checks") or {}).get("passed") is True
                for b in primary
            )
            for c in cases_list
        )
        return STATUS_PARTIAL if ok_primary else STATUS_UNVERIFIED
    if live_error:
        return STATUS_UNVERIFIED
    planned = len(cases_list) * len(box_list)
    if planned == 0 or len(all_runs) != planned or len(solved) != planned:
        return STATUS_UNVERIFIED
    return STATUS_VERIFIED


def _limitations(cfg: AirboxStudyConfig) -> list[str]:
    cases_txt = ", ".join(
        f"w{float(w):g}/t{float(t):g}/{float(f):g}kHz" for w, t, f in cfg.cases
    )
    boxes_txt = " -> ".join(f"{b.width_mm:g}x{b.height_mm:g} mm ({b.role})" for b in cfg.boxes)
    return [
        "2-D planar extrusion (depth = %.3f m) of one isolated rectangular foil; no 3-D terminations, vias, leads or end effects."
        % cfg.depth_m,
        "No magnetic core, no neighbouring turns/layers and no explicit return conductor; the A = 0 air-box boundary closes the return flux. "
        "Larger boxes reduce the boundary effect but are still an artificial A = 0 boundary, not infinite free space, and do not represent winding-window proximity effect.",
        "Only %d representative cases are tested (%s); other v014 grid points (w = 10 mm, t = 0.1/0.35 mm) are not re-solved for box sensitivity, so inference beyond these cases is not established."
        % (len(cfg.cases), cases_txt),
        "Identical copper block mesh %.3f mm and air mesh %.3f mm are used for every case and box; only box half-widths change. No per-box mesh-convergence study is run, so mesh noise is not separately bounded; larger boxes contain more air elements at the same nominal air mesh."
        % (cfg.mesh_copper_mm, cfg.mesh_air_mm),
        "Box-refinement sequence: %s. Differences between consecutive boxes are measured, but convergence to an infinite free-space strip is not proven."
        % boxes_txt,
        "R_dc is the box-independent analytic 0 Hz value rho*depth/(w*t) (rho fixed at the 20 degC copper constant); no separate DC FEMM solve and no thermal or temperature-rise effect is modeled.",
        "1-D references assume an infinite-width foil (symmetric double-sided slab Re[(z/2)coth(z/2)] and one-sided Dowell m=1 Re[z coth z]); the 2-D finite-width foil also carries edge current crowding, so deviations from 1-D are expected and 'between 1-D brackets' is informational, not a gating condition.",
        "Each (case, box) is one monochromatic FEMM time-harmonic solve at a single frequency (100 or 400 kHz), not a continuous frequency sweep; absolute agreement with experiment is not established here.",
        "The 1% (minor) and 5% (material) relative-change thresholds used in the summary flags are reporting conventions of this study, not validated accuracy limits.",
        "L2_FEMM_2D_AC research sensitivity study only: NOT a production AC adapter, NOT surrogate training data (no train/test split is defined here) and NOT_RELEASED for hardware.",
        "Raw .fem/.ans files were hashed (SHA-256) and deleted after the study; only the manifest in raw_cleanup (and each case.runs[box_id].raw_files) is kept, so re-inspection needs a script rerun.",
    ]


def _relative_or_str(path: Path) -> str:
    try:
        return path.resolve().relative_to(ROOT.resolve()).as_posix()
    except Exception:
        return str(path)


def _selection_rationale(cfg: AirboxStudyConfig, v014_cases: Mapping[str, Mapping[str, Any]] | None) -> str:
    base = (
        "matched width pairs (narrow vs wide at the same thickness and frequency) on the thickest foil t = 0.5 mm at "
        "both frequencies 100 kHz and 400 kHz: in v014 these have the largest R_ac/R_dc values and the largest width gaps, "
        "and w = 20 mm has only 5 mm lateral clearance in the 30x20 mm standard box"
    )
    if not v014_cases:
        return base
    plan = plan_cases(cfg.cases)
    groups: dict[tuple[float, float], list[dict[str, Any]]] = {}
    for p in plan:
        groups.setdefault((float(p["thickness_mm"]), float(p["frequency_khz"])), []).append(p)
    bits: list[str] = []
    for (t, f), grp in sorted(groups.items()):
        solved = []
        for p in sorted(grp, key=lambda e: float(e["width_mm"])):
            v = v014_cases.get(p["case_id"])
            if v and v.get("solved") is True:
                solved.append((float(p["width_mm"]), float(v["r_ac_over_r_dc"])))
        if len(solved) >= 2:
            (wn, rn), (ww, rw) = solved[0], solved[-1]
            bits.append(
                f"t={t:g} mm, f={f:g} kHz: w{wn:g} R_ac/R_dc={rn:.4f}, w{ww:g} R_ac/R_dc={rw:.4f} "
                f"({(rw - rn) / rn * 100:+.2f}%)"
            )
    return base + ("; v014 reference: " + "; ".join(bits) if bits else "")


def _write_outputs(result: dict[str, Any], out_path: Path, md_path: Path) -> None:
    write_json(out_path, result)
    write_text(md_path, render_markdown(result))


def run_airbox_study(
    config: AirboxStudyConfig | None = None,
    *,
    out_path: str | Path = DEFAULT_OUT,
    md_path: str | Path = DEFAULT_MD,
    temp_root: str | Path = DEFAULT_TEMP_ROOT,
    v014_json_path: str | Path = V014_JSON,
    write_artifacts: bool = True,
) -> dict[str, Any]:
    """Run real FEMM solves for every (case, box), clean raw files and optionally write JSON + MD."""
    cfg = config or AirboxStudyConfig()
    started = datetime.now(timezone.utc)
    t_all = time.perf_counter()
    out_file, md_file = Path(out_path), Path(md_path)
    tmp_root = Path(temp_root)
    if not str(tmp_root).isascii():
        raise ValueError(f"temp_root must be an ASCII path for FEMM, got {tmp_root}")
    plan = plan_cases(cfg.cases)
    boxes = list(cfg.boxes)
    v014_path = Path(v014_json_path)
    v014_md_path = v014_path.with_suffix(".md")

    v014_sha_before = sha256_file(v014_path) if v014_path.exists() else None
    v014_md_sha_before = sha256_file(v014_md_path) if v014_md_path.exists() else None
    v014_status = None
    v014_cases: dict[str, dict[str, Any]] | None = None
    v014_error = None
    if v014_path.exists():
        try:
            v014_status = json.loads(v014_path.read_text(encoding="utf-8")).get("status")
        except Exception as exc:
            v014_error = f"{type(exc).__name__}: {exc}"
        v014_cases, read_err = read_v014_cases(v014_path)
        if read_err:
            v014_error = read_err if v014_error is None else f"{v014_error}; {read_err}"

    env = femm_environment()
    try:
        pyfemm_version = importlib.metadata.version("pyfemm")
    except Exception:
        pyfemm_version = None
    tmp_root.mkdir(parents=True, exist_ok=True)
    preexisting = sorted(p.name for p in tmp_root.iterdir())
    run_dir = Path(tempfile.mkdtemp(prefix="run_", dir=str(tmp_root)))

    planned_pairs = [(str(p["case_id"]), b) for p in plan for b in boxes]
    attempted: set[tuple[str, str]] = set()
    skipped: list[dict[str, Any]] = []
    skipped_ids: set[tuple[str, str]] = set()
    errors: list[dict[str, Any]] = []
    session_error: str | None = None
    session_enter_s = 0.0
    solves_phase_s = 0.0
    case_runs: dict[str, dict[str, dict[str, Any]]] = {str(p["case_id"]): {} for p in plan}
    raw_cleanup: dict[str, Any] = {"state": "pending", "temp_root": str(tmp_root), "run_dir": str(run_dir)}

    meta: dict[str, Any] = {
        "timestamps_utc": {"started": started.isoformat(), "finished": None, "elapsed_s": None},
        "solver": {
            "name": "FEMM 4.2 22Oct2023 (fkern magnetics, time-harmonic planar)",
            "interface": "pyfemm mi_*/mo_* API via ac_probe.simulate_ac_foil_case inside one planarmag.solvers.femm.adapter.FemmSession (built-in cross-process lock + ASCII staging)",
            "femm_environment": env,
            "pyfemm_version": pyfemm_version,
            "tier_tag": "L2_FEMM_2D_AC_AIRBOX_SENSITIVITY",
            "model_scope": "2-D planar time-harmonic magnetics with eddy currents; one isolated solid copper foil per solve in a series circuit; air-box size varied at fixed copper/air mesh",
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
                "depth_m": float(cfg.depth_m),
                "depth_mm": float(cfg.depth_m * 1e3),
                "outer_boundary": "A = 0 on all four box sides (Prescribed A, A0=0)",
                "air_boxes": [b.to_metadata() for b in boxes],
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
                "copper_block_mesh_mm": float(cfg.mesh_copper_mm),
                "air_mesh_mm": float(cfg.mesh_air_mm),
                "rule": "identical copper block mesh and air mesh for every case and every air box; only box half-widths change",
            },
            "solver_settings": {
                "precision": 1e-9,
                "min_angle_deg": 30.0,
                "acsolver": 0,
                "units": "millimeters",
                "problem_type": "planar",
            },
            "r_dc_basis": "analytic 0 Hz: rho_ohm_m * depth_m / (width_m * thickness_m) (independent of air box)",
            "v014_reference": {
                "path": _relative_or_str(v014_path),
                "md_path": _relative_or_str(v014_md_path),
                "read_only": True,
                "available": bool(v014_path.exists()),
                "status": v014_status,
                "sha256_before": v014_sha_before,
                "sha256_after": None,
                "md_sha256_before": v014_md_sha_before,
                "md_sha256_after": None,
                "unchanged": None,
                "error": v014_error,
                "note": "V0.1.4 foil_scan_v014.json/.md are read only for provenance/reference values; they are never modified by this study.",
            },
        },
        "plan": {
            "case_ids": [str(p["case_id"]) for p in plan],
            "boxes": [b.to_metadata() for b in boxes],
            "n_cases": len(plan),
            "n_boxes": len(boxes),
            "n_solves_planned": len(planned_pairs),
            "solve_order": "case-major: for each case, standard box then each larger box in the configured order",
            "case_selection_rationale": _selection_rationale(cfg, v014_cases),
            "time_budget_s": None if cfg.time_budget_s is None else float(cfg.time_budget_s),
            "skipped_solve_count": 0,
            "case_id_convention": "w<width>mm_t<thickness>mm_f<frequency>khz (decimal point written as p)",
            "solve_tag_convention": "<case_id>__<box_id> (raw .fem/.ans file stem)",
        },
    }
    result: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "study_id": STUDY_ID,
        "kind": KIND,
        "status": STATUS_UNVERIFIED,
        "status_meaning": {
            STATUS_VERIFIED: "every planned (case, box) pair solved in real FEMM and passed per-case gating checks",
            STATUS_PARTIAL: "all cases solved and passed checks for the standard and expanded boxes, but optional extra-large box solves were skipped (see skipped)",
            STATUS_FAILED: "real FEMM solves ran but at least one solve failed or a gating post-check contradicted expectations (see errors/cases)",
            STATUS_UNVERIFIED: "FEMM/pyfemm unavailable, FEMM session failed, or primary standard+expanded coverage is incomplete; see errors/skipped",
        },
        "metadata": meta,
        "cases": [],
        "skipped": skipped,
        "summary": {},
        "raw_cleanup": raw_cleanup,
        "errors": errors,
        "status_rationale": "",
        "artifacts_written": {"json": None, "md": None},
        "timings_s": {"session_enter_s": 0.0, "solves_phase_s": 0.0, "total_s": 0.0},
    }

    if not env.get("available"):
        errors.append(
            {
                "stage": "environment",
                "case_id": None,
                "box_id": None,
                "message": f"FEMM/pyfemm environment unavailable: {env.get('error')}",
            }
        )
        for cid, box in planned_pairs:
            skipped.append(
                {"case_id": cid, "box_id": box.box_id, "role": box.role, "reason": "femm_environment_unavailable"}
            )
            skipped_ids.add((cid, box.box_id))
    else:
        try:
            t_enter = time.perf_counter()
            with FemmSession() as session:  # one shared session; built-in cross-process lock held throughout
                session_enter_s = time.perf_counter() - t_enter
                t_phase = time.perf_counter()
                for p in plan:
                    cid = str(p["case_id"])
                    for box in boxes:
                        elapsed_phase = time.perf_counter() - t_phase
                        if cfg.time_budget_s is not None and elapsed_phase > float(cfg.time_budget_s):
                            skipped.append(
                                {
                                    "case_id": cid,
                                    "box_id": box.box_id,
                                    "role": box.role,
                                    "reason": "time_budget_exceeded_before_start",
                                    "elapsed_phase_s": float(elapsed_phase),
                                }
                            )
                            skipped_ids.add((cid, box.box_id))
                            continue
                        spec = spec_for_case(cfg, p, box)
                        tag = solve_tag(cid, box.box_id)
                        attempted.add((cid, box.box_id))
                        try:
                            rec = simulate_ac_foil_case(
                                spec,
                                float(p["frequency_hz"]),
                                run_dir,
                                session=session,
                                case_id=tag,
                                mesh_copper_m=float(cfg.mesh_copper_mm) * 1e-3,
                            )
                        except FemmAcProbeError as exc:
                            case_runs[cid][box.box_id] = failed_run_record(p, box, exc.stage, str(exc))
                            errors.append(
                                {
                                    "stage": exc.stage,
                                    "case_id": cid,
                                    "box_id": box.box_id,
                                    "message": str(exc),
                                }
                            )
                            continue
                        except Exception as exc:  # unexpected real failure; recorded, never fabricated
                            case_runs[cid][box.box_id] = failed_run_record(
                                p, box, "unexpected", f"{type(exc).__name__}: {exc}"
                            )
                            errors.append(
                                {
                                    "stage": "unexpected",
                                    "case_id": cid,
                                    "box_id": box.box_id,
                                    "message": f"{type(exc).__name__}: {exc}",
                                }
                            )
                            continue
                        case_runs[cid][box.box_id] = build_run_record(p, box, rec, spec)
                solves_phase_s = time.perf_counter() - t_phase
        except Exception as exc:  # FemmSession open/close failure (e.g. lock timeout)
            session_error = f"FemmSession failure: {type(exc).__name__}: {exc}"
            errors.append({"stage": "session", "case_id": None, "box_id": None, "message": session_error})
        for cid, box in planned_pairs:
            if (cid, box.box_id) not in attempted and (cid, box.box_id) not in skipped_ids:
                skipped.append(
                    {
                        "case_id": cid,
                        "box_id": box.box_id,
                        "role": box.role,
                        "reason": "session_unavailable_or_aborted_before_solve",
                    }
                )
                skipped_ids.add((cid, box.box_id))

    # ---- assemble cases, attach raw manifest, cleanup (always attempted) ----
    cases: list[dict[str, Any]] = []
    for p in plan:
        cid = str(p["case_id"])
        v014_entry = (v014_cases or {}).get(cid)
        cases.append(build_case_record(p, case_runs[cid], v014_entry, boxes))
    manifest = _collect_manifest(run_dir)
    for c in cases:
        cid = str(c["case_id"])
        for box_id, run in c["runs"].items():
            tag = solve_tag(cid, box_id)
            run["raw_files"] = [e for e in manifest if e["name"] in (f"{tag}.fem", f"{tag}.ans")]
    cleanup = _cleanup_run_dir(run_dir, manifest)
    temp_root_removed = False
    if tmp_root.exists() and not any(tmp_root.iterdir()):
        try:
            tmp_root.rmdir()
            temp_root_removed = True
        except OSError:
            temp_root_removed = False
    raw_cleanup = {
        "policy": "raw .fem/.ans written under an ASCII temp dir, hashed (SHA-256) and size-recorded per solve, then deleted; only this manifest is kept",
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
    result["cases"] = cases
    result["raw_cleanup"] = raw_cleanup
    meta["plan"]["skipped_solve_count"] = len(skipped)
    manifest_by_name = {e["name"]: e for e in manifest}
    for c in cases:
        for run in c["runs"].values():
            run["raw_files"] = [manifest_by_name.get(f["name"], f) for f in run["raw_files"]]
    summary_raw = {k: v for k, v in raw_cleanup.items() if k != "files"}
    summary_raw["per_solve_manifest"] = (
        "each case.runs[box_id].raw_files lists its .fem/.ans bytes, SHA-256 and deleted flag (2 files per solved solve)"
    )

    # ---- v014 read-only hashes after solve ----
    v014_sha_after = sha256_file(v014_path) if v014_path.exists() else None
    v014_md_sha_after = sha256_file(v014_md_path) if v014_md_path.exists() else None
    if v014_sha_before is None:
        v014_unchanged = None
    else:
        md_ok = True if v014_md_sha_before is None else bool(v014_md_sha_before == v014_md_sha_after)
        v014_unchanged = bool(v014_sha_before == v014_sha_after and md_ok)
    meta["model"]["v014_reference"].update(
        {
            "sha256_after": v014_sha_after,
            "md_sha256_after": v014_md_sha_after,
            "unchanged": v014_unchanged,
        }
    )

    # ---- summary / status ----
    limitations = _limitations(cfg)
    summary = summarize_study(
        cases,
        boxes,
        raw_cleanup=summary_raw,
        skipped=skipped,
        limitations=limitations,
    )
    result["summary"] = summary
    if not env.get("available"):
        status = STATUS_UNVERIFIED
        rationale = "No real FEMM AC solve was possible (environment unavailable); only failure evidence is recorded, no sensitivity numbers are claimed."
    else:
        status = classify_study_status(cases, boxes, skipped=skipped, live_error=session_error, env_available=True)
        conc = summary["conclusion"]
        total_planned = len(cases) * len(boxes)
        if status == STATUS_VERIFIED:
            sv_max = conc["standard_vs_v014_max_abs_rel_diff_r_ac"]
            sv_txt = "n/a (v014 reference unavailable)" if sv_max is None else f"{sv_max:.3e}"
            rationale = (
                f"Real FEMM 4.2 planar AC magnetics solved all {summary['solves_solved']}/{total_planned} planned (case, box) pairs "
                f"({len(cases)} cases x {len(boxes)} boxes); every solve passed per-case gating checks "
                "(finite positive values, R_ac >= R_dc, prescribed-current KCL, block-current KCL, power identity). "
                f"Standard-box re-solve vs read-only v014: max |rel diff| = {sv_txt}. "
                "VERIFIED_LIVE_AC covers only this bounded 2-D single-foil air-box sensitivity study."
            )
        elif status == STATUS_PARTIAL:
            skipped_n = len(skipped)
            rationale = (
                f"All {len(cases)} cases solved and passed checks for the standard and expanded boxes, but {skipped_n} optional "
                "extra-box solve(s) were skipped under the recording/time-budget rules (see skipped); primary comparison is complete."
            )
        elif status == STATUS_FAILED:
            bad = [
                f"{c['case_id']}/{bid}"
                for c in cases
                for bid, r in (c.get("runs") or {}).items()
                if r.get("solved") is not True or (r.get("checks") or {}).get("passed") is not True
            ]
            rationale = "Real FEMM solves ran but failed/contradicted expectations: " + ", ".join(bad)
        else:
            rationale = (
                "Real FEMM solve coverage is incomplete (session/lock failure or skipped primary box); see errors/skipped. "
                "Only recorded solves are reported and no complete-box claim is made."
            )
    result["status"] = status
    result["status_rationale"] = rationale

    result["timings_s"] = {
        "session_enter_s": float(session_enter_s),
        "solves_phase_s": float(solves_phase_s),
        "total_s": float(time.perf_counter() - t_all),
    }
    meta["timings_s"] = dict(result["timings_s"])
    meta["timestamps_utc"]["finished"] = datetime.now(timezone.utc).isoformat()
    meta["timestamps_utc"]["elapsed_s"] = float(time.perf_counter() - t_all)

    if write_artifacts:
        result["artifacts_written"] = {"json": _relative_or_str(out_file), "md": _relative_or_str(md_file)}
        _write_outputs(result, out_file, md_file)
    return result


# ---------------------------------------------------------------------------
# Markdown rendering (strictly from the result dictionary)
# ---------------------------------------------------------------------------


def _fmt_abs_pct(value: float | None, digits: int = 3) -> str:
    if value is None:
        return "-"
    return f"{abs(float(value)) * 100:.{digits}f}%"


def _fmt_rel_from(value: float | None) -> str:
    """Format a relative change as '+x.xxx%' for the actual R_ac relative change."""
    if value is None:
        return "-"
    return f"{float(value) * 100:+.3f}%"


def _ratio_or_dash(v: object) -> str:
    return f"{float(v):.4f}" if isinstance(v, (int, float)) and math.isfinite(float(v)) else "-"


def render_markdown(result: Mapping[str, Any], *, json_path: str | Path | None = None) -> str:
    """Human-readable summary generated strictly from the result dictionary."""
    meta = result["metadata"]
    summary = result["summary"]
    cases = result["cases"]
    raw = result["raw_cleanup"]
    timings = result.get("timings_s", {})
    plan = meta["plan"]
    model = meta["model"]
    boxes = plan["boxes"]
    box_ids = [b["box_id"] for b in boxes]
    std_box = next((b for b in boxes if b["role"] == "standard"), boxes[0])
    nonstd_boxes = [b for b in boxes if b["box_id"] != std_box["box_id"]]
    expanded_box = next((b for b in boxes if b["role"] == "expanded"), None)
    extra_box = next((b for b in boxes if b["role"] == "extra_large"), None)
    conc = summary["conclusion"]
    settings = model["settings"]
    widths_sorted = sorted({float(c["width_mm"]) for c in settings["cases"]})

    def _sec(v: float | None) -> str:
        return "-" if v is None else f"{float(v):.2e}"

    lines: list[str] = []
    lines.append("# FEMM 2-D 交流单铜箔空气盒尺寸敏感性（airbox_sensitivity_v015，L2）")
    lines.append("")
    lines.append(f"- **状态：`{result['status']}`** — {result['status_rationale']}")
    lines.append(
        f"- 生成时间（UTC）：`{meta['timestamps_utc']['finished']}`；总耗时 {meta['timestamps_utc']['elapsed_s']:.1f} s"
        f"（case×box 求解阶段 {timings.get('solves_phase_s', 0.0):.1f} s；会话/锁等待及 FEMM 启动 {timings.get('session_enter_s', 0.0):.1f} s）"
    )
    solver = meta["solver"]
    lines.append(
        f"- 求解器：{solver['name']}；pyfemm `{solver.get('pyfemm_version')}`；每个 case×box 调用真实 "
        f"`ac_probe.simulate_ac_foil_case`（单个 `FemmSession` 内置跨进程锁，无手动加锁）"
    )
    lines.append(
        "- 口径：2-D planar 时谐磁问题（`newdocument(0)` + `mi_*`/`mo_*`），含涡流；单根孤立铜箔截面、外边界 `A = 0`；"
        "**同一铜/空气网格下只改变空气盒尺寸**；**L2 研究敏感性数据，不是生产 AC 适配器、不是代理模型训练集、不是 3-D、不是硬件发布（NOT_RELEASED）**"
    )
    lines.append(
        "- 数据：`airbox_sensitivity_v015.json`（同目录）；本文件由 `scripts/run_femm_ac_airbox_sensitivity.py` 根据该 JSON 自动生成。"
    )
    lines.append("")
    lines.append("## 目的与设置")
    lines.append("")
    lines.append(
        f"- 目的：检验 `foil_scan_v014`（30 mm × 20 mm 空气盒，w = 20 mm 时侧向净空仅 5 mm）中 "
        "“越宽 R_ac/R_dc 越高”的宽度趋势及数值在更大空气盒下是否保持/变化多大。"
    )
    lines.append(f"- case 选择：{plan['case_selection_rationale']}")
    lines.append(
        f"- 固定条件：铜网格 {model['mesh']['copper_block_mesh_mm']:g} mm，空气网格 {model['mesh']['air_mesh_mm']:g} mm，"
        f"depth = {model['geometry']['depth_m']:g} m，ρ = {model['material']['rho_ohm_m']:g} Ω·m（{model['material']['temperature_c']:g} °C，固定）"
        f"→ σ = {model['material']['sigma_ms_per_m']:.4f} MS/m；μr = {model['material']['mu_r']:g}；串联 1 匝、峰值电流 {model['excitation']['current_peak_a']:g} A；"
        "R_dc 取 0 Hz 解析式 ρ·depth/(w·t)，与空气盒无关。"
    )
    lines.append(
        f"- 求解参数：precision {model['solver_settings']['precision']:g}，最小角 {model['solver_settings']['min_angle_deg']:g}°，"
        f"acsolver={model['solver_settings']['acsolver']}；case 阶段时间预算 {plan['time_budget_s']} s（超时则在 `skipped` 记录）。"
    )
    lines.append("")
    lines.append("| 空气盒 | 角色 | 外形 (mm) | 半宽×半高 (mm) | 面积 (mm²) | 窄箔侧向净空 (mm) | 宽箔侧向净空 (mm) |")
    lines.append("|---|---|---:|---:|---:|---:|---:|")
    for b in boxes:
        if len(widths_sorted) >= 2:
            cn = b["half_x_mm"] - 0.5 * widths_sorted[0]
            cw = b["half_x_mm"] - 0.5 * widths_sorted[-1]
            cw_txt = f"{cw:g}" if cw != cn else "同左"
            lines.append(
                f"| `{b['box_id']}` | {b['role']} | {b['width_mm']:g} × {b['height_mm']:g} | {b['half_x_mm']:g} × {b['half_y_mm']:g} | "
                f"{b['area_mm2']:g} | {cn:g} (w={widths_sorted[0]:g} mm) | {cw:g} (w={widths_sorted[-1]:g} mm) |"
            )
        else:
            cn = b["half_x_mm"] - 0.5 * widths_sorted[0]
            lines.append(
                f"| `{b['box_id']}` | {b['role']} | {b['width_mm']:g} × {b['height_mm']:g} | {b['half_x_mm']:g} × {b['half_y_mm']:g} | "
                f"{b['area_mm2']:g} | {cn:g} (w={widths_sorted[0]:g} mm) | 同左 |"
            )
    lines.append("")
    lines.append("## 逐 case × 空气盒真实 FEMM 结果")
    lines.append("")
    lines.append(
        "| case | w(mm) | t(mm) | f(kHz) | 盒 (mm) | 节点/单元 | R_ac (Ω) | X (Ω) | R_ac/R_dc | 侧向净空(mm) | KCL电流残差 | 块KCL残差 | 功率残差 | 通过 |"
    )
    lines.append("|---|---:|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---|")
    for c in cases:
        for b in boxes:
            r = (c.get("runs") or {}).get(b["box_id"])
            if not r or r.get("solved") is not True:
                err = (r or {}).get("error")
                msg = f"FAILED/MISSING: {err['stage']}: {err['message']}" if isinstance(err, Mapping) else "SKIPPED/MISSING"
                lines.append(
                    f"| {c['case_id']} | {c['width_mm']:g} | {c['thickness_mm']:g} | {c['frequency_khz']:g} | "
                    f"{b['width_mm']:g}×{b['height_mm']:g} | {_md_cell(msg)} | - | - | - | {r['residual_clearance_x_mm'] if r else '-'} | - | - | - | False |"
                )
                continue
            chk = r["checks"]
            lines.append(
                f"| {c['case_id']} | {c['width_mm']:g} | {c['thickness_mm']:g} | {c['frequency_khz']:g} | "
                f"{b['width_mm']:g}×{b['height_mm']:g} | {r['mesh']['nodes']}/{r['mesh']['elements']} | "
                f"{r['r_ac_ohm']:.6g} | {r['x_ohm']:.6g} | {r['r_ac_over_r_dc']:.4f} | {r['residual_clearance_x_mm']:g} | "
                f"{chk['kcl_current_residual_rel']:.1e} | {chk['kcl_block_current_residual_rel']:.1e} | "
                f"{chk['power_identity_rel']:.1e} | {chk['passed']} |"
            )
    lines.append("")
    lines.append("## 与标准盒及 v014 的对比")
    lines.append("")
    hdr = ["case", "w(mm)", "t(mm)", "f(kHz)", "标准盒 R_ac/R_dc", "v014 R_ac/R_dc", "标准 vs v014 ΔR_ac"]
    for b in nonstd_boxes:
        hdr += [f"{b['width_mm']:g}×{b['height_mm']:g} R_ac/R_dc", f"{b['width_mm']:g}×{b['height_mm']:g} vs 标准 ΔR_ac"]
    if expanded_box is not None and extra_box is not None:
        hdr.append(f"{extra_box['width_mm']:g}×{extra_box['height_mm']:g} vs {expanded_box['width_mm']:g}×{expanded_box['height_mm']:g} ΔR_ac")
    lines.append("| " + " | ".join(hdr) + " |")
    lines.append("|---|" + "---:|" * (len(hdr) - 1))
    for c in cases:
        runs = c.get("runs") or {}
        std_run = runs.get(std_box["box_id"]) or {}
        comps = c.get("comparisons") or {}
        sv = comps.get("standard_vs_v014") or {}
        row = [
            c["case_id"],
            f"{c['width_mm']:g}",
            f"{c['thickness_mm']:g}",
            f"{c['frequency_khz']:g}",
            _ratio_or_dash(std_run.get("r_ac_over_r_dc")),
            _ratio_or_dash((c.get("v014") or {}).get("r_ac_over_r_dc")),
            _fmt_rel_from(sv.get("rel_change_r_ac")) if sv.get("available") is True else "-",
        ]
        for b in nonstd_boxes:
            rr = runs.get(b["box_id"]) or {}
            ch = (comps.get("by_box_vs_standard") or {}).get(b["box_id"]) or {}
            row += [
                _ratio_or_dash(rr.get("r_ac_over_r_dc")),
                _fmt_rel_from(ch.get("rel_change_r_ac")) if ch.get("available") is True else "-",
            ]
        if expanded_box is not None and extra_box is not None:
            re_ = runs.get(expanded_box["box_id"]) or {}
            rx = runs.get(extra_box["box_id"]) or {}
            ch = box_change_between_runs(re_, rx)
            row.append(_fmt_rel_from(ch.get("rel_change_r_ac")) if ch.get("available") is True else "-")
        lines.append("| " + " | ".join(row) + " |")
    lines.append("")
    lines.append(
        "注：ΔR_ac = (R_ac(对比盒) − R_ac(参考盒)) / R_ac(参考盒)；因 R_dc 为解析值且与盒无关，它同时也是 R_ac/R_dc 的相对变化。"
    )
    lines.append("")
    lines.append("## 宽度趋势（同 t、f 的相邻宽度：宽箔 vs 窄箔）")
    lines.append("")
    wt = summary["width_trend"]
    lines.append(f"- 定义：{wt['definition']}（容差 {wt['tolerance_rel']:g}）。")
    lines.append(
        "- 相对差 = (R_ac/R_dc(宽) − R_ac/R_dc(窄)) / R_ac/R_dc(窄)；与 v014 的变化为两者相对差之差（百分点）。"
    )
    lines.append("")
    lines.append("| 数据源 | t(mm) | f(kHz) | 窄 w(mm) | 宽 w(mm) | 窄箔 R_ac/R_dc | 宽箔 R_ac/R_dc | 差值(宽−窄) | 相对差 | 宽>窄? | v014 相对差 | 相对差变化 vs v014 |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|")
    for p in wt["v014"]["pairs"]:
        lines.append(
            f"| v014 (30×20 mm) | {p['thickness_mm']:g} | {p['frequency_khz']:g} | {p['w_narrow_mm']:g} | {p['w_wide_mm']:g} | "
            f"{p['ratio_narrow']:.4f} | {p['ratio_wide']:.4f} | {p['gap_abs']:+.4f} | {p['gap_rel'] * 100:+.2f}% | {p['wider_higher']} | "
            f"{p['gap_rel'] * 100:+.2f}% | 0.00 pp |"
        )
    for b in boxes:
        for p in wt["by_box"][b["box_id"]]["pairs"]:
            vgap = p.get("v014_gap_rel")
            dgap = p.get("gap_rel_change_vs_v014")
            lines.append(
                f"| `{b['box_id']}` ({b['width_mm']:g}×{b['height_mm']:g} mm) | {p['thickness_mm']:g} | {p['frequency_khz']:g} | "
                f"{p['w_narrow_mm']:g} | {p['w_wide_mm']:g} | {p['ratio_narrow']:.4f} | {p['ratio_wide']:.4f} | "
                f"{p['gap_abs']:+.4f} | {p['gap_rel'] * 100:+.2f}% | {p['wider_higher']} | "
                f"{'-' if vgap is None else f'{vgap * 100:+.2f}%'} | {'-' if dgap is None else f'{dgap * 100:+.2f} pp'} |"
            )
    if not wt["v014"]["pairs"] and not any(wt["by_box"][b["box_id"]]["pairs"] for b in boxes):
        lines.append("| - | - | - | - | - | - | - | - | - | - | - | - |")
    lines.append("")
    lines.append(
        f"- v014 参考：{wt['v014']['pairs_wider_higher']}/{wt['v014']['pairs_checked']} 对满足“宽箔更高”，"
        f"all_pairs_wider_higher={wt['v014']['all_pairs_wider_higher']}（可用已解 case {wt['v014']['available_cases']} 个）"
    )
    for b in boxes:
        bt = wt["by_box"][b["box_id"]]
        mg = bt.get("max_abs_gap_rel_change_vs_v014")
        lines.append(
            f"- `{b['box_id']}` ({b['width_mm']:g}×{b['height_mm']:g} mm)：{bt['pairs_wider_higher']}/{bt['pairs_checked']} 对满足“宽箔更高”，"
            f"all_pairs_wider_higher={bt['all_pairs_wider_higher']}，与 v014 相对差最大变化 {_fmt_abs_pct(mg, 2) if mg is not None else '-'}（{bt['pairs_checked']}/{bt['pairs_expected']} 对可评估）"
        )
    lines.append(
        f"- 结论标志：width_trend_preserved_in_all_boxes={conc['width_trend_preserved_in_all_boxes']}，"
        f"width_trend_robust_to_airbox={conc['width_trend_robust_to_airbox']}（匹配对总数 {wt['pairs_expected']}）"
    )
    lines.append("")
    lines.append("## 结论（由数据生成）")
    lines.append("")
    bs = summary["box_sensitivity"]
    exp_b = bs.get("expanded_vs_standard")
    exp_std = bs.get("extra_large_vs_standard")
    exp_xl = bs.get("extra_large_vs_expanded")
    items: list[str] = []
    if wt["v014"]["pairs_checked"]:
        items.append(
            f"v014 在匹配宽度对上“越宽 R_ac/R_dc 越高”：{wt['v014']['pairs_wider_higher']}/{wt['v014']['pairs_checked']} 对满足"
            f"（all={wt['v014']['all_pairs_wider_higher']}）。"
        )
    else:
        items.append("v014 参考数据不可用或没有匹配宽度对；无法对照 v014 趋势。")
    for b in boxes:
        bt = wt["by_box"][b["box_id"]]
        items.append(
            f"`{b['box_id']}` ({b['width_mm']:g}×{b['height_mm']:g} mm)：宽度趋势满足 {bt['pairs_wider_higher']}/{bt['pairs_checked']} 对。"
        )
    if wt["pairs_expected"] <= 0:
        trend_head = "宽度趋势判断：所选 case 中没有同 (t, f) 的匹配宽度对，无法评估宽度趋势。"
    elif conc["width_trend_robust_to_airbox"]:
        trend_head = "宽度趋势判断：在所有测试空气盒中，所有匹配宽度对均保持“越宽 R_ac/R_dc 越高”。"
    else:
        trend_head = "宽度趋势判断：至少一个空气盒/匹配对未能保持“越宽 R_ac/R_dc 越高”（或不完整），见上表。"
    items.append(trend_head)
    if exp_b is not None:
        items.append(
            f"扩展盒 vs 标准盒：|ΔR_ac|/R_ac 最大 {_fmt_abs_pct(exp_b['max_abs_rel_change_r_ac'])}（{exp_b['max_abs_rel_change_r_ac_case']}）；"
            f">1% 的 case：{', '.join(exp_b['cases_abs_gt_minor']) or '无'}；>5% 的 case：{', '.join(exp_b['cases_abs_gt_material']) or '无'}。"
        )
    if exp_std is not None:
        items.append(
            f"最大盒 vs 标准盒：|ΔR_ac|/R_ac 最大 {_fmt_abs_pct(exp_std['max_abs_rel_change_r_ac'])}（{exp_std['max_abs_rel_change_r_ac_case']}）；"
            f">1% 的 case：{', '.join(exp_std['cases_abs_gt_minor']) or '无'}；>5% 的 case：{', '.join(exp_std['cases_abs_gt_material']) or '无'}。"
        )
    if exp_xl is not None:
        items.append(
            f"最大盒 vs 扩展盒：|ΔR_ac|/R_ac 最大 {_fmt_abs_pct(exp_xl['max_abs_rel_change_r_ac'])}（{exp_xl['max_abs_rel_change_r_ac_case']}）；"
            f">1% 的 case：{', '.join(exp_xl['cases_abs_gt_minor']) or '无'}；>5% 的 case：{', '.join(exp_xl['cases_abs_gt_material']) or '无'}。"
        )
    sv = summary["standard_vs_v014"]
    if sv["cases_compared"]:
        items.append(
            f"标准盒复算 vs v014：比较 {sv['cases_compared']} 个 case，最大 |ΔR_ac|/R_ac = {_fmt_abs_pct(sv['max_abs_rel_diff_r_ac'])}"
            f"（{sv['max_abs_rel_diff_case']}），全部 ≤1%：{sv['all_cases_within_1pct']}。"
        )
    # plain-language combined judgement computed from the numbers above
    if wt["pairs_expected"] <= 0:
        trend_txt = "所选 case 没有匹配宽度对，宽度趋势无法评估"
    elif conc["width_trend_robust_to_airbox"]:
        trend_txt = "v014 的“越宽 R_ac/R_dc 越高”趋势在所有测试盒尺寸下保持"
    else:
        trend_txt = "v014 的“越宽 R_ac/R_dc 越高”趋势在更大空气盒下未能保持"
    max_changes = [
        x["max_abs_rel_change_r_ac"]
        for x in (exp_b, exp_std)
        if isinstance(x, Mapping) and x.get("max_abs_rel_change_r_ac") is not None
    ]
    if max_changes:
        mval = max(max_changes)
        if mval > MATERIAL_REL_THRESHOLD:
            mag_txt = f"但空气盒尺寸对 R_ac 数值有 >5% 的影响（最大 {_fmt_abs_pct(mval)}）"
        elif mval > MINOR_REL_THRESHOLD:
            mag_txt = f"空气盒尺寸对 R_ac 数值有 1%–5% 的影响（最大 {_fmt_abs_pct(mval)}）"
        else:
            mag_txt = f"空气盒尺寸对 R_ac 数值影响 <1%（最大 {_fmt_abs_pct(mval)}）"
        items.append(f"综合：{trend_txt}，{mag_txt}。以上仅限本研究的 2-D 单箔模型、固定网格与所选 case 集。")
    else:
        items.append(f"综合：{trend_txt}；空气盒尺寸变化数值不可用（缺少可比较的已解 solve）。")
    for it in items:
        lines.append(f"- {it}")
    lines.append("")
    lines.append("## 校验与网格")
    lines.append("")
    chk = summary["checks"]
    lim = chk["limits"]
    lines.append(
        f"- 逐 solve 门控：通过 {summary['solves_passed_checks']}/{summary['solves_recorded']}（已解 {summary['solves_solved']}/{summary['solves_planned']} 计划）；"
        f"最大 KCL 电流残差 {_sec(chk['max_kcl_current_residual_rel'])}（限值 {lim['kcl_current_rel']:g}），"
        f"最大块电流 KCL 残差 {_sec(chk['max_kcl_block_current_residual_rel'])}（限值 {lim['kcl_block_current_rel']:g}），"
        f"最大功率恒等式残差 {_sec(chk['max_power_identity_rel'])}（限值 {lim['power_identity_rel']:g}）"
    )
    msh = summary["mesh"]
    lines.append(
        f"- 网格：已解 {msh['solves']} 个，节点 {msh['nodes_min']}–{msh['nodes_max']}，单元 {msh['elements_min']}–{msh['elements_max']}"
    )
    for b in boxes:
        mb = msh["by_box"][b["box_id"]]
        lines.append(
            f"  - `{b['box_id']}`：{mb['solves']} 个已解，节点 {mb['nodes_min']}–{mb['nodes_max']}，单元 {mb['elements_min']}–{mb['elements_max']}"
        )
    vref = model["v014_reference"]
    lines.append(
        f"- v014 只读校验：read_only={vref['read_only']}，unchanged={vref['unchanged']}，"
        f"sha256 前 `{vref['sha256_before']}` / 后 `{vref['sha256_after']}`"
    )
    if result.get("skipped"):
        lines.append(f"- 跳过 solve：{len(result['skipped'])} 个（原因见 JSON `skipped`）")
        for s in result["skipped"]:
            lines.append(f"  - {s.get('case_id')} / {s.get('box_id')}：{s.get('reason')}")
    else:
        lines.append("- 跳过 solve：0 个（计划内全部执行）")
    lines.append("")
    lines.append("## 原始文件与清理")
    lines.append("")
    lines.append(
        f"- 临时目录 `{raw['temp_root']}`（运行子目录 `{Path(raw['run_dir']).name}`）：{raw['file_count']} 个 .fem/.ans 文件，"
        f"共 {raw['total_bytes']} 字节（{raw['total_bytes'] / (1024 * 1024):.2f} MiB）；全部删除：`{raw['all_deleted']}`；"
        f"运行目录仍存在：`{raw['run_dir_exists_after_cleanup']}`；临时根目录已删除：`{raw['temp_root_removed']}`；"
        f"临时根目录仍存在：`{raw['temp_dir_exists_after_cleanup']}`"
    )
    lines.append("- 每个 solve 的 `.fem/.ans` 文件名、字节数、SHA-256 与删除标记见 JSON 的 `cases[].runs[box_id].raw_files` 及 `raw_cleanup.files`。")
    if result.get("errors"):
        lines.append("")
        lines.append("## 错误记录")
        lines.append("")
        for e in result["errors"]:
            lines.append(f"- stage=`{e.get('stage')}` case=`{e.get('case_id')}` box=`{e.get('box_id')}`: {e.get('message')}")
    lines.append("")
    lines.append("## 局限与边界")
    lines.append("")
    for lim_txt in summary.get("limitations", []):
        lines.append(f"- {lim_txt}")
    lines.append("")
    lines.append("## 复现")
    lines.append("")
    lines.append("```powershell")
    lines.append("python scripts/run_femm_ac_airbox_sensitivity.py")
    lines.append("python -m unittest tests.test_femm_ac_airbox_sensitivity -v")
    lines.append("```")
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _parse_cases(text: str) -> tuple[tuple[float, float, float], ...]:
    triples: list[tuple[float, float, float]] = []
    for item in str(text).split(","):
        item = item.strip()
        if not item:
            continue
        parts = item.split(":")
        if len(parts) != 3:
            raise ValueError(f"case entry {item!r} must be width_mm:thickness_mm:frequency_khz")
        try:
            w, t, f = (float(p) for p in parts)
        except ValueError as exc:
            raise ValueError(f"case entry {item!r}: {exc}") from exc
        triples.append((w, t, f))
    if not triples:
        raise ValueError("--cases must not be empty")
    return tuple(triples)


def _parse_boxes(text: str) -> tuple[AirBoxSpec, ...]:
    dims: list[tuple[float, float]] = []
    for item in str(text).split(","):
        item = item.strip().lower().replace("×", "x").replace("*", "x")
        if not item:
            continue
        parts = item.split("x")
        if len(parts) != 2:
            raise ValueError(f"box entry {item!r} must be WIDTHxHEIGHT in mm")
        try:
            w, h = float(parts[0]), float(parts[1])
        except ValueError as exc:
            raise ValueError(f"box entry {item!r}: {exc}") from exc
        dims.append((w, h))
    if len(dims) < 2:
        raise ValueError("--boxes-mm needs at least two boxes (standard, then expanded)")
    if len(dims) > len(BOX_ROLES):
        raise ValueError(f"--boxes-mm supports at most {len(BOX_ROLES)} boxes")
    boxes = []
    for i, (w, h) in enumerate(dims):
        boxes.append(AirBoxSpec(make_box_id(w, h), w, h, BOX_ROLES[i]))
    return tuple(boxes)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Real-FEMM 2-D AC single-foil air-box size sensitivity study (v015).")
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--md", default=str(DEFAULT_MD))
    parser.add_argument("--tmp-dir", default=str(DEFAULT_TEMP_ROOT))
    parser.add_argument("--v014-json", default=str(V014_JSON))
    parser.add_argument("--cases", default=None, help="comma list width_mm:thickness_mm:frequency_khz (default: 4 matched-pair cases)")
    parser.add_argument("--boxes-mm", default=None, help="comma list WIDTHxHEIGHT mm, order standard,expanded,extra_large")
    parser.add_argument("--time-budget-s", type=float, default=180.0, help="case-phase budget in seconds (<=0 disables)")
    parser.add_argument("--no-write", action="store_true", help="run without writing JSON/MD artifacts")
    args = parser.parse_args(argv)
    budget = None if args.time_budget_s <= 0 else float(args.time_budget_s)
    try:
        cases = _parse_cases(args.cases) if args.cases else DEFAULT_CASES
        boxes = _parse_boxes(args.boxes_mm) if args.boxes_mm else DEFAULT_BOXES
        cfg = AirboxStudyConfig(cases=cases, boxes=boxes, time_budget_s=budget)
    except ValueError as exc:
        print(f"invalid study configuration: {exc}", file=sys.stderr)
        return 2
    res = run_airbox_study(
        cfg,
        out_path=args.out,
        md_path=args.md,
        temp_root=args.tmp_dir,
        v014_json_path=args.v014_json,
        write_artifacts=not args.no_write,
    )
    raw = res["raw_cleanup"]
    cases_out = []
    for c in res["cases"]:
        ratios = {}
        for b in cfg.boxes:
            r = (c.get("runs") or {}).get(b.box_id)
            ratios[b.box_id] = float(r["r_ac_over_r_dc"]) if r and r.get("solved") is True else None
        cases_out.append({"case_id": c["case_id"], "r_ac_over_r_dc": ratios})
    out_info = {"json": args.out, "json_bytes": None, "md": args.md, "md_bytes": None}
    if not args.no_write:
        out_info["json_bytes"] = Path(args.out).stat().st_size if Path(args.out).exists() else None
        out_info["md_bytes"] = Path(args.md).stat().st_size if Path(args.md).exists() else None
    print(
        json.dumps(
            {
                "status": res["status"],
                "solves_solved": res["summary"]["solves_solved"],
                "solves_planned": res["summary"]["solves_planned"],
                "cases": cases_out,
                "width_trend_robust_to_airbox": res["summary"]["conclusion"]["width_trend_robust_to_airbox"],
                "expanded_vs_standard_max_abs_rel_change_r_ac": res["summary"]["conclusion"][
                    "expanded_vs_standard_max_abs_rel_change_r_ac"
                ],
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
