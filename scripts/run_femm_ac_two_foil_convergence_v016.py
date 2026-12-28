#!/usr/bin/env python
"""Multi-level copper-mesh convergence + air-mesh sensitivity for the FEMM 2-D AC two-foil proximity model (V0.1.6).

Question
--------
V0.1.5 ``two_foil_proximity_v015.json`` compared only two copper meshes (0.025 vs
0.015 mm: 0.278 % change in mean per-foil R_ac at 400 kHz) and one wider air box
(60 x 40 mm vs 30 x 20 mm at 0.015 mm: 0.421 % change).  This study adds:

* 400 kHz copper-mesh series (default 0.035 / 0.025 / 0.015 / 0.010 mm, coarse -> fine),
  the 0.025 and 0.015 mm levels being the V0.1.5 meshes (reproducibility check);
* air-mesh sensitivity 0.50 vs 0.25 mm at 400 kHz on the finest copper mesh;
* optional 100 kHz copper-mesh series (default 0.025 / 0.015 / 0.010 mm);
* optional wider air box (60 x 40 mm vs 30 x 20 mm) re-check on the finest copper mesh.

All geometry / circuit / solver settings are inherited *unchanged* from V0.1.5 by
reusing ``scripts/run_femm_ac_two_foil.py`` (``TwoFoilSpec`` + ``simulate_two_foil_case``):
two 5 x 0.5 mm copper foils, 0.2 mm gap (centre-to-centre 0.7 mm), depth 20 mm
(Maxwell foil length; R_ac/R_dc is invariant to the 2-D extrusion depth - V0.1.5
verified 20 mm vs 1.0 m scaling exactly), opposite series peak currents +1 A / -1 A,
30 x 20 mm air box with A = 0 outer boundary, rho = 1.724e-8 ohm*m (Cduct = 58.0046 MS/m).
Every run is a real FEMM 4.2 time-harmonic planar magnetics solve inside ONE
``FemmSession`` (built-in cross-process file lock; no manual locking).

Pre-registered convergence criterion (written before looking at the data)
-------------------------------------------------------------------------
For a copper-mesh series at fixed frequency / air mesh / air box / depth:

* valid level = solved level whose per-run gating checks passed (prescribed-current
  KCL, block-current KCL, per-foil and total power identity, non-negative losses,
  R_ac/R_dc > 1.001, mirror symmetry);
* adjacent change: ``abs(R_ac_mean(fine) - R_ac_mean(coarse)) / R_ac_mean(fine)``
  where ``R_ac_mean`` is the mean per-foil R_ac = 0.5 * Re(V1/I1 + V2/I2);
* ``mesh_refinement_effective``: >= ``min_levels`` (3) valid levels AND nodes and
  elements both strictly increase for every adjacent coarse -> fine pair;
* ``converged``: all planned levels of the series recorded and valid AND
  ``mesh_refinement_effective`` AND the finest two levels' absolute relative
  change <= 1 % (``CONVERGENCE_TOL_REL``).  No Richardson extrapolation / GCI.
* air-mesh check: ``abs(R_ac(air 0.25 mm) - R_ac(air 0.50 mm)) / R_ac(air 0.50 mm) <= 1 %``
  on the finest 400 kHz copper mesh at the baseline box.
* wide-box check: ``abs(R_ac(60x40) - R_ac(30x20)) / R_ac(30x20) <= 2 %`` (same
  threshold as V0.1.5) on the finest 400 kHz copper mesh.
* reproducibility vs V0.1.5: overlapping (frequency, copper mesh, air 0.5 mm,
  30 x 20 mm box) runs must match V0.1.5 node/element counts and mean per-foil R_ac
  within 1e-6 relative.  The V0.1.5 artifact is read-only (SHA-256 before/after).

Time budget / failures
----------------------
Runs are executed in priority order (400 kHz copper levels -> 400 kHz air-mesh check
-> 100 kHz copper levels -> wide-box re-check).  Before each run the elapsed case-phase
wall time (after the FEMM session is acquired; lock waiting is reported separately) is
compared with ``time_budget_s`` (240 s); remaining runs are recorded in ``skipped_runs``
with a reason and never silently dropped.  A failed run (FEMM error, memory error,
unexpected exception) is recorded with its real stage / exception type / message and
null numerics; later runs continue so completed data is preserved.

Outputs / cleanup
-----------------
Compact JSON ``artifacts/data_factory/femm_ac_probe/two_foil_convergence_v016.json``
(< 250 KB) and ``two_foil_convergence_v016.md``.  Raw ``.fem`` / ``.ans`` files are
staged under ``D:\\Temp\\19863\\opencode\\femm_ac_two_foil_conv_tmp``, hashed
(SHA-256) and size-recorded per file, then deleted; the run directory and the temp
root are removed and their non-existence is recorded.  V0.1.5 two-foil artifacts and
the Maxwell 3-D two-foil JSON are read-only (hashes recorded before/after).  No AEDT
run, no git operations.

Honesty boundaries
------------------
L2 FEMM 2-D research probe only: not a production AC adapter, not surrogate training
data, does not modify or re-grade the Maxwell 3-D record, and hardware remains
NOT_RELEASED.
"""

from __future__ import annotations

import argparse
import cmath
import importlib.metadata
import importlib.util
import json
import math
import sys
import tempfile
import time
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.core.io import sha256_file, write_json, write_text  # noqa: E402
from planarmag.solvers.femm.ac_probe import (  # noqa: E402
    _cleanup_run_dir,
    _collect_manifest,
    _md_cell,
    _safe_tag,
)
from planarmag.solvers.femm.adapter import FemmSession, femm_environment  # noqa: E402


