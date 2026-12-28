#!/usr/bin/env python
"""Bounded real-FEMM 2-D AC 4-layer foil: 3-level copper-mesh convergence + air-mesh sensitivity (V0.1.6 probe).

What this script does
---------------------
Reuses the V0.1.5 4-layer foil geometry and circuit definition literally from
``scripts/run_femm_ac_multilayer.py`` (imported by path, never copied):
  * four identical copper foils 10 mm x 0.5 mm, 0.2 mm gaps, 30 mm x 20 mm air box,
    A = 0 outer boundary, depth 1 m, rho = 1.724e-8 ohm*m, 20 degC;
  * four independent series circuits, +-0.5 A peak per layer:
    block [+, +, -, -], interleaved [+, -, +, -];
  * the same FEMM material/block/boundary/solver setup and per-case readout
    (per-circuit complex [I, V, flux], per-layer block integrals, mesh counts).

It adds only what V0.1.5 lacked:
  * three copper block mesh levels (coarse -> fine) for BOTH topologies at 100 kHz
    (default 0.035 / 0.020 / 0.012 mm; the first two reproduce the V0.1.5 overlap);
  * an air-mesh sensitivity pair at the finest copper level (0.25 mm standard vs
    0.50 mm coarse air mesh), same copper mesh/topology/frequency;
  * pre-registered convergence / sensitivity thresholds recorded in JSON before
    inspecting the results (1.5% total F_R, 2.0% max per-layer R_ac,k, 1.5% air mesh);
  * per-level nodes/elements, per-layer and total complex V/I, losses, F_R, KCL /
    block-KCL / power residuals, timing, mesh-growth ratios, finest-two relative
    changes, and a same-basis Dowell 1-D comparison at every level;
  * a read-only reproducibility check against the delivered V0.1.5 artifact
    (SHA-256 before/after + overlapping cases block/interleaved 0.035/0.020 mm).

Honesty boundaries
------------------
* Bounded L2 FEMM 2-D planar AC research probe only: NOT a production AC adapter,
  NOT surrogate training data, NOT a 3-D model, and NOT_RELEASED for hardware.
* No core, winding window, vias/leads/terminations/end effects, dielectric loss or
  thermal model; the A = 0 air-box boundary closes the return flux through air, so
  absolute F_R differs from infinite-width 1-D Dowell by construction.
* Raw ``.fem`` / ``.ans`` files are staged under an ASCII temp dir, hashed
  (SHA-256) with sizes, then deleted; only the compact cleanup manifest is kept.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import importlib.util
import json
import math
import sys
import tempfile
import time
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.core.io import sha256_file, write_json, write_text  # noqa: E402
from planarmag.solvers.femm.ac_probe import FemmAcProbeError, _md_cell  # noqa: E402
from planarmag.solvers.femm.adapter import FemmSession, femm_environment  # noqa: E402

_V015_SCRIPT_PATH = ROOT / "scripts" / "run_femm_ac_multilayer.py"
_V015_MODULE_NAME = "_pmdos_run_femm_ac_multilayer_v015"


def _load_v015_module():
    """Load the V0.1.5 script by path so geometry/circuit/readout code is reused literally."""
    if _V015_MODULE_NAME in sys.modules:
        return sys.modules[_V015_MODULE_NAME]
    if not _V015_SCRIPT_PATH.exists():
        raise FileNotFoundError(f"V0.1.5 script not found: {_V015_SCRIPT_PATH}")
    spec = importlib.util.spec_from_file_location(_V015_MODULE_NAME, _V015_SCRIPT_PATH)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load V0.1.5 script from {_V015_SCRIPT_PATH}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[_V015_MODULE_NAME] = mod
    spec.loader.exec_module(mod)
    return mod


_v015 = _load_v015_module()

# Reused V0.1.5 definitions (single source of truth for geometry / circuits / Dowell)
MultilayerScanConfig = _v015.MultilayerScanConfig
SIGN_PATTERNS = _v015.SIGN_PATTERNS
TOPOLOGIES = _v015.TOPOLOGIES
CIRCUIT_NAMES = _v015.CIRCUIT_NAMES
CURRENT_DISTRIBUTION_NOTE = _v015.CURRENT_DISTRIBUTION_NOTE
TOTAL_RESISTANCE_DEFINITION = _v015.TOTAL_RESISTANCE_DEFINITION
DOWELL_CURRENT_MAPPING = _v015.DOWELL_CURRENT_MAPPING
layer_centers_mm = _v015.layer_centers_mm
layer_currents_peak = _v015.layer_currents_peak
simulate_multilayer_case = _v015.simulate_multilayer_case
build_case_record_v015 = _v015.build_case_record
failed_case_record_v015 = _v015.failed_case_record
_num_tag = _v015._num_tag
_freq_key = _v015._freq_key
_complex_pair = _v015._complex_pair
_collect_manifest_robust = _v015._collect_manifest_robust
_cleanup_run_dir = _v015._cleanup_run_dir

SCHEMA_VERSION = "1.0"
STUDY_ID = "femm_ac_multilayer_mesh_v016"
KIND = "multilevel_copper_mesh_convergence_and_air_mesh_sensitivity_femm_2d_planar_ac_multilayer_foil"
STATUS_VERIFIED = "VERIFIED_LIVE_AC"
STATUS_FAILED = "FAILED"
STATUS_UNVERIFIED = "UNVERIFIED"
ALLOWED_STATUSES = (STATUS_VERIFIED, STATUS_FAILED, STATUS_UNVERIFIED)

ARTIFACT_DIR = ROOT / "artifacts" / "data_factory" / "femm_ac_probe"
DEFAULT_OUT = ARTIFACT_DIR / "multilayer_mesh_v016.json"
DEFAULT_MD = ARTIFACT_DIR / "multilayer_mesh_v016.md"
V015_ARTIFACT = ARTIFACT_DIR / "multilayer_scan_v015.json"
DEFAULT_TEMP_ROOT = Path(r"D:\Temp\19863\opencode\femm_ac_multilayer_mesh_tmp")
MAX_JSON_BYTES = 300 * 1024

# ---------------------------------------------------------------------------
# Pre-registered criteria (fixed in code / JSON before inspecting V0.1.6 results)
# ---------------------------------------------------------------------------
COPPER_MESH_LEVELS_MM: tuple[float, ...] = (0.035, 0.020, 0.012)
AIR_MESH_STANDARD_MM = 0.25
AIR_MESH_COARSE_MM = 0.50
CONVERGENCE_TOL_REL = 0.015       # 1.5% on total F_R (== R_ac_total/R_dc_total), finest two copper levels
PER_LAYER_TOL_REL = 0.020         # 2.0% on max per-layer R_ac,k/R_dc_layer, finest two copper levels
AIR_MESH_TOL_REL = 0.015          # 1.5% on total F_R, coarse air mesh vs standard air mesh at finest copper level
AIR_PER_LAYER_TOL_REL = 0.020     # 2.0% on max per-layer R_ac,k for the air-mesh pair
CASE_TIME_BUDGET_S = 285.0        # case-phase time box (< 5 min); FEMM lock wait is tracked separately
V015_REPRO_TOL_REL = 1e-3         # 0.1% reproducibility sanity tolerance vs the V0.1.5 artifact

CONVERGENCE_RULE = (
    "converged = all planned copper levels recorded and matching the plan && every recorded level solved && every "
    "per-level gating check passed && levels_valid >= 3 && nodes and elements both strictly increase at every "
    "adjacent coarse->fine copper level (mesh_refinement_effective) && "
    "|F_R_total(finest) - F_R_total(second_finest)| / F_R_total(finest) <= convergence_tol_rel && "
    "max_k |R_ac,k(finest) - R_ac,k(second_finest)| / R_ac,k(finest) <= per_layer_tol_rel. "
    "R_dc_total = 4*R_dc_layer is analytic and fixed, so R_ac_total/R_dc_total == F_R_total and their relative "
    "changes are identical by construction."
)
AIR_MESH_RULE = (
    "air_mesh_within_threshold = at the finest copper level (same copper mesh, frequency and topology), coarsening "
    "the air block mesh from mesh_air_standard_mm to mesh_air_coarse_mm gives "
    "|F_R_total(coarse_air) - F_R_total(standard_air)| / F_R_total(standard_air) <= air_mesh_tol_rel AND "
    "max_k |R_ac,k(coarse_air) - R_ac,k(standard_air)| / R_ac,k(standard_air) <= air_per_layer_tol_rel; both "
    "solves must be solved and pass their gating checks."
)
REL_CHANGE_CONVENTIONS = (
    "copper finest-two signed change = (X(finest) - X(second_finest)) / X(finest); air-mesh signed change = "
    "(X(coarse air 0.50 mm) - X(standard air 0.25 mm)) / X(standard air 0.25 mm). "
    "R_ac total series-equivalent = sum_k P_block,k/(0.5*I_set,k^2); F_R_total = R_ac_total/(4*R_dc_layer). "
    "Per-layer R_ac/R_dc = R_ac,k/R_dc_layer = F_R,k."
)
COMPLEX_VI_DEFINITION = (
    "Per layer k: complex_VI are the FEMM circuit readings V_k (voltage_femm) and I_k (current_femm), peak-phasor "
    "convention, Z_k = V_k/I_k. Total complex power S_total = sum_k 0.5*V_k*conj(I_k) = P_total + j*Q_total "
    "(total_complex_power_va). The equivalent total complex impedance referenced to one layer current magnitude "
    "I_peak = 0.5 A is Z_eq,total = 2*S_total/I_peak^2 = sum_k V_k*conj(I_k)/I_peak^2; its real part equals "
    "R_ac_total (within the power-identity residual) and its imaginary part is the total equivalent reactance. "
    "sum_complex_voltage_v and sum_complex_current_a are plain phasor sums over the four layers."
)


def _finite_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


@dataclass(frozen=True)
class MultilayerMeshConfig:
    """V0.1.6 study config: reuses a V0.1.5 base config plus copper levels and air-mesh pair."""

    base: MultilayerScanConfig = field(default_factory=MultilayerScanConfig)
    mesh_copper_levels_mm: tuple[float, ...] = COPPER_MESH_LEVELS_MM
    mesh_air_mm: float = AIR_MESH_STANDARD_MM
    mesh_air_coarse_mm: float = AIR_MESH_COARSE_MM
    include_400khz: bool = False
    convergence_tol_rel: float = CONVERGENCE_TOL_REL
    per_layer_tol_rel: float = PER_LAYER_TOL_REL
    air_mesh_tol_rel: float = AIR_MESH_TOL_REL
    air_per_layer_tol_rel: float = AIR_PER_LAYER_TOL_REL
    case_time_budget_s: float | None = CASE_TIME_BUDGET_S

    def __post_init__(self) -> None:
        if not isinstance(self.base, MultilayerScanConfig):
            raise TypeError(f"base must be a MultilayerScanConfig, got {type(self.base)!r}")
        raw_levels = self.mesh_copper_levels_mm
        if not isinstance(raw_levels, (tuple, list)) or len(raw_levels) < 3:
            raise ValueError("mesh_copper_levels_mm must contain at least 3 copper-mesh levels")
        levels: list[float] = []
        for v in raw_levels:
            if not (_finite_number(v) and float(v) > 0.0):
                raise ValueError(f"mesh_copper_levels_mm values must be positive and finite, got {v!r}")
            levels.append(float(v))
        if len(set(levels)) != len(levels):
            raise ValueError("mesh_copper_levels_mm must not contain duplicates")
        if any(levels[i] <= levels[i + 1] for i in range(len(levels) - 1)):
            raise ValueError(
                "mesh_copper_levels_mm must be listed coarse -> fine (strictly decreasing element size), "
                f"got {levels!r}"
            )
        if levels[0] > float(self.base.thickness_mm):
            raise ValueError("copper mesh level must not exceed the foil thickness")
        object.__setattr__(self, "mesh_copper_levels_mm", tuple(levels))
        for name in ("mesh_air_mm", "mesh_air_coarse_mm"):
            v = getattr(self, name)
            if not (_finite_number(v) and float(v) > 0.0):
                raise ValueError(f"{name} must be positive and finite, got {v!r}")
        if not (float(self.mesh_air_coarse_mm) > float(self.mesh_air_mm)):
            raise ValueError("mesh_air_coarse_mm must be larger than mesh_air_mm (one coarser air-mesh level)")
        for name in ("convergence_tol_rel", "per_layer_tol_rel", "air_mesh_tol_rel", "air_per_layer_tol_rel"):
            v = getattr(self, name)
            if not (_finite_number(v) and 0.0 < float(v) < 1.0):
                raise ValueError(f"{name} must be in (0, 1) as a relative tolerance, got {v!r}")
        if self.case_time_budget_s is not None:
            if not (_finite_number(self.case_time_budget_s) and float(self.case_time_budget_s) > 0.0):
                raise ValueError("case_time_budget_s must be positive and finite or None")
        if not isinstance(self.include_400khz, bool):
            raise ValueError("include_400khz must be a bool")

    @property
    def primary_frequency_khz(self) -> float:
        return float(self.base.primary_frequency_khz)

    @property
    def frequencies_khz(self) -> tuple[float, ...]:
        pf = self.primary_frequency_khz
        freqs = [pf]
        if self.include_400khz and abs(pf - 400.0) > 1e-12:
            freqs.append(400.0)
        return tuple(freqs)

    @property
    def air_check_copper_mm(self) -> float:
        return float(self.mesh_copper_levels_mm[-1])

    def to_metadata(self) -> dict[str, Any]:
        return {
            "base_v015_settings": self.base.to_metadata(),
            "mesh_copper_levels_mm": [float(v) for v in self.mesh_copper_levels_mm],
            "mesh_copper_levels_order": "coarse -> fine (strictly decreasing maximum copper block element size)",
            "air_mesh_standard_mm": float(self.mesh_air_mm),
            "air_mesh_coarse_mm": float(self.mesh_air_coarse_mm),
            "air_mesh_check_copper_level_mm": self.air_check_copper_mm,
            "frequencies_khz": [float(v) for v in self.frequencies_khz],
            "primary_frequency_khz": float(self.primary_frequency_khz),
            "include_400khz": bool(self.include_400khz),
            "convergence_tol_rel": float(self.convergence_tol_rel),
            "per_layer_tol_rel": float(self.per_layer_tol_rel),
            "air_mesh_tol_rel": float(self.air_mesh_tol_rel),
            "air_per_layer_tol_rel": float(self.air_per_layer_tol_rel),
            "case_time_budget_s": None if self.case_time_budget_s is None else float(self.case_time_budget_s),
            "threshold_note": (
                "thresholds are pre-registered constants chosen before inspecting V0.1.6 results: "
                f"total F_R {float(self.convergence_tol_rel) * 100:g}% (in the 1-2% pre-registered band), "
                f"per-layer R_ac,k {float(self.per_layer_tol_rel) * 100:g}%, air mesh total F_R "
                f"{float(self.air_mesh_tol_rel) * 100:g}%, air mesh per-layer {float(self.air_per_layer_tol_rel) * 100:g}%"
            ),
        }


# ---------------------------------------------------------------------------
# Pure helpers: geometry/plan, case records, convergence, sensitivity, summary
# ---------------------------------------------------------------------------


def level_label(index: int, n_levels: int) -> str:
    if index == 0:
        return "coarse"
    if index == n_levels - 1:
        return "fine"
    if n_levels == 3 and index == 1:
        return "standard"
    return f"mid{index + 1}"


def case_id_for(
    topology: str,
    thickness_mm: float,
    frequency_khz: float,
    mesh_copper_mm: float,
    mesh_air_mm: float,
) -> str:
    if topology not in SIGN_PATTERNS:
        raise ValueError(f"unknown topology {topology!r}")
    cid = (
        f"{topology}_t{_num_tag(thickness_mm)}mm_f{_num_tag(frequency_khz)}khz"
        f"_cu{_num_tag(mesh_copper_mm)}_a{_num_tag(mesh_air_mm)}"
    )
    if _v015._safe_tag(cid) != cid:
        raise ValueError(f"case id {cid!r} is not ASCII alphanumeric/._-")
    return cid


def plan_mesh_cases(config: MultilayerMeshConfig) -> list[dict[str, Any]]:
    """Plan all V0.1.6 cases: copper levels (coarse->fine) then air-mesh checks, per frequency.

    The primary frequency (100 kHz) cases are required; optional secondary-frequency cases
    (400 kHz, only when ``include_400khz``) are marked ``required=False`` and run after the
    required set, subject to the same case-phase time box.
    """
    base = config.base
    t_mm = float(base.thickness_mm)
    levels = [float(v) for v in config.mesh_copper_levels_mm]
    plan: list[dict[str, Any]] = []

    def add(
        topology: str,
        frequency_khz: float,
        copper_mm: float,
        air_mm: float,
        role: str,
        required: bool,
        level_index: int,
        mesh_role: str,
    ) -> None:
        plan.append(
            {
                "case_id": case_id_for(topology, t_mm, frequency_khz, copper_mm, air_mm),
                "topology": topology,
                "role": role,
                "required": bool(required),
                "thickness_mm": t_mm,
                "frequency_khz": float(frequency_khz),
                "frequency_hz": float(frequency_khz) * 1e3,
                "mesh_tag": f"cu{_num_tag(copper_mm)}_a{_num_tag(air_mm)}_{mesh_role}",
                "mesh_copper_mm": float(copper_mm),
                "mesh_air_mm": float(air_mm),
                "copper_level_index": int(level_index),
                "copper_level_label": level_label(level_index, len(levels)),
            }
        )

    for f in config.frequencies_khz:
        required = abs(float(f) - config.primary_frequency_khz) < 1e-9
        for i, cu_mm in enumerate(levels):
            for topo in TOPOLOGIES:
                add(topo, f, cu_mm, config.mesh_air_mm, "copper_mesh_level", required, i, "copper_level")
        for topo in TOPOLOGIES:
            add(
                topo,
                f,
                levels[-1],
                config.mesh_air_coarse_mm,
                "air_mesh_check",
                required,
                len(levels) - 1,
                "air_mesh_coarse",
            )
    ids = [p["case_id"] for p in plan]
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate case ids in V0.1.6 mesh plan")
    return plan


def cfg_for_entry(base: MultilayerScanConfig, entry: Mapping[str, Any]) -> MultilayerScanConfig:
    """Return the V0.1.5 config with the entry's air mesh (geometry/circuit otherwise untouched)."""
    return replace(base, mesh_air_mm=float(entry["mesh_air_mm"]))


