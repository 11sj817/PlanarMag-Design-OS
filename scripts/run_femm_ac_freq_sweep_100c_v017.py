#!/usr/bin/env python
"""Compact real-FEMM 2-D AC frequency sweep of isolated copper foils at 100 degC isothermal (V0.1.7).

What this script does
---------------------
Widens the V0.1.6 temperature/frequency sensitivity study (which only had 100/400 kHz) to a
full frequency curve at ONE fixed isothermal copper temperature of 100 degC::

    rho(T) = rho20 * (1 + alpha20 * (T - 20 degC))
    rho20  = 1.724e-8 ohm*m       (planarmag.core.constants.COPPER_RHO_20_OHM_M)
    alpha20 = 3.93e-3 /K          (planarmag.core.constants.COPPER_ALPHA_20_PER_K)
    rho(100 degC) = 2.2660256e-8 ohm*m (factor 1.3144 vs 20 degC)

``rho(100)`` is obtained by calling ``planarmag.analytical.conductor.copper_resistivity(100)``
unchanged and is fed to ``FemmAcFoilSpec.rho_ohm_m``; ``simulate_ac_foil_case`` then passes
``Cduct = 1/rho/1e6`` (MS/m) to ``mi_addmaterial``.  Every case is a real FEMM 4.2 planar
time-harmonic magnetics solve (``newdocument(0)``, eddy currents included) reusing the
validated V0.1.3/V0.1.4 probe path - no surrogate, no fabricated numbers.

Default grid
------------
Two representative cross-sections ``(w, t) = (10, 0.5) mm`` and ``(5, 0.1) mm`` at fixed
``100 degC`` x seven frequencies ``{25, 50, 100, 200, 400, 800, 1000} kHz`` = 14 primary solves.
Two optional mesh-noise solves (``0.015 mm`` vs the primary ``0.02 mm`` copper mesh, both sections
at 100 degC / 400 kHz, the same pair as V0.1.6) are appended (16 planned solves).  The primary
grid is always planned first; before each case the elapsed case-phase wall time (measured after
the FEMM session is acquired so lock waiting is reported separately) is compared with
``--time-budget-s`` (default 240 s).  If exhausted, remaining cases are recorded in
``metadata.grid.skipped_cases`` and never dropped silently.

Lock / raw files
----------------
All cases share ONE ``FemmSession`` context so the built-in cross-process file lock
(``D:\\Temp\\19863\\opencode\\femm.lock``) is held for the whole scan and never acquired
manually here.  Raw ``.fem/.ans`` files go to
``D:\\Temp\\19863\\opencode\\femm_ac_freq100c_tmp``, are SHA-256 hashed and size-recorded per
case, then deleted; only the compact manifest survives in the JSON.  The run directory and the
temporary root are confirmed absent after cleanup.

Outputs
-------
``artifacts/data_factory/femm_ac_probe/freq_sweep_100c_v017.json`` (< 300 KB) and
``freq_sweep_100c_v017.md``.  ``temperature_sweep_v016.json/.md`` and ``foil_scan_v014.json/.md``
are read-only references: their SHA-256 is recorded before/after.  The 100 degC / 100 kHz and
400 kHz primary cases (and the 0.015 mm mesh-noise cases) are compared with v016; the
100 -> 400 kHz trend shape at the same two sections is compared with the v014 20 degC scan.

Scope / honesty
---------------
L2_FEMM_2D_AC single-foil 100 degC isothermal frequency sweep study only.  Temperature enters
only as a uniform, isothermal linear resistivity rho(T): no self-heating, no thermal network, no
temperature gradients, no core / proximity / vias / 3-D, no experiment.  NOT a production AC
adapter, NOT surrogate training data, NOT_RELEASED for hardware.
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
from typing import Any, Callable, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.analytical.conductor import copper_resistivity  # noqa: E402
from planarmag.core.constants import (  # noqa: E402
    COPPER_ALPHA_20_PER_K,
    COPPER_RHO_20_OHM_M,
    REFERENCE_TEMP_C,
)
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
STUDY_ID = "femm_ac_freq_sweep_100c_v017"
KIND = "compact_frequency_sweep_femm_2d_planar_ac_magnetics_single_foil_100c_isothermal"
STATUS_VERIFIED = "VERIFIED_LIVE_AC"
STATUS_PARTIAL = "PARTIAL_LIVE_AC"
STATUS_FAILED = "FAILED"
STATUS_UNVERIFIED = "UNVERIFIED"
ALLOWED_STATUSES = (STATUS_VERIFIED, STATUS_PARTIAL, STATUS_FAILED, STATUS_UNVERIFIED)
FIXED_TEMPERATURE_C = 100.0
FIXED_RHO_100C_OHM_M = COPPER_RHO_20_OHM_M * (1.0 + COPPER_ALPHA_20_PER_K * (FIXED_TEMPERATURE_C - REFERENCE_TEMP_C))

ARTIFACT_DIR = ROOT / "artifacts" / "data_factory" / "femm_ac_probe"
DEFAULT_OUT = ARTIFACT_DIR / "freq_sweep_100c_v017.json"
DEFAULT_MD = ARTIFACT_DIR / "freq_sweep_100c_v017.md"
DEFAULT_TEMP_ROOT = Path(r"D:\Temp\19863\opencode\femm_ac_freq100c_tmp")
V016_JSON = ARTIFACT_DIR / "temperature_sweep_v016.json"
V016_MD = ARTIFACT_DIR / "temperature_sweep_v016.md"
V014_JSON = ARTIFACT_DIR / "foil_scan_v014.json"
V014_MD = ARTIFACT_DIR / "foil_scan_v014.md"
MAX_JSON_BYTES = 300 * 1024
MAX_MD_BYTES = 64 * 1024

# Gating tolerances, identical to run_femm_ac_foil_scan.py / run_femm_ac_temperature_v016.py
KCL_LIMIT = 1e-5
BLOCK_KCL_LIMIT = 1e-5
POWER_LIMIT = 1e-5
# Reporting-only tolerance for the two-mesh noise indication (not gating)
MESH_NOISE_TOL = 0.01
# Reporting-only tolerance for the 100 degC / 100 & 400 kHz vs v016 reproduction check
V016_CONSISTENCY_TOL = 0.005

ONE_D_DEFINITION = (
    "signed relative difference (f_r_femm_2d - f_r_1d) / f_r_1d, with f_r = R_ac / R_dc(100 degC); "
    "symmetric double-sided slab Re[(z/2)*coth(z/2)], one-sided Dowell m=1 Re[z*coth(z)], "
    "z=(1+j)*t/delta, delta=sqrt(rho(100 degC)/(pi*f*mu0*mu_r))"
)
RHO_FORMULA = "rho(T) = rho20 * (1 + alpha20_per_k * (T - 20 degC))"

DEFAULT_SECTIONS_MM: tuple[tuple[float, float], ...] = ((10.0, 0.5), (5.0, 0.1))
DEFAULT_FREQUENCIES_KHZ: tuple[float, ...] = (25.0, 50.0, 100.0, 200.0, 400.0, 800.0, 1000.0)
V016_OVERLAP_FREQUENCIES_KHZ: tuple[float, ...] = (100.0, 400.0)


def rho_for_temperature(
    temperature_c: float,
    *,
    rho_20_ohm_m: float = COPPER_RHO_20_OHM_M,
    alpha_20_per_k: float = COPPER_ALPHA_20_PER_K,
) -> float:
    """Copper resistivity at temperature_c via the existing repo function (L0).

    Delegates to ``planarmag.analytical.conductor.copper_resistivity`` so the linear model
    ``rho(T) = rho20 * (1 + alpha20 * (T - 20))`` and its input validation are reused unchanged.
    """
    return float(copper_resistivity(temperature_c, rho20_ohm_m=rho_20_ohm_m, alpha20_per_k=alpha_20_per_k))


@dataclass(frozen=True)
class FreqSweepStudyConfig:
    """Grid, fixed 100 degC temperature model, mesh and shared solver settings of V0.1.7."""

    sections_mm: tuple[tuple[float, float], ...] = DEFAULT_SECTIONS_MM
    temperature_c: float = FIXED_TEMPERATURE_C
    frequencies_khz: tuple[float, ...] = DEFAULT_FREQUENCIES_KHZ
    mesh_copper_mm: float = 0.02
    mesh_noise_copper_mm: float = 0.015
    mesh_noise_frequency_khz: float = 400.0
    run_mesh_noise: bool = True
    mesh_air_mm: float = 0.5
    box_half_x_m: float = 15.0e-3
    box_half_y_m: float = 10.0e-3
    depth_m: float = 1.0
    current_peak_a: float = 1.0
    rho_20_ohm_m: float = COPPER_RHO_20_OHM_M
    alpha_20_per_k: float = COPPER_ALPHA_20_PER_K
    time_budget_s: float | None = 240.0

    def __post_init__(self) -> None:
        sections = tuple((float(w), float(t)) for w, t in self.sections_mm)
        if not sections:
            raise ValueError("sections_mm must contain at least one (width_mm, thickness_mm) pair")
        for w, t in sections:
            for name, v in (("width_mm", w), ("thickness_mm", t)):
                if not (isinstance(v, (int, float)) and math.isfinite(v) and v > 0):
                    raise ValueError(f"sections_mm {name} must be positive and finite, got {v!r}")
        if len(set(sections)) != len(sections):
            raise ValueError("sections_mm must not contain duplicates")

        T = self.temperature_c
        if isinstance(T, bool) or not isinstance(T, (int, float)) or not math.isfinite(T):
            raise ValueError(f"temperature_c must be finite, got {T!r}")
        if abs(float(T) - FIXED_TEMPERATURE_C) > 1e-9:
            raise ValueError(
                "this sweep fixes the isothermal temperature at 100 degC; temperature_c must be 100.0 "
                f"(got {T!r}) and no thermal solve is performed"
            )

        vals = self.frequencies_khz
        if not isinstance(vals, (tuple, list)) or len(vals) < 1:
            raise ValueError("frequencies_khz must contain at least one value")
        for v in vals:
            if isinstance(v, bool) or not (isinstance(v, (int, float)) and math.isfinite(v) and v > 0):
                raise ValueError(f"frequencies_khz values must be positive and finite, got {v!r}")
        if len(set(float(v) for v in vals)) != len(vals):
            raise ValueError("frequencies_khz must not contain duplicates")

        for name in (
            "mesh_copper_mm",
            "mesh_noise_copper_mm",
            "mesh_noise_frequency_khz",
            "mesh_air_mm",
            "box_half_x_m",
            "box_half_y_m",
            "depth_m",
            "current_peak_a",
            "rho_20_ohm_m",
            "alpha_20_per_k",
        ):
            v = getattr(self, name)
            if isinstance(v, bool) or not (isinstance(v, (int, float)) and math.isfinite(v) and v > 0):
                raise ValueError(f"{name} must be positive and finite, got {v!r}")
        if not isinstance(self.run_mesh_noise, bool):
            raise ValueError(f"run_mesh_noise must be bool, got {self.run_mesh_noise!r}")
        if self.time_budget_s is not None:
            if not (isinstance(self.time_budget_s, (int, float)) and math.isfinite(self.time_budget_s) and self.time_budget_s > 0):
                raise ValueError(f"time_budget_s must be positive and finite or None, got {self.time_budget_s!r}")

        # Validate the fixed temperature against the reused linear resistivity model.
        rho_for_temperature(float(T), rho_20_ohm_m=self.rho_20_ohm_m, alpha_20_per_k=self.alpha_20_per_k)

        min_t_m = min(t for _, t in sections) * 1e-3
        if self.mesh_copper_mm * 1e-3 > min_t_m:
            raise ValueError("copper mesh size must not exceed the smallest foil thickness")
        if self.mesh_noise_copper_mm * 1e-3 > min_t_m:
            raise ValueError("mesh-noise copper mesh size must not exceed the smallest foil thickness")
        if self.run_mesh_noise and abs(float(self.mesh_noise_copper_mm) - float(self.mesh_copper_mm)) <= 1e-12:
            raise ValueError("mesh_noise_copper_mm must differ from mesh_copper_mm when run_mesh_noise is True")
        if self.box_half_x_m <= 0.5 * max(w for w, _ in sections) * 1e-3 + 1e-4:
            raise ValueError("air box half-width too small: need at least 0.1 mm clearance beside the widest foil")
        if self.box_half_y_m <= 0.5 * max(t for _, t in sections) * 1e-3 + 1e-4:
            raise ValueError("air box half-height too small: need at least 0.1 mm clearance above/below the thickest foil")

    def to_metadata(self) -> dict[str, Any]:
        return {
            "sections_mm": [[float(w), float(t)] for w, t in self.sections_mm],
            "temperature_c": float(self.temperature_c),
            "frequencies_khz": sorted(float(v) for v in self.frequencies_khz),
            "mesh_copper_mm": float(self.mesh_copper_mm),
            "mesh_noise_copper_mm": float(self.mesh_noise_copper_mm),
            "mesh_noise_frequency_khz": float(self.mesh_noise_frequency_khz),
            "run_mesh_noise": bool(self.run_mesh_noise),
            "mesh_air_mm": float(self.mesh_air_mm),
            "box_half_x_mm": float(self.box_half_x_m * 1e3),
            "box_half_y_mm": float(self.box_half_y_m * 1e3),
            "box_width_mm": float(self.box_half_x_m * 2e3),
            "box_height_mm": float(self.box_half_y_m * 2e3),
            "depth_m": float(self.depth_m),
            "depth_mm": float(self.depth_m * 1e3),
            "current_peak_a": float(self.current_peak_a),
            "rho_20_ohm_m": float(self.rho_20_ohm_m),
            "alpha_20_per_k": float(self.alpha_20_per_k),
            "reference_temp_c": float(REFERENCE_TEMP_C),
            "time_budget_s": None if self.time_budget_s is None else float(self.time_budget_s),
        }


# ---------------------------------------------------------------------------
# Pure helpers (unit-testable without FEMM)
# ---------------------------------------------------------------------------


def _num_tag(value: float) -> str:
    """Compact ASCII number tag: 0.1 -> '0p1', 0.015 -> '0p015', 100 -> '100'."""
    text = f"{float(value):g}"
    return text.replace("-", "m").replace("+", "").replace(".", "p")


def _num_label(value: float) -> str:
    return f"{float(value):g}"


def section_id_for(width_mm: float, thickness_mm: float) -> str:
    """Deterministic section id, e.g. w10mm_t0p5mm."""
    sid = f"w{_num_tag(width_mm)}mm_t{_num_tag(thickness_mm)}mm"
    if _safe_tag(sid) != sid:
        raise ValueError(f"section id {sid!r} is not ASCII alphanumeric/._-")
    return sid


def case_id_for(
    width_mm: float,
    thickness_mm: float,
    frequency_khz: float,
    temperature_c: float = FIXED_TEMPERATURE_C,
    *,
    mesh_copper_mm: float | None = None,
    base_mesh_mm: float | None = None,
) -> str:
    """Deterministic ASCII case id, e.g. w10mm_t0p5mm_f100khz_T100C (plus _mesh0p015mm if mesh differs)."""
    cid = (
        f"w{_num_tag(width_mm)}mm_t{_num_tag(thickness_mm)}mm_f{_num_tag(frequency_khz)}khz"
        f"_T{_num_tag(temperature_c)}C"
    )
    if mesh_copper_mm is not None and base_mesh_mm is not None and abs(float(mesh_copper_mm) - float(base_mesh_mm)) > 1e-12:
        cid += f"_mesh{_num_tag(mesh_copper_mm)}mm"
    if _safe_tag(cid) != cid:
        raise ValueError(f"case id {cid!r} is not ASCII alphanumeric/._-")
    return cid


def plan_cases(cfg: FreqSweepStudyConfig) -> list[dict[str, Any]]:
    """All planned solves: primary frequency grid first (ascending f per section), mesh-noise cases last."""
    plan: list[dict[str, Any]] = []
    T = float(cfg.temperature_c)
    freqs = sorted(float(v) for v in cfg.frequencies_khz)
    for w_mm, t_mm in cfg.sections_mm:
        w, t = float(w_mm), float(t_mm)
        sid = section_id_for(w, t)
        for f_khz in freqs:
            f = float(f_khz)
            plan.append(
                {
                    "case_id": case_id_for(w, t, f, T),
                    "group": "grid",
                    "primary": True,
                    "section_id": sid,
                    "width_mm": w,
                    "thickness_mm": t,
                    "width_m": w * 1e-3,
                    "thickness_m": t * 1e-3,
                    "frequency_khz": f,
                    "frequency_hz": f * 1e3,
                    "temperature_c": T,
                    "mesh_copper_mm": float(cfg.mesh_copper_mm),
                    "rho_20_ohm_m": float(cfg.rho_20_ohm_m),
                    "alpha_20_per_k": float(cfg.alpha_20_per_k),
                }
            )
    if cfg.run_mesh_noise:
        f = float(cfg.mesh_noise_frequency_khz)
        for w_mm, t_mm in cfg.sections_mm:
            w, t = float(w_mm), float(t_mm)
            sid = section_id_for(w, t)
            plan.append(
                {
                    "case_id": case_id_for(
                        w,
                        t,
                        f,
                        T,
                        mesh_copper_mm=float(cfg.mesh_noise_copper_mm),
                        base_mesh_mm=float(cfg.mesh_copper_mm),
                    ),
                    "group": "mesh_noise",
                    "primary": False,
                    "section_id": sid,
                    "width_mm": w,
                    "thickness_mm": t,
                    "width_m": w * 1e-3,
                    "thickness_m": t * 1e-3,
                    "frequency_khz": f,
                    "frequency_hz": f * 1e3,
                    "temperature_c": T,
                    "mesh_copper_mm": float(cfg.mesh_noise_copper_mm),
                    "rho_20_ohm_m": float(cfg.rho_20_ohm_m),
                    "alpha_20_per_k": float(cfg.alpha_20_per_k),
                }
            )
    ids = [p["case_id"] for p in plan]
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate case ids in study plan")
    return plan


def spec_for_case(cfg: FreqSweepStudyConfig, entry: Mapping[str, Any]) -> FemmAcFoilSpec:
    """Build the FemmAcFoilSpec for one case, with rho(100 degC) from copper_resistivity."""
    rho_t = rho_for_temperature(
        float(entry["temperature_c"]),
        rho_20_ohm_m=float(entry.get("rho_20_ohm_m", cfg.rho_20_ohm_m)),
        alpha_20_per_k=float(entry.get("alpha_20_per_k", cfg.alpha_20_per_k)),
    )
    mesh_m = float(entry.get("mesh_copper_mm", cfg.mesh_copper_mm)) * 1e-3
    return FemmAcFoilSpec(
        spec_id=f"single_copper_foil_ac_freq_sweep_100c_{entry['case_id']}",
        width_m=float(entry["width_m"]),
        thickness_m=float(entry["thickness_m"]),
        depth_m=float(cfg.depth_m),
        box_half_x_m=float(cfg.box_half_x_m),
        box_half_y_m=float(cfg.box_half_y_m),
        mesh_copper_m=mesh_m,
        mesh_copper_coarse_m=mesh_m,
        mesh_air_m=float(cfg.mesh_air_mm) * 1e-3,
        rho_ohm_m=rho_t,
        mu_r=1.0,
        current_peak_a=float(cfg.current_peak_a),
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
    block_resistive_loss_w: float,
    expected_power_from_circuit_w: float,
    kcl_current_residual_rel: float,
    kcl_block_current_residual_rel: float,
    power_identity_rel: float,
    kcl_limit: float = KCL_LIMIT,
    block_kcl_limit: float = BLOCK_KCL_LIMIT,
    power_limit: float = POWER_LIMIT,
) -> dict[str, Any]:
    """Per-case gating checks (pure): finiteness/positivity, R_ac >= R_dc, non-negativity, KCL, power identity."""
    vals = (
        r_ac_ohm,
        r_dc_ohm,
        x_ohm,
        block_resistive_loss_w,
        expected_power_from_circuit_w,
        kcl_current_residual_rel,
        kcl_block_current_residual_rel,
        power_identity_rel,
    )
    finite = all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in vals)
    finite_positive = bool(finite and r_ac_ohm > 0 and r_dc_ohm > 0)
    r_ac_ge_r_dc = bool(finite and r_ac_ohm >= r_dc_ohm)
    loss_nonnegative = bool(finite and block_resistive_loss_w >= 0.0 and expected_power_from_circuit_w >= 0.0 and x_ohm >= 0.0)
    kcl_current_ok = bool(finite and 0 <= kcl_current_residual_rel <= kcl_limit)
    kcl_block_ok = bool(finite and 0 <= kcl_block_current_residual_rel <= block_kcl_limit)
    power_ok = bool(finite and 0 <= power_identity_rel <= power_limit)
    return {
        "finite_positive": finite_positive,
        "r_ac_ge_r_dc": r_ac_ge_r_dc,
        "loss_nonnegative": loss_nonnegative,
        "kcl_current_ok": kcl_current_ok,
        "kcl_block_current_ok": kcl_block_ok,
        "power_identity_ok": power_ok,
        "passed": bool(
            finite_positive
            and r_ac_ge_r_dc
            and loss_nonnegative
            and kcl_current_ok
            and kcl_block_ok
            and power_ok
        ),
    }


def build_case_record(entry: Mapping[str, Any], rec: Mapping[str, Any], spec: FemmAcFoilSpec) -> dict[str, Any]:
    """Compact study case record derived from one real simulate_ac_foil_case() result (pure)."""
    freq = float(entry["frequency_hz"])
    temp = float(entry["temperature_c"])
    r_dc = float(spec.r_dc_analytic_ohm)
    r_ac = float(rec["impedance"]["re_ohm"])
    x = float(rec["impedance"]["im_ohm"])
    z = complex(r_ac, x)
    f_r_femm = r_ac / r_dc
    ref = ac_reference_factors(spec, freq)
    dev = one_d_deviations(f_r_femm, ref["f_r_symmetric_slab"], ref["f_r_dowell_m1"])
    cur = rec["circuit"]["current"]
    vol = rec["circuit"]["voltage"]
    flux = rec["circuit"]["flux_linkage"]
    current = complex(cur["re"], cur["im"])
    voltage = complex(vol["re"], vol["im"])
    bcur = rec["losses"]["total_current_block_integral"]
    block_current = complex(bcur["re"], bcur["im"])
    kcl_block = abs(block_current - current) / max(abs(current), 1e-300)
    kcl_cur = float(rec["checks"]["current_residual_rel"])
    power_rel = float(rec["checks"]["power_identity_rel"])
    block_loss = float(rec["losses"]["resistive_loss_block_integral_w"])
    expected_p = float(rec["losses"]["expected_power_from_circuit_w"])
    checks = evaluate_case_checks(
        r_ac_ohm=r_ac,
        r_dc_ohm=r_dc,
        x_ohm=x,
        block_resistive_loss_w=block_loss,
        expected_power_from_circuit_w=expected_p,
        kcl_current_residual_rel=kcl_cur,
        kcl_block_current_residual_rel=kcl_block,
        power_identity_rel=power_rel,
    )
    rho_t = float(spec.rho_ohm_m)
    rho20 = float(entry.get("rho_20_ohm_m", COPPER_RHO_20_OHM_M))
    width_mm = float(entry["width_mm"])
    thickness_mm = float(entry["thickness_mm"])
    return {
        "case_id": str(entry["case_id"]),
        "group": str(entry.get("group", "grid")),
        "primary": bool(entry.get("primary", True)),
        "section_id": str(entry.get("section_id") or section_id_for(width_mm, thickness_mm)),
        "width_mm": width_mm,
        "thickness_mm": thickness_mm,
        "width_m": float(entry["width_m"]),
        "thickness_m": float(entry["thickness_m"]),
        "frequency_khz": float(entry["frequency_khz"]),
        "frequency_hz": freq,
        "temperature_c": temp,
        "solved": True,
        "mesh_copper_mm": float(rec["mesh_copper_mm"]),
        "mesh_air_mm": float(rec["mesh_air_mm"]),
        "depth_mm": float(rec["depth_mm"]),
        "mesh": {"nodes": int(rec["mesh"]["nodes"]), "elements": int(rec["mesh"]["elements"])},
        "rho_ohm_m": rho_t,
        "rho_factor_vs_20c": rho_t / rho20,
        "sigma_ms_per_m": float(spec.sigma_ms_per_m),
        "skin_depth_m": float(ref["skin_depth_m"]),
        "penetration_ratio_delta": float(ref["penetration_ratio_delta"]),
        "r_dc_ohm": r_dc,
        "r_dc_basis": "analytic 0 Hz: rho(T)*depth/(w*t), rho(T)=rho20*(1+alpha20*(T-20))",
        "r_ac_ohm": r_ac,
        "x_ohm": x,
        "impedance": {
            "re_ohm": r_ac,
            "im_ohm": x,
            "magnitude_ohm": float(abs(z)),
            "phase_deg": float(math.degrees(cmath.phase(z))),
            "equivalent_inductance_from_X_h": float(x / (2.0 * math.pi * freq)) if freq > 0 else None,
        },
        "circuit": {
            "current": {"re": float(current.real), "im": float(current.imag)},
            "voltage": {"re": float(voltage.real), "im": float(voltage.imag)},
            "flux_linkage": {"re": float(flux["re"]), "im": float(flux["im"])},
        },
        "r_ac_over_r_dc": float(f_r_femm),
        "one_d": {
            "f_r_symmetric_slab": float(ref["f_r_symmetric_slab"]),
            "f_r_symmetric_slab_layer_solver": float(ref["f_r_symmetric_slab_layer_solver"]),
            "f_r_dowell_m1": float(ref["f_r_dowell_m1"]),
            "rel_diff_vs_symmetric_slab": float(dev["rel_diff_vs_symmetric_slab"]),
            "rel_diff_vs_dowell_m1": float(dev["rel_diff_vs_dowell_m1"]),
            "between_1d_brackets": bool(dev["between_1d_brackets"]),
            "r_ac_symmetric_slab_ohm": float(r_dc * ref["f_r_symmetric_slab"]),
            "r_ac_dowell_m1_ohm": float(r_dc * ref["f_r_dowell_m1"]),
        },
        "checks": {
            "kcl_current_residual_rel": kcl_cur,
            "kcl_block_current_residual_rel": float(kcl_block),
            "power_identity_rel": power_rel,
            "block_resistive_loss_w": block_loss,
            "expected_power_from_circuit_w": expected_p,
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
    """Recorded failed run (never silently dropped); numeric result fields stay null."""
    width_mm = float(entry["width_mm"])
    thickness_mm = float(entry["thickness_mm"])
    return {
        "case_id": str(entry["case_id"]),
        "group": str(entry.get("group", "grid")),
        "primary": bool(entry.get("primary", True)),
        "section_id": str(entry.get("section_id") or section_id_for(width_mm, thickness_mm)),
        "width_mm": width_mm,
        "thickness_mm": thickness_mm,
        "width_m": float(entry["width_m"]),
        "thickness_m": float(entry["thickness_m"]),
        "frequency_khz": float(entry["frequency_khz"]),
        "frequency_hz": float(entry["frequency_hz"]),
        "temperature_c": float(entry["temperature_c"]),
        "solved": False,
        "mesh_copper_mm": float(entry.get("mesh_copper_mm", 0.0)),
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


def compute_frequency_trends(cases: Sequence[Mapping[str, Any]], cfg: FreqSweepStudyConfig) -> dict[str, Any]:
    """Frequency trend aggregation over solved primary-grid cases at fixed 100 degC (pure)."""
    grid = [c for c in cases if c.get("solved") is True and c.get("group") == "grid"]
    freqs_cfg = sorted(float(f) for f in cfg.frequencies_khz)
    sections = [(float(w), float(t)) for w, t in cfg.sections_mm]
    T = float(cfg.temperature_c)

    def _rel(a: float, b: float) -> float:
        return (float(b) - float(a)) / float(a)

    by_section: dict[str, dict[str, Any]] = {}
    ac_pairs: list[dict[str, Any]] = []
    ratio_pairs: list[dict[str, Any]] = []
    growth_ac: list[tuple[float, str]] = []
    growth_ratio: list[tuple[float, str]] = []

    for w, t in sections:
        sid = section_id_for(w, t)
        pts = sorted(
            [
                c
                for c in grid
                if abs(float(c["width_mm"]) - w) <= 1e-9
                and abs(float(c["thickness_mm"]) - t) <= 1e-9
                and abs(float(c["temperature_c"]) - T) <= 1e-9
            ],
            key=lambda c: float(c["frequency_khz"]),
        )
        entry: dict[str, Any] = {
            "complete": bool(len(pts) == len(freqs_cfg)),
            "temperature_c": T,
            "frequencies_requested_khz": freqs_cfg,
            "frequencies_solved_khz": [float(c["frequency_khz"]) for c in pts],
            "points": [
                {
                    "case_id": str(c["case_id"]),
                    "frequency_khz": float(c["frequency_khz"]),
                    "rho_ohm_m": float(c["rho_ohm_m"]),
                    "skin_depth_m": float(c["skin_depth_m"]),
                    "penetration_ratio_delta": float(c["penetration_ratio_delta"]),
                    "r_dc_ohm": float(c["r_dc_ohm"]),
                    "r_ac_ohm": float(c["r_ac_ohm"]),
                    "x_ohm": float(c["x_ohm"]),
                    "r_ac_over_r_dc": float(c["r_ac_over_r_dc"]),
                    "f_r_symmetric_slab": float(c["one_d"]["f_r_symmetric_slab"]),
                    "f_r_dowell_m1": float(c["one_d"]["f_r_dowell_m1"]),
                    "rel_diff_vs_symmetric_slab": float(c["one_d"]["rel_diff_vs_symmetric_slab"]),
                    "rel_diff_vs_dowell_m1": float(c["one_d"]["rel_diff_vs_dowell_m1"]),
                    "between_1d_brackets": bool(c["one_d"]["between_1d_brackets"]),
                }
                for c in pts
            ],
        }
        if len(pts) >= 2:
            first, last = pts[0], pts[-1]
            key = f"{sid}@{_num_label(first['frequency_khz'])}->{_num_label(last['frequency_khz'])}khz"
            entry.update(
                {
                    "lowest_frequency_khz": float(first["frequency_khz"]),
                    "highest_frequency_khz": float(last["frequency_khz"]),
                    "r_ac_ratio_high_over_low": float(last["r_ac_ohm"]) / float(first["r_ac_ohm"]),
                    "r_ac_over_r_dc_ratio_high_over_low": float(last["r_ac_over_r_dc"]) / float(first["r_ac_over_r_dc"]),
                    "r_ac_rel_change_low_to_high": _rel(first["r_ac_ohm"], last["r_ac_ohm"]),
                    "r_ac_over_r_dc_rel_change_low_to_high": _rel(first["r_ac_over_r_dc"], last["r_ac_over_r_dc"]),
                    "f_r_symmetric_slab_rel_change_low_to_high": _rel(
                        first["one_d"]["f_r_symmetric_slab"], last["one_d"]["f_r_symmetric_slab"]
                    ),
                    "f_r_dowell_m1_rel_change_low_to_high": _rel(
                        first["one_d"]["f_r_dowell_m1"], last["one_d"]["f_r_dowell_m1"]
                    ),
                }
            )
            growth_ac.append((entry["r_ac_rel_change_low_to_high"], key))
            growth_ratio.append((entry["r_ac_over_r_dc_rel_change_low_to_high"], key))
        pair_list: list[dict[str, Any]] = []
        for lo_c, hi_c in zip(pts, pts[1:]):
            pair = {
                "section_id": sid,
                "f_low_khz": float(lo_c["frequency_khz"]),
                "f_high_khz": float(hi_c["frequency_khz"]),
                "r_ac_low_ohm": float(lo_c["r_ac_ohm"]),
                "r_ac_high_ohm": float(hi_c["r_ac_ohm"]),
                "ratio_low": float(lo_c["r_ac_over_r_dc"]),
                "ratio_high": float(hi_c["r_ac_over_r_dc"]),
                "r_ac_rel_change": _rel(lo_c["r_ac_ohm"], hi_c["r_ac_ohm"]),
                "ratio_rel_change": _rel(lo_c["r_ac_over_r_dc"], hi_c["r_ac_over_r_dc"]),
                "r_ac_ordered": bool(float(hi_c["r_ac_ohm"]) > float(lo_c["r_ac_ohm"])),
                "ratio_ordered": bool(float(hi_c["r_ac_over_r_dc"]) > float(lo_c["r_ac_over_r_dc"])),
            }
            pair_list.append(pair)
            ac_pairs.append({**pair, "ordered": pair["r_ac_ordered"]})
            ratio_pairs.append({**pair, "ordered": pair["ratio_ordered"]})
        entry["adjacent_pairs"] = pair_list
        by_section[sid] = entry

    def _pair_block(pairs: Sequence[Mapping[str, Any]], definition: str, *, gating: bool) -> dict[str, Any]:
        sat = sum(1 for p in pairs if p["ordered"])
        return {
            "definition": definition,
            "gating": bool(gating),
            "pairs_checked": len(pairs),
            "pairs_satisfied": sat,
            "all_ok": bool(sat == len(pairs)),
            "failing": [dict(p) for p in pairs if not p["ordered"]],
        }

    def _growth_block(items: Sequence[tuple[float, str]]) -> dict[str, Any] | None:
        if not items:
            return None
        lo = min(items, key=lambda t: (t[0], t[1]))
        hi = max(items, key=lambda t: (t[0], t[1]))
        return {"min": float(lo[0]), "max": float(hi[0]), "min_key": lo[1], "max_key": hi[1]}

    return {
        "definition": "adjacent-frequency pairs at fixed section and fixed 100 degC; relative change = (high - low) / low",
        "by_section": by_section,
        "r_ac_monotonic_increase": _pair_block(
            ac_pairs,
            "same section: R_ac(f_high) > R_ac(f_low) for every adjacent frequency pair",
            gating=True,
        ),
        "r_ac_over_r_dc_monotonic_increase": _pair_block(
            ratio_pairs,
            "same section: R_ac/R_dc(f_high) > R_ac/R_dc(f_low) for every adjacent frequency pair",
            gating=True,
        ),
        "r_ac_change_low_to_high_frequency": _growth_block(growth_ac),
        "r_ac_over_r_dc_change_low_to_high_frequency": _growth_block(growth_ratio),
    }


def mesh_noise_summary(cases: Sequence[Mapping[str, Any]], cfg: FreqSweepStudyConfig) -> dict[str, Any]:
    """Two-mesh noise indication at one (T, f) per section: base mesh vs finer mesh (pure, not gating)."""
    if not cfg.run_mesh_noise:
        return {"available": False, "reason": "run_mesh_noise disabled in configuration", "gating": False, "pairs": []}
    solved = [c for c in cases if c.get("solved") is True]
    t_n = float(cfg.temperature_c)
    f_n = float(cfg.mesh_noise_frequency_khz)
    pairs: list[dict[str, Any]] = []
    for w_mm, t_mm in cfg.sections_mm:
        w, t = float(w_mm), float(t_mm)
        sid = section_id_for(w, t)

        def _match(group: str) -> Mapping[str, Any] | None:
            for c in solved:
                if (
                    c.get("group") == group
                    and abs(float(c["width_mm"]) - w) <= 1e-9
                    and abs(float(c["thickness_mm"]) - t) <= 1e-9
                    and abs(float(c["temperature_c"]) - t_n) <= 1e-9
                    and abs(float(c["frequency_khz"]) - f_n) <= 1e-9
                ):
                    return c
            return None

        base = _match("grid")
        fine = _match("mesh_noise")
        rec: dict[str, Any] = {
            "section_id": sid,
            "width_mm": w,
            "thickness_mm": t,
            "temperature_c": t_n,
            "frequency_khz": f_n,
            "base_case_id": None if base is None else str(base["case_id"]),
            "fine_case_id": None if fine is None else str(fine["case_id"]),
            "available": False,
        }
        if base is not None and fine is not None:
            r_b, r_f = float(base["r_ac_ohm"]), float(fine["r_ac_ohm"])
            rel = abs(r_b - r_f) / abs(r_f) if r_f != 0 else None
            rel_signed = (r_b - r_f) / r_f if r_f != 0 else None
            rec.update(
                {
                    "available": True,
                    "base_mesh_copper_mm": float(base["mesh_copper_mm"]),
                    "fine_mesh_copper_mm": float(fine["mesh_copper_mm"]),
                    "base_nodes": int(base["mesh"]["nodes"]),
                    "base_elements": int(base["mesh"]["elements"]),
                    "fine_nodes": int(fine["mesh"]["nodes"]),
                    "fine_elements": int(fine["mesh"]["elements"]),
                    "r_ac_base_ohm": r_b,
                    "r_ac_fine_ohm": r_f,
                    "r_ac_over_r_dc_base": float(base["r_ac_over_r_dc"]),
                    "r_ac_over_r_dc_fine": float(fine["r_ac_over_r_dc"]),
                    "relative_difference": rel,
                    "signed_relative_difference_base_minus_fine": rel_signed,
                    "tolerance": MESH_NOISE_TOL,
                    "within_tolerance": bool(rel is not None and rel <= MESH_NOISE_TOL),
                }
            )
        pairs.append(rec)
    avail = [p for p in pairs if p["available"]]
    return {
        "available": bool(avail),
        "gating": False,
        "temperature_c": t_n,
        "frequency_khz": f_n,
        "base_mesh_copper_mm": float(cfg.mesh_copper_mm),
        "fine_mesh_copper_mm": float(cfg.mesh_noise_copper_mm),
        "tolerance": MESH_NOISE_TOL,
        "pairs": pairs,
        "pairs_checked": len(avail),
        "max_abs_rel_diff": max((p["relative_difference"] for p in avail), default=None),
        "all_within_tolerance": bool(avail and all(p["within_tolerance"] for p in avail)),
        "definition": "|R_ac(base 0.020 mm mesh) - R_ac(fine 0.015 mm mesh)| / R_ac(fine) at one (temperature, frequency) per section",
        "note": "information only (not gating): only two meshes at one temperature/frequency per section; no per-case or per-frequency mesh-convergence study is run",
    }


def _close(v: Any, target: float, tol: float) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v)) and abs(float(v) - target) <= tol


def build_v016_consistency(cases: Sequence[Mapping[str, Any]], v016_data: Mapping[str, Any] | None) -> dict[str, Any]:
    """Compare v017 100 degC primary (100/400 kHz) and mesh-noise cases with the read-only v016 study (pure)."""
    empty: dict[str, Any] = {
        "available": False,
        "note": "v016 reference JSON unavailable or no 100 degC overlap at 100/400 kHz",
        "cases": [],
        "overlap_count": 0,
        "max_abs_rel_diff_r_ac": None,
        "max_abs_rel_diff_ratio": None,
        "mesh_noise_cases": [],
        "mesh_noise_overlap_count": 0,
        "mesh_noise_max_abs_rel_diff_r_ac": None,
    }
    if not isinstance(v016_data, Mapping):
        return {**empty, "reason": "v016 reference JSON not available"}
    v016_cases = [c for c in (v016_data.get("cases") or []) if isinstance(c, Mapping) and c.get("solved") is True]
    grid_by_key: dict[tuple[float, float, float], Mapping[str, Any]] = {}
    mesh_by_key: dict[tuple[float, float, float], Mapping[str, Any]] = {}
    for c in v016_cases:
        try:
            if abs(float(c.get("temperature_c", -1.0)) - 100.0) > 1e-9:
                continue
            key = (
                round(float(c["width_mm"]), 9),
                round(float(c["thickness_mm"]), 9),
                round(float(c["frequency_khz"]), 9),
            )
        except Exception:
            continue
        if c.get("group") == "grid":
            grid_by_key[key] = c
        elif c.get("group") == "mesh_noise":
            mesh_by_key[key] = c

    model = ((v016_data.get("metadata") or {}).get("model") or {}) if isinstance(v016_data.get("metadata"), Mapping) else {}
    vs = model.get("settings", {}) or {}
    mtable = (model.get("material_temperature_model") or {}).get("table", []) or []
    rho16: float | None = None
    for row in mtable:
        if isinstance(row, Mapping) and _close(row.get("temperature_c"), 100.0, 1e-9):
            try:
                rho16 = float(row.get("rho_ohm_m"))
            except Exception:
                rho16 = None
    rho17 = rho_for_temperature(100.0)
    rho_rel_ok = bool(
        rho16 is not None and rho16 > 0 and abs(rho16 - rho17) / rho17 <= 1e-12
    )
    settings_check = {
        "v016_primary_temperatures_c": vs.get("temperatures_c"),
        "v016_frequencies_khz": vs.get("frequencies_khz"),
        "v016_mesh_copper_mm": vs.get("mesh_copper_mm"),
        "v016_mesh_air_mm": vs.get("mesh_air_mm"),
        "v016_depth_m": vs.get("depth_m"),
        "v016_current_peak_a": vs.get("current_peak_a"),
        "v016_box_half_x_mm": vs.get("box_half_x_mm"),
        "v016_box_half_y_mm": vs.get("box_half_y_mm"),
        "v016_rho_at_100c_ohm_m": rho16,
        "v017_rho_at_100c_ohm_m": rho17,
        "same_mesh_0p02mm": _close(vs.get("mesh_copper_mm"), 0.02, 1e-12),
        "same_air_mesh_0p5mm": _close(vs.get("mesh_air_mm"), 0.5, 1e-12),
        "same_depth_1m": _close(vs.get("depth_m"), 1.0, 1e-12),
        "same_current_1a_peak": _close(vs.get("current_peak_a"), 1.0, 1e-12),
        "same_box_half_15x10mm": bool(_close(vs.get("box_half_x_mm"), 15.0, 1e-12) and _close(vs.get("box_half_y_mm"), 10.0, 1e-12)),
        "same_rho_at_100c": rho_rel_ok,
    }

    matches: list[dict[str, Any]] = []
    for c in cases:
        if c.get("solved") is not True or c.get("group") != "grid":
            continue
        if abs(float(c.get("temperature_c", -1.0)) - 100.0) > 1e-9:
            continue
        key = (
            round(float(c["width_mm"]), 9),
            round(float(c["thickness_mm"]), 9),
            round(float(c["frequency_khz"]), 9),
        )
        v = grid_by_key.get(key)
        if v is None:
            continue
        r17, r16 = float(c["r_ac_ohm"]), float(v["r_ac_ohm"])
        f17, f16 = float(c["r_ac_over_r_dc"]), float(v["r_ac_over_r_dc"])
        matches.append(
            {
                "case_id_v017": str(c["case_id"]),
                "case_id_v016": str(v["case_id"]),
                "section_id": str(c.get("section_id") or section_id_for(c["width_mm"], c["thickness_mm"])),
                "frequency_khz": float(c["frequency_khz"]),
                "temperature_c": 100.0,
                "r_ac_v017_ohm": r17,
                "r_ac_v016_ohm": r16,
                "rel_diff_r_ac": (r17 - r16) / r16,
                "r_ac_over_r_dc_v017": f17,
                "r_ac_over_r_dc_v016": f16,
                "rel_diff_ratio": (f17 - f16) / f16,
                "r_dc_v017_ohm": float(c["r_dc_ohm"]),
                "r_dc_v016_ohm": float(v["r_dc_ohm"]),
                "mesh_copper_mm_v017": float(c["mesh_copper_mm"]),
                "mesh_copper_mm_v016": float(v["mesh_copper_mm"]),
                "mesh_nodes_v017": int(c["mesh"]["nodes"]),
                "mesh_nodes_v016": int(v["mesh"]["nodes"]),
                "mesh_elements_v017": int(c["mesh"]["elements"]),
                "mesh_elements_v016": int(v["mesh"]["elements"]),
            }
        )
    mesh_matches: list[dict[str, Any]] = []
    for c in cases:
        if c.get("solved") is not True or c.get("group") != "mesh_noise":
            continue
        if abs(float(c.get("temperature_c", -1.0)) - 100.0) > 1e-9:
            continue
        key = (
            round(float(c["width_mm"]), 9),
            round(float(c["thickness_mm"]), 9),
            round(float(c["frequency_khz"]), 9),
        )
        v = mesh_by_key.get(key)
        if v is None:
            continue
        r17, r16 = float(c["r_ac_ohm"]), float(v["r_ac_ohm"])
        f17, f16 = float(c["r_ac_over_r_dc"]), float(v["r_ac_over_r_dc"])
        mesh_matches.append(
            {
                "case_id_v017": str(c["case_id"]),
                "case_id_v016": str(v["case_id"]),
                "section_id": str(c.get("section_id") or section_id_for(c["width_mm"], c["thickness_mm"])),
                "frequency_khz": float(c["frequency_khz"]),
                "temperature_c": 100.0,
                "r_ac_v017_ohm": r17,
                "r_ac_v016_ohm": r16,
                "rel_diff_r_ac": (r17 - r16) / r16,
                "r_ac_over_r_dc_v017": f17,
                "r_ac_over_r_dc_v016": f16,
                "rel_diff_ratio": (f17 - f16) / f16,
                "mesh_copper_mm_v017": float(c["mesh_copper_mm"]),
                "mesh_copper_mm_v016": float(v["mesh_copper_mm"]),
                "mesh_nodes_v017": int(c["mesh"]["nodes"]),
                "mesh_nodes_v016": int(v["mesh"]["nodes"]),
                "mesh_elements_v017": int(c["mesh"]["elements"]),
                "mesh_elements_v016": int(v["mesh"]["elements"]),
            }
        )
    if not matches and not mesh_matches:
        return {**empty, "v016_status": v016_data.get("status"), "v016_settings_check": settings_check, "reason": "no 100 degC 100/400 kHz overlap"}
    max_r = max((abs(m["rel_diff_r_ac"]) for m in matches), default=None)
    max_f = max((abs(m["rel_diff_ratio"]) for m in matches), default=None)
    mesh_max = max((abs(m["rel_diff_r_ac"]) for m in mesh_matches), default=None)
    return {
        "available": True,
        "v016_status": v016_data.get("status"),
        "v016_settings_check": settings_check,
        "note": (
            "v016 100 degC primary cases (100 and 400 kHz) and mesh-noise cases (0.015 mm at 100 degC / 400 kHz) use the same "
            "single-foil geometry, rho(100 degC) = 2.2660256e-8 ohm*m, 0.02 mm (or 0.015 mm) copper mesh, 0.5 mm air mesh, "
            "30x20 mm A=0 box, depth 1 m and 1 A peak as this v017 sweep, so R_ac should reproduce v016 to numerical round-off; "
            "this is a consistency check, not an independent validation."
        ),
        "cases": matches,
        "overlap_count": len(matches),
        "max_abs_rel_diff_r_ac": max_r,
        "max_abs_rel_diff_ratio": max_f,
        "tolerance": V016_CONSISTENCY_TOL,
        "all_within_0p5pct": bool(matches and max_r is not None and max_r <= V016_CONSISTENCY_TOL),
        "mesh_noise_cases": mesh_matches,
        "mesh_noise_overlap_count": len(mesh_matches),
        "mesh_noise_max_abs_rel_diff_r_ac": mesh_max,
        "mesh_noise_all_within_0p5pct": bool(mesh_matches and mesh_max is not None and mesh_max <= V016_CONSISTENCY_TOL),
    }


def build_v014_trend_consistency(
    cases: Sequence[Mapping[str, Any]],
    v014_data: Mapping[str, Any] | None,
    cfg: FreqSweepStudyConfig,
) -> dict[str, Any]:
    """Compare the 100 -> 400 kHz trend shape of v017 (100 degC) with the read-only v014 scan (20 degC) (pure).

    Absolute values differ because rho(100 degC) = 1.3144 * rho(20 degC); only the frequency-trend shape at
    the same two sections is compared.
    """
    empty: dict[str, Any] = {
        "available": False,
        "note": "v014 reference JSON unavailable or no same-section 100/400 kHz overlap",
        "sections": [],
        "sections_compared": 0,
        "trend_direction_consistent_all_sections": None,
    }
    if not isinstance(v014_data, Mapping):
        return {**empty, "reason": "v014 reference JSON not available"}
    v14_cases = [c for c in (v014_data.get("cases") or []) if isinstance(c, Mapping) and c.get("solved") is True]
    v14_by_key: dict[tuple[float, float, float], Mapping[str, Any]] = {}
    for c in v14_cases:
        try:
            key = (
                round(float(c["width_mm"]), 9),
                round(float(c["thickness_mm"]), 9),
                round(float(c["frequency_khz"]), 9),
            )
        except Exception:
            continue
        v14_by_key[key] = c
    v17_grid = [c for c in cases if c.get("solved") is True and c.get("group") == "grid"]
    T = float(cfg.temperature_c)

    def _find17(w: float, t: float, f: float) -> Mapping[str, Any] | None:
        for c in v17_grid:
            if (
                abs(float(c["width_mm"]) - w) <= 1e-9
                and abs(float(c["thickness_mm"]) - t) <= 1e-9
                and abs(float(c["frequency_khz"]) - f) <= 1e-9
                and abs(float(c["temperature_c"]) - T) <= 1e-9
            ):
                return c
        return None

    def _growth(a: float, b: float) -> float:
        return (float(b) - float(a)) / float(a)

    def _branch(c100: Mapping[str, Any], c400: Mapping[str, Any], temperature_c: float) -> dict[str, Any]:
        r100, r400 = float(c100["r_ac_ohm"]), float(c400["r_ac_ohm"])
        q100, q400 = float(c100["r_ac_over_r_dc"]), float(c400["r_ac_over_r_dc"])
        f100 = float(c100["one_d"]["f_r_symmetric_slab"])
        f400 = float(c400["one_d"]["f_r_symmetric_slab"])
        d100 = float(c100["one_d"]["f_r_dowell_m1"])
        d400 = float(c400["one_d"]["f_r_dowell_m1"])
        return {
            "temperature_c": float(temperature_c),
            "case_id_100khz": str(c100["case_id"]),
            "case_id_400khz": str(c400["case_id"]),
            "r_dc_ohm": float(c100["r_dc_ohm"]),
            "r_ac_100khz_ohm": r100,
            "r_ac_400khz_ohm": r400,
            "r_ac_over_r_dc_100khz": q100,
            "r_ac_over_r_dc_400khz": q400,
            "r_ac_over_r_dc_ratio_400_over_100": q400 / q100,
            "r_ac_ratio_400_over_100": r400 / r100,
            "r_ac_over_r_dc_rel_change_100_to_400khz": _growth(q100, q400),
            "r_ac_rel_change_100_to_400khz": _growth(r100, r400),
            "f_r_symmetric_slab_100khz": f100,
            "f_r_symmetric_slab_400khz": f400,
            "f_r_symmetric_slab_ratio_400_over_100": f400 / f100,
            "f_r_dowell_m1_ratio_400_over_100": d400 / d100,
        }

    sections_out: list[dict[str, Any]] = []
    for w_mm, t_mm in cfg.sections_mm:
        w, t = float(w_mm), float(t_mm)
        sid = section_id_for(w, t)
        v14_100 = v14_by_key.get((round(w, 9), round(t, 9), 100.0))
        v14_400 = v14_by_key.get((round(w, 9), round(t, 9), 400.0))
        v17_100 = _find17(w, t, 100.0)
        v17_400 = _find17(w, t, 400.0)
        rec: dict[str, Any] = {
            "section_id": sid,
            "width_mm": w,
            "thickness_mm": t,
            "available": False,
        }
        if v14_100 is not None and v14_400 is not None and v17_100 is not None and v17_400 is not None:
            b14 = _branch(v14_100, v14_400, 20.0)
            b17 = _branch(v17_100, v17_400, T)
            rec.update(
                {
                    "available": True,
                    "v014_20c": b14,
                    "v017_100c": b17,
                    "ratio_400_over_100_v014": b14["r_ac_over_r_dc_ratio_400_over_100"],
                    "ratio_400_over_100_v017": b17["r_ac_over_r_dc_ratio_400_over_100"],
                    "ratio_growth_100_to_400_v014": b14["r_ac_over_r_dc_rel_change_100_to_400khz"],
                    "ratio_growth_100_to_400_v017": b17["r_ac_over_r_dc_rel_change_100_to_400khz"],
                    "ratio_growth_difference_v017_minus_v014": (
                        b17["r_ac_over_r_dc_rel_change_100_to_400khz"] - b14["r_ac_over_r_dc_rel_change_100_to_400khz"]
                    ),
                    "ratio_400_over_100_relative_difference_v017_vs_v014": (
                        b17["r_ac_over_r_dc_ratio_400_over_100"] / b14["r_ac_over_r_dc_ratio_400_over_100"] - 1.0
                    ),
                    "r_ac_400_over_100_relative_difference_v017_vs_v014": (
                        b17["r_ac_ratio_400_over_100"] / b14["r_ac_ratio_400_over_100"] - 1.0
                    ),
                    "f_r_symmetric_slab_400_over_100_v014": b14["f_r_symmetric_slab_ratio_400_over_100"],
                    "f_r_symmetric_slab_400_over_100_v017": b17["f_r_symmetric_slab_ratio_400_over_100"],
                    "f_r_symmetric_slab_400_over_100_relative_difference_v017_vs_v014": (
                        b17["f_r_symmetric_slab_ratio_400_over_100"] / b14["f_r_symmetric_slab_ratio_400_over_100"] - 1.0
                    ),
                    "both_ratio_increase_with_frequency": bool(
                        b14["r_ac_over_r_dc_400khz"] > b14["r_ac_over_r_dc_100khz"]
                        and b17["r_ac_over_r_dc_400khz"] > b17["r_ac_over_r_dc_100khz"]
                    ),
                    "observed_direction_same": bool(
                        (b14["r_ac_over_r_dc_400khz"] > b14["r_ac_over_r_dc_100khz"])
                        == (b17["r_ac_over_r_dc_400khz"] > b17["r_ac_over_r_dc_100khz"])
                    ),
                }
            )
        sections_out.append(rec)
    vs = ((v014_data.get("metadata") or {}).get("model") or {}).get("settings", {}) or {}
    avail = [s for s in sections_out if s["available"]]
    settings_check = {
        "v014_temperature_c": vs.get("temperature_c"),
        "v014_rho_ohm_m": vs.get("rho_ohm_m"),
        "v014_mesh_copper_mm": vs.get("mesh_copper_mm"),
        "v014_mesh_air_mm": vs.get("mesh_air_mm"),
        "v014_depth_m": vs.get("depth_m"),
        "v014_current_peak_a": vs.get("current_peak_a"),
        "same_rho_20c_constant": _close(vs.get("rho_ohm_m"), COPPER_RHO_20_OHM_M, 1e-15),
        "same_mesh_0p02mm": _close(vs.get("mesh_copper_mm"), 0.02, 1e-12),
        "same_air_mesh_0p5mm": _close(vs.get("mesh_air_mm"), 0.5, 1e-12),
        "same_depth_1m": _close(vs.get("depth_m"), 1.0, 1e-12),
        "same_current_1a_peak": _close(vs.get("current_peak_a"), 1.0, 1e-12),
    }
    if not avail:
        return {
            **empty,
            "v014_status": v014_data.get("status"),
            "v014_settings_check": settings_check,
            "reason": "no same-section 100/400 kHz overlap between v014 and v017",
        }
    return {
        "available": True,
        "v014_status": v014_data.get("status"),
        "v014_settings_check": settings_check,
        "note": (
            "v014 is the 20 degC single-foil scan (rho = 1.724e-8 ohm*m); v017 cannot reproduce v014 absolute R_ac values "
            "because rho(100 degC) = 1.3144 * rho(20 degC). This block compares only the 100 -> 400 kHz trend shape "
            "(growth of R_ac/R_dc, R_ac and the 1-D symmetric slab factor) at the same two sections."
        ),
        "sections": sections_out,
        "sections_compared": len(avail),
        "sections_all_available": bool(len(avail) == len(sections_out)),
        "trend_direction_consistent_all_sections": bool(
            len(avail) == len(sections_out) and all(s["observed_direction_same"] for s in avail)
        ),
    }


def summarize_study(
    cases: Sequence[Mapping[str, Any]],
    cfg: FreqSweepStudyConfig,
    *,
    v016_data: Mapping[str, Any] | None = None,
    v016_reference: Mapping[str, Any] | None = None,
    v014_data: Mapping[str, Any] | None = None,
    v014_reference: Mapping[str, Any] | None = None,
    raw_cleanup: Mapping[str, Any] | None = None,
    limitations: Sequence[str] | None = None,
    skipped: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Aggregate ranges/trends/checks/reproduction from solved case records (pure; failed cases ignored here)."""
    cases_list = list(cases)
    solved = [c for c in cases_list if c.get("solved") is True]
    passed = [c for c in solved if (c.get("checks") or {}).get("passed") is True]
    primary = [c for c in solved if c.get("group") == "grid"]
    noise = [c for c in solved if c.get("group") == "mesh_noise"]

    def ratio(c: Mapping[str, Any]) -> float | None:
        v = c.get("r_ac_over_r_dc")
        return None if v is None else float(v)

    def r_ac(c: Mapping[str, Any]) -> float | None:
        v = c.get("r_ac_ohm")
        return None if v is None else float(v)

    def r_dc(c: Mapping[str, Any]) -> float | None:
        v = c.get("r_dc_ohm")
        return None if v is None else float(v)

    freqs = sorted({float(c["frequency_khz"]) for c in primary})
    sections = sorted({str(c["section_id"]) for c in primary})

    def one_d_range(key: str, subset: Sequence[Mapping[str, Any]]) -> dict[str, Any] | None:
        return _range_entry(
            subset,
            lambda c: None if (c.get("one_d") or {}).get(key) is None else float(c["one_d"][key]),
        )

    between = [c for c in primary if (c.get("one_d") or {}).get("between_1d_brackets") is True]
    not_between = [c["case_id"] for c in primary if (c.get("one_d") or {}).get("between_1d_brackets") is not True]

    nodes = [int(c["mesh"]["nodes"]) for c in solved]
    elems = [int(c["mesh"]["elements"]) for c in solved]

    def max_check(key: str) -> float | None:
        vals = [
            float(c["checks"][key])
            for c in solved
            if (c.get("checks") or {}).get(key) is not None and math.isfinite(float(c["checks"][key]))
        ]
        return max(vals) if vals else None

    # analytic R_dc consistency: r_dc vs rho_ohm_m * depth_m / (w * t), evaluated from the stored fields
    r_dc_formula_errs: list[float] = []
    sigma_errs: list[float] = []
    for c in solved:
        try:
            expected = float(c["rho_ohm_m"]) * float(cfg.depth_m) / (float(c["width_m"]) * float(c["thickness_m"]))
            r_dc_formula_errs.append(abs(float(c["r_dc_ohm"]) - expected) / expected)
            sigma_errs.append(abs(float(c["sigma_ms_per_m"]) - 1.0 / float(c["rho_ohm_m"]) / 1e6) / float(c["sigma_ms_per_m"]))
        except Exception:
            continue

    trends = compute_frequency_trends(cases_list, cfg)
    mesh_noise = mesh_noise_summary(cases_list, cfg)
    v016_consistency = build_v016_consistency(cases_list, v016_data)
    if v016_reference is not None:
        v016_consistency["reference"] = dict(v016_reference)
    v014_consistency = build_v014_trend_consistency(cases_list, v014_data, cfg)
    if v014_reference is not None:
        v014_consistency["reference"] = dict(v014_reference)

    one_d_deviation: dict[str, Any] = {
        "definition": ONE_D_DEFINITION,
        "vs_symmetric_slab": {
            "formula": "Re[(z/2)*coth(z/2)], z=(1+j)*t/delta(rho(100 degC))",
            "overall": one_d_range("rel_diff_vs_symmetric_slab", primary),
            "by_frequency_khz": {
                _num_label(f): one_d_range("rel_diff_vs_symmetric_slab", [c for c in primary if float(c["frequency_khz"]) == f])
                for f in freqs
            },
            "by_section_id": {
                sid: one_d_range("rel_diff_vs_symmetric_slab", [c for c in primary if str(c["section_id"]) == sid])
                for sid in sections
            },
        },
        "vs_dowell_m1": {
            "formula": "Re[z*coth(z)], z=(1+j)*t/delta(rho(100 degC))",
            "overall": one_d_range("rel_diff_vs_dowell_m1", primary),
            "by_frequency_khz": {
                _num_label(f): one_d_range("rel_diff_vs_dowell_m1", [c for c in primary if float(c["frequency_khz"]) == f])
                for f in freqs
            },
            "by_section_id": {
                sid: one_d_range("rel_diff_vs_dowell_m1", [c for c in primary if str(c["section_id"]) == sid])
                for sid in sections
            },
        },
        "between_1d_brackets": {
            "count": len(between),
            "total": len(primary),
            "cases_not_between": not_between,
            "note": "informational only: 1-D slabs assume infinite-width uniform fields; 2-D finite-width edge crowding can push the 2-D value outside the 1-D bracket, so this is not a gating check",
        },
    }

    return {
        "cases_recorded": len(cases_list),
        "cases_solved": len(solved),
        "cases_passed_checks": len(passed),
        "primary_cases_solved": len(primary),
        "primary_cases_passed_checks": len([c for c in primary if (c.get("checks") or {}).get("passed") is True]),
        "mesh_noise_cases_solved": len(noise),
        "sections": sections,
        "temperature_c": float(cfg.temperature_c),
        "frequencies_khz": freqs,
        "r_ac_over_r_dc": {
            "overall": _range_entry(primary, ratio),
            "by_frequency_khz": {
                _num_label(f): _range_entry([c for c in primary if float(c["frequency_khz"]) == f], ratio) for f in freqs
            },
            "by_section_id": {
                sid: _range_entry([c for c in primary if str(c["section_id"]) == sid], ratio) for sid in sections
            },
        },
        "r_ac_ohm": {
            "overall": _range_entry(primary, r_ac),
            "by_frequency_khz": {
                _num_label(f): _range_entry([c for c in primary if float(c["frequency_khz"]) == f], r_ac) for f in freqs
            },
            "by_section_id": {
                sid: _range_entry([c for c in primary if str(c["section_id"]) == sid], r_ac) for sid in sections
            },
        },
        "r_dc_ohm": {
            "overall": _range_entry(primary, r_dc),
            "by_frequency_khz": {
                _num_label(f): _range_entry([c for c in primary if float(c["frequency_khz"]) == f], r_dc) for f in freqs
            },
            "by_section_id": {
                sid: _range_entry([c for c in primary if str(c["section_id"]) == sid], r_dc) for sid in sections
            },
        },
        "one_d_deviation": one_d_deviation,
        "frequency_trends": trends,
        "mesh_noise_check": mesh_noise,
        "v016_100c_consistency": v016_consistency,
        "v014_20c_trend_consistency": v014_consistency,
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
            "max_r_dc_formula_rel_err": max(r_dc_formula_errs) if r_dc_formula_errs else None,
            "max_sigma_formula_rel_err": max(sigma_errs) if sigma_errs else None,
            "limits": {
                "kcl_current_rel": KCL_LIMIT,
                "kcl_block_current_rel": BLOCK_KCL_LIMIT,
                "power_identity_rel": POWER_LIMIT,
            },
            "all_solved_cases_passed": bool(len(solved) > 0 and len(passed) == len(solved)),
        },
        "skipped_cases": [dict(s) for s in (skipped or [])],
        "raw_cleanup": dict(raw_cleanup) if raw_cleanup is not None else None,
        "limitations": list(limitations) if limitations is not None else [],
    }


