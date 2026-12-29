#!/usr/bin/env python
"""Bounded real-FEMM 2-D AC 4-layer foil: inter-layer insulation gap sweep (V0.1.7 probe).

What this script does
---------------------
Reuses the V0.1.5 4-layer foil geometry/circuit/solver/readout literally from
``scripts/run_femm_ac_multilayer.py`` (imported by path, never copied) and varies ONE
geometric parameter: the inter-layer insulation gap ``layer_gap_mm``.

Fixed for every case:
  * four identical copper foils 10 mm (x) x 0.5 mm (y), depth 1 m, rho = 1.724e-8 ohm*m
    (20 degC, Cduct = 1/rho/1e6 MS/m), mu_r = 1;
  * gaps between foils are vacuum/air (mu_r = 1, conductivity 0), stack centred on
    y = 0 inside the same 30 mm x 20 mm air box with A = 0 on the outer boundary;
  * four independent series circuits, +-0.5 A peak per layer, 100 kHz time-harmonic:
      block        [+, +, -, -]   (L1..L4 bottom-to-top)
      interleaved  [+, -, +, -]
  * copper block mesh 0.020 mm (V0.1.5 fine / V0.1.6 standard level), air mesh 0.25 mm
    (V0.1.5 / V0.1.6 standard air mesh).

Swept parameter:
  * required gaps d_gap in {0.1, 0.2, 0.5} mm for both layer orders (6 required cases;
    the 0.2 mm cases overlap V0.1.5/V0.1.6 and are used as the read-only reproduction
    anchor);
  * optional gap d_gap = 0.8 mm for both layer orders (2 optional cases, run after the
    required set if the case-phase time box allows).

Outputs / checks:
  * per case: nodes/elements, per-layer and total complex V/I, block loss, R_ac, F_R,
    per-layer KCL / block KCL / power-identity residuals, timings;
  * gap trend per topology (F_R vs d_gap, adjacent changes, anchor changes vs 0.2 mm,
    per-layer changes), block vs interleaved reduction per gap, and a same-basis
    comparison with the 1-D Dowell engine;
  * explicit statement of the Dowell 1-D geometry/assumptions: ``FoilLayer`` has only
    (layer_id, thickness_m, width_m, current_rms_a); ``foil_layer_sequence_loss``
    advances tangential H by I_layer/width with zero-thickness insulation between
    layers and no gap/fringing field, so 1-D Dowell F_R is mathematically independent
    of d_gap (0% change across gaps);
  * read-only reproduction check of the 0.2 mm overlap against BOTH the V0.1.5
    ``multilayer_scan_v015.json`` and the V0.1.6 ``multilayer_mesh_v016.json``
    artifacts (SHA-256 before/after unchanged, F_R/R_ac/P/per-layer diffs, node and
    element count equality);
  * compact JSON (< 250 KB) + Markdown in
    ``artifacts/data_factory/femm_ac_probe/multilayer_gap_sweep_v017.{json,md}``;
  * raw .fem/.ans files staged under
    ``D:\\Temp\\19863\\opencode\\femm_ac_multilayer_gap_tmp\\run_*``, hashed (SHA-256)
    with sizes, then deleted; the manifest records that the directory no longer exists.

Honesty boundaries
------------------
* Bounded L2 FEMM 2-D planar AC research probe only: NOT a production AC adapter, NOT
  surrogate training data, NOT 3-D, and NOT_RELEASED for hardware.
* No core, winding window, vias/leads/terminations/end effects, dielectric loss or
  thermal model; the A = 0 air box closes the return flux through air. Absolute F_R
  differs from infinite-width 1-D closed-window Dowell by construction. Only the
  fixed 0.020 mm copper mesh / 0.25 mm air mesh is exercised; mesh convergence was
  studied in V0.1.6 at d_gap = 0.2 mm only and is not repeated at every gap.
"""

from __future__ import annotations

import argparse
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
    """Load the V0.1.5 script by path so geometry/circuit/solver/readout code is reused literally."""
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
dowell_reference_v015 = _v015.dowell_reference
_num_tag = _v015._num_tag
_complex_pair = _v015._complex_pair
_collect_manifest_robust = _v015._collect_manifest_robust
_cleanup_run_dir = _v015._cleanup_run_dir

SCHEMA_VERSION = "1.0"
STUDY_ID = "femm_ac_multilayer_gap_sweep_v017"
KIND = "bounded_gap_sweep_femm_2d_planar_ac_magnetics_4layer_foil_proximity"
STATUS_VERIFIED = "VERIFIED_LIVE_AC"
STATUS_FAILED = "FAILED"
STATUS_UNVERIFIED = "UNVERIFIED"
ALLOWED_STATUSES = (STATUS_VERIFIED, STATUS_FAILED, STATUS_UNVERIFIED)

ARTIFACT_DIR = ROOT / "artifacts" / "data_factory" / "femm_ac_probe"
DEFAULT_OUT = ARTIFACT_DIR / "multilayer_gap_sweep_v017.json"
DEFAULT_MD = ARTIFACT_DIR / "multilayer_gap_sweep_v017.md"
V015_ARTIFACT = ARTIFACT_DIR / "multilayer_scan_v015.json"
V016_ARTIFACT = ARTIFACT_DIR / "multilayer_mesh_v016.json"
DEFAULT_TEMP_ROOT = Path(r"D:\Temp\19863\opencode\femm_ac_multilayer_gap_tmp")
MAX_JSON_BYTES = 250 * 1024

# ---------------------------------------------------------------------------
# Fixed V0.1.7 sweep definition (pre-registered constants in code/JSON)
# ---------------------------------------------------------------------------
REQUIRED_GAPS_MM: tuple[float, ...] = (0.1, 0.2, 0.5)
OPTIONAL_GAPS_MM: tuple[float, ...] = (0.8,)
OVERLAP_GAP_MM = 0.2
MESH_COPPER_MM = 0.02
MESH_AIR_MM = 0.25
PRIMARY_FREQUENCY_KHZ = 100.0
CASE_TIME_BUDGET_S = 200.0
OVERLAP_REPRO_TOL_REL = 1e-3  # 0.1% sanity tolerance vs V0.1.5 / V0.1.6 overlap
FLAT_REL_TOL = 1e-9           # sign threshold for "flat" vs increase/decrease

COMPLEX_VI_DEFINITION = (
    "Per layer k: complex_VI are the FEMM circuit readings V_k (voltage_femm) and I_k (current_femm), peak-phasor "
    "convention, Z_k = V_k/I_k. Total complex power S_total = sum_k 0.5*V_k*conj(I_k) = P_total + j*Q_total "
    "(total_complex_power_va). The equivalent total complex impedance referenced to one layer current magnitude "
    "I_peak = 0.5 A is Z_eq,total = 2*S_total/I_peak^2 = sum_k V_k*conj(I_k)/I_peak^2; its real part equals "
    "R_ac_total (within the power-identity residual) and its imaginary part is the total equivalent reactance. "
    "sum_complex_voltage_v and sum_complex_current_a_check are plain phasor sums over the four layers."
)

PLAN_ORDER_NOTE = (
    "0.2 mm anchor gap (block, interleaved) first, then the remaining required gaps in ascending order "
    "(0.1, 0.5 mm; block, interleaved per gap), then the optional 0.8 mm pair (block, interleaved) subject to "
    "the case-phase time box. Gap order in the plan is chosen so the V0.1.5/V0.1.6 overlap reproduction and all "
    "required gaps run before the optional gap."
)

SWEEP_DEFINITION = (
    "Only layer_gap_mm (inter-layer vacuum/air gap) varies: required {0.1, 0.2, 0.5} mm, optional 0.8 mm. "
    "Fixed: 4 copper foils 10 mm x 0.5 mm, depth 1 m, rho 1.724e-8 ohm*m, mu_r 1, 30 mm x 20 mm air box with "
    "A = 0 outer boundary, 100 kHz time-harmonic, +-0.5 A peak per layer in 4 independent series circuits, "
    "block [+, +, -, -] and interleaved [+, -, +, -], copper mesh 0.020 mm, air mesh 0.25 mm."
)

DOWELL_CLOSED_WINDOW_NOTE = (
    "Dowell 1-D closed-window reference (planarmag.solvers.dowell.engine): FoilLayer carries only "
    "(layer_id, thickness_m, width_m, current_rms_a); foil_layer_sequence_loss starts with H = 0 below the "
    "first layer and updates H += I_layer/width across each layer in list order, so adjacent foils are separated "
    "by zero-thickness insulation with continuous tangential H and no gap/fringing field; it requires "
    "sum(I_layer/width) = 0 (closed magnetic window) and raises ValueError otherwise. foil_layer_loss solves "
    "H'' = gamma^2 H across each foil thickness with prescribed bottom/top tangential H (infinite width, "
    "sinusoidal steady state, uniform material, field tangential to the foil). The engine docstring/model notes "
    "exclude ends, vias/terminations, gaps/fringing fields, 3-D current crowding and core loss. Therefore 1-D "
    "Dowell F_R has no d_gap dependence (0% change across gaps); any FEMM gap trend is a 2-D finite-gap / open-box "
    "effect outside this 1-D model."
)


def _finite_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _fmt_pct(value: float) -> str:
    return f"{value * 100:+.3f}%"


@dataclass(frozen=True)
class GapSweepConfig:
    """V0.1.7 config: V0.1.5 base config plus the gap list, fixed meshes and time box."""

    base: MultilayerScanConfig = field(default_factory=MultilayerScanConfig)
    required_gaps_mm: tuple[float, ...] = REQUIRED_GAPS_MM
    optional_gaps_mm: tuple[float, ...] = OPTIONAL_GAPS_MM
    mesh_air_mm: float = MESH_AIR_MM
    case_time_budget_s: float | None = CASE_TIME_BUDGET_S

    def __post_init__(self) -> None:
        if not isinstance(self.base, MultilayerScanConfig):
            raise TypeError(f"base must be a MultilayerScanConfig, got {type(self.base)!r}")

        def _clean_gaps(name: str, raw: Any, *, allow_empty: bool) -> tuple[float, ...]:
            if not isinstance(raw, (tuple, list)):
                raise ValueError(f"{name} must be a tuple/list of positive finite gaps in mm")
            vals: list[float] = []
            for v in raw:
                if not (_finite_number(v) and float(v) > 0.0):
                    raise ValueError(f"{name} values must be positive and finite, got {v!r}")
                vals.append(float(v))
            if not allow_empty and not vals:
                raise ValueError(f"{name} must not be empty")
            if len(set(vals)) != len(vals):
                raise ValueError(f"{name} must not contain duplicates")
            return tuple(sorted(vals))

        req = _clean_gaps("required_gaps_mm", self.required_gaps_mm, allow_empty=False)
        opt = _clean_gaps("optional_gaps_mm", self.optional_gaps_mm, allow_empty=True)
        if set(req) & set(opt):
            raise ValueError("required_gaps_mm and optional_gaps_mm must be disjoint")
        if OVERLAP_GAP_MM not in set(req):
            raise ValueError(
                f"required_gaps_mm must include the {OVERLAP_GAP_MM:g} mm overlap anchor gap, got {req!r}"
            )
        object.__setattr__(self, "required_gaps_mm", req)
        object.__setattr__(self, "optional_gaps_mm", opt)
        if not (_finite_number(self.mesh_air_mm) and float(self.mesh_air_mm) > 0.0):
            raise ValueError(f"mesh_air_mm must be positive and finite, got {self.mesh_air_mm!r}")
        object.__setattr__(self, "mesh_air_mm", float(self.mesh_air_mm))
        if self.case_time_budget_s is not None:
            if not (_finite_number(self.case_time_budget_s) and float(self.case_time_budget_s) > 0.0):
                raise ValueError("case_time_budget_s must be positive and finite or None")
            object.__setattr__(self, "case_time_budget_s", float(self.case_time_budget_s))
        if abs(float(self.base.layer_gap_mm) - OVERLAP_GAP_MM) > 1e-12:
            raise ValueError(
                f"base.layer_gap_mm must be the {OVERLAP_GAP_MM:g} mm anchor for metadata consistency, "
                f"got {self.base.layer_gap_mm!r}"
            )
        # every gap must be a geometrically valid V0.1.5 config (air-box clearance etc.)
        for gap in req + opt:
            cfg_for_gap(self.base, gap, self.mesh_air_mm)

    @property
    def all_gaps_mm(self) -> tuple[float, ...]:
        return tuple(sorted(set(self.required_gaps_mm) | set(self.optional_gaps_mm)))

    @property
    def primary_frequency_khz(self) -> float:
        return float(self.base.primary_frequency_khz)

    @property
    def mesh_copper_mm(self) -> float:
        return float(self.base.mesh_copper_mm)

    def to_metadata(self) -> dict[str, Any]:
        variants = []
        for gap in self.all_gaps_mm:
            cfg = cfg_for_gap(self.base, gap, self.mesh_air_mm)
            variants.append(
                {
                    "gap_mm": float(gap),
                    "required": bool(gap in self.required_gaps_mm),
                    "stack_height_mm": float(cfg.stack_height_mm),
                    "layer_pitch_mm": float(cfg.layer_pitch_mm),
                    "layer_centers_y_mm_bottom_to_top": layer_centers_mm(cfg),
                    "vertical_clearance_to_box_each_side_mm": float(cfg.box_half_y_mm - 0.5 * cfg.stack_height_mm),
                }
            )
        return {
            "base_v015_settings": self.base.to_metadata(),
            "sweep_definition": SWEEP_DEFINITION,
            "required_gaps_mm": [float(v) for v in self.required_gaps_mm],
            "optional_gaps_mm": [float(v) for v in self.optional_gaps_mm],
            "all_gaps_mm": [float(v) for v in self.all_gaps_mm],
            "overlap_anchor_gap_mm": float(OVERLAP_GAP_MM),
            "mesh_copper_mm_fixed": self.mesh_copper_mm,
            "mesh_air_mm_fixed": float(self.mesh_air_mm),
            "frequency_khz_fixed": self.primary_frequency_khz,
            "copper_mesh_note": (
                "copper block maximum element size 0.020 mm handed to FEMM automesh (same as V0.1.5 fine / "
                "V0.1.6 standard copper level); air block mesh 0.25 mm (same as V0.1.5 / V0.1.6 standard)"
            ),
            "case_time_budget_s": None if self.case_time_budget_s is None else float(self.case_time_budget_s),
            "plan_order": PLAN_ORDER_NOTE,
            "gap_variants": variants,
        }