def dowell_reference(cfg: MultilayerScanConfig, topology: str, frequency_hz: float) -> dict[str, Any]:
    """V0.1.5 1-D Dowell reference (same thickness/width/frequency/signs/rho)."""
    return _v015.dowell_reference(cfg, topology, frequency_hz)


def _pair_to_complex(pair: Mapping[str, Any]) -> complex:
    return complex(float(pair["re"]), float(pair["im"]))


def enrich_case_totals(case: dict[str, Any], *, i_peak_a: float) -> dict[str, Any]:
    """Add total complex V/I quantities to a solved case record (pure, in place + returns it)."""
    layers = case.get("layers")
    if not isinstance(layers, list) or len(layers) != len(CIRCUIT_NAMES):
        raise ValueError("solved case must have exactly four layers")
    voltages = [_pair_to_complex(l["voltage_femm"]) for l in layers]
    currents = [_pair_to_complex(l["current_femm"]) for l in layers]
    s_total = sum((0.5 * v * i.conjugate() for v, i in zip(voltages, currents)), 0j)
    z_eq = 2.0 * s_total / (i_peak_a**2)
    totals = case["totals"]
    totals["sum_complex_voltage_v"] = _complex_pair(sum(voltages, 0j))
    totals["sum_complex_current_a_check"] = _complex_pair(sum(currents, 0j))
    totals["total_complex_power_va"] = _complex_pair(s_total)
    totals["z_equivalent_total_ohm"] = {
        "re": float(z_eq.real),
        "im": float(z_eq.imag),
        "magnitude": float(abs(z_eq)),
        "phase_deg": float(math.degrees(math.atan2(z_eq.imag, z_eq.real))),
    }
    return case


def build_v016_case_record(
    entry: Mapping[str, Any],
    rec: Mapping[str, Any],
    config: MultilayerMeshConfig,
) -> dict[str, Any]:
    """Build a solved V0.1.6 case record from a raw FEMM readout (reuses V0.1.5 record builder)."""
    topology = str(entry["topology"])
    freq_hz = float(entry["frequency_hz"])
    dowell = dowell_reference(config.base, topology, freq_hz)
    case = build_case_record_v015(entry, rec, cfg_for_entry(config.base, entry), dowell=dowell)
    case["copper_level_index"] = int(entry["copper_level_index"])
    case["copper_level_label"] = str(entry["copper_level_label"])
    case["frequency_khz"] = float(entry["frequency_khz"])
    enrich_case_totals(case, i_peak_a=float(config.base.current_per_layer_peak_a))
    return case


def failed_v016_case_record(entry: Mapping[str, Any], stage: str, message: str) -> dict[str, Any]:
    rec = failed_case_record_v015(entry, stage, message)
    rec["copper_level_index"] = int(entry.get("copper_level_index", 0))
    rec["copper_level_label"] = str(entry.get("copper_level_label", ""))
    return rec


def _valid_case_record(rec: Mapping[str, Any] | None) -> bool:
    if not isinstance(rec, Mapping):
        return False
    if rec.get("solved") is not True:
        return False
    checks = rec.get("checks")
    if not isinstance(checks, Mapping) or checks.get("passed") is not True:
        return False
    totals = rec.get("totals")
    layers = rec.get("layers")
    mesh = rec.get("mesh")
    if not isinstance(totals, Mapping) or not isinstance(layers, Sequence) or len(layers) != len(CIRCUIT_NAMES):
        return False
    if not isinstance(mesh, Mapping):
        return False
    for key in (
        "r_ac_total_series_equiv_ohm",
        "r_dc_total_series_equiv_ohm",
        "f_r_total",
        "p_total_block_loss_w",
    ):
        if not _finite_number(totals.get(key)):
            return False
    for lay in layers:
        if not isinstance(lay, Mapping):
            return False
        for key in ("r_ac_from_loss_ohm", "f_r_from_loss", "r_dc_layer_ohm", "block_resistive_loss_w"):
            if not _finite_number(lay.get(key)):
                return False
    if not all(_finite_number(mesh.get(k)) for k in ("nodes", "elements")):
        return False
    return int(mesh["nodes"]) > 0 and int(mesh["elements"]) > 0


def _case_check_residuals(rec: Mapping[str, Any]) -> dict[str, float | None]:
    checks = rec.get("checks") or {}
    out: dict[str, float | None] = {}
    for key in (
        "current_residual_rel",
        "net_ampturn_residual_rel",
        "block_current_residual_rel",
        "net_block_current_residual_rel",
        "power_identity_total_rel",
    ):
        v = checks.get(key)
        out[key] = float(v) if _finite_number(v) else None
    return out


def evaluate_copper_convergence(
    topology: str,
    frequency_khz: float,
    level_records: Sequence[Mapping[str, Any]],
    *,
    levels_planned_mm: Sequence[float] | None = None,
    air_mm: float | None = None,
    threshold_rel: float = CONVERGENCE_TOL_REL,
    per_layer_tol_rel: float = PER_LAYER_TOL_REL,
) -> dict[str, Any]:
    """Pure copper-mesh convergence analysis for one topology at one frequency.

    ``level_records`` may contain solved, failed or missing levels (sorted here coarse -> fine
    by ``mesh_copper_mm``). ``levels_planned_mm`` lists the planned copper meshes coarse -> fine.
    """
    if topology not in SIGN_PATTERNS:
        raise ValueError(f"unknown topology {topology!r}")
    if not (_finite_number(frequency_khz) and float(frequency_khz) > 0.0):
        raise ValueError(f"frequency_khz must be positive and finite, got {frequency_khz!r}")
    for name, v in (("threshold_rel", threshold_rel), ("per_layer_tol_rel", per_layer_tol_rel)):
        if not (_finite_number(v) and 0.0 < float(v) < 1.0):
            raise ValueError(f"{name} must be in (0, 1), got {v!r}")
    records = [r for r in level_records if isinstance(r, Mapping)]
    records.sort(key=lambda r: -float(r["mesh_copper_mm"]))
    if levels_planned_mm is None:
        planned: list[float] = []
        for r in records:
            v = float(r["mesh_copper_mm"])
            if v not in planned:
                planned.append(v)
    else:
        planned = [float(v) for v in levels_planned_mm]
    planned_set = {round(v, 12) for v in planned}

    recorded_meshes = [float(r["mesh_copper_mm"]) for r in records]
    planned_match = sorted(round(v, 12) for v in recorded_meshes) == sorted(planned_set) and len(
        recorded_meshes
    ) == len(planned)
    solved_records = [r for r in records if r.get("solved") is True]
    valid = [r for r in records if _valid_case_record(r)]
    valid_ids = [str(r["case_id"]) for r in valid]
    valid_meshes = [float(r["mesh_copper_mm"]) for r in valid]

    nodes = [int(r["mesh"]["nodes"]) for r in valid]
    elements = [int(r["mesh"]["elements"]) for r in valid]
    f_r_total = [float(r["totals"]["f_r_total"]) for r in valid]
    r_ac_total = [float(r["totals"]["r_ac_total_series_equiv_ohm"]) for r in valid]
    r_dc_total = [float(r["totals"]["r_dc_total_series_equiv_ohm"]) for r in valid]
    r_ac_over_r_dc_total = [r / d for r, d in zip(r_ac_total, r_dc_total)]
    p_total = [float(r["totals"]["p_total_block_loss_w"]) for r in valid]
    per_layer_r_ac = [[float(l["r_ac_from_loss_ohm"]) for l in r["layers"]] for r in valid]
    per_layer_f_r = [[float(l["f_r_from_loss"]) for l in r["layers"]] for r in valid]
    identity_diff = [abs(a - b) for a, b in zip(f_r_total, r_ac_over_r_dc_total)]

    residual_by_level = []
    for r in records:
        if r.get("solved") is True:
            residual_by_level.append({"case_id": str(r["case_id"]), "mesh_copper_mm": float(r["mesh_copper_mm"]), **_case_check_residuals(r)})

    def _max_res(key: str) -> float | None:
        vals = [v[key] for v in residual_by_level if v.get(key) is not None]
        return max(vals) if vals else None

    # ---- mesh growth between adjacent valid coarse->fine levels ----
    pairs: list[dict[str, Any]] = []
    for a, b in zip(valid, valid[1:]):
        na, nb = int(a["mesh"]["nodes"]), int(b["mesh"]["nodes"])
        ea, eb = int(a["mesh"]["elements"]), int(b["mesh"]["elements"])
        pairs.append(
            {
                "from_mesh_copper_mm": float(a["mesh_copper_mm"]),
                "to_mesh_copper_mm": float(b["mesh_copper_mm"]),
                "nodes_from": na,
                "nodes_to": nb,
                "nodes_ratio": float(nb / na),
                "elements_from": ea,
                "elements_to": eb,
                "elements_ratio": float(eb / ea),
                "nodes_strictly_increased": bool(nb > na),
                "elements_strictly_increased": bool(eb > ea),
                "both_increased": bool(nb > na and eb > ea),
            }
        )
    mesh_refinement_effective = bool(
        len(valid) >= 3
        and len(pairs) == len(valid) - 1
        and all(p["both_increased"] for p in pairs)
        and all(float(b["mesh_copper_mm"]) < float(a["mesh_copper_mm"]) for a, b in zip(valid, valid[1:]))
    )

    # ---- finest two valid levels ----
    finest_two: dict[str, Any] | None = None
    if len(valid) >= 2:
        prev, fin = valid[-2], valid[-1]
        r_prev = float(prev["totals"]["r_ac_total_series_equiv_ohm"])
        r_fin = float(fin["totals"]["r_ac_total_series_equiv_ohm"])
        fr_prev = float(prev["totals"]["f_r_total"])
        fr_fin = float(fin["totals"]["f_r_total"])
        signed_total = (r_fin - r_prev) / r_fin
        signed_fr = (fr_fin - fr_prev) / fr_fin
        per_layer_signed: list[float] = []
        for lp, lf in zip(prev["layers"], fin["layers"]):
            rp = float(lp["r_ac_from_loss_ohm"])
            rf = float(lf["r_ac_from_loss_ohm"])
            per_layer_signed.append((rf - rp) / rf)
        per_layer_abs = [abs(v) for v in per_layer_signed]
        max_abs_layer = max(per_layer_abs)
        worst_idx = int(per_layer_abs.index(max_abs_layer))
        meets_total = bool(abs(signed_total) <= float(threshold_rel))
        meets_per_layer = bool(max_abs_layer <= float(per_layer_tol_rel))
        finest_two = {
            "from_mesh_copper_mm": float(prev["mesh_copper_mm"]),
            "to_mesh_copper_mm": float(fin["mesh_copper_mm"]),
            "from_case_id": str(prev["case_id"]),
            "to_case_id": str(fin["case_id"]),
            "r_ac_total_from_ohm": r_prev,
            "r_ac_total_to_ohm": r_fin,
            "r_ac_total_over_r_dc_total_from": float(prev["totals"]["r_ac_total_series_equiv_ohm"])
            / float(prev["totals"]["r_dc_total_series_equiv_ohm"]),
            "r_ac_total_over_r_dc_total_to": float(fin["totals"]["r_ac_total_series_equiv_ohm"])
            / float(fin["totals"]["r_dc_total_series_equiv_ohm"]),
            "f_r_total_from": fr_prev,
            "f_r_total_to": fr_fin,
            "signed_rel_change_r_ac_total": float(signed_total),
            "abs_rel_change_r_ac_total": float(abs(signed_total)),
            "signed_rel_change_f_r_total": float(signed_fr),
            "abs_rel_change_f_r_total": float(abs(signed_fr)),
            "signed_rel_change_r_ac_over_r_dc_total": float(signed_fr),
            "abs_rel_change_r_ac_over_r_dc_total": float(abs(signed_fr)),
            "per_layer_signed_rel_change_r_ac": [float(v) for v in per_layer_signed],
            "per_layer_abs_rel_change_r_ac": [float(v) for v in per_layer_abs],
            "max_abs_per_layer_rel_change_r_ac": float(max_abs_layer),
            "max_abs_per_layer_rel_change_layer_index": int(
                fin["layers"][worst_idx]["layer_index"]
            ),
            "max_abs_per_layer_rel_change_circuit": str(fin["layers"][worst_idx]["circuit_name"]),
            "meets_threshold_total": meets_total,
            "meets_threshold_per_layer": meets_per_layer,
            "thresholds_rel": {"total_f_r": float(threshold_rel), "max_per_layer_r_ac_k": float(per_layer_tol_rel)},
            "note": (
                "signed change = (X(finest) - X(second_finest)) / X(finest); R_ac_total/R_dc_total == F_R_total, "
                "so total R_ac/R_dc and F_R relative changes are identical by construction"
            ),
        }

    all_recorded_levels_solved = bool(len(records) > 0 and len(solved_records) == len(records))
    all_recorded_levels_passed = bool(
        all_recorded_levels_solved
        and all((r.get("checks") or {}).get("passed") is True for r in solved_records)
    )
    converged = bool(
        planned_match
        and all_recorded_levels_solved
        and all_recorded_levels_passed
        and len(valid) == len(records) == len(planned)
        and len(valid) >= 3
        and mesh_refinement_effective
        and finest_two is not None
        and finest_two["meets_threshold_total"]
        and finest_two["meets_threshold_per_layer"]
    )
    return {
        "topology": topology,
        "frequency_khz": float(frequency_khz),
        "air_mesh_mm": None if air_mm is None else float(air_mm),
        "thresholds_rel": {"total_f_r": float(threshold_rel), "max_per_layer_r_ac_k": float(per_layer_tol_rel)},
        "convergence_rule": CONVERGENCE_RULE,
        "levels_planned": len(planned),
        "levels_recorded": len(records),
        "levels_solved": len(solved_records),
        "levels_valid": len(valid),
        "copper_mesh_levels_mm_planned": planned,
        "copper_mesh_levels_mm_recorded": recorded_meshes,
        "copper_mesh_levels_mm": valid_meshes,
        "case_ids": valid_ids,
        "all_planned_levels_recorded": bool(planned_match),
        "all_levels_solved": all_recorded_levels_solved,
        "all_levels_passed_checks": all_recorded_levels_passed,
        "nodes": nodes,
        "elements": elements,
        "r_ac_total_ohm": r_ac_total,
        "r_dc_total_ohm": r_dc_total,
        "r_ac_over_r_dc_total": [float(v) for v in r_ac_over_r_dc_total],
        "f_r_total": f_r_total,
        "p_total_w": p_total,
        "per_layer_r_ac_ohm": per_layer_r_ac,
        "per_layer_f_r": per_layer_f_r,
        "max_abs_diff_f_r_total_vs_r_ac_over_r_dc": float(max(identity_diff)) if identity_diff else None,
        "residuals_by_level": residual_by_level,
        "max_kcl_current_residual_rel": _max_res("current_residual_rel"),
        "max_net_ampturn_residual_rel": _max_res("net_ampturn_residual_rel"),
        "max_block_current_residual_rel": _max_res("block_current_residual_rel"),
        "max_net_block_current_residual_rel": _max_res("net_block_current_residual_rel"),
        "max_power_identity_total_rel": _max_res("power_identity_total_rel"),
        "growth": {
            "adjacent_pairs": pairs,
            "nodes_elements_strictly_increase_every_pair": bool(pairs and all(p["both_increased"] for p in pairs)),
            "min_nodes_ratio": float(min(p["nodes_ratio"] for p in pairs)) if pairs else None,
            "min_elements_ratio": float(min(p["elements_ratio"] for p in pairs)) if pairs else None,
            "mesh_refinement_effective": mesh_refinement_effective,
        },
        "finest_two": finest_two,
        "converged": converged,
    }