def classify_study_status(
    cases: Sequence[Mapping[str, Any]],
    plan: Sequence[Mapping[str, Any]],
    *,
    skipped: Sequence[Mapping[str, Any]] = (),
    live_error: str | None = None,
    env_available: bool = True,
    extra_checks: Mapping[str, bool] | None = None,
) -> str:
    """VERIFIED / PARTIAL / FAILED / UNVERIFIED classification from real case records."""
    if not env_available:
        return STATUS_UNVERIFIED
    cases_list = list(cases)
    solved = [c for c in cases_list if c.get("solved") is True]
    if not solved:
        return STATUS_UNVERIFIED
    for c in cases_list:
        if c.get("solved") is not True:
            return STATUS_FAILED
        if (c.get("checks") or {}).get("passed") is not True:
            return STATUS_FAILED
    if live_error and not skipped:
        return STATUS_UNVERIFIED
    if skipped:
        solved_passed = {str(c["case_id"]) for c in solved if (c.get("checks") or {}).get("passed") is True}
        if not solved_passed:
            return STATUS_UNVERIFIED
        return STATUS_PARTIAL
    if len(cases_list) != len(plan):
        return STATUS_UNVERIFIED
    if extra_checks and not all(bool(v) for v in extra_checks.values()):
        return STATUS_FAILED
    return STATUS_VERIFIED