# ---------------------------------------------------------------------------
# Pure helpers: geometry/plan, case records, trend, Dowell, overlap, summary
# ---------------------------------------------------------------------------


def cfg_for_gap(base: MultilayerScanConfig, gap_mm: float, mesh_air_mm: float | None = None) -> MultilayerScanConfig:
    """V0.1.5 config with only layer_gap_mm (and optionally mesh_air_mm) changed."""
    if not (_finite_number(gap_mm) and float(gap_mm) > 0.0):
        raise ValueError(f"gap_mm must be positive and finite, got {gap_mm!r}")
    kwargs: dict[str, Any] = {"layer_gap_mm": float(gap_mm)}
    if mesh_air_mm is not None:
        kwargs["mesh_air_mm"] = float(mesh_air_mm)
    return replace(base, **kwargs)


def cfg_for_entry(config: GapSweepConfig, entry: Mapping[str, Any]) -> MultilayerScanConfig:
    """Per-case V0.1.5 config: base with the entry's gap and the study's fixed air mesh."""
    air = float(entry.get("mesh_air_mm", config.mesh_air_mm))
    return cfg_for_gap(config.base, float(entry["gap_mm"]), air)


def case_id_for(
    topology: str,
    gap_mm: float,
    thickness_mm: float,
    frequency_khz: float,
    mesh_copper_mm: float,
) -> str:
    if topology not in SIGN_PATTERNS:
        raise ValueError(f"unknown topology {topology!r}")
    if not (_finite_number(gap_mm) and float(gap_mm) > 0.0):
        raise ValueError(f"gap_mm must be positive and finite, got {gap_mm!r}")
    cid = (
        f"{topology}_g{_num_tag(gap_mm)}mm_t{_num_tag(thickness_mm)}mm"
        f"_f{_num_tag(frequency_khz)}khz_cu{_num_tag(mesh_copper_mm)}"
    )
    if _v015._safe_tag(cid) != cid:
        raise ValueError(f"case id {cid!r} is not ASCII alphanumeric/._-")
    return cid


def plan_gap_cases(config: GapSweepConfig) -> list[dict[str, Any]]:
    """Plan order: 0.2 mm anchor, remaining required gaps ascending, then optional gaps ascending."""
    base = config.base
    t_mm = float(base.thickness_mm)
    f_khz = float(config.primary_frequency_khz)
    cu_mm = float(config.mesh_copper_mm)
    req = [float(v) for v in config.required_gaps_mm]
    opt = [float(v) for v in config.optional_gaps_mm]
    ordered: list[tuple[float, bool]] = []
    anchor = next(g for g in req if abs(g - OVERLAP_GAP_MM) < 1e-12)
    ordered.append((anchor, True))
    for g in req:
        if abs(g - anchor) > 1e-12:
            ordered.append((g, True))
    for g in opt:
        ordered.append((g, False))
    plan: list[dict[str, Any]] = []
    for gap, is_required in ordered:
        for topo in TOPOLOGIES:
            plan.append(
                {
                    "case_id": case_id_for(topo, gap, t_mm, f_khz, cu_mm),
                    "topology": topo,
                    "role": "required_gap" if is_required else "optional_gap",
                    "required": bool(is_required),
                    "gap_mm": float(gap),
                    "thickness_mm": t_mm,
                    "frequency_khz": f_khz,
                    "frequency_hz": f_khz * 1e3,
                    "mesh_tag": f"g{_num_tag(gap)}_cu{_num_tag(cu_mm)}_a{_num_tag(config.mesh_air_mm)}",
                    "mesh_copper_mm": cu_mm,
                    "mesh_air_mm": float(config.mesh_air_mm),
                    "is_overlap_anchor": bool(abs(gap - OVERLAP_GAP_MM) < 1e-12),
                }
            )
    ids = [p["case_id"] for p in plan]
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate case ids in V0.1.7 gap-sweep plan")
    return plan


def _pair_to_complex(pair: Mapping[str, Any]) -> complex:
    return complex(float(pair["re"]), float(pair["im"]))


def enrich_case_totals(case: dict[str, Any], *, i_peak_a: float = 0.5) -> dict[str, Any]:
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


def build_v017_case_record(
    entry: Mapping[str, Any],
    rec: Mapping[str, Any],
    config: GapSweepConfig,
) -> dict[str, Any]:
    """Build a solved V0.1.7 gap-sweep case record from a raw FEMM readout (reuses V0.1.5 builder)."""
    topology = str(entry["topology"])
    gap_mm = float(entry["gap_mm"])
    cfg_case = cfg_for_entry(config, entry)
    dowell = dowell_reference_v015(cfg_case, topology, float(entry["frequency_hz"]))
    case = build_case_record_v015(entry, rec, cfg_case, dowell=dowell)
    case["layer_gap_mm"] = gap_mm
    case["stack_height_mm"] = float(cfg_case.stack_height_mm)
    case["layer_pitch_mm"] = float(cfg_case.layer_pitch_mm)
    case["is_overlap_anchor"] = bool(entry.get("is_overlap_anchor", abs(gap_mm - OVERLAP_GAP_MM) < 1e-12))
    case["mesh_air_mm"] = float(entry.get("mesh_air_mm", config.mesh_air_mm))
    enrich_case_totals(case, i_peak_a=float(config.base.current_per_layer_peak_a))
    return case


def failed_v017_case_record(entry: Mapping[str, Any], stage: str, message: str) -> dict[str, Any]:
    rec = failed_case_record_v015(entry, stage, message)
    rec["layer_gap_mm"] = float(entry["gap_mm"])
    rec["stack_height_mm"] = None
    rec["is_overlap_anchor"] = bool(entry.get("is_overlap_anchor", abs(float(entry["gap_mm"]) - OVERLAP_GAP_MM) < 1e-12))
    rec["mesh_air_mm"] = float(entry.get("mesh_air_mm", MESH_AIR_MM))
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
        "f_r_total",
        "r_ac_total_series_equiv_ohm",
        "r_dc_total_series_equiv_ohm",
        "p_total_block_loss_w",
        "p_dc_w",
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


def dowell_reference(base: MultilayerScanConfig, topology: str, frequency_hz: float) -> dict[str, Any]:
    """V0.1.5 1-D Dowell reference (same thickness/width/frequency/signs/rho; no gap parameter)."""
    return dowell_reference_v015(base, topology, frequency_hz)


def evaluate_dowell_closed_window(
    config: GapSweepConfig,
    cases: Sequence[Mapping[str, Any]],
    *,
    frequency_hz: float | None = None,
) -> dict[str, Any]:
    """Quantify the 1-D Dowell reference and verify it carries no d_gap dependence (pure)."""
    f_hz = float(frequency_hz if frequency_hz is not None else config.primary_frequency_khz * 1e3)
    gaps = list(config.all_gaps_mm)
    by_topo: dict[str, dict[str, Any]] = {}
    per_gap_values: dict[str, dict[str, float]] = {}
    max_diff: dict[str, float] = {}
    for topo in TOPOLOGIES:
        ref_base = dowell_reference(config.base, topo, f_hz)
        gap_values: dict[str, float] = {}
        max_dev = 0.0
        for gap in gaps:
            cfg_gap = cfg_for_gap(config.base, gap, config.mesh_air_mm)
            ref_gap = dowell_reference(cfg_gap, topo, f_hz)
            val = float(ref_gap["f_r_total"])
            gap_values[f"{gap:g}"] = val
            max_dev = max(max_dev, abs(val - float(ref_base["f_r_total"])))
            for a, b in zip(ref_gap["layers"], ref_base["layers"]):
                max_dev = max(max_dev, abs(float(a["f_r"]) - float(b["f_r"])))
        per_gap_values[topo] = gap_values
        max_diff[topo] = float(max_dev)
        by_topo[topo] = {
            "dowell_f_r_total": float(ref_base["f_r_total"]),
            "dowell_r_ac_total_series_equiv_ohm": float(ref_base["r_ac_total_series_equiv_ohm"]),
            "dowell_p_total_w": float(ref_base["total_p_ac_w"]),
            "dowell_per_layer_f_r": [float(row["f_r"]) for row in ref_base["layers"]],
            "dowell_per_layer_h_bottom_a_per_m": [float(row["h_bottom_a_per_m"]) for row in ref_base["layers"]],
            "dowell_per_layer_h_top_a_per_m": [float(row["h_top_a_per_m"]) for row in ref_base["layers"]],
            "dowell_gap_values_f_r_total": gap_values,
            "max_abs_diff_across_configured_gaps": float(max_dev),
            "gap_independent": bool(max_dev <= 1e-12),
        }

    # FEMM vs Dowell per valid recorded case
    femm_vs_dowell: dict[str, list[dict[str, Any]]] = {topo: [] for topo in TOPOLOGIES}
    for c in cases:
        if not _valid_case_record(c):
            continue
        topo = str(c["topology"])
        if topo not in femm_vs_dowell:
            continue
        dow_fr = float(by_topo[topo]["dowell_f_r_total"])
        fr = float(c["totals"]["f_r_total"])
        rel = (fr - dow_fr) / dow_fr
        femm_vs_dowell[topo].append(
            {
                "gap_mm": float(c.get("layer_gap_mm", float("nan"))),
                "case_id": str(c["case_id"]),
                "femm_f_r_total": fr,
                "dowell_f_r_total": dow_fr,
                "rel_diff_femm_vs_dowell": float(rel),
                "femm_below_dowell": bool(rel < 0.0),
            }
        )
    for topo in TOPOLOGIES:
        femm_vs_dowell[topo].sort(key=lambda r: r["gap_mm"])
    below_all = bool(
        all(femm_vs_dowell[t] for t in TOPOLOGIES)
        and all(r["femm_below_dowell"] for t in TOPOLOGIES for r in femm_vs_dowell[t])
    )
    gap_independent_all = bool(all(by_topo[t]["gap_independent"] for t in TOPOLOGIES))
    return {
        "method": "planarmag.solvers.dowell.engine.FoilLayer / foil_layer_sequence_loss (1-D layer-resolved Dowell foil diffusion)",
        "frequency_hz": f_hz,
        "dowell_callable_fields": {
            "FoilLayer": ["layer_id", "thickness_m", "width_m", "current_rms_a"],
            "has_gap_or_pitch_parameter": False,
        },
        "geometry_and_assumptions": DOWELL_CLOSED_WINDOW_NOTE,
        "gap_independent": gap_independent_all,
        "max_abs_diff_across_configured_gaps": max_diff,
        "by_topology": by_topo,
        "femm_vs_dowell_by_topology": femm_vs_dowell,
        "femm_below_dowell_all_recorded": below_all,
        "note": (
            "Dowell 1-D predicts identical F_R for every d_gap because its geometry has no gap thickness or "
            "fringing/gap-field term (zero-thickness insulation, closed-window tangential H). It is therefore a "
            "zero-gap-sensitivity 1-D reference; FEMM 2-D open-box values are reported separately."
        ),
    }