def evaluate_air_mesh_sensitivity(
    topology: str,
    frequency_khz: float,
    standard_record: Mapping[str, Any],
    coarse_record: Mapping[str, Any],
    *,
    threshold_rel: float = AIR_MESH_TOL_REL,
    per_layer_tol_rel: float = AIR_PER_LAYER_TOL_REL,
) -> dict[str, Any]:
    """Pure air-mesh sensitivity check at fixed copper mesh / topology / frequency (pure)."""
    if topology not in SIGN_PATTERNS:
        raise ValueError(f"unknown topology {topology!r}")
    for name, v in (("threshold_rel", threshold_rel), ("per_layer_tol_rel", per_layer_tol_rel)):
        if not (_finite_number(v) and 0.0 < float(v) < 1.0):
            raise ValueError(f"{name} must be in (0, 1), got {v!r}")
    if not _valid_case_record(standard_record) or not _valid_case_record(coarse_record):
        raise ValueError("air mesh sensitivity requires two solved records that passed their gating checks")
    for rec, what in ((standard_record, "standard_record"), (coarse_record, "coarse_record")):
        if str(rec.get("topology")) != topology:
            raise ValueError(f"{what} topology {rec.get('topology')!r} != {topology!r}")
        if abs(float(rec.get("frequency_khz", float("nan"))) - float(frequency_khz)) > 1e-9:
            raise ValueError(f"{what} frequency_khz {rec.get('frequency_khz')!r} != {frequency_khz!r}")
    cu_s = float(standard_record["mesh_copper_mm"])
    cu_c = float(coarse_record["mesh_copper_mm"])
    if abs(cu_s - cu_c) > 1e-12:
        raise ValueError(f"air mesh check must keep copper mesh fixed, got {cu_s} vs {cu_c} mm")
    air_s = float(standard_record["mesh_air_mm"])
    air_c = float(coarse_record["mesh_air_mm"])
    if not (air_c > air_s):
        raise ValueError(f"coarse air mesh {air_c} mm must be larger than standard air mesh {air_s} mm")

    f_s = float(standard_record["totals"]["f_r_total"])
    f_c = float(coarse_record["totals"]["f_r_total"])
    r_s = float(standard_record["totals"]["r_ac_total_series_equiv_ohm"])
    r_c = float(coarse_record["totals"]["r_ac_total_series_equiv_ohm"])
    signed_total = (f_c - f_s) / f_s
    per_layer_signed: list[float] = []
    for ls, lc in zip(standard_record["layers"], coarse_record["layers"]):
        rs = float(ls["r_ac_from_loss_ohm"])
        rc = float(lc["r_ac_from_loss_ohm"])
        per_layer_signed.append((rc - rs) / rs)
    per_layer_abs = [abs(v) for v in per_layer_signed]
    max_abs_layer = max(per_layer_abs)
    worst_idx = int(per_layer_abs.index(max_abs_layer))
    meets_total = bool(abs(signed_total) <= float(threshold_rel))
    meets_per_layer = bool(max_abs_layer <= float(per_layer_tol_rel))
    ns = int(standard_record["mesh"]["nodes"])
    nc = int(coarse_record["mesh"]["nodes"])
    es = int(standard_record["mesh"]["elements"])
    ec = int(coarse_record["mesh"]["elements"])
    return {
        "available": True,
        "topology": topology,
        "frequency_khz": float(frequency_khz),
        "copper_mesh_mm": cu_s,
        "standard_case_id": str(standard_record["case_id"]),
        "coarse_case_id": str(coarse_record["case_id"]),
        "air_mesh_standard_mm": air_s,
        "air_mesh_coarse_mm": air_c,
        "standard_nodes": ns,
        "standard_elements": es,
        "coarse_nodes": nc,
        "coarse_elements": ec,
        "nodes_decreased_with_coarser_air": bool(nc < ns),
        "elements_decreased_with_coarser_air": bool(ec < es),
        "f_r_total_standard_air": f_s,
        "f_r_total_coarse_air": f_c,
        "r_ac_total_standard_air_ohm": r_s,
        "r_ac_total_coarse_air_ohm": r_c,
        "r_ac_total_over_r_dc_total_standard_air": r_s / float(standard_record["totals"]["r_dc_total_series_equiv_ohm"]),
        "r_ac_total_over_r_dc_total_coarse_air": r_c / float(coarse_record["totals"]["r_dc_total_series_equiv_ohm"]),
        "signed_rel_change_r_ac_total": float(signed_total),
        "abs_rel_change_r_ac_total": float(abs(signed_total)),
        "signed_rel_change_f_r_total": float(signed_total),
        "abs_rel_change_f_r_total": float(abs(signed_total)),
        "signed_rel_change_r_ac_over_r_dc_total": float(signed_total),
        "abs_rel_change_r_ac_over_r_dc_total": float(abs(signed_total)),
        "per_layer_signed_rel_change_r_ac": [float(v) for v in per_layer_signed],
        "per_layer_abs_rel_change_r_ac": [float(v) for v in per_layer_abs],
        "max_abs_per_layer_rel_change_r_ac": float(max_abs_layer),
        "max_abs_per_layer_rel_change_layer_index": int(coarse_record["layers"][worst_idx]["layer_index"]),
        "max_abs_per_layer_rel_change_circuit": str(coarse_record["layers"][worst_idx]["circuit_name"]),
        "thresholds_rel": {"total_f_r": float(threshold_rel), "max_per_layer_r_ac_k": float(per_layer_tol_rel)},
        "meets_threshold_total": meets_total,
        "meets_threshold_per_layer": meets_per_layer,
        "within_threshold": bool(meets_total and meets_per_layer),
        "air_mesh_rule": AIR_MESH_RULE,
        "note": "signed change = (X(coarse air) - X(standard air)) / X(standard air); R_ac_total/R_dc_total == F_R_total",
    }


def _key(topology: str, frequency_khz: float) -> str:
    return f"{topology}@{_freq_key(frequency_khz)}khz"


def _max_check_value(solved: Sequence[Mapping[str, Any]], key: str) -> float | None:
    vals = []
    for c in solved:
        checks = c.get("checks") or {}
        v = checks.get(key)
        if _finite_number(v):
            vals.append(float(v))
    return max(vals) if vals else None