def _limitations(cfg: FreqSweepStudyConfig) -> list[str]:
    sections_txt = ", ".join(f"{float(w):g}x{float(t):g} mm" for w, t in cfg.sections_mm)
    freqs_txt = "/".join(f"{float(f):g}" for f in sorted(float(v) for v in cfg.frequencies_khz))
    rho_100 = rho_for_temperature(100.0, rho_20_ohm_m=cfg.rho_20_ohm_m, alpha_20_per_k=cfg.alpha_20_per_k)
    return [
        "2-D planar extrusion (depth = %.3f m) of one isolated rectangular foil; no 3-D terminations, vias, leads or end effects."
        % cfg.depth_m,
        "No magnetic core, no neighbouring turns/layers and no explicit return conductor; the A = 0 air-box boundary (%.1f mm x %.1f mm) closes the return flux, so winding-window proximity effect is not represented."
        % (2 * cfg.box_half_x_m * 1e3, 2 * cfg.box_half_y_m * 1e3),
        "Temperature is fixed at 100 degC and enters ONLY as a uniform, isothermal, linear resistivity rho(T) = rho20*(1 + alpha20*(T - 20 degC)) = %.10g ohm*m (factor %.4f vs 20 degC; reused copper_resistivity). No self-heating, thermal network, temperature gradient, or temperature dependence of any other property is modeled; 100 degC is a prescribed isothermal model input, not a measured or predicted winding temperature."
        % (rho_100, rho_100 / cfg.rho_20_ohm_m),
        "Only %d representative cross-sections (%s) x frequencies {%s} kHz at 100 degC are solved; each case is one monochromatic FEMM time-harmonic solve at a single frequency, not a continuous sweep, and other sections/frequencies are not covered."
        % (len(cfg.sections_mm), sections_txt, freqs_txt),
        "Primary cases use one fixed copper block mesh %.3f mm for every section and frequency (t/25 for t = 0.5 mm, t/5 for t = 0.1 mm) and air mesh %.3f mm; only one extra two-mesh noise indication (%.3f mm vs %.3f mm at %g degC / %g kHz, one per section) is run, so mesh noise is NOT bounded per case or per frequency and the 0.02 mm mesh is relatively coarse for the 0.1 mm foil."
        % (
            cfg.mesh_copper_mm,
            cfg.mesh_air_mm,
            cfg.mesh_noise_copper_mm,
            cfg.mesh_copper_mm,
            cfg.temperature_c,
            cfg.mesh_noise_frequency_khz,
        ),
        "R_dc(100 degC) is the analytic 0 Hz value rho(100)*depth/(w*t); no separate DC FEMM solve is run. R_ac/R_dc therefore comes from the FEMM 2-D eddy-current impedance at fixed frequency with the 100 degC conductivity (skin depth grows as sqrt(rho(100)), so the penetration ratio t/delta shrinks vs 20 degC).",
        "1-D references assume an infinite-width foil (symmetric double-sided slab Re[(z/2)coth(z/2)] and one-sided Dowell m=1 Re[z coth z], evaluated at rho(100 degC)); the 2-D finite-width foil also carries edge current crowding, so deviations from 1-D are expected and 'between 1-D brackets' is informational, not gating.",
        "Fixed 1 A peak current: the problem is linear so R_ac is current-independent; resistive self-heating at 1 A is negligible and not modeled. No experimental (L4) validation is performed.",
        "L2_FEMM_2D_AC research frequency-sweep study only: NOT a production AC adapter, NOT surrogate training data (no train/test split is defined here) and NOT_RELEASED for hardware.",
        "Raw .fem/.ans files were hashed (SHA-256) and deleted after the study; only the manifest in raw_cleanup (and each case.raw_files) is kept, so re-inspection needs a script rerun.",
    ]


