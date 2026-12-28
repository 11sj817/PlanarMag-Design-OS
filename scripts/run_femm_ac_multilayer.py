#!/usr/bin/env python
"""Bounded real-FEMM 2-D AC multilayer-foil proximity scan (V0.1.5 probe).

What this script does
---------------------
Builds a 4-layer copper-foil stack cross-section inside the FEMM 4.2 *magnetics*
solver (``newdocument(0)``, planar, time-harmonic, ``mi_*`` / ``mo_*`` API, the same
conventions as ``planarmag.solvers.femm.ac_probe``) and solves it through one
:class:`planarmag.solvers.femm.adapter.FemmSession` (built-in cross-process file lock,
never re-locked here):

* Geometry: four identical copper foils, each ``width = 10 mm`` (x) x
  ``thickness = 0.5 mm`` (y; configurable to 0.35 mm), separated by ``0.2 mm``
  vacuum/air gaps, centred in a ``30 mm x 20 mm`` air box with ``A = 0`` on the outer
  boundary; extrusion ``depth = 1 m``; copper ``rho = 1.724e-8 ohm*m`` (20 degC,
  ``Cduct = 1/rho/1e6`` MS/m); air/vacuum ``mu_r = 1``, zero conductivity.
* Circuits: every layer is its own series circuit (``circuittype = 1``, turns = 1)
  with a prescribed real *peak* current.  Two symmetric, net-ampere-turn-zero
  distributions (bottom layer L1 -> top layer L4):
      block        [+I, +I, -I, -I]
      interleaved  [+I, -I, +I, -I]
  with ``I = 0.5 A`` peak per layer: two positive layers (+0.5 A each, +1.0 A peak
  total positive ampere-turn) and two negative layers (-0.5 A each, -1.0 A peak
  total negative ampere-turn); net sum = 0, sum |I_k| = 2.0 A, sum I_k^2 = 1.0 A^2.
  (Scaling every current by a constant scales all losses by its square and leaves
  every F_R ratio unchanged because the problem is linear.)
* Readout: per circuit ``[I, V, flux]`` -> terminal complex impedance ``Z_k = V_k/I_k``
  and terminal complex power ``0.5*V_k*conj(I_k)``; per layer block integrals
  (resistive loss type 4, total loss type 6, area type 5, total current type 7,
  magnetic energy type 2, A.J type 0) read by selecting each copper block at its
  centre.  The per-layer *physical* loss is the block integral type 4 (always >= 0);
  the per-layer loss-equivalent AC resistance is ``R_ac,k = P_block,k / (0.5*I_set,k^2)``
  and ``F_R,k = R_ac,k / R_dc_layer`` with ``R_dc_layer = rho*depth/(w*t)``.  The
  total series-equivalent resistance (all four layers carry the same |I| = 0.5 A)
  is ``R_ac,total = sum_k R_ac,k`` against ``R_dc,total = 4*R_dc_layer``;
  ``F_R,total = R_ac,total/R_dc,total = P_total/P_dc`` with
  ``P_dc = 0.5*sum_k(I_set,k^2)*R_dc_layer = 0.5*R_dc_layer``.

  Note on per-layer terminal power: with several current-driven conductors the
  *terminal* real power of layer k, ``0.5*Re(V_k conj(I_k))``, may differ from the
  Joule loss inside layer k because Poynting flux can transfer real power between
  layers through the mutual field.  Only the sum over all circuits equals the total
  resistive loss.  Both quantities are recorded; the per-layer loss used for R_ac,k
  is the block integral, while the total power identity
  ``sum_k P_block,k == sum_k 0.5*Re(V_k conj(I_k))`` is a gating check.

* Dowell 1-D reference: ``planarmag.solvers.dowell.engine.FoilLayer`` /
  ``foil_layer_sequence_loss`` with the same thickness, width, frequency, layer
  order/signs and copper rho.  Dowell takes RMS currents, so each layer is given
  ``I_rms = 0.5/sqrt(2) A``: the total DC loss then equals the FEMM DC reference
  exactly (0.001724 W for t = 0.5 mm, depth = 1 m), making FEMM and Dowell
  ``F_R,total`` and total losses directly comparable.

* Outputs: compact ``artifacts/data_factory/femm_ac_probe/multilayer_scan_v015.json``
  (< 300 KB) and ``multilayer_scan_v015.md``.  Raw ``.fem/.ans`` files are staged in
  ``D:\\Temp\\19863\\opencode\\femm_ac_multilayer_tmp``, SHA-256 hashed and deleted
  after the run; only the cleanup manifest is kept.

Honesty boundaries
------------------
* This is a bounded L2_FEMM_2D_AC research probe for comparing 2-D proximity-effect
  trends with the 1-D Dowell layer solver.  It is NOT a production AC adapter, NOT
  surrogate training data, NOT a 3-D model and NOT_RELEASED for hardware.
* 2-D planar extrusion only: no magnetic core, no winding window, no vias/leads,
  no terminations/end effects, no dielectric loss, no thermal model.  The return
  flux closes through air / the A = 0 outer box, so finite-width edge crowding is
  present and exact agreement with infinite-width 1-D Dowell is not expected.
"""

from __future__ import annotations

import argparse
import cmath
import gc
import hashlib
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
from planarmag.core.io import write_json, write_text  # noqa: E402
from planarmag.solvers.dowell.engine import FoilLayer, foil_layer_sequence_loss  # noqa: E402
from planarmag.solvers.femm.ac_probe import (  # noqa: E402
    FemmAcProbeError,
    _cleanup_run_dir,
    _complex_from,
    _complex_pair,
    _md_cell,
    _safe_tag,
)
from planarmag.solvers.femm.adapter import FemmSession, femm_environment  # noqa: E402

SCHEMA_VERSION = "1.0"
SCAN_ID = "femm_ac_multilayer_scan_v015"
KIND = "bounded_scan_femm_2d_planar_ac_magnetics_multilayer_foil_proximity"
STATUS_VERIFIED = "VERIFIED_LIVE_AC"
STATUS_FAILED = "FAILED"
STATUS_UNVERIFIED = "UNVERIFIED"
ALLOWED_STATUSES = (STATUS_VERIFIED, STATUS_FAILED, STATUS_UNVERIFIED)

ARTIFACT_DIR = ROOT / "artifacts" / "data_factory" / "femm_ac_probe"
DEFAULT_OUT = ARTIFACT_DIR / "multilayer_scan_v015.json"
DEFAULT_MD = ARTIFACT_DIR / "multilayer_scan_v015.md"
DEFAULT_TEMP_ROOT = Path(r"D:\Temp\19863\opencode\femm_ac_multilayer_tmp")
MAX_JSON_BYTES = 300 * 1024

# Per-case gating tolerances (same order as the V0.1.3 / V0.1.4 AC probes)
KCL_LIMIT = 1e-5
BLOCK_KCL_LIMIT = 1e-5
POWER_LIMIT = 1e-5
FR_GE_ONE_TOL = 1e-6
MESH_NOISE_LIMIT = 0.03  # two-mesh noise check only (fine vs coarse), not convergence

# Bottom-to-top layer signs, L1 (lowest y) -> L4 (highest y).  Both patterns are
# symmetric under stack reversal + polarity reversal and have zero net ampere-turns.
SIGN_PATTERNS: dict[str, tuple[int, int, int, int]] = {
    "block": (1, 1, -1, -1),
    "interleaved": (1, -1, 1, -1),
}
TOPOLOGIES = ("block", "interleaved")
CIRCUIT_NAMES = ("L1", "L2", "L3", "L4")
CURRENT_DISTRIBUTION_NOTE = (
    "4 layers bottom-to-top L1..L4; each layer is an independent series circuit (circuittype=1, turns=1) "
    "carrying a prescribed real peak current. block: [+0.5, +0.5, -0.5, -0.5] A peak; "
    "interleaved: [+0.5, -0.5, +0.5, -0.5] A peak. Positive layers total +1.0 A peak, negative layers "
    "total -1.0 A peak, net ampere-turn sum = 0; sum |I_k| = 2.0 A, sum I_k^2 = 1.0 A^2. "
    "Scaling all currents by a constant scales losses by its square and leaves F_R unchanged (linear model)."
)
TOTAL_RESISTANCE_DEFINITION = (
    "R_dc_layer = rho*depth/(w*t); with all four |I_set,k| equal, total series-equivalent "
    "R_dc_total = 4*R_dc_layer, per-layer R_ac,k = P_block,k/(0.5*I_set,k^2), "
    "R_ac_total = sum_k R_ac,k, F_R,total = R_ac_total/R_dc_total = P_total_block/P_dc with "
    "P_dc = 0.5*sum_k(I_set,k^2)*R_dc_layer = 0.5*R_dc_layer. Per-layer terminal impedance "
    "Z_k = V_k/I_k (complex) is reported separately; per-layer terminal real power 0.5*Re(V_k*conj(I_k)) "
    "may differ from layer-k Joule loss because mutual fields transfer real power between layers, "
    "but the sum over all circuits must equal total block loss."
)
DOWELL_CURRENT_MAPPING = (
    "FoilLayer.current_rms_a = sign_k * I_peak/sqrt(2) = sign_k * 0.5/sqrt(2) A (0.353553 A RMS per layer); "
    "same bottom-to-top sign pattern as FEMM, rho = 1.724e-8 ohm*m, mu_r = 1. So total DC loss "
    "sum_k I_rms^2*R_dc_layer_per_m*depth equals FEMM 0.5*sum_k I_peak^2*R_dc_layer, and both "
    "F_R,total are P_ac/P_dc for the same current distribution."
)


def _num_tag(value: float) -> str:
    text = f"{float(value):g}"
    return text.replace("-", "m").replace("+", "").replace(".", "p")


def _freq_key(frequency_khz: float) -> str:
    return f"{float(frequency_khz):g}"