def _load_two_foil_module():
    """Import the sibling V0.1.5 two-foil solver script (not a package)."""
    name = "pmdos_run_femm_ac_two_foil_for_v016"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / "run_femm_ac_two_foil.py")
    if spec is None or spec.loader is None:  # pragma: no cover - defensive
        raise ImportError("cannot load scripts/run_femm_ac_two_foil.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


two_foil = _load_two_foil_module()

SCHEMA_VERSION = "1.0"
RECORD_ID = "femm_ac_two_foil_convergence_v016"
KIND = "two_foil_copper_mesh_convergence_and_air_mesh_sensitivity_femm_2d_planar_ac"
TIER_TAGS = [
    "L2_FEMM_2D_AC_TWO_FOIL_CONVERGENCE",
    "L1_DOWELL_M1_REFERENCE",
    "L3_MAXWELL_3D_READ_ONLY_COMPARISON",
]
STATUS_VERIFIED = "VERIFIED_LIVE_AC_2D_TWO_FOIL_CONVERGENCE"
STATUS_PARTIAL = "PARTIAL_LIVE_AC_2D_TWO_FOIL_CONVERGENCE"
STATUS_FAILED = "FAILED"
STATUS_UNVERIFIED = "UNVERIFIED"
ALLOWED_STATUSES = (STATUS_VERIFIED, STATUS_PARTIAL, STATUS_FAILED, STATUS_UNVERIFIED)

ARTIFACT_DIR = ROOT / "artifacts" / "data_factory" / "femm_ac_probe"
DEFAULT_OUT = ARTIFACT_DIR / "two_foil_convergence_v016.json"
DEFAULT_MD = ARTIFACT_DIR / "two_foil_convergence_v016.md"
DEFAULT_TEMP_ROOT = Path(r"D:\Temp\19863\opencode\femm_ac_two_foil_conv_tmp")
V015_JSON_REL = Path("artifacts/data_factory/femm_ac_probe/two_foil_proximity_v015.json")
V015_MD_REL = Path("artifacts/data_factory/femm_ac_probe/two_foil_proximity_v015.md")
MAXWELL_TWO_FOILS_REL = Path("artifacts/maxwell_v012/maxwell_3d_two_foils.json")
READ_ONLY_SOURCES = {
    "v015_two_foil_json": V015_JSON_REL,
    "v015_two_foil_md": V015_MD_REL,
    "maxwell_two_foils_json": MAXWELL_TWO_FOILS_REL,
}

MAX_JSON_BYTES = 250 * 1024
MAX_MD_BYTES = 64 * 1024

# Per-run gating tolerances, identical to V0.1.5 two_foil_proximity_v015
CURRENT_TOL = 1.0e-5
BLOCK_CURRENT_TOL = 1.0e-5
POWER_TOTAL_TOL = 1.0e-5
POWER_PER_FOIL_TOL = 5.0e-4
SYMMETRY_TOL = 1.0e-3
AC_RATIO_MIN = 1.001
# Pre-registered convergence / sensitivity thresholds
CONVERGENCE_TOL_REL = 0.01
AIR_MESH_TOL_REL = 0.01
BOX_SENSITIVITY_TOL = 0.02
REPRO_TOL_REL = 1.0e-6
MAXWELL_AGREE_TOL = 0.10
MIN_LEVELS = 3

CONVERGENCE_RULE = (
    "all planned levels of the series solved and passed per-run gating checks AND >=min_levels valid levels AND "
    "nodes and elements both strictly increase for every adjacent coarse->fine pair (mesh_refinement_effective) AND "
    "|R_ac_mean(finest) - R_ac_mean(second_finest)| / R_ac_mean(finest) <= threshold_rel"
)

PLAN_400K_GROUP = "copper_400khz"
PLAN_100K_GROUP = "copper_100khz"
AIR_CHECK_GROUP = "air_mesh_400khz"
WIDE_BOX_GROUP = "wide_box_400khz"


@dataclass(frozen=True)
class TwoFoilConvergenceConfig:
    """Mesh levels, sensitivity checks, thresholds and time budget of the V0.1.6 study."""

    copper_levels_400khz_mm: tuple[float, ...] = (0.035, 0.025, 0.015, 0.010)
    copper_levels_100khz_mm: tuple[float, ...] = (0.025, 0.015, 0.010)
    air_mesh_baseline_mm: float = 0.50
    air_mesh_fine_mm: float = 0.25
    air_mesh_check_copper_mm: float | None = None  # None -> finest 400 kHz copper level
    wide_box_full_mm: tuple[float, float] = (60.0, 40.0)
    depth_m: float = 0.02
    frequency_400khz_hz: float = 400.0e3
    frequency_100khz_hz: float = 100.0e3
    convergence_tol_rel: float = CONVERGENCE_TOL_REL
    air_mesh_tol_rel: float = AIR_MESH_TOL_REL
    box_tol_rel: float = BOX_SENSITIVITY_TOL
    repro_tol_rel: float = REPRO_TOL_REL
    min_levels: int = MIN_LEVELS
    time_budget_s: float | None = 240.0
    run_100khz_series: bool = True
    run_wide_box_check: bool = True

    def __post_init__(self) -> None:
        thickness_mm = two_foil.TwoFoilSpec().thickness_m * 1e3
        for name in ("copper_levels_400khz_mm", "copper_levels_100khz_mm"):
            levels = getattr(self, name)
            if not isinstance(levels, (tuple, list)) or len(levels) < 3:
                raise ValueError(f"{name} must contain at least 3 copper-mesh levels")
            for v in levels:
                if not (isinstance(v, (int, float)) and math.isfinite(v) and 0 < float(v) <= thickness_mm):
                    raise ValueError(f"{name} values must be in (0, {thickness_mm:g}] mm, got {v!r}")
            vals = [float(v) for v in levels]
            if len(set(vals)) != len(vals):
                raise ValueError(f"{name} must not contain duplicates")
            if any(fine >= coarse for coarse, fine in zip(vals, vals[1:])):
                raise ValueError(f"{name} must be listed coarse -> fine (strictly decreasing), got {vals!r}")
        for name in ("air_mesh_baseline_mm", "air_mesh_fine_mm", "depth_m", "frequency_400khz_hz", "frequency_100khz_hz"):
            v = getattr(self, name)
            if not (isinstance(v, (int, float)) and math.isfinite(v) and v > 0):
                raise ValueError(f"{name} must be positive and finite, got {v!r}")
        if not (float(self.air_mesh_fine_mm) < float(self.air_mesh_baseline_mm)):
            raise ValueError("air_mesh_fine_mm must be smaller than air_mesh_baseline_mm")
        if abs(float(self.depth_m) - two_foil.TwoFoilSpec().depth_m) > 1e-12:
            raise ValueError("depth_m must equal the V0.1.5 baseline 0.02 m for geometry compatibility")
        if abs(float(self.frequency_400khz_hz) - 400.0e3) > 1e-6 or abs(float(self.frequency_100khz_hz) - 100.0e3) > 1e-6:
            raise ValueError("this study fixes 400 kHz primary and 100 kHz optional frequencies")
        if self.air_mesh_check_copper_mm is not None:
            v = self.air_mesh_check_copper_mm
            if not (isinstance(v, (int, float)) and math.isfinite(v) and v > 0):
                raise ValueError("air_mesh_check_copper_mm must be None or positive finite")
            if not any(abs(float(v) - float(x)) <= 1e-12 for x in self.copper_levels_400khz_mm):
                raise ValueError("air_mesh_check_copper_mm must be one of copper_levels_400khz_mm")
        wb = self.wide_box_full_mm
        if not isinstance(wb, (tuple, list)) or len(wb) != 2:
            raise ValueError("wide_box_full_mm must be (full_width_mm, full_height_mm)")
        base = two_foil.TwoFoilSpec()
        base_box = (2 * base.box_half_x_m * 1e3, 2 * base.box_half_y_m * 1e3)
        if not all(isinstance(v, (int, float)) and math.isfinite(v) and v > 0 for v in wb):
            raise ValueError("wide_box_full_mm values must be positive and finite")
        if float(wb[0]) < base_box[0] or float(wb[1]) < base_box[1]:
            raise ValueError(f"wide_box_full_mm must not be smaller than the baseline box {base_box}")
        for name in ("convergence_tol_rel", "air_mesh_tol_rel", "box_tol_rel", "repro_tol_rel"):
            v = getattr(self, name)
            if not (isinstance(v, (int, float)) and math.isfinite(v) and 0 < v < 1):
                raise ValueError(f"{name} must be in (0, 1), got {v!r}")
        if not (isinstance(self.min_levels, int) and 3 <= self.min_levels <= len(self.copper_levels_400khz_mm)):
            raise ValueError(f"min_levels must be an integer in [3, {len(self.copper_levels_400khz_mm)}]")
        if self.time_budget_s is not None:
            if not (isinstance(self.time_budget_s, (int, float)) and math.isfinite(self.time_budget_s) and self.time_budget_s > 0):
                raise ValueError("time_budget_s must be positive and finite or None")
        if not isinstance(self.run_100khz_series, bool) or not isinstance(self.run_wide_box_check, bool):
            raise ValueError("run_100khz_series and run_wide_box_check must be bool")
        # air mesh must not exceed box half-sizes
        if float(self.air_mesh_baseline_mm) > base.box_half_y_m * 1e3:
            raise ValueError("air_mesh_baseline_mm is larger than the air box half-height")

    @property
    def resolved_air_mesh_check_copper_mm(self) -> float:
        if self.air_mesh_check_copper_mm is None:
            return float(min(self.copper_levels_400khz_mm))
        return float(self.air_mesh_check_copper_mm)

    def baseline_box_full_mm(self) -> tuple[float, float]:
        base = two_foil.TwoFoilSpec()
        return (2 * base.box_half_x_m * 1e3, 2 * base.box_half_y_m * 1e3)

    def to_metadata(self) -> dict[str, Any]:
        base = two_foil.TwoFoilSpec()
        return {
            "copper_levels_400khz_mm": [float(v) for v in self.copper_levels_400khz_mm],
            "copper_levels_100khz_mm": [float(v) for v in self.copper_levels_100khz_mm],
            "copper_levels_order": "coarse -> fine (strictly decreasing maximum copper block element size)",
            "air_mesh_baseline_mm": float(self.air_mesh_baseline_mm),
            "air_mesh_fine_mm": float(self.air_mesh_fine_mm),
            "air_mesh_check_copper_mm": self.resolved_air_mesh_check_copper_mm,
            "baseline_box_full_mm": list(self.baseline_box_full_mm()),
            "wide_box_full_mm": [float(v) for v in self.wide_box_full_mm],
            "depth_m": float(self.depth_m),
            "foil_width_m": float(base.width_m),
            "foil_thickness_m": float(base.thickness_m),
            "gap_m": float(base.gap_m),
            "rho_ohm_m": float(base.rho_ohm_m),
            "current_peak_a": float(base.current_peak_a),
            "frequency_400khz_hz": float(self.frequency_400khz_hz),
            "frequency_100khz_hz": float(self.frequency_100khz_hz),
            "convergence_tol_rel": float(self.convergence_tol_rel),
            "air_mesh_tol_rel": float(self.air_mesh_tol_rel),
            "box_tol_rel": float(self.box_tol_rel),
            "repro_tol_rel": float(self.repro_tol_rel),
            "min_levels": int(self.min_levels),
            "time_budget_s": None if self.time_budget_s is None else float(self.time_budget_s),
            "run_100khz_series": bool(self.run_100khz_series),
            "run_wide_box_check": bool(self.run_wide_box_check),
        }


# ---------------------------------------------------------------------------
# Plan helpers (pure)
# ---------------------------------------------------------------------------


def _num_tag(value: float) -> str:
    """Compact ASCII number tag: 0.1 -> '0p1', 60 -> '60'."""
    return f"{float(value):g}".replace("-", "m").replace("+", "").replace(".", "p")


def mesh_tag(value_mm: float) -> str:
    """Fixed three-decimal ASCII mesh tag: 0.010 -> '0p010', 0.50 -> '0p500'."""
    return f"{float(value_mm):.3f}".replace("-", "m").replace("+", "").replace(".", "p")


def run_id_for(frequency_khz: float, copper_mm: float, air_mm: float, box_full_mm: Sequence[float]) -> str:
    """Deterministic ASCII run id, e.g. f400khz_cu0p010mm_air0p500mm_box30x20mm."""
    rid = (
        f"f{_num_tag(frequency_khz)}khz_cu{mesh_tag(copper_mm)}mm_"
        f"air{mesh_tag(air_mm)}mm_box{_num_tag(box_full_mm[0])}x{_num_tag(box_full_mm[1])}mm"
    )
    if _safe_tag(rid) != rid:
        raise ValueError(f"run id {rid!r} is not ASCII alphanumeric/._-")
    return rid


def build_plan(cfg: TwoFoilConvergenceConfig) -> list[dict[str, Any]]:
    """Ordered live-solve plan: required 400 kHz levels/air check first, optional checks last."""
    base_box = cfg.baseline_box_full_mm()
    rows: list[dict[str, Any]] = []

    def add(
        group: str,
        role: str,
        required: bool,
        frequency_hz: float,
        copper_mm: float,
        air_mm: float,
        box_full_mm: Sequence[float],
    ) -> None:
        box = (float(box_full_mm[0]), float(box_full_mm[1]))
        freq_khz = frequency_hz / 1e3
        rows.append(
            {
                "run_id": run_id_for(freq_khz, copper_mm, air_mm, box),
                "group": group,
                "role": role,
                "required": bool(required),
                "frequency_hz": float(frequency_hz),
                "frequency_khz": float(freq_khz),
                "mesh_copper_mm": float(copper_mm),
                "mesh_air_mm": float(air_mm),
                "air_box_mm": [box[0], box[1]],
                "box_half_x_m": 0.5 * box[0] * 1e-3,
                "box_half_y_m": 0.5 * box[1] * 1e-3,
                "depth_m": float(cfg.depth_m),
                "elements_across_thickness": float(two_foil.TwoFoilSpec().thickness_m * 1e3) / float(copper_mm),
            }
        )

    for cu in cfg.copper_levels_400khz_mm:
        add(PLAN_400K_GROUP, "copper_level", True, cfg.frequency_400khz_hz, float(cu), cfg.air_mesh_baseline_mm, base_box)
    add(
        AIR_CHECK_GROUP,
        "air_mesh_check",
        True,
        cfg.frequency_400khz_hz,
        cfg.resolved_air_mesh_check_copper_mm,
        cfg.air_mesh_fine_mm,
        base_box,
    )
    if cfg.run_100khz_series:
        for cu in cfg.copper_levels_100khz_mm:
            add(
                PLAN_100K_GROUP,
                "copper_level",
                False,
                cfg.frequency_100khz_hz,
                float(cu),
                cfg.air_mesh_baseline_mm,
                base_box,
            )
    if cfg.run_wide_box_check:
        add(
            WIDE_BOX_GROUP,
            "wide_box_check",
            False,
            cfg.frequency_400khz_hz,
            float(min(cfg.copper_levels_400khz_mm)),
            cfg.air_mesh_baseline_mm,
            cfg.wide_box_full_mm,
        )
    ids = [p["run_id"] for p in rows]
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate run ids in plan")
    return rows


def spec_for_entry(cfg: TwoFoilConvergenceConfig, entry: Mapping[str, Any]) -> Any:
    """TwoFoilSpec identical to V0.1.5 except the air mesh size (and a descriptive spec_id)."""
    base = two_foil.TwoFoilSpec()
    return replace(
        base,
        spec_id=f"two_foil_convergence_v016_{entry['run_id']}",
        mesh_air_m=float(entry["mesh_air_mm"]) * 1e-3,
    )


# ---------------------------------------------------------------------------
# Per-run gating (pure) and compact record assembly
# ---------------------------------------------------------------------------


def evaluate_foil_gating(
    *,
    current: complex,
    prescribed_current: float,
    block_current: complex,
    voltage: complex,
    p_block_w: float,
    r_dc_ohm: float,
    frequency_hz: float,
) -> dict[str, Any]:
    """Derive one foil's R_ac, power residual and gating flags from live complex V/I and block integrals."""
    cur = complex(current)
    volt = complex(voltage)
    bcur = complex(block_current)
    i_pres = float(prescribed_current)
    if i_pres == 0.0:
        raise ValueError("prescribed_current must be non-zero")
    finite = all(
        isinstance(v, (int, float)) and math.isfinite(v)
        for v in (cur.real, cur.imag, volt.real, volt.imag, bcur.real, bcur.imag, p_block_w, r_dc_ohm)
    )
    if finite and abs(cur) > 0.0 and r_dc_ohm > 0.0:
        z = volt / cur
        r_ac, x = float(z.real), float(z.imag)
        cur_res = abs(cur - i_pres) / abs(i_pres)
        blk_res = abs(bcur - i_pres) / abs(i_pres)
        if frequency_hz > 0.0:
            p_exp = float(0.5 * (volt * cur.conjugate()).real)
        else:
            p_exp = float((volt * cur.conjugate()).real)
        power_rel = abs(float(p_block_w) - p_exp) / max(abs(p_exp), 1e-30)
        ratio = r_ac / float(r_dc_ohm)
        ratio_ok = bool(ratio > AC_RATIO_MIN) if frequency_hz > 0.0 else bool(abs(ratio - 1.0) <= 1e-3)
        flags = {
            "finite_positive": bool(math.isfinite(r_ac) and math.isfinite(x) and r_ac > 0.0 and r_dc_ohm > 0.0),
            "current_residual_ok": bool(cur_res <= CURRENT_TOL),
            "block_current_residual_ok": bool(blk_res <= BLOCK_CURRENT_TOL),
            "power_identity_ok": bool(power_rel <= POWER_PER_FOIL_TOL),
            "r_ac_above_dc": ratio_ok,
            "losses_non_negative": bool(p_block_w >= 0.0 and p_exp >= 0.0),
        }
        return {
            "r_ac_ohm": r_ac,
            "x_ohm": x,
            "r_ac_over_r_dc": float(ratio),
            "current_residual_rel": float(cur_res),
            "block_current_residual_rel": float(blk_res),
            "power_identity_rel": float(power_rel),
            "expected_power_from_circuit_w": p_exp,
            "flags": flags,
        }
    flags = {
        "finite_positive": False,
        "current_residual_ok": False,
        "block_current_residual_ok": False,
        "power_identity_ok": False,
        "r_ac_above_dc": False,
        "losses_non_negative": False,
    }
    return {
        "r_ac_ohm": None,
        "x_ohm": None,
        "r_ac_over_r_dc": None,
        "current_residual_rel": None,
        "block_current_residual_rel": None,
        "power_identity_rel": None,
        "expected_power_from_circuit_w": None,
        "flags": flags,
    }


def build_run_record(entry: Mapping[str, Any], rec: Mapping[str, Any], spec: Any) -> dict[str, Any]:
    """Compact run record derived from one real V0.1.5-format solve result (pure).

    Rejects any mismatch between the planned mesh/air/box/frequency/depth and the
    solver readback markers instead of silently relabelling a run.
    """
    identity_checks = [
        ("mesh_copper_mm", float(rec["mesh_copper_mm"]), float(entry["mesh_copper_mm"]), 1e-9),
        ("mesh_air_mm", float(rec["mesh_air_mm"]), float(entry["mesh_air_mm"]), 1e-9),
        ("frequency_hz", float(rec["frequency_hz"]), float(entry["frequency_hz"]), 1e-6),
        ("depth_m", float(rec["depth_m"]), float(entry["depth_m"]), 1e-12),
        ("air_box_mm_x", float(rec["air_box_mm"][0]), float(entry["air_box_mm"][0]), 1e-9),
        ("air_box_mm_y", float(rec["air_box_mm"][1]), float(entry["air_box_mm"][1]), 1e-9),
    ]
    for name, got, want, tol in identity_checks:
        if abs(got - want) > tol:
            raise ValueError(f"run {entry['run_id']}: solver {name}={got!r} does not match plan {want!r}")

    freq = float(rec["frequency_hz"])
    i_set = float(spec.current_peak_a)
    depth_m = float(rec["depth_m"])
    r_dc = float(spec.rho_ohm_m) * depth_m / (float(spec.width_m) * float(spec.thickness_m))
    foils: dict[str, Any] = {}
    for cname, i_pres in ((spec.foil_1_circuit, +i_set), (spec.foil_2_circuit, -i_set)):
        c = rec["circuits"][cname]
        cur = complex(float(c["current"]["re"]), float(c["current"]["im"]))
        volts = complex(float(c["voltage"]["re"]), float(c["voltage"]["im"]))
        flux = complex(float(c["flux_linkage"]["re"]), float(c["flux_linkage"]["im"]))
        bcur = complex(
            float(c["losses"]["total_current_block_integral"]["re"]),
            float(c["losses"]["total_current_block_integral"]["im"]),
        )
        p_block = float(c["losses"]["resistive_loss_block_integral_w"])
        g = evaluate_foil_gating(
            current=cur,
            prescribed_current=i_pres,
            block_current=bcur,
            voltage=volts,
            p_block_w=p_block,
            r_dc_ohm=r_dc,
            frequency_hz=freq,
        )
        foils[cname] = {
            "prescribed_current_peak_a": float(i_pres),
            "current": {"re": float(cur.real), "im": float(cur.imag)},
            "voltage": {"re": float(volts.real), "im": float(volts.imag)},
            "flux_linkage": {"re": float(flux.real), "im": float(flux.imag)},
            "r_ac_ohm": g["r_ac_ohm"],
            "x_ohm": g["x_ohm"],
            "r_dc_ohm": float(r_dc),
            "r_ac_over_r_dc": g["r_ac_over_r_dc"],
            "p_block_w": p_block,
            "p_expected_w": g["expected_power_from_circuit_w"],
            "block_current": {"re": float(bcur.real), "im": float(bcur.imag)},
            "current_residual_rel": g["current_residual_rel"],
            "block_current_residual_rel": g["block_current_residual_rel"],
            "power_identity_rel": g["power_identity_rel"],
            "flags": g["flags"],
        }
    f1 = foils[spec.foil_1_circuit]
    f2 = foils[spec.foil_2_circuit]
    finite_impedances = all(isinstance(f["r_ac_ohm"], (int, float)) and isinstance(f["x_ohm"], (int, float)) for f in (f1, f2))
    if not finite_impedances:
        raise ValueError(f"run {entry['run_id']}: non-finite impedance from solver readback")
    r1, r2 = float(f1["r_ac_ohm"]), float(f2["r_ac_ohm"])
    x1, x2 = float(f1["x_ohm"]), float(f2["x_ohm"])
    r_mean = 0.5 * (r1 + r2)
    p_block_total = float(f1["p_block_w"] + f2["p_block_w"])
    p_exp_total = float(f1["p_expected_w"] + f2["p_expected_w"])
    power_total_rel = abs(p_block_total - p_exp_total) / max(abs(p_exp_total), 1e-30)
    symmetry = abs(r1 - r2) / max(0.5 * (abs(r1) + abs(r2)), 1e-30)
    loss_asym = abs(f1["p_block_w"] - f2["p_block_w"]) / max(0.5 * (abs(f1["p_block_w"]) + abs(f2["p_block_w"])), 1e-30)
    net_i = complex(f1["current"]["re"], f1["current"]["im"]) + complex(f2["current"]["re"], f2["current"]["im"])
    net_blk = complex(f1["block_current"]["re"], f1["block_current"]["im"]) + complex(
        f2["block_current"]["re"], f2["block_current"]["im"]
    )
    totals = {
        "r_dc_per_foil_ohm": float(r_dc),
        "r_dc_total_two_foils_ohm": float(2.0 * r_dc),
        "r_ac_mean_per_foil_ohm": float(r_mean),
        "r_ac_total_series_ohm": float(r1 + r2),
        "r_ac_over_r_dc_mean_per_foil": float(r_mean / r_dc),
        "r_ac_over_r_dc_total": float((r1 + r2) / (2.0 * r_dc)),
        "x_mean_per_foil_ohm": float(0.5 * (x1 + x2)),
        "p_block_total_w": p_block_total,
        "p_circuit_total_w": p_exp_total,
        "power_identity_total_rel": float(power_total_rel),
        "foil_resistance_asymmetry_rel": float(symmetry),
        "foil_loss_asymmetry_rel": float(loss_asym),
        "net_circuit_current_sum": {"re": float(net_i.real), "im": float(net_i.imag)},
        "net_block_current_sum": {"re": float(net_blk.real), "im": float(net_blk.imag)},
    }
    foil_flags = [
        {k: bool(v) for k, v in f["flags"].items()} for f in (f1, f2)
    ]
    checks = {
        "foil_1_flags": foil_flags[0],
        "foil_2_flags": foil_flags[1],
        "power_identity_total_ok": bool(power_total_rel <= POWER_TOTAL_TOL),
        "mirror_symmetry_ok": bool(symmetry <= SYMMETRY_TOL),
        "max_current_residual_rel": float(max(f1["current_residual_rel"], f2["current_residual_rel"])),
        "max_block_current_residual_rel": float(max(f1["block_current_residual_rel"], f2["block_current_residual_rel"])),
        "max_per_foil_power_identity_rel": float(max(f1["power_identity_rel"], f2["power_identity_rel"])),
        "power_identity_total_rel": float(power_total_rel),
        "resistance_asymmetry_rel": float(symmetry),
        "loss_asymmetry_rel": float(loss_asym),
        "passed": bool(
            all(foil_flags[0].values())
            and all(foil_flags[1].values())
            and power_total_rel <= POWER_TOTAL_TOL
            and symmetry <= SYMMETRY_TOL
        ),
        "thresholds": {
            "current_residual_rel": CURRENT_TOL,
            "block_current_residual_rel": BLOCK_CURRENT_TOL,
            "power_identity_total_rel": POWER_TOTAL_TOL,
            "power_identity_per_foil_rel": POWER_PER_FOIL_TOL,
            "mirror_symmetry_rel": SYMMETRY_TOL,
            "r_ac_over_r_dc_min": AC_RATIO_MIN,
        },
    }
    return {
        "run_id": str(entry["run_id"]),
        "group": str(entry["group"]),
        "role": str(entry["role"]),
        "required": bool(entry["required"]),
        "frequency_hz": freq,
        "frequency_khz": freq / 1e3,
        "mesh_copper_mm": float(entry["mesh_copper_mm"]),
        "mesh_air_mm": float(entry["mesh_air_mm"]),
        "air_box_mm": [float(entry["air_box_mm"][0]), float(entry["air_box_mm"][1])],
        "depth_m": depth_m,
        "rho_ohm_m": float(spec.rho_ohm_m),
        "solved": True,
        "mesh": {"nodes": int(rec["mesh"]["nodes"]), "elements": int(rec["mesh"]["elements"])},
        "foils": foils,
        "totals": totals,
        "checks": checks,
        "timings_s": {
            "setup": float(rec["timings_s"]["setup"]),
            "solve": float(rec["timings_s"]["solve"]),
            "total": float(rec["timings_s"]["total"]),
        },
        "raw_files": [],
        "error": None,
    }


def failed_run_record(entry: Mapping[str, Any], stage: str, message: str, exception_type: str | None = None) -> dict[str, Any]:
    """Recorded failed run: real stage/error preserved, numeric fields stay null (never fabricated)."""
    return {
        "run_id": str(entry["run_id"]),
        "group": str(entry["group"]),
        "role": str(entry["role"]),
        "required": bool(entry["required"]),
        "frequency_hz": float(entry["frequency_hz"]),
        "frequency_khz": float(entry["frequency_khz"]),
        "mesh_copper_mm": float(entry["mesh_copper_mm"]),
        "mesh_air_mm": float(entry["mesh_air_mm"]),
        "air_box_mm": [float(entry["air_box_mm"][0]), float(entry["air_box_mm"][1])],
        "depth_m": float(entry["depth_m"]),
        "rho_ohm_m": float(two_foil.TwoFoilSpec().rho_ohm_m),
        "solved": False,
        "mesh": None,
        "foils": None,
        "totals": None,
        "checks": None,
        "timings_s": None,
        "raw_files": [],
        "error": {
            "stage": str(stage),
            "exception_type": None if exception_type is None else str(exception_type),
            "message": str(message),
        },
    }


def is_valid_run(run: Mapping[str, Any] | None) -> bool:
    """Solved run whose per-run gating checks passed and whose mesh / R_ac fields are usable."""
    if not isinstance(run, Mapping) or run.get("solved") is not True:
        return False
    checks = run.get("checks") or {}
    if not isinstance(checks, Mapping) or checks.get("passed") is not True:
        return False
    mesh = run.get("mesh") or {}
    if not isinstance(mesh, Mapping):
        return False
    nodes, elems = mesh.get("nodes"), mesh.get("elements")
    if not (isinstance(nodes, int) and isinstance(elems, int) and nodes > 0 and elems > 0):
        return False
    totals = run.get("totals") or {}
    r_ac = totals.get("r_ac_mean_per_foil_ohm") if isinstance(totals, Mapping) else None
    mesh_mm = run.get("mesh_copper_mm")
    if not (isinstance(r_ac, (int, float)) and math.isfinite(r_ac) and r_ac > 0):
        return False
    if not (isinstance(mesh_mm, (int, float)) and math.isfinite(mesh_mm) and mesh_mm > 0):
        return False
    return True


def _run_r_ac_mean(run: Mapping[str, Any]) -> float:
    return float(run["totals"]["r_ac_mean_per_foil_ohm"])


# ---------------------------------------------------------------------------
# Pure analysis: copper convergence series, air-mesh and air-box sensitivities
# ---------------------------------------------------------------------------


def analyze_copper_series(
    runs: Sequence[Mapping[str, Any]],
    *,
    frequency_hz: float,
    group: str,
    planned_levels_mm: Sequence[float],
    air_mesh_mm: float = 0.50,
    box_mm: Sequence[float] = (30.0, 20.0),
    threshold_rel: float = CONVERGENCE_TOL_REL,
    min_levels: int = MIN_LEVELS,
) -> dict[str, Any]:
    """Pure multi-level copper-mesh convergence analysis for one frequency series."""
    if not (isinstance(threshold_rel, (int, float)) and math.isfinite(threshold_rel) and threshold_rel > 0):
        raise ValueError(f"threshold_rel must be positive and finite, got {threshold_rel!r}")
    if not (isinstance(min_levels, int) and min_levels >= 2):
        raise ValueError(f"min_levels must be an integer >= 2, got {min_levels!r}")
    planned = sorted([float(v) for v in planned_levels_mm], reverse=True)
    series = [
        r
        for r in runs
        if isinstance(r, Mapping)
        and r.get("group") == group
        and abs(float(r.get("frequency_hz", -1.0)) - float(frequency_hz)) <= 1.0
        and abs(float(r.get("mesh_air_mm", -1.0)) - float(air_mesh_mm)) <= 1e-9
        and abs(float(r["air_box_mm"][0]) - float(box_mm[0])) <= 1e-9
        and abs(float(r["air_box_mm"][1]) - float(box_mm[1])) <= 1e-9
    ]
    valid = sorted([r for r in series if is_valid_run(r)], key=lambda r: -float(r["mesh_copper_mm"]))
    meshes = [float(r["mesh_copper_mm"]) for r in valid]
    if len(set(meshes)) != len(meshes):
        raise ValueError(f"duplicate copper mesh sizes among valid levels: {meshes!r}")

    relative_changes: list[dict[str, Any]] = []
    for coarse, fine in zip(valid, valid[1:]):
        rc, rf = _run_r_ac_mean(coarse), _run_r_ac_mean(fine)
        nc, nf = int(coarse["mesh"]["nodes"]), int(fine["mesh"]["nodes"])
        ec, ef = int(coarse["mesh"]["elements"]), int(fine["mesh"]["elements"])
        relative_changes.append(
            {
                "from_mesh_mm": float(coarse["mesh_copper_mm"]),
                "to_mesh_mm": float(fine["mesh_copper_mm"]),
                "from_nodes": nc,
                "to_nodes": nf,
                "from_elements": ec,
                "to_elements": ef,
                "nodes_ratio": nf / nc,
                "elements_ratio": ef / ec,
                "from_r_ac_mean_ohm": rc,
                "to_r_ac_mean_ohm": rf,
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
    mesh_refinement_effective = bool(len(valid) >= min_levels and pairs_checked >= min_levels - 1 and all_pairs_grown)

    finest_two: dict[str, Any] | None = None
    if len(valid) >= 2:
        coarse, fine = valid[-2], valid[-1]
        rc, rf = _run_r_ac_mean(coarse), _run_r_ac_mean(fine)
        abs_rel = abs(rf - rc) / abs(rf)
        finest_two = {
            "from_mesh_mm": float(coarse["mesh_copper_mm"]),
            "to_mesh_mm": float(fine["mesh_copper_mm"]),
            "from_nodes": int(coarse["mesh"]["nodes"]),
            "to_nodes": int(fine["mesh"]["nodes"]),
            "from_elements": int(coarse["mesh"]["elements"]),
            "to_elements": int(fine["mesh"]["elements"]),
            "from_r_ac_mean_ohm": rc,
            "to_r_ac_mean_ohm": rf,
            "from_r_ac_over_r_dc": float(coarse["totals"]["r_ac_over_r_dc_mean_per_foil"]),
            "to_r_ac_over_r_dc": float(fine["totals"]["r_ac_over_r_dc_mean_per_foil"]),
            "abs_rel_change": float(abs_rel),
            "signed_rel_change": float((rf - rc) / abs(rf)),
            "threshold_rel": float(threshold_rel),
            "meets_threshold": bool(abs_rel <= float(threshold_rel)),
        }

    planned_match = len(meshes) == len(planned) and all(abs(a - b) <= 1e-9 for a, b in zip(meshes, planned))
    all_recorded_levels_valid = bool(series) and len(valid) == len(series)
    all_planned_levels_valid = bool(planned_match and all_recorded_levels_valid and len(valid) == len(planned))
    converged = bool(
        all_planned_levels_valid
        and mesh_refinement_effective
        and finest_two is not None
        and finest_two["meets_threshold"]
    )
    levels_summary = [
        {
            "run_id": str(r["run_id"]),
            "mesh_copper_mm": float(r["mesh_copper_mm"]),
            "mesh_air_mm": float(r["mesh_air_mm"]),
            "nodes": None if r.get("mesh") is None else int(r["mesh"]["nodes"]),
            "elements": None if r.get("mesh") is None else int(r["mesh"]["elements"]),
            "r_ac_mean_ohm": None if r.get("totals") is None else float(r["totals"]["r_ac_mean_per_foil_ohm"]),
            "r_ac_over_r_dc": None if r.get("totals") is None else float(r["totals"]["r_ac_over_r_dc_mean_per_foil"]),
            "x_mean_ohm": None if r.get("totals") is None else float(r["totals"]["x_mean_per_foil_ohm"]),
            "p_block_total_w": None if r.get("totals") is None else float(r["totals"]["p_block_total_w"]),
            "valid": bool(is_valid_run(r)),
            "error": None if r.get("error") is None else dict(r["error"]),
        }
        for r in sorted(series, key=lambda r: -float(r["mesh_copper_mm"]))
    ]
    return {
        "group": group,
        "frequency_hz": float(frequency_hz),
        "frequency_khz": float(frequency_hz) / 1e3,
        "planned_levels_mm": planned,
        "levels_planned": len(planned),
        "levels_recorded": len(series),
        "levels_solved": sum(1 for r in series if r.get("solved") is True),
        "levels_valid": len(valid),
        "all_recorded_levels_valid": all_recorded_levels_valid,
        "all_planned_levels_valid": all_planned_levels_valid,
        "mesh_copper_levels_valid_mm": meshes,
        "levels": levels_summary,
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
            "change_definition": "abs(R_ac_mean(fine) - R_ac_mean(coarse)) / R_ac_mean(fine) for adjacent coarse->fine copper mesh levels at fixed frequency / air mesh / air box / depth",
            "mesh_refinement_effective_rule": ">=min_levels valid levels AND nodes and elements strictly increase for every adjacent coarse->fine pair",
            "converged_rule": CONVERGENCE_RULE,
        },
    }


def _find_run(
    runs: Sequence[Mapping[str, Any]],
    *,
    group: str,
    mesh_copper_mm: float | None = None,
    mesh_air_mm: float | None = None,
    box_mm: Sequence[float] | None = None,
    frequency_hz: float | None = None,
) -> Mapping[str, Any] | None:
    hits = []
    for r in runs:
        if not isinstance(r, Mapping) or r.get("group") != group:
            continue
        if mesh_copper_mm is not None and abs(float(r["mesh_copper_mm"]) - float(mesh_copper_mm)) > 1e-9:
            continue
        if mesh_air_mm is not None and abs(float(r["mesh_air_mm"]) - float(mesh_air_mm)) > 1e-9:
            continue
        if box_mm is not None and (
            abs(float(r["air_box_mm"][0]) - float(box_mm[0])) > 1e-9
            or abs(float(r["air_box_mm"][1]) - float(box_mm[1])) > 1e-9
        ):
            continue
        if frequency_hz is not None and abs(float(r["frequency_hz"]) - float(frequency_hz)) > 1.0:
            continue
        hits.append(r)
    return hits[0] if hits else None


def analyze_air_mesh_sensitivity(
    runs: Sequence[Mapping[str, Any]],
    cfg: TwoFoilConvergenceConfig,
) -> dict[str, Any]:
    """Pure 400 kHz air-mesh check (0.50 vs 0.25 mm) on the finest copper mesh at the baseline box."""
    base_box = cfg.baseline_box_full_mm()
    cu = cfg.resolved_air_mesh_check_copper_mm
    baseline = _find_run(
        runs,
        group=PLAN_400K_GROUP,
        mesh_copper_mm=cu,
        mesh_air_mm=cfg.air_mesh_baseline_mm,
        box_mm=base_box,
        frequency_hz=cfg.frequency_400khz_hz,
    )
    check = _find_run(
        runs,
        group=AIR_CHECK_GROUP,
        mesh_copper_mm=cu,
        mesh_air_mm=cfg.air_mesh_fine_mm,
        box_mm=base_box,
        frequency_hz=cfg.frequency_400khz_hz,
    )
    out: dict[str, Any] = {
        "constructed": True,
        "frequency_hz": float(cfg.frequency_400khz_hz),
        "mesh_copper_mm": float(cu),
        "baseline_air_mesh_mm": float(cfg.air_mesh_baseline_mm),
        "fine_air_mesh_mm": float(cfg.air_mesh_fine_mm),
        "threshold_rel": float(cfg.air_mesh_tol_rel),
        "baseline_run_id": None if baseline is None else str(baseline["run_id"]),
        "check_run_id": None if check is None else str(check["run_id"]),
    }
    if not (is_valid_run(baseline) and is_valid_run(check)):
        out.update(
            {
                "available": False,
                "passed": False,
                "reason": "baseline and/or fine-air-mesh run missing or failed per-run gating",
            }
        )
        return out
    rb, rc = _run_r_ac_mean(baseline), _run_r_ac_mean(check)
    rel = (rc - rb) / rb
    out.update(
        {
            "available": True,
            "baseline_r_ac_mean_ohm": float(rb),
            "check_r_ac_mean_ohm": float(rc),
            "rel_change": float(rel),
            "abs_rel_change": float(abs(rel)),
            "baseline_r_ac_over_r_dc": float(baseline["totals"]["r_ac_over_r_dc_mean_per_foil"]),
            "check_r_ac_over_r_dc": float(check["totals"]["r_ac_over_r_dc_mean_per_foil"]),
            "baseline_nodes": int(baseline["mesh"]["nodes"]),
            "check_nodes": int(check["mesh"]["nodes"]),
            "baseline_elements": int(baseline["mesh"]["elements"]),
            "check_elements": int(check["mesh"]["elements"]),
            "nodes_grown": bool(int(check["mesh"]["nodes"]) > int(baseline["mesh"]["nodes"])),
            "elements_grown": bool(int(check["mesh"]["elements"]) > int(baseline["mesh"]["elements"])),
            "meets_threshold": bool(abs(rel) <= float(cfg.air_mesh_tol_rel)),
            "passed": bool(abs(rel) <= float(cfg.air_mesh_tol_rel)),
        }
    )
    return out


def analyze_wide_box_sensitivity(
    runs: Sequence[Mapping[str, Any]],
    cfg: TwoFoilConvergenceConfig,
) -> dict[str, Any]:
    """Pure wider-box check (60 x 40 mm vs 30 x 20 mm) on the finest 400 kHz copper mesh."""
    base_box = cfg.baseline_box_full_mm()
    cu = float(min(cfg.copper_levels_400khz_mm))
    baseline = _find_run(
        runs,
        group=PLAN_400K_GROUP,
        mesh_copper_mm=cu,
        mesh_air_mm=cfg.air_mesh_baseline_mm,
        box_mm=base_box,
        frequency_hz=cfg.frequency_400khz_hz,
    )
    wide = _find_run(
        runs,
        group=WIDE_BOX_GROUP,
        mesh_copper_mm=cu,
        mesh_air_mm=cfg.air_mesh_baseline_mm,
        box_mm=cfg.wide_box_full_mm,
        frequency_hz=cfg.frequency_400khz_hz,
    )
    out: dict[str, Any] = {
        "planned": bool(cfg.run_wide_box_check),
        "frequency_hz": float(cfg.frequency_400khz_hz),
        "mesh_copper_mm": float(cu),
        "mesh_air_mm": float(cfg.air_mesh_baseline_mm),
        "baseline_box_mm": [float(base_box[0]), float(base_box[1])],
        "wide_box_mm": [float(cfg.wide_box_full_mm[0]), float(cfg.wide_box_full_mm[1])],
        "threshold_rel": float(cfg.box_tol_rel),
        "baseline_run_id": None if baseline is None else str(baseline["run_id"]),
        "wide_run_id": None if wide is None else str(wide["run_id"]),
    }
    if not cfg.run_wide_box_check:
        out.update({"available": False, "executed": False, "skipped": True, "passed": None, "reason": "optional wide-box check disabled by config"})
        return out
    if not (is_valid_run(baseline) and is_valid_run(wide)):
        out.update(
            {
                "available": False,
                "executed": wide is not None,
                "skipped": wide is None,
                "passed": False,
                "reason": "wide-box run not executed or baseline/wide run missing or failed per-run gating",
            }
        )
        return out
    rb, rw = _run_r_ac_mean(baseline), _run_r_ac_mean(wide)
    rel = (rw - rb) / rb
    out.update(
        {
            "available": True,
            "executed": True,
            "skipped": False,
            "baseline_r_ac_mean_ohm": float(rb),
            "wide_r_ac_mean_ohm": float(rw),
            "rel_change": float(rel),
            "abs_rel_change": float(abs(rel)),
            "baseline_nodes": int(baseline["mesh"]["nodes"]),
            "wide_nodes": int(wide["mesh"]["nodes"]),
            "baseline_elements": int(baseline["mesh"]["elements"]),
            "wide_elements": int(wide["mesh"]["elements"]),
            "meets_threshold": bool(abs(rel) <= float(cfg.box_tol_rel)),
            "passed": bool(abs(rel) <= float(cfg.box_tol_rel)),
        }
    )
    return out


# ---------------------------------------------------------------------------
# Pure analysis: V0.1.5 reproducibility, Maxwell read-only comparison, 1-D refs
# ---------------------------------------------------------------------------


def _v015_case_key(case: Mapping[str, Any]) -> tuple[int, float, float, float, float, float]:
    """Overlap key: frequency, copper mesh, air mesh, air box (x, y) AND depth (excludes the 1.0 m depth check)."""
    return (
        int(round(float(case["frequency_hz"]))),
        round(float(case["mesh_copper_mm"]), 6),
        round(float(case["mesh_air_mm"]), 6),
        round(float(case["air_box_mm"][0]), 3),
        round(float(case["air_box_mm"][1]), 3),
        round(float(case["depth_m"]), 6),
    )


def _run_key(run: Mapping[str, Any]) -> tuple[int, float, float, float, float, float]:
    return (
        int(round(float(run["frequency_hz"]))),
        round(float(run["mesh_copper_mm"]), 6),
        round(float(run["mesh_air_mm"]), 6),
        round(float(run["air_box_mm"][0]), 3),
        round(float(run["air_box_mm"][1]), 3),
        round(float(run["depth_m"]), 6),
    )


def analyze_reproducibility(
    runs: Sequence[Mapping[str, Any]],
    v015_doc: Mapping[str, Any] | None,
    *,
    tol_rel: float = REPRO_TOL_REL,
    baseline_air_mm: float = 0.50,
    baseline_box_mm: Sequence[float] = (30.0, 20.0),
) -> dict[str, Any]:
    """Read-only overlap check of baseline-box copper levels against two_foil_proximity_v015.json."""
    out: dict[str, Any] = {
        "available": False,
        "tolerance_rel": float(tol_rel),
        "pairs": [],
        "max_abs_rel_diff_r_ac_foil": None,
        "max_abs_rel_diff_r_ac_mean": None,
        "max_abs_rel_diff_x_mean": None,
        "all_mesh_counts_match": False,
        "passed": False,
        "match_key": "frequency_hz + mesh_copper_mm + mesh_air_mm + air_box_mm + depth_m (so the V0.1.5 1.0 m depth case with the same mesh/box is excluded)",
        "note": (
            "Same geometry/circuit/solver path as V0.1.5 (simulate_two_foil_case reused); only overlapping "
            "(frequency, copper mesh, air 0.5 mm, 30 x 20 mm box, depth 0.02 m) levels are compared. V0.1.5 artifact is read-only."
        ),
    }
    if not isinstance(v015_doc, Mapping) or not v015_doc.get("cases"):
        out["reason"] = "V0.1.5 two-foil artifact unavailable"
        return out
    v015_by_key = {}
    for c in v015_doc.get("cases", []):
        try:
            v015_by_key[_v015_case_key(c)] = c
        except (KeyError, TypeError, ValueError):
            continue
    pairs: list[dict[str, Any]] = []
    for r in runs:
        if not isinstance(r, Mapping) or r.get("role") != "copper_level" or not is_valid_run(r):
            continue
        if abs(float(r["mesh_air_mm"]) - float(baseline_air_mm)) > 1e-9:
            continue
        if (
            abs(float(r["air_box_mm"][0]) - float(baseline_box_mm[0])) > 1e-9
            or abs(float(r["air_box_mm"][1]) - float(baseline_box_mm[1])) > 1e-9
        ):
            continue
        v = v015_by_key.get(_run_key(r))
        if v is None:
            continue
        foil_rel: dict[str, float] = {}
        x_rel: dict[str, float] = {}
        for cname in ("foil_1", "foil_2"):
            r_new = float(r["foils"][cname]["r_ac_ohm"])
            r_old = float(v["circuits"][cname]["impedance"]["re_ohm"])
            x_new = float(r["foils"][cname]["x_ohm"])
            x_old = float(v["circuits"][cname]["impedance"]["im_ohm"])
            foil_rel[cname] = (r_new - r_old) / r_old
            x_rel[cname] = (x_new - x_old) / x_old if abs(x_old) > 0 else 0.0
        r_mean_new = _run_r_ac_mean(r)
        r_mean_old = 0.5 * (
            float(v["circuits"]["foil_1"]["impedance"]["re_ohm"]) + float(v["circuits"]["foil_2"]["impedance"]["re_ohm"])
        )
        mean_rel = (r_mean_new - r_mean_old) / r_mean_old
        x_mean_new = float(r["totals"]["x_mean_per_foil_ohm"])
        x_mean_old = 0.5 * (
            float(v["circuits"]["foil_1"]["impedance"]["im_ohm"]) + float(v["circuits"]["foil_2"]["impedance"]["im_ohm"])
        )
        x_mean_rel = (x_mean_new - x_mean_old) / x_mean_old if abs(x_mean_old) > 0 else 0.0
        nodes_new, elems_new = int(r["mesh"]["nodes"]), int(r["mesh"]["elements"])
        nodes_old, elems_old = int(v["mesh"]["nodes"]), int(v["mesh"]["elements"])
        pairs.append(
            {
                "v015_case_id": str(v["case_id"]),
                "v016_run_id": str(r["run_id"]),
                "frequency_hz": float(r["frequency_hz"]),
                "mesh_copper_mm": float(r["mesh_copper_mm"]),
                "mesh_air_mm": float(r["mesh_air_mm"]),
                "air_box_mm": [float(r["air_box_mm"][0]), float(r["air_box_mm"][1])],
                "r_ac_mean_v016_ohm": float(r_mean_new),
                "r_ac_mean_v015_ohm": float(r_mean_old),
                "rel_diff_r_ac_mean": float(mean_rel),
                "rel_diff_x_mean": float(x_mean_rel),
                "foil_r_ac_rel_diff": {k: float(val) for k, val in foil_rel.items()},
                "foil_x_rel_diff": {k: float(val) for k, val in x_rel.items()},
                "nodes_v016": nodes_new,
                "nodes_v015": nodes_old,
                "elements_v016": elems_new,
                "elements_v015": elems_old,
                "mesh_counts_match": bool(nodes_new == nodes_old and elems_new == elems_old),
            }
        )
    out["pairs"] = pairs
    if not pairs:
        out["reason"] = "no overlapping copper levels with V0.1.5 baseline"
        return out
    max_foil = max(abs(v) for p in pairs for v in p["foil_r_ac_rel_diff"].values())
    max_mean = max(abs(p["rel_diff_r_ac_mean"]) for p in pairs)
    max_x = max(abs(p["rel_diff_x_mean"]) for p in pairs)
    all_match = all(p["mesh_counts_match"] for p in pairs)
    out.update(
        {
            "available": True,
            "max_abs_rel_diff_r_ac_foil": float(max_foil),
            "max_abs_rel_diff_r_ac_mean": float(max_mean),
            "max_abs_rel_diff_x_mean": float(max_x),
            "all_mesh_counts_match": bool(all_match),
            "passed": bool(all_match and max_mean <= float(tol_rel) and max_foil <= float(tol_rel)),
        }
    )
    return out


def extract_v015_reference(v015_doc: Mapping[str, Any] | None) -> dict[str, Any]:
    """Read-only quote of V0.1.5's own two-level mesh-noise and wide-box numbers (not re-solved here)."""
    out: dict[str, Any] = {"available": False}
    if not isinstance(v015_doc, Mapping):
        return out
    try:
        cases = {c["case_id"]: c for c in v015_doc.get("cases", [])}

        def mean_r(cid: str) -> float:
            c = cases[cid]
            return 0.5 * (
                float(c["circuits"]["foil_1"]["impedance"]["re_ohm"])
                + float(c["circuits"]["foil_2"]["impedance"]["re_ohm"])
            )

        def ratio(cid: str) -> float:
            c = cases[cid]
            f1, f2 = c["circuits"]["foil_1"], c["circuits"]["foil_2"]
            if "r_ac_over_r_dc" in f1 and "r_ac_over_r_dc" in f2:
                return 0.5 * (float(f1["r_ac_over_r_dc"]) + float(f2["r_ac_over_r_dc"]))
            # fallback for records without per-foil ratio: mean R_ac / analytic R_dc(rho=1.724e-8, 5x0.5 mm)
            r_dc = 1.724e-8 * float(c.get("depth_m", 0.02)) / (5.0e-3 * 0.5e-3)
            return mean_r(cid) / r_dc

        out = {
            "available": True,
            "record_id": v015_doc.get("record_id"),
            "v015_status": v015_doc.get("status"),
            "note": "quoted read-only from two_foil_proximity_v015.json for context; not re-solved in V0.1.6",
        }
        fine, coarse = cases.get("ac_400khz_fine"), cases.get("ac_400khz_coarse")
        if fine and coarse:
            rf, rc = mean_r("ac_400khz_fine"), mean_r("ac_400khz_coarse")
            out["mesh_noise_400khz_0p025_vs_0p015"] = {
                "coarse_mesh_copper_mm": float(coarse["mesh_copper_mm"]),
                "fine_mesh_copper_mm": float(fine["mesh_copper_mm"]),
                "coarse_r_ac_mean_ohm": rc,
                "fine_r_ac_mean_ohm": rf,
                "abs_rel_change": abs(rc - rf) / rf,
                "coarse_r_ac_over_r_dc": ratio("ac_400khz_coarse"),
                "fine_r_ac_over_r_dc": ratio("ac_400khz_fine"),
            }
        wide = cases.get("ac_400khz_widebox_fine")
        if fine and wide:
            rf, rw = mean_r("ac_400khz_fine"), mean_r("ac_400khz_widebox_fine")
            out["wide_box_400khz_0p015"] = {
                "mesh_copper_mm": float(fine["mesh_copper_mm"]),
                "baseline_box_mm": [float(v) for v in fine["air_box_mm"]],
                "wide_box_mm": [float(v) for v in wide["air_box_mm"]],
                "baseline_r_ac_mean_ohm": rf,
                "wide_r_ac_mean_ohm": rw,
                "rel_change": (rw - rf) / rf,
            }
        lo = cases.get("ac_100khz_fine")
        if lo:
            out["fine_100khz"] = {
                "mesh_copper_mm": float(lo["mesh_copper_mm"]),
                "r_ac_mean_ohm": mean_r("ac_100khz_fine"),
                "r_ac_over_r_dc": ratio("ac_100khz_fine"),
            }
    except (KeyError, TypeError, ValueError, ZeroDivisionError) as exc:
        out = {"available": False, "error": f"{type(exc).__name__}: {exc}"}
    return out


def compare_femm_finest_to_maxwell(
    runs: Sequence[Mapping[str, Any]],
    maxwell_extract: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Read-only comparison of the finest valid FEMM copper level vs Maxwell 3-D per-foil numbers."""
    convention = (
        "per-foil R_ac and R_ac/R_dc; two mirror-symmetric foils with equal |I| = 1 A peak and opposite direction; "
        "Maxwell total SolidLoss split equally between the two foils; FEMM rho = 1.724e-8 ohm*m (58.0046 MS/m) vs "
        "Maxwell sigma = 58 MS/m; analytic R_dc per foil 0.13792 mOhm (FEMM) vs 0.137931 mOhm (Maxwell)"
    )
    out: dict[str, Any] = {
        "available": False,
        "source_note": (
            "read-only comparison: artifacts/maxwell_v012/maxwell_3d_two_foils.json is not modified and its own "
            "recorded status / validator grade is not re-evaluated here"
        ),
        "convention": convention,
        "tolerance_rel": MAXWELL_AGREE_TOL,
        "rows": [],
    }
    if not isinstance(maxwell_extract, Mapping) or not maxwell_extract.get("by_frequency"):
        out["reason"] = "Maxwell 3-D two-foil extract unavailable"
        return out
    by_freq = {float(k): v for k, v in maxwell_extract["by_frequency"].items()}
    rows: list[dict[str, Any]] = []
    for group, freq_hz in ((PLAN_400K_GROUP, 400.0e3), (PLAN_100K_GROUP, 100.0e3)):
        valid = sorted(
            [r for r in runs if isinstance(r, Mapping) and r.get("group") == group and is_valid_run(r)],
            key=lambda r: float(r["mesh_copper_mm"]),
        )
        if not valid:
            continue
        finest = valid[0]  # smallest copper mesh size = finest level
        mw = by_freq.get(freq_hz)
        if mw is None:
            continue
        ratio_f = float(finest["totals"]["r_ac_over_r_dc_mean_per_foil"])
        r_f = _run_r_ac_mean(finest)
        ratio_m = float(mw["r_ac_over_r_dc_per_foil"])
        r_m = float(mw["r_ac_per_foil_ohm"])
        rel_ratio = (ratio_f - ratio_m) / ratio_m
        rel_r = (r_f - r_m) / r_m
        rows.append(
            {
                "frequency_hz": float(freq_hz),
                "femm_v016_run_id": str(finest["run_id"]),
                "femm_mesh_copper_mm": float(finest["mesh_copper_mm"]),
                "femm_r_ac_mean_ohm": float(r_f),
                "femm_r_ac_over_r_dc": float(ratio_f),
                "maxwell_r_ac_per_foil_ohm": float(r_m),
                "maxwell_r_dc_per_foil_ohm": float(mw["r_dc_per_foil_ohm"]),
                "maxwell_r_ac_over_r_dc": float(ratio_m),
                "rel_diff_r_ac_over_r_dc": float(rel_ratio),
                "rel_diff_r_ac_ohm": float(rel_r),
                "within_10pct": bool(abs(rel_ratio) <= MAXWELL_AGREE_TOL),
                "tolerance_rel": MAXWELL_AGREE_TOL,
                "maxwell_source_benchmark_id": maxwell_extract.get("benchmark_id"),
                "maxwell_source_status": maxwell_extract.get("status"),
            }
        )
    out["rows"] = rows
    out["available"] = bool(rows)
    out["max_abs_rel_diff_r_ac_over_r_dc"] = max((abs(r["rel_diff_r_ac_over_r_dc"]) for r in rows), default=None)
    out["all_within_10pct"] = bool(rows and all(r["within_10pct"] for r in rows))
    return out


def one_d_reference_block(
    *,
    convergence_400: Mapping[str, Any],
    convergence_100: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Informational 1-D (Dowell m=1 / two-sided slab) references for the finest valid FEMM level."""
    base = two_foil.TwoFoilSpec()
    out: dict[str, Any] = {}
    for key, an in (("400_khz", convergence_400), ("100_khz", convergence_100)):
        if not an:
            continue
        ft = an.get("finest_two")
        if not ft:
            continue
        freq_hz = float(an["frequency_hz"])
        ref = two_foil.two_foil_1d_references(base, freq_hz)
        fr = float(ft["to_r_ac_over_r_dc"])
        out[key] = {
            "frequency_hz": freq_hz,
            "finest_mesh_copper_mm": float(ft["to_mesh_mm"]),
            "f_r_femm_2d": fr,
            "skin_depth_m": float(ref["skin_depth_m"]),
            "penetration_ratio_delta": float(ref["penetration_ratio_delta"]),
            "f_r_symmetric_slab": float(ref["f_r_symmetric_slab"]),
            "f_r_symmetric_slab_layer_solver": float(ref["f_r_symmetric_slab_layer_solver"]),
            "f_r_dowell_m1": float(ref["f_r_dowell_m1"]),
            "r_ac_dowell_m1_ohm": float(ref["r_ac_dowell_m1_ohm"]),
            "r_ac_symmetric_slab_ohm": float(ref["r_ac_symmetric_slab_ohm"]),
            "l1_layer_solver_vs_closed_form_rel": float(ref["l1_layer_solver_vs_closed_form_rel"]),
            "rel_diff_femm_vs_dowell_m1": float((fr - ref["f_r_dowell_m1"]) / ref["f_r_dowell_m1"]),
            "rel_diff_femm_vs_symmetric_slab": float((fr - ref["f_r_symmetric_slab"]) / ref["f_r_symmetric_slab"]),
            "femm_between_1d_brackets": bool(
                min(ref["f_r_symmetric_slab"], ref["f_r_dowell_m1"]) < fr < max(ref["f_r_symmetric_slab"], ref["f_r_dowell_m1"])
            ),
            "matching_reference_for_opposite_current_pair": "single_sided_dowell_m1",
            "note": "1-D factors assume infinite-width foils; 5 mm foils carry finite-width edge crowding, so deviation is expected and informational only.",
        }
    return out


# ---------------------------------------------------------------------------
# Validation checks, status classification, limitations (pure)
# ---------------------------------------------------------------------------


def build_validation_checks(
    *,
    cfg: TwoFoilConvergenceConfig,
    plan: Sequence[Mapping[str, Any]],
    runs: Sequence[Mapping[str, Any]],
    skipped_runs: Sequence[Mapping[str, Any]],
    copper_series: Mapping[str, Mapping[str, Any]],
    air_mesh: Mapping[str, Any],
    wide_box: Mapping[str, Any],
    reproducibility: Mapping[str, Any],
    cleanup_complete: bool,
    env_available: bool,
) -> list[dict[str, Any]]:
    """Flat validation check list derived only from recorded runs / analyses (pure)."""
    checks: list[dict[str, Any]] = []

    def add(name: str, passed: bool, value: Any, limit: Any, note: str, gating: bool = True) -> None:
        checks.append(
            {
                "name": name,
                "gating": bool(gating),
                "passed": bool(passed),
                "value": value,
                "limit": limit,
                "note": note,
            }
        )

    add(
        "femm_environment_available",
        bool(env_available),
        None,
        None,
        "pyfemm/FEMM environment probe reported available before any solve",
    )
    by_id = {str(r["run_id"]): r for r in runs}
    skipped_ids = {str(s["run_id"]): s for s in skipped_runs}
    for entry in plan:
        rid = str(entry["run_id"])
        required = bool(entry["required"])
        r = by_id.get(rid)
        if r is None:
            sk = skipped_ids.get(rid)
            reason = "unknown" if sk is None else str(sk.get("reason"))
            add(
                f"run_{rid}_executed",
                False,
                "skipped",
                None,
                f"not executed (reason={reason}); required={required}",
                gating=required,
            )
            continue
        ok = bool(r.get("solved") is True and (r.get("checks") or {}).get("passed") is True)
        if ok:
            note = "solved and all per-run gating checks passed (KCL, block KCL, power identity, symmetry, R_ac/R_dc)"
            val = None
        else:
            err = r.get("error") or {}
            note = f"solver/gating failure: stage={err.get('stage')} type={err.get('exception_type')} message={err.get('message')}"
            val = None
            if r.get("checks"):
                val = float(r["checks"].get("power_identity_total_rel"))
        add(f"run_{rid}_solved_and_passed", ok, val, None, note, gating=True)

    for key, gating in (("400_khz", True), ("100_khz", False)):
        an = copper_series.get(key)
        if an is None:
            if key == "400_khz":
                add("copper_400khz_series_present", False, None, None, "primary 400 kHz copper series missing", gating=True)
            continue
        tag = key.replace("_khz", "khz")
        optional_block_complete = bool(an.get("all_planned_levels_valid"))
        if key == "400_khz":
            block_gating = True
            incomplete_gating = True
        else:
            # optional series: if every planned level was skipped, this is informational; if executed, it gates
            block_gating = bool(an.get("levels_recorded", 0) > 0)
            incomplete_gating = bool(an.get("levels_recorded", 0) > 0)
        add(
            f"copper_{tag}_levels_valid",
            bool(an.get("all_planned_levels_valid")),
            f"{an.get('levels_valid')}/{an.get('levels_planned')} valid, {an.get('levels_recorded')} recorded",
            f">= {cfg.min_levels} valid and all planned",
            "all planned copper levels recorded, solved and passed per-run gating checks",
            gating=block_gating or incomplete_gating,
        )
        add(
            f"copper_{tag}_mesh_refinement_effective",
            bool(an.get("mesh_refinement_effective")),
            f"{an.get('mesh_growth', {}).get('pairs_grown')}/{an.get('mesh_growth', {}).get('pairs_checked')} pairs grown",
            f">= {cfg.min_levels} valid levels, nodes & elements strictly increase",
            "mesh refinement effectiveness: node and element counts strictly increase for every adjacent coarse->fine level",
            gating=block_gating,
        )
        ft = an.get("finest_two")
        add(
            f"copper_{tag}_finest_two_within_threshold",
            bool(ft is not None and ft.get("meets_threshold") is True and optional_block_complete),
            None if ft is None else float(ft["abs_rel_change"]),
            float(cfg.convergence_tol_rel),
            "|R_ac_mean(finest) - R_ac_mean(second_finest)| / R_ac_mean(finest) <= pre-registered threshold"
            + ("" if optional_block_complete else " (series incomplete)"),
            gating=block_gating,
        )
    add(
        "air_mesh_sensitivity_within_threshold",
        bool(air_mesh.get("passed") is True),
        air_mesh.get("abs_rel_change"),
        float(cfg.air_mesh_tol_rel),
        f"|R_ac(air {cfg.air_mesh_fine_mm:g} mm) - R_ac(air {cfg.air_mesh_baseline_mm:g} mm)| / R_ac(air {cfg.air_mesh_baseline_mm:g} mm) "
        f"at {cfg.resolved_air_mesh_check_copper_mm:g} mm copper, 400 kHz, 30 x 20 mm box",
        gating=True,
    )
    if cfg.run_wide_box_check:
        if wide_box.get("skipped"):
            add(
                "wide_box_sensitivity_within_threshold",
                False,
                None,
                float(cfg.box_tol_rel),
                "optional wide-box re-check skipped (not attempted)",
                gating=False,
            )
        else:
            add(
                "wide_box_sensitivity_within_threshold",
                bool(wide_box.get("passed") is True),
                wide_box.get("abs_rel_change"),
                float(cfg.box_tol_rel),
                "|R_ac(60 x 40 mm box) - R_ac(30 x 20 mm box)| / R_ac(30 x 20 mm box) at finest 400 kHz copper mesh",
                gating=bool(wide_box.get("executed")),
            )
    add(
        "reproducibility_vs_v015_passed",
        bool(reproducibility.get("passed") is True),
        reproducibility.get("max_abs_rel_diff_r_ac_mean"),
        float(cfg.repro_tol_rel),
        "overlapping (frequency, copper mesh, air 0.50 mm, 30 x 20 mm box) levels match V0.1.5 node/element counts and R_ac within tolerance; v015 artifact read-only",
        gating=True,
    )
    add(
        "raw_cleanup_complete",
        bool(cleanup_complete),
        None,
        None,
        "every staged raw .fem/.ans hashed, size-recorded and deleted; run dir and temp root confirmed absent",
        gating=True,
    )
    return checks


def classify_study_status(
    *,
    env_available: bool,
    session_error: str | None,
    runs: Sequence[Mapping[str, Any]],
    skipped_runs: Sequence[Mapping[str, Any]],
    required_run_ids: Sequence[str],
    optional_run_ids: Sequence[str],
    copper_series: Mapping[str, Mapping[str, Any]],
    air_mesh_sensitivity: Mapping[str, Any],
    wide_box_sensitivity: Mapping[str, Any],
    reproducibility: Mapping[str, Any],
    cleanup_complete: bool,
) -> str:
    """Three/four-state classification: VERIFIED / PARTIAL / FAILED / UNVERIFIED (pure).

    * UNVERIFIED: FEMM environment unavailable, or no real run solved (e.g. session failure).
    * FAILED: any attempted run failed a solver/gating check, or any required/executed
      convergence, air-mesh, wide-box, reproducibility, session or cleanup criterion failed.
    * PARTIAL: required 400 kHz core criteria all passed, but some optional run (100 kHz
      series / wide box) was skipped under the time budget (recorded in skipped_runs).
    * VERIFIED: every planned run solved and passed per-run gating, all criteria passed,
      no skipped run, cleanup complete.
    """
    if not env_available:
        return STATUS_UNVERIFIED
    run_list = [r for r in runs if isinstance(r, Mapping)]
    solved = [r for r in run_list if r.get("solved") is True]
    if not solved:
        return STATUS_UNVERIFIED
    if any(r.get("solved") is not True or (r.get("checks") or {}).get("passed") is not True for r in run_list):
        return STATUS_FAILED
    req_ids = [str(x) for x in required_run_ids]
    opt_ids = [str(x) for x in optional_run_ids]
    executed_ids = {str(r["run_id"]) for r in run_list}
    skipped_ids = {str(s["run_id"]) for s in skipped_runs}
    if any(rid in skipped_ids or rid not in executed_ids for rid in req_ids):
        return STATUS_FAILED
    req400 = copper_series.get("400_khz")
    if not (isinstance(req400, Mapping) and req400.get("converged") is True):
        return STATUS_FAILED
    if air_mesh_sensitivity.get("passed") is not True:
        return STATUS_FAILED
    if reproducibility.get("passed") is not True:
        return STATUS_FAILED
    if not cleanup_complete:
        return STATUS_FAILED
    if session_error:
        return STATUS_FAILED
    # optional blocks
    for key, an in copper_series.items():
        if key == "400_khz":
            continue
        if not (isinstance(an, Mapping) and an.get("converged") is True):
            # none of its runs attempted -> skipped optional; some attempted but incomplete -> failed
            if isinstance(an, Mapping) and int(an.get("levels_recorded", 0)) == 0:
                if not any(rid in skipped_ids for rid in opt_ids):
                    return STATUS_FAILED
            else:
                return STATUS_FAILED
    if wide_box_sensitivity.get("planned"):
        if wide_box_sensitivity.get("skipped"):
            pass
        elif not (wide_box_sensitivity.get("executed") is True and wide_box_sensitivity.get("passed") is True):
            return STATUS_FAILED
    missing_optional = [rid for rid in opt_ids if rid not in executed_ids and rid not in skipped_ids]
    if missing_optional:
        return STATUS_FAILED
    optional_skipped = any(rid in skipped_ids for rid in opt_ids)
    if optional_skipped:
        return STATUS_PARTIAL
    return STATUS_VERIFIED


def _limitations(cfg: TwoFoilConvergenceConfig) -> list[str]:
    lv400 = " / ".join(f"{float(v):g}" for v in cfg.copper_levels_400khz_mm)
    lv100 = " / ".join(f"{float(v):g}" for v in cfg.copper_levels_100khz_mm)
    return [
        "L2 FEMM 2-D planar time-harmonic research probe of two 5 x 0.5 mm foils (depth %.3g m); no 3-D end faces, terminals, leads, vias, magnetic core or thermal model. "
        "Not a production AC adapter, not surrogate training data, not a re-grading of the Maxwell 3-D record; hardware remains NOT_RELEASED." % cfg.depth_m,
        "Copper-mesh convergence series refine only the copper block maximum element size (%s mm at 400 kHz; %s mm at 100 kHz) with FEMM automesh=0; node/element growth is not a uniform h-refinement ratio and no Richardson extrapolation / GCI is computed." % (lv400, lv100),
        "Convergence threshold %.2f%% on |R_ac_mean(finest) - R_ac_mean(second_finest)| / R_ac_mean(finest) is a pre-registered practical criterion of this study, not a universal FEMM accuracy guarantee; a flat finest-two pair does not prove the exact continuum value." % (cfg.convergence_tol_rel * 100.0),
        "Air-mesh sensitivity is a single check at 400 kHz on the %.3f mm copper mesh (%.2f vs %.2f mm air mesh, baseline 30 x 20 mm box); it does not cover other frequencies/geometries." % (cfg.resolved_air_mesh_check_copper_mm, cfg.air_mesh_baseline_mm, cfg.air_mesh_fine_mm),
        "Wider-box re-check (%.0f x %.0f mm vs %.0f x %.0f mm, same A = 0 boundary) is run at the finest 400 kHz copper mesh only and is informational (V0.1.5 threshold 2%%); it does not establish convergence to infinite free space." % (cfg.wide_box_full_mm[0], cfg.wide_box_full_mm[1], cfg.baseline_box_full_mm()[0], cfg.baseline_box_full_mm()[1]),
        "The 20 mm depth matches the Maxwell foil length; in the 2-D planar formulation R_ac/R_dc is depth invariant, and V0.1.5 verified 20 mm vs 1.0 m linear scaling exactly (see two_foil_proximity_v015.json); no depth case is re-solved here.",
        "Per-foil FEMM block-integral loss (type 4) versus 0.5*Re(V I*) keeps the same mesh-asymmetry residual as V0.1.5; pair-total power identity is gated at 1e-5 and per-foil identity at 5e-4, mirror symmetry at 1e-3.",
        "The 100 kHz copper series is an optional time-permitting extension (3 levels); if skipped under the time budget the study is PARTIAL and no 100 kHz convergence claim is made.",
        "1-D Dowell m=1 and two-sided slab values are plausibility references for infinite-width foils only; the 5 mm wide 2-D foils carry finite-width edge crowding, so deviation from 1-D is expected and not gated.",
        "R_dc is the analytic 0 Hz value rho*depth/(w*t) with rho = 1.724e-8 ohm*m fixed at the 20 degC copper constant; no separate 0 Hz anchor is re-solved per level (V0.1.5 solved one and matched analytic to 2e-15).",
        "Raw .fem/.ans files were SHA-256 hashed, size-recorded and deleted; re-inspection requires re-running this script.",
    ]


# ---------------------------------------------------------------------------
# Read-only source hashing
# ---------------------------------------------------------------------------


def source_snapshot(paths: Mapping[str, Path] | None = None) -> dict[str, Any]:
    paths = READ_ONLY_SOURCES if paths is None else paths
    out: dict[str, Any] = {}
    for key, p in paths.items():
        p = Path(p)
        exists = p.exists()
        try:
            rel = p.resolve().relative_to(ROOT.resolve()).as_posix()
        except ValueError:
            rel = p.as_posix()
        out[key] = {
            "path": rel,
            "exists": exists,
            "sha256_before": sha256_file(p) if exists else None,
            "sha256_after": None,
            "unchanged": None,
        }
    return out


def _complete_source_snapshot(snap: dict[str, Any], paths: Mapping[str, Path] | None = None) -> None:
    paths = READ_ONLY_SOURCES if paths is None else paths
    for key, p in paths.items():
        meta = snap.get(key)
        if not isinstance(meta, dict):
            continue
        p = Path(p)
        meta["sha256_after"] = sha256_file(p) if p.exists() else None
        meta["unchanged"] = bool(
            meta.get("exists") and meta.get("sha256_before") is not None and meta.get("sha256_before") == meta.get("sha256_after")
        )


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------


def run_two_foil_convergence(
    config: TwoFoilConvergenceConfig | None = None,
    *,
    out_path: str | Path = DEFAULT_OUT,
    md_path: str | Path = DEFAULT_MD,
    temp_root: str | Path = DEFAULT_TEMP_ROOT,
    write_artifacts: bool = True,
    v015_json_path: str | Path | None = None,
    maxwell_json_path: str | Path | None = None,
) -> dict[str, Any]:
    """Run the real FEMM V0.1.6 two-foil convergence study, clean raw files, write JSON + MD."""
    cfg = config or TwoFoilConvergenceConfig()
    started = datetime.now(timezone.utc)
    t_all = time.perf_counter()
    out_file, md_file = Path(out_path), Path(md_path)
    tmp_root = Path(temp_root)
    if not str(tmp_root).isascii():
        raise ValueError(f"temp_root must be an ASCII path for FEMM, got {tmp_root}")
    v015_path = Path(v015_json_path) if v015_json_path is not None else (ROOT / V015_JSON_REL)
    maxwell_path = Path(maxwell_json_path) if maxwell_json_path is not None else (ROOT / MAXWELL_TWO_FOILS_REL)
    ro_paths = {
        "v015_two_foil_json": v015_path,
        "v015_two_foil_md": ROOT / V015_MD_REL,
        "maxwell_two_foils_json": maxwell_path,
    }
    plan = build_plan(cfg)
    base_spec = two_foil.TwoFoilSpec()
    env = femm_environment()
    try:
        pyfemm_version = importlib.metadata.version("pyfemm")
    except Exception:
        pyfemm_version = None

    read_snapshot = source_snapshot(ro_paths)
    v015_doc: Mapping[str, Any] | None = None
    if v015_path.exists():
        try:
            v015_doc = json.loads(v015_path.read_text(encoding="utf-8"))
        except Exception:
            v015_doc = None
    maxwell_doc: Mapping[str, Any] | None = None
    maxwell_extract: Mapping[str, Any] | None = None
    maxwell_read_error: str | None = None
    if maxwell_path.exists():
        try:
            maxwell_doc = json.loads(maxwell_path.read_text(encoding="utf-8"))
            maxwell_extract = two_foil.extract_maxwell_two_foils(maxwell_doc)
        except Exception as exc:
            maxwell_read_error = f"{type(exc).__name__}: {exc}"
            maxwell_extract = None
    else:
        maxwell_read_error = f"missing source: {maxwell_path}"

    tmp_root.mkdir(parents=True, exist_ok=True)
    preexisting = sorted(p.name for p in tmp_root.iterdir())
    run_dir = Path(tempfile.mkdtemp(prefix="run_", dir=str(tmp_root)))

    runs: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    session_error: str | None = None
    lock_wait_s = 0.0
    cases_phase_s = 0.0
    started_perf = time.perf_counter()

    if not env.get("available"):
        errors.append(
            {"stage": "environment", "run_id": None, "exception_type": None, "message": f"FEMM/pyfemm environment unavailable: {env.get('error')}"}
        )
        for entry in plan:
            skipped.append(
                {
                    "run_id": entry["run_id"],
                    "group": entry["group"],
                    "required": bool(entry["required"]),
                    "mesh_copper_mm": float(entry["mesh_copper_mm"]),
                    "reason": "femm_environment_unavailable",
                }
            )
    else:
        try:
            t_enter = time.perf_counter()
            with FemmSession() as session:  # one shared session; built-in lock held throughout
                lock_wait_s = time.perf_counter() - t_enter
                t_cases = time.perf_counter()
                for entry in plan:
                    elapsed_cases = time.perf_counter() - t_cases
                    if cfg.time_budget_s is not None and elapsed_cases > float(cfg.time_budget_s):
                        skipped.append(
                            {
                                "run_id": entry["run_id"],
                                "group": entry["group"],
                                "required": bool(entry["required"]),
                                "mesh_copper_mm": float(entry["mesh_copper_mm"]),
                                "reason": "time_budget_exceeded_before_start",
                                "elapsed_cases_s": float(elapsed_cases),
                            }
                        )
                        continue
                    spec = spec_for_entry(cfg, entry)
                    rid = str(entry["run_id"])
                    try:
                        rec = two_foil.simulate_two_foil_case(
                            spec,
                            float(entry["frequency_hz"]),
                            run_dir,
                            session=session,
                            case_id=rid,
                            mesh_copper_m=float(entry["mesh_copper_mm"]) * 1e-3,
                            depth_m=float(entry["depth_m"]),
                            box_half_x_m=float(entry["box_half_x_m"]),
                            box_half_y_m=float(entry["box_half_y_m"]),
                        )
                        run = build_run_record(entry, rec, spec)
                        runs.append(run)
                    except two_foil.TwoFoilFemmError as exc:
                        msg = str(exc)
                        errors.append(
                            {
                                "stage": exc.stage,
                                "run_id": rid,
                                "exception_type": type(exc).__name__,
                                "message": msg,
                            }
                        )
                        runs.append(
                            failed_run_record(entry, exc.stage, msg, exception_type=type(exc).__name__)
                        )
                    except Exception as exc:  # MemoryError, ValueError mismatch, unexpected solver error
                        msg = f"{type(exc).__name__}: {exc}"
                        stage = "readout" if isinstance(exc, (MemoryError, ValueError)) else "unexpected"
                        errors.append(
                            {"stage": stage, "run_id": rid, "exception_type": type(exc).__name__, "message": msg}
                        )
                        runs.append(failed_run_record(entry, stage, msg, exception_type=type(exc).__name__))
                cases_phase_s = time.perf_counter() - t_cases
        except Exception as exc:  # FemmSession open/close failure or lock timeout
            session_error = f"FemmSession failure: {type(exc).__name__}: {exc}"
            errors.append({"stage": "session", "run_id": None, "exception_type": type(exc).__name__, "message": session_error})
            done_ids = {str(r["run_id"]) for r in runs}
            skipped_ids = {str(s["run_id"]) for s in skipped}
            for entry in plan:
                if entry["run_id"] not in done_ids and entry["run_id"] not in skipped_ids:
                    skipped.append(
                        {
                            "run_id": entry["run_id"],
                            "group": entry["group"],
                            "required": bool(entry["required"]),
                            "mesh_copper_mm": float(entry["mesh_copper_mm"]),
                            "reason": "femm_session_unavailable",
                        }
                    )

    # ---- raw artifact manifest, per-run attachment and cleanup (always attempted) ----
    manifest = _collect_manifest(run_dir)
    for r in runs:
        rid = str(r["run_id"])
        r["raw_files"] = [e for e in manifest if e["name"] in (f"{rid}.fem", f"{rid}.ans")]
    cleanup = _cleanup_run_dir(run_dir, manifest)
    files_rel = [
        {
            "relative_path": f["name"],
            "bytes": int(f["bytes"]),
            "sha256": f["sha256"],
            "deleted": bool(f["deleted"]),
        }
        for f in manifest
    ]
    tmp_root_removed = False
    if tmp_root.exists() and not any(tmp_root.iterdir()):
        try:
            tmp_root.rmdir()
            tmp_root_removed = True
        except OSError:
            tmp_root_removed = False
    raw_cleanup: dict[str, Any] = {
        "policy": "raw .fem/.ans written under an ASCII temp dir, SHA-256 hashed and size-recorded per file, then deleted; only this manifest is kept",
        "temp_root": str(tmp_root),
        "run_dir": str(run_dir),
        "preexisting_entries_before_run": preexisting,
        "files": files_rel,
        "file_count": int(cleanup["file_count"]),
        "total_bytes": int(cleanup["total_bytes"]),
        "all_deleted": bool(cleanup["all_deleted"]),
        "run_dir_exists_after_cleanup": bool(run_dir.exists()),
        "tmp_root_removed": bool(tmp_root_removed),
        "tmp_root_exists_after_cleanup": bool(tmp_root.exists()),
        "status": "deleted_after_hash_manifest" if cleanup["all_deleted"] else "cleanup_incomplete",
    }
    cleanup_complete = bool(
        raw_cleanup["all_deleted"]
        and not raw_cleanup["run_dir_exists_after_cleanup"]
        and raw_cleanup["tmp_root_removed"]
        and not raw_cleanup["tmp_root_exists_after_cleanup"]
    )
    raw_cleanup["completed"] = cleanup_complete

    # ---- pure analyses ----
    base_box = cfg.baseline_box_full_mm()
    copper_series: dict[str, Any] = {
        "400_khz": analyze_copper_series(
            runs,
            frequency_hz=cfg.frequency_400khz_hz,
            group=PLAN_400K_GROUP,
            planned_levels_mm=cfg.copper_levels_400khz_mm,
            air_mesh_mm=cfg.air_mesh_baseline_mm,
            box_mm=base_box,
            threshold_rel=cfg.convergence_tol_rel,
            min_levels=cfg.min_levels,
        )
    }
    if cfg.run_100khz_series:
        copper_series["100_khz"] = analyze_copper_series(
            runs,
            frequency_hz=cfg.frequency_100khz_hz,
            group=PLAN_100K_GROUP,
            planned_levels_mm=cfg.copper_levels_100khz_mm,
            air_mesh_mm=cfg.air_mesh_baseline_mm,
            box_mm=base_box,
            threshold_rel=cfg.convergence_tol_rel,
            min_levels=cfg.min_levels,
        )
    air_mesh = analyze_air_mesh_sensitivity(runs, cfg)
    wide_box = analyze_wide_box_sensitivity(runs, cfg)
    reproducibility = analyze_reproducibility(
        runs,
        v015_doc,
        tol_rel=cfg.repro_tol_rel,
        baseline_air_mm=cfg.air_mesh_baseline_mm,
        baseline_box_mm=base_box,
    )
    v015_reference = extract_v015_reference(v015_doc)
    maxwell_cmp = compare_femm_finest_to_maxwell(runs, maxwell_extract)
    maxwell_cmp["source_sha256"] = read_snapshot["maxwell_two_foils_json"]["sha256_before"]
    maxwell_cmp["source_path"] = MAXWELL_TWO_FOILS_REL.as_posix()
    if maxwell_read_error:
        maxwell_cmp["read_error"] = maxwell_read_error
    one_d = one_d_reference_block(
        convergence_400=copper_series["400_khz"],
        convergence_100=copper_series.get("100_khz"),
    )

    env_available = bool(env.get("available"))
    checks = build_validation_checks(
        cfg=cfg,
        plan=plan,
        runs=runs,
        skipped_runs=skipped,
        copper_series=copper_series,
        air_mesh=air_mesh,
        wide_box=wide_box,
        reproducibility=reproducibility,
        cleanup_complete=cleanup_complete,
        env_available=env_available,
    )
    required_ids = [e["run_id"] for e in plan if e["required"]]
    optional_ids = [e["run_id"] for e in plan if not e["required"]]
    status = classify_study_status(
        env_available=env_available,
        session_error=session_error,
        runs=runs,
        skipped_runs=skipped,
        required_run_ids=required_ids,
        optional_run_ids=optional_ids,
        copper_series=copper_series,
        air_mesh_sensitivity=air_mesh,
        wide_box_sensitivity=wide_box,
        reproducibility=reproducibility,
        cleanup_complete=cleanup_complete,
    )

    # ---- rationale (generated from observed analyses only) ----
    n_solved = sum(1 for r in runs if r.get("solved") is True)
    rationale = ""
    if not env_available:
        rationale = "No real FEMM run was possible (environment unavailable); only failure evidence is recorded, no convergence numbers are claimed."
    elif status == STATUS_UNVERIFIED:
        rationale = "No complete real FEMM run was available (session failure or no solved case); see errors/skipped_runs; no convergence claim is made."
    else:
        an400 = copper_series["400_khz"]
        ft = an400.get("finest_two") or {}
        head = (
            f"Real FEMM 4.2 planar AC magnetics solved {n_solved}/{len(plan)} planned run(s) "
            f"(skipped={len(skipped)}, failed={sum(1 for r in runs if r.get('solved') is not True)}). "
            "400 kHz copper series "
            + ("converged" if an400.get("converged") else "did NOT meet the pre-registered convergence criterion")
            + f": valid levels {an400.get('levels_valid')}/{an400.get('levels_planned')}"
            + (
                f", finest two {ft.get('from_mesh_mm'):g} -> {ft.get('to_mesh_mm'):g} mm change {ft.get('abs_rel_change') * 100:.4f}% (threshold {ft.get('threshold_rel') * 100:g}%)"
                if ft
                else ", fewer than two valid levels"
            )
            + f", mesh refinement effective={an400.get('mesh_refinement_effective')}. "
        )
        air_txt = (
            f"Air-mesh check (air {cfg.air_mesh_fine_mm:g} vs {cfg.air_mesh_baseline_mm:g} mm at {cfg.resolved_air_mesh_check_copper_mm:g} mm copper): "
            + (
                f"{air_mesh.get('abs_rel_change') * 100:.4f}% (threshold {cfg.air_mesh_tol_rel * 100:g}%), passed={air_mesh.get('passed')}. "
                if air_mesh.get("available")
                else "unavailable. "
            )
        )
        extra = ""
        if "100_khz" in copper_series:
            an100 = copper_series["100_khz"]
            ft100 = an100.get("finest_two")
            extra += "100 kHz series: "
            if an100.get("levels_recorded", 0) == 0:
                extra += "skipped. "
            elif an100.get("converged"):
                extra += (
                    f"converged, valid {an100.get('levels_valid')}/{an100.get('levels_planned')}, finest-two change "
                    f"{ft100['abs_rel_change'] * 100:.4f}%. " if ft100 else "converged. "
                )
            else:
                extra += f"not converged (valid {an100.get('levels_valid')}/{an100.get('levels_planned')}). "
        if cfg.run_wide_box_check:
            extra += "Wide-box re-check: " + (
                "skipped. " if wide_box.get("skipped") else (
                    f"{wide_box.get('abs_rel_change') * 100:.4f}% change (threshold {cfg.box_tol_rel * 100:g}%), passed={wide_box.get('passed')}. "
                    if wide_box.get("available") else "unavailable. "
                )
            )
        if reproducibility.get("available"):
            extra += (
                f"V0.1.5 reproducibility: {len(reproducibility['pairs'])} overlapping level(s), max |rel diff| "
                f"{reproducibility['max_abs_rel_diff_r_ac_mean']:.3e}, mesh counts match={reproducibility['all_mesh_counts_match']}. "
            )
        elif reproducibility.get("reason"):
            extra += f"V0.1.5 reproducibility unavailable: {reproducibility['reason']}. "
        rationale = head + air_txt + extra + "This verdict covers only this bounded 2-D two-foil probe model and is not a 3-D accuracy or hardware-release claim."
        if skipped:
            rationale += " Some planned runs were skipped under the time budget and are listed in skipped_runs."

    result: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "record_id": RECORD_ID,
        "kind": KIND,
        "tier_tags": list(TIER_TAGS),
        "hardware_release_status": "NOT_RELEASED",
        "status": status,
        "status_meaning": {
            STATUS_VERIFIED: "every planned run solved and passed per-run gating checks; required 400 kHz copper series converged and air-mesh check passed; executed optional 100 kHz series / wide-box checks met their pre-registered thresholds; V0.1.5 reproducibility passed; raw cleanup complete",
            STATUS_PARTIAL: "all required 400 kHz runs (copper levels + air-mesh check), convergence, air-mesh, reproducibility and cleanup criteria passed, but one or more optional runs (100 kHz series / wide box) were skipped under the time budget (see skipped_runs)",
            STATUS_FAILED: "real FEMM runs completed but at least one attempted run failed / failed per-run gating, or a required/executed convergence, air-mesh, wide-box, reproducibility or cleanup criterion was not met (see validation_checks and errors)",
            STATUS_UNVERIFIED: "FEMM/pyfemm environment unavailable or the FEMM session failed before any real solve; no convergence numbers are claimed",
        },
        "status_rationale": rationale,
        "timestamps_utc": {"started": started.isoformat(), "finished": None},
        "solver": {
            "name": "FEMM 4.2 22Oct2023 (fkern magnetics, time-harmonic planar)",
            "interface": "pyfemm mi_*/mo_* via scripts/run_femm_ac_two_foil.py::simulate_two_foil_case inside ONE planarmag.solvers.femm.adapter.FemmSession (built-in cross-process lock + ASCII staging; no manual lock)",
            "femm_environment": env,
            "pyfemm_version": pyfemm_version,
            "model_scope": "2-D planar time-harmonic magnetics with eddy currents; two 5 x 0.5 mm solid copper foils, separate series circuits with opposite 1 A peak currents; copper block mesh varying, air mesh 0.50/0.25 mm",
            "tier_tag": "L2_FEMM_2D_AC_TWO_FOIL_CONVERGENCE",
            "reused_api": {
                "script": "scripts/run_femm_ac_two_foil.py",
                "TwoFoilSpec": "V0.1.5 geometry / material / circuit defaults unchanged",
                "simulate_two_foil_case": "V0.1.5 live FEMM solve + readback, only mesh_copper_m / spec.mesh_air_m and optional box args vary",
                "two_foil_1d_references": "L1 Dowell m=1 / two-sided slab reference helper",
                "extract_maxwell_two_foils": "read-only Maxwell 3-D per-foil extract",
            },
        },
        "api_contract": [
            {"call": "femm.newdocument(0)", "purpose": "open a magnetics problem (per run, inherited from V0.1.5)"},
            {"call": "femm.mi_probdef(freq, 'millimeters', 'planar', precision, depth_mm, minangle, acsolver)", "purpose": "planar time-harmonic AC magnetics; depth 20 mm; nonzero frequency enables eddy currents"},
            {"call": "femm.mi_addmaterial('CopperAC', 1, 1, 0, 0, Cduct=58.0046, ...)", "purpose": "linear copper with conductivity in MS/m from rho = 1.724e-8 ohm*m"},
            {"call": "femm.mi_addcircprop('foil_1', +1.0, 1); femm.mi_addcircprop('foil_2', -1.0, 1)", "purpose": "two separate series circuits with opposite real prescribed peak currents"},
            {"call": "femm.mi_setblockprop('CopperAC', 0, mesh_copper_mm, circuit, 0, group, 1) / ('AirAC', 0, mesh_air_mm, '<None>', ...)", "purpose": "copper block mesh per level; air mesh 0.50 or 0.25 mm; air box 30 x 20 or 60 x 40 mm"},
            {"call": "femm.mi_addboundprop('A0', 0,...) + mi_setsegmentprop('A0', ...)", "purpose": "homogeneous Dirichlet A = 0 on all four outer box sides"},
            {"call": "femm.mi_saveas(path); femm.mi_analyze(1); femm.mi_loadsolution()", "purpose": "save ASCII .fem, run fkern minimized, load postprocessor"},
            {"call": "femm.mo_getcircuitproperties(circuit)", "purpose": "returns [current, volts, flux_linkage] complex phasors for f > 0"},
            {"call": "femm.mo_selectblock(0, +/-0.35); femm.mo_blockintegral(4/6/2/5/7/0)", "purpose": "per-foil resistive loss (type 4, time-average 0.5*Re(V I*) at AC), block current, etc."},
            {"call": "femm.mo_numnodes(); femm.mo_numelements(); femm.mo_getprobleminfo()", "purpose": "mesh size and FEMM problem info readback"},
        ],
        "source_artifacts_read_only": read_snapshot,
        "model": {
            "spec": asdict(base_spec),
            "derived": {
                "sigma_s_per_m": base_spec.sigma_s_per_m,
                "sigma_ms_per_m": base_spec.sigma_ms_per_m,
                "r_dc_per_foil_ohm": base_spec.r_dc_per_foil_ohm,
                "r_dc_total_two_foils_ohm": base_spec.r_dc_total_ohm,
                "r_dc_formula": "rho_ohm_m * depth_m / (width_m * thickness_m) per foil",
                "foil_center_y_mm": base_spec.foil_center_y_m * 1e3,
                "center_to_center_mm": base_spec.center_to_center_m * 1e3,
            },
            "geometry_mm": {
                "foil_width_x_mm": base_spec.width_m * 1e3,
                "foil_thickness_y_mm": base_spec.thickness_m * 1e3,
                "gap_y_mm": base_spec.gap_m * 1e3,
                "center_to_center_y_mm": base_spec.center_to_center_m * 1e3,
                "foil_1_bottom_x_range_mm": [-0.5 * base_spec.width_m * 1e3, 0.5 * base_spec.width_m * 1e3],
                "foil_1_bottom_y_range_mm": [
                    -(0.5 * base_spec.gap_m + base_spec.thickness_m) * 1e3,
                    -0.5 * base_spec.gap_m * 1e3,
                ],
                "foil_2_top_x_range_mm": [-0.5 * base_spec.width_m * 1e3, 0.5 * base_spec.width_m * 1e3],
                "foil_2_top_y_range_mm": [
                    0.5 * base_spec.gap_m * 1e3,
                    (0.5 * base_spec.gap_m + base_spec.thickness_m) * 1e3,
                ],
                "baseline_air_box_mm": [2 * base_spec.box_half_x_m * 1e3, 2 * base_spec.box_half_y_m * 1e3],
                "wide_check_air_box_mm": [float(cfg.wide_box_full_mm[0]), float(cfg.wide_box_full_mm[1])],
                "depth_into_page_mm": base_spec.depth_m * 1e3,
                "outer_boundary": "A = 0 on all four air-box sides (Prescribed A, A0=0)",
            },
            "excitation": {
                "circuits": [
                    {
                        "circuit": base_spec.foil_1_circuit,
                        "foil": "foil_1_bottom",
                        "connection": "series (circuittype=1)",
                        "turns": 1,
                        "prescribed_current_peak_a": +base_spec.current_peak_a,
                    },
                    {
                        "circuit": base_spec.foil_2_circuit,
                        "foil": "foil_2_top",
                        "connection": "series (circuittype=1)",
                        "turns": 1,
                        "prescribed_current_peak_a": -base_spec.current_peak_a,
                    },
                ],
                "amplitude_convention": "peak",
                "loss_convention": "FEMM mo_blockintegral(4) is time-average resistive loss 0.5*Re(V I*) for peak current at f > 0; R_ac = Re(V/I) per foil; derived series R_ac = R_foil1 + R_foil2",
            },
            "materials": {
                "copper": {
                    "mu_x": base_spec.mu_r,
                    "mu_y": base_spec.mu_r,
                    "hc_a_per_m": 0.0,
                    "Cduct_ms_per_m": base_spec.sigma_ms_per_m,
                    "lam_type": 0,
                },
                "air": {"mu_x": 1.0, "mu_y": 1.0, "Cduct_ms_per_m": 0.0},
            },
            "depth_note": (
                "depth = 0.02 m equals the Maxwell foil length and is inherited unchanged from V0.1.5. In this 2-D planar "
                "formulation the circuit flux/loss scale linearly with depth and R_ac/R_dc is depth-invariant; V0.1.5 "
                "verified depth 1.0 m vs 0.02 m linear scaling exactly (relative difference 0.0 in "
                "two_foil_proximity_v015.json). No separate depth case is re-solved in V0.1.6."
            ),
            "study_settings": cfg.to_metadata(),
            "convergence_criterion": {
                "threshold_rel": float(cfg.convergence_tol_rel),
                "min_levels": int(cfg.min_levels),
                "air_mesh_tolerance_rel": float(cfg.air_mesh_tol_rel),
                "box_sensitivity_tolerance_rel": float(cfg.box_tol_rel),
                "reproducibility_tolerance_rel": float(cfg.repro_tol_rel),
                "change_definition": "abs(R_ac_mean(fine) - R_ac_mean(coarse)) / R_ac_mean(fine) for adjacent coarse->fine copper mesh levels at fixed frequency / air mesh / air box / depth; R_ac_mean = 0.5 * (R_foil1 + R_foil2)",
                "mesh_refinement_effective_rule": ">=min_levels valid levels AND nodes and elements strictly increase for every adjacent coarse->fine pair",
                "converged_rule": CONVERGENCE_RULE,
                "pre_registered": True,
            },
            "per_run_gating_thresholds": {
                "current_residual_rel": CURRENT_TOL,
                "block_current_residual_rel": BLOCK_CURRENT_TOL,
                "power_identity_total_rel": POWER_TOTAL_TOL,
                "power_identity_per_foil_rel": POWER_PER_FOIL_TOL,
                "mirror_symmetry_rel": SYMMETRY_TOL,
                "r_ac_over_r_dc_min": AC_RATIO_MIN,
                "note": "identical to V0.1.5 two-foil gating tolerances",
            },
        },
        "plan": {
            "planned_run_count": len(plan),
            "planned_runs": plan,
            "run_order": "400 kHz copper levels coarse->fine -> 400 kHz air-mesh check -> optional 100 kHz copper levels coarse->fine -> optional 400 kHz wide-box check",
            "time_budget_s": None if cfg.time_budget_s is None else float(cfg.time_budget_s),
            "time_budget_scope": "case phase after FemmSession is acquired (excludes FEMM cross-process lock wait, reported separately in timings_s)",
        },
        "runs": runs,
        "skipped_runs": skipped,
        "errors": errors,
        "copper_mesh_convergence": copper_series,
        "air_mesh_sensitivity": air_mesh,
        "wide_box_sensitivity": wide_box,
        "reproducibility_vs_v015": reproducibility,
        "v015_reference": v015_reference,
        "maxwell_3d_comparison": maxwell_cmp,
        "one_d_references": one_d,
        "validation_checks": checks,
        "limitations": _limitations(cfg),
        "raw_cleanup": raw_cleanup,
        "artifacts_written": {"json": None, "md": None},
        "timings_s": {
            "lock_wait_including_session_open_s": float(lock_wait_s),
            "cases_phase_s": float(cases_phase_s),
            "live_phase_s": float(time.perf_counter() - started_perf),
        },
    }

    _complete_source_snapshot(read_snapshot, ro_paths)
    finished = datetime.now(timezone.utc)
    result["timestamps_utc"]["finished"] = finished.isoformat()
    result["timestamps_utc"]["elapsed_s"] = float((finished - started).total_seconds())
    result["timings_s"]["total_s"] = float(time.perf_counter() - t_all)

    if write_artifacts:
        out_file.parent.mkdir(parents=True, exist_ok=True)
        md_file.parent.mkdir(parents=True, exist_ok=True)
        try:
            json_rel = out_file.resolve().relative_to(ROOT.resolve()).as_posix()
        except ValueError:
            json_rel = out_file.name
        try:
            md_rel = md_file.resolve().relative_to(ROOT.resolve()).as_posix()
        except ValueError:
            md_rel = md_file.name
        result["artifacts_written"] = {"json": json_rel, "md": md_rel}
        write_json(out_file, result)
        write_text(md_file, render_markdown(result, json_path=out_file))
    return result


# ---------------------------------------------------------------------------
# Markdown rendering
# ---------------------------------------------------------------------------


def _fmt(v: Any, spec: str = ".6g") -> str:
    if v is None:
        return "—"
    if isinstance(v, bool):
        return "是" if v else "否"
    if isinstance(v, (int, float)):
        return format(float(v), spec)
    return str(v)


def _mohm(v: Any) -> str:
    return "—" if v is None else f"{float(v) * 1e3:.6f}"


def _cpx(pair: Mapping[str, float], scale: float = 1.0, digits: int = 6) -> str:
    re = float(pair["re"]) * scale
    im = float(pair["im"]) * scale
    sign = "+" if im >= 0 else "−"
    return f"{re:.{digits}f} {sign} j{abs(im):.{digits}f}"


def render_markdown(result: Mapping[str, Any], *, json_path: str | Path | None = None) -> str:
    """Human-readable Chinese summary generated strictly from the result dictionary."""
    st = result["status"]
    spec = result["model"]["spec"]
    derived = result["model"]["derived"]
    settings = result["model"]["study_settings"]
    crit = result["model"]["convergence_criterion"]
    runs = list(result.get("runs") or [])
    lines: list[str] = []
    lines.append("# FEMM 2-D 交流双铜箔邻近效应：铜网格收敛 + 空气网格敏感性（V0.1.6）")
    lines.append("")
    lines.append(f"- **状态：`{st}`** — {result['status_rationale']}")
    lines.append(
        f"- 生成时间（UTC）：`{result['timestamps_utc']['finished']}`；总耗时 {result['timestamps_utc']['elapsed_s']:.1f} s"
        f"（锁等待含会话打开 {result['timings_s']['lock_wait_including_session_open_s']:.2f} s，算例阶段 {result['timings_s']['cases_phase_s']:.2f} s）"
    )
    lines.append(
        f"- 求解器：{result['solver']['name']}；pyfemm `{result['solver'].get('pyfemm_version')}`；"
        "复用 `scripts/run_femm_ac_two_foil.py::simulate_two_foil_case`，ONE `FemmSession` 内置跨进程锁（未手动加锁）"
    )
    lines.append(
        "- 物理口径：2-D planar 时谐磁问题（`newdocument(0)` + `mi_*`/`mo_*`），有涡流；两片实心铜箔、各自串联电路、反向峰值电流 ±1 A；"
        "**仅是本探针模型的实测结果，不是生产 AC 适配器，不是 3-D，不是对 Maxwell 记录的重新评级，也不是硬件发布（NOT_RELEASED）**"
    )
    if json_path is not None:
        lines.append(f"- 数据：`{Path(json_path).name}`（同目录），本文件由其自动生成")
    lines.append("")
    lines.append("## 模型与设置（与 V0.1.5 兼容）")
    lines.append("")
    lines.append(
        f"- 几何：两片铜箔每片 {spec['width_m'] * 1e3:g} mm（x，宽）× {spec['thickness_m'] * 1e3:g} mm（y，厚），y 向间隙 {spec['gap_m'] * 1e3:g} mm"
        f"（中心距 {derived['center_to_center_mm']:g} mm）；挤出深度 {spec['depth_m'] * 1e3:g} mm（= Maxwell 箔长 20 mm；"
        "2-D 平面模型中 R_ac/R_dc 与深度无关，V0.1.5 已用 1.0 m 深度核对线性缩放，本版不重跑深度算例）"
    )
    lines.append(
        f"- 空气盒：基准 {settings['baseline_box_full_mm'][0]:g} mm × {settings['baseline_box_full_mm'][1]:g} mm；"
        f"更宽复核 {settings['wide_box_full_mm'][0]:g} mm × {settings['wide_box_full_mm'][1]:g} mm；外边界均为 A = 0（Prescribed A, A0 = 0）"
    )
    lines.append(
        f"- 铜：μr = {spec['mu_r']:g}，ρ = {spec['rho_ohm_m']:g} Ω·m → σ = {derived['sigma_ms_per_m']:.4f} MS/m（`mi_addmaterial` Cduct 单位 MS/m）；"
        f"每片 R_dc = ρ·depth/(w·t) = {derived['r_dc_per_foil_ohm']:.6g} Ω（{derived['r_dc_per_foil_ohm'] * 1e3:.6f} mΩ），两片合计 {derived['r_dc_total_two_foils_ohm']:.6g} Ω"
    )
    lines.append(
        f"- 电路：`{spec['foil_1_circuit']}`（下片，y = −{derived['foil_center_y_mm']:g} mm，+{spec['current_peak_a']:g} A 峰值，出纸面）与 "
        f"`{spec['foil_2_circuit']}`（上片，y = +{derived['foil_center_y_mm']:g} mm，−{spec['current_peak_a']:g} A 峰值，入纸面）；各自串联电路 turns = 1"
    )
    lines.append(
        f"- 铜网格：400 kHz {', '.join(f'{v:g}' for v in settings['copper_levels_400khz_mm'])} mm（粗→细，共 {len(settings['copper_levels_400khz_mm'])} 档）；"
        f"100 kHz {', '.join(f'{v:g}' for v in settings['copper_levels_100khz_mm'])} mm；"
        f"空气网格基准 {settings['air_mesh_baseline_mm']:g} mm vs 检查 {settings['air_mesh_fine_mm']:g} mm（400 kHz，铜 {settings['air_mesh_check_copper_mm']:g} mm）"
    )
    lines.append(
        f"- 预先写明的判据：铜网格最细两档 `|R_ac_mean(最细) − R_ac_mean(次细)| / R_ac_mean(最细) <= {crit['threshold_rel'] * 100:g}%`，"
        f"至少 {crit['min_levels']} 档有效且每对相邻粗→细档节点数与单元数严格增加；"
        f"空气网格相对变化 <= {crit['air_mesh_tolerance_rel'] * 100:g}%；空气盒相对变化 <= {crit['box_sensitivity_tolerance_rel'] * 100:g}%；"
        f"与 V0.1.5 重叠档 R_ac 相对差 <= {crit['reproducibility_tolerance_rel']:g} 且节点/单元数一致。"
        f"时间盒 {result['plan']['time_budget_s']:g} s（仅算例阶段，不含锁等待）；不做 Richardson 外推。"
    )
    lines.append("")
    lines.append("## 真实求解结果：网格与阻抗")
    lines.append("")
    if runs:
        lines.append(
            "| run_id | f (kHz) | 铜网格 (mm) | 空气网格 (mm) | 空气盒 (mm) | 节点/单元 | R_ac 箔1 (mΩ) | R_ac 箔2 (mΩ) | R_ac 均值 (mΩ) | R_ac 总串联 (mΩ) | R_ac/R_dc | X 均值 (mΩ) | 求解 (s) | 有效 |"
        )
        lines.append("|---|---:|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|:---:|")
        for r in runs:
            box = f"{r['air_box_mm'][0]:g}×{r['air_box_mm'][1]:g}"
            if r.get("solved") is True and r.get("totals"):
                fo = r["foils"]
                tot = r["totals"]
                lines.append(
                    f"| {r['run_id']} | {r['frequency_khz']:g} | {r['mesh_copper_mm']:g} | {r['mesh_air_mm']:g} | {box} | "
                    f"{r['mesh']['nodes']}/{r['mesh']['elements']} | {_mohm(fo['foil_1']['r_ac_ohm'])} | {_mohm(fo['foil_2']['r_ac_ohm'])} | "
                    f"{_mohm(tot['r_ac_mean_per_foil_ohm'])} | {_mohm(tot['r_ac_total_series_ohm'])} | {tot['r_ac_over_r_dc_mean_per_foil']:.4f} | "
                    f"{_mohm(tot['x_mean_per_foil_ohm'])} | {r['timings_s']['solve']:.3f} | {_fmt(bool(r['checks']['passed']))} |"
                )
            else:
                err = r.get("error") or {}
                lines.append(
                    f"| {r['run_id']} | {r['frequency_khz']:g} | {r['mesh_copper_mm']:g} | {r['mesh_air_mm']:g} | {box} | "
                    f"— | — | — | — | — | — | — | — | 失败：{_md_cell(err.get('stage'))}/"
                    f"{_md_cell(err.get('exception_type'))} |"
                )
        lines.append("")
        lines.append("## 真实求解结果：两箔复 V/I、损耗与门控检查")
        lines.append("")
        lines.append("| run_id | 箔 | 设定 I (A) | I 读回 (A) | V (V) | Z = R + jX (mΩ) | P_block(4) (W) | P_circuit (W) | 电流残差 | 块电流残差 | 单箔功率残差 |")
        lines.append("|---|---|---:|---|---|---|---:|---:|---:|---:|---:|")
        for r in runs:
            if r.get("solved") is not True or not r.get("foils"):
                continue
            for cname in (spec["foil_1_circuit"], spec["foil_2_circuit"]):
                f = r["foils"][cname]
                lines.append(
                    f"| {r['run_id']} | {cname} | {f['prescribed_current_peak_a']:g} | {_cpx(f['current'], 1.0, 6)} | {_cpx(f['voltage'], 1.0, 9)} | "
                    f"{f['r_ac_ohm'] * 1e3:.6f} + j({f['x_ohm'] * 1e3:.6f}) | {f['p_block_w']:.6e} | {f['p_expected_w']:.6e} | "
                    f"{f['current_residual_rel']:.2e} | {f['block_current_residual_rel']:.2e} | {f['power_identity_rel']:.2e} |"
                )
        lines.append("")
        lines.append("| run_id | P_block 总 (W) | P_circuit 总 (W) | 总功率残差 | 电阻对称残差 | 损耗对称残差 | 总电流 KCL 残差 | 门控阈值（电流/块电流/总功率/单箔功率/对称） | 门控通过 |")
        lines.append("|---|---:|---:|---:|---:|---:|---:|---|---|")
        for r in runs:
            if r.get("solved") is not True or not r.get("checks"):
                lines.append(f"| {r['run_id']} | — | — | — | — | — | — | — | 否（求解失败/未完成） |")
                continue
            tot, chk = r["totals"], r["checks"]
            th = chk["thresholds"]
            net_i = complex(tot["net_circuit_current_sum"]["re"], tot["net_circuit_current_sum"]["im"])
            lines.append(
                f"| {r['run_id']} | {tot['p_block_total_w']:.6e} | {tot['p_circuit_total_w']:.6e} | {tot['power_identity_total_rel']:.2e} | "
                f"{tot['foil_resistance_asymmetry_rel']:.2e} | {tot['foil_loss_asymmetry_rel']:.2e} | {abs(net_i):.2e} | "
                f"{th['current_residual_rel']:g}/{th['block_current_residual_rel']:g}/{th['power_identity_total_rel']:g}/"
                f"{th['power_identity_per_foil_rel']:g}/{th['mirror_symmetry_rel']:g} | {_fmt(bool(chk['passed']))} |"
            )
        lines.append("")
        lines.append(
            "约定：`mo_getcircuitproperties` 返回 `[I, V, flux]`（f > 0 为复数相量）；每片 `R_ac = Re(V/I)`、`X = Im(V/I)`；"
            "AC 下每片电阻损耗块积分（类型 4）为峰值电流对应时间平均损耗 `0.5·Re(V·I*)`。两片独立电路，串联总 R_ac = 两片 R_ac 之和。"
        )
    else:
        lines.append("本次没有获得任何真实 FEMM 求解结果；未编造任何数值。")
    if result.get("skipped_runs"):
        lines.append("")
        lines.append("## 跳过 / 未执行的计划算例")
        lines.append("")
        for s in result["skipped_runs"]:
            lines.append(
                f"- `{s['run_id']}`：reason=`{s.get('reason')}`，required=`{s.get('required')}`"
                + (f"，已用算例时间 {s.get('elapsed_cases_s', 0):.2f} s" if "elapsed_cases_s" in s else "")
            )
    if result.get("errors"):
        lines.append("")
        lines.append("## 错误 / API 失败记录")
        lines.append("")
        for e in result["errors"]:
            lines.append(f"- stage=`{e.get('stage')}` run=`{e.get('run_id')}` type=`{e.get('exception_type')}`: {e.get('message')}")
    lines.append("")
    lines.append("## 铜网格收敛分析（400 kHz 必做；100 kHz 可选）")
    lines.append("")
    for key, an in (result.get("copper_mesh_convergence") or {}).items():
        lines.append(f"### {key.replace('_khz', ' kHz')}")
        lines.append("")
        if not an.get("levels"):
            lines.append("- 该频率系列未执行（无记录）。")
            lines.append("")
            continue
        lines.append("| 粗→细网格 (mm) | 节点 粗→细 | 单元 粗→细 | R_ac 均值 粗→细 (mΩ) | 绝对相对变化 | 有符号变化 | 网格增长 |")
        lines.append("|---|---|---|---|---:|---:|:---:|")
        for rc in an.get("relative_changes") or []:
            lines.append(
                f"| {rc['from_mesh_mm']:g} → {rc['to_mesh_mm']:g} | {rc['from_nodes']} → {rc['to_nodes']} | {rc['from_elements']} → {rc['to_elements']} | "
                f"{rc['from_r_ac_mean_ohm'] * 1e3:.6f} → {rc['to_r_ac_mean_ohm'] * 1e3:.6f} | {rc['abs_rel_change'] * 100:.4f}% | "
                f"{rc['signed_rel_change'] * 100:+.4f}% | {_fmt(rc['mesh_grown'])} |"
            )
        if not (an.get("relative_changes") or []):
            lines.append("| — | — | — | — | — | — | — |")
        lines.append("")
        ft = an.get("finest_two")
        lines.append(
            f"- 档位：计划 {an['levels_planned']} 档（{', '.join(f'{v:g}' for v in an['planned_levels_mm'])} mm），记录 {an['levels_recorded']}，求解 {an['levels_solved']}，有效 {an['levels_valid']}；"
            f"全部计划档位有效=`{an['all_planned_levels_valid']}`"
        )
        lines.append(
            f"- 网格增长有效性（有效档数 >= {crit['min_levels']} 且每对相邻档节点、单元均严格增加）：`{an['mesh_refinement_effective']}`"
            f"（{an['mesh_growth']['pairs_grown']}/{an['mesh_growth']['pairs_checked']} 对增长）"
        )
        if ft:
            lines.append(
                f"- 最细两档 {ft['from_mesh_mm']:g} → {ft['to_mesh_mm']:g} mm：R_ac 均值 {ft['from_r_ac_mean_ohm'] * 1e3:.6f} → {ft['to_r_ac_mean_ohm'] * 1e3:.6f} mΩ，"
                f"绝对相对变化 **{ft['abs_rel_change'] * 100:.4f}%**（有符号 {ft['signed_rel_change'] * 100:+.4f}%），阈值 {ft['threshold_rel'] * 100:g}%，达标=`{ft['meets_threshold']}`；"
                f"R_ac/R_dc {ft['from_r_ac_over_r_dc']:.4f} → {ft['to_r_ac_over_r_dc']:.4f}"
            )
        else:
            lines.append("- 有效档位不足两档，无法计算最细两档相对变化。")
        lines.append(f"- **收敛判定：`{an['converged']}`**")
        lines.append("")
    lines.append("## 空气网格与空气盒敏感性")
    lines.append("")
    air = result.get("air_mesh_sensitivity") or {}
    if air.get("available"):
        lines.append(
            f"- 空气网格（400 kHz，铜 {air['mesh_copper_mm']:g} mm，30×20 mm 空气盒）：基准空气 {air['baseline_air_mesh_mm']:g} mm → "
            f"{air['baseline_r_ac_mean_ohm'] * 1e3:.6f} mΩ（{air['baseline_nodes']}/{air['baseline_elements']} 节点/单元），"
            f"检查空气 {air['fine_air_mesh_mm']:g} mm → {air['check_r_ac_mean_ohm'] * 1e3:.6f} mΩ（{air['check_nodes']}/{air['check_elements']} 节点/单元）；"
            f"相对变化 **{air['rel_change'] * 100:+.4f}%**（绝对值 {air['abs_rel_change'] * 100:.4f}%），阈值 {air['threshold_rel'] * 100:g}%，"
            f"节点增长=`{air['nodes_grown']}`，单元增长=`{air['elements_grown']}`，通过=`{air['passed']}`"
        )
    else:
        lines.append(f"- 空气网格检查不可用：{air.get('reason')}")
    wide = result.get("wide_box_sensitivity") or {}
    if wide.get("available"):
        lines.append(
            f"- 空气盒（400 kHz，铜 {wide['mesh_copper_mm']:g} mm，空气 {wide['mesh_air_mm']:g} mm）："
            f"{wide['baseline_box_mm'][0]:g}×{wide['baseline_box_mm'][1]:g} mm → {wide['baseline_r_ac_mean_ohm'] * 1e3:.6f} mΩ，"
            f"{wide['wide_box_mm'][0]:g}×{wide['wide_box_mm'][1]:g} mm → {wide['wide_r_ac_mean_ohm'] * 1e3:.6f} mΩ；"
            f"相对变化 **{wide['rel_change'] * 100:+.4f}%**（阈值 {wide['threshold_rel'] * 100:g}%），通过=`{wide['passed']}`"
        )
    elif wide.get("planned"):
        lines.append(
            f"- 空气盒复核（{wide.get('wide_box_mm', [60, 40])[0]:g}×{wide.get('wide_box_mm', [60, 40])[1]:g} mm，可选）未完成：{wide.get('reason')}"
        )
    else:
        lines.append("- 空气盒复核未启用（可选）。")
    v015_ref = result.get("v015_reference") or {}
    if v015_ref.get("available"):
        mn = v015_ref.get("mesh_noise_400khz_0p025_vs_0p015") or {}
        wb = v015_ref.get("wide_box_400khz_0p015") or {}
        parts = []
        if mn:
            parts.append(
                f"V0.1.5 两档铜网格 0.025 vs 0.015 mm 差 {mn['abs_rel_change'] * 100:.4f}%（R_ac 均值 {mn['coarse_r_ac_mean_ohm'] * 1e3:.6f} vs {mn['fine_r_ac_mean_ohm'] * 1e3:.6f} mΩ）"
            )
        if wb:
            parts.append(
                f"V0.1.5 空气盒 60×40 vs 30×20 mm（0.015 mm 铜）变化 {wb['rel_change'] * 100:+.4f}%（{wb['wide_r_ac_mean_ohm'] * 1e3:.6f} vs {wb['baseline_r_ac_mean_ohm'] * 1e3:.6f} mΩ）"
            )
        if parts:
            lines.append("- 只读引用基线：" + "；".join(parts) + "。")
    lines.append("")
    lines.append("## 与 V0.1.5 的可复现性核对（只读，未修改 v015 产物）")
    lines.append("")
    repro = result.get("reproducibility_vs_v015") or {}
    if repro.get("pairs"):
        lines.append("| v015 case | 频率 (kHz) | 铜网格 (mm) | R_ac 均值 v016 (mΩ) | R_ac 均值 v015 (mΩ) | 均值相对差 | 箔 R_ac 最大相对差 | 节点 v016/v015 | 单元 v016/v015 | 网格计数一致 |")
        lines.append("|---|---:|---:|---:|---:|---:|---:|---|---|:---:|")
        for p in repro["pairs"]:
            max_foil = max(abs(v) for v in p["foil_r_ac_rel_diff"].values())
            lines.append(
                f"| {p['v015_case_id']} | {p['frequency_hz'] / 1e3:g} | {p['mesh_copper_mm']:g} | {p['r_ac_mean_v016_ohm'] * 1e3:.6f} | "
                f"{p['r_ac_mean_v015_ohm'] * 1e3:.6f} | {p['rel_diff_r_ac_mean']:+.3e} | {max_foil:.3e} | "
                f"{p['nodes_v016']}/{p['nodes_v015']} | {p['elements_v016']}/{p['elements_v015']} | {_fmt(p['mesh_counts_match'])} |"
            )
        lines.append("")
        lines.append(
            f"- 重叠档位数 {len(repro['pairs'])}；最大均值相对差 `{repro['max_abs_rel_diff_r_ac_mean']:.3e}`，最大箔相对差 `{repro['max_abs_rel_diff_r_ac_foil']:.3e}`，"
            f"X 均值最大相对差 `{repro['max_abs_rel_diff_x_mean']:.3e}`，容差 {repro['tolerance_rel']:g}；全部网格计数一致=`{repro['all_mesh_counts_match']}`；**通过=`{repro['passed']}`**"
        )
    else:
        lines.append(f"- 无法比较：{repro.get('reason')}")
    lines.append("")
    lines.append("## 与 Maxwell 3-D 双箔的对比口径（只读，不重评旧结果）")
    lines.append("")
    mw = result.get("maxwell_3d_comparison") or {}
    if mw.get("rows"):
        lines.append("| 频率 (kHz) | v016 最细档 run | 铜网格 (mm) | R_ac/R_dc FEMM | R_ac/R_dc Maxwell | R_ac/R_dc 相对差 | R_ac FEMM 均值 (mΩ) | R_ac Maxwell 每片 (mΩ) | R_ac 相对差 | ≤10% |")
        lines.append("|---:|---|---:|---:|---:|---:|---:|---:|---:|:---:|")
        for r in mw["rows"]:
            lines.append(
                f"| {r['frequency_hz'] / 1e3:g} | {r['femm_v016_run_id']} | {r['femm_mesh_copper_mm']:g} | {r['femm_r_ac_over_r_dc']:.4f} | "
                f"{r['maxwell_r_ac_over_r_dc']:.4f} | {r['rel_diff_r_ac_over_r_dc'] * 100:+.2f}% | {r['femm_r_ac_mean_ohm'] * 1e3:.6f} | "
                f"{r['maxwell_r_ac_per_foil_ohm'] * 1e3:.6f} | {r['rel_diff_r_ac_ohm'] * 100:+.2f}% | {_fmt(r['within_10pct'])} |"
            )
        lines.append("")
        lines.append(f"- 口径：{mw['convention']}。")
        lines.append(
            f"- 说明：{mw.get('source_note')}；源文件 `{mw.get('source_path')}`，SHA-256 `{mw.get('source_sha256')}`。"
            "该对比随最细网格档更新，只用于检查 FEMM 2-D 最细档相对 Maxwell 3-D 的偏差量级，不改变 Maxwell 记录的原始状态或验证结论。"
        )
    else:
        lines.append(f"- Maxwell 3-D 对比不可用：{mw.get('reason') or mw.get('read_error')}")
    lines.append("")
    lines.append("## 1-D 参考（仅作合理性参考，不作门控）")
    lines.append("")
    one_d = result.get("one_d_references") or {}
    if one_d:
        lines.append("| 频率 (kHz) | 最细铜网格 (mm) | FEMM R_ac/R_dc | Dowell m=1 | FEMM vs Dowell | 两面对称平板 | FEMM vs 两面对称 | 夹在 1-D 之间 |")
        lines.append("|---:|---:|---:|---:|---:|---:|---:|:---:|")
        for key, ref in one_d.items():
            lines.append(
                f"| {ref['frequency_hz'] / 1e3:g} | {ref['finest_mesh_copper_mm']:g} | {ref['f_r_femm_2d']:.4f} | {ref['f_r_dowell_m1']:.4f} | "
                f"{ref['rel_diff_femm_vs_dowell_m1'] * 100:+.2f}% | {ref['f_r_symmetric_slab']:.4f} | {ref['rel_diff_femm_vs_symmetric_slab'] * 100:+.2f}% | "
                f"{_fmt(ref['femm_between_1d_brackets'])} |"
            )
        lines.append("")
        lines.append("1-D 假设无限宽铜箔；5 mm 宽 2-D 铜箔有有限宽边缘电流拥挤，偏离 1-D 属预期，仅作旁证。")
    else:
        lines.append("无可用 1-D 参考（缺少至少两档有效最细水平）。")
    lines.append("")
    lines.append("## 校验（门控项决定状态；非门控项为可选项被跳过时的说明）")
    lines.append("")
    checks = result.get("validation_checks") or []
    if checks:
        lines.append("| 检查 | 门控 | 通过 | 数值 | 限值 | 说明 |")
        lines.append("|---|---|---|---:|---:|---|")
        for chk in checks:
            v = chk.get("value")
            if v is None:
                val = "—"
            elif isinstance(v, bool):
                val = _fmt(v)
            elif isinstance(v, (int, float)):
                val = f"{v:.6g}"
            else:
                val = _md_cell(v)
            lim = chk.get("limit")
            if lim is None:
                lim_txt = "—"
            elif isinstance(lim, (int, float)) and not isinstance(lim, bool):
                lim_txt = f"{lim:.3g}"
            else:
                lim_txt = _md_cell(str(lim))
            lines.append(
                f"| {_md_cell(chk['name'])} | {_fmt(bool(chk['gating']))} | {_fmt(bool(chk['passed']))} | {val} | {lim_txt} | {_md_cell(chk['note'])} |"
            )
    else:
        lines.append("无（未完成真实求解）。")
    lines.append("")
    raw = result.get("raw_cleanup") or {}
    lines.append("## 原始文件与清理清单")
    lines.append("")
    lines.append(
        f"- 暂存目录：`{raw.get('temp_root')}`；运行子目录 `{raw.get('run_dir')}`；运行前已有条目：{raw.get('preexisting_entries_before_run')}"
    )
    lines.append(
        f"- 共 {raw.get('file_count', 0)} 个文件 / **{raw.get('total_bytes', 0)} 字节**；全部删除：`{raw.get('all_deleted')}`；"
        f"运行子目录清理后仍存在：`{raw.get('run_dir_exists_after_cleanup')}`；暂存根目录已移除：`{raw.get('tmp_root_removed')}`；"
        f"暂存根目录清理后仍存在：`{raw.get('tmp_root_exists_after_cleanup')}`；清理完成：`{raw.get('completed')}`；状态：`{raw.get('status')}`"
    )
    if raw.get("files"):
        lines.append("")
        lines.append("| 文件 | 字节 | SHA-256 | 已删除 |")
        lines.append("|---|---:|---|---|")
        for f in raw["files"]:
            lines.append(f"| {f['relative_path']} | {f['bytes']} | `{f['sha256']}` | {_fmt(bool(f['deleted']))} |")
    lines.append("")
    lines.append("## 只读源产物哈希（运行前后）")
    lines.append("")
    for key, meta in (result.get("source_artifacts_read_only") or {}).items():
        if isinstance(meta, dict):
            lines.append(
                f"- `{key}` (`{meta.get('path')}`): exists=`{meta.get('exists')}`，unchanged=`{meta.get('unchanged')}`，sha256=`{meta.get('sha256_before')}` → `{meta.get('sha256_after')}`"
            )
    lines.append("")
    lines.append("## 局限与边界")
    lines.append("")
    for lim in result.get("limitations") or []:
        lines.append(f"- {lim}")
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the real FEMM 2-D AC two-foil copper-mesh convergence + air-mesh sensitivity study (V0.1.6).")
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--md", default=str(DEFAULT_MD))
    parser.add_argument("--temp-root", default=str(DEFAULT_TEMP_ROOT))
    parser.add_argument("--time-budget-s", type=float, default=240.0)
    parser.add_argument("--no-100khz", action="store_true", help="skip the optional 100 kHz copper-mesh series")
    parser.add_argument("--no-wide-box", action="store_true", help="skip the optional wider-box re-check")
    args = parser.parse_args(argv)
    cfg = TwoFoilConvergenceConfig(
        time_budget_s=None if args.time_budget_s is None or args.time_budget_s <= 0 else args.time_budget_s,
        run_100khz_series=not args.no_100khz,
        run_wide_box_check=not args.no_wide_box,
    )
    result = run_two_foil_convergence(cfg, out_path=args.out, md_path=args.md, temp_root=args.temp_root)
    summary = {
        "status": result["status"],
        "runs_solved": sum(1 for r in result["runs"] if r.get("solved") is True),
        "runs_planned": len(result["plan"]["planned_runs"]),
        "skipped": len(result["skipped_runs"]),
        "errors": result["errors"],
        "copper_400khz": {
            "levels_valid": result["copper_mesh_convergence"]["400_khz"]["levels_valid"],
            "levels_planned": result["copper_mesh_convergence"]["400_khz"]["levels_planned"],
            "finest_two": result["copper_mesh_convergence"]["400_khz"]["finest_two"],
            "mesh_refinement_effective": result["copper_mesh_convergence"]["400_khz"]["mesh_refinement_effective"],
            "converged": result["copper_mesh_convergence"]["400_khz"]["converged"],
        },
        "air_mesh_sensitivity": {
            "available": result["air_mesh_sensitivity"].get("available"),
            "rel_change": result["air_mesh_sensitivity"].get("rel_change"),
            "passed": result["air_mesh_sensitivity"].get("passed"),
        },
        "copper_100khz": {
            "converged": (result["copper_mesh_convergence"].get("100_khz") or {}).get("converged"),
            "levels_valid": (result["copper_mesh_convergence"].get("100_khz") or {}).get("levels_valid"),
        },
        "wide_box": {
            "rel_change": result["wide_box_sensitivity"].get("rel_change"),
            "passed": result["wide_box_sensitivity"].get("passed"),
        },
        "reproducibility_passed": result["reproducibility_vs_v015"].get("passed"),
        "raw_cleanup": {
            "file_count": result["raw_cleanup"].get("file_count"),
            "total_bytes": result["raw_cleanup"].get("total_bytes"),
            "all_deleted": result["raw_cleanup"].get("all_deleted"),
            "tmp_root_exists_after_cleanup": result["raw_cleanup"].get("tmp_root_exists_after_cleanup"),
        },
        "json": result["artifacts_written"].get("json"),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if result["status"] == STATUS_VERIFIED else 1


if __name__ == "__main__":  # pragma: no cover - CLI entry
    raise SystemExit(main())
