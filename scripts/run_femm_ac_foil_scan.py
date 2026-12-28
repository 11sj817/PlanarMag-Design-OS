#!/usr/bin/env python
"""Compact real-FEMM 2-D AC parametric scan of one isolated rectangular copper foil.

Grid (18 cases by default): width w in {5, 10, 20} mm x thickness t in {0.1, 0.35, 0.5} mm
x frequency f in {100, 400} kHz.  Every case is a *real* FEMM 4.2 planar time-harmonic
magnetics solve (eddy currents included) executed by reusing
``planarmag.solvers.femm.ac_probe.simulate_ac_foil_case`` / ``FemmAcFoilSpec`` - no
surrogate, no re-implemented solver, no fabricated numbers.

Plan order / time budget
------------------------
The 12 representative cases (narrowest and widest foil: w = 5 and 20 mm x all three
thicknesses x both frequencies) are run first; the 6 intermediate-width cases (w = 10 mm)
follow.  Before each case the elapsed case-phase wall time is compared with
``--time-budget-s`` (default 240 s, measured from after the FEMM session is acquired so
lock waiting is reported separately).  If the budget is exhausted, the remaining cases
are recorded in ``metadata.grid.skipped_cases`` and - for the default grid - the executed
set is exactly the documented 12-case representative subset
(``metadata.grid.reduced_to_12_representative_cases = true``).  No case is ever dropped
silently.

Lock / raw files
----------------
All cases share ONE ``FemmSession`` context so the built-in cross-process file lock
(``D:\\Temp\\19863\\opencode\\femm.lock``) is held for the whole scan; it is never acquired
manually here.  Raw ``.fem/.ans`` files go to
``D:\\Temp\\19863\\opencode\\femm_ac_foil_scan_tmp``, are hashed (SHA-256) and
size-recorded per case, then deleted; only the compact ``raw_cleanup`` manifest survives
in the JSON.

Outputs
-------
``artifacts/data_factory/femm_ac_probe/foil_scan_v014.json`` (< 500 KB) and
``foil_scan_v014.md``.  The existing V0.1.3 baseline ``ac_magnetics_probe.json/.md`` is
read-only: its SHA-256 is recorded before/after and never modified.

Scope / honesty
---------------
L2_FEMM_2D_AC single-foil scan for later comparison with Dowell / 1-D / Maxwell.  It is
NOT a production AC adapter, NOT a surrogate training set, has no core / proximity /
vias / 3-D / thermal model, and is NOT_RELEASED for hardware.
"""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import math
import sys
import tempfile
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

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
SCAN_ID = "femm_ac_foil_scan_v014"
KIND = "compact_parametric_scan_femm_2d_planar_ac_magnetics_single_foil"
STATUS_VERIFIED = "VERIFIED_LIVE_AC"
STATUS_FAILED = "FAILED"
STATUS_UNVERIFIED = "UNVERIFIED"
ALLOWED_STATUSES = (STATUS_VERIFIED, STATUS_FAILED, STATUS_UNVERIFIED)

ARTIFACT_DIR = ROOT / "artifacts" / "data_factory" / "femm_ac_probe"
DEFAULT_OUT = ARTIFACT_DIR / "foil_scan_v014.json"
DEFAULT_MD = ARTIFACT_DIR / "foil_scan_v014.md"
DEFAULT_TEMP_ROOT = Path(r"D:\Temp\19863\opencode\femm_ac_foil_scan_tmp")
BASELINE_JSON = ARTIFACT_DIR / "ac_magnetics_probe.json"
BASELINE_MD = ARTIFACT_DIR / "ac_magnetics_probe.md"
MAX_JSON_BYTES = 500 * 1024

# Per-case gating tolerances (same order of magnitude as the V0.1.3 probe)
KCL_LIMIT = 1e-5
BLOCK_KCL_LIMIT = 1e-5
POWER_LIMIT = 1e-5
WIDTH_ORDER_TOL_REL = 1e-6

ONE_D_DEFINITION = (
    "signed relative difference (f_r_femm_2d - f_r_1d) / f_r_1d, with f_r = R_ac / R_dc_analytic; "
    "symmetric double-sided slab Re[(z/2)*coth(z/2)], one-sided Dowell m=1 Re[z*coth(z)], z=(1+j)*t/delta"
)