@dataclass(frozen=True)
class MultilayerScanConfig:
    """Geometry, circuit, material and solver settings of the 4-layer AC scan."""

    width_mm: float = 10.0
    thickness_mm: float = 0.5
    layer_gap_mm: float = 0.2
    n_layers: int = 4
    box_half_x_mm: float = 15.0
    box_half_y_mm: float = 10.0
    depth_m: float = 1.0
    current_per_layer_peak_a: float = 0.5
    rho_ohm_m: float = COPPER_RHO_20_OHM_M
    temperature_c: float = 20.0
    mu_r: float = 1.0
    mesh_copper_mm: float = 0.02
    mesh_copper_coarse_mm: float = 0.035
    mesh_air_mm: float = 0.25
    frequencies_khz: tuple[float, ...] = (100.0, 400.0)
    primary_frequency_khz: float = 100.0
    time_budget_s: float | None = 240.0
    precision: float = 1e-9
    min_angle_deg: float = 30.0
    acsolver: int = 0

    def __post_init__(self) -> None:
        if self.n_layers != 4:
            raise ValueError(f"this probe fixes a 4-layer stack, got n_layers={self.n_layers!r}")
        for name in (
            "width_mm",
            "thickness_mm",
            "layer_gap_mm",
            "box_half_x_mm",
            "box_half_y_mm",
            "depth_m",
            "current_per_layer_peak_a",
            "rho_ohm_m",
            "mu_r",
            "mesh_copper_mm",
            "mesh_copper_coarse_mm",
            "mesh_air_mm",
        ):
            v = getattr(self, name)
            if not (isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v > 0):
                raise ValueError(f"{name} must be positive and finite, got {v!r}")
        if not (isinstance(self.temperature_c, (int, float)) and self.temperature_c == 20.0):
            raise ValueError(
                "this probe fixes rho at the 20 degC copper value; temperature_c must be 20.0 "
                f"(got {self.temperature_c!r}) and no thermal solve is performed"
            )
        if not (isinstance(self.precision, (int, float)) and math.isfinite(self.precision) and 0 < self.precision < 1):
            raise ValueError(f"precision must be in (0, 1), got {self.precision!r}")
        if not (isinstance(self.min_angle_deg, (int, float)) and 10.0 <= self.min_angle_deg <= 34.0):
            raise ValueError(f"min_angle_deg must be within [10, 34] for FEMM, got {self.min_angle_deg!r}")
        if self.acsolver not in (0, 1):
            raise ValueError(f"acsolver must be 0 or 1, got {self.acsolver!r}")
        if not (isinstance(self.frequencies_khz, (tuple, list)) and len(self.frequencies_khz) >= 1):
            raise ValueError("frequencies_khz must contain at least one positive frequency")
        for f in self.frequencies_khz:
            if not (isinstance(f, (int, float)) and math.isfinite(f) and f > 0):
                raise ValueError(f"frequencies_khz values must be positive and finite, got {f!r}")
        if len(set(float(f) for f in self.frequencies_khz)) != len(self.frequencies_khz):
            raise ValueError("frequencies_khz must not contain duplicates")
        if not (isinstance(self.primary_frequency_khz, (int, float)) and math.isfinite(self.primary_frequency_khz) and self.primary_frequency_khz > 0):
            raise ValueError("primary_frequency_khz must be positive and finite")
        if self.time_budget_s is not None:
            if not (isinstance(self.time_budget_s, (int, float)) and math.isfinite(self.time_budget_s) and self.time_budget_s > 0):
                raise ValueError("time_budget_s must be positive and finite or None")
        if self.mesh_copper_mm > self.thickness_mm or self.mesh_copper_coarse_mm > self.thickness_mm:
            raise ValueError("copper mesh size must not exceed the foil thickness")
        if self.mesh_copper_coarse_mm <= self.mesh_copper_mm:
            raise ValueError("mesh_copper_coarse_mm must be larger than mesh_copper_mm")
        stack_half = 0.5 * (self.n_layers * self.thickness_mm + (self.n_layers - 1) * self.layer_gap_mm)
        if self.box_half_y_mm < stack_half + 1.0:
            raise ValueError(
                f"air box half-height {self.box_half_y_mm} mm leaves less than 1 mm clearance above/below the "
                f"{2 * stack_half:g} mm tall stack"
            )
        if self.box_half_x_mm < 0.5 * self.width_mm + 1.0:
            raise ValueError("air box half-width must leave at least 1 mm lateral clearance beside the foils")

    @property
    def width_m(self) -> float:
        return self.width_mm * 1e-3

    @property
    def thickness_m(self) -> float:
        return self.thickness_mm * 1e-3

    @property
    def layer_gap_m(self) -> float:
        return self.layer_gap_mm * 1e-3

    @property
    def box_half_x_m(self) -> float:
        return self.box_half_x_mm * 1e-3

    @property
    def box_half_y_m(self) -> float:
        return self.box_half_y_mm * 1e-3

    @property
    def sigma_s_per_m(self) -> float:
        return 1.0 / self.rho_ohm_m

    @property
    def sigma_ms_per_m(self) -> float:
        """Conductivity in MS/m (FEMM mi_addmaterial Cduct unit)."""
        return self.sigma_s_per_m / 1e6

    @property
    def r_dc_layer_ohm(self) -> float:
        return self.rho_ohm_m * self.depth_m / (self.width_m * self.thickness_m)

    @property
    def stack_height_mm(self) -> float:
        return self.n_layers * self.thickness_mm + (self.n_layers - 1) * self.layer_gap_mm

    @property
    def layer_pitch_mm(self) -> float:
        return self.thickness_mm + self.layer_gap_mm

    def to_metadata(self) -> dict[str, Any]:
        return {
            "width_mm": float(self.width_mm),
            "thickness_mm": float(self.thickness_mm),
            "layer_gap_mm": float(self.layer_gap_mm),
            "n_layers": int(self.n_layers),
            "stack_height_mm": float(self.stack_height_mm),
            "layer_pitch_mm": float(self.layer_pitch_mm),
            "box_half_x_mm": float(self.box_half_x_mm),
            "box_half_y_mm": float(self.box_half_y_mm),
            "box_size_mm": [2.0 * self.box_half_x_mm, 2.0 * self.box_half_y_mm],
            "depth_m": float(self.depth_m),
            "depth_mm": float(self.depth_m * 1e3),
            "current_per_layer_peak_a": float(self.current_per_layer_peak_a),
            "rho_ohm_m": float(self.rho_ohm_m),
            "temperature_c": float(self.temperature_c),
            "mu_r": float(self.mu_r),
            "mesh_copper_mm": float(self.mesh_copper_mm),
            "mesh_copper_coarse_mm": float(self.mesh_copper_coarse_mm),
            "mesh_air_mm": float(self.mesh_air_mm),
            "frequencies_khz": [float(v) for v in self.frequencies_khz],
            "primary_frequency_khz": float(self.primary_frequency_khz),
            "time_budget_s": None if self.time_budget_s is None else float(self.time_budget_s),
            "precision": float(self.precision),
            "min_angle_deg": float(self.min_angle_deg),
            "acsolver": int(self.acsolver),
        }


# ---------------------------------------------------------------------------
# Pure helpers (unit-testable without FEMM)
# ---------------------------------------------------------------------------


def layer_centers_mm(cfg: MultilayerScanConfig) -> list[float]:
    """y centres (mm) of layers L1..L4, bottom to top, stack centred on y = 0."""
    return [float((k - 0.5 * (cfg.n_layers - 1)) * cfg.layer_pitch_mm) for k in range(cfg.n_layers)]


def layer_currents_peak(cfg: MultilayerScanConfig, topology: str) -> tuple[float, ...]:
    """Prescribed real peak current (A) of L1..L4 for ``topology``."""
    if topology not in SIGN_PATTERNS:
        raise ValueError(f"unknown topology {topology!r}; expected one of {sorted(SIGN_PATTERNS)}")
    return tuple(float(s * cfg.current_per_layer_peak_a) for s in SIGN_PATTERNS[topology])


def case_id_for(topology: str, thickness_mm: float, frequency_khz: float, mesh_tag: str) -> str:
    if topology not in SIGN_PATTERNS:
        raise ValueError(f"unknown topology {topology!r}")
    if mesh_tag not in ("fine", "coarse"):
        raise ValueError(f"mesh_tag must be 'fine' or 'coarse', got {mesh_tag!r}")
    cid = f"{topology}_t{_num_tag(thickness_mm)}mm_f{_num_tag(frequency_khz)}khz_{mesh_tag}"
    if _safe_tag(cid) != cid:
        raise ValueError(f"case id {cid!r} is not ASCII alphanumeric/._-")
    return cid


def plan_cases(cfg: MultilayerScanConfig) -> list[dict[str, Any]]:
    """Plan order: primary fine-mesh pair, mesh-noise coarse pair, then other frequencies."""
    t = float(cfg.thickness_mm)
    pf = float(cfg.primary_frequency_khz)
    freqs = sorted(set(float(f) for f in cfg.frequencies_khz) | {pf})
    plan: list[dict[str, Any]] = []

    def add(topology: str, frequency_khz: float, mesh_tag: str, role: str, mesh_mm: float, required: bool) -> None:
        plan.append(
            {
                "case_id": case_id_for(topology, t, frequency_khz, mesh_tag),
                "topology": topology,
                "thickness_mm": t,
                "frequency_khz": float(frequency_khz),
                "frequency_hz": float(frequency_khz) * 1e3,
                "mesh_tag": mesh_tag,
                "mesh_copper_mm": float(mesh_mm),
                "role": role,
                "required": bool(required),
            }
        )

    for topo in TOPOLOGIES:
        add(topo, pf, "fine", "primary", cfg.mesh_copper_mm, True)
    for topo in TOPOLOGIES:
        add(topo, pf, "coarse", "mesh_check", cfg.mesh_copper_coarse_mm, True)
    for f in freqs:
        if f == pf:
            continue
        for topo in TOPOLOGIES:
            add(topo, f, "fine", "secondary_frequency", cfg.mesh_copper_mm, False)
    ids = [p["case_id"] for p in plan]
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate case ids in scan plan")
    return plan


def dowell_reference(cfg: MultilayerScanConfig, topology: str, frequency_hz: float) -> dict[str, Any]:
    """1-D Dowell layer-resolved reference for the same layer order, currents and frequency.

    FoilLayer takes *RMS* currents; FEMM prescribes peak currents, so each layer gets
    ``I_peak/sqrt(2)`` with the same sign.  Total DC loss then matches the FEMM DC
    reference exactly and F_R,total = P_ac/P_dc is directly comparable.
    """
    if not (isinstance(frequency_hz, (int, float)) and math.isfinite(frequency_hz) and frequency_hz > 0):
        raise ValueError(f"frequency_hz must be positive and finite, got {frequency_hz!r}")
    signs = SIGN_PATTERNS[topology] if topology in SIGN_PATTERNS else None
    if signs is None:
        raise ValueError(f"unknown topology {topology!r}")
    i_peak = float(cfg.current_per_layer_peak_a)
    i_rms = i_peak / math.sqrt(2.0)
    layers = [
        FoilLayer(f"L{k + 1}", cfg.thickness_m, cfg.width_m, float(signs[k]) * i_rms)
        for k in range(cfg.n_layers)
    ]
    res = foil_layer_sequence_loss(layers, float(frequency_hz), rho_ohm_m=cfg.rho_ohm_m, mu_r=cfg.mu_r)
    r_dc_layer = cfg.r_dc_layer_ohm
    r_dc_total = cfg.n_layers * r_dc_layer
    f_r_total = float(res["f_r_total"])
    total_p_dc_w_per_m = float(res["total_p_dc_w_per_m"])
    total_p_ac_w_per_m = float(res["total_p_ac_w_per_m"])
    total_p_dc_w = total_p_dc_w_per_m * cfg.depth_m
    total_p_ac_w = total_p_ac_w_per_m * cfg.depth_m
    return {
        "method": "planarmag.solvers.dowell.engine.foil_layer_sequence_loss (1-D layer-resolved Dowell foil diffusion)",
        "topology": topology,
        "frequency_hz": float(frequency_hz),
        "thickness_mm": float(cfg.thickness_mm),
        "width_mm": float(cfg.width_mm),
        "current_peak_per_layer_a": i_peak,
        "current_rms_per_layer_a": float(i_rms),
        "current_signs_bottom_to_top": [int(s) for s in signs],
        "current_mapping": DOWELL_CURRENT_MAPPING,
        "r_dc_layer_ohm": float(r_dc_layer),
        "r_dc_total_series_equiv_ohm": float(r_dc_total),
        "total_p_dc_w_per_m": total_p_dc_w_per_m,
        "total_p_ac_w_per_m": total_p_ac_w_per_m,
        "total_p_dc_w": float(total_p_dc_w),
        "total_p_ac_w": float(total_p_ac_w),
        "f_r_total": f_r_total,
        "r_ac_total_series_equiv_ohm": float(f_r_total * r_dc_total),
        "layers": [
            {
                "layer_id": str(row["layer_id"]),
                "i_rms_a": float(row["i_rms_a"]),
                "h_bottom_a_per_m": float(row["h_bottom_a_per_m"]),
                "h_top_a_per_m": float(row["h_top_a_per_m"]),
                "p_dc_w_per_m": float(row["p_dc_w_per_m"]),
                "p_ac_w_per_m": float(row["p_ac_w_per_m"]),
                "f_r": float(row["f_r"]),
            }
            for row in res["layers"]
        ],
        "limitations": str(res["limitations"]),
    }


def evaluate_case_checks(
    *,
    current_residual_rel: float,
    net_ampturn_residual_rel: float,
    block_current_residual_rel: float,
    net_block_current_residual_rel: float,
    power_identity_total_rel: float,
    per_layer_f_r: Sequence[float],
    per_layer_loss_w: Sequence[float],
    finite_complex: bool = True,
    kcl_limit: float = KCL_LIMIT,
    block_kcl_limit: float = BLOCK_KCL_LIMIT,
    power_limit: float = POWER_LIMIT,
    fr_ge_one_tol: float = FR_GE_ONE_TOL,
) -> dict[str, Any]:
    """Per-case gating checks (pure)."""
    scalars = (
        current_residual_rel,
        net_ampturn_residual_rel,
        block_current_residual_rel,
        net_block_current_residual_rel,
        power_identity_total_rel,
    )
    scalar_finite = all(isinstance(v, (int, float)) and math.isfinite(float(v)) for v in scalars)
    losses = [float(p) for p in per_layer_loss_w]
    frs = [float(f) for f in per_layer_f_r]
    finite = bool(
        finite_complex
        and scalar_finite
        and len(losses) == len(CIRCUIT_NAMES)
        and len(frs) == len(CIRCUIT_NAMES)
        and all(math.isfinite(v) for v in losses + frs)
    )

    def within(value: float, limit: float) -> bool:
        return bool(finite and 0.0 <= float(value) <= float(limit))

    current_ok = within(current_residual_rel, kcl_limit)
    net_ampturn_ok = within(net_ampturn_residual_rel, kcl_limit)
    block_current_ok = within(block_current_residual_rel, block_kcl_limit)
    net_block_current_ok = within(net_block_current_residual_rel, block_kcl_limit)
    power_identity_total_ok = within(power_identity_total_rel, power_limit)
    per_layer_nonnegative_ok = bool(finite and all(p > 0.0 for p in losses))
    f_r_ge_one_ok = bool(finite and all(f >= 1.0 - fr_ge_one_tol for f in frs))
    passed = bool(
        finite
        and current_ok
        and net_ampturn_ok
        and block_current_ok
        and net_block_current_ok
        and power_identity_total_ok
        and per_layer_nonnegative_ok
        and f_r_ge_one_ok
    )
    return {
        "finite": finite,
        "current_ok": current_ok,
        "net_ampturn_ok": net_ampturn_ok,
        "block_current_ok": block_current_ok,
        "net_block_current_ok": net_block_current_ok,
        "power_identity_total_ok": power_identity_total_ok,
        "per_layer_nonnegative_ok": per_layer_nonnegative_ok,
        "f_r_ge_one_ok": f_r_ge_one_ok,
        "kcl_limit": float(kcl_limit),
        "block_kcl_limit": float(block_kcl_limit),
        "power_limit": float(power_limit),
        "fr_ge_one_tol": float(fr_ge_one_tol),
        "passed": passed,
    }