def _gap_trend_for_topology(rows: Sequence[Mapping[str, Any]], *, anchor_gap_mm: float = OVERLAP_GAP_MM) -> dict[str, Any]:
    """Pure gap-trend analysis for one topology from ascending-gap row dicts."""
    ordered = sorted((dict(r) for r in rows), key=lambda r: float(r["gap_mm"]))
    gaps = [float(r["gap_mm"]) for r in ordered]
    anchor = next((r for r in ordered if abs(float(r["gap_mm"]) - anchor_gap_mm) < 1e-9), None)
    anchor_fr = None if anchor is None else float(anchor["f_r_total"])
    rel_to_anchor = []
    for r in ordered:
        fr = float(r["f_r_total"])
        rel_to_anchor.append(
            {
                "gap_mm": float(r["gap_mm"]),
                "f_r_total": fr,
                "signed_rel_change_vs_anchor": None if anchor_fr is None else float((fr - anchor_fr) / anchor_fr),
                "abs_rel_change_vs_anchor": None if anchor_fr is None else float(abs(fr - anchor_fr) / anchor_fr),
            }
        )
    steps = []
    for a, b in zip(ordered, ordered[1:]):
        fa, fb = float(a["f_r_total"]), float(b["f_r_total"])
        la = [float(v) for v in a["per_layer_f_r"]]
        lb = [float(v) for v in b["per_layer_f_r"]]
        steps.append(
            {
                "from_gap_mm": float(a["gap_mm"]),
                "to_gap_mm": float(b["gap_mm"]),
                "f_r_from": fa,
                "f_r_to": fb,
                "signed_rel_change_f_r": float((fb - fa) / fa),
                "abs_rel_change_f_r": float(abs(fb - fa) / fa),
                "per_layer_signed_rel_change_f_r": [float((y - x) / x) for x, y in zip(la, lb)],
            }
        )
    out: dict[str, Any] = {
        "gaps_mm": gaps,
        "anchor_gap_mm": None if anchor is None else float(anchor["gap_mm"]),
        "anchor_f_r_total": anchor_fr,
        "relative_to_anchor": rel_to_anchor,
        "adjacent_steps": steps,
        "available": bool(len(ordered) >= 2),
        "min_gap_mm": gaps[0] if gaps else None,
        "max_gap_mm": gaps[-1] if gaps else None,
        "f_r_total_min_gap": None,
        "f_r_total_max_gap": None,
        "signed_rel_change_max_vs_min": None,
        "abs_rel_change_max_vs_min": None,
        "direction": None,
        "monotonic_nonincreasing": None,
        "monotonic_nondecreasing": None,
        "per_layer_f_r_min_gap": None,
        "per_layer_f_r_max_gap": None,
        "per_layer_signed_rel_change_max_vs_min": None,
        "max_abs_per_layer_rel_change": None,
        "max_abs_per_layer_rel_layer_index": None,
        "max_abs_per_layer_rel_change_circuit": None,
    }
    if len(ordered) >= 2:
        first, last = ordered[0], ordered[-1]
        f_first, f_last = float(first["f_r_total"]), float(last["f_r_total"])
        l_first = [float(v) for v in first["per_layer_f_r"]]
        l_last = [float(v) for v in last["per_layer_f_r"]]
        per_layer_rel = [float((y - x) / x) for x, y in zip(l_first, l_last)]
        per_layer_abs = [abs(v) for v in per_layer_rel]
        worst = int(per_layer_abs.index(max(per_layer_abs)))
        signed = (f_last - f_first) / f_first
        if signed < -FLAT_REL_TOL:
            direction = "decreases_with_larger_gap"
        elif signed > FLAT_REL_TOL:
            direction = "increases_with_larger_gap"
        else:
            direction = "flat_within_tolerance"
        step_signed = [float(s["signed_rel_change_f_r"]) for s in steps]
        out.update(
            {
                "f_r_total_min_gap": f_first,
                "f_r_total_max_gap": f_last,
                "signed_rel_change_max_vs_min": float(signed),
                "abs_rel_change_max_vs_min": float(abs(signed)),
                "direction": direction,
                "monotonic_nonincreasing": bool(all(v <= FLAT_REL_TOL for v in step_signed)),
                "monotonic_nondecreasing": bool(all(v >= -FLAT_REL_TOL for v in step_signed)),
                "per_layer_f_r_min_gap": l_first,
                "per_layer_f_r_max_gap": l_last,
                "per_layer_signed_rel_change_max_vs_min": per_layer_rel,
                "max_abs_per_layer_rel_change": float(per_layer_abs[worst]),
                "max_abs_per_layer_rel_layer_index": int(last.get("layer_indices", list(range(1, 5)))[worst]),
                "max_abs_per_layer_rel_change_circuit": str(CIRCUIT_NAMES[worst]),
            }
        )
    return out