def _relative_or_str(path: Path) -> str:
    try:
        return path.resolve().relative_to(ROOT.resolve()).as_posix()
    except Exception:
        return str(path)


def _write_outputs(result: dict[str, Any], out_path: Path, md_path: Path) -> None:
    write_json(out_path, result)
    write_text(md_path, render_markdown(result, json_path=out_path))


def run_freq_sweep_study(
    config: FreqSweepStudyConfig | None = None,
    *,
    out_path: str | Path = DEFAULT_OUT,
    md_path: str | Path = DEFAULT_MD,
    temp_root: str | Path = DEFAULT_TEMP_ROOT,
    v016_json_path: str | Path = V016_JSON,
    v014_json_path: str | Path = V014_JSON,
    write_artifacts: bool = True,
) -> dict[str, Any]:
    """Run the real-FEMM 100 degC frequency sweep, clean raw files and optionally write JSON + MD."""
    cfg = config or FreqSweepStudyConfig()
    started = datetime.now(timezone.utc)
    t_all = time.perf_counter()
    out_file, md_file = Path(out_path), Path(md_path)
    tmp_root = Path(temp_root)
    if not str(tmp_root).isascii():
        raise ValueError(f"temp_root must be an ASCII path for FEMM, got {tmp_root}")
    plan = plan_cases(cfg)
    T = float(cfg.temperature_c)
    rho_t = rho_for_temperature(T, rho_20_ohm_m=cfg.rho_20_ohm_m, alpha_20_per_k=cfg.alpha_20_per_k)

    refs: dict[str, dict[str, Any]] = {}
    ref_data: dict[str, Mapping[str, Any] | None] = {}
    for key, jpath in (("v016", Path(v016_json_path)), ("v014", Path(v014_json_path))):
        mpath = jpath.with_suffix(".md")
        sha_before = sha256_file(jpath) if jpath.exists() else None
        md_before = sha256_file(mpath) if mpath.exists() else None
        data: Mapping[str, Any] | None = None
        load_error: str | None = None
        if jpath.exists():
            try:
                data = json.loads(jpath.read_text(encoding="utf-8"))
            except Exception as exc:  # recorded, never fatal
                load_error = f"{type(exc).__name__}: {exc}"
        ref_data[key] = data
        refs[key] = {
            "path": _relative_or_str(jpath),
            "md_path": _relative_or_str(mpath),
            "read_only": True,
            "sha256_before": sha_before,
            "sha256_after": None,
            "md_sha256_before": md_before,
            "md_sha256_after": None,
            "unchanged": None,
            "load_error": load_error,
        }

    env = femm_environment()
    try:
        pyfemm_version: str | None = importlib.metadata.version("pyfemm")
    except Exception:
        pyfemm_version = None
    tmp_root.mkdir(parents=True, exist_ok=True)
    preexisting = sorted(p.name for p in tmp_root.iterdir())
    run_dir = Path(tempfile.mkdtemp(prefix="run_", dir=str(tmp_root)))

    primary_ids = [p["case_id"] for p in plan if p["primary"]]
    noise_ids = [p["case_id"] for p in plan if not p["primary"]]

    temp_table = [
        {
            "temperature_c": T,
            "rho_ohm_m": rho_t,
            "rho_factor_vs_20c": rho_t / cfg.rho_20_ohm_m,
            "rho_factor_linear_formula": 1.0 + cfg.alpha_20_per_k * (T - REFERENCE_TEMP_C),
            "sigma_s_per_m": 1.0 / rho_t,
            "sigma_ms_per_m": 1.0 / rho_t / 1e6,
        }
    ]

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
            "tier_tag": "L2_FEMM_2D_AC_FREQ_SWEEP_100C",
            "model_scope": "2-D planar time-harmonic magnetics with eddy currents; one isolated solid copper foil per case in a series circuit; uniform isothermal rho(100 degC)",
            "reused_api": {
                "FemmAcFoilSpec": "planarmag.solvers.femm.ac_probe",
                "simulate_ac_foil_case": "planarmag.solvers.femm.ac_probe",
                "ac_reference_factors": "planarmag.solvers.femm.ac_probe",
                "copper_resistivity": "planarmag.analytical.conductor",
            },
        },
        "model": {
            "settings": cfg.to_metadata(),
            "geometry": {
                "foil_center_mm": [0.0, 0.0],
                "sections_mm": [[float(w), float(t)] for w, t in cfg.sections_mm],
                "air_box_half_x_mm": float(cfg.box_half_x_m * 1e3),
                "air_box_half_y_mm": float(cfg.box_half_y_m * 1e3),
                "air_box_mm": [float(cfg.box_half_x_m * 2e3), float(cfg.box_half_y_m * 2e3)],
                "depth_m": float(cfg.depth_m),
                "depth_mm": float(cfg.depth_m * 1e3),
                "outer_boundary": "A = 0 on all four box sides (Prescribed A, A0=0)",
            },
            "material_temperature_model": {
                "formula": RHO_FORMULA,
                "rho_20_ohm_m": float(cfg.rho_20_ohm_m),
                "rho_20_source": "planarmag.core.constants.COPPER_RHO_20_OHM_M (1.724e-8 ohm*m)",
                "alpha_20_per_k": float(cfg.alpha_20_per_k),
                "alpha_20_source": "planarmag.core.constants.COPPER_ALPHA_20_PER_K (3.93e-3 /K)",
                "reference_temp_c": float(REFERENCE_TEMP_C),
                "temperature_c": T,
                "rho_ohm_m": rho_t,
                "rho_factor_vs_20c": rho_t / cfg.rho_20_ohm_m,
                "sigma_s_per_m": 1.0 / rho_t,
                "sigma_ms_per_m": 1.0 / rho_t / 1e6,
                "implementation": "planarmag.analytical.conductor.copper_resistivity(T, rho20_ohm_m, alpha20_per_k) reused unchanged; rho(T) is passed to FemmAcFoilSpec.rho_ohm_m and FEMM Cduct = sigma(T) in MS/m = 1/rho(T)/1e6",
                "mu_r": 1.0,
                "sigma_unit_note": "FEMM mi_addmaterial Cduct is supplied in MS/m; sigma_ms_per_m = 1/rho_ohm_m/1e6",
                "table": temp_table,
            },
            "excitation": {
                "circuit_name": "foil",
                "connection": "series",
                "turns": 1,
                "current_peak_a": float(cfg.current_peak_a),
            },
            "mesh": {
                "copper_block_mesh_mm": float(cfg.mesh_copper_mm),
                "mesh_noise_copper_mm": float(cfg.mesh_noise_copper_mm),
                "air_mesh_mm": float(cfg.mesh_air_mm),
                "rule": "single fixed copper block mesh for every primary case; one finer-mesh pair per section at the mesh-noise frequency; no per-case or per-frequency mesh-convergence study",
            },
            "solver_settings": {
                "precision": 1e-9,
                "min_angle_deg": 30.0,
                "acsolver": 0,
                "units": "millimeters",
                "problem_type": "planar",
            },
            "r_dc_basis": "analytic 0 Hz: rho(T)*depth_m/(width_m*thickness_m)",
            "conventions": {
                "frequency_count": len(cfg.frequencies_khz),
                "ac_solver": "newdocument(0); mi_probdef(freq, 'millimeters', 'planar', precision, depth_mm, min_angle, acsolver); Cduct in MS/m; series circuit turns=1",
                "complex_vi": "mo_getcircuitproperties returns [I, V, flux_linkage] as complex phasors; Z = V/I; R_ac = Re(Z); X = Im(Z)",
                "loss_integral": "mo_blockintegral(4) on the copper block is the time-average resistive loss 0.5*Re(V*I*) for peak-current excitation",
            },
        },
        "grid": {
            "requested": {
                "sections_mm": [[float(w), float(t)] for w, t in cfg.sections_mm],
                "temperature_c": T,
                "frequencies_khz": sorted(float(v) for v in cfg.frequencies_khz),
                "n_primary_cases": len(primary_ids),
                "n_mesh_noise_cases": len(noise_ids),
                "n_cases_planned": len(plan),
            },
            "plan_order": "primary grid first: section -> frequency (ascending); then mesh-noise cases (section -> finer mesh at mesh_noise frequency)",
            "primary_case_ids": primary_ids,
            "mesh_noise_case_ids": noise_ids,
            "planned_case_ids": [p["case_id"] for p in plan],
            "executed_case_ids": [],
            "skipped_cases": skipped,
            "selection": None,
            "reduced_due_to_time_budget": False,
            "primary_grid_complete": False,
            "reduction_note": None,
            "case_id_convention": "w<width>mm_t<thickness>mm_f<frequency>khz_T<temperature>C (+ _mesh<mesh>mm for the non-base mesh)",
        },
        "v016_reference": refs["v016"],
        "v014_reference": refs["v014"],
    }
    result: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "study_id": STUDY_ID,
        "kind": KIND,
        "status": STATUS_UNVERIFIED,
        "status_meaning": {
            STATUS_VERIFIED: "every planned case solved in real FEMM, passed per-case gating post-checks (finite positive values, R_ac >= R_dc(100 degC), non-negative loss/reactance, KCL, block-current KCL, power identity) and the gating frequency-monotonic trend checks (R_ac and R_ac/R_dc increasing with frequency)",
            STATUS_PARTIAL: "real FEMM solves completed and every recorded case passed its gating checks, but part of the planned grid was skipped under the documented time-budget rule (see metadata.grid.skipped_cases); no failed case is hidden by PARTIAL",
            STATUS_FAILED: "real FEMM study ran but at least one recorded case failed or a gating post-check/trend contradicted expectations (see cases/errors)",
            STATUS_UNVERIFIED: "FEMM/pyfemm unavailable or the FEMM session could not be opened; no study numbers are claimed",
        },
        "metadata": meta,
        "cases": cases,
        "summary": {},
        "raw_cleanup": raw_cleanup,
        "errors": errors,
        "status_rationale": "",
        "limitations": [],
        "artifacts_written": {"json": None, "md": None},
    }

    if not env.get("available"):
        errors.append(
            {"stage": "environment", "case_id": None, "message": f"FEMM/pyfemm environment unavailable: {env.get('error')}"}
        )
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
                            mesh_copper_m=float(entry["mesh_copper_mm"]) * 1e-3,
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
        "policy": "raw .fem/.ans written under an ASCII temp dir, SHA-256 hashed and size-recorded per case, then deleted; only this manifest is kept",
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
    summary_raw = {k: v for k, v in raw_cleanup.items() if k != "files"}
    summary_raw["per_case_manifest"] = "each case.raw_files lists its .fem/.ans bytes, SHA-256 and deleted flag (2 files per solved case)"

    # ---- grid bookkeeping ----
    executed_ids = [c["case_id"] for c in cases]
    meta["grid"]["executed_case_ids"] = executed_ids
    solved_passed_ids = {c["case_id"] for c in cases if c.get("solved") is True and (c.get("checks") or {}).get("passed") is True}
    primary_complete = bool(primary_ids) and all(cid in solved_passed_ids for cid in primary_ids)
    meta["grid"]["primary_grid_complete"] = primary_complete
    reduced = bool(skipped)
    meta["grid"]["reduced_due_to_time_budget"] = reduced
    if not reduced and len(cases) == len(plan):
        meta["grid"]["selection"] = (
            f"full requested {len(plan)}-case grid executed ({len(primary_ids)} primary 100 degC frequency cases + {len(noise_ids)} mesh-noise cases)"
        )
    elif reduced and primary_complete:
        meta["grid"]["selection"] = (
            f"primary 100 degC frequency grid complete ({len(primary_ids)} cases); {len(skipped)} planned mesh-noise case(s) skipped under the time-budget rule"
        )
        meta["grid"]["reduction_note"] = (
            f"Time budget {cfg.time_budget_s}s was exceeded before {len(skipped)} planned case(s) (see skipped_cases); all primary grid cases were solved and passed checks."
        )
    else:
        meta["grid"]["selection"] = f"partial: executed {len(cases)} of {len(plan)} planned cases; primary grid complete = {primary_complete}"
        meta["grid"]["reduction_note"] = (
            f"{len(skipped)} of {len(plan)} planned cases were not executed (see skipped_cases); executed {len(cases)} cases. Reasons are recorded per skipped case."
        )

    # ---- read-only references: hash after run ----
    for key, jpath in (("v016", Path(v016_json_path)), ("v014", Path(v014_json_path))):
        mpath = jpath.with_suffix(".md")
        sha_after = sha256_file(jpath) if jpath.exists() else None
        md_after = sha256_file(mpath) if mpath.exists() else None
        r = meta[f"{key}_reference"]
        r.update(
            {
                "sha256_after": sha_after,
                "md_sha256_after": md_after,
                "unchanged": bool(
                    r["sha256_before"] is not None
                    and r["sha256_before"] == sha_after
                    and r["md_sha256_before"] == md_after
                ),
            }
        )
    v016_reference = {
        "path": meta["v016_reference"]["path"],
        "read_only": True,
        "sha256_before": meta["v016_reference"]["sha256_before"],
        "sha256_after": meta["v016_reference"]["sha256_after"],
        "md_sha256_before": meta["v016_reference"]["md_sha256_before"],
        "md_sha256_after": meta["v016_reference"]["md_sha256_after"],
        "unchanged": bool(meta["v016_reference"]["unchanged"]),
    }
    v014_reference = {
        "path": meta["v014_reference"]["path"],
        "read_only": True,
        "sha256_before": meta["v014_reference"]["sha256_before"],
        "sha256_after": meta["v014_reference"]["sha256_after"],
        "md_sha256_before": meta["v014_reference"]["md_sha256_before"],
        "md_sha256_after": meta["v014_reference"]["md_sha256_after"],
        "unchanged": bool(meta["v014_reference"]["unchanged"]),
    }

    # ---- summary / status ----
    limitations = _limitations(cfg)
    result["limitations"] = limitations
    summary = summarize_study(
        cases,
        cfg,
        v016_data=ref_data["v016"],
        v016_reference=v016_reference,
        v014_data=ref_data["v014"],
        v014_reference=v014_reference,
        raw_cleanup=summary_raw,
        limitations=limitations,
        skipped=skipped,
    )
    result["summary"] = summary
    trends = summary["frequency_trends"]
    extra_checks = {
        "frequency_monotonic_r_ac": bool(trends["r_ac_monotonic_increase"]["all_ok"]),
        "frequency_monotonic_r_ac_over_r_dc": bool(trends["r_ac_over_r_dc_monotonic_increase"]["all_ok"]),
    }
    v16c = summary["v016_100c_consistency"]
    if v16c.get("available"):
        extra_checks["v016_100c_reproduction_within_0p5pct"] = bool(
            v16c.get("all_within_0p5pct") is True
            and (v16c.get("mesh_noise_overlap_count", 0) == 0 or v16c.get("mesh_noise_all_within_0p5pct") is True)
        )
    if not env.get("available"):
        status = STATUS_UNVERIFIED
        rationale = "No real FEMM AC run was possible (environment unavailable); only failure evidence is recorded, no study numbers are claimed."
    else:
        status = classify_study_status(
            cases,
            plan,
            skipped=skipped,
            live_error=session_error,
            env_available=True,
            extra_checks=extra_checks,
        )
        if status == STATUS_VERIFIED:
            rationale = (
                f"Real FEMM 4.2 planar AC magnetics solved {summary['cases_solved']}/{len(plan)} planned case(s) "
                f"({len(primary_ids)} primary 100 degC frequency grid + {len(noise_ids)} mesh-noise); every recorded case passed "
                "per-case gating checks (finite positive values, R_ac >= R_dc(100 degC), non-negative loss/reactance, prescribed-current KCL, "
                "block-current KCL, power identity) and the gating frequency-monotonic trend checks (R_ac and R_ac/R_dc increasing with "
                "frequency). VERIFIED_LIVE_AC covers only this bounded 2-D single-foil 100 degC isothermal frequency-sweep model."
            )
        elif status == STATUS_PARTIAL:
            rationale = (
                f"Real FEMM solves completed for {summary['cases_solved']}/{len(plan)} planned case(s); every recorded case passed "
                f"gating checks; primary 100 degC frequency grid complete = {primary_complete}; {len(skipped)} case(s) skipped under the "
                "time-budget rule (see metadata.grid.skipped_cases). No failed case is hidden by PARTIAL."
            )
        elif status == STATUS_FAILED:
            bad = [
                c["case_id"]
                for c in cases
                if c.get("solved") is not True or (c.get("checks") or {}).get("passed") is not True
            ]
            bad += [k for k, v in extra_checks.items() if not v]
            rationale = "Real FEMM study ran but failed/contradicted expectations: " + ", ".join(bad)
        else:
            rationale = "Real FEMM session could not run or returned no complete result; see errors. No study numbers are claimed."
    result["status"] = status
    result["status_rationale"] = rationale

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