def evaluate_mesh_check(
    fine_record: Mapping[str, Any],
    coarse_record: Mapping[str, Any],
    *,
    tolerance: float = MESH_NOISE_LIMIT,
) -> dict[str, Any]:
    """Two-mesh noise check for one topology at one frequency (pure)."""
    tf = fine_record["totals"]
    tc = coarse_record["totals"]
    r_fine = float(tf["r_ac_total_series_equiv_ohm"])
    r_coarse = float(tc["r_ac_total_series_equiv_ohm"])
    rel = (r_coarse - r_fine) / r_fine
    per_layer_rel = []
    for lf, lc in zip(fine_record["layers"], coarse_record["layers"]):
        r_f = float(lf["r_ac_from_loss_ohm"])
        r_c = float(lc["r_ac_from_loss_ohm"])
        per_layer_rel.append((r_c - r_f) / r_f)
    max_abs_layer = max(abs(v) for v in per_layer_rel)
    return {
        "topology": str(fine_record["topology"]),
        "frequency_khz": float(fine_record["frequency_khz"]),
        "fine_case_id": str(fine_record["case_id"]),
        "coarse_case_id": str(coarse_record["case_id"]),
        "fine_mesh_copper_mm": float(fine_record["mesh_copper_mm"]),
        "coarse_mesh_copper_mm": float(coarse_record["mesh_copper_mm"]),
        "fine_nodes": int(fine_record["mesh"]["nodes"]),
        "fine_elements": int(fine_record["mesh"]["elements"]),
        "coarse_nodes": int(coarse_record["mesh"]["nodes"]),
        "coarse_elements": int(coarse_record["mesh"]["elements"]),
        "f_r_total_fine": float(tf["f_r_total"]),
        "f_r_total_coarse": float(tc["f_r_total"]),
        "r_ac_total_fine_ohm": r_fine,
        "r_ac_total_coarse_ohm": r_coarse,
        "rel_diff_r_ac_total_coarse_vs_fine": float(rel),
        "max_abs_rel_diff_per_layer_r_ac": float(max_abs_layer),
        "per_layer_rel_diff": [float(v) for v in per_layer_rel],
        "tolerance": float(tolerance),
        "within_limit": bool(abs(rel) <= tolerance),
        "note": "two-mesh noise check only (fine vs coarse copper mesh); not a mesh-convergence study",
    }


def _finite_complex(c: complex) -> bool:
    return bool(math.isfinite(c.real) and math.isfinite(c.imag))


def _as_complex(value: Any, what: str) -> complex:
    """Accept ``{"re": x, "im": y}`` pairs or any number/complex and return a finite complex."""
    if isinstance(value, Mapping):
        if "re" not in value or "im" not in value:
            raise ValueError(f"{what} mapping must contain 're' and 'im', got {value!r}")
        return _complex_from(complex(float(value["re"]), float(value["im"])), what)
    return _complex_from(value, what)