def _build_dowell_comparison(
    config: MultilayerMeshConfig,
    frequencies: Sequence[float],
    convergence_by_key: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for f in frequencies:
        for topo in TOPOLOGIES:
            key = _key(topo, f)
            dow = dowell_reference(config.base, topo, float(f) * 1e3)
            dow_fr = float(dow["f_r_total"])
            analysis = convergence_by_key[key]
            levels = []
            for i, cu in enumerate(analysis["copper_mesh_levels_mm"]):
                fr = float(analysis["f_r_total"][i])
                rel = (fr - dow_fr) / dow_fr
                levels.append(
                    {
                        "mesh_copper_mm": float(cu),
                        "r_ac_total_femm_ohm": float(analysis["r_ac_total_ohm"][i]),
                        "p_total_femm_w": float(analysis["p_total_w"][i]),
                        "f_r_total_femm": fr,
                        "f_r_total_dowell": dow_fr,
                        "rel_diff_femm_vs_dowell": float(rel),
                        "femm_below_dowell": bool(rel < 0.0),
                    }
                )
            finest = None
            ft = analysis.get("finest_two")
            if ft is not None:
                fr = float(ft["f_r_total_to"])
                rel = (fr - dow_fr) / dow_fr
                finest = {
                    "mesh_copper_mm": float(ft["to_mesh_copper_mm"]),
                    "f_r_total_femm": fr,
                    "f_r_total_dowell": dow_fr,
                    "rel_diff_femm_vs_dowell": float(rel),
                    "femm_below_dowell": bool(rel < 0.0),
                }
            out[key] = {
                "topology": topo,
                "frequency_khz": float(f),
                "dowell_method": str(dow["method"]),
                "dowell_f_r_total": dow_fr,
                "dowell_r_ac_total_series_equiv_ohm": float(dow["r_ac_total_series_equiv_ohm"]),
                "dowell_p_total_w": float(dow["total_p_ac_w"]),
                "dowell_per_layer_f_r": [float(row["f_r"]) for row in dow["layers"]],
                "femm_levels": levels,
                "femm_finest": finest,
                "femm_below_dowell_all_valid_levels": bool(levels and all(l["femm_below_dowell"] for l in levels)),
                "femm_below_dowell_finest": None if finest is None else bool(finest["femm_below_dowell"]),
            }
    return out


def _build_topology_trend(
    config: MultilayerMeshConfig,
    frequencies: Sequence[float],
    convergence_by_key: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for f in frequencies:
        kb, ki = _key("block", f), _key("interleaved", f)
        ab, ai = convergence_by_key[kb], convergence_by_key[ki]
        mb = {float(cu): i for i, cu in enumerate(ab["copper_mesh_levels_mm"])}
        mi = {float(cu): i for i, cu in enumerate(ai["copper_mesh_levels_mm"])}
        common = sorted(set(mb) & set(mi), reverse=True)
        rows = []
        for cu in common:
            fb = float(ab["f_r_total"][mb[cu]])
            fi = float(ai["f_r_total"][mi[cu]])
            ratio = fi / fb
            rows.append(
                {
                    "mesh_copper_mm": float(cu),
                    "f_r_total_block": fb,
                    "f_r_total_interleaved": fi,
                    "ratio_interleaved_over_block": float(ratio),
                    "interleaved_reduction_pct": float((1.0 - ratio) * 100.0),
                    "interleaved_lower_loss": bool(ratio < 1.0),
                }
            )
        db = dowell_reference(config.base, "block", float(f) * 1e3)
        di = dowell_reference(config.base, "interleaved", float(f) * 1e3)
        dow_ratio = float(di["f_r_total"]) / float(db["f_r_total"])
        dow_red = (1.0 - dow_ratio) * 100.0
        finest_common = rows[-1] if rows else None  # common sorted coarse->fine
        out[_freq_key(f)] = {
            "frequency_khz": float(f),
            "levels": rows,
            "common_copper_mesh_levels_mm": common,
            "dowell": {
                "f_r_total_block": float(db["f_r_total"]),
                "f_r_total_interleaved": float(di["f_r_total"]),
                "ratio_interleaved_over_block": float(dow_ratio),
                "interleaved_reduction_pct": float(dow_red),
                "interleaved_lower_loss": bool(dow_ratio < 1.0),
            },
            "interleaved_lower_all_common_levels": bool(rows and all(r["interleaved_lower_loss"] for r in rows)),
            "finest_common_level": finest_common,
            "femm_finest_reduction_pct": None if finest_common is None else float(finest_common["interleaved_reduction_pct"]),
            "dowell_reduction_pct": float(dow_red),
            "femm_finest_reduction_smaller_than_dowell": None
            if finest_common is None
            else bool(
                finest_common["interleaved_lower_loss"]
                and finest_common["interleaved_reduction_pct"] < dow_red
            ),
        }
    return out


def _interpretation(
    convergence: Mapping[str, Mapping[str, Any]],
    air: Mapping[str, Mapping[str, Any]],
    dowell_cmp: Mapping[str, Mapping[str, Any]],
    trend: Mapping[str, Mapping[str, Any]],
    required_keys: Sequence[str],
) -> dict[str, Any]:
    finest_rel = {
        k: v["finest_two"]["abs_rel_change_f_r_total"]
        for k, v in convergence.items()
        if v.get("finest_two") is not None
    }
    finest_dowell = {
        k: {
            "femm_f_r_total": v["femm_finest"]["f_r_total_femm"],
            "dowell_f_r_total": v["femm_finest"]["f_r_total_dowell"],
            "rel_diff": v["femm_finest"]["rel_diff_femm_vs_dowell"],
            "femm_below_dowell": v["femm_finest"]["femm_below_dowell"],
        }
        for k, v in dowell_cmp.items()
        if v.get("femm_finest") is not None
    }
    air_rel = {
        k: v["abs_rel_change_f_r_total"]
        for k, v in air.items()
        if v.get("available") is True
    }
    observed = {
        "copper_mesh_converged_required": bool(
            required_keys and all(convergence[k]["converged"] is True for k in required_keys)
        ),
        "copper_mesh_converged_all_recorded_frequencies": bool(
            convergence and all(v["converged"] is True for v in convergence.values())
        ),
        "air_mesh_within_threshold_required": bool(
            required_keys and all(air[k].get("within_threshold") is True for k in required_keys)
        ),
        "finest_two_abs_rel_change_f_r_total_by_key": {k: float(v) for k, v in sorted(finest_rel.items())},
        "air_mesh_abs_rel_change_f_r_total_by_key": {k: float(v) for k, v in sorted(air_rel.items())},
        "finest_femm_vs_dowell_by_key": finest_dowell,
        "femm_f_r_total_below_dowell_finest_all_keys_recorded": bool(
            finest_dowell and all(v["femm_below_dowell"] for v in finest_dowell.values())
        ),
        "femm_f_r_total_below_dowell_all_valid_levels_all_keys": bool(
            dowell_cmp and all(v["femm_below_dowell_all_valid_levels"] for v in dowell_cmp.values())
        ),
        "interleaved_lower_than_block_all_common_levels_all_frequencies": bool(
            trend and all(v["interleaved_lower_all_common_levels"] for v in trend.values())
        ),
        "femm_finest_interleaved_reduction_smaller_than_dowell_all_frequencies": bool(
            trend and all(v["femm_finest_reduction_smaller_than_dowell"] is True for v in trend.values())
        ),
        "dowell_interleaved_lower_all_frequencies": bool(
            trend and all(v["dowell"]["interleaved_lower_loss"] for v in trend.values())
        ),
        "femm_below_dowell_pct_range_finest": None,
        "femm_finest_interleaved_reduction_pct_by_frequency": {
            fk: v["femm_finest_reduction_pct"] for fk, v in trend.items()
        },
        "dowell_interleaved_reduction_pct_by_frequency": {
            fk: v["dowell_reduction_pct"] for fk, v in trend.items()
        },
    }
    rel_vals = [v["rel_diff"] for v in finest_dowell.values()]
    if rel_vals:
        observed["femm_below_dowell_pct_range_finest"] = [float(min(rel_vals) * 100.0), float(max(rel_vals) * 100.0)]
    hypothesis = (
        "Working hypothesis (not independently verified here): in the open, core-less 2-D geometry the return flux can "
        "spread around the foil edges, so the tangential field between layers is weaker than the 1-D closed-window MMF "
        "assumed by Dowell; finite-width edge crowding adds loss but appears not to close the gap. The V0.1.6 result "
        "tests whether the V0.1.5 'FEMM absolute F_R below Dowell' observation survives copper-mesh refinement and a "
        "coarser air mesh: if the finest-two F_R change is within the pre-registered 1.5% and the air-mesh change within "
        "1.5%, the offset cannot be attributed to the tested mesh resolution. Confirming the cause still needs B/H field "
        "sampling or a core-included model; this probe does not measure the field distribution."
    )
    boundary = (
        "Absolute FEMM-vs-Dowell F_R offsets reflect different boundary conditions/geometry assumptions (2-D open "
        "core-less box with A = 0 outer boundary vs infinite-width 1-D closed-window Dowell) and are not a validation "
        "of either model against experiment. Convergence is demonstrated only for this 4-layer, 10 x 0.5 mm foil stack "
        "at the frequencies and mesh ranges recorded here, with an analytic R_dc reference and a single air-mesh "
        "coarsening check; it is not a universal FEMM accuracy guarantee."
    )
    return {"observed": observed, "hypothesis_not_independently_verified": hypothesis, "boundary": boundary}


def summarize_study(
    cases: Sequence[Mapping[str, Any]],
    plan: Sequence[Mapping[str, Any]],
    config: MultilayerMeshConfig,
    *,
    raw_cleanup: Mapping[str, Any] | None = None,
    limitations: Sequence[str] | None = None,
    v015_reproducibility: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Aggregate V0.1.6 results: copper convergence, air-mesh sensitivity, Dowell, checks (pure)."""
    case_list = list(cases)
    plan_list = list(plan)
    solved = [c for c in case_list if isinstance(c, Mapping) and c.get("solved") is True]
    passed = [c for c in solved if (c.get("checks") or {}).get("passed") is True]
    by_id = {str(c["case_id"]): c for c in case_list if isinstance(c, Mapping) and "case_id" in c}
    pf = config.primary_frequency_khz
    frequencies = sorted({float(p["frequency_khz"]) for p in plan_list})
    required_keys = [_key(t, pf) for t in TOPOLOGIES]

    convergence: dict[str, Any] = {}
    air: dict[str, Any] = {}
    for f in frequencies:
        for topo in TOPOLOGIES:
            key = _key(topo, f)
            level_entries = [
                p
                for p in plan_list
                if p["topology"] == topo
                and abs(float(p["frequency_khz"]) - f) < 1e-9
                and p["role"] == "copper_mesh_level"
                and abs(float(p["mesh_air_mm"]) - float(config.mesh_air_mm)) < 1e-12
            ]
            planned_cu = [float(p["mesh_copper_mm"]) for p in level_entries]
            level_records = [by_id[str(p["case_id"])] for p in level_entries if str(p["case_id"]) in by_id]
            convergence[key] = evaluate_copper_convergence(
                topo,
                f,
                level_records,
                levels_planned_mm=planned_cu,
                air_mm=float(config.mesh_air_mm),
                threshold_rel=float(config.convergence_tol_rel),
                per_layer_tol_rel=float(config.per_layer_tol_rel),
            )
            air_std_entry = None
            for p in level_entries:
                if abs(float(p["mesh_copper_mm"]) - config.air_check_copper_mm) < 1e-12:
                    air_std_entry = p
            air_coarse_entry = None
            for p in plan_list:
                if (
                    p["topology"] == topo
                    and abs(float(p["frequency_khz"]) - f) < 1e-9
                    and p["role"] == "air_mesh_check"
                ):
                    air_coarse_entry = p
            std_rec = by_id.get(str(air_std_entry["case_id"])) if air_std_entry is not None else None
            coarse_rec = by_id.get(str(air_coarse_entry["case_id"])) if air_coarse_entry is not None else None
            if std_rec is None or coarse_rec is None:
                missing = []
                if std_rec is None:
                    missing.append("standard_air_finest_copper_case")
                if coarse_rec is None:
                    missing.append("coarse_air_finest_copper_case")
                air[key] = {
                    "available": False,
                    "topology": topo,
                    "frequency_khz": f,
                    "copper_mesh_mm": float(config.air_check_copper_mm),
                    "air_mesh_standard_mm": float(config.mesh_air_mm),
                    "air_mesh_coarse_mm": float(config.mesh_air_coarse_mm),
                    "reason": "missing recorded case(s): " + ", ".join(missing),
                    "thresholds_rel": {
                        "total_f_r": float(config.air_mesh_tol_rel),
                        "max_per_layer_r_ac_k": float(config.air_per_layer_tol_rel),
                    },
                    "within_threshold": None,
                }
            elif not _valid_case_record(std_rec) or not _valid_case_record(coarse_rec):
                air[key] = {
                    "available": False,
                    "topology": topo,
                    "frequency_khz": f,
                    "copper_mesh_mm": float(config.air_check_copper_mm),
                    "air_mesh_standard_mm": float(config.mesh_air_mm),
                    "air_mesh_coarse_mm": float(config.mesh_air_coarse_mm),
                    "reason": "air-mesh record(s) present but not solved/passed gating checks",
                    "thresholds_rel": {
                        "total_f_r": float(config.air_mesh_tol_rel),
                        "max_per_layer_r_ac_k": float(config.air_per_layer_tol_rel),
                    },
                    "within_threshold": None,
                }
            else:
                air[key] = evaluate_air_mesh_sensitivity(
                    topo,
                    f,
                    std_rec,
                    coarse_rec,
                    threshold_rel=float(config.air_mesh_tol_rel),
                    per_layer_tol_rel=float(config.air_per_layer_tol_rel),
                )

    dowell_cmp = _build_dowell_comparison(config, frequencies, convergence)
    trend = _build_topology_trend(config, frequencies, convergence)
    interpretation = _interpretation(convergence, air, dowell_cmp, trend, required_keys)

    conv_values = list(convergence.values())
    air_values = list(air.values())
    finest_rel = [
        v["finest_two"]["abs_rel_change_f_r_total"]
        for v in conv_values
        if v.get("finest_two") is not None
    ]
    air_rel = [v["abs_rel_change_f_r_total"] for v in air_values if v.get("available") is True]
    per_layer_finest = [
        v["finest_two"]["max_abs_per_layer_rel_change_r_ac"]
        for v in conv_values
        if v.get("finest_two") is not None
    ]
    air_per_layer = [
        v["max_abs_per_layer_rel_change_r_ac"] for v in air_values if v.get("available") is True
    ]

    nodes = [int(c["mesh"]["nodes"]) for c in solved if isinstance(c.get("mesh"), Mapping)]
    elems = [int(c["mesh"]["elements"]) for c in solved if isinstance(c.get("mesh"), Mapping)]
    per_case_timings = {}
    for c in solved:
        ts = c.get("timings_s")
        if isinstance(ts, Mapping):
            per_case_timings[str(c["case_id"])] = {
                "setup": float(ts.get("setup", float("nan"))),
                "solve": float(ts.get("solve", float("nan"))),
                "total": float(ts.get("total", float("nan"))),
            }
    solve_times = [v["solve"] for v in per_case_timings.values() if math.isfinite(v["solve"])]
    total_times = [v["total"] for v in per_case_timings.values() if math.isfinite(v["total"])]

    max_z_eq_diff = None
    z_eq_diffs = []
    for c in solved:
        totals = c.get("totals") or {}
        zeq = totals.get("z_equivalent_total_ohm")
        r_ac = totals.get("r_ac_total_series_equiv_ohm")
        if isinstance(zeq, Mapping) and _finite_number(zeq.get("re")) and _finite_number(r_ac) and float(r_ac) > 0:
            z_eq_diffs.append(abs(float(zeq["re"]) - float(r_ac)) / float(r_ac))
    if z_eq_diffs:
        max_z_eq_diff = float(max(z_eq_diffs))

    checks = {
        "max_current_residual_rel": _max_check_value(solved, "current_residual_rel"),
        "max_net_ampturn_residual_rel": _max_check_value(solved, "net_ampturn_residual_rel"),
        "max_block_current_residual_rel": _max_check_value(solved, "block_current_residual_rel"),
        "max_net_block_current_residual_rel": _max_check_value(solved, "net_block_current_residual_rel"),
        "max_power_identity_total_rel": _max_check_value(solved, "power_identity_total_rel"),
        "max_per_layer_terminal_vs_loss_rel_diagnostic": _max_check_value(
            solved, "max_per_layer_terminal_vs_loss_rel"
        ),
        "limits": {
            "kcl_current_rel": float(_v015.KCL_LIMIT),
            "kcl_block_current_rel": float(_v015.BLOCK_KCL_LIMIT),
            "power_identity_rel": float(_v015.POWER_LIMIT),
            "fr_ge_one_tol": float(_v015.FR_GE_ONE_TOL),
        },
        "all_solved_cases_passed": bool(len(solved) > 0 and len(passed) == len(solved)),
        "all_per_layer_loss_positive": bool(
            len(solved) > 0
            and all((c.get("checks") or {}).get("per_layer_nonnegative_ok") is True for c in solved)
        ),
        "all_per_layer_f_r_ge_one": bool(
            len(solved) > 0 and all((c.get("checks") or {}).get("f_r_ge_one_ok") is True for c in solved)
        ),
        "max_abs_rel_diff_re_z_equivalent_vs_r_ac_total_diagnostic": max_z_eq_diff,
    }

    return {
        "cases_recorded": len(case_list),
        "cases_solved": len(solved),
        "cases_passed_checks": len(passed),
        "thresholds": {
            "convergence_tol_rel_total_f_r": float(config.convergence_tol_rel),
            "per_layer_tol_rel_r_ac_k": float(config.per_layer_tol_rel),
            "air_mesh_tol_rel_total_f_r": float(config.air_mesh_tol_rel),
            "air_per_layer_tol_rel_r_ac_k": float(config.air_per_layer_tol_rel),
            "v015_repro_tol_rel": float(V015_REPRO_TOL_REL),
        },
        "convergence_rule": CONVERGENCE_RULE,
        "air_mesh_rule": AIR_MESH_RULE,
        "rel_change_conventions": REL_CHANGE_CONVENTIONS,
        "copper_mesh_convergence": {
            "by_key": convergence,
            "required_keys": required_keys,
            "all_required_converged": bool(
                required_keys and all(convergence[k]["converged"] is True for k in required_keys)
            ),
            "all_converged_all_planned_frequencies": bool(
                conv_values and all(v["converged"] is True for v in conv_values)
            ),
            "all_mesh_refinement_effective": bool(
                conv_values and all(v["growth"]["mesh_refinement_effective"] is True for v in conv_values)
            ),
            "required_keys_converged_count": int(
                sum(1 for k in required_keys if convergence[k]["converged"] is True)
            ),
            "converged_count": int(sum(1 for v in conv_values if v["converged"] is True)),
            "keys_analyzed": len(conv_values),
            "max_finest_two_abs_rel_change_f_r_total": float(max(finest_rel)) if finest_rel else None,
            "max_finest_two_abs_per_layer_rel_change": float(max(per_layer_finest)) if per_layer_finest else None,
        },
        "air_mesh_sensitivity": {
            "by_key": air,
            "required_keys": required_keys,
            "air_check_copper_mm": float(config.air_check_copper_mm),
            "air_mesh_standard_mm": float(config.mesh_air_mm),
            "air_mesh_coarse_mm": float(config.mesh_air_coarse_mm),
            "all_required_within_threshold": bool(
                required_keys and all(air[k].get("within_threshold") is True for k in required_keys)
            ),
            "all_within_threshold_all_planned_frequencies": bool(
                air_values and all(v.get("within_threshold") is True for v in air_values)
            ),
            "available_count": int(sum(1 for v in air_values if v.get("available") is True)),
            "keys_analyzed": len(air_values),
            "max_abs_rel_change_f_r_total": float(max(air_rel)) if air_rel else None,
            "max_abs_per_layer_rel_change": float(max(air_per_layer)) if air_per_layer else None,
        },
        "dowell_comparison": {
            "by_key": dowell_cmp,
            "definitions": {
                "current_mapping": DOWELL_CURRENT_MAPPING,
                "f_r_total": "F_R,total = R_ac_total/R_dc_total = P_ac/P_dc for the same current distribution; FEMM P_ac is the time-average block loss (type 4); P_dc = 0.5*sum(I_set,k^2)*R_dc_layer",
            },
        },
        "topology_trend": {"by_frequency_khz": trend},
        "interpretation": interpretation,
        "checks": checks,
        "mesh": {
            "cases": len(solved),
            "nodes_min": min(nodes) if nodes else None,
            "nodes_max": max(nodes) if nodes else None,
            "elements_min": min(elems) if elems else None,
            "elements_max": max(elems) if elems else None,
        },
        "timings_s": {
            "cases_solved": len(solved),
            "solve_s_sum": float(sum(solve_times)) if solve_times else None,
            "case_total_s_sum": float(sum(total_times)) if total_times else None,
            "max_case_total_s": float(max(total_times)) if total_times else None,
            "case_time_budget_s": None
            if config.case_time_budget_s is None
            else float(config.case_time_budget_s),
            "per_case": per_case_timings,
        },
        "v015_reproducibility": None
        if v015_reproducibility is None
        else dict(v015_reproducibility),
        "raw_cleanup": dict(raw_cleanup) if raw_cleanup is not None else None,
        "limitations": list(limitations) if limitations is not None else [],
    }


# ---------------------------------------------------------------------------
# V0.1.5 read-only reproducibility check
# ---------------------------------------------------------------------------


def build_v015_reproducibility(
    v015_data: Mapping[str, Any] | None,
    v015_sha_before: str | None,
    v015_sha_after: str | None,
    v016_cases: Sequence[Mapping[str, Any]],
    *,
    tolerance_rel: float = V015_REPRO_TOL_REL,
) -> dict[str, Any]:
    """Compare V0.1.6 overlapping cases (same topology/frequency/copper/air mesh) with V0.1.5 (pure)."""
    if v015_data is None:
        return {
            "available": False,
            "reason": "V0.1.5 artifact not found or not readable",
            "path": "artifacts/data_factory/femm_ac_probe/multilayer_scan_v015.json",
            "read_only": True,
            "sha256_before": v015_sha_before,
            "sha256_after": v015_sha_after,
            "unchanged": bool(v015_sha_before is not None and v015_sha_before == v015_sha_after),
            "tolerance_rel": float(tolerance_rel),
            "overlap_pairs": [],
            "overlap_count": 0,
            "max_abs_rel_diff": None,
            "all_nodes_elements_equal": None,
            "all_overlap_matched": False,
            "within_tolerance": False,
        }
    v015_cases = [c for c in v015_data.get("cases", []) if isinstance(c, Mapping) and c.get("solved") is True]
    pairs: list[dict[str, Any]] = []
    all_diffs: list[float] = []
    for c in v016_cases:
        if not _valid_case_record(c):
            continue
        match = None
        for v in v015_cases:
            if (
                str(v.get("topology")) == str(c.get("topology"))
                and abs(float(v.get("frequency_khz")) - float(c.get("frequency_khz"))) < 1e-9
                and abs(float(v.get("mesh_copper_mm")) - float(c.get("mesh_copper_mm"))) < 1e-12
                and abs(float(v.get("mesh_air_mm")) - float(c.get("mesh_air_mm"))) < 1e-12
            ):
                match = v
                break
        if match is None:
            continue
        rel_fr = (float(c["totals"]["f_r_total"]) - float(match["totals"]["f_r_total"])) / float(
            match["totals"]["f_r_total"]
        )
        rel_rac = (
            float(c["totals"]["r_ac_total_series_equiv_ohm"])
            - float(match["totals"]["r_ac_total_series_equiv_ohm"])
        ) / float(match["totals"]["r_ac_total_series_equiv_ohm"])
        rel_p = (float(c["totals"]["p_total_block_loss_w"]) - float(match["totals"]["p_total_block_loss_w"])) / float(
            match["totals"]["p_total_block_loss_w"]
        )
        per_layer = []
        for lc, lv in zip(c["layers"], match["layers"]):
            rv = float(lv["r_ac_from_loss_ohm"])
            per_layer.append((float(lc["r_ac_from_loss_ohm"]) - rv) / rv)
        nodes_equal = int(c["mesh"]["nodes"]) == int(match["mesh"]["nodes"])
        elems_equal = int(c["mesh"]["elements"]) == int(match["mesh"]["elements"])
        pair = {
            "v016_case_id": str(c["case_id"]),
            "v015_case_id": str(match["case_id"]),
            "topology": str(c["topology"]),
            "frequency_khz": float(c["frequency_khz"]),
            "mesh_copper_mm": float(c["mesh_copper_mm"]),
            "mesh_air_mm": float(c["mesh_air_mm"]),
            "v016_f_r_total": float(c["totals"]["f_r_total"]),
            "v015_f_r_total": float(match["totals"]["f_r_total"]),
            "rel_diff_f_r_total": float(rel_fr),
            "rel_diff_r_ac_total": float(rel_rac),
            "rel_diff_p_total": float(rel_p),
            "per_layer_rel_diff_r_ac": [float(x) for x in per_layer],
            "max_abs_per_layer_rel_diff_r_ac": float(max(abs(x) for x in per_layer)),
            "v016_nodes": int(c["mesh"]["nodes"]),
            "v015_nodes": int(match["mesh"]["nodes"]),
            "nodes_equal": bool(nodes_equal),
            "v016_elements": int(c["mesh"]["elements"]),
            "v015_elements": int(match["mesh"]["elements"]),
            "elements_equal": bool(elems_equal),
        }
        pairs.append(pair)
        all_diffs.extend(
            [abs(rel_fr), abs(rel_rac), abs(rel_p), pair["max_abs_per_layer_rel_diff_r_ac"]]
        )
    max_abs = float(max(all_diffs)) if all_diffs else None
    all_nodes_elems_equal = bool(pairs and all(p["nodes_equal"] and p["elements_equal"] for p in pairs))
    within = bool(
        pairs
        and max_abs is not None
        and max_abs <= float(tolerance_rel)
        and all_nodes_elems_equal
    )
    unchanged = bool(
        v015_sha_before is not None and v015_sha_after is not None and v015_sha_before == v015_sha_after
    )
    return {
        "available": bool(pairs),
        "path": "artifacts/data_factory/femm_ac_probe/multilayer_scan_v015.json",
        "read_only": True,
        "sha256_before": v015_sha_before,
        "sha256_after": v015_sha_after,
        "unchanged": unchanged,
        "tolerance_rel": float(tolerance_rel),
        "overlap_pairs": pairs,
        "overlap_count": len(pairs),
        "max_abs_rel_diff": max_abs,
        "all_nodes_elements_equal": all_nodes_elems_equal,
        "all_overlap_matched": bool(pairs),
        "within_tolerance": within,
        "note": (
            "sanity check: V0.1.6 cases overlapping V0.1.5 (block/interleaved at 100 kHz, copper 0.035/0.020 mm, "
            "air 0.25 mm) should reproduce the delivered V0.1.5 numbers and mesh counts; the V0.1.5 artifact is "
            "opened read-only and its SHA-256 is compared before/after the run"
        ),
    }


# ---------------------------------------------------------------------------
# Real FEMM driver
# ---------------------------------------------------------------------------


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
        {"call": "reuse scripts/run_femm_ac_multilayer.py (V0.1.5) simulate_multilayer_case", "purpose": "identical 4-layer geometry, materials, circuits, boundary, solver and readout; V0.1.6 changes only the per-case copper/air mesh sizes"},
        {"call": "femm.newdocument(0); femm.mi_probdef(100e3, 'millimeters', 'planar', precision, depth_mm=1000, minangle=30, acsolver=0)", "purpose": "planar time-harmonic AC magnetics problem at 100 kHz"},
        {"call": "mi_addmaterial('CopperAC' Cduct=58.00464 MS/m; 'AirAC' Cduct=0); mi_addcircprop('L1'..'L4', +-0.5, 1)", "purpose": "linear copper at 20 degC, air/vacuum gaps, four series circuits with prescribed real peak currents"},
        {"call": "mi_setblockprop('CopperAC', 0, mesh_copper_mm, 'Lk', 0, 0, 1)", "purpose": "each copper foil gets the level-specific maximum element size 0.035 / 0.020 / 0.012 mm"},
        {"call": "mi_setblockprop('AirAC', 0, mesh_air_mm, '<None>', 0, 0, 0)", "purpose": "air block maximum element size 0.25 mm standard or 0.50 mm for the one-level air-mesh sensitivity case"},
        {"call": "mi_addboundprop('A0', 0,...)+mi_setsegmentprop('A0',...)", "purpose": "homogeneous Dirichlet A = 0 on the 30 mm x 20 mm air box outer boundary"},
        {"call": "mi_saveas(.fem); mi_analyze(1); mi_loadsolution(); mo_getcircuitproperties('Lk')", "purpose": "complex per-circuit [I, V, flux_linkage] readout, Z_k = V_k/I_k, S_k = 0.5*V_k*conj(I_k)"},
        {"call": "mo_selectblock(0, y_k); mo_blockintegral(4/6/2/5/7/0)", "purpose": "per-layer resistive loss (time-average W), total loss, magnetic energy, area, block current, A.J; mo_numnodes()/mo_numelements()"},
    ]


def _limitations(cfg: MultilayerMeshConfig) -> list[str]:
    c = cfg.base
    levels_txt = " / ".join(f"{v:g}" for v in cfg.mesh_copper_levels_mm)
    return [
        "2-D planar extrusion (depth = %.3f m) of a 4-layer foil stack; no 3-D terminations, vias, leads, core window or end effects."
        % c.depth_m,
        "Layers are separated by %.2f mm vacuum/air gaps and surrounded by air; the no-core return flux closes through air and the A = 0 outer box, so the 1-D closed-window MMF boundary conditions assumed by Dowell are only approximated."
        % c.layer_gap_mm,
        "Finite foil width %.1f mm x thickness %.2f mm in a %g mm x %g mm core-less air box: 2-D finite-width edge crowding and open-window return flux both differ from infinite-width 1-D Dowell, so absolute F_R values are not expected to match 1-D; layer-order direction and relative benefit are the primary comparison."
        % (c.width_mm, c.thickness_mm, 2 * c.box_half_x_mm, 2 * c.box_half_y_mm),
        "Each layer is an independent series circuit with a prescribed real peak current (+-%.2f A/layer); per-layer terminal real power and per-layer Joule loss can differ because mutual fields transfer real power between layers, while only their sum satisfies the total power identity."
        % c.current_per_layer_peak_a,
        "Copper mesh levels %s mm (coarse -> fine) are the maximum copper block element sizes handed to FEMM automesh; FEMM adapts locally so node/element growth is not a uniform h-refinement ratio. Convergence is judged only on the finest two copper levels against pre-registered thresholds %.1f%% (total F_R) and %.1f%% (max per-layer R_ac,k), with no Richardson extrapolation or GCI."
        % (levels_txt, cfg.convergence_tol_rel * 100.0, cfg.per_layer_tol_rel * 100.0),
        "Air-mesh sensitivity is a single coarsening step (%.2f mm standard vs %.2f mm coarse) at the finest copper level %.3f mm only; it is not a full air-mesh convergence study and says nothing about the outer-boundary truncation (30 mm x 20 mm A = 0 box) or air-mesh refinement beyond 0.25 mm."
        % (cfg.mesh_air_mm, cfg.mesh_air_coarse_mm, cfg.air_check_copper_mm),
        "Copper rho is fixed at the 20 degC constant 1.724e-8 ohm*m and R_dc = rho*depth/(w*t) is the analytic 0 Hz value; no separate FEMM 0 Hz anchor is solved per level and no temperature rise, thermal coupling, dielectric loss, core loss or hysteresis is modeled.",
        "Only single-frequency time-harmonic solves at %s kHz are included; no harmonics, no transient and no experimental validation are included. If the optional 400 kHz block is enabled, those cases are extra observations, not required for the primary-frequency verification."
        % ", ".join(f"{f:g}" for f in cfg.frequencies_khz),
        "L2_FEMM_2D_AC bounded research probe for mesh convergence and Dowell trend comparison only: NOT a production AC adapter, NOT surrogate training data, NOT 3-D, and NOT_RELEASED for hardware.",
        "Raw .fem/.ans files were hashed (SHA-256) and deleted after the run; only the cleanup manifest is kept, so re-inspection requires a script rerun.",
    ]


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
    if live_error is not None:
        return STATUS_UNVERIFIED
    if not cases:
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


def run_mesh_study(
    config: MultilayerMeshConfig | None = None,
    *,
    out_path: str | Path = DEFAULT_OUT,
    md_path: str | Path = DEFAULT_MD,
    temp_root: str | Path = DEFAULT_TEMP_ROOT,
    write_artifacts: bool = True,
    v015_path: str | Path = V015_ARTIFACT,
    prior_cleanup_manifests: Sequence[str | Path] | None = None,
) -> dict[str, Any]:
    """Run the bounded real-FEMM V0.1.6 mesh study, clean raw files and optionally write JSON + MD."""
    cfg = config or MultilayerMeshConfig()
    started = datetime.now(timezone.utc)
    t_all = time.perf_counter()
    out_file, md_file = Path(out_path), Path(md_path)
    tmp_root = Path(temp_root)
    if not str(tmp_root).isascii():
        raise ValueError(f"temp_root must be an ASCII path for FEMM, got {tmp_root}")
    prior_cleanups = [_load_prior_cleanup_manifest(p) for p in (prior_cleanup_manifests or [])]
    v015_file = Path(v015_path)
    v015_before = sha256_file(v015_file) if v015_file.exists() else None
    v015_data: dict[str, Any] | None = None
    v015_load_error: str | None = None
    if v015_file.exists():
        try:
            v015_data = json.loads(v015_file.read_text(encoding="utf-8"))
        except Exception as exc:  # recorded, never fabricated
            v015_load_error = f"{type(exc).__name__}: {exc}"
    v015_script_sha = sha256_file(_V015_SCRIPT_PATH) if _V015_SCRIPT_PATH.exists() else None
    self_script_sha = sha256_file(Path(__file__).resolve())

    plan = plan_mesh_cases(cfg)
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
        k = _key(str(entry["topology"]), float(entry["frequency_khz"]))
        if k not in dowell_refs:
            dowell_refs[k] = dowell_reference(cfg.base, str(entry["topology"]), float(entry["frequency_hz"]))

    meta: dict[str, Any] = {
        "timestamps_utc": {"started": started.isoformat(), "finished": None, "elapsed_s": None},
        "solver": {
            "name": "FEMM 4.2 22Oct2023 (fkern magnetics, time-harmonic planar)",
            "interface": "pyfemm mi_*/mo_* API inside one planarmag.solvers.femm.adapter.FemmSession (built-in cross-process lock + ASCII staging)",
            "femm_environment": env,
            "pyfemm_version": pyfemm_version,
            "tier_tag": "L2_FEMM_2D_AC_MULTILAYER_MESH_PROBE",
            "model_scope": "2-D planar time-harmonic magnetics with eddy currents; four isolated solid copper foils in four independent series circuits; copper-mesh levels and one air-mesh coarsening step",
        },
        "reused_from": {
            "v015_script": "scripts/run_femm_ac_multilayer.py",
            "v015_script_sha256": v015_script_sha,
            "v016_script": "scripts/run_femm_ac_multilayer_mesh_v016.py",
            "v016_script_sha256": self_script_sha,
            "note": "V0.1.6 imports the V0.1.5 script by path and calls its simulate_multilayer_case/build_case_record/dowell_reference unchanged; only mesh sizes per case and analysis are new",
        },
        "model": {
            "settings": cfg.to_metadata(),
            "geometry": {
                "foil_width_x_mm": float(cfg.base.width_mm),
                "foil_thickness_y_mm": float(cfg.base.thickness_mm),
                "layer_gap_y_mm": float(cfg.base.layer_gap_mm),
                "n_layers": int(cfg.base.n_layers),
                "stack_height_mm": float(cfg.base.stack_height_mm),
                "layer_centers_y_mm_bottom_to_top": layer_centers_mm(cfg.base),
                "air_box_half_x_mm": float(cfg.base.box_half_x_mm),
                "air_box_half_y_mm": float(cfg.base.box_half_y_mm),
                "air_box_size_mm": [2.0 * cfg.base.box_half_x_mm, 2.0 * cfg.base.box_half_y_mm],
                "depth_m": float(cfg.base.depth_m),
                "outer_boundary": "A = 0 on all four box sides (Prescribed A, A0=0)",
            },
            "material": {
                "copper": {
                    "rho_ohm_m": float(cfg.base.rho_ohm_m),
                    "sigma_s_per_m": float(cfg.base.sigma_s_per_m),
                    "sigma_ms_per_m": float(cfg.base.sigma_ms_per_m),
                    "mu_r": float(cfg.base.mu_r),
                    "temperature_c": float(cfg.base.temperature_c),
                    "note": "copper rho fixed at the 20 degC constant; FEMM Cduct is passed in MS/m",
                },
                "gaps_and_air": {
                    "relative_permeability": 1.0,
                    "conductivity_s_per_m": 0.0,
                    "note": "vacuum/air spacers, no dielectric or core material",
                },
            },
            "circuits": {
                "names_bottom_to_top": list(CIRCUIT_NAMES),
                "connection": "each layer is an independent series circuit (circuittype=1), turns=1, prescribed real peak current",
                "sign_patterns_bottom_to_top": {k: list(v) for k, v in SIGN_PATTERNS.items()},
                "current_distribution": CURRENT_DISTRIBUTION_NOTE,
                "total_resistance_and_dc_reference": TOTAL_RESISTANCE_DEFINITION,
                "complex_vi_definition": COMPLEX_VI_DEFINITION,
                "r_dc_layer_ohm": float(cfg.base.r_dc_layer_ohm),
                "r_dc_total_series_equiv_ohm": float(cfg.base.n_layers * cfg.base.r_dc_layer_ohm),
                "p_dc_total_w": float(
                    0.5 * cfg.base.n_layers * cfg.base.current_per_layer_peak_a**2 * cfg.base.r_dc_layer_ohm
                ),
            },
            "solver_settings": {
                "precision": float(cfg.base.precision),
                "min_angle_deg": float(cfg.base.min_angle_deg),
                "acsolver": int(cfg.base.acsolver),
                "units": "millimeters",
                "problem_type": "planar",
                "frequency_domain": "single-frequency time-harmonic (eddy currents in copper)",
            },
            "convergence_criteria": {
                "convergence_tol_rel_total_f_r": float(cfg.convergence_tol_rel),
                "per_layer_tol_rel_r_ac_k": float(cfg.per_layer_tol_rel),
                "air_mesh_tol_rel_total_f_r": float(cfg.air_mesh_tol_rel),
                "air_per_layer_tol_rel_r_ac_k": float(cfg.air_per_layer_tol_rel),
                "convergence_rule": CONVERGENCE_RULE,
                "air_mesh_rule": AIR_MESH_RULE,
                "rel_change_conventions": REL_CHANGE_CONVENTIONS,
                "preregistered": True,
                "note": "thresholds are pre-registered constants in the V0.1.6 script/JSON before inspecting V0.1.6 results; the total F_R threshold lies in the requested 1-2% band",
            },
        },
        "grid": {
            "planned_case_ids": [p["case_id"] for p in plan],
            "required_case_ids": [p["case_id"] for p in plan if p["required"]],
            "optional_case_ids": [p["case_id"] for p in plan if not p["required"]],
            "copper_level_case_ids": [p["case_id"] for p in plan if p["role"] == "copper_mesh_level"],
            "air_mesh_check_case_ids": [p["case_id"] for p in plan if p["role"] == "air_mesh_check"],
            "frequencies_khz": [float(f) for f in cfg.frequencies_khz],
            "copper_mesh_levels_mm": [float(v) for v in cfg.mesh_copper_levels_mm],
            "mesh_air_standard_mm": float(cfg.mesh_air_mm),
            "mesh_air_coarse_mm": float(cfg.mesh_air_coarse_mm),
            "air_mesh_check_copper_level_mm": float(cfg.air_check_copper_mm),
            "case_time_budget_s": None if cfg.case_time_budget_s is None else float(cfg.case_time_budget_s),
            "time_budget_scope": "case-phase elapsed time inside the FEMM session; FEMM lock wait (session_enter_s) is recorded separately and excluded from the case box",
            "executed_case_ids": [],
            "skipped_cases": skipped,
            "selection": None,
            "reduced_due_to_time_budget": False,
            "plan_order": "primary-frequency copper mesh levels coarse->fine (block, interleaved per level), then air-mesh check cases for both topologies at the finest copper level; optional secondary-frequency cases come last and are marked required=False",
        },
        "dowell_1d_reference": dowell_refs,
        "comparison_definitions": {
            "current_distribution": CURRENT_DISTRIBUTION_NOTE,
            "total_resistance_and_dc_reference": TOTAL_RESISTANCE_DEFINITION,
            "dowell_current_mapping": DOWELL_CURRENT_MAPPING,
            "complex_vi_definition": COMPLEX_VI_DEFINITION,
            "rel_change_conventions": REL_CHANGE_CONVENTIONS,
        },
    }
    result: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "study_id": STUDY_ID,
        "kind": KIND,
        "status": STATUS_UNVERIFIED,
        "status_meaning": {
            STATUS_VERIFIED: (
                "all required cases (copper levels + air-mesh checks at the primary frequency) solved in real FEMM, every "
                "recorded case passed its gating post-checks, both topologies met the pre-registered copper-mesh "
                "convergence criteria (mesh refinement effective + finest-two total F_R and per-layer R_ac,k within "
                "threshold), the air-mesh one-level check stayed within threshold, raw-file cleanup completed, and the "
                "V0.1.5 overlap reproduced with the V0.1.5 artifact unchanged"
            ),
            STATUS_FAILED: (
                "real FEMM ran but at least one recorded case failed a gating post-check, a pre-registered convergence / "
                "air-mesh / reproducibility criterion was not met, the V0.1.5 artifact changed, or raw cleanup was "
                "incomplete (see errors/cases/summary)"
            ),
            STATUS_UNVERIFIED: (
                "FEMM/pyfemm unavailable, the session failed, or required cases were skipped/not executed; no missing "
                "numbers are claimed"
            ),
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
            skipped.append({"case_id": entry["case_id"], "reason": "femm_environment_unavailable", "required": bool(entry["required"])})
    else:
        try:
            t_enter = time.perf_counter()
            with FemmSession() as session:  # one shared session; built-in cross-process lock held throughout
                session_enter_s = time.perf_counter() - t_enter
                t_cases = time.perf_counter()
                for entry in plan:
                    elapsed_cases = time.perf_counter() - t_cases
                    if cfg.case_time_budget_s is not None and elapsed_cases > float(cfg.case_time_budget_s):
                        skipped.append(
                            {
                                "case_id": entry["case_id"],
                                "reason": "case_time_budget_exceeded_before_start",
                                "required": bool(entry["required"]),
                                "elapsed_cases_s": float(elapsed_cases),
                            }
                        )
                        continue
                    try:
                        rec = simulate_multilayer_case(cfg_for_entry(cfg.base, entry), entry, run_dir, session=session)
                        case_rec = build_v016_case_record(entry, rec, cfg)
                    except FemmAcProbeError as exc:
                        cases.append(failed_v016_case_record(entry, exc.stage, str(exc)))
                        errors.append({"stage": exc.stage, "case_id": exc.case_id or entry["case_id"], "message": str(exc)})
                        continue
                    except Exception as exc:  # unexpected real failure; recorded, never fabricated
                        cases.append(failed_v016_case_record(entry, "unexpected", f"{type(exc).__name__}: {exc}"))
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
                    skipped.append({"case_id": entry["case_id"], "reason": "femm_session_unavailable", "required": bool(entry["required"])})

    # ---- raw manifest, per-case attachment and cleanup (always attempted) ----
    manifest: list[dict[str, Any]] = []
    manifest_error: str | None = None
    try:
        manifest = _collect_manifest_robust(run_dir)
    except Exception as exc:  # still clean below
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
    solved_count = sum(1 for c in cases if c.get("solved") is True)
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
        "manifest_complete": bool(manifest_error is None and len(manifest) == 2 * solved_count),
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
        meta["grid"]["selection"] = (
            f"reduced: executed {len(cases)} of {len(plan)} planned cases; {len(skipped)} skipped (see skipped_cases)"
        )

    # ---- V0.1.5 read-only reproducibility ----
    v015_after = sha256_file(v015_file) if v015_file.exists() else None
    if v015_after is not None and Path(v015_file).exists():
        v015_current = sha256_file(v015_file)
        v015_unchanged_actual = v015_before == v015_after == v015_current
    else:
        v015_unchanged_actual = v015_before is None and v015_after is None
    v015_repro = build_v015_reproducibility(v015_data, v015_before, v015_after, cases, tolerance_rel=V015_REPRO_TOL_REL)
    v015_repro["unchanged"] = bool(v015_unchanged_actual and v015_repro.get("unchanged", False))
    if v015_load_error:
        v015_repro["load_error"] = v015_load_error
    meta["v015_reproducibility"] = v015_repro

    # ---- summary / status ----
    limitations = _limitations(cfg)
    summary = summarize_study(
        cases,
        plan,
        cfg,
        raw_cleanup=summary_raw,
        limitations=limitations,
        v015_reproducibility={
            k: v015_repro[k]
            for k in (
                "available",
                "path",
                "read_only",
                "sha256_before",
                "sha256_after",
                "unchanged",
                "tolerance_rel",
                "overlap_count",
                "max_abs_rel_diff",
                "all_nodes_elements_equal",
                "all_overlap_matched",
                "within_tolerance",
            )
        },
    )
    result["summary"] = summary
    extra_checks = {
        "required_cases_recorded": {p["case_id"] for p in plan if p["required"]} <= set(executed_ids),
        "copper_mesh_converged_required": bool(summary["copper_mesh_convergence"]["all_required_converged"]),
        "air_mesh_within_threshold_required": bool(summary["air_mesh_sensitivity"]["all_required_within_threshold"]),
        "raw_manifest_complete": bool(manifest_error is None and raw_cleanup["manifest_complete"]),
        "raw_cleanup_completed": bool(raw_cleanup["completed"]),
        "v015_overlap_reproduced": bool(v015_repro.get("within_tolerance") is True),
        "v015_artifact_unchanged": bool(v015_repro.get("unchanged") is True),
        "prior_failed_attempts_cleaned": bool(
            all(p.get("all_deleted") is True for p in prior_cleanups)
        ),
    }
    if not env.get("available"):
        status = STATUS_UNVERIFIED
        rationale = "No real FEMM AC run was possible (environment unavailable); only failure evidence is recorded, no study numbers are claimed."
    else:
        status = classify_status(cases, plan, environment_available=True, live_error=session_error, extra_checks=extra_checks)
        if status == STATUS_VERIFIED:
            parts = []
            conv = summary["copper_mesh_convergence"]["by_key"]
            air = summary["air_mesh_sensitivity"]["by_key"]
            checks_max = summary["checks"]
            for topo in TOPOLOGIES:
                key = _key(topo, cfg.primary_frequency_khz)
                c = conv[key]
                ft = c["finest_two"]
                a = air[key]
                dw = summary["dowell_comparison"]["by_key"][key]
                parts.append(
                    f"{topo}: copper {c['copper_mesh_levels_mm']} mm nodes {c['nodes']} elements {c['elements']} "
                    f"F_R {[round(v, 4) for v in c['f_r_total']]} finest-two |dF_R|/F_R {ft['abs_rel_change_f_r_total'] * 100:.3f}% "
                    f"(per-layer max {ft['max_abs_per_layer_rel_change_r_ac'] * 100:.3f}%) converged={c['converged']}; "
                    f"air 0.50 vs 0.25 mm at {a['copper_mesh_mm']} mm: dF_R {a['abs_rel_change_f_r_total'] * 100:.3f}% "
                    f"within={a['within_threshold']}; finest F_R vs Dowell {dw['femm_finest']['rel_diff_femm_vs_dowell'] * 100:+.2f}%"
                )
            trend_txt = "; ".join(
                f"{fk} kHz interleaved/block={v['finest_common_level']['ratio_interleaved_over_block']:.4f}"
                if v.get("finest_common_level") is not None
                else f"{fk} kHz incomplete"
                for fk, v in sorted(summary["topology_trend"]["by_frequency_khz"].items(), key=lambda kv: float(kv[0]))
            )
            rationale = (
                f"Real FEMM 4.2 planar AC magnetics solved {summary['cases_solved']}/{len(plan)} planned case(s); every recorded "
                f"case passed its gating checks (max current residual {checks_max['max_current_residual_rel']:.2e}, max block-current "
                f"residual {checks_max['max_block_current_residual_rel']:.2e}, max power identity residual "
                f"{checks_max['max_power_identity_total_rel']:.2e}). Copper-mesh convergence (pre-registered {cfg.convergence_tol_rel * 100:g}% "
                f"total F_R / {cfg.per_layer_tol_rel * 100:g}% per-layer) and air-mesh sensitivity ({cfg.air_mesh_tol_rel * 100:g}% / "
                f"{cfg.air_per_layer_tol_rel * 100:g}%) passed: " + " | ".join(parts) + f". Topology trend: {trend_txt}. "
                f"V0.1.5 overlap reproduced (max abs rel diff {v015_repro.get('max_abs_rel_diff')}); V0.1.5 artifact unchanged="
                f"{v015_repro.get('unchanged')}. VERIFIED_LIVE_AC covers only this bounded 2-D 4-layer mesh study."
            )
        elif status == STATUS_FAILED:
            reasons = []
            bad_cases = [
                str(c["case_id"]) for c in cases if c.get("solved") is not True or (c.get("checks") or {}).get("passed") is not True
            ]
            if bad_cases:
                reasons.append("failed case(s): " + ", ".join(bad_cases))
            not_conv = [k for k, v in summary["copper_mesh_convergence"]["by_key"].items() if v["converged"] is not True]
            if not_conv:
                reasons.append("copper mesh not converged at pre-registered criterion: " + ", ".join(not_conv))
            not_air = [
                k for k, v in summary["air_mesh_sensitivity"]["by_key"].items() if v.get("within_threshold") is not True
            ]
            if not_air:
                reasons.append("air mesh sensitivity not within threshold/available: " + ", ".join(not_air))
            if not extra_checks["raw_manifest_complete"] or not extra_checks["raw_cleanup_completed"]:
                reasons.append("raw-file manifest/cleanup incomplete")
            if not extra_checks["v015_overlap_reproduced"]:
                reasons.append("V0.1.5 overlap not reproduced within tolerance")
            if not extra_checks["v015_artifact_unchanged"]:
                reasons.append("V0.1.5 artifact hash changed or missing")
            if not extra_checks["prior_failed_attempts_cleaned"]:
                reasons.append("a prior failed attempt's raw cleanup manifest is not all_deleted")
            rationale = "Real FEMM run completed but pre-registered expectations were not all met: " + "; ".join(reasons)
        elif session_error is not None:
            rationale = "Real FEMM session failed; see errors. Only completed case results are retained."
        elif not cases and skipped:
            rationale = (
                f"No cases were executed: {len(skipped)} planned case(s) skipped (see skipped_cases/errors); "
                "results are incomplete and not classified as verified."
            )
        elif not any(c.get("solved") is True for c in cases):
            rationale = "Real FEMM cases failed; see errors/cases. No numbers are claimed for failed cases."
        elif not {p["case_id"] for p in plan if p["required"]} <= set(executed_ids):
            missing = sorted({p["case_id"] for p in plan if p["required"]} - set(executed_ids))
            rationale = (
                "Required cases were skipped or not executed (see skipped_cases/errors): " + ", ".join(missing)
                + "; results are partial and not classified as verified."
            )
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
        write_json(out_file, result)
        write_text(md_file, render_markdown(result, json_path=out_file))
    return result


# ---------------------------------------------------------------------------
# Markdown rendering
# ---------------------------------------------------------------------------


def _fmt_pct(value: float) -> str:
    return f"{value * 100:+.3f}%"


def render_markdown(result: Mapping[str, Any], *, json_path: str | Path | None = None) -> str:
    """Compact human-readable summary generated strictly from the result dictionary."""
    meta = result["metadata"]
    summary = result["summary"]
    cases = result["cases"]
    raw = result["raw_cleanup"]
    model = meta["model"]
    settings = model["settings"]
    v016 = settings
    base = settings["base_v015_settings"]
    geometry = model["geometry"]
    circuits = model["circuits"]
    timings = result.get("timings_s", {})
    crit = model["convergence_criteria"]
    lines: list[str] = []
    lines.append("# FEMM 2-D 交流 4 层箔：铜网格 3 档收敛与空气网格敏感性（V0.1.6）")
    lines.append("")
    lines.append(f"- **状态：`{result['status']}`** — {result['status_rationale']}")
    lines.append(
        f"- 生成时间（UTC）：`{meta['timestamps_utc']['finished']}`；总耗时 {timings.get('total_s', 0.0):.1f} s"
        f"（取锁等待 {timings.get('session_enter_s', 0.0):.2f} s，不计入 case 盒；求解阶段 {timings.get('cases_phase_s', 0.0):.1f} s，"
        f"case 盒上限 {v016['case_time_budget_s']} s）"
    )
    lines.append(
        f"- 求解器：{meta['solver']['name']}；pyfemm `{meta['solver'].get('pyfemm_version')}`；经 `FemmSession` 内置跨进程锁调用"
    )
    lines.append(
        "- 物理口径：2-D planar 时谐磁问题（`newdocument(0)` + `mi_*`/`mo_*`），含涡流；仅是这组 4 层堆叠探针模型的实测网格研究，"
        "不是生产 AC 适配器，不是 3-D，也不是硬件发布（NOT_RELEASED）"
    )
    lines.append(
        "- 复用：几何/电路/求解/读数代码直接 import 自 `scripts/run_femm_ac_multilayer.py`（V0.1.5），"
        f"该脚本 SHA-256 `{meta['reused_from']['v015_script_sha256']}`"
    )
    if json_path is not None:
        lines.append(f"- 数据：`{Path(json_path).name}`（同目录），本文件由其自动生成")
    lines.append("")
    lines.append("## 模型与电路（复用 V0.1.5）")
    lines.append("")
    lines.append(
        f"- 几何：4 层铜箔，每层宽 {base['width_mm']:g} mm（x）× 厚 {base['thickness_mm']:g} mm（y），层间 {base['layer_gap_mm']:g} mm 真空间隔，"
        f"层中心 y（L1→L4）= {', '.join(f'{v:g}' for v in geometry['layer_centers_y_mm_bottom_to_top'])} mm；"
        f"空气盒 {geometry['air_box_size_mm'][0]:g} mm × {geometry['air_box_size_mm'][1]:g} mm，外边界 A = 0，depth = {geometry['depth_m']:g} m"
    )
    lines.append(
        f"- 铜：ρ = {base['rho_ohm_m']:g} Ω·m（20 °C 固定），σ = {model['material']['copper']['sigma_ms_per_m']:.5f} MS/m，μr = {base['mu_r']:g}；"
        f"R_dc_layer = {circuits['r_dc_layer_ohm']:.6g} Ω，R_dc_total = {circuits['r_dc_total_series_equiv_ohm']:.6g} Ω，"
        f"P_dc = {circuits['p_dc_total_w']:.6g} W"
    )
    lines.append(
        f"- 电路：4 个独立串联电路（circuittype = 1，turns = 1），每层 ±{base['current_per_layer_peak_a']:g} A 实数峰值电流："
        f"block = {list(circuits['sign_patterns_bottom_to_top']['block'])}，interleaved = {list(circuits['sign_patterns_bottom_to_top']['interleaved'])}；"
        "净安匝为 0"
    )
    lines.append(
        f"- 网格扫描：铜网格 {', '.join(f'{v:g}' for v in v016['mesh_copper_levels_mm'])} mm（粗→细，3 档）；"
        f"空气网格标准 {v016['air_mesh_standard_mm']:g} mm，粗档 {v016['air_mesh_coarse_mm']:g} mm 仅用于最细铜网格 {v016['air_mesh_check_copper_level_mm']:g} mm 档的一档检查；"
        f"频率 {'、'.join(f'{f:g} kHz' for f in v016['frequencies_khz'])}；precision = {base['precision']:g}，"
        f"min_angle = {base['min_angle_deg']:g}°，acsolver = {base['acsolver']}"
    )
    lines.append(
        f"- 电阻/功率口径：{circuits['total_resistance_and_dc_reference']}"
    )
    lines.append(
        f"- 总复 V/I 口径：{circuits['complex_vi_definition']}"
    )
    lines.append("")
    lines.append("## 预注册判据（求解前固定，写入 JSON）")
    lines.append("")
    lines.append(
        f"- 铜网格收敛：最细两档总 F_R 相对变化 ≤ **{crit['convergence_tol_rel_total_f_r'] * 100:g}%**，"
        f"逐层 R_ac,k 最大相对变化 ≤ **{crit['per_layer_tol_rel_r_ac_k'] * 100:g}%**；且所有计划档位已记录/求解/通过校验，"
        "相邻粗→细档节点数与单元数严格增加（mesh_refinement_effective）"
    )
    lines.append(
        f"- 空气网格敏感性（最细铜网格 {v016['air_mesh_check_copper_level_mm']:g} mm，{v016['air_mesh_standard_mm']:g} vs {v016['air_mesh_coarse_mm']:g} mm）："
        f"总 F_R 相对变化 ≤ **{crit['air_mesh_tol_rel_total_f_r'] * 100:g}%**，逐层最大相对变化 ≤ **{crit['air_per_layer_tol_rel_r_ac_k'] * 100:g}%**，两档均需通过校验"
    )
    lines.append(f"- 规则：{crit['rel_change_conventions']}")
    lines.append("")
    lines.append("## 真实 FEMM 求解结果（逐 case）")
    lines.append("")
    if cases:
        lines.append("| case | 层序 | 铜网格 (mm) | 空气网格 (mm) | 节点/单元 | F_R,total | R_ac,total (Ω) | P_total (W) | 最大电流残差 | 净安匝残差 | 块电流残差 | 功率恒等式残差 | 耗时 setup/solve/total (s) | 通过 |")
        lines.append("|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|")
        for c in cases:
            if c.get("solved") is not True:
                lines.append(
                    f"| {c['case_id']} | {c.get('topology', '—')} | {c.get('mesh_copper_mm', '—')} | {c.get('mesh_air_mm', '—')} | — | — | — | — | — | — | — | — | — | False（失败） |"
                )
                continue
            t = c["totals"]
            chk = c["checks"]
            ts = c.get("timings_s") or {}
            lines.append(
                f"| {c['case_id']} | {c['topology']} | {c['mesh_copper_mm']:g} | {c['mesh_air_mm']:g} | {c['mesh']['nodes']}/{c['mesh']['elements']} | "
                f"{t['f_r_total']:.4f} | {t['r_ac_total_series_equiv_ohm']:.6g} | {t['p_total_block_loss_w']:.6g} | "
                f"{chk['current_residual_rel']:.2e} | {chk['net_ampturn_residual_rel']:.2e} | {chk['block_current_residual_rel']:.2e} | "
                f"{chk['power_identity_total_rel']:.2e} | {ts.get('setup', 0.0):.2f}/{ts.get('solve', 0.0):.2f}/{ts.get('total', 0.0):.2f} | {chk['passed']} |"
            )
        lines.append("")
        lines.append(
            "约定：`mo_getcircuitproperties` 返回复相量 `[I, V, flux]`；`Z_k = V_k/I_k`；AC 下 `mo_blockintegral(4)` 为峰值电流对应的时间平均电阻损耗；"
            "块电流残差/净安匝残差为 KCL 类检查，功率恒等式残差为 `|ΣP_block − Σ0.5Re(V_k·I_k*)| / |Σ0.5Re(V_k·I_k*)|`。"
        )
        lines.append("")
        lines.append("### 逐层读数与总复 V/I（各已求解 case）")
        lines.append("")
        lines.append("| case | 层 | 设定峰值 I (A) | Re(I_k) (A) | Im(I_k) (A) | Re(V_k) (V) | Im(V_k) (V) | Re(Z_k) (Ω) | Im(Z_k) (Ω) | 块损耗 (W) | R_ac,k (Ω) | F_R,k |")
        lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
        for c in cases:
            if c.get("solved") is not True:
                continue
            for lay in c["layers"]:
                lines.append(
                    f"| {c['case_id']} | L{lay['layer_index']} | {lay['current_set_peak_a']:+.2f} | "
                    f"{lay['current_femm']['re']:.6g} | {lay['current_femm']['im']:.3g} | "
                    f"{lay['voltage_femm']['re']:.6g} | {lay['voltage_femm']['im']:.6g} | "
                    f"{lay['z_terminal_ohm']['re']:.6g} | {lay['z_terminal_ohm']['im']:.6g} | "
                    f"{lay['block_resistive_loss_w']:.6g} | {lay['r_ac_from_loss_ohm']:.6g} | {lay['f_r_from_loss']:.4f} |"
                )
        lines.append("")
        lines.append("| case | ΣV_k 复和 (V) | S_total = P+jQ (VA) | Z_eq,total = 2S/I_peak² (Ω) | 备注 |")
        lines.append("|---|---:|---:|---:|---|")
        for c in cases:
            if c.get("solved") is not True:
                continue
            t = c["totals"]
            sv = t.get("sum_complex_voltage_v", {"re": 0.0, "im": 0.0})
            sp = t.get("total_complex_power_va", {"re": 0.0, "im": 0.0})
            ze = t.get("z_equivalent_total_ohm", {"re": 0.0, "im": 0.0, "magnitude": 0.0})
            lines.append(
                f"| {c['case_id']} | {sv['re']:.3e} {sv['im']:+.3e}j | {sp['re']:.6g} {sp['im']:+.6g}j | "
                f"{ze['re']:.6g} {ze['im']:+.6g}j (mag={ze['magnitude']:.6g}) | Re(Z_eq)≈R_ac,total={t['r_ac_total_series_equiv_ohm']:.6g} |"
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

    lines.append("")
    lines.append("## 铜网格 3 档收敛（总 F_R / R_ac,total 与逐层 R_ac,k）")
    lines.append("")
    conv = summary["copper_mesh_convergence"]["by_key"]
    lines.append(
        "| 层序 | 频率 (kHz) | 铜网格 (mm) | 节点 | 单元 | F_R,total = R_ac,total/R_dc,total | 是否低于 Dowell (1-D) | 最细两档总 F_R 相对变化 | 最细两档逐层最大相对变化 | 节点/单元逐档严格增长 | 达到阈值 | 收敛 |"
    )
    lines.append("|---|---:|---|---:|---:|---:|---|---:|---:|---|---|---|")
    for key, an in conv.items():
        ft = an.get("finest_two")
        ft_txt = "—" if ft is None else _fmt_pct(ft["signed_rel_change_f_r_total"])
        ft_layer_txt = "—" if ft is None else _fmt_pct(ft["max_abs_per_layer_rel_change_r_ac"])
        meets_txt = "—" if ft is None else str(ft["meets_threshold_total"] and ft["meets_threshold_per_layer"])
        dw = summary["dowell_comparison"]["by_key"][key]
        below_txt = "—" if not dw["femm_levels"] else str(dw["femm_below_dowell_all_valid_levels"])
        lines.append(
            f"| {an['topology']} | {an['frequency_khz']:g} | {', '.join(f'{v:g}' for v in an['copper_mesh_levels_mm']) or '—'} | "
            f"{', '.join(str(v) for v in an['nodes']) or '—'} | {', '.join(str(v) for v in an['elements']) or '—'} | "
            f"{', '.join(f'{v:.4f}' for v in an['f_r_total']) or '—'} | {below_txt} | {ft_txt} | {ft_layer_txt} | "
            f"{an['growth']['mesh_refinement_effective']} | {meets_txt} | {an['converged']} |"
        )
    lines.append("")
    lines.append(
        f"- 预注册阈值：总 F_R {summary['thresholds']['convergence_tol_rel_total_f_r'] * 100:g}%（位于 1–2% 区间），"
        f"逐层 R_ac,k {summary['thresholds']['per_layer_tol_rel_r_ac_k'] * 100:g}%"
    )
    lines.append(
        f"- 必需层序（主频率）全部收敛：`{summary['copper_mesh_convergence']['all_required_converged']}`；"
        f"全部计划频率收敛：`{summary['copper_mesh_convergence']['all_converged_all_planned_frequencies']}`；"
        f"最大最细两档总 F_R 相对变化：`{summary['copper_mesh_convergence']['max_finest_two_abs_rel_change_f_r_total']}`"
    )
    for key, an in conv.items():
        ft = an.get("finest_two")
        if ft is None:
            continue
        lines.append(
            f"- {key}：{ft['from_mesh_copper_mm']:g} → {ft['to_mesh_copper_mm']:g} mm，"
            f"F_R {ft['f_r_total_from']:.6f} → {ft['f_r_total_to']:.6f}（R_ac,total/R_dc,total 同值），"
            f"signed Δ={ft['signed_rel_change_f_r_total'] * 100:+.4f}%，绝对值 {ft['abs_rel_change_f_r_total'] * 100:.4f}%；"
            f"逐层 Δ={', '.join(f'{v * 100:+.4f}%' for v in ft['per_layer_signed_rel_change_r_ac'])}"
            f"（最大在第 {ft['max_abs_per_layer_rel_change_layer_index']} 层 {ft['max_abs_per_layer_rel_change_circuit']}，"
            f"{ft['max_abs_per_layer_rel_change_r_ac'] * 100:.4f}%）；"
            f"节点 {an['growth']['adjacent_pairs'][-1]['nodes_from']}→{an['growth']['adjacent_pairs'][-1]['nodes_to']}，"
            f"单元 {an['growth']['adjacent_pairs'][-1]['elements_from']}→{an['growth']['adjacent_pairs'][-1]['elements_to']}"
        )
    lines.append("")
    lines.append("## 空气网格一档敏感性（最细铜网格档，0.25 mm vs 0.50 mm）")
    lines.append("")
    air = summary["air_mesh_sensitivity"]["by_key"]
    lines.append("| 层序 | 频率 (kHz) | 铜网格 (mm) | 空气标准/粗 (mm) | 节点 标准/粗 | 单元 标准/粗 | F_R 标准空气 | F_R 粗空气 | 总 F_R 相对变化 | 逐层最大相对变化 | 在阈值内 |")
    lines.append("|---|---:|---:|---|---:|---:|---:|---:|---:|---:|---|")
    for key, a in air.items():
        if a.get("available") is not True:
            lines.append(
                f"| {a.get('topology', '—')} | {a.get('frequency_khz', 0):g} | {a.get('copper_mesh_mm', 0):g} | "
                f"{a.get('air_mesh_standard_mm', 0):g}/{a.get('air_mesh_coarse_mm', 0):g} | — | — | — | — | — | — | 不可用：{_md_cell(a.get('reason', '—'))} |"
            )
            continue
        lines.append(
            f"| {a['topology']} | {a['frequency_khz']:g} | {a['copper_mesh_mm']:g} | {a['air_mesh_standard_mm']:g}/{a['air_mesh_coarse_mm']:g} | "
            f"{a['standard_nodes']}/{a['coarse_nodes']} | {a['standard_elements']}/{a['coarse_elements']} | "
            f"{a['f_r_total_standard_air']:.6f} | {a['f_r_total_coarse_air']:.6f} | {_fmt_pct(a['signed_rel_change_f_r_total'])} | "
            f"{_fmt_pct(a['max_abs_per_layer_rel_change_r_ac'])} | {a['within_threshold']} |"
        )
    lines.append("")
    lines.append(
        f"- 空气档比较固定在铜网格 {summary['air_mesh_sensitivity']['air_check_copper_mm']:g} mm（最细铜档），只做一档粗化检查；"
        f"必需层序全部在阈值内：`{summary['air_mesh_sensitivity']['all_required_within_threshold']}`；"
        f"最大总 F_R 相对变化：`{summary['air_mesh_sensitivity']['max_abs_rel_change_f_r_total']}`"
    )
    lines.append("")
    lines.append("## 与 Dowell 1-D 同口径对照（每档）及层序趋势")
    lines.append("")
    lines.append("| 层序 | 频率 (kHz) | 铜网格 (mm) | FEMM F_R,total | Dowell F_R,total | FEMM 相对 Dowell | FEMM 低于 Dowell |")
    lines.append("|---|---:|---:|---:|---:|---:|---|")
    dow = summary["dowell_comparison"]["by_key"]
    for key, d in dow.items():
        for lv in d["femm_levels"]:
            lines.append(
                f"| {d['topology']} | {d['frequency_khz']:g} | {lv['mesh_copper_mm']:g} | {lv['f_r_total_femm']:.4f} | "
                f"{lv['f_r_total_dowell']:.4f} | {_fmt_pct(lv['rel_diff_femm_vs_dowell'])} | {lv['femm_below_dowell']} |"
            )
    lines.append("")
    trend = summary["topology_trend"]["by_frequency_khz"]
    for fk in sorted(trend, key=float):
        t = trend[fk]
        lines.append(
            f"- {fk} kHz：Dowell interleaved/block = {t['dowell']['ratio_interleaved_over_block']:.4f}"
            f"（降低 {t['dowell']['interleaved_reduction_pct']:.2f}%）"
        )
        for row in t["levels"]:
            lines.append(
                f"  - 铜网格 {row['mesh_copper_mm']:g} mm：FEMM block {row['f_r_total_block']:.4f} vs interleaved "
                f"{row['f_r_total_interleaved']:.4f}，比值 {row['ratio_interleaved_over_block']:.4f}"
                f"（降低 {row['interleaved_reduction_pct']:.2f}%），interleaved 更低 = {row['interleaved_lower_loss']}"
            )
        lines.append(
            f"  - 最细共同档 FEMM 降低 {t['femm_finest_reduction_pct']}% vs Dowell 降低 {t['dowell_reduction_pct']:.2f}%；"
            f"FEMM 降低幅度小于 Dowell = {t['femm_finest_reduction_smaller_than_dowell']}"
        )
    lines.append("")
    lines.append("### 观测、推断与边界")
    lines.append("")
    obs = summary["interpretation"]["observed"]
    finest_below = {k: v for k, v in obs["finest_femm_vs_dowell_by_key"].items()}
    lines.append(
        f"- **观测（本探针实测）**：主频率必需层序铜网格收敛 = `{obs['copper_mesh_converged_required']}`；"
        f"空气网格一档检查在阈值内 = `{obs['air_mesh_within_threshold_required']}`；"
        f"最细两档总 F_R 相对变化 = `{obs['finest_two_abs_rel_change_f_r_total_by_key']}`；"
        f"空气网格总 F_R 相对变化 = `{obs['air_mesh_abs_rel_change_f_r_total_by_key']}`；"
        f"最细档 FEMM F_R 全部低于 Dowell = `{obs['femm_f_r_total_below_dowell_finest_all_keys_recorded']}`，"
        f"全部有效档均低于 Dowell = `{obs['femm_f_r_total_below_dowell_all_valid_levels_all_keys']}`；"
        f"全部有效档 interleaved 更低 = `{obs['interleaved_lower_than_block_all_common_levels_all_frequencies']}`"
    )
    for key, v in sorted(finest_below.items()):
        lines.append(
            f"  - {key} 最细档：FEMM F_R {v['femm_f_r_total']:.6f} vs Dowell {v['dowell_f_r_total']:.6f}，"
            f"相对差 {_fmt_pct(v['rel_diff'])}（{(v['rel_diff']) * 100:+.2f}%），FEMM 低于 Dowell = {v['femm_below_dowell']}"
        )
    lines.append(f"- **推断（未在本探针独立验证）**：{summary['interpretation']['hypothesis_not_independently_verified']}")
    lines.append(f"- **边界**：{summary['interpretation']['boundary']}")
    lines.append("")
    lines.append("## 与 V0.1.5 的重叠档复现（只读核对）")
    lines.append("")
    v015r = meta.get("v015_reproducibility") or {}
    if v015r.get("available"):
        lines.append(
            f"- V0.1.5 artifact 只读核对：运行前后 SHA-256 一致 = `{v015r.get('unchanged')}`；"
            f"重叠 case 数 = {v015r.get('overlap_count')}；最大绝对相对差 = `{v015r.get('max_abs_rel_diff')}`；"
            f"节点/单元完全一致 = `{v015r.get('all_nodes_elements_equal')}`；"
            f"在 {v015r.get('tolerance_rel', 0) * 100:g}% 容差内 = `{v015r.get('within_tolerance')}`"
        )
        lines.append("")
        lines.append("| V0.1.6 case | V0.1.5 case | 铜/空气 (mm) | V0.1.6 F_R | V0.1.5 F_R | F_R 相对差 | 节点一致 | 单元一致 |")
        lines.append("|---|---|---|---:|---:|---:|---|---|")
        for p in v015r.get("overlap_pairs", []):
            lines.append(
                f"| {p['v016_case_id']} | {p['v015_case_id']} | {p['mesh_copper_mm']:g}/{p['mesh_air_mm']:g} | "
                f"{p['v016_f_r_total']:.6f} | {p['v015_f_r_total']:.6f} | {_fmt_pct(p['rel_diff_f_r_total'])} | "
                f"{p['nodes_equal']} | {p['elements_equal']} |"
            )
    else:
        lines.append(f"- V0.1.5 重叠复现不可用：{_md_cell(v015r.get('reason', '—'))}")
    lines.append("")
    lines.append("## 校验汇总（门控项决定状态）")
    lines.append("")
    chk = summary["checks"]
    lines.append("| 检查 | 门控 | 数值 | 限值 |")
    lines.append("|---|---|---:|---:|")
    lim = chk["limits"]

    def _fmt_or_dash(v):
        return "—" if v is None else f"{v:.3e}"

    rows = [
        ("max current residual |I_FEMM−I_set|/|I_set|", _fmt_or_dash(chk["max_current_residual_rel"]), f"{lim['kcl_current_rel']:g}"),
        ("max net ampere-turn |ΣI|/Σ|I_set|", _fmt_or_dash(chk["max_net_ampturn_residual_rel"]), f"{lim['kcl_current_rel']:g}"),
        ("max block-current |I_block−I_circuit|/|I_circuit|", _fmt_or_dash(chk["max_block_current_residual_rel"]), f"{lim['kcl_block_current_rel']:g}"),
        ("max net block current |ΣI_block|/Σ|I_set|", _fmt_or_dash(chk["max_net_block_current_residual_rel"]), f"{lim['kcl_block_current_rel']:g}"),
        ("max total power identity |P_block−P_circuits|/P_circuits", _fmt_or_dash(chk["max_power_identity_total_rel"]), f"{lim['power_identity_rel']:g}"),
        ("all solved cases passed per-case gating checks", str(chk["all_solved_cases_passed"]), "True"),
        ("all per-layer block loss > 0", str(chk["all_per_layer_loss_positive"]), "True"),
        ("all per-layer F_R,k ≥ 1 − 1e-6", str(chk["all_per_layer_f_r_ge_one"]), "True"),
        ("required copper mesh converged (pre-registered)", str(summary["copper_mesh_convergence"]["all_required_converged"]), "True"),
        ("required air mesh within threshold (pre-registered)", str(summary["air_mesh_sensitivity"]["all_required_within_threshold"]), "True"),
        ("V0.1.5 overlap reproduced (read-only)", str(v015r.get("within_tolerance")), "True"),
        ("V0.1.5 artifact unchanged (SHA-256 before==after)", str(v015r.get("unchanged")), "True"),
        ("raw files hashed and deleted (manifest complete)", str(bool(raw.get("completed") and raw.get("all_deleted"))), "True"),
    ]
    for name, val, limit_txt in rows:
        lines.append(f"| {_md_cell(name)} | 是 | {val} | {limit_txt} |")
    lines.append(
        f"| max abs rel diff Re(Z_eq,total) vs R_ac,total（诊断，非门控） | 否 | {_fmt_or_dash(chk.get('max_abs_rel_diff_re_z_equivalent_vs_r_ac_total_diagnostic'))} | — |"
    )
    lines.append(
        f"| max per-layer terminal real power vs own block loss（诊断，非门控） | 否 | {_fmt_or_dash(chk.get('max_per_layer_terminal_vs_loss_rel_diagnostic'))} | — |"
    )
    lines.append("")
    lines.append("## 原始文件与清理")
    lines.append("")
    lines.append(
        f"- 暂存根目录：`{raw['temp_root']}`；运行子目录 `{raw['run_dir']}`；共 {raw.get('file_count', 0)} 个文件 / {raw.get('total_bytes', 0)} 字节；"
        f"全部删除：`{raw.get('all_deleted')}`；运行子目录已删除：`{not raw.get('run_dir_exists_after_cleanup')}`；"
        f"临时根目录已删除：`{raw.get('temp_root_removed')}`；目录已不存在：`{not raw.get('temp_dir_exists_after_cleanup')}`"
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
                f"- 尝试：{_md_cell(item.get('attempt', '—'))}；原因：{_md_cell(item.get('reason', '—'))}；"
                f"运行目录 `{item.get('run_dir', '—')}`；{item.get('file_count', len(item.get('files', [])))} 个文件 / "
                f"{item.get('total_bytes', 0)} 字节；全部删除：`{item.get('all_deleted')}`；"
                "该次尝试失败后其原始文件先按 SHA-256 记录再删除，逐文件清单见 JSON `raw_cleanup.prior_failed_attempts`"
            )
    lines.append("")
    lines.append("## 计时")
    lines.append("")
    ts = summary.get("timings_s") or {}
    lines.append(
        f"- 取锁等待（不计入 case 盒）：{timings.get('session_enter_s', 0.0):.2f} s；求解阶段（计入 case 盒）：{timings.get('cases_phase_s', 0.0):.2f} s；"
        f"case 盒上限：{ts.get('case_time_budget_s')} s；总耗时：{timings.get('total_s', 0.0):.2f} s"
    )
    lines.append(
        f"- 已求解 case 的 solve 累计 {ts.get('solve_s_sum')} s，case 读数总耗时累计 {ts.get('case_total_s_sum')} s，"
        f"单 case 最大 total {ts.get('max_case_total_s')} s"
    )
    lines.append("")
    lines.append("## 局限与边界")
    lines.append("")
    for lim_txt in summary["limitations"]:
        lines.append(f"- {lim_txt}")
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run the bounded real-FEMM 2-D AC 4-layer foil copper-mesh convergence + air-mesh sensitivity study (V0.1.6)."
    )
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--md", default=str(DEFAULT_MD))
    parser.add_argument("--temp-root", default=str(DEFAULT_TEMP_ROOT))
    parser.add_argument("--copper-levels-mm", default="0.035,0.020,0.012")
    parser.add_argument("--air-mm", type=float, default=AIR_MESH_STANDARD_MM)
    parser.add_argument("--air-coarse-mm", type=float, default=AIR_MESH_COARSE_MM)
    parser.add_argument("--include-400khz", action="store_true", help="add optional (required=False) 400 kHz cases after the 100 kHz set")
    parser.add_argument("--case-time-budget-s", type=float, default=CASE_TIME_BUDGET_S)
    parser.add_argument("--no-write", action="store_true", help="run without writing JSON/MD artifacts (for testing)")
    parser.add_argument(
        "--prior-cleanup-manifest",
        action="append",
        default=[],
        help="compact cleanup manifest of an earlier failed attempt to embed in raw_cleanup.prior_failed_attempts",
    )
    args = parser.parse_args(argv)
    levels = tuple(float(x) for x in args.copper_levels_mm.split(",") if x.strip())
    cfg = MultilayerMeshConfig(
        mesh_copper_levels_mm=levels,
        mesh_air_mm=float(args.air_mm),
        mesh_air_coarse_mm=float(args.air_coarse_mm),
        include_400khz=bool(args.include_400khz),
        case_time_budget_s=None if args.case_time_budget_s is None or args.case_time_budget_s <= 0 else float(args.case_time_budget_s),
    )
    result = run_mesh_study(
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