def _topology_comparison(by_topology: Mapping[str, Mapping[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Block vs interleaved per gap from per-topology row lists (pure)."""
    rows_b = {float(r["gap_mm"]): r for r in by_topology.get("block", {}).get("rows", [])}
    rows_i = {float(r["gap_mm"]): r for r in by_topology.get("interleaved", {}).get("rows", [])}
    common = sorted(set(rows_b) & set(rows_i))
    out_rows: list[dict[str, Any]] = []
    for gap in common:
        fb = float(rows_b[gap]["f_r_total"])
        fi = float(rows_i[gap]["f_r_total"])
        ratio = fi / fb
        dow_b = float(rows_b[gap]["dowell_f_r_total"])
        dow_i = float(rows_i[gap]["dowell_f_r_total"])
        dow_ratio = dow_i / dow_b
        out_rows.append(
            {
                "gap_mm": float(gap),
                "f_r_total_block": fb,
                "f_r_total_interleaved": fi,
                "ratio_interleaved_over_block": float(ratio),
                "interleaved_reduction_pct": float((1.0 - ratio) * 100.0),
                "interleaved_lower_loss": bool(ratio < 1.0),
                "dowell_f_r_total_block": dow_b,
                "dowell_f_r_total_interleaved": dow_i,
                "dowell_ratio_interleaved_over_block": float(dow_ratio),
                "dowell_reduction_pct": float((1.0 - dow_ratio) * 100.0),
            }
        )
    summary: dict[str, Any] = {
        "available": bool(out_rows),
        "gaps_mm": common,
        "femm_interleaved_lower_all_gaps": bool(out_rows and all(r["interleaved_lower_loss"] for r in out_rows)),
        "min_gap_mm": common[0] if common else None,
        "max_gap_mm": common[-1] if common else None,
        "femm_reduction_pct_min_gap": None,
        "femm_reduction_pct_max_gap": None,
        "femm_reduction_change_pct_points_max_vs_min": None,
        "femm_reduction_direction": None,
        "dowell_reduction_pct": None if not out_rows else float(out_rows[0]["dowell_reduction_pct"]),
        "femm_reduction_smaller_than_dowell_all_gaps": None,
    }
    if out_rows:
        r_min, r_max = out_rows[0]["interleaved_reduction_pct"], out_rows[-1]["interleaved_reduction_pct"]
        delta = float(r_max - r_min)
        if delta < -1e-9:
            direction = "reduction_decreases_with_larger_gap"
        elif delta > 1e-9:
            direction = "reduction_increases_with_larger_gap"
        else:
            direction = "flat_within_tolerance"
        summary.update(
            {
                "femm_reduction_pct_min_gap": float(r_min),
                "femm_reduction_pct_max_gap": float(r_max),
                "femm_reduction_change_pct_points_max_vs_min": delta,
                "femm_reduction_direction": direction,
                "femm_reduction_smaller_than_dowell_all_gaps": bool(
                    all(r["interleaved_reduction_pct"] < r["dowell_reduction_pct"] for r in out_rows)
                ),
            }
        )
    return out_rows, summary


def _max_check_value(solved: Sequence[Mapping[str, Any]], key: str) -> float | None:
    vals = []
    for c in solved:
        checks = c.get("checks") or {}
        v = checks.get(key)
        if _finite_number(v):
            vals.append(float(v))
    return max(vals) if vals else None


def summarize_gap_sweep(
    cases: Sequence[Mapping[str, Any]],
    plan: Sequence[Mapping[str, Any]],
    config: GapSweepConfig,
    *,
    raw_cleanup: Mapping[str, Any] | None = None,
    limitations: Sequence[str] | None = None,
    overlap_reproducibility: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Aggregate V0.1.7 gap-sweep results: per-gap rows, trends, Dowell, checks (pure)."""
    case_list = [c for c in cases if isinstance(c, Mapping)]
    plan_list = [p for p in plan if isinstance(p, Mapping)]
    solved = [c for c in case_list if c.get("solved") is True]
    valid = [c for c in case_list if _valid_case_record(c)]
    passed = [c for c in solved if (c.get("checks") or {}).get("passed") is True]

    by_topology: dict[str, dict[str, Any]] = {}
    for topo in TOPOLOGIES:
        rows: list[dict[str, Any]] = []
        topo_valid = [c for c in valid if str(c["topology"]) == topo and _finite_number(c.get("layer_gap_mm"))]
        topo_valid.sort(key=lambda c: float(c["layer_gap_mm"]))
        for c in topo_valid:
            t = c["totals"]
            zeq = t.get("z_equivalent_total_ohm") or {}
            rows.append(
                {
                    "gap_mm": float(c["layer_gap_mm"]),
                    "case_id": str(c["case_id"]),
                    "nodes": int(c["mesh"]["nodes"]),
                    "elements": int(c["mesh"]["elements"]),
                    "stack_height_mm": float(c.get("stack_height_mm", 0.0)),
                    "layer_centers_mm": [float(v) for v in c["layer_centers_mm"]],
                    "f_r_total": float(t["f_r_total"]),
                    "r_ac_total_ohm": float(t["r_ac_total_series_equiv_ohm"]),
                    "p_total_w": float(t["p_total_block_loss_w"]),
                    "p_dc_w": float(t["p_dc_w"]),
                    "per_layer_f_r": [float(l["f_r_from_loss"]) for l in c["layers"]],
                    "per_layer_block_loss_w": [float(l["block_resistive_loss_w"]) for l in c["layers"]],
                    "per_layer_terminal_real_power_w": [float(l["terminal_real_power_w"]) for l in c["layers"]],
                    "per_layer_z_terminal_ohm": [
                        {"re": float(l["z_terminal_ohm"]["re"]), "im": float(l["z_terminal_ohm"]["im"])}
                        for l in c["layers"]
                    ],
                    "z_equivalent_total_ohm": {
                        "re": float(zeq.get("re", float("nan"))),
                        "im": float(zeq.get("im", float("nan"))),
                    },
                    "dowell_f_r_total": None
                    if c.get("dowell_1d") is None
                    else float(c["dowell_1d"]["f_r_total"]),
                    "femm_below_dowell": None
                    if c.get("dowell_1d") is None
                    else bool(float(t["f_r_total"]) < float(c["dowell_1d"]["f_r_total"])),
                    "checks_passed": bool((c.get("checks") or {}).get("passed")),
                }
            )
        trend = _gap_trend_for_topology(rows)
        by_topology[topo] = {"rows": rows, "gap_trend": trend}

    topo_rows, topo_summary = _topology_comparison(by_topology)

    # required/optional bookkeeping from plan + recorded valid cases
    valid_ids = {str(c["case_id"]) for c in valid}
    required_plan = [p for p in plan_list if p.get("required")]
    optional_plan = [p for p in plan_list if not p.get("required")]
    required_missing = [str(p["case_id"]) for p in required_plan if str(p["case_id"]) not in valid_ids]
    optional_solved = [
        str(p["case_id"]) for p in optional_plan if str(p["case_id"]) in {str(c["case_id"]) for c in solved}
    ]
    optional_missing = [str(p["case_id"]) for p in optional_plan if str(p["case_id"]) not in {str(c["case_id"]) for c in solved}]
    required_gaps_solved = sorted(
        {
            float(p["gap_mm"])
            for p in required_plan
            if str(p["case_id"]) in valid_ids
        }
    )
    required_gaps_complete = bool(
        required_plan
        and not required_missing
        and len(required_gaps_solved) == len(config.required_gaps_mm)
    )

    dowell_block = evaluate_dowell_closed_window(config, case_list)

    z_diffs = []
    for c in valid:
        t = c.get("totals") or {}
        zeq = t.get("z_equivalent_total_ohm") or {}
        r_ac = t.get("r_ac_total_series_equiv_ohm")
        if isinstance(zeq, Mapping) and _finite_number(zeq.get("re")) and _finite_number(r_ac) and float(r_ac) > 0:
            z_diffs.append(abs(float(zeq["re"]) - float(r_ac)) / float(r_ac))

    checks = {
        "max_current_residual_rel": _max_check_value(solved, "current_residual_rel"),
        "max_net_ampturn_residual_rel": _max_check_value(solved, "net_ampturn_residual_rel"),
        "max_block_current_residual_rel": _max_check_value(solved, "block_current_residual_rel"),
        "max_net_block_current_residual_rel": _max_check_value(solved, "net_block_current_residual_rel"),
        "max_power_identity_total_rel": _max_check_value(solved, "power_identity_total_rel"),
        "max_per_layer_terminal_vs_loss_rel_diagnostic": _max_check_value(solved, "max_per_layer_terminal_vs_loss_rel"),
        "max_abs_rel_diff_re_z_equivalent_vs_r_ac_total_diagnostic": float(max(z_diffs)) if z_diffs else None,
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
    }
    nodes = [int(c["mesh"]["nodes"]) for c in solved if isinstance(c.get("mesh"), Mapping)]
    elems = [int(c["mesh"]["elements"]) for c in solved if isinstance(c.get("mesh"), Mapping)]
    per_case_timings = {}
    for c in solved:
        ts = c.get("timings_s")
        if isinstance(ts, Mapping):
            per_case_timings[str(c["case_id"])] = {
                "gap_mm": float(c.get("layer_gap_mm", float("nan"))),
                "setup": float(ts.get("setup", float("nan"))),
                "solve": float(ts.get("solve", float("nan"))),
                "total": float(ts.get("total", float("nan"))),
            }
    solve_times = [v["solve"] for v in per_case_timings.values() if math.isfinite(v["solve"])]
    total_times = [v["total"] for v in per_case_timings.values() if math.isfinite(v["total"])]

    observed = {
        "gap_direction_by_topology": {
            topo: {
                "min_gap_mm": by_topology[topo]["gap_trend"]["min_gap_mm"],
                "max_gap_mm": by_topology[topo]["gap_trend"]["max_gap_mm"],
                "f_r_total_min_gap": by_topology[topo]["gap_trend"]["f_r_total_min_gap"],
                "f_r_total_max_gap": by_topology[topo]["gap_trend"]["f_r_total_max_gap"],
                "signed_rel_change_max_vs_min": by_topology[topo]["gap_trend"]["signed_rel_change_max_vs_min"],
                "direction": by_topology[topo]["gap_trend"]["direction"],
                "monotonic_nonincreasing": by_topology[topo]["gap_trend"]["monotonic_nonincreasing"],
                "monotonic_nondecreasing": by_topology[topo]["gap_trend"]["monotonic_nondecreasing"],
            }
            for topo in TOPOLOGIES
        },
        "gap_direction_agrees_between_topologies": bool(
            by_topology["block"]["gap_trend"]["direction"] is not None
            and by_topology["block"]["gap_trend"]["direction"] == by_topology["interleaved"]["gap_trend"]["direction"]
        ),
        "dowell_gap_independent": bool(dowell_block["gap_independent"]),
        "femm_interleaved_lower_all_gaps": bool(topo_summary.get("femm_interleaved_lower_all_gaps")),
        "interleaved_reduction_pct_by_gap": {
            f"{r['gap_mm']:g}": float(r["interleaved_reduction_pct"]) for r in topo_rows
        },
        "femm_below_dowell_all_recorded": bool(dowell_block["femm_below_dowell_all_recorded"]),
        "required_gaps_complete": bool(required_gaps_complete),
        "optional_cases_solved": optional_solved,
        "optional_cases_not_solved": optional_missing,
        "required_gap_trends": {
            topo: {
                f"{g:g}": next(
                    (
                        float(r["f_r_total"])
                        for r in by_topology[topo]["rows"]
                        if abs(float(r["gap_mm"]) - g) < 1e-12
                    ),
                    None,
                )
                for g in config.required_gaps_mm
            }
            for topo in TOPOLOGIES
        },
    }
    interpretation = {
        "observed": observed,
        "hypothesis_not_independently_verified": (
            "Dowell 1-D assumes zero-thickness insulation between foils and a closed magnetic window "
            "(H returns to zero across the stack), so its F_R has no geometric gap dependence. In the core-less "
            "FEMM 2-D box the inter-layer gaps are real vacuum regions of finite height and the 30 mm x 20 mm "
            "A = 0 outer boundary is fixed: changing d_gap moves the four foils relative to the box and changes "
            "how return flux spreads between the foils and around the foil edges. A larger gap is expected to "
            "alter inter-layer magnetic coupling and finite-width edge crowding, but the sign and size are read "
            "from the measured numbers above, not assumed; confirming the mechanism would need B/H field "
            "sampling inside the gaps or a core-included model, which this probe does not do."
        ),
        "boundary": (
            "The comparable conclusions are the measured FEMM gap trends at the fixed 0.020 mm copper / 0.25 mm "
            "air mesh and 100 kHz, the block-vs-interleaved ordering, and the fact that 1-D Dowell cannot express "
            "any gap dependence. Absolute FEMM-vs-Dowell offsets reflect different boundary conditions and "
            "geometry assumptions (2-D open core-less box vs infinite-width 1-D closed-window zero-gap model) "
            "and are not a validation of either model against experiment. Mesh convergence was established in "
            "V0.1.6 only at d_gap = 0.2 mm; it is not re-proven at other gaps."
        ),
    }

    return {
        "cases_recorded": len(case_list),
        "cases_solved": len(solved),
        "cases_passed_checks": len(passed),
        "required_gaps_mm": [float(v) for v in config.required_gaps_mm],
        "optional_gaps_mm": [float(v) for v in config.optional_gaps_mm],
        "gaps_recorded_mm": sorted({float(c["layer_gap_mm"]) for c in valid if _finite_number(c.get("layer_gap_mm"))}),
        "required_gaps_solved_mm": required_gaps_solved,
        "required_gaps_complete": bool(required_gaps_complete),
        "required_cases_missing": required_missing,
        "optional_cases_solved": optional_solved,
        "optional_cases_not_solved": optional_missing,
        "by_topology": by_topology,
        "topology_comparison_by_gap": topo_rows,
        "topology_gap_trend": topo_summary,
        "dowell_closed_window": dowell_block,
        "interpretation": interpretation,
        "checks": checks,
        "mesh": {
            "cases": len(solved),
            "nodes_min": min(nodes) if nodes else None,
            "nodes_max": max(nodes) if nodes else None,
            "elements_min": min(elems) if elems else None,
            "elements_max": max(elems) if elems else None,
            "copper_mesh_mm_fixed": float(config.mesh_copper_mm),
            "air_mesh_mm_fixed": float(config.mesh_air_mm),
        },
        "timings_s": {
            "cases_solved": len(solved),
            "solve_s_sum": float(sum(solve_times)) if solve_times else None,
            "case_total_s_sum": float(sum(total_times)) if total_times else None,
            "max_case_total_s": float(max(total_times)) if total_times else None,
            "case_time_budget_s": None if config.case_time_budget_s is None else float(config.case_time_budget_s),
            "per_case": per_case_timings,
        },
        "overlap_reproducibility": None
        if overlap_reproducibility is None
        else dict(overlap_reproducibility),
        "raw_cleanup": dict(raw_cleanup) if raw_cleanup is not None else None,
        "limitations": list(limitations) if limitations is not None else [],
    }


# ---------------------------------------------------------------------------
# Read-only 0.2 mm overlap reproduction vs V0.1.5 and V0.1.6 artifacts
# ---------------------------------------------------------------------------


def artifact_layer_gap_mm(data: Mapping[str, Any] | None) -> float | None:
    """Read the layer gap from a V0.1.5 or V0.1.6 artifact (read-only helper)."""
    if not isinstance(data, Mapping):
        return None
    try:
        meta = data.get("metadata") or {}
        model = meta.get("model") or {}
        settings = model.get("settings") or {}
        if isinstance(settings.get("base_v015_settings"), Mapping):
            return float(settings["base_v015_settings"]["layer_gap_mm"])
        if "layer_gap_mm" in settings:
            return float(settings["layer_gap_mm"])
    except Exception:
        return None
    return None


def _single_overlap_reproducibility(
    label: str,
    reference_path: str,
    ref_data: Mapping[str, Any] | None,
    sha_before: str | None,
    sha_after: str | None,
    cases_017: Sequence[Mapping[str, Any]],
    *,
    tolerance_rel: float,
) -> dict[str, Any]:
    ref_gap = artifact_layer_gap_mm(ref_data)
    base = {
        "reference": label,
        "path": reference_path,
        "read_only": True,
        "available": False,
        "reference_gap_mm": ref_gap,
        "gap_matches_0p2": None if ref_gap is None else bool(abs(ref_gap - OVERLAP_GAP_MM) < 1e-12),
        "sha256_before": sha_before,
        "sha256_after": sha_after,
        "unchanged": bool(sha_before is not None and sha_after is not None and sha_before == sha_after),
        "tolerance_rel": float(tolerance_rel),
        "overlap_pairs": [],
        "overlap_count": 0,
        "max_abs_rel_diff": None,
        "all_nodes_elements_equal": None,
        "all_overlap_matched": False,
        "within_tolerance": False,
    }
    if not isinstance(ref_data, Mapping):
        base["reason"] = f"{label} artifact not found or not readable"
        return base
    ref_cases = [
        c
        for c in ref_data.get("cases", [])
        if isinstance(c, Mapping) and c.get("solved") is True and _valid_case_record(c)
    ]
    anchor_cases = [
        c
        for c in cases_017
        if _valid_case_record(c)
        and _finite_number(c.get("layer_gap_mm"))
        and abs(float(c["layer_gap_mm"]) - OVERLAP_GAP_MM) < 1e-12
    ]
    pairs: list[dict[str, Any]] = []
    all_diffs: list[float] = []
    for c in anchor_cases:
        match = None
        for v in ref_cases:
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
        rel_p = (
            float(c["totals"]["p_total_block_loss_w"]) - float(match["totals"]["p_total_block_loss_w"])
        ) / float(match["totals"]["p_total_block_loss_w"])
        per_layer = []
        for lc, lv in zip(c["layers"], match["layers"]):
            rv = float(lv["r_ac_from_loss_ohm"])
            per_layer.append((float(lc["r_ac_from_loss_ohm"]) - rv) / rv)
        nodes_equal = int(c["mesh"]["nodes"]) == int(match["mesh"]["nodes"])
        elems_equal = int(c["mesh"]["elements"]) == int(match["mesh"]["elements"])
        pair = {
            "v017_case_id": str(c["case_id"]),
            "reference_case_id": str(match["case_id"]),
            "topology": str(c["topology"]),
            "frequency_khz": float(c["frequency_khz"]),
            "mesh_copper_mm": float(c["mesh_copper_mm"]),
            "mesh_air_mm": float(c["mesh_air_mm"]),
            "layer_gap_mm": float(c["layer_gap_mm"]),
            "v017_f_r_total": float(c["totals"]["f_r_total"]),
            "reference_f_r_total": float(match["totals"]["f_r_total"]),
            "rel_diff_f_r_total": float(rel_fr),
            "rel_diff_r_ac_total": float(rel_rac),
            "rel_diff_p_total": float(rel_p),
            "per_layer_rel_diff_r_ac": [float(x) for x in per_layer],
            "max_abs_per_layer_rel_diff_r_ac": float(max(abs(x) for x in per_layer)),
            "v017_nodes": int(c["mesh"]["nodes"]),
            "reference_nodes": int(match["mesh"]["nodes"]),
            "nodes_equal": bool(nodes_equal),
            "v017_elements": int(c["mesh"]["elements"]),
            "reference_elements": int(match["mesh"]["elements"]),
            "elements_equal": bool(elems_equal),
        }
        pairs.append(pair)
        all_diffs.extend([abs(rel_fr), abs(rel_rac), abs(rel_p), pair["max_abs_per_layer_rel_diff_r_ac"]])
    max_abs = float(max(all_diffs)) if all_diffs else None
    all_nodes_elems = bool(pairs and all(p["nodes_equal"] and p["elements_equal"] for p in pairs))
    gap_ok = bool(ref_gap is not None and abs(ref_gap - OVERLAP_GAP_MM) < 1e-12)
    valid = bool(
        pairs
        and max_abs is not None
        and max_abs <= float(tolerance_rel)
        and all_nodes_elems
        and gap_ok
    )
    base.update(
        {
            "available": bool(pairs),
            "overlap_pairs": pairs,
            "overlap_count": len(pairs),
            "max_abs_rel_diff": max_abs,
            "all_nodes_elements_equal": all_nodes_elems,
            "all_overlap_matched": bool(pairs),
            "within_tolerance": valid,
        }
    )
    return base


def build_overlap_reproducibility(
    v015_data: Mapping[str, Any] | None,
    v016_data: Mapping[str, Any] | None,
    cases_017: Sequence[Mapping[str, Any]],
    *,
    v015_sha_before: str | None = None,
    v015_sha_after: str | None = None,
    v016_sha_before: str | None = None,
    v016_sha_after: str | None = None,
    tolerance_rel: float = OVERLAP_REPRO_TOL_REL,
) -> dict[str, Any]:
    """Read-only 0.2 mm overlap reproduction against both V0.1.5 and V0.1.6 artifacts (pure)."""
    r15 = _single_overlap_reproducibility(
        "V0.1.5",
        "artifacts/data_factory/femm_ac_probe/multilayer_scan_v015.json",
        v015_data,
        v015_sha_before,
        v015_sha_after,
        cases_017,
        tolerance_rel=tolerance_rel,
    )
    r16 = _single_overlap_reproducibility(
        "V0.1.6",
        "artifacts/data_factory/femm_ac_probe/multilayer_mesh_v016.json",
        v016_data,
        v016_sha_before,
        v016_sha_after,
        cases_017,
        tolerance_rel=tolerance_rel,
    )
    diffs = [x for x in (r15["max_abs_rel_diff"], r16["max_abs_rel_diff"]) if x is not None]
    return {
        "available": bool(r15["all_overlap_matched"] and r16["all_overlap_matched"]),
        "anchor_gap_mm": float(OVERLAP_GAP_MM),
        "tolerance_rel": float(tolerance_rel),
        "v015": r15,
        "v016": r16,
        "all_within_tolerance": bool(r15["within_tolerance"] and r16["within_tolerance"]),
        "all_unchanged": bool(r15["unchanged"] and r16["unchanged"]),
        "all_nodes_elements_equal": bool(
            r15["all_nodes_elements_equal"] and r16["all_nodes_elements_equal"]
        ),
        "max_abs_rel_diff": float(max(diffs)) if diffs else None,
        "note": (
            "sanity check: the V0.1.7 0.2 mm gap cases use the same 0.020 mm copper / 0.25 mm air mesh, 100 kHz, "
            "topologies and geometry as V0.1.5 fine cases and V0.1.6 standard copper-level cases; both reference "
            "artifacts are opened read-only and their SHA-256 is compared before/after the run"
        ),
    }


# ---------------------------------------------------------------------------
# Status classification, limitations, API contract
# ---------------------------------------------------------------------------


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
    if not any(c.get("solved") is True for c in cases):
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


def _limitations(cfg: GapSweepConfig) -> list[str]:
    b = cfg.base
    return [
        "2-D planar extrusion (depth = %.3f m) of a 4-layer foil stack; no 3-D terminations, vias, leads, core window or end effects."
        % b.depth_m,
        "Layers are separated by vacuum/air gaps d_gap in %s mm (required) / %s mm (optional) and surrounded by air; no core material, no dielectric loss, no thermal model. The return flux closes through air and the fixed A = 0 outer box, so the 1-D closed-window MMF boundary conditions assumed by Dowell are only approximated."
        % (
            ", ".join(f"{v:g}" for v in cfg.required_gaps_mm),
            ", ".join(f"{v:g}" for v in cfg.optional_gaps_mm) or "none",
        ),
        "Only d_gap is varied. Foil width/thickness (%.1f mm x %.2f mm), air box (%g mm x %g mm), depth, rho, current distribution and frequency (%.0f kHz) are held fixed; moving the foils with d_gap also changes their clearance to the fixed outer box (see gap_variants), so the open-box return path changes together with the gap."
        % (b.width_mm, b.thickness_mm, 2 * b.box_half_x_mm, 2 * b.box_half_y_mm, cfg.primary_frequency_khz),
        "Single fixed mesh per case: copper block maximum element size %.3f mm, air mesh %.2f mm. V0.1.6 copper-mesh convergence (0.035/0.020/0.012 mm) and air-mesh sensitivity (0.25/0.50 mm) were established only at d_gap = 0.2 mm; mesh convergence is not re-proven at 0.1/0.5/0.8 mm, so small gap-induced F_R changes should be read against that V0.1.6 mesh noise (~0.05-0.08%% total F_R at 0.020 mm vs 0.012 mm)."
        % (cfg.mesh_copper_mm, cfg.mesh_air_mm),
        "Each layer is an independent series circuit with prescribed real peak current (+-%.2f A/layer); per-layer terminal real power and per-layer Joule loss can differ because mutual fields transfer real power between layers, while only their sum satisfies the total power identity."
        % b.current_per_layer_peak_a,
        "Copper rho is fixed at the 20 degC constant 1.724e-8 ohm*m and R_dc = rho*depth/(w*t) is the analytic 0 Hz value; no separate FEMM 0 Hz anchor is solved and no temperature rise, thermal coupling, dielectric loss, core loss or hysteresis is modeled.",
        "One time-harmonic frequency (%.0f kHz) only; no harmonics, no transient and no experimental validation. Dowell 1-D F_R is gap-independent by construction (zero-thickness insulation, closed-window tangential field); it cannot predict any d_gap effect and is reported only as the 1-D reference." % cfg.primary_frequency_khz,
        "L2_FEMM_2D_AC bounded research probe for gap-trend and Dowell-scope study only: NOT a production AC adapter, NOT surrogate training data, NOT 3-D, and NOT_RELEASED for hardware.",
        "Raw .fem/.ans files were hashed (SHA-256) with sizes and deleted after the run; only the cleanup manifest is kept, so re-inspection requires a script rerun.",
    ]


def _api_contract() -> list[dict[str, str]]:
    return [
        {"call": "reuse scripts/run_femm_ac_multilayer.py (V0.1.5) simulate_multilayer_case", "purpose": "identical 4-layer geometry/circuit/material/boundary/solver/readout; only layer_gap_mm changes per case (plus fixed air mesh 0.25 mm)"},
        {"call": "femm.newdocument(0); femm.mi_probdef(100e3, 'millimeters', 'planar', precision, depth_mm=1000, minangle=30, acsolver=0)", "purpose": "planar time-harmonic AC magnetics problem at 100 kHz"},
        {"call": "mi_addmaterial('CopperAC' Cduct=58.00464 MS/m; 'AirAC' Cduct=0); mi_addcircprop('L1'..'L4', +-0.5, 1)", "purpose": "linear copper at 20 degC, vacuum/air gaps (mu_r=1, sigma=0), four series circuits with prescribed real peak currents"},
        {"call": "mi_setblockprop('CopperAC', 0, 0.020, 'Lk', 0, 0, 1)", "purpose": "each copper foil gets the fixed 0.020 mm maximum copper block element size"},
        {"call": "mi_setblockprop('AirAC', 0, 0.25, '<None>', 0, 0, 0)", "purpose": "air/gap region maximum element size 0.25 mm"},
        {"call": "mi_addboundprop('A0', 0,...)+mi_setsegmentprop('A0',...)", "purpose": "homogeneous Dirichlet A = 0 on the fixed 30 mm x 20 mm air box outer boundary"},
        {"call": "mi_saveas(.fem); mi_analyze(1); mi_loadsolution(); mo_getcircuitproperties('Lk')", "purpose": "complex per-circuit [I, V, flux_linkage] readout, Z_k = V_k/I_k, S_k = 0.5*V_k*conj(I_k)"},
        {"call": "mo_selectblock(0, y_k); mo_blockintegral(4/6/2/5/7/0)", "purpose": "per-layer resistive loss (time-average W), total loss, magnetic energy, area, block current, A.J; mo_numnodes()/mo_numelements()"},
    ]


# ---------------------------------------------------------------------------
# Real FEMM driver
# ---------------------------------------------------------------------------


def run_gap_sweep(
    config: GapSweepConfig | None = None,
    *,
    out_path: str | Path = DEFAULT_OUT,
    md_path: str | Path = DEFAULT_MD,
    temp_root: str | Path = DEFAULT_TEMP_ROOT,
    write_artifacts: bool = True,
    v015_path: str | Path = V015_ARTIFACT,
    v016_path: str | Path = V016_ARTIFACT,
) -> dict[str, Any]:
    """Run the bounded real-FEMM V0.1.7 gap sweep, clean raw files and optionally write JSON + MD."""
    cfg = config or GapSweepConfig()
    started = datetime.now(timezone.utc)
    t_all = time.perf_counter()
    out_file, md_file = Path(out_path), Path(md_path)
    tmp_root = Path(temp_root)
    if not str(tmp_root).isascii():
        raise ValueError(f"temp_root must be an ASCII path for FEMM, got {tmp_root}")

    # ---- read-only reference artifacts (hash before) ----
    v015_file, v016_file = Path(v015_path), Path(v016_path)
    v015_before = sha256_file(v015_file) if v015_file.exists() else None
    v016_before = sha256_file(v016_file) if v016_file.exists() else None
    refs: dict[str, dict[str, Any]] = {}
    for label, fpath in (("v015", v015_file), ("v016", v016_file)):
        data: dict[str, Any] | None = None
        load_error: str | None = None
        if fpath.exists():
            try:
                data = json.loads(fpath.read_text(encoding="utf-8"))
            except Exception as exc:  # recorded, never fabricated
                load_error = f"{type(exc).__name__}: {exc}"
        refs[label] = {"data": data, "load_error": load_error}

    v015_script_sha = sha256_file(_V015_SCRIPT_PATH) if _V015_SCRIPT_PATH.exists() else None
    self_script_sha = sha256_file(Path(__file__).resolve())

    plan = plan_gap_cases(cfg)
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
    for topo in TOPOLOGIES:
        key = f"{topo}@{_num_tag(cfg.primary_frequency_khz)}khz"
        dowell_refs[key] = dowell_reference(cfg.base, topo, float(cfg.primary_frequency_khz) * 1e3)

    meta: dict[str, Any] = {
        "timestamps_utc": {"started": started.isoformat(), "finished": None, "elapsed_s": None},
        "solver": {
            "name": "FEMM 4.2 22Oct2023 (fkern magnetics, time-harmonic planar)",
            "interface": "pyfemm mi_*/mo_* API inside one planarmag.solvers.femm.adapter.FemmSession (built-in cross-process lock + ASCII staging)",
            "femm_environment": env,
            "pyfemm_version": pyfemm_version,
            "tier_tag": "L2_FEMM_2D_AC_MULTILAYER_GAP_SWEEP_PROBE",
            "model_scope": "2-D planar time-harmonic magnetics with eddy currents; four isolated solid copper foils in four independent series circuits separated by a swept vacuum/air gap",
        },
        "reused_from": {
            "v015_script": "scripts/run_femm_ac_multilayer.py",
            "v015_script_sha256": v015_script_sha,
            "v017_script": "scripts/run_femm_ac_multilayer_gap_v017.py",
            "v017_script_sha256": self_script_sha,
            "note": "V0.1.7 imports the V0.1.5 script by path and calls its MultilayerScanConfig/simulate_multilayer_case/build_case_record/dowell_reference unchanged; only layer_gap_mm per case and the analysis/reproducibility code are new",
        },
        "model": {
            "settings": cfg.to_metadata(),
            "geometry": {
                "foil_width_x_mm": float(cfg.base.width_mm),
                "foil_thickness_y_mm": float(cfg.base.thickness_mm),
                "n_layers": int(cfg.base.n_layers),
                "iterated_variable": "layer_gap_y_mm (d_gap)",
                "layer_gap_anchor_y_mm": float(OVERLAP_GAP_MM),
                "air_box_half_x_mm": float(cfg.base.box_half_x_mm),
                "air_box_half_y_mm": float(cfg.base.box_half_y_mm),
                "air_box_size_mm": [2.0 * cfg.base.box_half_x_mm, 2.0 * cfg.base.box_half_y_mm],
                "depth_m": float(cfg.base.depth_m),
                "outer_boundary": "A = 0 on all four box sides (Prescribed A, A0=0)",
                "gap_variants": cfg.to_metadata()["gap_variants"],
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
                    "note": "vacuum/air inter-layer gaps and surrounding air; gap height is the swept variable, no dielectric or core material",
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
                "frequency_khz": float(cfg.primary_frequency_khz),
            },
        },
        "grid": {
            "planned_case_ids": [p["case_id"] for p in plan],
            "required_case_ids": [p["case_id"] for p in plan if p["required"]],
            "optional_case_ids": [p["case_id"] for p in plan if not p["required"]],
            "required_gaps_mm": [float(v) for v in cfg.required_gaps_mm],
            "optional_gaps_mm": [float(v) for v in cfg.optional_gaps_mm],
            "mesh_copper_mm_fixed": float(cfg.mesh_copper_mm),
            "mesh_air_mm_fixed": float(cfg.mesh_air_mm),
            "case_time_budget_s": None if cfg.case_time_budget_s is None else float(cfg.case_time_budget_s),
            "time_budget_scope": "case-phase elapsed time after the FEMM session is entered; FEMM lock wait (session_enter_s) is recorded separately and excluded from the case box",
            "executed_case_ids": [],
            "skipped_cases": skipped,
            "selection": None,
            "reduced_due_to_time_budget": False,
            "plan_order": PLAN_ORDER_NOTE,
        },
        "dowell_1d_reference": dowell_refs,
        "dowell_gap_independence_note": DOWELL_CLOSED_WINDOW_NOTE,
        "comparison_definitions": {
            "current_distribution": CURRENT_DISTRIBUTION_NOTE,
            "total_resistance_and_dc_reference": TOTAL_RESISTANCE_DEFINITION,
            "dowell_current_mapping": DOWELL_CURRENT_MAPPING,
            "complex_vi_definition": COMPLEX_VI_DEFINITION,
            "gap_sweep": SWEEP_DEFINITION,
            "rel_change_convention": (
                "signed relative F_R change between gaps a -> b = (F_R(b) - F_R(a)) / F_R(a); per-layer changes use "
                "the same convention on F_R,k = R_ac,k/R_dc_layer; interleaved reduction = (1 - F_R,interleaved / "
                "F_R,block) * 100%"
            ),
            "dowell_closed_window": DOWELL_CLOSED_WINDOW_NOTE,
        },
        "overlap_reproducibility": None,
    }

    result: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "study_id": STUDY_ID,
        "kind": KIND,
        "status": STATUS_UNVERIFIED,
        "status_meaning": {
            STATUS_VERIFIED: (
                "all required gap cases (0.1/0.2/0.5 mm x block/interleaved) solved in real FEMM, every recorded "
                "case passed its gating post-checks, the 0.2 mm anchor reproduced the V0.1.5 and V0.1.6 artifacts "
                "(numbers and node/element counts within tolerance, both artifacts unchanged), the 1-D Dowell "
                "reference is confirmed gap-independent, and raw-file cleanup completed with the temp directory "
                "removed; optional 0.8 mm cases are extra observations if not skipped"
            ),
            STATUS_FAILED: (
                "real FEMM ran but at least one recorded case failed a gating post-check, a required gap is "
                "missing, V0.1.5/V0.1.6 0.2 mm overlap reproduction failed, a reference artifact hash changed, or "
                "raw cleanup was incomplete (see errors/cases/summary)"
            ),
            STATUS_UNVERIFIED: (
                "FEMM/pyfemm unavailable, the session failed, or required cases were skipped/not executed; no "
                "missing numbers are claimed"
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
            skipped.append(
                {"case_id": entry["case_id"], "reason": "femm_environment_unavailable", "required": bool(entry["required"])}
            )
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
                        cfg_case = cfg_for_entry(cfg, entry)
                        rec = simulate_multilayer_case(cfg_case, entry, run_dir, session=session)
                        case_rec = build_v017_case_record(entry, rec, cfg)
                    except FemmAcProbeError as exc:
                        cases.append(failed_v017_case_record(entry, exc.stage, str(exc)))
                        errors.append({"stage": exc.stage, "case_id": exc.case_id or entry["case_id"], "message": str(exc)})
                        continue
                    except Exception as exc:  # unexpected real failure; recorded, never fabricated
                        cases.append(failed_v017_case_record(entry, "unexpected", f"{type(exc).__name__}: {exc}"))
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
                    skipped.append(
                        {"case_id": entry["case_id"], "reason": "femm_session_unavailable", "required": bool(entry["required"])}
                    )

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
    result["raw_cleanup"] = raw_cleanup
    summary_raw = {k: v for k, v in raw_cleanup.items() if k != "files"}
    summary_raw["per_case_manifest"] = "each case.raw_files lists its .fem/.ans bytes, SHA-256 and deleted flag (2 files per solved case)"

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

    # ---- read-only 0.2 mm overlap reproduction ----
    v015_after = sha256_file(v015_file) if v015_file.exists() else None
    v016_after = sha256_file(v016_file) if v016_file.exists() else None
    v015_unchanged = bool(
        v015_before is not None
        and v015_after is not None
        and v015_before == v015_after
        and (not v015_file.exists() or sha256_file(v015_file) == v015_before)
    )
    v016_unchanged = bool(
        v016_before is not None
        and v016_after is not None
        and v016_before == v016_after
        and (not v016_file.exists() or sha256_file(v016_file) == v016_before)
    )
    overlap_repro = build_overlap_reproducibility(
        refs["v015"]["data"],
        refs["v016"]["data"],
        cases,
        v015_sha_before=v015_before,
        v015_sha_after=v015_after,
        v016_sha_before=v016_before,
        v016_sha_after=v016_after,
        tolerance_rel=OVERLAP_REPRO_TOL_REL,
    )
    overlap_repro["v015"]["unchanged"] = bool(overlap_repro["v015"]["unchanged"] and v015_unchanged)
    overlap_repro["v016"]["unchanged"] = bool(overlap_repro["v016"]["unchanged"] and v016_unchanged)
    overlap_repro["all_unchanged"] = bool(overlap_repro["v015"]["unchanged"] and overlap_repro["v016"]["unchanged"])
    for label, key in (("v015", "v015"), ("v016", "v016")):
        if refs[label]["load_error"]:
            overlap_repro[key]["load_error"] = refs[label]["load_error"]
    meta["overlap_reproducibility"] = overlap_repro

    # ---- summary / status ----
    limitations = _limitations(cfg)
    summary = summarize_gap_sweep(
        cases,
        plan,
        cfg,
        raw_cleanup=summary_raw,
        limitations=limitations,
        overlap_reproducibility=overlap_repro,
    )
    result["summary"] = summary
    extra_checks = {
        "required_cases_recorded": {p["case_id"] for p in plan if p["required"]} <= set(executed_ids),
        "required_gaps_complete": bool(summary["required_gaps_complete"]),
        "raw_manifest_complete": bool(manifest_error is None and raw_cleanup["manifest_complete"]),
        "raw_cleanup_completed": bool(raw_cleanup["completed"]),
        "dowell_gap_independent": bool(summary["dowell_closed_window"]["gap_independent"]),
        "v015_overlap_reproduced": bool(overlap_repro["v015"]["within_tolerance"]),
        "v016_overlap_reproduced": bool(overlap_repro["v016"]["within_tolerance"]),
        "v015_artifact_unchanged": bool(overlap_repro["v015"]["unchanged"]),
        "v016_artifact_unchanged": bool(overlap_repro["v016"]["unchanged"]),
    }

    if not env.get("available"):
        status = STATUS_UNVERIFIED
        rationale = "No real FEMM AC run was possible (environment unavailable); only failure evidence is recorded, no gap-sweep numbers are claimed."
    else:
        status = classify_status(cases, plan, environment_available=True, live_error=session_error, extra_checks=extra_checks)
        if status == STATUS_VERIFIED:
            parts = []
            for topo in TOPOLOGIES:
                tr = summary["by_topology"][topo]["gap_trend"]
                parts.append(
                    f"{topo}: F_R {tr['f_r_total_min_gap']:.6f} ({tr['min_gap_mm']:g} mm) -> "
                    f"{tr['f_r_total_max_gap']:.6f} ({tr['max_gap_mm']:g} mm), "
                    f"{tr['signed_rel_change_max_vs_min'] * 100:+.3f}% [{tr['direction']}]"
                )
            dow = summary["dowell_closed_window"]
            ov = overlap_repro
            reduction_txt = ", ".join(
                f"{r['gap_mm']:g} mm {r['interleaved_reduction_pct']:.2f}%" for r in summary["topology_comparison_by_gap"]
            )
            rationale = (
                f"Real FEMM 4.2 planar AC magnetics solved {summary['cases_solved']}/{len(plan)} planned case(s) "
                f"({len(plan)} planned = {len(cfg.required_gaps_mm)} required gaps x 2 topologies + "
                f"{len(cfg.optional_gaps_mm)} optional gap x 2 topologies); every recorded case passed its gating "
                f"checks (max current residual {summary['checks']['max_current_residual_rel']:.2e}, max block-current "
                f"residual {summary['checks']['max_block_current_residual_rel']:.2e}, max power identity residual "
                f"{summary['checks']['max_power_identity_total_rel']:.2e}). Gap trend: " + "; ".join(parts)
                + f". interleaved/block reduction by gap: {reduction_txt}. "
                f"Dowell 1-D gap-independent={dow['gap_independent']} (block F_R {dow['by_topology']['block']['dowell_f_r_total']:.4f}, interleaved {dow['by_topology']['interleaved']['dowell_f_r_total']:.4f}); "
                f"0.2 mm overlap reproduced vs V0.1.5 (max abs rel diff {ov['v015']['max_abs_rel_diff']}) and V0.1.6 "
                f"({ov['v016']['max_abs_rel_diff']}), both artifacts unchanged={ov['all_unchanged']}. "
                f"VERIFIED_LIVE_AC covers only this bounded 2-D 4-layer gap-sweep probe."
            )
        elif status == STATUS_FAILED:
            reasons = []
            bad_cases = [
                str(c["case_id"]) for c in cases if c.get("solved") is not True or (c.get("checks") or {}).get("passed") is not True
            ]
            if bad_cases:
                reasons.append("failed case(s): " + ", ".join(bad_cases))
            if not extra_checks["required_gaps_complete"]:
                reasons.append("required gaps incomplete: " + ", ".join(summary["required_cases_missing"]))
            if not extra_checks["raw_manifest_complete"] or not extra_checks["raw_cleanup_completed"]:
                reasons.append("raw-file manifest/cleanup incomplete")
            if not extra_checks["dowell_gap_independent"]:
                reasons.append("Dowell 1-D gap-independence check failed")
            for label, disp in (("v015", "V0.1.5"), ("v016", "V0.1.6")):
                if not extra_checks[f"{label}_overlap_reproduced"]:
                    reasons.append(f"{disp} 0.2 mm overlap not reproduced within tolerance")
                if not extra_checks[f"{label}_artifact_unchanged"]:
                    reasons.append(f"{disp} artifact hash changed or missing")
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


def _fmt_or_dash(value: Any, fmt: str = ".3e") -> str:
    if value is None:
        return "—"
    try:
        v = float(value)
    except (TypeError, ValueError):
        return str(value)
    if not math.isfinite(v):
        return "—"
    return format(v, fmt)


def render_markdown(result: Mapping[str, Any], *, json_path: str | Path | None = None) -> str:
    """Compact human-readable summary generated strictly from the result dictionary."""
    meta = result["metadata"]
    summary = result["summary"]
    cases = result["cases"]
    raw = result["raw_cleanup"]
    model = meta["model"]
    settings = model["settings"]
    base = settings["base_v015_settings"]
    geometry = model["geometry"]
    circuits = model["circuits"]
    dow = summary["dowell_closed_window"]
    ov = summary["overlap_reproducibility"] or meta.get("overlap_reproducibility") or {}
    timings = result.get("timings_s", {})
    lines: list[str] = []
    lines.append("# FEMM 2-D 交流 4 层箔：层间绝缘间隙 d_gap 对邻近损耗的影响（V0.1.7）")
    lines.append("")
    lines.append(f"- **状态：`{result['status']}`** — {result['status_rationale']}")
    lines.append(
        f"- 生成时间（UTC）：`{meta['timestamps_utc']['finished']}`；总耗时 {timings.get('total_s', 0.0):.1f} s"
        f"（取锁等待 {timings.get('session_enter_s', 0.0):.2f} s，不计入 case 盒；求解阶段 {timings.get('cases_phase_s', 0.0):.1f} s，"
        f"case 盒上限 {settings['case_time_budget_s']} s）"
    )
    lines.append(
        f"- 求解器：{meta['solver']['name']}；pyfemm `{meta['solver'].get('pyfemm_version')}`；经 `FemmSession` 内置跨进程锁调用"
    )
    lines.append(
        "- 物理口径：2-D planar 时谐磁问题（`newdocument(0)` + `mi_*`/`mo_*`），含涡流；仅是这组 4 层堆叠探针模型的间隙扫描实测，"
        "不是生产 AC 适配器，不是 3-D，也不是硬件发布（NOT_RELEASED）"
    )
    lines.append(
        "- 复用：几何/电路/求解/读数代码直接 import 自 `scripts/run_femm_ac_multilayer.py`（V0.1.5），"
        f"该脚本 SHA-256 `{meta['reused_from']['v015_script_sha256']}`"
    )
    if json_path is not None:
        lines.append(f"- 数据：`{Path(json_path).name}`（同目录），本文件由其自动生成")
    lines.append("")
    lines.append("## 模型、档位与不变量")
    lines.append("")
    lines.append(
        f"- 不变量：4 层铜箔，每层宽 {base['width_mm']:g} mm（x）× 厚 {base['thickness_mm']:g} mm（y），"
        f"空气盒 {geometry['air_box_size_mm'][0]:g} mm × {geometry['air_box_size_mm'][1]:g} mm，外边界 A = 0，depth = {geometry['depth_m']:g} m；"
        f"ρ = {base['rho_ohm_m']:g} Ω·m（20 °C 固定），σ = {model['material']['copper']['sigma_ms_per_m']:.5f} MS/m，μr = {base['mu_r']:g}；"
        f"频率 {settings['frequency_khz_fixed']:g} kHz；铜网格 {settings['mesh_copper_mm_fixed']:g} mm（块最大单元尺寸），空气网格 {settings['mesh_air_mm_fixed']:g} mm；"
        f"precision = {base['precision']:g}，min_angle = {base['min_angle_deg']:g}°，acsolver = {base['acsolver']}"
    )
    lines.append(
        f"- 扫描变量：仅层间绝缘间隙 d_gap；必需档 {settings['required_gaps_mm']} mm，可选档 {settings['optional_gaps_mm']} mm；"
        f"间隙内为真空/空气（μr = 1，电导率 0），堆叠中心固定在 y = 0，故加大 d_gap 同时改变最外层铜箔到固定外盒的净距"
    )
    lines.append(
        f"- 电路：每层为独立串联电路（circuittype = 1，turns = 1），施加 prescribed 实数峰值电流（L1→L4，自下而上）："
        f"block = {list(circuits['sign_patterns_bottom_to_top']['block'])} × {base['current_per_layer_peak_a']:g} A，"
        f"interleaved = {list(circuits['sign_patterns_bottom_to_top']['interleaved'])} × {base['current_per_layer_peak_a']:g} A；净安匝为 0"
    )
    lines.append(
        f"- 直流基准：R_dc_layer = ρ·depth/(w·t) = {circuits['r_dc_layer_ohm']:.6g} Ω，R_dc_total = 4·R_dc_layer = {circuits['r_dc_total_series_equiv_ohm']:.6g} Ω，"
        f"P_dc = 0.5·Σ I_set,k²·R_dc_layer = {circuits['p_dc_total_w']:.6g} W"
    )
    lines.append(f"- 电阻/功率口径：{circuits['total_resistance_and_dc_reference']}")
    lines.append(f"- 总复 V/I 口径：{circuits['complex_vi_definition']}")
    lines.append(f"- 计划顺序：{settings['plan_order']}")
    lines.append("")
    lines.append("### 各档几何（固定 30 × 20 mm 空气盒，堆叠居中）")
    lines.append("")
    lines.append("| d_gap (mm) | 必需 | 堆叠高 (mm) | 层距 (mm) | 层中心 y：L1→L4 (mm) | 上下净距 (mm) |")
    lines.append("|---:|---|---:|---:|---|---:|")
    for v in geometry["gap_variants"]:
        lines.append(
            f"| {v['gap_mm']:g} | {v['required']} | {v['stack_height_mm']:g} | {v['layer_pitch_mm']:g} | "
            f"{', '.join(f'{x:g}' for x in v['layer_centers_y_mm_bottom_to_top'])} | {v['vertical_clearance_to_box_each_side_mm']:g} |"
        )
    lines.append("")
    lines.append("## 真实 FEMM 求解结果（逐 case）")
    lines.append("")
    if cases:
        lines.append("| case | 层序 | d_gap (mm) | 节点/单元 | F_R,total | R_ac,total (Ω) | P_total (W) | P_dc (W) | 最大电流残差 | 净安匝残差 | 块电流残差 | 功率恒等式残差 | 耗时 setup/solve/total (s) | 通过 |")
        lines.append("|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|")
        for c in cases:
            if c.get("solved") is not True:
                lines.append(
                    f"| {c['case_id']} | {c.get('topology', '—')} | {c.get('layer_gap_mm', '—')} | — | — | — | — | — | — | — | — | — | — | False（失败） |"
                )
                continue
            t = c["totals"]
            chk = c["checks"]
            ts = c.get("timings_s") or {}
            lines.append(
                f"| {c['case_id']} | {c['topology']} | {c['layer_gap_mm']:g} | {c['mesh']['nodes']}/{c['mesh']['elements']} | "
                f"{t['f_r_total']:.4f} | {t['r_ac_total_series_equiv_ohm']:.6g} | {t['p_total_block_loss_w']:.6g} | {t['p_dc_w']:.6g} | "
                f"{chk['current_residual_rel']:.2e} | {chk['net_ampturn_residual_rel']:.2e} | {chk['block_current_residual_rel']:.2e} | "
                f"{chk['power_identity_total_rel']:.2e} | {ts.get('setup', 0.0):.2f}/{ts.get('solve', 0.0):.2f}/{ts.get('total', 0.0):.2f} | {chk['passed']} |"
            )
        lines.append("")
        lines.append(
            "约定：`mo_getcircuitproperties` 返回复相量 `[I, V, flux]`；`Z_k = V_k/I_k`；AC 下 `mo_blockintegral(4)` 为峰值电流对应的时间平均电阻损耗；"
            "`F_R,total = R_ac,total/R_dc,total = P_total/P_dc`；块电流残差/净安匝残差为 KCL 类检查，功率恒等式残差为 `|ΣP_block − Σ0.5Re(V_k·I_k*)| / |Σ0.5Re(V_k·I_k*)|`。"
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
    lines.append("## 间隙趋势：F_R 随 d_gap 变化（固定 0.020 mm 铜网格 / 0.25 mm 空气网格，100 kHz）")
    lines.append("")
    for topo in TOPOLOGIES:
        info = summary["by_topology"][topo]
        tr = info["gap_trend"]
        lines.append(f"### {topo}")
        lines.append("")
        lines.append("| d_gap (mm) | case | 节点/单元 | F_R,total | R_ac,total (Ω) | P_total (W) | 相对 0.2 mm 的 F_R 变化 | 逐层 F_R (L1..L4) |")
        lines.append("|---:|---|---:|---:|---:|---:|---:|---|")
        for r in info["rows"]:
            rel_anchor = next(
                (
                    x["signed_rel_change_vs_anchor"]
                    for x in tr["relative_to_anchor"]
                    if abs(x["gap_mm"] - r["gap_mm"]) < 1e-12
                ),
                None,
            )
            lines.append(
                f"| {r['gap_mm']:g} | {r['case_id']} | {r['nodes']}/{r['elements']} | {r['f_r_total']:.6f} | "
                f"{r['r_ac_total_ohm']:.6g} | {r['p_total_w']:.6g} | {_fmt_or_dash(rel_anchor, '.3%')} | "
                f"{', '.join(f'{v:.4f}' for v in r['per_layer_f_r'])} |"
            )
        lines.append("")
        if tr["available"]:
            lines.append(
                f"- {topo}：d_gap {tr['min_gap_mm']:g} → {tr['max_gap_mm']:g} mm，F_R,total {tr['f_r_total_min_gap']:.6f} → {tr['f_r_total_max_gap']:.6f}，"
                f"有符号相对变化 **{_fmt_pct(tr['signed_rel_change_max_vs_min'])}**（绝对值 {tr['abs_rel_change_max_vs_min'] * 100:.3f}%），方向 **{tr['direction']}**；"
                f"单调不增 = `{tr['monotonic_nonincreasing']}`，单调不减 = `{tr['monotonic_nondecreasing']}`"
            )
            lines.append(
                f"- {topo} 相邻档变化：" + "；".join(
                    f"{s['from_gap_mm']:g}→{s['to_gap_mm']:g} mm {_fmt_pct(s['signed_rel_change_f_r'])}"
                    for s in tr["adjacent_steps"]
                )
            )
            lines.append(
                f"- {topo} 逐层 F_R 变化（{tr['min_gap_mm']:g}→{tr['max_gap_mm']:g} mm）："
                + "，".join(
                    f"{CIRCUIT_NAMES[i]} {_fmt_pct(v)}" for i, v in enumerate(tr["per_layer_signed_rel_change_max_vs_min"])
                )
                + f"；最大绝对变化在第 {tr['max_abs_per_layer_rel_layer_index']} 层（{tr['max_abs_per_layer_rel_change_circuit']}，"
                f"{tr['max_abs_per_layer_rel_change'] * 100:.3f}%）"
            )
        else:
            lines.append(f"- {topo}：有效档位不足 2 个，无法给出间隙趋势。")
        lines.append("")

    tc = summary["topology_gap_trend"]
    lines.append("### block vs interleaved（逐档）")
    lines.append("")
    lines.append("| d_gap (mm) | F_R block | F_R interleaved | 比值 interleaved/block | 邻近损耗降低 (%) | interleaved 更低 | Dowell 降低 (%) |")
    lines.append("|---:|---:|---:|---:|---:|---|---:|")
    for r in summary["topology_comparison_by_gap"]:
        lines.append(
            f"| {r['gap_mm']:g} | {r['f_r_total_block']:.6f} | {r['f_r_total_interleaved']:.6f} | "
            f"{r['ratio_interleaved_over_block']:.4f} | {r['interleaved_reduction_pct']:.2f} | {r['interleaved_lower_loss']} | {r['dowell_reduction_pct']:.2f} |"
        )
    lines.append("")
    if tc.get("available"):
        lines.append(
            f"- 全部已比档位 interleaved 更低 = `{tc['femm_interleaved_lower_all_gaps']}`；"
            f"降低幅度 {tc['femm_reduction_pct_min_gap']:.2f}% ({tc['min_gap_mm']:g} mm) → {tc['femm_reduction_pct_max_gap']:.2f}% ({tc['max_gap_mm']:g} mm)，"
            f"变化 {tc['femm_reduction_change_pct_points_max_vs_min']:+.2f} 个百分点，方向 `{tc['femm_reduction_direction']}`；"
            f"全部档位 FEMM 降幅小于 Dowell（{tc['dowell_reduction_pct']:.2f}%）= `{tc['femm_reduction_smaller_than_dowell_all_gaps']}`"
        )
    else:
        lines.append("- 缺少 block/interleaved 同档配对，无法比较层序。")
    lines.append("")
    lines.append("## 与 Dowell / 1-D 闭合窗口对照（gap 独立性）")
    lines.append("")
    lines.append(f"- 1-D 参考：{dow['method']}")
    lines.append(f"- 字段：`FoilLayer` = {dow['dowell_callable_fields']['FoilLayer']}；存在 gap/pitch 参数 = `{dow['dowell_callable_fields']['has_gap_or_pitch_parameter']}`")
    lines.append(f"- 几何/假设：{dow['geometry_and_assumptions']}")
    lines.append(
        f"- **结论：1-D Dowell 是否含 gap 依赖 = `gap_independent={dow['gap_independent']}`**；配置档位间最大绝对差（block / interleaved）= "
        f"`{dow['max_abs_diff_across_configured_gaps'].get('block')}` / `{dow['max_abs_diff_across_configured_gaps'].get('interleaved')}`；"
        f"Dowell F_R,total：block `{dow['by_topology']['block']['dowell_f_r_total']:.6f}`，interleaved `{dow['by_topology']['interleaved']['dowell_f_r_total']:.6f}`"
    )
    lines.append("")
    lines.append("| 层序 | d_gap (mm) | FEMM F_R,total | Dowell F_R,total | FEMM 相对 Dowell | FEMM 低于 Dowell |")
    lines.append("|---|---:|---:|---:|---:|---|")
    for topo in TOPOLOGIES:
        for r in dow["femm_vs_dowell_by_topology"][topo]:
            lines.append(
                f"| {topo} | {r['gap_mm']:g} | {r['femm_f_r_total']:.6f} | {r['dowell_f_r_total']:.6f} | "
                f"{_fmt_pct(r['rel_diff_femm_vs_dowell'])} | {r['femm_below_dowell']} |"
            )
    lines.append("")
    lines.append("## 观测、推断与边界")
    lines.append("")
    obs = summary["interpretation"]["observed"]
    lines.append(
        f"- **观测（本探针实测）**：必需档完整 = `{obs['required_gaps_complete']}`；可选档已求解 = `{obs['optional_cases_solved']}`；"
        f"两层序间隙方向一致 = `{obs['gap_direction_agrees_between_topologies']}`；Dowell 1-D gap 独立 = `{obs['dowell_gap_independent']}`；"
        f"FEMM interleaved 全档更低 = `{obs['femm_interleaved_lower_all_gaps']}`；FEMM F_R 全部低于 Dowell = `{obs['femm_below_dowell_all_recorded']}`"
    )
    for topo in TOPOLOGIES:
        d = obs["gap_direction_by_topology"][topo]
        lines.append(
            f"  - {topo}：{_fmt_or_dash(d['min_gap_mm'], 'g')}→{_fmt_or_dash(d['max_gap_mm'], 'g')} mm，"
            f"F_R {_fmt_or_dash(d['f_r_total_min_gap'], '.6f')} → {_fmt_or_dash(d['f_r_total_max_gap'], '.6f')}，"
            f"相对变化 {_fmt_or_dash(d['signed_rel_change_max_vs_min'], '.3%')}，方向 `{d['direction']}`"
        )
    lines.append(f"- **推断（未在本探针独立验证）**：{summary['interpretation']['hypothesis_not_independently_verified']}")
    lines.append(f"- **边界**：{summary['interpretation']['boundary']}")
    lines.append("")
    lines.append("## V0.1.5 / V0.1.6 0.2 mm 重叠点复现（只读核对）")
    lines.append("")
    if ov:
        lines.append(
            f"- 0.2 mm 重叠点复现：两参考 artifact 均可用 = `{ov.get('available')}`；全部在容差内 = `{ov.get('all_within_tolerance')}`；"
            f"全部未改动 = `{ov.get('all_unchanged')}`；最大绝对相对差 = `{ov.get('max_abs_rel_diff')}`；容差 = {ov.get('tolerance_rel', 0) * 100:g}%"
        )
        for label, key in (("V0.1.5", "v015"), ("V0.1.6", "v016")):
            r = ov.get(key) or {}
            lines.append(
                f"- {label}（`{r.get('path', '—')}`）：参考 gap = {r.get('reference_gap_mm')} mm，gap 匹配 0.2 mm = `{r.get('gap_matches_0p2')}`；"
                f"SHA-256 前/后 = `{r.get('sha256_before')}` / `{r.get('sha256_after')}`，未改动 = `{r.get('unchanged')}`；"
                f"重叠 case 数 = {r.get('overlap_count')}，最大绝对相对差 = `{r.get('max_abs_rel_diff')}`，"
                f"节点/单元一致 = `{r.get('all_nodes_elements_equal')}`，在容差内 = `{r.get('within_tolerance')}`"
                + (f"；原因：{r['reason']}" if r.get("reason") else "")
            )
        lines.append("")
        lines.append("| 参考 | 参考 case | V0.1.7 case | 层序 | 铜/空气 (mm) | 参考 F_R | V0.1.7 F_R | F_R 相对差 | R_ac 相对差 | P 相对差 | 节点一致 | 单元一致 |")
        lines.append("|---|---|---|---|---|---:|---:|---:|---:|---:|---|---|")
        for label, key in (("V0.1.5", "v015"), ("V0.1.6", "v016")):
            for p in (ov.get(key) or {}).get("overlap_pairs", []):
                lines.append(
                    f"| {label} | {p['reference_case_id']} | {p['v017_case_id']} | {p['topology']} | "
                    f"{p['mesh_copper_mm']:g}/{p['mesh_air_mm']:g} | {p['reference_f_r_total']:.6f} | {p['v017_f_r_total']:.6f} | "
                    f"{_fmt_pct(p['rel_diff_f_r_total'])} | {_fmt_pct(p['rel_diff_r_ac_total'])} | {_fmt_pct(p['rel_diff_p_total'])} | "
                    f"{p['nodes_equal']} | {p['elements_equal']} |"
                )
    else:
        lines.append("- 重叠复现信息不可用（未记录）。")
    lines.append("")
    lines.append("## 校验汇总（门控项决定状态）")
    lines.append("")
    chk = summary["checks"]
    lim = chk["limits"]
    lines.append("| 检查 | 门控 | 数值 | 限值 |")
    lines.append("|---|---|---:|---:|")
    rows = [
        ("max current residual |I_FEMM−I_set|/|I_set|", _fmt_or_dash(chk["max_current_residual_rel"]), f"{lim['kcl_current_rel']:g}"),
        ("max net ampere-turn |ΣI|/Σ|I_set|", _fmt_or_dash(chk["max_net_ampturn_residual_rel"]), f"{lim['kcl_current_rel']:g}"),
        ("max block-current |I_block−I_circuit|/|I_circuit|", _fmt_or_dash(chk["max_block_current_residual_rel"]), f"{lim['kcl_block_current_rel']:g}"),
        ("max net block current |ΣI_block|/Σ|I_set|", _fmt_or_dash(chk["max_net_block_current_residual_rel"]), f"{lim['kcl_block_current_rel']:g}"),
        ("max total power identity |P_block−P_circuits|/P_circuits", _fmt_or_dash(chk["max_power_identity_total_rel"]), f"{lim['power_identity_rel']:g}"),
        ("all solved cases passed per-case gating checks", str(chk["all_solved_cases_passed"]), "True"),
        ("all per-layer block loss > 0", str(chk["all_per_layer_loss_positive"]), "True"),
        ("all per-layer F_R,k ≥ 1 − 1e-6", str(chk["all_per_layer_f_r_ge_one"]), "True"),
        ("required gaps complete (0.1/0.2/0.5 mm x 2 topologies)", str(summary["required_gaps_complete"]), "True"),
        ("Dowell 1-D gap-independent", str(dow["gap_independent"]), "True"),
        ("V0.1.5 0.2 mm overlap reproduced (read-only)", str((ov.get("v015") or {}).get("within_tolerance")), "True"),
        ("V0.1.6 0.2 mm overlap reproduced (read-only)", str((ov.get("v016") or {}).get("within_tolerance")), "True"),
        ("V0.1.5 artifact unchanged (SHA-256 before==after)", str((ov.get("v015") or {}).get("unchanged")), "True"),
        ("V0.1.6 artifact unchanged (SHA-256 before==after)", str((ov.get("v016") or {}).get("unchanged")), "True"),
        ("raw files hashed and deleted (manifest complete, temp dir absent)", str(bool(raw.get("completed") and raw.get("all_deleted"))), "True"),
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
        description="Run the bounded real-FEMM 2-D AC 4-layer foil inter-layer gap sweep (V0.1.7)."
    )
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--md", default=str(DEFAULT_MD))
    parser.add_argument("--temp-root", default=str(DEFAULT_TEMP_ROOT))
    parser.add_argument("--required-gaps-mm", default="0.1,0.2,0.5")
    parser.add_argument("--optional-gaps-mm", default="0.8")
    parser.add_argument("--mesh-air-mm", type=float, default=MESH_AIR_MM)
    parser.add_argument("--case-time-budget-s", type=float, default=CASE_TIME_BUDGET_S)
    parser.add_argument("--v015-artifact", default=str(V015_ARTIFACT))
    parser.add_argument("--v016-artifact", default=str(V016_ARTIFACT))
    parser.add_argument("--no-write", action="store_true", help="run without writing JSON/MD artifacts (for testing)")
    args = parser.parse_args(argv)
    req = tuple(float(x) for x in args.required_gaps_mm.split(",") if x.strip())
    opt = tuple(float(x) for x in args.optional_gaps_mm.split(",") if x.strip())
    cfg = GapSweepConfig(
        required_gaps_mm=req,
        optional_gaps_mm=opt,
        mesh_air_mm=float(args.mesh_air_mm),
        case_time_budget_s=None
        if args.case_time_budget_s is None or args.case_time_budget_s <= 0
        else float(args.case_time_budget_s),
    )
    result = run_gap_sweep(
        cfg,
        out_path=args.out,
        md_path=args.md,
        temp_root=args.temp_root,
        write_artifacts=not args.no_write,
        v015_path=args.v015_artifact,
        v016_path=args.v016_artifact,
    )
    summary = {
        "status": result["status"],
        "cases": len(result["cases"]),
        "solved": result["summary"]["cases_solved"],
        "passed": result["summary"]["cases_passed_checks"],
        "gaps_solved": result["summary"]["required_gaps_solved_mm"],
        "errors": result["errors"],
        "raw_files_deleted": result["raw_cleanup"].get("all_deleted"),
        "raw_total_bytes": result["raw_cleanup"].get("total_bytes"),
        "temp_dir_exists": result["raw_cleanup"].get("temp_dir_exists_after_cleanup"),
        "json": result["artifacts_written"].get("json"),
    }
    print(json.dumps(summary, ensure_ascii=False))
    return 0 if result["status"] == STATUS_VERIFIED else 1


if __name__ == "__main__":  # pragma: no cover - CLI entry
    raise SystemExit(main())