@dataclass(frozen=True)
class FoilScanConfig:
    """Grid and model settings of the single-foil AC scan (one shared air box / mesh)."""

    widths_mm: tuple[float, ...] = (5.0, 10.0, 20.0)
    thicknesses_mm: tuple[float, ...] = (0.1, 0.35, 0.5)
    frequencies_khz: tuple[float, ...] = (100.0, 400.0)
    mesh_copper_mm: float = 0.02
    mesh_air_mm: float = 0.5
    box_half_x_m: float = 15.0e-3
    box_half_y_m: float = 10.0e-3
    depth_m: float = 1.0
    current_peak_a: float = 1.0
    rho_ohm_m: float = COPPER_RHO_20_OHM_M
    temperature_c: float = 20.0
    time_budget_s: float | None = 240.0

    def __post_init__(self) -> None:
        for name in ("widths_mm", "thicknesses_mm", "frequencies_khz"):
            vals = getattr(self, name)
            if not isinstance(vals, (tuple, list)) or len(vals) < 1:
                raise ValueError(f"{name} must contain at least one value")
            for v in vals:
                if not (isinstance(v, (int, float)) and math.isfinite(v) and v > 0):
                    raise ValueError(f"{name} values must be positive and finite, got {v!r}")
            if len(set(float(v) for v in vals)) != len(vals):
                raise ValueError(f"{name} must not contain duplicates")
        for name in (
            "mesh_copper_mm",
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
                "this scan fixes rho at the 20 degC copper value; temperature_c must be 20.0 "
                f"(got {self.temperature_c!r}) and no thermal solve is performed"
            )
        if self.time_budget_s is not None:
            if not (isinstance(self.time_budget_s, (int, float)) and math.isfinite(self.time_budget_s) and self.time_budget_s > 0):
                raise ValueError(f"time_budget_s must be positive and finite or None, got {self.time_budget_s!r}")
        half_w = 0.5 * max(self.widths_mm) * 1e-3
        half_t = 0.5 * max(self.thicknesses_mm) * 1e-3
        if self.box_half_x_m <= half_w + 1e-4:
            raise ValueError("air box half-width too small: need at least 0.1 mm clearance beside the widest foil")
        if self.box_half_y_m <= half_t + 1e-4:
            raise ValueError("air box half-height too small: need at least 0.1 mm clearance above/below the thickest foil")
        if self.mesh_copper_mm * 1e-3 > min(self.thicknesses_mm) * 1e-3:
            raise ValueError("copper mesh size must not exceed the smallest foil thickness")

    def to_metadata(self) -> dict[str, Any]:
        return {
            "widths_mm": [float(v) for v in self.widths_mm],
            "thicknesses_mm": [float(v) for v in self.thicknesses_mm],
            "frequencies_khz": [float(v) for v in self.frequencies_khz],
            "mesh_copper_mm": float(self.mesh_copper_mm),
            "mesh_air_mm": float(self.mesh_air_mm),
            "box_half_x_mm": float(self.box_half_x_m * 1e3),
            "box_half_y_mm": float(self.box_half_y_m * 1e3),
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


def _num_tag(value: float) -> str:
    """Compact ASCII number tag: 0.1 -> '0p1', 0.35 -> '0p35', 100 -> '100'."""
    text = f"{float(value):g}"
    return text.replace("-", "m").replace("+", "").replace(".", "p")


def _num_label(value: float) -> str:
    return f"{float(value):g}"


def case_id_for(width_mm: float, thickness_mm: float, frequency_khz: float) -> str:
    """Deterministic ASCII case id, e.g. w5mm_t0p1mm_f100khz."""
    cid = f"w{_num_tag(width_mm)}mm_t{_num_tag(thickness_mm)}mm_f{_num_tag(frequency_khz)}khz"
    if _safe_tag(cid) != cid:
        raise ValueError(f"case id {cid!r} is not ASCII alphanumeric/._-")
    return cid


def plan_scan_cases(config: FoilScanConfig) -> list[dict[str, Any]]:
    """All requested grid points, representative (outer widths) first, then the rest.

    Representative cases are the narrowest and widest requested widths x all thicknesses
    x all frequencies.  For the default grid that is 12 cases (w = 5 and 20 mm); the
    remaining 6 cases are the intermediate width w = 10 mm.
    """
    widths = sorted(float(v) for v in config.widths_mm)
    outer = {widths[0], widths[-1]}
    rep_widths = [w for w in widths if w in outer]
    other_widths = [w for w in widths if w not in outer]
    plan: list[dict[str, Any]] = []
    for group, is_rep in ((rep_widths, True), (other_widths, False)):
        for w in group:
            for t in sorted(float(v) for v in config.thicknesses_mm):
                for f in sorted(float(v) for v in config.frequencies_khz):
                    plan.append(
                        {
                            "case_id": case_id_for(w, t, f),
                            "width_mm": w,
                            "thickness_mm": t,
                            "frequency_khz": f,
                            "width_m": w * 1e-3,
                            "thickness_m": t * 1e-3,
                            "frequency_hz": f * 1e3,
                            "representative": is_rep,
                        }
                    )
    ids = [p["case_id"] for p in plan]
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate case ids in scan plan")
    return plan


def spec_for_case(config: FoilScanConfig, entry: Mapping[str, Any]) -> FemmAcFoilSpec:
    """Build the shared-settings FemmAcFoilSpec for one grid point."""
    mesh_m = float(config.mesh_copper_mm) * 1e-3
    return FemmAcFoilSpec(
        spec_id=f"single_copper_foil_ac_scan_{entry['case_id']}",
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


def evaluate_case_checks(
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
    """Per-case gating checks (pure): finiteness/positivity, R_ac >= R_dc, KCL, power identity."""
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


def build_case_record(
    entry: Mapping[str, Any],
    rec: Mapping[str, Any],
    spec: FemmAcFoilSpec,
) -> dict[str, Any]:
    """Compact scan case record derived from one real simulate_ac_foil_case() result (pure)."""
    freq = float(entry["frequency_hz"])
    r_dc = float(spec.r_dc_analytic_ohm)
    r_ac = float(rec["impedance"]["re_ohm"])
    x = float(rec["impedance"]["im_ohm"])
    f_r_femm = r_ac / r_dc
    ref = ac_reference_factors(spec, freq)
    dev = one_d_deviations(f_r_femm, ref["f_r_symmetric_slab"], ref["f_r_dowell_m1"])
    cur = rec["circuit"]["current"]
    bcur = rec["losses"]["total_current_block_integral"]
    current = complex(cur["re"], cur["im"])
    block_current = complex(bcur["re"], bcur["im"])
    kcl_block = abs(block_current - current) / max(abs(current), 1e-300)
    kcl_cur = float(rec["checks"]["current_residual_rel"])
    power_rel = float(rec["checks"]["power_identity_rel"])
    checks = evaluate_case_checks(
        r_ac_ohm=r_ac,
        r_dc_ohm=r_dc,
        x_ohm=x,
        kcl_current_residual_rel=kcl_cur,
        kcl_block_current_residual_rel=kcl_block,
        power_identity_rel=power_rel,
    )
    return {
        "case_id": str(entry["case_id"]),
        "representative": bool(entry.get("representative", False)),
        "width_mm": float(entry["width_mm"]),
        "thickness_mm": float(entry["thickness_mm"]),
        "frequency_khz": float(entry["frequency_khz"]),
        "width_m": float(entry["width_m"]),
        "thickness_m": float(entry["thickness_m"]),
        "frequency_hz": freq,
        "solved": True,
        "mesh_copper_mm": float(rec["mesh_copper_mm"]),
        "mesh": {"nodes": int(rec["mesh"]["nodes"]), "elements": int(rec["mesh"]["elements"])},
        "skin_depth_m": float(ref["skin_depth_m"]),
        "penetration_ratio_delta": float(ref["penetration_ratio_delta"]),
        "r_dc_ohm": r_dc,
        "r_dc_basis": "analytic rho*depth/(w*t) at 0 Hz (rho fixed at 20 degC copper value)",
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


def failed_case_record(entry: Mapping[str, Any], stage: str, message: str) -> dict[str, Any]:
    """Recorded failed run (never silently dropped); numeric fields stay null."""
    return {
        "case_id": str(entry["case_id"]),
        "representative": bool(entry.get("representative", False)),
        "width_mm": float(entry["width_mm"]),
        "thickness_mm": float(entry["thickness_mm"]),
        "frequency_khz": float(entry["frequency_khz"]),
        "width_m": float(entry["width_m"]),
        "thickness_m": float(entry["thickness_m"]),
        "frequency_hz": float(entry["frequency_hz"]),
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


def _range_entry(
    cases: Sequence[Mapping[str, Any]], value_fn: Callable[[Mapping[str, Any]], float | None]
) -> dict[str, Any] | None:
    vals: list[tuple[float, str]] = []
    for c in cases:
        v = value_fn(c)
        if isinstance(v, (int, float)) and math.isfinite(v):
            vals.append((float(v), str(c["case_id"])))
    if not vals:
        return None
    lo = min(vals, key=lambda t: (t[0], t[1]))
    hi = max(vals, key=lambda t: (t[0], t[1]))
    return {"min": lo[0], "max": hi[0], "min_case": lo[1], "max_case": hi[1]}


def summarize_scan(
    cases: Sequence[Mapping[str, Any]],
    *,
    raw_cleanup: Mapping[str, Any] | None = None,
    limitations: Sequence[str] | None = None,
    width_order_tol_rel: float = WIDTH_ORDER_TOL_REL,
) -> dict[str, Any]:
    """Aggregate ranges/trends from solved case records (pure; failed cases are ignored here)."""
    solved = [c for c in cases if c.get("solved") is True]
    passed = [c for c in solved if (c.get("checks") or {}).get("passed") is True]

    def ratio(c: Mapping[str, Any]) -> float | None:
        v = c.get("r_ac_over_r_dc")
        return None if v is None else float(v)

    def freq_key(c: Mapping[str, Any]) -> str:
        return _num_label(float(c["frequency_khz"]))

    freqs = sorted({float(c["frequency_khz"]) for c in solved})
    thicknesses = sorted({float(c["thickness_mm"]) for c in solved})
    widths = sorted({float(c["width_mm"]) for c in solved})

    by_freq = {
        _num_label(f): _range_entry([c for c in solved if float(c["frequency_khz"]) == f], ratio) for f in freqs
    }
    by_thickness: dict[str, Any] = {}
    for t in thicknesses:
        grp = [c for c in solved if float(c["thickness_mm"]) == t]
        by_thickness[_num_label(t)] = {
            "thickness_mm": t,
            "widths_mm": sorted({float(c["width_mm"]) for c in grp}),
            "by_frequency_khz": {
                _num_label(f): _range_entry([c for c in grp if float(c["frequency_khz"]) == f], ratio) for f in freqs
            },
            "overall": _range_entry(grp, ratio),
        }
    by_width: dict[str, Any] = {}
    for w in widths:
        grp = [c for c in solved if float(c["width_mm"]) == w]
        by_width[_num_label(w)] = {
            "width_mm": w,
            "thicknesses_mm": sorted({float(c["thickness_mm"]) for c in grp}),
            "by_frequency_khz": {
                _num_label(f): _range_entry([c for c in grp if float(c["frequency_khz"]) == f], ratio) for f in freqs
            },
            "overall": _range_entry(grp, ratio),
        }

    def one_d_range(key: str, subset: Sequence[Mapping[str, Any]]) -> dict[str, Any] | None:
        return _range_entry(
            subset,
            lambda c: None if (c.get("one_d") or {}).get(key) is None else float(c["one_d"][key]),
        )

    between = [c for c in solved if (c.get("one_d") or {}).get("between_1d_brackets") is True]
    not_between = [str(c["case_id"]) for c in solved if (c.get("one_d") or {}).get("between_1d_brackets") is not True]

    # frequency monotonicity: same (w, t), higher f must give strictly higher R_ac/R_dc
    fm_pairs: list[dict[str, Any]] = []
    for w in widths:
        for t in thicknesses:
            grp = sorted(
                [c for c in solved if float(c["width_mm"]) == w and float(c["thickness_mm"]) == t],
                key=lambda c: float(c["frequency_khz"]),
            )
            for lo, hi in zip(grp, grp[1:]):
                ok = float(hi["r_ac_over_r_dc"]) > float(lo["r_ac_over_r_dc"])
                fm_pairs.append(
                    {
                        "width_mm": w,
                        "thickness_mm": t,
                        "f_lo_khz": float(lo["frequency_khz"]),
                        "f_hi_khz": float(hi["frequency_khz"]),
                        "ratio_lo": float(lo["r_ac_over_r_dc"]),
                        "ratio_hi": float(hi["r_ac_over_r_dc"]),
                        "ordered": bool(ok),
                    }
                )
    fm_ok = sum(1 for p in fm_pairs if p["ordered"])

    # width ordering: same (t, f), narrower foil should have equal or larger R_ac/R_dc
    wo_pairs: list[dict[str, Any]] = []
    for t in thicknesses:
        for f in freqs:
            grp = sorted(
                [c for c in solved if float(c["thickness_mm"]) == t and float(c["frequency_khz"]) == f],
                key=lambda c: float(c["width_mm"]),
            )
            for narrow, wide in zip(grp, grp[1:]):
                rn, rw = float(narrow["r_ac_over_r_dc"]), float(wide["r_ac_over_r_dc"])
                ok = bool(rn >= rw * (1.0 - width_order_tol_rel))
                wo_pairs.append(
                    {
                        "thickness_mm": t,
                        "frequency_khz": f,
                        "w_narrow_mm": float(narrow["width_mm"]),
                        "w_wide_mm": float(wide["width_mm"]),
                        "ratio_narrow": rn,
                        "ratio_wide": rw,
                        "ordered": ok,
                    }
                )
    wo_ok = sum(1 for p in wo_pairs if p["ordered"])
    wo_rev = [bool(p["ratio_wide"] >= p["ratio_narrow"] * (1.0 - width_order_tol_rel)) for p in wo_pairs]
    wo_rev_ok = sum(1 for v in wo_rev if v)

    nodes = [int(c["mesh"]["nodes"]) for c in solved]
    elems = [int(c["mesh"]["elements"]) for c in solved]

    def max_check(key: str) -> float | None:
        vals = [
            float(c["checks"][key])
            for c in solved
            if (c.get("checks") or {}).get(key) is not None and math.isfinite(float(c["checks"][key]))
        ]
        return max(vals) if vals else None

    out: dict[str, Any] = {
        "cases_recorded": len(cases),
        "cases_solved": len(solved),
        "cases_passed_checks": len(passed),
        "r_ac_over_r_dc": {
            "overall": _range_entry(solved, ratio),
            "by_frequency_khz": by_freq,
            "by_thickness_mm": by_thickness,
            "by_width_mm": by_width,
        },
        "one_d_deviation": {
            "definition": ONE_D_DEFINITION,
            "vs_symmetric_slab": {
                "formula": "Re[(z/2)*coth(z/2)], z=(1+j)*t/delta",
                "overall": one_d_range("rel_diff_vs_symmetric_slab", solved),
                "by_frequency_khz": {
                    _num_label(f): one_d_range(
                        "rel_diff_vs_symmetric_slab", [c for c in solved if float(c["frequency_khz"]) == f]
                    )
                    for f in freqs
                },
            },
            "vs_dowell_m1": {
                "formula": "Re[z*coth(z)], z=(1+j)*t/delta",
                "overall": one_d_range("rel_diff_vs_dowell_m1", solved),
                "by_frequency_khz": {
                    _num_label(f): one_d_range(
                        "rel_diff_vs_dowell_m1", [c for c in solved if float(c["frequency_khz"]) == f]
                    )
                    for f in freqs
                },
            },
            "between_1d_brackets": {
                "count": len(between),
                "total": len(solved),
                "cases_not_between": not_between,
                "note": "informational only: 1-D slabs assume infinite-width uniform fields; 2-D finite-width edge crowding can push the 2-D value outside the 1-D bracket, so this is not a gating check",
            },
        },
        "mesh": {
            "cases": len(solved),
            "nodes_min": min(nodes) if nodes else None,
            "nodes_max": max(nodes) if nodes else None,
            "elements_min": min(elems) if elems else None,
            "elements_max": max(elems) if elems else None,
        },
        "checks": {
            "max_kcl_current_residual_rel": max_check("kcl_current_residual_rel"),
            "max_kcl_block_current_residual_rel": max_check("kcl_block_current_residual_rel"),
            "max_power_identity_rel": max_check("power_identity_rel"),
            "limits": {"kcl_current_rel": KCL_LIMIT, "kcl_block_current_rel": BLOCK_KCL_LIMIT, "power_identity_rel": POWER_LIMIT},
            "all_solved_cases_passed": bool(len(solved) > 0 and len(passed) == len(solved)),
        },
        "trends": {
            "frequency_monotonic": {
                "pairs_checked": len(fm_pairs),
                "pairs_satisfied": fm_ok,
                "all_ok": bool(fm_ok == len(fm_pairs)),
                "definition": "same (w, t): R_ac/R_dc(f_hi) > R_ac/R_dc(f_lo) for every adjacent frequency pair",
                "failing": [p for p in fm_pairs if not p["ordered"]],
            },
            "width_ordering": {
                "pairs_checked": len(wo_pairs),
                "pairs_ordered": wo_ok,
                "all_ok": bool(wo_ok == len(wo_pairs)),
                "tolerance_rel": float(width_order_tol_rel),
                "definition": "same (t, f), narrower foil: R_ac/R_dc(w_narrow) >= R_ac/R_dc(w_wide) * (1 - tolerance_rel)",
                "pre_registered_hypothesis": "narrower foil -> larger or equal edge crowding (R_ac/R_dc not smaller)",
                "failing": [p for p in wo_pairs if not p["ordered"]],
            },
            "wider_ordering": {
                "pairs_checked": len(wo_pairs),
                "pairs_ordered": wo_rev_ok,
                "all_ok": bool(wo_rev_ok == len(wo_pairs)),
                "tolerance_rel": float(width_order_tol_rel),
                "definition": "same (t, f), wider foil: R_ac/R_dc(w_wide) >= R_ac/R_dc(w_narrow) * (1 - tolerance_rel)",
                "note": "observed-direction companion to width_ordering; if width_ordering.all_ok is false while wider_ordering.all_ok is true, the real isolated-foil 2-D data show R_ac/R_dc increasing with width in this grid",
                "failing": [p for p, ok in zip(wo_pairs, wo_rev) if not ok],
            },
        },
        "raw_cleanup": dict(raw_cleanup) if raw_cleanup is not None else None,
        "limitations": list(limitations) if limitations is not None else [],
    }
    return out


def classify_scan_status(
    cases: Sequence[Mapping[str, Any]],
    *,
    live_error: str | None = None,
    extra_checks: Mapping[str, bool] | None = None,
) -> str:
    """VERIFIED_LIVE_AC only when every recorded case solved and passed gating checks."""
    solved_any = any(c.get("solved") is True for c in cases)
    if live_error and not solved_any:
        return STATUS_UNVERIFIED
    if not cases:
        return STATUS_UNVERIFIED
    for c in cases:
        if c.get("solved") is not True:
            return STATUS_FAILED
        if (c.get("checks") or {}).get("passed") is not True:
            return STATUS_FAILED
    if extra_checks and not all(bool(v) for v in extra_checks.values()):
        return STATUS_FAILED
    return STATUS_VERIFIED


def _limitations(cfg: FoilScanConfig) -> list[str]:
    return [
        "2-D planar extrusion (depth = %.3f m) of one isolated rectangular foil; no 3-D terminations, vias, leads or end effects."
        % cfg.depth_m,
        "No magnetic core, no neighbouring turns/layers and no explicit return conductor; the A = 0 air-box boundary closes the return flux, so winding-window proximity effect is not represented.",
        "One fixed air box (%.1f mm x %.1f mm) for every width: lateral clearance is %.1f mm for w = %.1f mm but %.1f mm for w = %.1f mm, so width trends include this box-relative geometry and are not an infinite free-space strip."
        % (
            2 * cfg.box_half_x_m * 1e3,
            2 * cfg.box_half_y_m * 1e3,
            (cfg.box_half_x_m - 0.5 * max(cfg.widths_mm) * 1e-3) * 1e3,
            max(cfg.widths_mm),
            (cfg.box_half_x_m - 0.5 * min(cfg.widths_mm) * 1e-3) * 1e3,
            min(cfg.widths_mm),
        ),
        "Single fixed copper block mesh %.3f mm and air mesh %.3f mm for all cases (= t/5 for t = 0.1 mm, t/25 for t = 0.5 mm); no per-case mesh-convergence study, so mesh noise is not bounded per case."
        % (cfg.mesh_copper_mm, cfg.mesh_air_mm),
        "R_dc is the 0 Hz analytic value rho*depth/(w*t) (rho fixed at the 20 degC copper constant); no separate DC FEMM solve is run for each grid point and no thermal or temperature-rise effect is modeled.",
        "1-D references assume an infinite-width foil (symmetric double-sided slab Re[(z/2)coth(z/2)] and one-sided Dowell m=1 Re[z coth z]); the 2-D finite-width foil also carries edge current crowding, so deviations from 1-D are expected and 'between 1-D brackets' is informational, not a gating condition.",
        "Each case is one monochromatic FEMM time-harmonic solve at a single frequency (100 or 400 kHz), not a continuous frequency sweep; absolute agreement with experiment is not established here.",
        "L2_FEMM_2D_AC research scan for later Dowell/1-D/Maxwell comparison only: NOT a production AC adapter, NOT surrogate training data (no train/test split is defined here) and NOT_RELEASED for hardware.",
        "Raw .fem/.ans files were hashed and deleted after the scan; only the manifest in raw_cleanup (and each case.raw_files) is kept, so re-inspection needs a script rerun.",
    ]


def _write_outputs(result: dict[str, Any], out_path: Path, md_path: Path) -> None:
    write_json(out_path, result)
    write_text(md_path, render_markdown(result, json_path=out_path))


def run_foil_scan(
    config: FoilScanConfig | None = None,
    *,
    out_path: str | Path = DEFAULT_OUT,
    md_path: str | Path = DEFAULT_MD,
    temp_root: str | Path = DEFAULT_TEMP_ROOT,
    write_artifacts: bool = True,
    baseline_json_path: str | Path = BASELINE_JSON,
    baseline_md_path: str | Path = BASELINE_MD,
) -> dict[str, Any]:
    """Run the real-FEMM single-foil AC scan, clean raw files and optionally write JSON + MD."""
    cfg = config or FoilScanConfig()
    started = datetime.now(timezone.utc)
    t_all = time.perf_counter()
    out_file, md_file = Path(out_path), Path(md_path)
    tmp_root = Path(temp_root)
    if not str(tmp_root).isascii():
        raise ValueError(f"temp_root must be an ASCII path for FEMM, got {tmp_root}")
    plan = plan_scan_cases(cfg)
    rep_ids = [p["case_id"] for p in plan if p["representative"]]
    other_ids = [p["case_id"] for p in plan if not p["representative"]]
    base_json = Path(baseline_json_path)
    base_md = Path(baseline_md_path)
    base_json_sha_before = sha256_file(base_json) if base_json.exists() else None
    base_md_sha_before = sha256_file(base_md) if base_md.exists() else None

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
    raw_cleanup: dict[str, Any] = {"state": "pending", "temp_root": str(tmp_root), "run_dir": str(run_dir)}
    meta: dict[str, Any] = {
        "timestamps_utc": {"started": started.isoformat(), "finished": None, "elapsed_s": None},
        "solver": {
            "name": "FEMM 4.2 22Oct2023 (fkern magnetics, time-harmonic planar)",
            "interface": "pyfemm mi_*/mo_* API via ac_probe.simulate_ac_foil_case inside one planarmag.solvers.femm.adapter.FemmSession (built-in cross-process lock + ASCII staging)",
            "femm_environment": env,
            "pyfemm_version": pyfemm_version,
            "tier_tag": "L2_FEMM_2D_AC_SCAN",
            "model_scope": "2-D planar time-harmonic magnetics with eddy currents; one isolated solid copper foil per case in a series circuit",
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
                "copper_block_mesh_mm": float(cfg.mesh_copper_mm),
                "air_mesh_mm": float(cfg.mesh_air_mm),
                "rule": "single fixed copper block mesh for every case; no per-case mesh scaling and no mesh-convergence study in this scan",
            },
            "solver_settings": {
                "precision": 1e-9,
                "min_angle_deg": 30.0,
                "acsolver": 0,
                "units": "millimeters",
                "problem_type": "planar",
            },
            "r_dc_basis": "analytic 0 Hz: rho_ohm_m * depth_m / (width_m * thickness_m)",
        },
        "grid": {
            "requested": {
                "widths_mm": [float(v) for v in cfg.widths_mm],
                "thicknesses_mm": [float(v) for v in cfg.thicknesses_mm],
                "frequencies_khz": [float(v) for v in cfg.frequencies_khz],
                "n_cases_planned": len(plan),
            },
            "plan_order": "representative cases first (narrowest and widest requested widths x all thicknesses x all frequencies), then the remaining intermediate-width cases",
            "representative_case_ids": rep_ids,
            "non_representative_case_ids": other_ids,
            "planned_case_ids": [p["case_id"] for p in plan],
            "executed_case_ids": [],
            "skipped_cases": skipped,
            "selection": None,
            "reduced_due_to_time_budget": False,
            "reduced_to_12_representative_cases": False,
            "reduction_note": None,
            "case_id_convention": "w<width>mm_t<thickness>mm_f<frequency>khz (decimal point written as p)",
        },
        "baseline_v013_reference": {
            "path": "artifacts/data_factory/femm_ac_probe/ac_magnetics_probe.json",
            "md_path": "artifacts/data_factory/femm_ac_probe/ac_magnetics_probe.md",
            "read_only": True,
            "sha256_before": base_json_sha_before,
            "sha256_after": None,
            "md_sha256_before": base_md_sha_before,
            "md_sha256_after": None,
            "unchanged": None,
            "overlap_check": None,
            "note": "V0.1.3 single-foil baseline is kept unmodified and only read for provenance and an overlapping-point sanity check.",
        },
    }
    result: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "scan_id": SCAN_ID,
        "kind": KIND,
        "status": STATUS_UNVERIFIED,
        "status_meaning": {
            STATUS_VERIFIED: "every recorded case solved in real FEMM, passed per-case gating post-checks and the frequency-monotonic trend check for the executed grid",
            STATUS_FAILED: "real FEMM scan ran but at least one case failed or a gating post-check contradicted expectations (see errors/cases)",
            STATUS_UNVERIFIED: "FEMM/pyfemm unavailable or the FEMM session could not be opened; no scan numbers are claimed",
        },
        "metadata": meta,
        "cases": cases,
        "summary": {},
        "raw_cleanup": raw_cleanup,
        "errors": errors,
        "status_rationale": "",
        "artifacts_written": {"json": None, "md": None},
    }

    if not env.get("available"):
        errors.append({"stage": "environment", "case_id": None, "message": f"FEMM/pyfemm environment unavailable: {env.get('error')}"})
        for entry in plan:
            skipped.append({"case_id": entry["case_id"], "reason": "femm_environment_unavailable"})
    else:
        try:
            t_enter = time.perf_counter()
            with FemmSession() as session:  # one shared session; built-in cross-process lock held throughout
                session_enter_s = time.perf_counter() - t_enter
                t_cases = time.perf_counter()
                for entry in plan:
                    elapsed_cases = time.perf_counter() - t_cases
                    if cfg.time_budget_s is not None and elapsed_cases > float(cfg.time_budget_s):
                        skipped.append(
                            {
                                "case_id": entry["case_id"],
                                "reason": "time_budget_exceeded_before_start",
                                "elapsed_cases_s": float(elapsed_cases),
                            }
                        )
                        continue
                    spec = spec_for_case(cfg, entry)
                    try:
                        rec = simulate_ac_foil_case(
                            spec,
                            float(entry["frequency_hz"]),
                            run_dir,
                            session=session,
                            case_id=str(entry["case_id"]),
                            mesh_copper_m=float(cfg.mesh_copper_mm) * 1e-3,
                        )
                    except FemmAcProbeError as exc:
                        cases.append(failed_case_record(entry, exc.stage, str(exc)))
                        errors.append({"stage": exc.stage, "case_id": exc.case_id, "message": str(exc)})
                        continue
                    except Exception as exc:  # unexpected real failure; recorded, never fabricated
                        cases.append(failed_case_record(entry, "unexpected", f"{type(exc).__name__}: {exc}"))
                        errors.append({"stage": "unexpected", "case_id": entry["case_id"], "message": f"{type(exc).__name__}: {exc}"})
                        continue
                    cases.append(build_case_record(entry, rec, spec))
                cases_phase_s = time.perf_counter() - t_cases
        except Exception as exc:  # FemmSession open/close failure (e.g. lock timeout)
            session_error = f"FemmSession failure: {type(exc).__name__}: {exc}"
            errors.append({"stage": "session", "case_id": None, "message": session_error})
            done_ids = {c["case_id"] for c in cases}
            for entry in plan:
                if entry["case_id"] not in done_ids:
                    skipped.append({"case_id": entry["case_id"], "reason": "femm_session_unavailable"})

    # ---- raw artifact manifest, per-case attachment and cleanup (always attempted) ----
    manifest = _collect_manifest(run_dir)
    for c in cases:
        cid = c["case_id"]
        c["raw_files"] = [e for e in manifest if e["name"] in (f"{cid}.fem", f"{cid}.ans")]
    cleanup = _cleanup_run_dir(run_dir, manifest)
    temp_root_removed = False
    if tmp_root.exists() and not any(tmp_root.iterdir()):
        try:
            tmp_root.rmdir()
            temp_root_removed = True
        except OSError:
            temp_root_removed = False
    raw_cleanup = {
        "policy": "raw .fem/.ans written under an ASCII temp dir, hashed (SHA-256) and size-recorded per case, then deleted; only this manifest is kept",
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
    result["raw_cleanup"] = raw_cleanup
    summary_raw = {k: v for k, v in raw_cleanup.items() if k not in ("files",)}
    summary_raw["per_case_manifest"] = "each case.raw_files lists its .fem/.ans bytes, SHA-256 and deleted flag (2 files per solved case)"

    # ---- grid bookkeeping / reduction note ----
    executed_ids = [c["case_id"] for c in cases]
    meta["grid"]["executed_case_ids"] = executed_ids
    skipped_ids = [s["case_id"] for s in skipped]
    reduced = bool(skipped)
    reduced_to_12 = bool(
        len(rep_ids) == 12
        and len(cases) == 12
        and all(c.get("representative") is True for c in cases)
        and sorted(skipped_ids) == sorted(other_ids)
        and len(other_ids) == 6
    )
    meta["grid"]["reduced_due_to_time_budget"] = reduced
    meta["grid"]["reduced_to_12_representative_cases"] = reduced_to_12
    if not reduced:
        meta["grid"]["selection"] = (
            f"full requested {len(plan)}-case grid executed"
            if len(plan) == 18
            else f"full requested {len(plan)}-case grid executed (custom/subset grid, not the default 18-case grid)"
        )
    else:
        if reduced_to_12:
            meta["grid"]["selection"] = (
                "reduced to the 12 representative cases (w = narrowest and widest requested widths, here 5 and 20 mm, x all "
                "thicknesses x both frequencies) because the case-phase time budget was exhausted before the w = 10 mm cases"
            )
            meta["grid"]["reduction_note"] = (
                f"Time budget {cfg.time_budget_s}s was exceeded after {len(cases)} of {len(plan)} planned cases; the plan runs the "
                f"12 representative cases (narrowest/widest widths {sorted({p['width_mm'] for p in plan if p['representative']})} mm x all "
                "thicknesses x both frequencies) first, so the executed set is exactly the documented 12-case representative subset and "
                "the 6 intermediate-width (10 mm) cases were skipped (see skipped_cases)."
            )
        else:
            meta["grid"]["selection"] = f"reduced: executed {len(cases)} of {len(plan)} planned cases"
            meta["grid"]["reduction_note"] = (
                f"{len(skipped)} of {len(plan)} planned cases were not executed (see skipped_cases); executed {len(cases)} cases. "
                "Reasons are recorded per skipped case."
            )

    # ---- summary / status ----
    limitations = _limitations(cfg)
    summary = summarize_scan(cases, raw_cleanup=summary_raw, limitations=limitations)
    result["summary"] = summary
    extra_checks = {"frequency_monotonic_all": bool(summary["trends"]["frequency_monotonic"]["all_ok"])}
    if not env.get("available"):
        status = STATUS_UNVERIFIED
        rationale = "No real FEMM AC run was possible (environment unavailable); only failure evidence is recorded, no scan numbers are claimed."
    else:
        status = classify_scan_status(cases, live_error=session_error, extra_checks=extra_checks)
        if status == STATUS_VERIFIED:
            rationale = (
                f"Real FEMM 4.2 planar AC magnetics solved {summary['cases_solved']}/{len(plan)} recorded case(s) "
                f"({len(plan)} planned; skipped={len(skipped)}); every recorded case passed per-case gating checks "
                "(finite positive values, R_ac >= R_dc, prescribed-current KCL, block-current KCL, power identity) and the "
                "frequency-monotonic trend check. VERIFIED_LIVE_AC covers only this bounded 2-D single-foil scan model."
            )
            if reduced_to_12:
                rationale += " Grid was reduced to the 12 representative cases under the documented time-budget rule."
        elif status == STATUS_FAILED:
            bad = [c["case_id"] for c in cases if c.get("solved") is not True or (c.get("checks") or {}).get("passed") is not True]
            rationale = "Real FEMM scan ran but failed/contradicted expectations: " + ", ".join(bad + ([] if extra_checks["frequency_monotonic_all"] else ["frequency_monotonic"]))
        else:
            rationale = "Real FEMM session could not run; see errors. No AC scan numbers are claimed."
    result["status"] = status
    result["status_rationale"] = rationale

    # ---- baseline provenance / overlap sanity check ----
    base_json_sha_after = sha256_file(base_json) if base_json.exists() else None
    base_md_sha_after = sha256_file(base_md) if base_md.exists() else None
    overlap: list[dict[str, Any]] = []
    binfo: dict[str, Any] = {
        "available": bool(base_json.exists()),
        "baseline_status": None,
        "baseline_width_mm": None,
        "baseline_thickness_mm": None,
    }
    if base_json.exists():
        try:
            bdata = json.loads(base_json.read_text(encoding="utf-8"))
            bspec = bdata["model"]["spec"]
            bw_mm, bt_mm = float(bspec["width_m"]) * 1e3, float(bspec["thickness_m"]) * 1e3
            binfo.update({"baseline_status": bdata.get("status"), "baseline_width_mm": bw_mm, "baseline_thickness_mm": bt_mm})
            for c in cases:
                if c.get("solved") is not True:
                    continue
                if abs(float(c["width_mm"]) - bw_mm) > 1e-9 or abs(float(c["thickness_mm"]) - bt_mm) > 1e-9:
                    continue
                key = f"{_num_label(float(c['frequency_khz']))}_khz"
                ref = (bdata.get("one_d_references") or {}).get(key)
                if ref is None:
                    continue
                r_base = float(ref["r_ac_femm_ohm"])
                overlap.append(
                    {
                        "case_id": c["case_id"],
                        "frequency_khz": float(c["frequency_khz"]),
                        "r_ac_scan_ohm": float(c["r_ac_ohm"]),
                        "r_ac_baseline_ohm": r_base,
                        "rel_diff": float((float(c["r_ac_ohm"]) - r_base) / r_base),
                        "scan_mesh_copper_mm": float(c["mesh_copper_mm"]),
                        "baseline_mesh_copper_mm": float(bspec["mesh_copper_m"]) * 1e3,
                    }
                )
        except Exception as exc:  # baseline parse issues never invalidate the scan; record them
            binfo["error"] = f"{type(exc).__name__}: {exc}"
    meta["baseline_v013_reference"].update(
        {
            "sha256_after": base_json_sha_after,
            "md_sha256_after": base_md_sha_after,
            "unchanged": bool(
                base_json_sha_before is not None
                and base_json_sha_before == base_json_sha_after
                and base_md_sha_before == base_md_sha_after
            ),
            "overlap_check": {
                "available": bool(overlap),
                "note": "same (w, t) as the V0.1.3 baseline, re-solved here with the scan's 0.02 mm copper mesh (baseline used 0.015 mm); a small difference is expected and this is a sanity check, not a convergence proof",
                "cases": overlap,
                "max_abs_rel_diff": max((abs(o["rel_diff"]) for o in overlap), default=None),
            },
            **binfo,
        }
    )
    # summary carries baseline overlap compactly too
    summary["baseline_v013_overlap"] = {
        "unchanged": meta["baseline_v013_reference"]["unchanged"],
        "cases": overlap,
        "max_abs_rel_diff": meta["baseline_v013_reference"]["overlap_check"]["max_abs_rel_diff"],
    }

    result["timings_s"] = {
        "session_enter_s": float(session_enter_s),
        "cases_phase_s": float(cases_phase_s),
        "total_s": float(time.perf_counter() - t_all),
    }
    meta["timings_s"] = dict(result["timings_s"])
    meta["timestamps_utc"]["finished"] = datetime.now(timezone.utc).isoformat()
    meta["timestamps_utc"]["elapsed_s"] = float(time.perf_counter() - t_all)

    if write_artifacts:
        result["artifacts_written"] = {"json": str(out_file), "md": str(md_file)}
        _write_outputs(result, out_file, md_file)
    return result


def _fmt_range(rng: Mapping[str, Any] | None, *, pct: bool = False, with_cases: bool = False) -> str:
    if not rng:
        return "-"
    if pct:
        text = f"{rng['min'] * 100:+.2f}% .. {rng['max'] * 100:+.2f}%"
    else:
        text = f"{rng['min']:.4f} - {rng['max']:.4f}"
    if with_cases:
        text += f" ({rng['min_case']} / {rng['max_case']})"
    return text


def _summary_freq_keys(summary: Mapping[str, Any]) -> list[str]:
    keys = list((summary.get("r_ac_over_r_dc", {}).get("by_frequency_khz") or {}).keys())
    return sorted(keys, key=lambda k: float(k))


def render_markdown(result: Mapping[str, Any], *, json_path: str | Path | None = None) -> str:
    """Short human-readable summary generated strictly from the result dictionary."""
    meta = result["metadata"]
    summary = result["summary"]
    cases = result["cases"]
    grid = meta["grid"]
    raw = result["raw_cleanup"]
    timings = result.get("timings_s", {})
    fkeys = _summary_freq_keys(summary)
    lines: list[str] = []
    lines.append("# FEMM 2-D 交流单铜箔参数扫描（foil_scan_v014，L2）")
    lines.append("")
    lines.append(f"- **状态：`{result['status']}`** — {result['status_rationale']}")
    lines.append(
        f"- 生成时间（UTC）：`{meta['timestamps_utc']['finished']}`；总耗时 {meta['timestamps_utc']['elapsed_s']:.1f} s"
        f"（case 求解阶段 {timings.get('cases_phase_s', 0.0):.1f} s；会话/锁等待及 FEMM 启动 {timings.get('session_enter_s', 0.0):.1f} s）"
    )
    solver = meta["solver"]
    lines.append(
        f"- 求解器：{solver['name']}；pyfemm `{solver.get('pyfemm_version')}`；每个 case 调用真实 "
        f"`ac_probe.simulate_ac_foil_case`（单个 `FemmSession` 内置跨进程锁）"
    )
    lines.append(
        "- 口径：2-D planar 时谐磁问题（`newdocument(0)` + `mi_*`/`mo_*`），含涡流；单根孤立铜箔截面、外侧 `A = 0`；"
        "**L2 研究扫描数据，用于后续与 Dowell/1-D/Maxwell 对照，不是生产 AC 适配器、不是代理模型训练集、不是 3-D、不是硬件发布（NOT_RELEASED）**"
    )
    if json_path is not None:
        lines.append("- 数据：`foil_scan_v014.json`（同目录）；本文件由 `scripts/run_femm_ac_foil_scan.py` 根据该 JSON 自动生成")
    else:
        lines.append("- 数据：`foil_scan_v014.json`（同目录）；本文件由 `scripts/run_femm_ac_foil_scan.py` 根据该 JSON 自动生成")
    lines.append("")
    lines.append("## 扫描网格与模型设置")
    lines.append("")
    req = grid["requested"]
    lines.append(
        f"- 请求网格：w ∈ {{{', '.join(f'{v:g}' for v in req['widths_mm'])}}} mm × t ∈ {{{', '.join(f'{v:g}' for v in req['thicknesses_mm'])}}} mm × "
        f"f ∈ {{{', '.join(f'{v:g}' for v in req['frequencies_khz'])}}} kHz，共 {req['n_cases_planned']} 个 case"
    )
    lines.append(
        f"- 实际记录：{summary['cases_recorded']}/{req['n_cases_planned']}（求解成功 {summary['cases_solved']}，跳过 {len(grid['skipped_cases'])}）；"
        f"选择规则：{grid['selection']}"
    )
    if grid.get("reduction_note"):
        lines.append(f"- 缩减说明：{grid['reduction_note']}")
    lines.append(f"- 计划顺序：{grid['plan_order']}")
    ms = meta["model"]
    mat = ms["material"]
    geo = ms["geometry"]
    lines.append(
        f"- 几何：铜箔 w × t（x × y）居中于 {2 * geo['air_box_half_x_mm']:g} mm × {2 * geo['air_box_half_y_mm']:g} mm 空气盒；"
        f"depth = {geo['depth_m']:g} m；外边界 A = 0"
    )
    lines.append(
        f"- 材料/激励：ρ = {mat['rho_ohm_m']:g} Ω·m（{mat['temperature_c']:g} °C 固定值，无热求解）→ σ = {mat['sigma_ms_per_m']:.4f} MS/m；"
        f"μr = {mat['mu_r']:g}；串联单匝、峰值电流 {ms['excitation']['current_peak_a']:g} A；R_dc 取 0 Hz 解析式 ρ·depth/(w·t)"
    )
    lines.append(
        f"- 网格：铜箔块固定 {ms['mesh']['copper_block_mesh_mm']:g} mm，空气 {ms['mesh']['air_mesh_mm']:g} mm；"
        f"精度 {ms['solver_settings']['precision']:g}，最小角 {ms['solver_settings']['min_angle_deg']:g}°，acsolver={ms['solver_settings']['acsolver']}"
    )
    lines.append("")
    lines.append("## 汇总：R_ac/R_dc 范围")
    lines.append("")
    lines.append(f"- 全部已解 case：{_fmt_range(summary['r_ac_over_r_dc']['overall'])}（最小/最大 case 见 JSON）")
    for fk in fkeys:
        lines.append(f"- {fk} kHz：{_fmt_range(summary['r_ac_over_r_dc']['by_frequency_khz'].get(fk))}")
    lines.append("")
    for dim_key, dim_label in (("by_thickness_mm", "厚度 t (mm)"), ("by_width_mm", "宽度 w (mm)")):
        lines.append("| " + dim_label + " | " + " | ".join(f"{fk} kHz R_ac/R_dc 范围" for fk in fkeys) + " | 全部频率 |")
        lines.append("|---:|" + "---|" * len(fkeys) + "---|")
        for dim_val, entry in summary["r_ac_over_r_dc"][dim_key].items():
            cells = [_fmt_range(entry["by_frequency_khz"].get(fk)) for fk in fkeys]
            lines.append(f"| {dim_val} | " + " | ".join(cells) + f" | {_fmt_range(entry['overall'])} |")
        lines.append("")
    lines.append("## 与 1-D 参考的偏差")
    lines.append("")
    od = summary["one_d_deviation"]
    lines.append(f"- 定义：{od['definition']}")
    for od_key in ("vs_symmetric_slab", "vs_dowell_m1"):
        parts = [f"- {od[od_key]['formula']}：总体 {_fmt_range(od[od_key]['overall'], pct=True)}"]
        for fk in fkeys:
            parts.append(f"{fk} kHz {_fmt_range(od[od_key]['by_frequency_khz'].get(fk), pct=True)}")
        lines.append("；".join(parts))
    bt = od["between_1d_brackets"]
    lines.append(f"- 落在两个 1-D 参考之间的 case：{bt['count']}/{bt['total']}（信息性指标，不作门控）")
    lines.append(f"- 未落在区间内的 case：{', '.join(bt['cases_not_between']) or '无'}")
    lines.append("")
    lines.append("## 逐 case 结果")
    lines.append("")
    hdr = ["case", "w(mm)", "t(mm)", "f(kHz)", "节点/单元", "R_ac (Ω)", "R_ac/R_dc",
           "1D 对称", "Dowell m=1", "vs 对称", "vs Dowell", "KCL残差", "功率残差", "raw(B)"]
    if cases:
        lines.append("| " + " | ".join(hdr) + " |")
        lines.append("|---|" + "---:|" * (len(hdr) - 1))
    for c in cases:
        if c.get("solved") is not True:
            lines.append(f"| {c['case_id']} | {c['width_mm']:g} | {c['thickness_mm']:g} | {c['frequency_khz']:g} | FAILED: {_md_cell(c['error'])} |")
            continue
        o = c["one_d"]
        ch = c["checks"]
        rawb = sum(int(f["bytes"]) for f in c["raw_files"])
        row = [c["case_id"], f"{c['width_mm']:g}", f"{c['thickness_mm']:g}", f"{c['frequency_khz']:g}", f"{c['mesh']['nodes']}/{c['mesh']['elements']}"]
        row += [f"{c['r_ac_ohm']:.5g}", f"{c['r_ac_over_r_dc']:.4f}", f"{o['f_r_symmetric_slab']:.4f}", f"{o['f_r_dowell_m1']:.4f}"]
        row += [f"{o['rel_diff_vs_symmetric_slab']*100:+.2f}%", f"{o['rel_diff_vs_dowell_m1']*100:+.2f}%"]
        row += [f"{ch['kcl_current_residual_rel']:.1e}", f"{ch['power_identity_rel']:.1e}", str(rawb)]
        lines.append("| " + " | ".join(row) + " |")
    lines.append("")
    lines.append("## 校验与趋势")
    lines.append("")
    chk = summary["checks"]
    lim = chk["limits"]
    def _s(v):
        return "-" if v is None else f"{float(v):.2e}"
    lines.append(
        f"- 逐 case 门控：通过 {summary['cases_passed_checks']}/{summary['cases_recorded']}（已解 {summary['cases_solved']}）；"
        f"最大 KCL 电流残差 {_s(chk['max_kcl_current_residual_rel'])}（限值 {lim['kcl_current_rel']:g}），"
        f"最大块电流 KCL 残差 {_s(chk['max_kcl_block_current_residual_rel'])}（限值 {lim['kcl_block_current_rel']:g}），"
        f"最大功率恒等式残差 {_s(chk['max_power_identity_rel'])}（限值 {lim['power_identity_rel']:g}）"
    )
    tr = summary["trends"]
    fm = tr["frequency_monotonic"]
    lines.append(f"- 频率单调性（同 w、t 下 400 kHz 的 R_ac/R_dc > 100 kHz）：{fm['pairs_satisfied']}/{fm['pairs_checked']} 对满足，all_ok={fm['all_ok']}")
    wo = tr["width_ordering"]
    lines.append(
        f"- 宽度趋势（同 t、f 下越窄 R_ac/R_dc 不更小，容差 {wo['tolerance_rel']:g}）：{wo['pairs_ordered']}/{wo['pairs_checked']} 对满足，all_ok={wo['all_ok']}"
    )
    for f in wo.get("failing", []):
        lines.append(f"  - 未满足：t={f['thickness_mm']:g} mm, f={f['frequency_khz']:g} kHz, w={f['w_narrow_mm']:g} vs {f['w_wide_mm']:g} mm: {f['ratio_narrow']:.4f} vs {f['ratio_wide']:.4f}")
    wr = tr["wider_ordering"]
    lines.append(
        f"- 实际观测方向（同 t、f 下越宽 R_ac/R_dc 不更小，容差 {wr['tolerance_rel']:g}）：{wr['pairs_ordered']}/{wr['pairs_checked']} 对满足，all_ok={wr['all_ok']}"
    )
    if not wo["all_ok"] and wr["all_ok"]:
        lines.append(
            "  - 解读：预先假设“越窄边缘拥挤越大”与本模型真实 FEMM 数据相反；固定厚度下，孤立铜箔的 2-D 场使 R_ac/R_dc 随宽度增大而增大"
            "（宽箔更接近单侧 Dowell m=1，窄箔更接近双面对称 1-D 平板）。1-D 对称解对应沿宽度均匀的反向表面场，孤立 2-D 铜箔沿宽度存在边缘拥挤，"
            "因此不能把 1-D 当作 2-D 真值；该趋势只适用于本扫描的孤立铜箔模型。"
        )
    msh = summary["mesh"]
    lines.append(f"- 网格规模：节点 {msh['nodes_min']}–{msh['nodes_max']}，单元 {msh['elements_min']}–{msh['elements_max']}（{msh['cases']} 个已解 case）")
    bref = meta["baseline_v013_reference"]
    ov = bref.get("overlap_check") or {}
    lines.append(
        f"- V0.1.3 基准 `ac_magnetics_probe.json/.md` 只读未改动：unchanged={bref['unchanged']}（sha256 前后记录于 JSON）；"
        f"重叠点（同 w、t，基准铜网格与本次不同）max |rel diff| = {_s(ov.get('max_abs_rel_diff'))}"
    )
    for oc in ov.get("cases", []):
        lines.append(f"  - {oc['case_id']}：扫描 {oc['r_ac_scan_ohm']:.6g} Ω vs 基准 {oc['r_ac_baseline_ohm']:.6g} Ω，差 {oc['rel_diff']*100:+.2f}%")
    lines.append("")
    lines.append("## 原始文件与清理")
    lines.append("")
    lines.append(
        f"- 临时目录 `{raw['temp_root']}`（运行子目录 `{Path(raw['run_dir']).name}`）：{raw['file_count']} 个 .fem/.ans 文件，"
        f"共 {raw['total_bytes']} 字节（{raw['total_bytes'] / (1024 * 1024):.2f} MiB）；全部删除：`{raw['all_deleted']}`；"
        f"运行目录仍存在：`{raw['run_dir_exists_after_cleanup']}`；临时根目录已删除：`{raw['temp_root_removed']}`；"
        f"临时根目录仍存在：`{raw['temp_dir_exists_after_cleanup']}`"
    )
    lines.append("- 每个 case 的 `.fem/.ans` 文件名、字节数、SHA-256 与删除标记见 JSON 的 `cases[].raw_files` 及 `raw_cleanup.files`。")
    if result.get("errors"):
        lines.append("")
        lines.append("## 错误记录")
        lines.append("")
        for e in result["errors"]:
            lines.append(f"- stage=`{e['stage']}` case=`{e['case_id']}`: {e['message']}")
    lines.append("")
    lines.append("## 局限与边界")
    lines.append("")
    for lim in summary.get("limitations", []):
        lines.append(f"- {lim}")
    lines.append("")
    return "\n".join(lines)


def _parse_floats(text: str, name: str) -> tuple[float, ...]:
    try:
        vals = tuple(float(x.strip()) for x in str(text).split(",") if x.strip())
    except ValueError as exc:
        raise ValueError(f"{name}: {exc}") from exc
    if not vals:
        raise ValueError(f"{name} must not be empty")
    return vals


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compact real-FEMM 2-D AC single-foil parametric scan (18 cases by default).")
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--md", default=str(DEFAULT_MD))
    parser.add_argument("--tmp-dir", default=str(DEFAULT_TEMP_ROOT))
    parser.add_argument("--widths-mm", default="5,10,20")
    parser.add_argument("--thicknesses-mm", default="0.1,0.35,0.5")
    parser.add_argument("--freqs-khz", default="100,400")
    parser.add_argument("--mesh-mm", type=float, default=0.02)
    parser.add_argument("--time-budget-s", type=float, default=240.0, help="case-phase budget in seconds (<=0 disables)")
    parser.add_argument("--no-write", action="store_true", help="run without writing JSON/MD artifacts")
    args = parser.parse_args(argv)
    budget = None if args.time_budget_s <= 0 else float(args.time_budget_s)
    try:
        cfg = FoilScanConfig(
            widths_mm=_parse_floats(args.widths_mm, "--widths-mm"),
            thicknesses_mm=_parse_floats(args.thicknesses_mm, "--thicknesses-mm"),
            frequencies_khz=_parse_floats(args.freqs_khz, "--freqs-khz"),
            mesh_copper_mm=float(args.mesh_mm),
            time_budget_s=budget,
        )
    except ValueError as exc:
        print(f"invalid scan configuration: {exc}", file=sys.stderr)
        return 2
    res = run_foil_scan(cfg, out_path=args.out, md_path=args.md, temp_root=args.tmp_dir, write_artifacts=not args.no_write)
    raw = res["raw_cleanup"]
    out_info = {"json": args.out, "json_bytes": None, "md": args.md, "md_bytes": None}
    if not args.no_write:
        out_info["json_bytes"] = Path(args.out).stat().st_size if Path(args.out).exists() else None
        out_info["md_bytes"] = Path(args.md).stat().st_size if Path(args.md).exists() else None
    print(
        json.dumps(
            {
                "status": res["status"],
                "cases_recorded": len(res["cases"]),
                "cases_solved": res["summary"]["cases_solved"],
                "cases_passed": res["summary"]["cases_passed_checks"],
                "skipped": len(res["metadata"]["grid"]["skipped_cases"]),
                "reduced_to_12_representative_cases": res["metadata"]["grid"]["reduced_to_12_representative_cases"],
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