def _pct(v: float | None, digits: int = 2) -> str:
    return "-" if v is None else f"{float(v) * 100:+.{digits}f}%"


def _sci(v: float | None) -> str:
    return "-" if v is None else f"{float(v):.2e}"


def render_markdown(result: Mapping[str, Any], *, json_path: str | Path | None = None) -> str:
    """Short human-readable summary generated strictly from the result dictionary."""
    meta = result["metadata"]
    summary = result["summary"]
    cases = result["cases"]
    grid = meta["grid"]
    raw = result["raw_cleanup"]
    timings = result.get("timings_s", {})
    model = meta["model"]
    mat = model["material_temperature_model"]
    geo = model["geometry"]
    settings = model["settings"]
    trends = summary["frequency_trends"]
    lines: list[str] = []
    lines.append("# FEMM 2-D 交流单铜箔 100 °C 等温宽频扫描（freq_sweep_100c_v017，L2）")
    lines.append("")
    lines.append(f"- **状态：`{result['status']}`** — {result['status_rationale']}")
    lines.append(
        f"- 生成时间（UTC）：`{meta['timestamps_utc']['finished']}`；总耗时 {meta['timestamps_utc']['elapsed_s']:.1f} s"
        f"（case 求解阶段 {timings.get('cases_phase_s', 0.0):.1f} s；会话/锁等待及 FEMM 启动 {timings.get('session_enter_s', 0.0):.1f} s）"
    )
    solver = meta["solver"]
    lines.append(
        f"- 求解器：{solver['name']}；pyfemm `{solver.get('pyfemm_version')}`；每个 case 调用真实 "
        "`ac_probe.simulate_ac_foil_case`（单个 `FemmSession` 内置跨进程锁，未手动加锁）"
    )
    lines.append(
        "- 口径：2-D planar 时谐磁问题（`newdocument(0)` + `mi_*`/`mo_*`），含涡流；单根孤立铜箔截面、外侧 `A = 0`；"
        "温度固定 100 °C，只通过均匀等温线性电阻率 ρ(100 °C) 进入求解，无热网络/自热；**L2 研究频扫数据，不是生产 AC 适配器、不是代理模型训练集、不是 3-D、不是硬件发布（NOT_RELEASED）**"
    )
    lines.append("- 数据：`freq_sweep_100c_v017.json`（同目录）；本文件由 `scripts/run_femm_ac_freq_sweep_100c_v017.py` 根据该 JSON 自动生成")
    lines.append("")
    lines.append("## 扫描网格、温度模型与模型设置")
    lines.append("")
    req = grid["requested"]
    lines.append(
        f"- 请求网格：截面 (w × t) ∈ {{{', '.join(f'{w:g}×{t:g}' for w, t in req['sections_mm'])}}} mm × "
        f"温度 T = {req['temperature_c']:g} °C（固定等温）× 频率 f ∈ {{{', '.join(f'{v:g}' for v in req['frequencies_khz'])}}} kHz → "
        f"主网格 {req['n_primary_cases']} 个 case；另加网格噪声 {req['n_mesh_noise_cases']} 个 case；计划共 {req['n_cases_planned']} 个"
    )
    lines.append(
        f"- 实际记录：{summary['cases_recorded']}/{req['n_cases_planned']}（求解成功 {summary['cases_solved']}，"
        f"通过校验 {summary['cases_passed_checks']}，跳过 {len(grid['skipped_cases'])}）；选择规则：{grid['selection']}"
    )
    if grid.get("reduction_note"):
        lines.append(f"- 缩减说明：{grid['reduction_note']}")
    if grid["skipped_cases"]:
        for s in grid["skipped_cases"]:
            lines.append(f"  - 跳过 `{s['case_id']}`：`{s['reason']}`（elapsed_cases_s={s.get('elapsed_cases_s')}）")
    lines.append(f"- 计划顺序：{grid['plan_order']}")
    lines.append(
        f"- 几何：铜箔截面 {', '.join(f'{w:g} × {t:g} mm' for w, t in geo['sections_mm'])}，居中于 "
        f"{geo['air_box_mm'][0]:g} mm × {geo['air_box_mm'][1]:g} mm 空气盒（半宽 {geo['air_box_half_x_mm']:g} / 半高 {geo['air_box_half_y_mm']:g} mm）；"
        f"depth = {geo['depth_m']:g} m；外边界 A = 0"
    )
    lines.append(
        f"- ρ(T) 公式：`{mat['formula']}`，ρ20 = {mat['rho_20_ohm_m']:g} Ω·m（20 °C），α20 = {mat['alpha_20_per_k']:g} /K；"
        f"直接复用 `planarmag.analytical.conductor.copper_resistivity(100)`；μr = {mat['mu_r']:g}；FEMM `Cduct` = 1/ρ(100 °C) 换算为 MS/m"
    )
    lines.append("")
    lines.append("| T (°C) | ρ(T)/ρ20 | ρ(T) (Ω·m) | σ(T) (MS/m) |")
    lines.append("|---:|---:|---:|---:|")
    for row in mat["table"]:
        lines.append(
            f"| {row['temperature_c']:g} | {row['rho_factor_vs_20c']:.6f} | {row['rho_ohm_m']:.10e} | {row['sigma_ms_per_m']:.4f} |"
        )
    lines.append("")
    lines.append(
        f"- 激励：串联单匝电路，峰值电流 {model['excitation']['current_peak_a']:g} A（实数相量）；`R_dc(100 °C) = ρ(100)·depth/(w·t)` 为 0 Hz 解析值（不另做 DC FEMM 求解）"
    )
    lines.append(
        f"- 网格/求解：主网格铜箔块固定 {model['mesh']['copper_block_mesh_mm']:g} mm，空气 {model['mesh']['air_mesh_mm']:g} mm；"
        f"网格噪声档 {model['mesh']['mesh_noise_copper_mm']:g} mm（{settings['temperature_c']:g} °C / {settings['mesh_noise_frequency_khz']:g} kHz，每截面 1 例）；"
        f"精度 {model['solver_settings']['precision']:g}，最小角 {model['solver_settings']['min_angle_deg']:g}°，acsolver={model['solver_settings']['acsolver']}；"
        f"时间盒 {settings['time_budget_s']} s（case 求解阶段）"
    )
    lines.append("")
    lines.append("## 汇总：R_ac/R_dc、R_ac 与 R_dc(100 °C) 范围")
    lines.append("")
    rng_ratio = summary["r_ac_over_r_dc"]
    lines.append(f"- 主网格 R_ac/R_dc 总体：{_fmt_range(rng_ratio['overall'])}")
    for fk, rng in rng_ratio["by_frequency_khz"].items():
        lines.append(f"  - {fk} kHz：{_fmt_range(rng)}")
    for sid, rng in rng_ratio["by_section_id"].items():
        lines.append(f"  - 截面 {sid}：R_ac/R_dc {_fmt_range(rng)}；R_ac {_fmt_range(summary['r_ac_ohm']['by_section_id'].get(sid))} Ω")
    lines.append(f"- 主网格 R_ac 总体：{_fmt_range(summary['r_ac_ohm']['overall'])} Ω；R_dc(100 °C)：{_fmt_range(summary['r_dc_ohm']['overall'])} Ω")
    for sid, rng in summary["r_dc_ohm"]["by_section_id"].items():
        lines.append(f"  - 截面 {sid}：R_dc(100 °C) = {rng['min'] * 1e3:.4f} mΩ")
    lines.append("")
    lines.append("## 逐 case 真实求解结果（FEMM 复电路读数）")
    lines.append("")
    hdr = [
        "case", "截面(mm)", "f(kHz)", "网格(mm)", "节点/单元", "R_dc(100°C) (mΩ)", "R_ac (mΩ)", "X (mΩ)",
        "R_ac/R_dc", "Re(V) (V)", "Im(V) (V)", "耗时(s)",
    ]
    if cases:
        lines.append("| " + " | ".join(hdr) + " |")
        lines.append("|---|" + "---:|" * (len(hdr) - 1))
    for c in cases:
        if c.get("solved") is not True:
            lines.append(f"| {c['case_id']} | FAILED: {_md_cell(c.get('error'))} |")
            continue
        t = c["timings_s"]
        row = [
            c["case_id"],
            f"{c['width_mm']:g}×{c['thickness_mm']:g}",
            f"{c['frequency_khz']:g}",
            f"{c['mesh_copper_mm']:.3f}",
            f"{c['mesh']['nodes']}/{c['mesh']['elements']}",
            f"{c['r_dc_ohm'] * 1e3:.4f}",
            f"{c['r_ac_ohm'] * 1e3:.4f}",
            f"{c['x_ohm'] * 1e3:.4f}",
            f"{c['r_ac_over_r_dc']:.4f}",
            f"{c['circuit']['voltage']['re']:.6g}",
            f"{c['circuit']['voltage']['im']:.6g}",
            f"{t['total']:.2f}",
        ]
        lines.append("| " + " | ".join(row) + " |")
    lines.append("")
    lines.append(
        "约定：`mo_getcircuitproperties` 返回 `[I, V, flux]`；`R_ac = Re(V/I)`，`X = Im(V/I)`；表格中 Re(V)/Im(V) 为复电压（V，激励电流约 1+0j A），"
        "完整复 I/V/flux 见 JSON `cases[].circuit`。`mo_blockintegral(4)` 为时间平均电阻损耗 `0.5·Re(V·I*)`。"
    )
    lines.append("")
    lines.append("## 频率趋势与 1-D / Dowell 偏差（100 °C 等温，解析参考不作门控）")
    lines.append("")
    od = summary["one_d_deviation"]
    lines.append(f"- 1-D 偏差定义：{od['definition']}")
    for key, label in (("vs_symmetric_slab", "对称双面 1-D 平板"), ("vs_dowell_m1", "单面 Dowell m=1")):
        part = od[key]
        lines.append(
            f"- 相对{label}（{part['formula']}）：总体 {_fmt_range(part['overall'], pct=True)}；"
            + "；".join(f"{fk} kHz {_fmt_range(rng, pct=True)}" for fk, rng in part["by_frequency_khz"].items())
        )
    bt = od["between_1d_brackets"]
    lines.append(f"- 落在两个 1-D 参考之间的主网格 case：{bt['count']}/{bt['total']}（信息性指标）")
    lines.append(f"- 未落在区间内的 case：{', '.join(bt['cases_not_between']) or '无'}")
    lines.append("")
    lines.append("| 截面 (mm) | f (kHz) | δ (µm) | t/δ | FEMM R_ac/R_dc | 1-D 对称双面 | Dowell m=1 | vs 对称 1-D | vs Dowell | 夹在 1-D 区间 |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---|")
    for sid, entry in trends["by_section"].items():
        for pt in entry["points"]:
            c = next((x for x in cases if x["case_id"] == pt["case_id"]), None)
            label = f"{c['width_mm']:g}×{c['thickness_mm']:g}" if c else sid
            lines.append(
                f"| {label} | {pt['frequency_khz']:g} | {pt['skin_depth_m'] * 1e6:.2f} | {pt['penetration_ratio_delta']:.3f} | "
                f"{pt['r_ac_over_r_dc']:.4f} | {pt['f_r_symmetric_slab']:.4f} | {pt['f_r_dowell_m1']:.4f} | "
                f"{_pct(pt['rel_diff_vs_symmetric_slab'])} | {_pct(pt['rel_diff_vs_dowell_m1'])} | "
                f"{'是' if pt['between_1d_brackets'] else '否'} |"
            )
    lines.append("")
    ac_tr = trends["r_ac_monotonic_increase"]
    rat_tr = trends["r_ac_over_r_dc_monotonic_increase"]
    lines.append(
        f"- 同截面 R_ac 随频率严格递增：{ac_tr['pairs_satisfied']}/{ac_tr['pairs_checked']} 对满足，all_ok={ac_tr['all_ok']}（门控）"
    )
    lines.append(
        f"- 同截面 R_ac/R_dc 随频率严格递增：{rat_tr['pairs_satisfied']}/{rat_tr['pairs_checked']} 对满足，all_ok={rat_tr['all_ok']}（门控）"
    )
    lines.append("")
    lines.append("| 截面 (mm) | 最低 f (kHz) | 最高 f (kHz) | R_ac/R_dc 最低→最高 | 比值增长倍数 | R_ac/R_dc 相对变化 | R_ac 增长倍数 | R_ac 相对变化 | 1-D 对称 F 增长倍数 |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|")
    for sid, entry in trends["by_section"].items():
        c = next((x for x in cases if x["section_id"] == sid), None)
        label = f"{c['width_mm']:g}×{c['thickness_mm']:g}" if c else sid
        if entry.get("lowest_frequency_khz") is None:
            lines.append(f"| {label} | - | - | - | - | - | - | - | - |")
            continue
        pts = entry["points"]
        lines.append(
            f"| {label} | {entry['lowest_frequency_khz']:g} | {entry['highest_frequency_khz']:g} | "
            f"{pts[0]['r_ac_over_r_dc']:.4f} → {pts[-1]['r_ac_over_r_dc']:.4f} | {entry['r_ac_over_r_dc_ratio_high_over_low']:.4f}× | "
            f"{_pct(entry['r_ac_over_r_dc_rel_change_low_to_high'])} | {entry['r_ac_ratio_high_over_low']:.4f}× | "
            f"{_pct(entry['r_ac_rel_change_low_to_high'])} | "
            f"{(1.0 + entry['f_r_symmetric_slab_rel_change_low_to_high']):.4f}× |"
        )
    lines.append("")
    gr = trends.get("r_ac_over_r_dc_change_low_to_high_frequency")
    ga = trends.get("r_ac_change_low_to_high_frequency")
    if gr and ga:
        lines.append(
            f"- 最低→最高频率相对变化范围：R_ac {_pct(ga['min'])}..{_pct(ga['max'])}（{ga['min_key']} / {ga['max_key']}）；"
            f"R_ac/R_dc {_pct(gr['min'])}..{_pct(gr['max'])}（{gr['min_key']} / {gr['max_key']}）"
        )
    for sid, entry in trends["by_section"].items():
        for p in entry.get("adjacent_pairs", []):
            pass
        pair_txt = "；".join(
            f"{p['f_low_khz']:g}→{p['f_high_khz']:g} kHz: R_ac {_pct(p['r_ac_rel_change'])}, 比值 {_pct(p['ratio_rel_change'])}"
            for p in entry.get("adjacent_pairs", [])
        )
        if pair_txt:
            lines.append(f"  - {sid} 相邻频点：{pair_txt}")
    lines.append("")
    lines.append("## 校验、网格噪声与复现对比")
    lines.append("")
    chk = summary["checks"]
    lim = chk["limits"]
    lines.append(
        f"- 逐 case 门控：通过 {summary['cases_passed_checks']}/{summary['cases_recorded']}（已解 {summary['cases_solved']}，主网格 {summary['primary_cases_passed_checks']}/{summary['primary_cases_solved']}）；"
        f"最大 KCL 电流残差 {_sci(chk['max_kcl_current_residual_rel'])}（限值 {lim['kcl_current_rel']:g}），"
        f"最大块电流 KCL 残差 {_sci(chk['max_kcl_block_current_residual_rel'])}（限值 {lim['kcl_block_current_rel']:g}），"
        f"最大功率恒等式残差 {_sci(chk['max_power_identity_rel'])}（限值 {lim['power_identity_rel']:g}）；"
        f"R_dc 解析式最大相对偏差 {_sci(chk.get('max_r_dc_formula_rel_err'))}，σ=1/ρ 最大相对偏差 {_sci(chk.get('max_sigma_formula_rel_err'))}"
    )
    msh = summary["mesh"]
    lines.append(
        f"- 网格规模：节点 {msh['nodes_min']}–{msh['nodes_max']}，单元 {msh['elements_min']}–{msh['elements_max']}（{msh['cases']} 个已解 case）"
    )
    mn = summary["mesh_noise_check"]
    if mn.get("available"):
        lines.append(
            f"- 网格噪声说明（非门控；{mn['temperature_c']:g} °C / {mn['frequency_khz']:g} kHz；基准 {mn['base_mesh_copper_mm']:g} mm vs 加密 {mn['fine_mesh_copper_mm']:g} mm；"
            f"容差 {mn['tolerance'] * 100:g}%）：最大 |ΔR_ac| = {_pct(mn['max_abs_rel_diff'], 3)}，全部在容差内：{mn['all_within_tolerance']}"
        )
        for p in mn["pairs"]:
            if not p.get("available"):
                lines.append(f"  - {p['section_id']}：缺少基准或加密网格 case（base={p['base_case_id']}, fine={p['fine_case_id']}）")
                continue
            lines.append(
                f"  - {p['section_id']} ({p['width_mm']:g}×{p['thickness_mm']:g} mm)：R_ac {p['r_ac_base_ohm'] * 1e3:.4f} mΩ（{p['base_nodes']} 节点）vs "
                f"{p['r_ac_fine_ohm'] * 1e3:.4f} mΩ（{p['fine_nodes']} 节点），相差 {_pct(p['relative_difference'], 3)}"
            )
    else:
        lines.append(f"- 网格噪声：未运行或不可用（{mn.get('reason', 'no pair')}）")
    lines.append("")
    v16c = summary["v016_100c_consistency"]
    ref16 = meta["v016_reference"]
    lines.append(
        f"- 与 v016（100 °C，100/400 kHz）复现：v016 只读参考未改动：unchanged={ref16['unchanged']}（sha256 前后记录于 JSON）；"
        f"重叠主网格 case：{v16c.get('overlap_count', 0)} 个"
        + (
            f"，max |ΔR_ac| = {_pct(v16c.get('max_abs_rel_diff_r_ac'), 4)}（一致性阈值 {V016_CONSISTENCY_TOL * 100:g}%）"
            if v16c.get("available")
            else ""
        )
    )
    if v16c.get("available"):
        sc = v16c.get("v016_settings_check", {})
        lines.append(
            f"  - v016 设置核对：0.02 mm 网格={sc.get('same_mesh_0p02mm')}，0.5 mm 空气={sc.get('same_air_mesh_0p5mm')}，"
            f"depth 1 m={sc.get('same_depth_1m')}，1 A peak={sc.get('same_current_1a_peak')}，30×20 mm 盒={sc.get('same_box_half_15x10mm')}，"
            f"ρ(100 °C)={sc.get('same_rho_at_100c')}（v016 {sc.get('v016_rho_at_100c_ohm_m')} vs v017 {sc.get('v017_rho_at_100c_ohm_m'):.10e} Ω·m）"
            if isinstance(sc.get("v017_rho_at_100c_ohm_m"), (int, float))
            else f"  - v016 设置核对：{sc}"
        )
        for m in v16c["cases"]:
            lines.append(
                f"  - 主网格 {m['case_id_v016']}：v017 {m['r_ac_v017_ohm'] * 1e3:.4f} mΩ（{m['mesh_nodes_v017']} 节点）vs v016 "
                f"{m['r_ac_v016_ohm'] * 1e3:.4f} mΩ（{m['mesh_nodes_v016']} 节点），ΔR_ac {_pct(m['rel_diff_r_ac'], 4)}，"
                f"Δ(R_ac/R_dc) {_pct(m['rel_diff_ratio'], 4)}"
            )
        for m in v16c.get("mesh_noise_cases", []):
            lines.append(
                f"  - 网格噪声 {m['case_id_v016']}：v017 {m['r_ac_v017_ohm'] * 1e3:.4f} mΩ（{m['mesh_nodes_v017']} 节点）vs v016 "
                f"{m['r_ac_v016_ohm'] * 1e3:.4f} mΩ（{m['mesh_nodes_v016']} 节点），ΔR_ac {_pct(m['rel_diff_r_ac'], 4)}"
            )
        lines.append(
            f"  - 网格噪声复现重叠：{v16c.get('mesh_noise_overlap_count', 0)} 个，max |ΔR_ac| = {_pct(v16c.get('mesh_noise_max_abs_rel_diff_r_ac'), 4)}"
        )
    lines.append("")
    v14c = summary["v014_20c_trend_consistency"]
    ref14 = meta["v014_reference"]
    lines.append(
        f"- 与 v014（20 °C 同截面 100→400 kHz 趋势）对比：v014 只读参考未改动：unchanged={ref14['unchanged']}；"
        f"可对比截面 {v14c.get('sections_compared', 0)} 个；趋势方向一致：{v14c.get('trend_direction_consistent_all_sections')}"
    )
    if v14c.get("available"):
        sc14 = v14c.get("v014_settings_check", {})
        lines.append(
            f"  - v014 设置核对：ρ20 常数={sc14.get('same_rho_20c_constant')}，0.02 mm 网格={sc14.get('same_mesh_0p02mm')}，"
            f"0.5 mm 空气={sc14.get('same_air_mesh_0p5mm')}，depth 1 m={sc14.get('same_depth_1m')}，1 A peak={sc14.get('same_current_1a_peak')}"
        )
        lines.append("")
        lines.append("| 截面 (mm) | 来源 | T (°C) | R_ac/R_dc @100 kHz | R_ac/R_dc @400 kHz | 比值 400/100 | R_ac 增长 100→400 kHz | 1-D 对称 F 400/100 |")
        lines.append("|---|---|---:|---:|---:|---:|---:|---:|")
        for sec in v14c["sections"]:
            label = f"{sec['width_mm']:g}×{sec['thickness_mm']:g}"
            if not sec.get("available"):
                lines.append(f"| {label} | - | - | - | - | - | - | - |")
                continue
            for key, src in (("v014_20c", "v014"), ("v017_100c", "v017")):
                b = sec[key]
                lines.append(
                    f"| {label} | {src} | {b['temperature_c']:g} | {b['r_ac_over_r_dc_100khz']:.4f} | {b['r_ac_over_r_dc_400khz']:.4f} | "
                    f"{b['r_ac_over_r_dc_ratio_400_over_100']:.4f}× | {_pct(b['r_ac_rel_change_100_to_400khz'])} | "
                    f"{b['f_r_symmetric_slab_ratio_400_over_100']:.4f}× |"
                )
        lines.append("")
        for sec in v14c["sections"]:
            if not sec.get("available"):
                continue
            lines.append(
                f"  - {sec['section_id']}：比值增长 400/100 倍 v014 {sec['ratio_400_over_100_v014']:.4f}× vs v017 {sec['ratio_400_over_100_v017']:.4f}×，"
                f"相对差 {_pct(sec['ratio_400_over_100_relative_difference_v017_vs_v014'])}；"
                f"R_ac 增长 400/100 倍相对差 {_pct(sec['r_ac_400_over_100_relative_difference_v017_vs_v014'])}；"
                f"1-D 对称 F 400/100 倍相对差 {_pct(sec['f_r_symmetric_slab_400_over_100_relative_difference_v017_vs_v014'])}；"
                f"方向一致={sec['observed_direction_same']}"
            )
    if result.get("errors"):
        lines.append("")
        lines.append("## 错误记录")
        lines.append("")
        for e in result["errors"]:
            lines.append(f"- stage=`{e['stage']}` case=`{e['case_id']}`: {e['message']}")
    lines.append("")
    lines.append("## 原始文件与清理")
    lines.append("")
    lines.append(
        f"- 临时目录 `{raw['temp_root']}`（运行子目录 `{Path(raw['run_dir']).name}`）：{raw['file_count']} 个 .fem/.ans 文件，"
        f"共 {raw['total_bytes']} 字节（{raw['total_bytes'] / (1024 * 1024):.2f} MiB）；全部删除：`{raw['all_deleted']}`；"
        f"运行目录仍存在：`{raw['run_dir_exists_after_cleanup']}`；临时根目录已删除：`{raw['temp_root_removed']}`；"
        f"临时根目录仍存在：`{raw['temp_dir_exists_after_cleanup']}`；清理完成：`{raw['completed']}`"
    )
    lines.append("- 每个 case 的 `.fem/.ans` 文件名、字节数、SHA-256 与删除标记见 JSON 的 `cases[].raw_files` 及 `raw_cleanup.files`。")
    lines.append("")
    lines.append("## 局限与边界")
    lines.append("")
    for lim_text in result.get("limitations", []):
        lines.append(f"- {lim_text}")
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