def build_case_record(
    entry: Mapping[str, Any],
    rec: Mapping[str, Any],
    cfg: MultilayerScanConfig,
    dowell: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Derive the compact case record (impedances, losses, checks) from a raw FEMM readout."""
    topology = str(entry["topology"])
    signs = SIGN_PATTERNS[topology]
    i_peak = float(cfg.current_per_layer_peak_a)
    currents_set = [float(s * i_peak) for s in signs]
    centers = layer_centers_mm(cfg)
    freq = float(entry["frequency_hz"])
    r_dc_layer = cfg.r_dc_layer_ohm
    circuits = list(rec["circuits"])
    raw_layers = list(rec["layers"])
    if len(circuits) != cfg.n_layers or len(raw_layers) != cfg.n_layers:
        raise ValueError("FEMM readout does not contain exactly 4 circuits and 4 copper layers")

    out_layers: list[dict[str, Any]] = []
    finite_complex = True
    p_blocks: list[float] = []
    p_terms: list[float] = []
    q_terms: list[float] = []
    r_acs: list[float] = []
    f_rs: list[float] = []
    currents: list[complex] = []
    block_currents: list[complex] = []
    block_current_res: list[float] = []
    terminal_vs_loss_rel: list[float] = []

    for k in range(cfg.n_layers):
        c_raw = circuits[k]
        i_k = _as_complex(c_raw["current"], f"circuit {k + 1} current")
        v_k = _as_complex(c_raw["voltage"], f"circuit {k + 1} voltage")
        f_k = _as_complex(c_raw["flux_linkage"], f"circuit {k + 1} flux linkage")
        i_blk = _as_complex(raw_layers[k]["block_current"], f"layer {k + 1} block current")
        finite_complex = finite_complex and _finite_complex(i_k) and _finite_complex(v_k) and _finite_complex(f_k)
        finite_complex = finite_complex and _finite_complex(i_blk)
        if abs(i_k) == 0.0:
            raise ValueError(f"circuit {k + 1} current read back as zero; cannot form V/I")
        z_term = v_k / i_k
        s_term = 0.5 * v_k * i_k.conjugate()  # time-average complex power for peak phasors
        p_block = float(raw_layers[k]["block_resistive_loss_w"])
        i_set_k = float(currents_set[k])
        r_ac_k = p_block / (0.5 * i_set_k**2)
        f_r_k = r_ac_k / r_dc_layer
        rel_term = abs(s_term.real - p_block) / max(abs(p_block), 1e-300)

        currents.append(i_k)
        block_currents.append(i_blk)
        p_blocks.append(p_block)
        p_terms.append(float(s_term.real))
        q_terms.append(float(s_term.imag))
        r_acs.append(float(r_ac_k))
        f_rs.append(float(f_r_k))
        block_current_res.append(abs(i_blk - i_k) / abs(i_k))
        terminal_vs_loss_rel.append(float(rel_term))

        out_layers.append(
            {
                "layer_index": k + 1,
                "circuit_name": str(CIRCUIT_NAMES[k]),
                "y_center_mm": float(centers[k]),
                "current_set_peak_a": i_set_k,
                "current_femm": _complex_pair(i_k),
                "voltage_femm": _complex_pair(v_k),
                "flux_linkage": _complex_pair(f_k),
                "z_terminal_ohm": {
                    "re": float(z_term.real),
                    "im": float(z_term.imag),
                    "magnitude": float(abs(z_term)),
                    "phase_deg": float(math.degrees(cmath.phase(z_term))),
                },
                "terminal_real_power_w": float(s_term.real),
                "terminal_reactive_power_var": float(s_term.imag),
                "block_resistive_loss_w": p_block,
                "block_total_loss_w": float(raw_layers[k]["block_total_loss_w"]),
                "block_copper_area_m2": float(raw_layers[k]["copper_area_m2"]),
                "block_current": _complex_pair(i_blk),
                "r_dc_layer_ohm": float(r_dc_layer),
                "r_ac_from_loss_ohm": float(r_ac_k),
                "f_r_from_loss": float(f_r_k),
                "x_terminal_ohm": float(z_term.imag),
            }
        )

    p_dc_total = 0.5 * sum(i**2 for i in currents_set) * r_dc_layer
    p_total_block = float(sum(p_blocks))
    p_total_terminal = float(sum(p_terms))
    q_total_terminal = float(sum(q_terms))
    r_dc_total = cfg.n_layers * r_dc_layer
    r_ac_total = float(sum(r_acs))
    f_r_total = r_ac_total / r_dc_total
    sum_current = sum(currents, 0j)
    sum_block_current = sum(block_currents, 0j)
    sum_set_abs = float(sum(abs(i) for i in currents_set))
    current_residual = max(abs(currents[k] - currents_set[k]) / abs(currents_set[k]) for k in range(cfg.n_layers))
    net_residual = abs(sum_current) / sum_set_abs
    block_current_residual = max(block_current_res)
    net_block_residual = abs(sum_block_current) / sum_set_abs
    power_identity_rel = abs(p_total_block - p_total_terminal) / max(abs(p_total_terminal), 1e-300)

    checks = evaluate_case_checks(
        current_residual_rel=float(current_residual),
        net_ampturn_residual_rel=float(net_residual),
        block_current_residual_rel=float(block_current_residual),
        net_block_current_residual_rel=float(net_block_residual),
        power_identity_total_rel=float(power_identity_rel),
        per_layer_f_r=f_rs,
        per_layer_loss_w=p_blocks,
        finite_complex=finite_complex,
    )
    checks.update(
        {
            "current_residual_rel": float(current_residual),
            "net_ampturn_residual_rel": float(net_residual),
            "block_current_residual_rel": float(block_current_residual),
            "net_block_current_residual_rel": float(net_block_residual),
            "power_identity_total_rel": float(power_identity_rel),
            "block_resistive_loss_total_w": p_total_block,
            "expected_power_from_circuits_w": p_total_terminal,
            "max_per_layer_terminal_vs_loss_rel": float(max(terminal_vs_loss_rel)),
            "per_layer_terminal_vs_loss_rel": [float(v) for v in terminal_vs_loss_rel],
            "terminal_vs_loss_note": (
                "diagnostic only: with several current-driven conductors the terminal real power of one layer "
                "need not equal its own Joule loss (mutual-field power transfer); the sum over all circuits "
                "equals total block loss"
            ),
        }
    )

    delta = skin_depth(freq, cfg.rho_ohm_m, cfg.mu_r)
    dowell_block = None
    if dowell is not None:
        dowell_block = {
            "method": dowell["method"],
            "current_rms_per_layer_a": float(dowell["current_rms_per_layer_a"]),
            "r_dc_layer_ohm": float(dowell["r_dc_layer_ohm"]),
            "r_dc_total_series_equiv_ohm": float(dowell["r_dc_total_series_equiv_ohm"]),
            "total_p_dc_w": float(dowell["total_p_dc_w"]),
            "total_p_ac_w": float(dowell["total_p_ac_w"]),
            "f_r_total": float(dowell["f_r_total"]),
            "r_ac_total_series_equiv_ohm": float(dowell["r_ac_total_series_equiv_ohm"]),
            "per_layer_f_r": [float(row["f_r"]) for row in dowell["layers"]],
            "per_layer_p_ac_w": [float(row["p_ac_w_per_m"]) * cfg.depth_m for row in dowell["layers"]],
            "per_layer_h_bottom_a_per_m": [float(row["h_bottom_a_per_m"]) for row in dowell["layers"]],
            "per_layer_h_top_a_per_m": [float(row["h_top_a_per_m"]) for row in dowell["layers"]],
            "r_ac_over_femm_r_ac_total": float(dowell["f_r_total"] * dowell["r_dc_total_series_equiv_ohm"]) / r_ac_total
            if r_ac_total > 0
            else None,
        }

    return {
        "case_id": str(entry["case_id"]),
        "topology": topology,
        "role": str(entry["role"]),
        "required": bool(entry.get("required", False)),
        "thickness_mm": float(cfg.thickness_mm),
        "frequency_khz": float(entry["frequency_khz"]),
        "frequency_hz": freq,
        "mesh_tag": str(entry["mesh_tag"]),
        "mesh_copper_mm": float(entry["mesh_copper_mm"]),
        "mesh_air_mm": float(cfg.mesh_air_mm),
        "depth_m": float(cfg.depth_m),
        "solved": True,
        "femm_problem_info": rec.get("femm_problem_info"),
        "mesh": {"nodes": int(rec["mesh"]["nodes"]), "elements": int(rec["mesh"]["elements"])},
        "skin_depth_m": float(delta),
        "penetration_ratio_delta": float(cfg.thickness_m / delta),
        "layer_centers_mm": [float(v) for v in centers],
        "current_distribution_set_peak_a": [float(v) for v in currents_set],
        "r_dc_layer_ohm": float(r_dc_layer),
        "layers": out_layers,
        "totals": {
            "p_dc_w": float(p_dc_total),
            "p_total_block_loss_w": p_total_block,
            "p_total_terminal_w": p_total_terminal,
            "q_total_terminal_var": q_total_terminal,
            "r_dc_layer_ohm": float(r_dc_layer),
            "r_dc_total_series_equiv_ohm": float(r_dc_total),
            "r_ac_total_series_equiv_ohm": r_ac_total,
            "f_r_total": float(f_r_total),
            "sum_current_a": _complex_pair(sum_current),
            "sum_block_current_a": _complex_pair(sum_block_current),
            "current_rms_set_a": [float(abs(i) / math.sqrt(2.0)) for i in currents_set],
        },
        "dowell_1d": dowell_block,
        "checks": checks,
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
        "topology": str(entry["topology"]),
        "role": str(entry["role"]),
        "required": bool(entry.get("required", False)),
        "thickness_mm": float(entry["thickness_mm"]),
        "frequency_khz": float(entry["frequency_khz"]),
        "frequency_hz": float(entry["frequency_hz"]),
        "mesh_tag": str(entry["mesh_tag"]),
        "mesh_copper_mm": float(entry["mesh_copper_mm"]),
        "solved": False,
        "femm_problem_info": None,
        "mesh": None,
        "skin_depth_m": None,
        "penetration_ratio_delta": None,
        "layer_centers_mm": None,
        "current_distribution_set_peak_a": None,
        "r_dc_layer_ohm": None,
        "layers": None,
        "totals": None,
        "dowell_1d": None,
        "checks": None,
        "raw_files": [],
        "timings_s": None,
        "error": {"stage": str(stage), "message": str(message)},
    }


def summarize_scan(
    cases: Sequence[Mapping[str, Any]],
    cfg: MultilayerScanConfig,
    *,
    raw_cleanup: Mapping[str, Any] | None = None,
    limitations: Sequence[str] | None = None,
    mesh_noise_limit: float = MESH_NOISE_LIMIT,
) -> dict[str, Any]:
    """Aggregate FEMM results and the same-basis Dowell comparison (pure)."""
    solved = [c for c in cases if c.get("solved") is True]
    passed = [c for c in solved if (c.get("checks") or {}).get("passed") is True]
    fine_by_key = {
        (str(c["topology"]), float(c["frequency_khz"])): c
        for c in solved
        if c.get("mesh_tag") == "fine" and c.get("totals") is not None
    }
    coarse_by_key = {
        (str(c["topology"]), float(c["frequency_khz"])): c
        for c in solved
        if c.get("mesh_tag") == "coarse" and c.get("totals") is not None
    }
    freqs = sorted({float(c["frequency_khz"]) for c in solved if c.get("mesh_tag") == "fine"})

    femm_totals: dict[str, dict[str, Any]] = {}
    comparisons: dict[str, dict[str, Any]] = {}
    for f in freqs:
        fk = _freq_key(f)
        femm_totals[fk] = {}
        for topo in TOPOLOGIES:
            c = fine_by_key.get((topo, f))
            if c is None:
                continue
            t = c["totals"]
            femm_totals[fk][topo] = {
                "case_id": str(c["case_id"]),
                "r_ac_total_ohm": float(t["r_ac_total_series_equiv_ohm"]),
                "r_dc_total_ohm": float(t["r_dc_total_series_equiv_ohm"]),
                "f_r_total": float(t["f_r_total"]),
                "p_total_w": float(t["p_total_block_loss_w"]),
                "p_dc_w": float(t["p_dc_w"]),
                "per_layer_f_r": [float(l["f_r_from_loss"]) for l in c["layers"]],
                "per_layer_p_block_w": [float(l["block_resistive_loss_w"]) for l in c["layers"]],
                "per_layer_z_terminal_ohm": [
                    {"re": float(l["z_terminal_ohm"]["re"]), "im": float(l["z_terminal_ohm"]["im"])}
                    for l in c["layers"]
                ],
                "dowell_f_r_total": None
                if c.get("dowell_1d") is None
                else float(c["dowell_1d"]["f_r_total"]),
            }

        cb = fine_by_key.get(("block", f))
        ci = fine_by_key.get(("interleaved", f))
        if cb is None or ci is None:
            comparisons[fk] = {
                "available": False,
                "reason": "both block and interleaved fine-mesh cases are required for a topology comparison",
            }
            continue
        tb, ti = cb["totals"], ci["totals"]
        db, di = cb.get("dowell_1d"), ci.get("dowell_1d")
        femm_ratio = float(ti["r_ac_total_series_equiv_ohm"]) / float(tb["r_ac_total_series_equiv_ohm"])
        entry: dict[str, Any] = {
            "available": True,
            "frequency_khz": f,
            "femm": {
                "block": {
                    "case_id": str(cb["case_id"]),
                    "f_r_total": float(tb["f_r_total"]),
                    "r_ac_total_ohm": float(tb["r_ac_total_series_equiv_ohm"]),
                    "p_total_w": float(tb["p_total_block_loss_w"]),
                    "per_layer_f_r": [float(l["f_r_from_loss"]) for l in cb["layers"]],
                },
                "interleaved": {
                    "case_id": str(ci["case_id"]),
                    "f_r_total": float(ti["f_r_total"]),
                    "r_ac_total_ohm": float(ti["r_ac_total_series_equiv_ohm"]),
                    "p_total_w": float(ti["p_total_block_loss_w"]),
                    "per_layer_f_r": [float(l["f_r_from_loss"]) for l in ci["layers"]],
                },
                "ratio_interleaved_over_block": femm_ratio,
                "interleaved_reduction_pct": float((1.0 - femm_ratio) * 100.0),
                "interleaved_lower_loss": bool(femm_ratio < 1.0),
            },
            "dowell": None,
            "relative_difference_femm_vs_dowell": None,
            "trend_agrees": None,
        }
        if db is not None and di is not None:
            dow_ratio = float(di["f_r_total"]) / float(db["f_r_total"])
            entry["dowell"] = {
                "block": {
                    "f_r_total": float(db["f_r_total"]),
                    "r_ac_total_ohm": float(db["r_ac_total_series_equiv_ohm"]),
                    "p_total_w": float(db["total_p_ac_w"]),
                    "per_layer_f_r": [float(v) for v in db["per_layer_f_r"]],
                },
                "interleaved": {
                    "f_r_total": float(di["f_r_total"]),
                    "r_ac_total_ohm": float(di["r_ac_total_series_equiv_ohm"]),
                    "p_total_w": float(di["total_p_ac_w"]),
                    "per_layer_f_r": [float(v) for v in di["per_layer_f_r"]],
                },
                "ratio_interleaved_over_block": float(dow_ratio),
                "interleaved_reduction_pct": float((1.0 - dow_ratio) * 100.0),
                "interleaved_lower_loss": bool(dow_ratio < 1.0),
            }
            entry["relative_difference_femm_vs_dowell"] = {
                "definition": "(f_r_total_FEMM - f_r_total_Dowell) / f_r_total_Dowell; same current distribution and DC-loss basis",
                "block": float((tb["f_r_total"] - db["f_r_total"]) / db["f_r_total"]),
                "interleaved": float((ti["f_r_total"] - di["f_r_total"]) / di["f_r_total"]),
            }
            entry["trend_agrees"] = bool(entry["femm"]["interleaved_lower_loss"] == entry["dowell"]["interleaved_lower_loss"])
        comparisons[fk] = entry

    # topology trend over frequencies where both FEMM and Dowell comparisons exist
    agree_flags = [bool(v["trend_agrees"]) for v in comparisons.values() if v.get("trend_agrees") is not None]
    femm_lower_flags = [bool(v["femm"]["interleaved_lower_loss"]) for v in comparisons.values() if v.get("femm") is not None]
    dowell_lower_flags = [
        bool(v["dowell"]["interleaved_lower_loss"]) for v in comparisons.values() if v.get("dowell") is not None
    ]
    topology_trend = {
        "hypothesis": "interleaved layer order has lower AC/proximity loss than block for the same ±0.5 A peak per layer distribution",
        "frequencies_compared": sorted(float(k) for k, v in comparisons.items() if v.get("femm") is not None),
        "femm_interleaved_lower_all": bool(femm_lower_flags and all(femm_lower_flags)),
        "dowell_interleaved_lower_all": bool(dowell_lower_flags and all(dowell_lower_flags)),
        "trend_agrees_all": bool(agree_flags and all(agree_flags)),
        "gating": False,
        "note": "physical trend observation, not a solver-validity gate; FEMM 2-D and Dowell 1-D values are reported separately",
    }

    # interpretation: separate observed numbers from hypotheses about their cause
    rel_items = {
        fk: v["relative_difference_femm_vs_dowell"]
        for fk, v in comparisons.items()
        if v.get("relative_difference_femm_vs_dowell") is not None
    }
    femm_below_dowell_all = bool(
        rel_items and all(v["block"] < 0.0 and v["interleaved"] < 0.0 for v in rel_items.values())
    )
    reduction_pairs = {
        fk: {
            "femm_interleaved_reduction_pct": v["femm"]["interleaved_reduction_pct"],
            "dowell_interleaved_reduction_pct": v["dowell"]["interleaved_reduction_pct"],
        }
        for fk, v in comparisons.items()
        if v.get("dowell") is not None
    }
    femm_reduction_smaller_all = bool(
        reduction_pairs
        and all(
            v["femm_interleaved_reduction_pct"] < v["dowell_interleaved_reduction_pct"] for v in reduction_pairs.values()
        )
    )
    interpretation = {
        "observed": {
            "interleaved_lower_than_block_in_femm_all_frequencies": bool(femm_lower_flags and all(femm_lower_flags)),
            "interleaved_lower_than_block_in_dowell_all_frequencies": bool(dowell_lower_flags and all(dowell_lower_flags)),
            "femm_f_r_total_below_dowell_for_both_topologies_all_frequencies": femm_below_dowell_all,
            "relative_difference_femm_vs_dowell": rel_items,
            "interleaved_reduction_pct_by_frequency": reduction_pairs,
            "femm_relative_reduction_smaller_than_dowell_all_frequencies": femm_reduction_smaller_all,
        },
        "hypothesis_not_independently_verified": (
            "In this open, core-less 2-D geometry the return flux can spread around the foil edges, so the tangential "
            "field between layers is expected to be weaker than the 1-D closed-window MMF assumed by Dowell. That would "
            "lower FEMM F_R below Dowell for both layer orders and relieve the block arrangement (whose 1-D penalty comes "
            "from the strongest inner-layer field) slightly more, consistent with the observed smaller FEMM reduction "
            "(~62-64% vs ~67%). 2-D finite-width edge crowding adds loss (visible in the V0.1.4 isolated-foil scan) but "
            "appears outweighed here. This explanation is an inference, not a measured field distribution; confirming it "
            "needs B/H field sampling or a core-included model."
        ),
        "boundary": (
            "The comparable conclusions from this probe are the direction (interleaved < block) and the rough size of the "
            "relative benefit; absolute FEMM-vs-Dowell F_R offsets (-16% to -30% here) reflect the different boundary "
            "conditions/geometry assumptions and are not a validation of either model against experiment."
        ),
    }

    # mesh noise check at primary frequency for each topology
    mesh_pairs: list[dict[str, Any]] = []
    pf = float(cfg.primary_frequency_khz)
    for topo in TOPOLOGIES:
        cf = fine_by_key.get((topo, pf))
        cc = coarse_by_key.get((topo, pf))
        if cf is None or cc is None:
            mesh_pairs.append(
                {
                    "topology": topo,
                    "frequency_khz": pf,
                    "available": False,
                    "within_limit": None,
                    "tolerance": float(mesh_noise_limit),
                }
            )
            continue
        rec = evaluate_mesh_check(cf, cc, tolerance=mesh_noise_limit)
        rec["available"] = True
        mesh_pairs.append(rec)
    mesh_available = bool(mesh_pairs and all(p.get("available") is True for p in mesh_pairs))
    mesh_within = [bool(p.get("within_limit")) for p in mesh_pairs if p.get("available") is True]
    mesh_check = {
        "frequency_khz": pf,
        "tolerance": float(mesh_noise_limit),
        "available": mesh_available,
        "all_within_limit": bool(mesh_available and all(mesh_within)),
        "pairs": mesh_pairs,
        "note": "simple two-mesh noise check (fine vs coarse copper mesh) at the primary frequency; not a full convergence study",
    }

    def max_check(key: str) -> float | None:
        vals = [
            float(c["checks"][key])
            for c in solved
            if (c.get("checks") or {}).get(key) is not None and math.isfinite(float(c["checks"][key]))
        ]
        return max(vals) if vals else None

    nodes = [int(c["mesh"]["nodes"]) for c in solved if c.get("mesh")]
    elems = [int(c["mesh"]["elements"]) for c in solved if c.get("mesh")]

    return {
        "cases_recorded": len(cases),
        "cases_solved": len(solved),
        "cases_passed_checks": len(passed),
        "femm_by_frequency_khz": femm_totals,
        "comparison": {
            "definitions": {
                "current_distribution": CURRENT_DISTRIBUTION_NOTE,
                "total_resistance_and_dc_reference": TOTAL_RESISTANCE_DEFINITION,
                "dowell_current_mapping": DOWELL_CURRENT_MAPPING,
                "f_r_total": "F_R,total = R_ac_total/R_dc_total = P_ac/P_dc for the same current distribution; FEMM P_ac is the time-average block loss (type 4) and P_dc = 0.5*sum(I_set,k^2)*R_dc_layer",
            },
            "by_frequency_khz": comparisons,
            "topology_trend": topology_trend,
            "interpretation": interpretation,
        },
        "mesh_check": mesh_check,
        "checks": {
            "max_current_residual_rel": max_check("current_residual_rel"),
            "max_net_ampturn_residual_rel": max_check("net_ampturn_residual_rel"),
            "max_block_current_residual_rel": max_check("block_current_residual_rel"),
            "max_net_block_current_residual_rel": max_check("net_block_current_residual_rel"),
            "max_power_identity_total_rel": max_check("power_identity_total_rel"),
            "max_per_layer_terminal_vs_loss_rel_diagnostic": max_check("max_per_layer_terminal_vs_loss_rel"),
            "limits": {
                "kcl_current_rel": KCL_LIMIT,
                "kcl_block_current_rel": BLOCK_KCL_LIMIT,
                "power_identity_rel": POWER_LIMIT,
                "fr_ge_one_tol": FR_GE_ONE_TOL,
                "mesh_noise_rel": float(mesh_noise_limit),
            },
            "all_solved_cases_passed": bool(len(solved) > 0 and len(passed) == len(solved)),
            "all_per_layer_loss_positive": bool(
                len(solved) > 0 and all((c.get("checks") or {}).get("per_layer_nonnegative_ok") is True for c in solved)
            ),
            "all_per_layer_f_r_ge_one": bool(
                len(solved) > 0 and all((c.get("checks") or {}).get("f_r_ge_one_ok") is True for c in solved)
            ),
        },
        "mesh": {
            "cases": len(solved),
            "nodes_min": min(nodes) if nodes else None,
            "nodes_max": max(nodes) if nodes else None,
            "elements_min": min(elems) if elems else None,
            "elements_max": max(elems) if elems else None,
        },
        "raw_cleanup": dict(raw_cleanup) if raw_cleanup is not None else None,
        "limitations": list(limitations) if limitations is not None else [],
    }


def classify_status(
    cases: Sequence[Mapping[str, Any]],
    plan: Sequence[Mapping[str, Any]],
    *,
    environment_available: bool = True,
    live_error: str | None = None,
    extra_checks: Mapping[str, bool] | None = None,
) -> str:
    """Three-state classification: VERIFIED_LIVE_AC / FAILED / UNVERIFIED."""
    if not environment_available:
        return STATUS_UNVERIFIED
    if not cases:
        return STATUS_UNVERIFIED
    if live_error is not None:
        return STATUS_UNVERIFIED
    any_solved = any(c.get("solved") is True for c in cases)
    if not any_solved:
        return STATUS_UNVERIFIED
    for c in cases:
        if c.get("solved") is not True or (c.get("checks") or {}).get("passed") is not True:
            return STATUS_FAILED
    recorded = {str(c["case_id"]) for c in cases}
    required = {str(p["case_id"]) for p in plan if p.get("required")}
    if not required <= recorded:
        return STATUS_UNVERIFIED
    if extra_checks and not all(bool(v) for v in extra_checks.values()):
        return STATUS_FAILED
    return STATUS_VERIFIED


def _limitations(cfg: MultilayerScanConfig) -> list[str]:
    return [
        "2-D planar extrusion (depth = %.3f m) of a 4-layer foil stack; no 3-D terminations, vias, leads, core window or end effects."
        % cfg.depth_m,
        "Layers are separated by %.2f mm vacuum/air gaps and surrounded by air; the no-core return flux closes through air and the A = 0 outer box, so the 1-D closed-window MMF boundary conditions assumed by Dowell are only approximated."
        % cfg.layer_gap_mm,
        "Finite foil width %.1f mm x thickness %.2f mm in a %g mm x %g mm core-less air box: 2-D finite-width edge crowding and open-window return flux (no closed magnetic window) both differ from the infinite-width 1-D closed-window Dowell assumptions, so absolute F_R values are not expected to match 1-D; the layer-order direction and relative benefit are the primary comparison."
        % (cfg.width_mm, cfg.thickness_mm, 2 * cfg.box_half_x_mm, 2 * cfg.box_half_y_mm),
        "Each layer is an independent series circuit with a prescribed real peak current (±%.2f A/layer). Terminal complex power per layer and per-layer Joule loss (block integral) are both recorded because mutual-field power transfer can make them differ layer by layer; only their sum is the total loss identity."
        % cfg.current_per_layer_peak_a,
        "One fixed copper mesh (fine %.3f mm / coarse %.3f mm) and air mesh %.3f mm per case; the coarse pair is a two-mesh noise check only (tolerance %.0f%%), not a mesh-convergence proof."
        % (cfg.mesh_copper_mm, cfg.mesh_copper_coarse_mm, cfg.mesh_air_mm, MESH_NOISE_LIMIT * 100),
        "Copper rho is fixed at the 20 degC constant 1.724e-8 ohm*m; no temperature rise, thermal coupling, dielectric loss, core loss or hysteresis is modeled.",
        "Each case is one monochromatic time-harmonic solve at a single frequency; no harmonics, no transient and no experimental validation are included.",
        "L2_FEMM_2D_AC bounded research probe for FEMM-vs-Dowell trend comparison only: NOT a production AC adapter, NOT surrogate training data, and NOT_RELEASED for hardware.",
        "Raw .fem/.ans files were hashed and deleted after the run; only the cleanup manifest is kept, so re-inspection requires a script rerun.",
    ]


# ---------------------------------------------------------------------------
# Real FEMM solve
# ---------------------------------------------------------------------------


def simulate_multilayer_case(
    cfg: MultilayerScanConfig,
    entry: Mapping[str, Any],
    work_dir: str | Path,
    *,
    session: FemmSession | None = None,
) -> dict[str, Any]:
    """Build, solve and read back one real FEMM magnetics case for the 4-layer stack.

    Raises :class:`FemmAcProbeError` with the real FEMM/pyfemm message on any failure.
    When ``session`` is given it is reused and left open.
    """
    topology = str(entry["topology"])
    freq = float(entry["frequency_hz"])
    if not (isinstance(freq, (int, float)) and math.isfinite(freq) and freq > 0):
        raise ValueError(f"frequency_hz must be positive and finite, got {freq!r}")
    mesh_cu_mm = float(entry["mesh_copper_mm"])
    if not (math.isfinite(mesh_cu_mm) and 0 < mesh_cu_mm <= cfg.thickness_mm):
        raise ValueError(f"invalid copper mesh size {mesh_cu_mm!r}")
    work = Path(work_dir)
    if not str(work).isascii():
        raise FemmAcProbeError("setup", f"work_dir must be an ASCII path for FEMM, got {work}", str(entry["case_id"]))
    work.mkdir(parents=True, exist_ok=True)
    tag = _safe_tag(str(entry["case_id"]))
    fem_path = work / f"{tag}.fem"
    t0 = time.perf_counter()
    own_session = session is None
    sess = session if session is not None else FemmSession()
    if own_session:
        sess.__enter__()
    stage = "setup"
    try:
        femm = sess.femm
        try:
            femm.newdocument(0)  # 0 = magnetics
            # (freq, units, type, precision, depth, minangle, acsolver)
            femm.mi_probdef(
                freq,
                "millimeters",
                "planar",
                float(cfg.precision),
                cfg.depth_m * 1e3,
                float(cfg.min_angle_deg),
                int(cfg.acsolver),
            )
            # mi_addmaterial(name, mux, muy, hc, J, Cduct[MS/m], lamd, phih, lamfill, lamtype, phihx, phihy, nstr, dwire)
            femm.mi_addmaterial(
                "CopperAC",
                float(cfg.mu_r),
                float(cfg.mu_r),
                0.0,
                0.0,
                float(cfg.sigma_ms_per_m),
                0.0,
                0.0,
                1.0,
                0,
                0.0,
                0.0,
                0,
                0.0,
            )
            femm.mi_addmaterial("AirAC", 1.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0, 0.0, 0.0, 0, 0.0)
            currents = layer_currents_peak(cfg, topology)
            for name, i_set in zip(CIRCUIT_NAMES, currents):
                femm.mi_addcircprop(name, float(i_set), 1)  # series circuit, prescribed real peak current

            w_mm = float(cfg.width_mm)
            t_mm = float(cfg.thickness_mm)
            bx = float(cfg.box_half_x_mm)
            by = float(cfg.box_half_y_mm)
            centers = layer_centers_mm(cfg)
            # Outer air box
            femm.mi_addnode(-bx, -by)
            femm.mi_addnode(bx, -by)
            femm.mi_addnode(bx, by)
            femm.mi_addnode(-bx, by)
            femm.mi_addsegment(-bx, -by, bx, -by)
            femm.mi_addsegment(bx, -by, bx, by)
            femm.mi_addsegment(bx, by, -bx, by)
            femm.mi_addsegment(-bx, by, -bx, -by)
            # Copper foils (disjoint rectangles separated by air gaps)
            hw, ht = 0.5 * w_mm, 0.5 * t_mm
            for yc in centers:
                y0, y1 = yc - ht, yc + ht
                femm.mi_addnode(-hw, y0)
                femm.mi_addnode(hw, y0)
                femm.mi_addnode(hw, y1)
                femm.mi_addnode(-hw, y1)
                femm.mi_addsegment(-hw, y0, hw, y0)
                femm.mi_addsegment(hw, y0, hw, y1)
                femm.mi_addsegment(hw, y1, -hw, y1)
                femm.mi_addsegment(-hw, y1, -hw, y0)
            # Block properties: each copper layer on its own series circuit
            for k, yc in enumerate(centers):
                femm.mi_addblocklabel(0.0, float(yc))
                femm.mi_selectlabel(0.0, float(yc))
                # mi_setblockprop(blockname, automesh, meshsize[mm], incirc, magdir, group, turns)
                femm.mi_setblockprop("CopperAC", 0, mesh_cu_mm, CIRCUIT_NAMES[k], 0, 0, 1)
                femm.mi_clearselected()
            # Air block label well above the stack
            air_y = 0.65 * by
            femm.mi_addblocklabel(0.0, float(air_y))
            femm.mi_selectlabel(0.0, float(air_y))
            femm.mi_setblockprop("AirAC", 0, float(cfg.mesh_air_mm), "<None>", 0, 0, 0)
            femm.mi_clearselected()
            # Homogeneous Dirichlet outer boundary: A = 0 (Prescribed A, A0=0, BdryFormat=0)
            femm.mi_addboundprop("A0", 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0)
            for sx, sy in ((0.0, -by), (bx, 0.0), (0.0, by), (-bx, 0.0)):
                femm.mi_selectsegment(float(sx), float(sy))
                femm.mi_setsegmentprop("A0", 0.0, 0, 0, 0)
                femm.mi_clearselected()
        except Exception as exc:
            raise FemmAcProbeError("setup", f"{type(exc).__name__}: {exc}", tag) from exc

        stage = "analyze"
        setup_s = time.perf_counter() - t0
        t_solve = time.perf_counter()
        try:
            femm.mi_saveas(str(fem_path))
            femm.mi_analyze(1)  # 1 = run solver minimized, blocking until finished
        except Exception as exc:
            raise FemmAcProbeError("analyze", f"{type(exc).__name__}: {exc}", tag) from exc
        solve_s = time.perf_counter() - t_solve

        stage = "readout"
        try:
            femm.mi_loadsolution()
            problem_info = list(femm.mo_getprobleminfo())
            nodes = int(femm.mo_numnodes())
            elements = int(femm.mo_numelements())
            circuits: list[dict[str, Any]] = []
            for name in CIRCUIT_NAMES:
                raw = list(femm.mo_getcircuitproperties(name))
                if len(raw) < 3:
                    raise ValueError(f"mo_getcircuitproperties({name!r}) returned {raw!r}, expected [current, volts, flux]")
                circuits.append(
                    {
                        "name": name,
                        "current": _complex_pair(_complex_from(raw[0], f"{name} circuit current")),
                        "voltage": _complex_pair(_complex_from(raw[1], f"{name} circuit voltage")),
                        "flux_linkage": _complex_pair(_complex_from(raw[2], f"{name} circuit flux linkage")),
                    }
                )
            layers_raw: list[dict[str, Any]] = []
            for k, yc in enumerate(layer_centers_mm(cfg)):
                femm.mo_selectblock(0.0, float(yc))
                b_resistive = _complex_from(femm.mo_blockintegral(4), f"layer {k + 1} resistive loss")
                b_total = _complex_from(femm.mo_blockintegral(6), f"layer {k + 1} total loss")
                b_energy = _complex_from(femm.mo_blockintegral(2), f"layer {k + 1} magnetic energy")
                b_area = _complex_from(femm.mo_blockintegral(5), f"layer {k + 1} block area")
                b_current = _complex_from(femm.mo_blockintegral(7), f"layer {k + 1} block current")
                b_aj = _complex_from(femm.mo_blockintegral(0), f"layer {k + 1} A.J integral")
                femm.mo_clearblock()
                layers_raw.append(
                    {
                        "layer_index": k + 1,
                        "y_center_mm": float(yc),
                        "block_resistive_loss_w": float(b_resistive.real),
                        "block_resistive_loss_imag": float(b_resistive.imag),
                        "block_total_loss_w": float(b_total.real),
                        "magnetic_energy_j": float(b_energy.real),
                        "copper_area_m2": float(b_area.real),
                        "block_current": _complex_pair(b_current),
                        "aj_block_integral": _complex_pair(b_aj),
                    }
                )
        except FemmAcProbeError:
            raise
        except Exception as exc:
            raise FemmAcProbeError("readout", f"{type(exc).__name__}: {exc}", tag) from exc
    finally:
        try:
            f = sess.femm if (sess is not None and getattr(sess, "_femm", None) is not None) else None
            if f is not None:
                try:
                    f.mo_close()
                except Exception:
                    pass
                try:
                    f.mi_close()
                except Exception:
                    pass
        except Exception:
            pass
        if own_session:
            sess.__exit__(None, None, None)

    return {
        "case_id": tag,
        "frequency_hz": freq,
        "mesh_copper_mm": mesh_cu_mm,
        "mesh_air_mm": float(cfg.mesh_air_mm),
        "femm_problem_info": problem_info,
        "mesh": {"nodes": nodes, "elements": elements},
        "circuits": circuits,
        "layers": layers_raw,
        "raw_files": {"fem": fem_path.name, "ans": f"{tag}.ans"},
        "timings_s": {"setup": float(setup_s), "solve": float(solve_s), "total": float(time.perf_counter() - t0)},
    }


# ---------------------------------------------------------------------------
# Driver, artifacts and markdown
# ---------------------------------------------------------------------------


def _hash_file_robust(path: Path, chunk_size: int = 65536, attempts: int = 3) -> str:
    """SHA-256 of one raw output file using small chunks, retrying transient MemoryError."""
    last_exc: BaseException | None = None
    for _ in range(max(1, attempts)):
        try:
            h = hashlib.sha256()
            with open(path, "rb") as f:
                while True:
                    chunk = f.read(chunk_size)
                    if not chunk:
                        break
                    h.update(chunk)
            return h.hexdigest()
        except MemoryError as exc:  # pragma: no cover - environment-dependent
            last_exc = exc
            gc.collect()
            time.sleep(0.5)
    assert last_exc is not None
    raise last_exc


def _collect_manifest_robust(run_dir: Path) -> list[dict[str, Any]]:
    """Same manifest layout as ac_probe._collect_manifest, with small-chunk retrying hashing."""
    files: list[dict[str, Any]] = []
    if not run_dir.exists():
        return files
    for p in sorted(run_dir.rglob("*")):
        if p.is_file():
            files.append(
                {
                    "name": p.relative_to(run_dir).as_posix(),
                    "bytes": p.stat().st_size,
                    "sha256": _hash_file_robust(p),
                    "deleted": False,
                }
            )
    return files


def _load_prior_cleanup_manifest(path: str | Path) -> dict[str, Any]:
    """Load a compact cleanup manifest of an earlier failed attempt so it stays recorded in the artifact."""
    p = Path(path)
    data = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("files"), list):
        raise ValueError(f"prior cleanup manifest {p} must be a JSON object with a 'files' list")
    for item in data["files"]:
        if not all(k in item for k in ("name", "bytes", "sha256", "deleted")):
            raise ValueError(f"prior cleanup manifest {p} has an incomplete file entry: {item!r}")
    data = dict(data)
    data["manifest_source"] = p.as_posix()
    return data


def _api_contract() -> list[dict[str, str]]:
    return [
        {"call": "femm.newdocument(0)", "purpose": "open a magnetics problem (time-harmonic planar with eddy currents at f > 0)"},
        {"call": "femm.mi_probdef(freq, 'millimeters', 'planar', precision, depth_mm, minangle, acsolver)", "purpose": "planar AC magnetics problem definition; depth = 1000 mm (1 m into the page)"},
        {"call": "femm.mi_addmaterial('CopperAC', 1, 1, 0, 0, 58.00464, 0, 0, 1, 0, 0, 0, 0, 0)", "purpose": "linear copper, Cduct in MS/m = 1/rho/1e6; 'AirAC' with zero conductivity"},
        {"call": "femm.mi_addcircprop('L1'..'L4', i_peak_k, 1)", "purpose": "four independent series circuits (1 = series), prescribed real peak currents +0.5/+0.5/-0.5/-0.5 or +0.5/-0.5/+0.5/-0.5 A"},
        {"call": "femm.mi_setblockprop('CopperAC', 0, mesh_mm, 'Lk', 0, 0, 1)", "purpose": "assign each physically disjoint copper-foil block to its own circuit, turns = 1"},
        {"call": "femm.mi_addboundprop('A0', 0,...) + mi_setsegmentprop('A0', ...)", "purpose": "homogeneous Dirichlet A = 0 on the outer 30 mm x 20 mm air box"},
        {"call": "femm.mi_saveas(path); femm.mi_analyze(1); femm.mi_loadsolution()", "purpose": "save ASCII .fem, solve, load postprocessor"},
        {"call": "femm.mo_getcircuitproperties('Lk')", "purpose": "per circuit [current, volts, flux_linkage]; complex phasors for f > 0, used for Z_k = V_k/I_k"},
        {"call": "femm.mo_selectblock(0, y_k); femm.mo_blockintegral(4/6/2/5/7/0); femm.mo_clearblock()", "purpose": "per-layer resistive loss (time-average W), total loss, magnetic energy, area, block current and A.J integral"},
    ]


def _write_outputs(result: dict[str, Any], out_path: Path, md_path: Path) -> None:
    write_json(out_path, result)
    write_text(md_path, render_markdown(result, json_path=out_path))


def run_multilayer_scan(
    config: MultilayerScanConfig | None = None,
    *,
    out_path: str | Path = DEFAULT_OUT,
    md_path: str | Path = DEFAULT_MD,
    temp_root: str | Path = DEFAULT_TEMP_ROOT,
    write_artifacts: bool = True,
    prior_cleanup_manifests: Sequence[str | Path] | None = None,
) -> dict[str, Any]:
    """Run the bounded real-FEMM 4-layer AC scan, clean raw files and optionally write JSON + MD."""
    cfg = config or MultilayerScanConfig()
    started = datetime.now(timezone.utc)
    t_all = time.perf_counter()
    out_file, md_file = Path(out_path), Path(md_path)
    tmp_root = Path(temp_root)
    if not str(tmp_root).isascii():
        raise ValueError(f"temp_root must be an ASCII path for FEMM, got {tmp_root}")
    prior_cleanups = [_load_prior_cleanup_manifest(p) for p in (prior_cleanup_manifests or [])]
    plan = plan_cases(cfg)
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

    dowell_refs: dict[str, Any] = {}
    for entry in plan:
        key = f"{entry['topology']}@{_freq_key(entry['frequency_khz'])}khz"
        if key not in dowell_refs:
            dowell_refs[key] = dowell_reference(cfg, str(entry["topology"]), float(entry["frequency_hz"]))
    dowell_compact: dict[str, Any] = dict(dowell_refs)

    meta: dict[str, Any] = {
        "timestamps_utc": {"started": started.isoformat(), "finished": None, "elapsed_s": None},
        "solver": {
            "name": "FEMM 4.2 22Oct2023 (fkern magnetics, time-harmonic planar)",
            "interface": "pyfemm mi_*/mo_* API inside one planarmag.solvers.femm.adapter.FemmSession (built-in cross-process lock + ASCII staging)",
            "femm_environment": env,
            "pyfemm_version": pyfemm_version,
            "tier_tag": "L2_FEMM_2D_AC_MULTILAYER_PROBE",
            "model_scope": "2-D planar time-harmonic magnetics with eddy currents; four isolated solid copper foils in four independent series circuits",
        },
        "model": {
            "settings": cfg.to_metadata(),
            "geometry": {
                "foil_width_x_mm": float(cfg.width_mm),
                "foil_thickness_y_mm": float(cfg.thickness_mm),
                "layer_gap_y_mm": float(cfg.layer_gap_mm),
                "n_layers": int(cfg.n_layers),
                "stack_height_mm": float(cfg.stack_height_mm),
                "layer_centers_y_mm_bottom_to_top": layer_centers_mm(cfg),
                "air_box_half_x_mm": float(cfg.box_half_x_mm),
                "air_box_half_y_mm": float(cfg.box_half_y_mm),
                "air_box_size_mm": [2.0 * cfg.box_half_x_mm, 2.0 * cfg.box_half_y_mm],
                "depth_m": float(cfg.depth_m),
                "outer_boundary": "A = 0 on all four box sides (Prescribed A, A0=0)",
            },
            "material": {
                "copper": {
                    "rho_ohm_m": float(cfg.rho_ohm_m),
                    "sigma_s_per_m": float(cfg.sigma_s_per_m),
                    "sigma_ms_per_m": float(cfg.sigma_ms_per_m),
                    "mu_r": float(cfg.mu_r),
                    "temperature_c": float(cfg.temperature_c),
                    "note": "copper rho fixed at the 20 degC constant; FEMM Cduct is passed in MS/m",
                },
                "gaps_and_air": {"relative_permeability": 1.0, "conductivity_s_per_m": 0.0, "note": "vacuum/air spacers, no dielectric or core material"},
            },
            "circuits": {
                "names_bottom_to_top": list(CIRCUIT_NAMES),
                "connection": "each layer is an independent series circuit (circuittype=1), turns=1, prescribed real peak current",
                "sign_patterns_bottom_to_top": {k: list(v) for k, v in SIGN_PATTERNS.items()},
                "current_distribution": CURRENT_DISTRIBUTION_NOTE,
                "total_resistance_and_dc_reference": TOTAL_RESISTANCE_DEFINITION,
                "r_dc_layer_ohm": float(cfg.r_dc_layer_ohm),
                "r_dc_total_series_equiv_ohm": float(cfg.n_layers * cfg.r_dc_layer_ohm),
                "p_dc_total_w": float(0.5 * cfg.n_layers * cfg.current_per_layer_peak_a**2 * cfg.r_dc_layer_ohm),
            },
            "mesh": {
                "copper_mesh_fine_mm": float(cfg.mesh_copper_mm),
                "copper_mesh_coarse_mm": float(cfg.mesh_copper_coarse_mm),
                "air_mesh_mm": float(cfg.mesh_air_mm),
                "rule": "fine copper mesh for primary and secondary-frequency cases; coarse copper mesh only for the two-mesh noise pair at the primary frequency",
            },
            "solver_settings": {
                "precision": float(cfg.precision),
                "min_angle_deg": float(cfg.min_angle_deg),
                "acsolver": int(cfg.acsolver),
                "units": "millimeters",
                "problem_type": "planar",
                "frequency_domain": "single-frequency time-harmonic (eddy currents in copper)",
            },
        },
        "grid": {
            "planned_case_ids": [p["case_id"] for p in plan],
            "primary_case_ids": [p["case_id"] for p in plan if p["role"] == "primary"],
            "mesh_check_case_ids": [p["case_id"] for p in plan if p["role"] == "mesh_check"],
            "secondary_frequency_case_ids": [p["case_id"] for p in plan if p["role"] == "secondary_frequency"],
            "required_case_ids": [p["case_id"] for p in plan if p["required"]],
            "executed_case_ids": [],
            "skipped_cases": skipped,
            "selection": None,
            "reduced_due_to_time_budget": False,
            "plan_order": "primary block/interleaved fine-mesh pair at the primary frequency, then their coarse-mesh noise pair, then any secondary frequency fine-mesh pair",
        },
        "dowell_1d_reference": dowell_compact,
        "comparison_definitions": {
            "current_distribution": CURRENT_DISTRIBUTION_NOTE,
            "total_resistance_and_dc_reference": TOTAL_RESISTANCE_DEFINITION,
            "dowell_current_mapping": DOWELL_CURRENT_MAPPING,
        },
    }
    result: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "scan_id": SCAN_ID,
        "kind": KIND,
        "status": STATUS_UNVERIFIED,
        "status_meaning": {
            STATUS_VERIFIED: "both primary topologies (block and interleaved) and the coarse-mesh noise pair solved in real FEMM, every recorded case passed its gating post-checks, and the two-mesh noise check is within tolerance",
            STATUS_FAILED: "real FEMM ran but at least one recorded case failed a gating post-check or the two-mesh noise check exceeded tolerance (see errors/cases/summary.mesh_check)",
            STATUS_UNVERIFIED: "FEMM/pyfemm unavailable, the session failed, required cases were skipped, or a real API/solver error prevented reliable AC definition/readout; no missing numbers are claimed",
        },
        "api_contract": _api_contract(),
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
                    try:
                        rec = simulate_multilayer_case(cfg, entry, run_dir, session=session)
                        case_rec = build_case_record(entry, rec, cfg, dowell=dowell_refs.get(f"{entry['topology']}@{_freq_key(entry['frequency_khz'])}khz"))
                    except FemmAcProbeError as exc:
                        cases.append(failed_case_record(entry, exc.stage, str(exc)))
                        errors.append({"stage": exc.stage, "case_id": exc.case_id or entry["case_id"], "message": str(exc)})
                        continue
                    except Exception as exc:  # unexpected real failure; recorded, never fabricated
                        cases.append(failed_case_record(entry, "unexpected", f"{type(exc).__name__}: {exc}"))
                        errors.append({"stage": "unexpected", "case_id": entry["case_id"], "message": f"{type(exc).__name__}: {exc}"})
                        continue
                    cases.append(case_rec)
                cases_phase_s = time.perf_counter() - t_cases
        except Exception as exc:  # FemmSession open/close failure (e.g. lock timeout)
            session_error = f"FemmSession failure: {type(exc).__name__}: {exc}"
            errors.append({"stage": "session", "case_id": None, "message": session_error})
            done_ids = {c["case_id"] for c in cases}
            for entry in plan:
                if entry["case_id"] not in done_ids:
                    skipped.append({"case_id": entry["case_id"], "reason": "femm_session_unavailable"})

    # ---- raw artifact manifest, per-case attachment and cleanup (always attempted) ----
    manifest: list[dict[str, Any]] = []
    manifest_error: str | None = None
    try:
        manifest = _collect_manifest_robust(run_dir)
    except Exception as exc:  # e.g. MemoryError under host memory pressure; still clean the temp dir below
        manifest_error = f"{type(exc).__name__}: {exc}"
        errors.append({"stage": "manifest", "case_id": None, "message": f"raw-file manifest hashing failed: {manifest_error}"})
    try:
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
    except Exception as exc:  # pragma: no cover - defensive; never leave raw solver files behind
        errors.append({"stage": "cleanup", "case_id": None, "message": f"{type(exc).__name__}: {exc}"})
        cleanup = {
            "total_bytes": int(sum(e["bytes"] for e in manifest)),
            "file_count": len(manifest),
            "all_deleted": bool(not run_dir.exists() and all(e.get("deleted") for e in manifest)),
        }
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
        "manifest_complete": bool(manifest_error is None and len(manifest) == 2 * sum(1 for c in cases if c.get("solved") is True)),
    }
    raw_cleanup["completed"] = bool(
        raw_cleanup["all_deleted"]
        and not raw_cleanup["run_dir_exists_after_cleanup"]
        and not raw_cleanup["temp_dir_exists_after_cleanup"]
        and raw_cleanup["manifest_complete"]
    )
    if prior_cleanups:
        raw_cleanup["prior_failed_attempts"] = prior_cleanups
    result["raw_cleanup"] = raw_cleanup
    summary_raw = {k: v for k, v in raw_cleanup.items() if k not in ("files", "prior_failed_attempts")}
    summary_raw["per_case_manifest"] = "each case.raw_files lists its .fem/.ans bytes, SHA-256 and deleted flag (2 files per solved case)"
    summary_raw["prior_failed_attempt_count"] = len(prior_cleanups)

    # ---- grid bookkeeping ----
    executed_ids = [c["case_id"] for c in cases]
    meta["grid"]["executed_case_ids"] = executed_ids
    reduced = bool(skipped)
    meta["grid"]["reduced_due_to_time_budget"] = reduced
    if not reduced:
        meta["grid"]["selection"] = f"full requested {len(plan)}-case plan executed"
    else:
        meta["grid"]["selection"] = f"reduced: executed {len(cases)} of {len(plan)} planned cases; {len(skipped)} skipped (see skipped_cases)"

    # ---- summary / status ----
    limitations = _limitations(cfg)
    summary = summarize_scan(cases, cfg, raw_cleanup=summary_raw, limitations=limitations)
    result["summary"] = summary
    mesh_check = summary["mesh_check"]
    extra_checks = {
        "mesh_check_available": bool(mesh_check.get("available")),
        "mesh_within_limit": bool(mesh_check.get("all_within_limit")),
        "raw_manifest_complete": bool(manifest_error is None),
        "raw_cleanup_completed": bool(raw_cleanup["completed"]),
    }
    if not env.get("available"):
        status = STATUS_UNVERIFIED
        rationale = "No real FEMM AC run was possible (environment unavailable); only failure evidence is recorded, no scan numbers are claimed."
    else:
        status = classify_status(cases, plan, environment_available=True, live_error=session_error, extra_checks=extra_checks)
        trend = summary["comparison"]["topology_trend"]
        if status == STATUS_VERIFIED:
            parts = []
            for fk, comp in sorted(summary["comparison"]["by_frequency_khz"].items(), key=lambda kv: float(kv[0])):
                if comp.get("available"):
                    parts.append(
                        f"{fk} kHz: FEMM F_R block {comp['femm']['block']['f_r_total']:.3f} vs interleaved {comp['femm']['interleaved']['f_r_total']:.3f} "
                        f"(ratio {comp['femm']['ratio_interleaved_over_block']:.3f}); Dowell 1-D F_R block {comp['dowell']['block']['f_r_total']:.3f} vs interleaved {comp['dowell']['interleaved']['f_r_total']:.3f} "
                        f"(ratio {comp['dowell']['ratio_interleaved_over_block']:.3f}); trend_agrees={comp['trend_agrees']}"
                    )
            rationale = (
                f"Real FEMM 4.2 planar AC magnetics solved {summary['cases_solved']}/{len(plan)} planned case(s); every recorded case passed "
                "its gating checks (finite complex V/I, prescribed-current KCL for each layer, net ampere-turn zero, block-current KCL, "
                "total power identity, per-layer block loss > 0 and F_R,k >= 1) and the coarse/fine two-mesh noise check passed. "
                "VERIFIED_LIVE_AC covers only this bounded 2-D 4-layer probe model. "
                + " | ".join(parts)
                + f". Global topology trend agrees with Dowell: {trend['trend_agrees_all']}"
            )
        elif status == STATUS_FAILED:
            bad = [c["case_id"] for c in cases if c.get("solved") is not True or (c.get("checks") or {}).get("passed") is not True]
            if not mesh_check.get("all_within_limit"):
                bad.append("mesh_noise_check")
            rationale = "Real FEMM run completed but failed/contradicted expectations: " + ", ".join(bad)
        elif session_error is not None:
            rationale = "Real FEMM session failed; see errors. Only completed case results are retained."
        elif any(c.get("solved") is not True for c in cases) and not any(c.get("solved") is True for c in cases):
            rationale = "Real FEMM cases failed; see errors/cases. No numbers are claimed for failed cases."
        elif not {p["case_id"] for p in plan if p["required"]} <= set(executed_ids):
            rationale = "Required primary/mesh-check cases were not all executed (see skipped_cases/errors); results are partial and not classified as verified."
        else:
            rationale = "Real FEMM run completed but a gating check did not pass; see summary and cases."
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


def _fmt_pct(value: float) -> str:
    return f"{value * 100:+.2f}%"


def render_markdown(result: Mapping[str, Any], *, json_path: str | Path | None = None) -> str:
    """Short human-readable summary generated strictly from the result dictionary."""
    meta = result["metadata"]
    summary = result["summary"]
    cases = result["cases"]
    raw = result["raw_cleanup"]
    settings = meta["model"]["settings"]
    circuits = meta["model"]["circuits"]
    timings = result.get("timings_s", {})
    lines: list[str] = []
    lines.append("# FEMM 2-D 交流多层箔邻近效应真实扫描（4 层，block vs interleaved）")
    lines.append("")
    lines.append(f"- **状态：`{result['status']}`** — {result['status_rationale']}")
    lines.append(f"- 生成时间（UTC）：`{meta['timestamps_utc']['finished']}`；总耗时 {timings.get('total_s', 0.0):.1f} s（取锁等待 {timings.get('session_enter_s', 0.0):.2f} s，求解阶段 {timings.get('cases_phase_s', 0.0):.1f} s）")
    lines.append(f"- 求解器：{meta['solver']['name']}；pyfemm `{meta['solver'].get('pyfemm_version')}`；经 `FemmSession` 内置跨进程锁调用")
    lines.append("- 物理口径：2-D planar 时谐磁问题（`newdocument(0)` + `mi_*`/`mo_*`），含涡流；仅是这组 4 层堆叠探针模型的实测结果，不是生产 AC 适配器，不是 3-D，也不是硬件发布（NOT_RELEASED）")
    if json_path is not None:
        lines.append(f"- 数据：`{Path(json_path).name}`（同目录），本文件由其自动生成")
    lines.append("")
    lines.append("## 模型与电路")
    lines.append("")
    lines.append(
        f"- 几何：4 层铜箔，每层宽 {settings['width_mm']:g} mm（x）× 厚 {settings['thickness_mm']:g} mm（y），层间绝缘 {settings['layer_gap_mm']:g} mm 真空间隔（电导率为 0），"
        f"堆叠总高 {settings['stack_height_mm']:g} mm，层中心 y（自下而上 L1→L4）= {', '.join(f'{v:g}' for v in meta['model']['geometry']['layer_centers_y_mm_bottom_to_top'])} mm；"
        f"空气盒 {settings['box_size_mm'][0]:g} mm × {settings['box_size_mm'][1]:g} mm，外边界 A = 0，挤出深度 depth = {settings['depth_m']:g} m"
    )
    lines.append(
        f"- 铜：ρ = {settings['rho_ohm_m']:g} Ω·m（20°C 固定），σ = {meta['model']['material']['copper']['sigma_ms_per_m']:.5f} MS/m（`mi_addmaterial` 的 Cduct 单位），μr = {settings['mu_r']:g}；"
        f"单层直流电阻 R_dc_layer = ρ·depth/(w·t) = {circuits['r_dc_layer_ohm']:.6g} Ω，4 层串联等效 R_dc_total = {circuits['r_dc_total_series_equiv_ohm']:.6g} Ω，"
        f"对应直流总损耗 P_dc = 0.5·Σ I_set,k²·R_dc_layer = {circuits['p_dc_total_w']:.6g} W"
    )
    lines.append(
        f"- 电路：每层为独立串联电路（circuittype = 1，turns = 1），施加 prescribed 实数峰值电流（L1→L4，自下而上）："
        f"block = {list(meta['model']['circuits']['sign_patterns_bottom_to_top']['block'])} × {settings['current_per_layer_peak_a']:g} A，"
        f"interleaved = {list(meta['model']['circuits']['sign_patterns_bottom_to_top']['interleaved'])} × {settings['current_per_layer_peak_a']:g} A；"
        f"即正向 2 层各 +{settings['current_per_layer_peak_a']:g} A（合计 +{2 * settings['current_per_layer_peak_a']:g} A 峰值）、反向 2 层各 −{settings['current_per_layer_peak_a']:g} A（合计 −{2 * settings['current_per_layer_peak_a']:g} A 峰值），净安匝为 0"
    )
    lines.append(
        f"- 频率：{'、'.join(f'{f:g} kHz' for f in settings['frequencies_khz'])}（主频率 {settings['primary_frequency_khz']:g} kHz）；"
        f"铜网格 fine = {settings['mesh_copper_mm']:g} mm、coarse = {settings['mesh_copper_coarse_mm']:g} mm，空气网格 {settings['mesh_air_mm']:g} mm；"
        f"precision = {settings['precision']:g}，min_angle = {settings['min_angle_deg']:g}°，acsolver = {settings['acsolver']}"
    )
    lines.append(
        "- 电阻定义：每层物理损耗取该层块积分 `mo_blockintegral(4)`，逐层 `R_ac,k = P_block,k/(0.5·I_set,k²)`、`F_R,k = R_ac,k/R_dc_layer`；"
        "总 `R_ac,total = Σ R_ac,k`（4 层同 |I| = 0.5 A 串联等效）、`F_R,total = R_ac,total/R_dc,total = P_total/P_dc`。"
        "各层 `Z_k = V_k/I_k` 为端口复阻抗；多电流源导体中单层端口实功率可与该层焦耳损耗不同（互感场功率转移），仅总和满足功率恒等式，逐层端口值与块损耗均列出"
    )
    lines.append("")
    lines.append("## 真实 FEMM 求解结果")
    lines.append("")
    if cases:
        lines.append("| case | 层序 | 频率 (kHz) | 网格 (mm) | 节点/单元 | F_R,total | R_ac,total (Ω) | P_total (W) | P_dc (W) | 最大电流残差 | 净安匝残差 | 块电流残差 | 功率恒等式残差 | 通过 |")
        lines.append("|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|")
        for c in cases:
            if c.get("solved") is not True:
                lines.append(f"| {c['case_id']} | {c['topology']} | {c['frequency_khz']:g} | {c['mesh_copper_mm']:g} | — | — | — | — | — | — | — | — | — | False（失败） |")
                continue
            t = c["totals"]
            chk = c["checks"]
            lines.append(
                f"| {c['case_id']} | {c['topology']} | {c['frequency_khz']:g} | {c['mesh_copper_mm']:g} | {c['mesh']['nodes']}/{c['mesh']['elements']} | "
                f"{t['f_r_total']:.4f} | {t['r_ac_total_series_equiv_ohm']:.6g} | {t['p_total_block_loss_w']:.6g} | {t['p_dc_w']:.6g} | "
                f"{chk['current_residual_rel']:.2e} | {chk['net_ampturn_residual_rel']:.2e} | {chk['block_current_residual_rel']:.2e} | "
                f"{chk['power_identity_total_rel']:.2e} | {chk['passed']} |"
            )
        lines.append("")
        lines.append("约定：`mo_getcircuitproperties` 返回 `[I, V, flux]`；`Z_k = V_k/I_k`；AC 下 `mo_blockintegral(4)` 为峰值电流对应的时间平均电阻损耗 `0.5·Re(V·I*)`（总功率恒等式按 4 个电路求和校验）。")
        lines.append("")
        lines.append("### 逐层读数（各已求解 case）")
        lines.append("")
        lines.append("| case | 层 | 设定峰值电流 (A) | Re(Z_k) (Ω) | Im(Z_k) (Ω) | 端口实功率 (W) | 块电阻损耗 (W) | R_ac,k (Ω) | F_R,k |")
        lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|")
        for c in cases:
            if c.get("solved") is not True:
                continue
            for lay in c["layers"]:
                lines.append(
                    f"| {c['case_id']} | L{lay['layer_index']} | {lay['current_set_peak_a']:+.2f} | {lay['z_terminal_ohm']['re']:.6g} | {lay['z_terminal_ohm']['im']:.6g} | "
                    f"{lay['terminal_real_power_w']:.6g} | {lay['block_resistive_loss_w']:.6g} | {lay['r_ac_from_loss_ohm']:.6g} | {lay['f_r_from_loss']:.4f} |"
                )
        lines.append("")
    else:
        lines.append("本次没有获得任何真实 FEMM 求解结果；未编造任何数值。")
    if result["errors"]:
        lines.append("")
        lines.append("## 错误 / API 失败记录")
        lines.append("")
        for e in result["errors"]:
            lines.append(f"- stage=`{e['stage']}` case=`{e['case_id']}`: {e['message']}")
    comp = summary["comparison"]
    lines.append("")
    lines.append("## FEMM 2-D 与 Dowell 1-D 同口径对照")
    lines.append("")
    lines.append(
        "- Dowell 口径：`planarmag.solvers.dowell.engine.FoilLayer` / `foil_layer_sequence_loss`，同厚度/宽度/频率/层序符号与 ρ；"
        "`FoilLayer` 取有效值，故每层 `I_rms = I_peak/√2`（0.5 A 峰值 → 0.353553 A RMS），两边总直流损耗完全一致（可比）"
    )
    lines.append("")
    lines.append("| 频率 (kHz) | 层序 | FEMM F_R,total | Dowell F_R,total | FEMM 相对 Dowell | FEMM P_total (W) | Dowell P_total (W) |")
    lines.append("|---:|---|---:|---:|---:|---:|---:|")
    any_comp = False
    for fk in sorted(comp["by_frequency_khz"], key=float):
        item = comp["by_frequency_khz"][fk]
        if not item.get("available"):
            continue
        any_comp = True
        for topo in TOPOLOGIES:
            fe = item["femm"][topo]
            do = (item.get("dowell") or {}).get(topo)
            dow_fr = "—" if do is None else f"{do['f_r_total']:.4f}"
            dow_p = "—" if do is None else f"{do['p_total_w']:.6g}"
            rel = "—" if do is None else _fmt_pct(item["relative_difference_femm_vs_dowell"][topo])
            lines.append(f"| {fk} | {topo} | {fe['f_r_total']:.4f} | {dow_fr} | {rel} | {fe['p_total_w']:.6g} | {dow_p} |")
    if not any_comp:
        lines.append("| — | — | — | — | — | — | — |")
    lines.append("")
    for fk in sorted(comp["by_frequency_khz"], key=float):
        item = comp["by_frequency_khz"][fk]
        if not item.get("available"):
            lines.append(f"- {fk} kHz：缺 block/interleaved 一方的 fine-mesh 结果，无法比较层序趋势")
            continue
        fe, do = item["femm"], item.get("dowell")
        if do is None:
            lines.append(f"- {fk} kHz：FEMM interleaved/block = {fe['ratio_interleaved_over_block']:.4f}（降低 {fe['interleaved_reduction_pct']:.2f}%）；无 Dowell 对照")
        else:
            lines.append(
                f"- {fk} kHz：FEMM interleaved/block = {fe['ratio_interleaved_over_block']:.4f}（邻近损耗降低 {fe['interleaved_reduction_pct']:.2f}%），"
                f"Dowell interleaved/block = {do['ratio_interleaved_over_block']:.4f}（降低 {do['interleaved_reduction_pct']:.2f}%）；"
                f"FEMM interleaved 更低 = {fe['interleaved_lower_loss']}，Dowell interleaved 更低 = {do['interleaved_lower_loss']}，趋势一致 = {item['trend_agrees']}；"
                f"绝对值偏差：block {_fmt_pct(item['relative_difference_femm_vs_dowell']['block'])}，interleaved {_fmt_pct(item['relative_difference_femm_vs_dowell']['interleaved'])}"
            )
    tt = comp["topology_trend"]
    lines.append(
        f"- 总体趋势（非门控）：预注册假设「interleaved 邻近损耗低于 block」；FEMM 全部满足 = {tt['femm_interleaved_lower_all']}，"
        f"Dowell 全部满足 = {tt['dowell_interleaved_lower_all']}，两者方向一致（全部已比频率）= {tt['trend_agrees_all']}"
    )
    lines.append("")
    lines.append("### 观测与解释（区分实测数值与推断）")
    lines.append("")
    interp = comp.get("interpretation") or {}
    obs = interp.get("observed") or {}
    if obs:
        red_parts = []
        for k, v in sorted(obs["interleaved_reduction_pct_by_frequency"].items(), key=lambda kv: float(kv[0])):
            red_parts.append(
                f"{k} kHz: FEMM {v['femm_interleaved_reduction_pct']:.2f}% vs Dowell {v['dowell_interleaved_reduction_pct']:.2f}%"
            )
        lines.append(
            f"- **观测**：FEMM 中 interleaved 在全部已比频率下低于 block = `{obs['interleaved_lower_than_block_in_femm_all_frequencies']}`；"
            f"Dowell 中同样成立 = `{obs['interleaved_lower_than_block_in_dowell_all_frequencies']}`；"
            f"FEMM 的 F_R,total 在两个层序、全部频率下都低于 Dowell = `{obs['femm_f_r_total_below_dowell_for_both_topologies_all_frequencies']}`；"
            f"interleaved 相对降低幅度（{'；'.join(red_parts)}）全部小于 Dowell = `{obs['femm_relative_reduction_smaller_than_dowell_all_frequencies']}`"
        )
    lines.append(f"- **推断（未在本探针独立验证）**：{interp.get('hypothesis_not_independently_verified', '—')}")
    lines.append(f"- **边界**：{interp.get('boundary', '—')}")
    mesh = summary["mesh_check"]
    lines.append("")
    lines.append("## 两档网格噪声检查（主频率）")
    lines.append("")
    if mesh.get("available"):
        lines.append("| 层序 | 频率 (kHz) | 细网格 (mm) | 粗网格 (mm) | 节点 细/粗 | F_R 细 | F_R 粗 | R_ac,total 相对差 (粗 vs 细) | 逐层最大相对差 | 限值 | 在限内 |")
        lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|")
        for p in mesh["pairs"]:
            if p.get("available"):
                lines.append(
                    f"| {p['topology']} | {p['frequency_khz']:g} | {p['fine_mesh_copper_mm']:g} | {p['coarse_mesh_copper_mm']:g} | "
                    f"{p['fine_nodes']}/{p['coarse_nodes']} | {p['f_r_total_fine']:.4f} | {p['f_r_total_coarse']:.4f} | "
                    f"{p['rel_diff_r_ac_total_coarse_vs_fine'] * 100:+.3f}% | {p['max_abs_rel_diff_per_layer_r_ac'] * 100:.3f}% | "
                    f"{p['tolerance'] * 100:g}% | {p['within_limit']} |"
                )
        lines.append("")
        lines.append(f"两档网格均在限内：`{mesh['all_within_limit']}`（仅为两档噪声检查，不是网格收敛性证明）")
    else:
        lines.append("两档网格噪声对不完整（见 skipped_cases / cases），无法确认网格噪声。")
    lines.append("")
    lines.append("## 校验（门控项决定状态）")
    lines.append("")
    chk = summary["checks"]
    lines.append("| 检查 | 门控 | 数值 | 限值 |")
    lines.append("|---|---|---:|---:|")
    rows = [
        ("max current residual |I_FEMM-I_set|/|I_set| (per layer max)", f"{chk['max_current_residual_rel']:.3e}" if chk['max_current_residual_rel'] is not None else "—", f"{KCL_LIMIT:g}"),
        ("max net ampere-turn |ΣI|/Σ|I_set|", f"{chk['max_net_ampturn_residual_rel']:.3e}" if chk['max_net_ampturn_residual_rel'] is not None else "—", f"{KCL_LIMIT:g}"),
        ("max block-current |I_block-I_circuit|/|I_circuit|", f"{chk['max_block_current_residual_rel']:.3e}" if chk['max_block_current_residual_rel'] is not None else "—", f"{BLOCK_KCL_LIMIT:g}"),
        ("max net block current |ΣI_block|/Σ|I_set|", f"{chk['max_net_block_current_residual_rel']:.3e}" if chk['max_net_block_current_residual_rel'] is not None else "—", f"{BLOCK_KCL_LIMIT:g}"),
        ("max total power identity |P_block-P_circuits|/P_circuits", f"{chk['max_power_identity_total_rel']:.3e}" if chk['max_power_identity_total_rel'] is not None else "—", f"{POWER_LIMIT:g}"),
        ("per-layer loss non-negative (block integral > 0)", str(chk['all_per_layer_loss_positive']), "True"),
        ("per-layer F_R,k >= 1 - 1e-6", str(chk['all_per_layer_f_r_ge_one']), "True"),
        ("two-mesh noise within tolerance", str(mesh.get("all_within_limit")), f"{mesh.get('tolerance', MESH_NOISE_LIMIT) * 100:g}%"),
    ]
    for name, val, lim in rows:
        lines.append(f"| {_md_cell(name)} | 是 | {val} | {lim} |")
    diag = chk.get("max_per_layer_terminal_vs_loss_rel_diagnostic")
    lines.append(f"| 逐层端口实功率 vs 该层块损耗最大相对差（仅诊断，非门控） | 否 | {('%.3e' % diag) if diag is not None else '—'} | — |")
    lines.append("")
    lines.append("## 原始文件与清理")
    lines.append("")
    lines.append(
        f"- 暂存根目录：`{raw['temp_root']}`；运行子目录 `{raw['run_dir']}`；共 {raw.get('file_count', 0)} 个文件 / {raw.get('total_bytes', 0)} 字节；"
        f"全部删除：`{raw.get('all_deleted')}`；运行子目录已删除：`{not raw.get('run_dir_exists_after_cleanup')}`；临时根目录已删除：`{raw.get('temp_root_removed')}`"
    )
    if raw["files"]:
        lines.append("")
        lines.append("| 文件 | 字节 | SHA-256 | 已删除 |")
        lines.append("|---|---:|---|---|")
        for f in raw["files"]:
            lines.append(f"| {f['name']} | {f['bytes']} | `{f['sha256']}` | {f['deleted']} |")
    prior = raw.get("prior_failed_attempts") or []
    if prior:
        lines.append("")
        lines.append("### 先前失败尝试的原始文件清理记录")
        lines.append("")
        for item in prior:
            lines.append(
                f"- 尝试：{_md_cell(item.get('attempt', '—'))}；运行目录 `{item.get('run_dir', '—')}`；"
                f"{item.get('file_count', len(item.get('files', [])))} 个文件 / {item.get('total_bytes', 0)} 字节；全部删除：`{item.get('all_deleted')}`；"
                f"该次尝试失败后其原始文件先按 SHA-256 记录再删除，逐文件清单见 JSON `raw_cleanup.prior_failed_attempts`"
            )
    lines.append("")
    lines.append("## 局限与边界")
    lines.append("")
    for lim in summary["limitations"]:
        lines.append(f"- {lim}")
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the bounded real-FEMM 2-D AC 4-layer foil proximity scan.")
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--md", default=str(DEFAULT_MD))
    parser.add_argument("--temp-root", default=str(DEFAULT_TEMP_ROOT))
    parser.add_argument("--thickness-mm", type=float, default=0.5)
    parser.add_argument("--frequencies-khz", default="100,400")
    parser.add_argument("--primary-frequency-khz", type=float, default=100.0)
    parser.add_argument("--time-budget-s", type=float, default=240.0)
    parser.add_argument("--no-write", action="store_true", help="run without writing JSON/MD artifacts (for testing)")
    parser.add_argument(
        "--prior-cleanup-manifest",
        action="append",
        default=[],
        help="compact cleanup manifest of an earlier failed attempt to embed in raw_cleanup.prior_failed_attempts",
    )
    args = parser.parse_args(argv)
    freqs = tuple(float(x) for x in args.frequencies_khz.split(",") if x.strip())
    cfg = MultilayerScanConfig(
        thickness_mm=args.thickness_mm,
        frequencies_khz=freqs,
        primary_frequency_khz=args.primary_frequency_khz,
        time_budget_s=None if args.time_budget_s is None or args.time_budget_s <= 0 else args.time_budget_s,
    )
    result = run_multilayer_scan(
        cfg,
        out_path=args.out,
        md_path=args.md,
        temp_root=args.temp_root,
        write_artifacts=not args.no_write,
        prior_cleanup_manifests=args.prior_cleanup_manifest,
    )
    summary = {
        "status": result["status"],
        "cases": len(result["cases"]),
        "solved": result["summary"]["cases_solved"],
        "passed": result["summary"]["cases_passed_checks"],
        "errors": result["errors"],
        "raw_files_deleted": result["raw_cleanup"].get("all_deleted"),
        "raw_total_bytes": result["raw_cleanup"].get("total_bytes"),
        "json": result["artifacts_written"].get("json"),
    }
    print(json.dumps(summary, ensure_ascii=False))
    return 0 if result["status"] == STATUS_VERIFIED else 1


if __name__ == "__main__":  # pragma: no cover - CLI entry
    raise SystemExit(main())
