#!/usr/bin/env python
"""Bounded real-FEMM 2-D AC 4-layer foil at 400 kHz: 3-level copper-mesh convergence + air-mesh sensitivity (V0.1.7 probe).

What this script does
---------------------
V0.1.6 only solved the 100 kHz 4-layer foil mesh study.  V0.1.7 repeats the same
bounded study at **400 kHz** by importing the V0.1.6 script (which itself imports
the V0.1.5 script) by path, never copying geometry/circuit/solver code:

  * identical geometry/circuits from ``scripts/run_femm_ac_multilayer.py``:
    four identical copper foils 10 mm x 0.5 mm, 0.2 mm gaps, 30 mm x 20 mm air box,
    A = 0 outer boundary, depth 1 m, rho = 1.724e-8 ohm*m, 20 degC; four independent
    series circuits, +-0.5 A peak per layer, block [+, +, -, -] and interleaved
    [+, -, +, -];
  * the same FEMM material/block/boundary/solver setup and per-case readout as
    V0.1.5/V0.1.6 (``v016.simulate_multilayer_case`` /
    ``v016.build_v016_case_record`` unchanged; only the per-case copper/air mesh
    sizes and the base frequency 400 kHz are new);
  * three copper block mesh levels coarse -> fine at 400 kHz for BOTH topologies
    (0.035 / 0.020 / 0.012 mm, chosen against the 400 kHz skin depth
    delta ~= 104.5 um: ~t/3, ~t/5, ~t/9; 0.020 mm reproduces the V0.1.5 400 kHz
    fine case);
  * an air-mesh sensitivity pair at the finest copper level (0.012 mm): 0.25 mm
    standard vs 0.50 mm coarse air mesh, same copper mesh/topology/frequency;
  * pre-registered convergence / sensitivity thresholds fixed in code before
    inspecting V0.1.7 results (1.5% total F_R, 2.0% max per-layer R_ac,k, 1.5%
    air-mesh total F_R, 2.0% air-mesh per-layer);
  * per-level nodes/elements, per-layer and total complex V/I, losses, F_R,
    KCL / block-KCL / power residuals, timing, mesh-growth ratios, finest-two
    relative changes, and a same-basis Dowell 1-D comparison recomputed at 400 kHz;
  * a read-only reproducibility check against the delivered V0.1.5 artifact
    (SHA-256 before/after + overlapped 400 kHz 0.020 mm cases);
  * case-phase time box 285 s (< 5 min); FEMM cross-process lock wait is tracked
    separately.  Failures/timeouts/OOM are recorded honestly with completed cases kept.

Honesty boundaries
------------------
* Bounded L2 FEMM 2-D planar AC research probe only: NOT a production AC adapter,
  NOT surrogate training data, NOT a 3-D model, and NOT_RELEASED for hardware.
* No core, winding window, vias/leads/terminations/end effects, dielectric loss or
  thermal model; the A = 0 air-box boundary closes the return flux through air, so
  absolute F_R differs from infinite-width 1-D Dowell by construction (reported,
  not gated).
* Raw ``.fem`` / ``.ans`` files are staged under
  ``D:\\Temp\\19863\\opencode\\femm_ac_multilayer_400k_tmp\\``, hashed (SHA-256)
  with sizes, then deleted; the compact cleanup manifest is kept and the temp
  directory must not exist after the run.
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
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.analytical.conductor import skin_depth  # noqa: E402
from planarmag.core.io import sha256_file, write_json, write_text  # noqa: E402
from planarmag.solvers.femm.ac_probe import FemmAcProbeError, _md_cell  # noqa: E402
from planarmag.solvers.femm.adapter import FemmSession, femm_environment  # noqa: E402

_V015_SCRIPT_PATH = ROOT / "scripts" / "run_femm_ac_multilayer.py"
_V016_SCRIPT_PATH = ROOT / "scripts" / "run_femm_ac_multilayer_mesh_v016.py"
_V016_MODULE_NAME = "_pmdos_run_femm_ac_multilayer_mesh_v016"


def _load_v016_module():
    """Load the V0.1.6 script by path so geometry/circuit/solver/summary code is reused literally."""
    if _V016_MODULE_NAME in sys.modules:
        return sys.modules[_V016_MODULE_NAME]
    if not _V016_SCRIPT_PATH.exists():
        raise FileNotFoundError(f"V0.1.6 script not found: {_V016_SCRIPT_PATH}")
    spec = importlib.util.spec_from_file_location(_V016_MODULE_NAME, _V016_SCRIPT_PATH)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load V0.1.6 script from {_V016_SCRIPT_PATH}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[_V016_MODULE_NAME] = mod
    spec.loader.exec_module(mod)
    return mod


_v016 = _load_v016_module()
_v015 = _v016._v015

# Reused V0.1.5/V0.1.6 definitions (single source of truth for geometry / circuits / solver / analysis)
MultilayerScanConfig = _v015.MultilayerScanConfig
MultilayerMeshConfig = _v016.MultilayerMeshConfig
SIGN_PATTERNS = _v015.SIGN_PATTERNS
TOPOLOGIES = _v015.TOPOLOGIES
CIRCUIT_NAMES = _v015.CIRCUIT_NAMES
CURRENT_DISTRIBUTION_NOTE = _v015.CURRENT_DISTRIBUTION_NOTE
TOTAL_RESISTANCE_DEFINITION = _v015.TOTAL_RESISTANCE_DEFINITION
DOWELL_CURRENT_MAPPING = _v015.DOWELL_CURRENT_MAPPING
COMPLEX_VI_DEFINITION = _v016.COMPLEX_VI_DEFINITION
REL_CHANGE_CONVENTIONS = _v016.REL_CHANGE_CONVENTIONS
CONVERGENCE_RULE = _v016.CONVERGENCE_RULE
AIR_MESH_RULE = _v016.AIR_MESH_RULE
layer_centers_mm = _v015.layer_centers_mm
layer_currents_peak = _v015.layer_currents_peak
dowell_reference = _v016.dowell_reference
evaluate_copper_convergence = _v016.evaluate_copper_convergence
evaluate_air_mesh_sensitivity = _v016.evaluate_air_mesh_sensitivity
build_v015_reproducibility = _v016.build_v015_reproducibility
cfg_for_entry = _v016.cfg_for_entry
simulate_multilayer_case = _v015.simulate_multilayer_case
build_v016_case_record = _v016.build_v016_case_record
failed_v016_case_record = _v016.failed_v016_case_record
_collect_manifest_robust = _v015._collect_manifest_robust
_cleanup_run_dir = _v015._cleanup_run_dir

SCHEMA_VERSION = "1.0"
STUDY_ID = "femm_ac_multilayer_mesh_400k_v017"
KIND = "multilevel_copper_mesh_convergence_and_air_mesh_sensitivity_femm_2d_planar_ac_multilayer_foil_400khz"
STATUS_VERIFIED = "VERIFIED_LIVE_AC"
STATUS_FAILED = "FAILED"
STATUS_UNVERIFIED = "UNVERIFIED"
ALLOWED_STATUSES = (STATUS_VERIFIED, STATUS_FAILED, STATUS_UNVERIFIED)

ARTIFACT_DIR = ROOT / "artifacts" / "data_factory" / "femm_ac_probe"
DEFAULT_OUT = ARTIFACT_DIR / "multilayer_mesh_400k_v017.json"
DEFAULT_MD = ARTIFACT_DIR / "multilayer_mesh_400k_v017.md"
V015_ARTIFACT = ARTIFACT_DIR / "multilayer_scan_v015.json"
DEFAULT_TEMP_ROOT = Path(r"D:\Temp\19863\opencode\femm_ac_multilayer_400k_tmp")
MAX_JSON_BYTES = 300 * 1024

# ---------------------------------------------------------------------------
# Pre-registered criteria (fixed in code / JSON before inspecting V0.1.7 results)
# ---------------------------------------------------------------------------
FREQUENCY_KHZ = 400.0
COPPER_MESH_LEVELS_MM: tuple[float, ...] = (0.035, 0.020, 0.012)
AIR_MESH_STANDARD_MM = 0.25
AIR_MESH_COARSE_MM = 0.50
CONVERGENCE_TOL_REL = 0.015       # 1.5% on total F_R, finest two copper levels
PER_LAYER_TOL_REL = 0.020         # 2.0% on max per-layer R_ac,k/R_dc_layer, finest two copper levels
AIR_MESH_TOL_REL = 0.015          # 1.5% on total F_R, coarse air mesh vs standard air mesh at finest copper level
AIR_PER_LAYER_TOL_REL = 0.020     # 2.0% on max per-layer R_ac,k for the air-mesh pair
CASE_TIME_BUDGET_S = 285.0        # case-phase time box (< 5 min); FEMM lock wait is tracked separately
V015_REPRO_TOL_REL = 1e-3         # 0.1% reproducibility sanity tolerance vs the V0.1.5 artifact
MESH_CHOICE_NOTE = (
    "400 kHz copper skin depth delta = sqrt(rho/(pi*f*mu0*mu_r)) ~= 104.5 um; copper mesh levels "
    "0.035 / 0.020 / 0.012 mm give ~t/3, ~t/5, ~t/9 elements per foil thickness (~3.0 / 5.2 / 8.7 "
    "elements per delta); 0.020 mm matches the V0.1.5 400 kHz fine-mesh reference case"
)

HYPOTHESIS_400K = (
    "Working hypothesis (not independently verified here): in the open, core-less 2-D geometry the return flux can "
    "spread around the foil edges, so the tangential field between layers is weaker than the 1-D closed-window MMF "
    "assumed by Dowell; finite-width edge crowding adds loss but appears not to close the gap. V0.1.7 tests whether "
    "the V0.1.5/V0.1.6 'FEMM absolute F_R below Dowell' observation at 400 kHz survives copper-mesh refinement and a "
    "coarser air mesh: if the finest-two F_R change is within the pre-registered 1.5% and the air-mesh change within "
    "1.5%, the offset cannot be attributed to the tested mesh resolution. Confirming the cause still needs B/H field "
    "sampling or a core-included model; this probe does not measure the field distribution."
)
BOUNDARY_400K = (
    "Absolute FEMM-vs-Dowell F_R offsets reflect different boundary conditions/geometry assumptions (2-D open "
    "core-less box with A = 0 outer boundary vs infinite-width 1-D closed-window Dowell) and are not a validation "
    "of either model against experiment. Convergence is demonstrated only for this 4-layer, 10 x 0.5 mm foil stack "
    "at 400 kHz and the mesh ranges recorded here, with an analytic R_dc reference and a single air-mesh coarsening "
    "check; it is not a universal FEMM accuracy guarantee and does not extend to 100 kHz or other frequencies."
)


def _finite_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


# ---------------------------------------------------------------------------
# Pure helpers: 400 kHz config / plan / case records / summary
# ---------------------------------------------------------------------------


def make_v015_base_400khz() -> MultilayerScanConfig:
    """V0.1.5 base config unchanged except primary frequency = 400 kHz (geometry/circuits identical)."""
    return replace(
        MultilayerScanConfig(),
        frequencies_khz=(FREQUENCY_KHZ,),
        primary_frequency_khz=FREQUENCY_KHZ,
    )


def make_400k_config(
    *,
    mesh_copper_levels_mm: Sequence[float] = COPPER_MESH_LEVELS_MM,
    mesh_air_mm: float = AIR_MESH_STANDARD_MM,
    mesh_air_coarse_mm: float = AIR_MESH_COARSE_MM,
    convergence_tol_rel: float = CONVERGENCE_TOL_REL,
    per_layer_tol_rel: float = PER_LAYER_TOL_REL,
    air_mesh_tol_rel: float = AIR_MESH_TOL_REL,
    air_per_layer_tol_rel: float = AIR_PER_LAYER_TOL_REL,
    case_time_budget_s: float | None = CASE_TIME_BUDGET_S,
) -> MultilayerMeshConfig:
    """Build the V0.1.6-style mesh-study config with the base frequency switched to 400 kHz."""
    base = make_v015_base_400khz()
    return MultilayerMeshConfig(
        base=base,
        mesh_copper_levels_mm=tuple(float(v) for v in mesh_copper_levels_mm),
        mesh_air_mm=float(mesh_air_mm),
        mesh_air_coarse_mm=float(mesh_air_coarse_mm),
        include_400khz=False,
        convergence_tol_rel=float(convergence_tol_rel),
        per_layer_tol_rel=float(per_layer_tol_rel),
        air_mesh_tol_rel=float(air_mesh_tol_rel),
        air_per_layer_tol_rel=float(air_per_layer_tol_rel),
        case_time_budget_s=case_time_budget_s,
    )


def plan_mesh_cases(config: MultilayerMeshConfig) -> list[dict[str, Any]]:
    """Plan the 400 kHz cases: copper levels coarse->fine (block, interleaved), then air-mesh checks."""
    pf = float(config.primary_frequency_khz)
    if abs(pf - FREQUENCY_KHZ) > 1e-9:
        raise ValueError(f"V0.1.7 study fixes 400 kHz, got primary_frequency_khz={pf!r}")
    plan = _v016.plan_mesh_cases(config)
    for entry in plan:
        if abs(float(entry["frequency_khz"]) - FREQUENCY_KHZ) > 1e-9:
            raise ValueError(f"unexpected frequency in V0.1.7 plan: {entry['frequency_khz']!r}")
    return plan


def case_id_for(topology: str, copper_mm: float, air_mm: float, thickness_mm: float = 0.5) -> str:
    return _v016.case_id_for(topology, thickness_mm, FREQUENCY_KHZ, copper_mm, air_mm)


def dowell_reference_400k(config: MultilayerMeshConfig, topology: str) -> dict[str, Any]:
    """Same-basis 1-D Dowell reference recomputed at 400 kHz (delegates to V0.1.5 engine via V0.1.6)."""
    return dowell_reference(config.base, topology, FREQUENCY_KHZ * 1e3)


def skin_depth_config(config: MultilayerMeshConfig) -> dict[str, float]:
    delta = skin_depth(FREQUENCY_KHZ * 1e3, config.base.rho_ohm_m, config.base.mu_r)
    return {
        "frequency_hz": FREQUENCY_KHZ * 1e3,
        "skin_depth_m": float(delta),
        "skin_depth_um": float(delta * 1e6),
        "penetration_ratio_delta": float(config.base.thickness_m / delta),
        "elements_per_skin_depth_by_copper_mesh_mm": {
            f"{float(cu):g}": float(delta * 1e3 / float(cu)) for cu in config.mesh_copper_levels_mm
        },
    }


def summarize_400k_study(
    cases: Sequence[Mapping[str, Any]],
    plan: Sequence[Mapping[str, Any]],
    config: MultilayerMeshConfig,
    *,
    raw_cleanup: Mapping[str, Any] | None = None,
    limitations: Sequence[str] | None = None,
    v015_reproducibility: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Aggregate V0.1.7 results with the V0.1.6 pure summary logic + 400 kHz-specific interpretation (pure)."""
    summary = _v016.summarize_study(
        cases,
        plan,
        config,
        raw_cleanup=raw_cleanup,
        limitations=limitations,
        v015_reproducibility=v015_reproducibility,
    )
    summary["frequency_khz"] = float(config.primary_frequency_khz)
    summary["skin_depth_reference"] = skin_depth_config(config)
    summary["interpretation"]["hypothesis_not_independently_verified"] = HYPOTHESIS_400K
    summary["interpretation"]["boundary"] = BOUNDARY_400K
    return summary