def _parse_sections(text: str, name: str) -> tuple[tuple[float, float], ...]:
    out: list[tuple[float, float]] = []
    try:
        for part in str(text).split(","):
            part = part.strip()
            if not part:
                continue
            a, b = part.lower().replace("×", "x").split("x")
            out.append((float(a), float(b)))
    except ValueError as exc:
        raise ValueError(f"{name}: expected 'widthxthickness,widthxthickness' in mm: {exc}") from exc
    if not out:
        raise ValueError(f"{name} must not be empty")
    return tuple(out)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Compact real-FEMM 2-D AC single-foil 100 degC isothermal frequency sweep (V0.1.7)."
    )
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--md", default=str(DEFAULT_MD))
    parser.add_argument("--tmp-dir", default=str(DEFAULT_TEMP_ROOT))
    parser.add_argument("--sections-mm", default="10x0.5,5x0.1", help="comma-separated widthxthickness pairs in mm")
    parser.add_argument("--freqs-khz", default="25,50,100,200,400,800,1000")
    parser.add_argument("--mesh-mm", type=float, default=0.02)
    parser.add_argument("--mesh-noise-mm", type=float, default=0.015)
    parser.add_argument("--mesh-noise-freq-khz", type=float, default=400.0)
    parser.add_argument("--no-mesh-noise", action="store_true", help="skip the two finer-mesh noise cases")
    parser.add_argument("--time-budget-s", type=float, default=240.0, help="case-phase budget in seconds (<=0 disables)")
    parser.add_argument("--no-write", action="store_true", help="run without writing JSON/MD artifacts")
    args = parser.parse_args(argv)
    budget = None if args.time_budget_s <= 0 else float(args.time_budget_s)
    try:
        cfg = FreqSweepStudyConfig(
            sections_mm=_parse_sections(args.sections_mm, "--sections-mm"),
            frequencies_khz=_parse_floats(args.freqs_khz, "--freqs-khz"),
            mesh_copper_mm=float(args.mesh_mm),
            mesh_noise_copper_mm=float(args.mesh_noise_mm),
            mesh_noise_frequency_khz=float(args.mesh_noise_freq_khz),
            run_mesh_noise=not args.no_mesh_noise,
            time_budget_s=budget,
        )
    except ValueError as exc:
        print(f"invalid study configuration: {exc}", file=sys.stderr)
        return 2
    res = run_freq_sweep_study(
        cfg, out_path=args.out, md_path=args.md, temp_root=args.tmp_dir, write_artifacts=not args.no_write
    )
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
                "primary_grid_complete": res["metadata"]["grid"]["primary_grid_complete"],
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