def _api_contract() -> list[dict[str, str]]:
    return [
        {"call": "reuse scripts/run_femm_ac_multilayer_mesh_v016.py (V0.1.6) + scripts/run_femm_ac_multilayer.py (V0.1.5)", "purpose": "identical 4-layer geometry, materials, circuits, boundary, solver, readout and summary logic; V0.1.7 changes only the base frequency (400 kHz), study ids and report"},
        {"call": "femm.newdocument(0); femm.mi_probdef(400e3, 'millimeters', 'planar', precision, depth_mm=1000, minangle=30, acsolver=0)", "purpose": "planar time-harmonic AC magnetics problem at 400 kHz"},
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
    sd = skin_depth_config(cfg)
    return [
        "2-D planar extrusion (depth = %.3f m) of a 4-layer foil stack at %.0f kHz; no 3-D terminations, vias, leads, core window or end effects."
        % (c.depth_m, FREQUENCY_KHZ),
        "Layers are separated by %.2f mm vacuum/air gaps and surrounded by air; the no-core return flux closes through air and the A = 0 outer box, so the 1-D closed-window MMF boundary conditions assumed by Dowell are only approximated."
        % c.layer_gap_mm,
        "Finite foil width %.1f mm x thickness %.2f mm in a %g mm x %g mm core-less air box: 2-D finite-width edge crowding and open-window return flux both differ from infinite-width 1-D Dowell, so absolute F_R values are not expected to match 1-D; layer-order direction and relative benefit are the primary comparison."
        % (c.width_mm, c.thickness_mm, 2 * c.box_half_x_mm, 2 * c.box_half_y_mm),
        "Each layer is an independent series circuit with a prescribed real peak current (+-%.2f A/layer); per-layer terminal real power and per-layer Joule loss can differ because mutual fields transfer real power between layers, while only their sum satisfies the total power identity."
        % c.current_per_layer_peak_a,
        "400 kHz skin depth delta = %.2f um (thickness/delta = %.3f). Copper mesh levels %s mm (coarse -> fine) are the maximum copper block element sizes handed to FEMM automesh; FEMM adapts locally so node/element growth is not a uniform h-refinement ratio. Convergence is judged only on the finest two copper levels against pre-registered thresholds %.1f%% (total F_R) and %.1f%% (max per-layer R_ac,k), with no Richardson extrapolation or GCI."
        % (sd["skin_depth_um"], sd["penetration_ratio_delta"], levels_txt, cfg.convergence_tol_rel * 100.0, cfg.per_layer_tol_rel * 100.0),
        "Air-mesh sensitivity is a single coarsening step (%.2f mm standard vs %.2f mm coarse) at the finest copper level %.3f mm only; it is not a full air-mesh convergence study and says nothing about the outer-boundary truncation (30 mm x 20 mm A = 0 box) or air-mesh refinement beyond 0.25 mm."
        % (cfg.mesh_air_mm, cfg.mesh_air_coarse_mm, cfg.air_check_copper_mm),
        "Copper rho is fixed at the 20 degC constant 1.724e-8 ohm*m and R_dc = rho*depth/(w*t) is the analytic 0 Hz value; no separate FEMM 0 Hz anchor is solved per level and no temperature rise, thermal coupling, dielectric loss, core loss or hysteresis is modeled.",
        "Only single-frequency time-harmonic solves at %.0f kHz are included; no harmonics, no transient and no experimental validation are included. This study does not re-solve 100 kHz (see V0.1.6 multilayer_mesh_v016.json) and covers only this 4-layer 10 x 0.5 mm foil stack."
        % FREQUENCY_KHZ,
        "L2_FEMM_2D_AC bounded research probe for 400 kHz mesh convergence and Dowell trend comparison only: NOT a production AC adapter, NOT surrogate training data, NOT 3-D, and NOT_RELEASED for hardware.",
        "Raw .fem/.ans files were hashed (SHA-256) and deleted after the run under the dedicated 400 kHz temp root; only the cleanup manifest is kept, so re-inspection requires a script rerun.",
    ]


# ---------------------------------------------------------------------------
# Real FEMM driver (reuses V0.1.6/V0.1.5 case simulation unchanged)
# ---------------------------------------------------------------------------


def run_400k_study(
    config: MultilayerMeshConfig | None = None,
    *,
    out_path: str | Path = DEFAULT_OUT,
    md_path: str | Path = DEFAULT_MD,
    temp_root: str | Path = DEFAULT_TEMP_ROOT,
    write_artifacts: bool = True,
    v015_path: str | Path = V015_ARTIFACT,
) -> dict[str, Any]:
    """Run the bounded real-FEMM V0.1.7 400 kHz mesh study, clean raw files and optionally write JSON + MD."""
    cfg = config or make_400k_config()
    started = datetime.now(timezone.utc)
    t_all = time.perf_counter()
    out_file, md_file = Path(out_path), Path(md_path)
    tmp_root = Path(temp_root)
    if not str(tmp_root).isascii():
        raise ValueError(f"temp_root must be an ASCII path for FEMM, got {tmp_root}")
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
    v016_script_sha = sha256_file(_V016_SCRIPT_PATH) if _V016_SCRIPT_PATH.exists() else None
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
        k = _v016._key(str(entry["topology"]), float(entry["frequency_khz"]))
        if k not in dowell_refs:
            dowell_refs[k] = dowell_reference(cfg.base, str(entry["topology"]), float(entry["frequency_hz"]))

    meta: dict[str, Any] = {
        "timestamps_utc": {"started": started.isoformat(), "finished": None, "elapsed_s": None},
        "solver": {
            "name": "FEMM 4.2 22Oct2023 (fkern magnetics, time-harmonic planar)",
            "interface": "pyfemm mi_*/mo_* API inside one planarmag.solvers.femm.adapter.FemmSession (built-in cross-process lock + ASCII staging)",
            "femm_environment": env,
            "pyfemm_version": pyfemm_version,
            "tier_tag": "L2_FEMM_2D_AC_MULTILAYER_MESH_400K_PROBE",
            "model_scope": "2-D planar time-harmonic magnetics with eddy currents at 400 kHz; four isolated solid copper foils in four independent series circuits; copper-mesh levels and one air-mesh coarsening step",
        },
        "reused_from": {
            "v015_script": "scripts/run_femm_ac_multilayer.py",
            "v015_script_sha256": v015_script_sha,
            "v016_script": "scripts/run_femm_ac_multilayer_mesh_v016.py",
            "v016_script_sha256": v016_script_sha,
            "v017_script": "scripts/run_femm_ac_multilayer_mesh_400k_v017.py",
            "v017_script_sha256": self_script_sha,
            "note": "V0.1.7 imports the V0.1.6 script by path (which imports V0.1.5 by path) and calls its simulate_multilayer_case/cfg_for_entry/build_v016_case_record/summarize_study unchanged; only the base frequency (400 kHz), study ids and report are new",
        },
        "model": {
            "settings": cfg.to_metadata(),
            "frequency_khz": float(FREQUENCY_KHZ),
            "skin_depth_reference": skin_depth_config(cfg),
            "mesh_choice_note": MESH_CHOICE_NOTE,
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
                "frequency_domain": "single-frequency time-harmonic (eddy currents in copper) at 400 kHz",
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
                "note": "thresholds are pre-registered constants in the V0.1.7 script/JSON before inspecting V0.1.7 results: total F_R 1.5%, per-layer R_ac,k 2%, air-mesh total F_R 1.5%, air-mesh per-layer 2%",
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
            "plan_order": "400 kHz copper mesh levels coarse->fine (block, interleaved per level), then air-mesh check cases (0.50 mm) for both topologies at the finest copper level 0.012 mm",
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
                "all 8 planned 400 kHz cases (3 copper levels x 2 topologies + air-mesh checks at the finest copper level) "
                "solved in real FEMM, every recorded case passed its gating post-checks, both topologies met the "
                "pre-registered copper-mesh convergence criteria (mesh refinement effective + finest-two total F_R and "
                "per-layer R_ac,k within threshold), the air-mesh one-level check stayed within threshold, raw-file "
                "cleanup completed and the temp dir does not exist, and the V0.1.5 400 kHz 0.020 mm overlap reproduced "
                "with the V0.1.5 artifact unchanged"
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
        "policy": "raw .fem/.ans written under the dedicated ASCII 400 kHz temp dir, hashed (SHA-256) and size-recorded per case, then deleted; only this manifest is kept",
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

    # ---- V0.1.5 read-only reproducibility (overlapping 400 kHz 0.020 mm fine cases) ----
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
    v015_repro["note"] = (
        "sanity check: V0.1.7 cases overlapping V0.1.5 (block/interleaved at 400 kHz, copper 0.020 mm, air 0.25 mm) "
        "should reproduce the delivered V0.1.5 400 kHz fine-mesh numbers and mesh counts; the V0.1.5 artifact is "
        "opened read-only and its SHA-256 is compared before/after the run"
    )
    meta["v015_reproducibility"] = v015_repro

    # ---- summary / status ----
    limitations = _limitations(cfg)
    summary = summarize_400k_study(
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
    }
    if not env.get("available"):
        status = STATUS_UNVERIFIED
        rationale = "No real FEMM AC run was possible (environment unavailable); only failure evidence is recorded, no study numbers are claimed."
    else:
        status = _v016.classify_status(cases, plan, environment_available=True, live_error=session_error, extra_checks=extra_checks)
        if status == STATUS_VERIFIED:
            parts = []
            conv = summary["copper_mesh_convergence"]["by_key"]
            air = summary["air_mesh_sensitivity"]["by_key"]
            checks_max = summary["checks"]
            for topo in TOPOLOGIES:
                key = _v016._key(topo, 400.0)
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
                f"Real FEMM 4.2 planar AC magnetics solved {summary['cases_solved']}/{len(plan)} planned 400 kHz case(s); every recorded "
                f"case passed its gating checks (max current residual {checks_max['max_current_residual_rel']:.2e}, max block-current "
                f"residual {checks_max['max_block_current_residual_rel']:.2e}, max power identity residual "
                f"{checks_max['max_power_identity_total_rel']:.2e}). Copper-mesh convergence at 400 kHz (pre-registered {cfg.convergence_tol_rel * 100:g}% "
                f"total F_R / {cfg.per_layer_tol_rel * 100:g}% per-layer) and air-mesh sensitivity ({cfg.air_mesh_tol_rel * 100:g}% / "
                f"{cfg.air_per_layer_tol_rel * 100:g}%) passed: " + " | ".join(parts) + f". Topology trend: {trend_txt}. "
                f"V0.1.5 400 kHz 0.020 mm overlap reproduced (max abs rel diff {v015_repro.get('max_abs_rel_diff')}); V0.1.5 artifact unchanged="
                f"{v015_repro.get('unchanged')}. VERIFIED_LIVE_AC covers only this bounded 2-D 4-layer 400 kHz mesh study."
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
                reasons.append("V0.1.5 400 kHz 0.020 mm overlap not reproduced within tolerance")
            if not extra_checks["v015_artifact_unchanged"]:
                reasons.append("V0.1.5 artifact hash changed or missing")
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
    """Compact human-readable 400 kHz summary generated strictly from the result dictionary."""
    meta = result["metadata"]
    summary = result["summary"]
    cases = result["cases"]
    raw = result["raw_cleanup"]
    model = meta["model"]
    settings = model["settings"]
    base = settings["base_v015_settings"]
    geometry = model["geometry"]
    circuits = model["circuits"]
    timings = result.get("timings_s", {})
    crit = model["convergence_criteria"]
    sd = model["skin_depth_reference"]
    lines: list[str] = []
    lines.append("# FEMM 2-D 交流 4 层箔：400 kHz 铜网格 3 档收敛与空气网格敏感性（V0.1.7）")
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
        "- 物理口径：2-D planar 时谐磁问题（`newdocument(0)` + `mi_*`/`mo_*`），含涡流；仅是这组 4 层堆叠探针模型在 400 kHz 的实测网格研究，"
        "不是生产 AC 适配器，不是 3-D，也不是硬件发布（NOT_RELEASED）"
    )
    lines.append(
        "- 复用：几何/电路/求解/读数代码直接 import 自 `scripts/run_femm_ac_multilayer_mesh_v016.py`（再 import `scripts/run_femm_ac_multilayer.py`），"
        f"V0.1.5 脚本 SHA-256 `{meta['reused_from']['v015_script_sha256']}`，V0.1.6 脚本 SHA-256 `{meta['reused_from']['v016_script_sha256']}`"
    )
    if json_path is not None:
        lines.append(f"- 数据：`{Path(json_path).name}`（同目录），本文件由其自动生成")
    lines.append("")
    lines.append("## 模型与电路（复用 V0.1.5/V0.1.6 定义，仅频率改为 400 kHz）")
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
        f"- 频率与趋肤深度：f = **{model['frequency_khz']:g} kHz**；δ = {sd['skin_depth_um']:.2f} µm；t/δ = {sd['penetration_ratio_delta']:.3f}"
    )
    lines.append(
        f"- 网格扫描：铜网格 {', '.join(f'{v:g}' for v in settings['mesh_copper_levels_mm'])} mm（粗→细，3 档）；"
        f"空气网格标准 {settings['air_mesh_standard_mm']:g} mm，粗档 {settings['air_mesh_coarse_mm']:g} mm 仅用于最细铜网格 {settings['air_mesh_check_copper_level_mm']:g} mm 档的一档检查；"
        f"precision = {base['precision']:g}，min_angle = {base['min_angle_deg']:g}°，acsolver = {base['acsolver']}"
    )
    lines.append(f"- 铜网格档位选取：{model['mesh_choice_note']}")
    lines.append(f"- 电阻/功率口径：{circuits['total_resistance_and_dc_reference']}")
    lines.append(f"- 总复 V/I 口径：{circuits['complex_vi_definition']}")
    lines.append("")
    lines.append("## 预注册判据（求解前固定，写入 JSON）")
    lines.append("")
    lines.append(
        f"- 铜网格收敛（400 kHz）：最细两档总 F_R 相对变化 ≤ **{crit['convergence_tol_rel_total_f_r'] * 100:g}%**，"
        f"逐层 R_ac,k 最大相对变化 ≤ **{crit['per_layer_tol_rel_r_ac_k'] * 100:g}%**；且所有计划档位已记录/求解/通过校验，"
        "相邻粗→细档节点数与单元数严格增加（mesh_refinement_effective）"
    )
    lines.append(
        f"- 空气网格敏感性（最细铜网格 {settings['air_mesh_check_copper_level_mm']:g} mm，{settings['air_mesh_standard_mm']:g} vs {settings['air_mesh_coarse_mm']:g} mm）："
        f"总 F_R 相对变化 ≤ **{crit['air_mesh_tol_rel_total_f_r'] * 100:g}%**，逐层最大相对变化 ≤ **{crit['air_per_layer_tol_rel_r_ac_k'] * 100:g}%**，两档均需通过校验"
    )
    lines.append(f"- 规则：{crit['rel_change_conventions']}")
    lines.append("")
    lines.append("## 真实 FEMM 求解结果（逐 case，400 kHz）")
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
    lines.append("## 铜网格 3 档收敛（400 kHz，总 F_R / R_ac,total 与逐层 R_ac,k）")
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
        f"- 预注册阈值：总 F_R {summary['thresholds']['convergence_tol_rel_total_f_r'] * 100:g}%，"
        f"逐层 R_ac,k {summary['thresholds']['per_layer_tol_rel_r_ac_k'] * 100:g}%；δ = {sd['skin_depth_um']:.2f} µm"
    )
    lines.append(
        f"- 必需层序（400 kHz）全部收敛：`{summary['copper_mesh_convergence']['all_required_converged']}`；"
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
    lines.append("## 空气网格一档敏感性（最细铜网格 0.012 mm 档，0.25 mm vs 0.50 mm，400 kHz）")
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
    lines.append("## 与 Dowell 1-D 同口径对照（400 kHz 重算，每档）及层序趋势")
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
        f"- **观测（本探针实测）**：400 kHz 铜网格收敛 = `{obs['copper_mesh_converged_required']}`；"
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
    lines.append("## 与 V0.1.5 400 kHz 0.020 mm 档重叠复现（只读核对）")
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
        lines.append("| V0.1.7 case | V0.1.5 case | 铜/空气 (mm) | V0.1.7 F_R | V0.1.5 F_R | F_R 相对差 | 节点一致 | 单元一致 |")
        lines.append("|---|---|---|---:|---:|---:|---|---|")
        for p in v015r.get("overlap_pairs", []):
            lines.append(
                f"| {p['v016_case_id']} | {p['v015_case_id']} | {p['mesh_copper_mm']:g}/{p['mesh_air_mm']:g} | "
                f"{p['v016_f_r_total']:.6f} | {p['v015_f_r_total']:.6f} | {_fmt_pct(p['rel_diff_f_r_total'])} | "
                f"{p['nodes_equal']} | {p['elements_equal']} |"
            )
    else:
        lines.append(f"- V0.1.5 400 kHz 0.020 mm 重叠复现不可用：{_md_cell(v015r.get('reason', '—'))}")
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
        ("required 400 kHz copper mesh converged (pre-registered)", str(summary["copper_mesh_convergence"]["all_required_converged"]), "True"),
        ("required air mesh within threshold (pre-registered)", str(summary["air_mesh_sensitivity"]["all_required_within_threshold"]), "True"),
        ("V0.1.5 400 kHz 0.020 mm overlap reproduced (read-only)", str(v015r.get("within_tolerance")), "True"),
        ("V0.1.5 artifact unchanged (SHA-256 before==after)", str(v015r.get("unchanged")), "True"),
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
        description="Run the bounded real-FEMM 2-D AC 4-layer foil 400 kHz copper-mesh convergence + air-mesh sensitivity study (V0.1.7)."
    )
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--md", default=str(DEFAULT_MD))
    parser.add_argument("--temp-root", default=str(DEFAULT_TEMP_ROOT))
    parser.add_argument("--copper-levels-mm", default="0.035,0.020,0.012")
    parser.add_argument("--air-mm", type=float, default=AIR_MESH_STANDARD_MM)
    parser.add_argument("--air-coarse-mm", type=float, default=AIR_MESH_COARSE_MM)
    parser.add_argument("--case-time-budget-s", type=float, default=CASE_TIME_BUDGET_S)
    parser.add_argument("--no-write", action="store_true", help="run without writing JSON/MD artifacts (for testing)")
    args = parser.parse_args(argv)
    levels = tuple(float(x) for x in args.copper_levels_mm.split(",") if x.strip())
    cfg = make_400k_config(
        mesh_copper_levels_mm=levels,
        mesh_air_mm=float(args.air_mm),
        mesh_air_coarse_mm=float(args.air_coarse_mm),
        case_time_budget_s=None if args.case_time_budget_s is None or args.case_time_budget_s <= 0 else float(args.case_time_budget_s),
    )
    result = run_400k_study(
        cfg,
        out_path=args.out,
        md_path=args.md,
        temp_root=args.temp_root,
        write_artifacts=not args.no_write,
    )
    summary = {
        "status": result["status"],
        "cases": len(result["cases"]),
        "solved": result["summary"]["cases_solved"],
        "passed": result["summary"]["cases_passed_checks"],
        "errors": result["errors"],
        "raw_files_deleted": result["raw_cleanup"].get("all_deleted"),
        "raw_total_bytes": result["raw_cleanup"].get("total_bytes"),
        "temp_dir_exists_after_cleanup": result["raw_cleanup"].get("temp_dir_exists_after_cleanup"),
        "json": result["artifacts_written"].get("json"),
    }
    print(json.dumps(summary, ensure_ascii=False))
    return 0 if result["status"] == STATUS_VERIFIED else 1


if __name__ == "__main__":  # pragma: no cover - CLI entry
    raise SystemExit(main())
