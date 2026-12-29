#!/usr/bin/env python
"""Maxwell 3D 2via coupon REAL DC Conduction anchor (V0.1.8, opt-in, single attempt).

Purpose
-------
V0.1.7 produced a *quasi-DC* 100 Hz/1 kHz EddyCurrent anchor (UNVERIFIED_LIVE, not a
certified R_dc).  This script performs ONE real, non-graphical Ansys Maxwell 3D
**DC Conduction** solve on the same simplified 2via double-layer copper coupon
(12 x 3 x 0.035 mm top/bottom strips + two plated via barrels d=0.3 mm / 25 um /
1.6 mm, sigma = 58 MS/m, 1 A, coarse mesh 0.20 mm / max 150k elements, cores=2) to
obtain a real DC resistance ``R_dc = P_ohmic / I^2`` (I = 1 A, steady conduction).

Default behaviour (without ``--execute``)
-----------------------------------------
Validate the SI configuration, build the DC Conduction dry-run plan JSON and print it
to stdout.  It never imports ``ansys.aedt.core``, never starts AEDT, never creates a
working directory or artifact and never writes files.

``--execute``
-------------
* Pre-flight gates (before any AEDT launch): PyAEDT 1.9.x distribution present,
  ``ansysedt.exe`` 2026.1 present, available physical memory >= 5.0 GiB
  (GlobalMemoryStatusEx), and NO pre-existing ``ansysedt.exe`` /
  ``MAXWELLCOMENGINE.exe`` / ``3dedy.exe`` process.  A failed gate records
  ``BLOCKED`` truthfully and does NOT launch AEDT.
* One managed child process with a hard wall-clock timebox (total <= 700 s, case
  timebox <= 600 s, cleanup reserve 15 s).  Timeout/exception cleanup is handled
  ONLY by the script's managed child logic and only kills PIDs absent from the
  pre-spawn snapshot.
* Temp project/results go ONLY to ``D:\\Temp\\19863\\opencode\\v018_maxwell_dc_tmp``.
  After the child exits, the parent hashes every remaining file (relative path, size,
  SHA-256) into a sanitized cleanup manifest, deletes the directory and confirms it
  no longer exists.
* Outputs: ``artifacts/maxwell_via3d_dc_v018/via3d_dc_summary.json`` (< 300 KB) and
  ``via3d_dc_summary.md``.

Status vocabulary (strict)
--------------------------
* ``VERIFIED_LIVE_DC`` - a real Maxwell 3D DC Conduction solve completed
  (``analyze`` returned True, ``setup.is_solved`` True, runtime solution type is DC
  Conduction, normal completion, adaptive passes + energy posterior, mesh statistics,
  raw Ohmic loss extracted, R_dc = P/I^2 finite positive, voltage/current/power and
  source cross-checks pass, cleanup/process/old-artifact gates pass).  Scope is
  ONLY this simplified coupon on a single coarse mesh; it is NOT a full transformer,
  NOT a multi-level mesh-convergence benchmark and NOT a manufacturing release.
* ``UNVERIFIED_LIVE`` - real DC Conduction solve completed but at least one required
  post-check failed/missing.
* ``FAILED`` - live attempt failed (launch/build/analyze/timebox/memory/error) or the
  runtime solver was not DC Conduction.  Never falls back to EddyCurrent.
* ``BLOCKED`` - pre-flight gate or installed DC Conduction API check failed before a
  solve was attempted (no fabricated result).
* ``UNVERIFIED_DRY_RUN_NOT_EXECUTED`` - dry-run JSON only.

Hardware remains ``NOT_RELEASED``.

CLI
---
``python scripts/run_maxwell_via_dc_v018.py``
    dry-run JSON to stdout (no writes, no AEDT).
``python scripts/run_maxwell_via_dc_v018.py --execute``
    single budgeted live DC Conduction attempt.
``python scripts/run_maxwell_via_dc_v018.py --validate-only <summary.json>``
    independent read-only consistency validator for an existing summary.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import importlib.metadata
import importlib.util
import json
import math
import os
import platform
import re
import signal
import subprocess
import sys
import time
import traceback
from dataclasses import dataclass, field, fields
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))


def _load_script_module(module_name: str, filename: str) -> Any:
    path = ROOT / "scripts" / filename
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


# Reuse the already-tested V0.1.4..V0.1.7 helpers READ-ONLY (never modified here).
v017 = _load_script_module("pmdos_run_maxwell_via_lowfreq_v017_ref", "run_maxwell_via_lowfreq_v017.py")
via_validation = v017.via_validation
via_live = v017.via_live

from planarmag.solvers.maxwell import adapter as _adapter  # noqa: E402
from planarmag.solvers.maxwell import via3d_runner as _runner  # noqa: E402
from planarmag.solvers.maxwell.live_benchmark import parse_adaptive_passes, parse_mesh_stats  # noqa: E402
from planarmag.solvers.maxwell.via3d_runner import (  # noqa: E402
    HARDWARE_RELEASE_STATUS,
    MESH_OP_NAME,
    MODEL_SCOPE,
    TERMINAL_IN_NAME,
    TERMINAL_OUT_NAME,
    TOP_COPPER_NAME,
    Via3DConfig,
)
from planarmag.solvers.maxwell.via_anchor_plan import (  # noqa: E402
    ViaAnchorPlanConfig,
    ladder_dc_references,
    naive_dc_reference,
)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
SCHEMA_VERSION = "maxwell_via3d_dc_v018_v1"
DRY_RUN_SCHEMA_VERSION = "maxwell_via3d_dc_v018_dry_run_v1"
VALIDATOR_SCHEMA_VERSION = "maxwell_via3d_dc_v018_validator_v1"
CHECKPOINT_SCHEMA_VERSION = "maxwell_via3d_dc_v018_checkpoint_v1"
CAMPAIGN_LABEL = "V0.1.8"
CASE_ID = "dc_1a_coarse"
SINK_NAME = "Sink_out"

DEFAULT_TEMP_ROOT = Path(r"D:\Temp\19863\opencode")
WORKDIR_NAME = "v018_maxwell_dc_tmp"
WORKDIR_PREFIX = "v018_maxwell_dc_tmp"
DEFAULT_ARTIFACT_DIR = ROOT / "artifacts" / "maxwell_via3d_dc_v018"
SUMMARY_JSON_NAME = "via3d_dc_summary.json"
SUMMARY_MD_NAME = "via3d_dc_summary.md"
MAX_SUMMARY_BYTES = 300 * 1024

STATUS_VERIFIED_LIVE_DC = "VERIFIED_LIVE_DC"
STATUS_UNVERIFIED_LIVE = "UNVERIFIED_LIVE"
STATUS_FAILED = "FAILED"
STATUS_BLOCKED = "BLOCKED"
STATUS_DRY_RUN = "UNVERIFIED_DRY_RUN"
STATUS_DRY_RUN_PLAN = "UNVERIFIED_DRY_RUN_NOT_EXECUTED"
ALLOWED_SUMMARY_STATUSES = (
    STATUS_VERIFIED_LIVE_DC,
    STATUS_UNVERIFIED_LIVE,
    STATUS_FAILED,
    STATUS_BLOCKED,
)
ALLOWED_CASE_STATUSES = ("SOLVED", "FAILED", "TIMEOUT", "NOT_RUN", "BLOCKED_PREFLIGHT")

# Raw runner status after a confirmed solve; parent post-checks decide the final status.
RUNNER_STATUS_SOLVED = v017.STATUS_UNVERIFIED_LIVE  # "UNVERIFIED_LIVE" (raw live solve only)
RUNNER_STATUS_FAILED = STATUS_FAILED
RUNNER_STATUS_BLOCKED = STATUS_BLOCKED

DEFAULT_AEDT_VERSION = "2026.1"
DEFAULT_EXPECTED_PYAEDT_VERSION = "1.9.0"
DEFAULT_TOTAL_BUDGET_S = 700.0
HARD_BUDGET_CAP_S = 700.0
DEFAULT_CASE_TIMEBOX_S = 600.0
CLEANUP_RESERVE_S = 15.0
DEFAULT_MEMORY_GATE_GB = 5.0
DEFAULT_MESH_MAX_LENGTH_MM = 0.2
DEFAULT_MESH_MAX_ELEMENTS = 150_000
DEFAULT_MAX_PASSES = 12
DEFAULT_MIN_PASSES = 1
DEFAULT_MIN_CONVERGED_PASSES = 1
DEFAULT_PERCENT_ERROR = 1.0
DEFAULT_PERCENT_REFINEMENT = 30.0
DEFAULT_CORES = 2
DEFAULT_CURRENT_A = 1.0

PLAUSIBILITY_BAND_LADDER_REL = 0.10  # +/-10 % vs improved 1-D ladder reference
PLAUSIBILITY_BAND_NAIVE_REL = 0.15  # +/-15 % vs naive 1-D segment reference
OHMIC_CROSSCHECK_REL = 0.02  # independent Ohmic-loss sources must agree within 2 %
VOLTAGE_CROSSCHECK_REL = 0.02  # independent V vs P/I must agree within 2 %

PROCESS_NAMES = ("ansysedt.exe", "MAXWELLCOMENGINE.exe", "3dedy.exe", "3dedy")
ERROR_MESSAGE_TOKENS = tuple(via_validation.ERROR_MESSAGE_TOKENS)
MEMORY_FAILURE_TOKENS = tuple(via_validation.MEMORY_FAILURE_TOKENS)

OLD_SUMMARY_RELPATHS = (
    "artifacts/maxwell_via3d/via3d_live_summary.json",
    "artifacts/maxwell_via3d_validation/via3d_validation_summary.json",
    "artifacts/maxwell_via3d_validation_v016/via3d_validation_summary.json",
    "artifacts/maxwell_via3d_validation_v016_complete/via3d_validation_summary.json",
    "artifacts/maxwell_via_anchor_plan_v016.json",
    "artifacts/maxwell_via3d_lowfreq_v017/via3d_lowfreq_summary.json",
    "artifacts/maxwell_via3d_lowfreq_v017/via3d_lowfreq_summary.md",
    "artifacts/validation/maxwell_via_validation_v016_summary.json",
)
V014_RELPATH = "artifacts/maxwell_via3d/via3d_live_summary.json"
V016_COMPLETE_RELPATH = "artifacts/maxwell_via3d_validation_v016_complete/via3d_validation_summary.json"
V017_RELPATH = "artifacts/maxwell_via3d_lowfreq_v017/via3d_lowfreq_summary.json"
ANCHOR_PLAN_RELPATH = "artifacts/maxwell_via_anchor_plan_v016.json"
PROTECTED_OLD_DIRS = (
    ROOT / "artifacts" / "maxwell_via3d",
    ROOT / "artifacts" / "maxwell_via3d_validation",
    ROOT / "artifacts" / "maxwell_via3d_validation_v016",
    ROOT / "artifacts" / "maxwell_via3d_validation_v016_complete",
    ROOT / "artifacts" / "maxwell_via3d_lowfreq_v017",
    ROOT / "artifacts" / "validation",
)

_V014_CANONICAL_NAMES = {
    "project_name": "pmdos_via3d_coupon",
    "design_name": "via3d_coupon_EC",
    "setup_name": "Setup_EC_via3d",
}
_V014_CANONICAL_SIGNATURE = "e7d8dd920e0fb08422e9a0c5963a8a962bf12c56ff317a6657c5b49da3d90815"

_RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
_IDENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_VERSION_RE = re.compile(r"^\d{4}\.\d$")
_RESERVED_MATERIALS = {"vacuum", "air", "copper"}
_NUMBER_TOKEN_RE = re.compile(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?")
_NUMBER_RE = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?"

# ---------------------------------------------------------------------------
# Static DC Conduction API baseline (checked read-only against local sources/docs)
# ---------------------------------------------------------------------------
API_BASELINE: dict[str, Any] = {
    "checked_at_utc": "2026-12-29",
    "pyaedt_version_expected": DEFAULT_EXPECTED_PYAEDT_VERSION,
    "aedt_version_expected": DEFAULT_AEDT_VERSION,
    "dc_solution_type_requested": "DC Conduction",
    "dc_solution_type_enum": "SolutionsMaxwell3D.DCConduction == 'DC Conduction' (AEDT name 'DCConduction')",
    "construction": {
        "target": "ansys.aedt.core.Maxwell3d(project, design, solution_type='DC Conduction', version='2026.1', non_graphical=True, new_desktop=True, close_on_exit=True)",
        "source": "PyAEDT 1.9.0 maxwell.py Maxwell3d.__init__; generic/constants.py SolutionsMaxwell3D; generic/aedt_constants.py Maxwell3dConstants.solution_types['DC Conduction'] -> name 'DCConduction', default_setup 58",
    },
    "setup": {
        "target": "m3d.create_setup(name=..., setup_type='DC Conduction')",
        "pyaedt_setup_names_index": 58,
        "template_keys": [
            "Enabled",
            "MeshLink",
            "MaximumPasses",
            "MinimumPasses",
            "MinimumConvergedPasses",
            "PercentRefinement",
            "SolveFieldOnly",
            "PercentError",
            "SolveMatrixAtLast",
            "UseNonLinearIterNum",
            "UseIterativeSolver",
            "RelativeResidual",
            "NonLinearResidual",
        ],
        "requested_props": [
            "MaximumPasses",
            "MinimumPasses",
            "MinimumConvergedPasses",
            "PercentError",
            "PercentRefinement",
        ],
        "not_applicable_props": [
            "Frequency",
            "HasSweepSetup",
            "add_eddy_current_sweep (EddyCurrent-only)",
            "eddy_effects_on (magnetic solvers only)",
        ],
    },
    "excitations": {
        "current": "m3d.assign_current(assignment=[top_face_id], amplitude='1A', swap_direction=False, name='I_in') -> DCConduction branch in PyAEDT 1.9.0 assign_current: props {Faces, Current, 'Point out of terminal'} (no Phase, no IsSolid)",
        "sink": "m3d.assign_sink(assignment=[bottom_face_id], name='Sink_out') -> props {Faces}; sink is the required 0 V reference/ground when only current excitations are defined",
        "not_used": [
            "eddy_effects_on (magnetic solvers only)",
            "two opposite Current excitations without sink (no electric-potential reference)",
            "EddyCurrent fallback (forbidden)",
        ],
    },
    "boundaries_region": {
        "region_created": False,
        "example_evidence": "AEDT 2026 R1 installed example Examples/Maxwell/General/DC Conduction/Ex_DC_1_DCconductionSolver.aedtz notes: 'the DC Conduction solver is focused on solving current within conductors, and generally does not require a Region object. Excitations are either: only Voltages, or multiple currents and one sink.'",
        "default_boundaries": "Maxwell Help 11-83: natural boundaries between objects and Neumann boundaries on outer edges; outer copper faces carry no normal current.",
        "example_boundary_props": "example .aedt: BoundType='Current' Faces(...) Current='1A' 'Point out of terminal'=false; BoundType='Sink' Faces(...); SetupType='DC Conduction'",
    },
    "postprocess": {
        "primary": "m3d.post.fields_calculator: get_expressions('Fields') -> choose predefined Ohmic_Loss named expression -> add_expression([NameOfExpression('<key>'), EnterVolume('top_copper'), VolumeValue, Integrate]) -> write .fld and parse value (SI W)",
        "crosscheck": "m3d.post.available_report_types/available_display_types/available_quantities_categories/available_report_quantities + get_solution_data(..., convert_to_SI=True) over enumerated DC Conduction/Fields quantities; raw *.sd files scanned for Ohmic tag",
        "terminal_voltage_check": "Fields Calculator [NameOfExpression('<voltage key>'), EnterVolume('top_copper'), VolumeValue, Maximum] -> max potential in copper equals terminal potential because Sink_out is the 0 V reference",
        "quantity_evidence": "Maxwell Help 24-166..24-168 lists Ohmic_Loss and Voltage for DC Conduction; Help 28-30 says total Ohmic loss is obtained by integrating Ohmic-Loss over a volume in the Field Calculator.",
    },
    "verification_sources": [
        "installed PyAEDT 1.9.0 source modules: maxwell.py, generic/constants.py, generic/aedt_constants.py, modules/setup_templates.py, visualization/post/fields_calculator.py, visualization/post/field_calculator_expressions.py",
        "installed AEDT 2026 R1 example archive Examples/Maxwell/General/DC Conduction/Ex_DC_1_DCconductionSolver.aedtz",
        "installed AEDT 2026 R1 Maxwell Help (Maxwell.pdf): DC Conduction Boundaries and Excitations 11-82..11-83; Conductance Matrix 28-25..28-27; Ohmic Loss 28-30; standard quantities 24-166..24-168; named expressions 24-296",
    ],
    "note": "Static baseline verified read-only before the single live attempt; actual runtime field names/readbacks are recorded in cases[0].",
}

ARTIFACT_DESCRIPTION = (
    "Simplified coupon: two 12x3x0.035 mm copper strips connected by two plated annular via barrels "
    "(finished hole 0.30 mm, plating 25 um, barrel 1.6 mm, pitch 1.0 mm, centres x=5.5/6.5 mm y=0). "
    "DC current 1 A injected on top strip x-min face (I_in), Sink_out (0 V reference) on bottom strip x-min face. "
    "No capture pads, antipads, solder mask, core, dielectric loss, temperature dependence or roughness. NOT a transformer."
)


# ---------------------------------------------------------------------------
# Small utilities
# ---------------------------------------------------------------------------
def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def write_json_atomic(path: str | Path, payload: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def read_json_if_exists(path: str | Path) -> Any | None:
    path = Path(path)
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _safe_float(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _close(a: Any, b: Any, rel: float = 1e-9, abs_tol: float = 1e-15) -> bool:
    return _is_number(a) and _is_number(b) and math.isclose(float(a), float(b), rel_tol=rel, abs_tol=abs_tol)


def _truncate_text(text: Any, max_chars: int) -> str | None:
    if text is None:
        return None
    s = str(text)
    if len(s) <= max_chars:
        return s
    return "...<truncated>...\n" + s[-max_chars:]


def _tail_lines(lines: list[str], max_lines: int = 50, max_chars: int = 8000) -> list[str]:
    out = [str(line) for line in lines[-max_lines:]]
    while out and sum(len(line) for line in out) > max_chars:
        out = out[1:]
    return out


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sanitize_text(value: Any, workdir: str | Path | None = None) -> Any:
    if not isinstance(value, str):
        return value
    return via_validation.sanitize_host_paths(value, workdir=workdir, allowed_root=DEFAULT_TEMP_ROOT)


def _sanitize_list(values: Any, workdir: str | Path | None = None) -> list[str]:
    return [str(_sanitize_text(str(v), workdir)) for v in (values or [])]


def _sanitize_obj(value: Any, workdir: str | Path | None = None) -> Any:
    if isinstance(value, dict):
        return {str(k): _sanitize_obj(v, workdir) for k, v in value.items()}
    if isinstance(value, list):
        return [_sanitize_obj(v, workdir) for v in value]
    if isinstance(value, str):
        return _sanitize_text(value, workdir)
    return value


def _json_safe(value: Any) -> Any:
    """Recursively convert to JSON-safe primitives (no NaN/Inf, bounded strings)."""
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    if isinstance(value, bool) or value is None or isinstance(value, (int, str)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    try:
        number = float(value)
        return number if math.isfinite(number) else None
    except Exception:
        return str(value)


def _normalize_solution_type(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    return re.sub(r"[^a-z0-9]", "", value.lower())


def _parse_amplitude_a(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(float(value)) else None
    if isinstance(value, str):
        m = re.fullmatch(r"\s*(" + _NUMBER_RE + r")\s*([a-zA-Z]*)\s*", value)
        if not m:
            return None
        try:
            number = float(m.group(1))
        except ValueError:
            return None
        unit = m.group(2).lower()
        if unit in ("", "a"):
            return number
        if unit == "ma":
            return number * 1e-3
        if unit == "ka":
            return number * 1e3
    return None


def _mohm(ohm: float | None) -> float | None:
    if ohm is None:
        return None
    return float(f"{ohm * 1e3:.12g}")


def _parse_fld_value(text: Any) -> float | None:
    """Parse the numeric value written at the end of an AEDT Fields Calculator .fld file."""
    if not isinstance(text, str) or not text.strip():
        return None
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    for line in reversed(lines[-8:]):
        m = re.fullmatch(r"([-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?)\s*(?:[A-Za-z%/]+)?", line)
        if m:
            try:
                number = float(m.group(1))
                return number if math.isfinite(number) else None
            except ValueError:
                pass
    if lines:
        m = _NUMBER_TOKEN_RE.search(lines[-1])
        if m:
            try:
                number = float(m.group(0))
                return number if math.isfinite(number) else None
            except ValueError:
                pass
    return None


def _parse_sd_ohmic_values(text: str) -> dict[str, list[float]]:
    """Best-effort scan of AEDT *.sd text for ``*ohmic*(...)`` numeric tags."""
    out: dict[str, list[float]] = {}
    for match in re.finditer(r"([A-Za-z_][A-Za-z0-9_\-]*)\s*\(([^()]*)\)", text or ""):
        tag = match.group(1)
        if "ohmic" not in tag.lower():
            continue
        for token in match.group(2).replace(",", " ").split():
            number = _safe_float(token)
            if number is not None:
                out.setdefault(tag, []).append(number)
    return out


def _dist_version(name: str) -> str | None:
    try:
        return importlib.metadata.version(name)
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Environment pre-flight (read-only; never imports ansys.aedt.core)
# ---------------------------------------------------------------------------
def environment_preflight(aedt_version: str = DEFAULT_AEDT_VERSION) -> dict[str, Any]:
    pyaedt_dist = _dist_version("pyaedt")
    core_dist = _dist_version("ansys-aedt-core")
    paths = _adapter._find_ansysedt()
    infos: list[dict[str, Any]] = []
    target_paths: list[str] = []
    for path in paths[:6]:
        info = _adapter._file_version_info(path) or {}
        pv = str(info.get("product_version") or "")
        fv = str(info.get("file_version") or "")
        is_target = pv.startswith(aedt_version) or fv.startswith(aedt_version)
        if not is_target and aedt_version == "2026.1" and "v261" in os.path.normcase(path):
            is_target = True
        infos.append(
            {
                "path": path,
                "file_version": fv or None,
                "product_version": pv or None,
                "is_requested_version": bool(is_target),
            }
        )
        if is_target:
            target_paths.append(path)
    pyaedt_ok = bool(pyaedt_dist and pyaedt_dist.startswith("1.9"))
    return {
        "checked_at_utc": utc_now(),
        "pyaedt_distribution_version": pyaedt_dist,
        "ansys_aedt_core_distribution_version": core_dist,
        "pyaedt_1_9_available": pyaedt_ok,
        "aedt_version_requested": aedt_version,
        "ansysedt_found_count": len(paths),
        "ansysedt_paths": paths[:6],
        "ansysedt_version_infos": infos,
        "aedt_2026_1_available": bool(target_paths),
        "checks_ok": bool(pyaedt_ok and target_paths),
    }


def _compact_env(env: dict[str, Any], workdir: str | Path | None = None) -> dict[str, Any]:
    out = dict(env or {})
    if "ansysedt_paths" in out:
        out["ansysedt_paths"] = ["<HOST>/" + Path(str(p)).name for p in (out.get("ansysedt_paths") or [])]
    infos = []
    for item in out.get("ansysedt_version_infos") or []:
        if isinstance(item, dict):
            entry = dict(item)
            raw_path = str(entry.get("path") or "")
            entry["path"] = "<HOST>/" + Path(raw_path).name if raw_path else None
            infos.append(entry)
    out["ansysedt_version_infos"] = infos
    return out


# ---------------------------------------------------------------------------
# Process / memory / cleanup wrappers (reuse V0.1.7 read-only helpers)
# ---------------------------------------------------------------------------
process_snapshot = v017.process_snapshot
memory_snapshot = v017.memory_snapshot
_new_pids = v017._new_pids
run_managed_child = v017.run_managed_child
cleanup_workdir_with_manifest = v017.cleanup_workdir_with_manifest
is_safe_workdir = v017.is_safe_workdir
default_run_id = v017.default_run_id
def _sanitize_workdir_token(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", str(value))


def resolve_workdir(workdir_arg: str | Path | None, *, allowed_root: str | Path = DEFAULT_TEMP_ROOT) -> Path:
    root = Path(allowed_root).resolve()
    candidate = (root / WORKDIR_NAME) if workdir_arg is None else Path(workdir_arg)
    if not is_safe_workdir(candidate, allowed_root=root, prefix=WORKDIR_PREFIX):
        raise ValueError(f"workdir must be a direct child named {WORKDIR_PREFIX}* under {root}; got {candidate}")
    resolved = candidate.resolve()
    if resolved.exists():
        if not resolved.is_dir():
            raise ValueError(f"workdir exists and is not a directory: {resolved}")
        if any(resolved.iterdir()):
            raise ValueError(f"refusing to reuse non-empty workdir: {resolved}")
    return resolved


def sanitize_cleanup_manifest(manifest: dict[str, Any], workdir: Path) -> dict[str, Any]:
    out = via_validation.sanitize_cleanup_manifest(manifest, workdir)
    out["workdir_name"] = workdir.name
    out["workdir"] = f"<TEMP>/{workdir.name}"
    out["allowed_root"] = "<TEMP>"
    out["error"] = _sanitize_text(out.get("error"), workdir)
    return out


def ensure_safe_outdir(outdir: str | Path) -> Path:
    resolved = Path(outdir).resolve()
    for forbidden in PROTECTED_OLD_DIRS:
        forbidden_resolved = forbidden.resolve()
        if resolved == forbidden_resolved or forbidden_resolved in resolved.parents:
            raise ValueError(f"refusing to write into protected old artifact directory {forbidden_resolved}")
    if resolved.exists() and not resolved.is_dir():
        raise ValueError(f"outdir exists and is not a directory: {resolved}")
    return resolved


def effective_case_timebox(
    case_timebox_s: float,
    remaining_s: float,
    *,
    cleanup_reserve_s: float = CLEANUP_RESERVE_S,
) -> float:
    return min(float(case_timebox_s), float(remaining_s) - float(cleanup_reserve_s))


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class ViaDCConfig:
    """Strict SI configuration for the V0.1.8 2via coupon DC Conduction solve.

    Geometry, material and mesh validation is delegated to a real :class:`Via3DConfig`
    instance built in ``__post_init__`` (same coupon definition as V0.1.4..V0.1.7).
    DC Conduction specifics: no Region object, no eddy-effect boundary, no frequency /
    sweep, current excitation on the top x-min face and a sink on the bottom x-min face.
    """

    # Identification
    project_name: str = "pmdos_via_dc_v018"
    design_name: str = "via3d_coupon_DC"
    setup_name: str = "Setup_DC_via3d"
    aedt_version: str | None = DEFAULT_AEDT_VERSION
    non_graphical: bool = True

    # Copper strips (SI metres) - same defaults as Via3DConfig
    top_copper_thickness_m: float = 35.0e-6
    top_copper_width_m: float = 3.0e-3
    top_copper_length_m: float = 12.0e-3
    bottom_copper_thickness_m: float = 35.0e-6
    bottom_copper_width_m: float = 3.0e-3
    bottom_copper_length_m: float = 12.0e-3

    # Via geometry (SI metres) - 2via coupon scope
    via_finished_diameter_m: float = 0.3e-3
    via_plating_thickness_m: float = 25.0e-6
    via_barrel_length_m: float = 1.6e-3
    via_layout: str = "2via"
    via_pitch_m: float = 1.0e-3
    via_pitch_y_m: float | None = None
    via_centers_m: tuple[tuple[float, float], ...] | None = None

    # Material / DC excitation
    copper_material_name: str = "copper_via3d"
    copper_conductivity_s_per_m: float = 58.0e6
    current_a: float = 1.0

    # DC Conduction adaptive setup
    maximum_passes: int = DEFAULT_MAX_PASSES
    minimum_passes: int = DEFAULT_MIN_PASSES
    minimum_converged_passes: int = DEFAULT_MIN_CONVERGED_PASSES
    percent_error: float = DEFAULT_PERCENT_ERROR
    percent_refinement: float = DEFAULT_PERCENT_REFINEMENT

    # Mesh / solver resources (coarse settings identical to V0.1.4 / V0.1.7 copper mesh)
    region_padding_percent: float = 100.0  # retained only for the base config/signature; no Region is created
    mesh_max_length_m: float | None = 0.2e-3
    mesh_max_elements: int | None = 150_000
    cores: int | None = 2

    _via3d: Via3DConfig = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        for name in ("project_name", "design_name", "setup_name", "copper_material_name"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip() or not _IDENT_RE.match(value):
                raise ValueError(f"{name} must be a legal identifier, got {value!r}")
        if self.copper_material_name.casefold() in _RESERVED_MATERIALS:
            raise ValueError(
                f"copper_material_name must be a custom project material name, not {self.copper_material_name!r}"
            )
        if self.aedt_version is not None:
            if not isinstance(self.aedt_version, str) or not _VERSION_RE.match(self.aedt_version):
                raise ValueError(f"aedt_version must look like '2026.1' or be None, got {self.aedt_version!r}")
        if self.non_graphical is not True:
            raise ValueError("non_graphical must be True; interactive/GUI AEDT runs are not supported")
        if self.via_layout != "2via":
            raise ValueError(f"V0.1.8 DC coupon is scoped to 2via: via_layout must be '2via', got {self.via_layout!r}")

        current = _safe_float(self.current_a)
        if current is None or current <= 0.0 or isinstance(self.current_a, bool):
            raise ValueError(f"current_a must be finite and > 0, got {self.current_a!r}")
        object.__setattr__(self, "current_a", current)
        for name in ("maximum_passes", "minimum_passes", "minimum_converged_passes"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{name} must be an int >= 1, got {value!r}")
        if self.minimum_passes > self.maximum_passes:
            raise ValueError(
                f"minimum_passes ({self.minimum_passes}) must be <= maximum_passes ({self.maximum_passes})"
            )
        if self.minimum_converged_passes > self.maximum_passes:
            raise ValueError(
                f"minimum_converged_passes ({self.minimum_converged_passes}) must be <= maximum_passes ({self.maximum_passes})"
            )
        pct = _safe_float(self.percent_error)
        if pct is None or pct <= 0.0 or pct > 50.0:
            raise ValueError(f"percent_error must be in (0, 50], got {self.percent_error!r}")
        object.__setattr__(self, "percent_error", pct)
        pct_ref = _safe_float(self.percent_refinement)
        if pct_ref is None or pct_ref <= 0.0 or pct_ref > 100.0:
            raise ValueError(f"percent_refinement must be in (0, 100], got {self.percent_refinement!r}")
        object.__setattr__(self, "percent_refinement", pct_ref)
        if self.mesh_max_length_m is not None:
            max_len = _safe_float(self.mesh_max_length_m)
            if max_len is None or max_len <= 0.0:
                raise ValueError(f"mesh_max_length_m must be finite and > 0, got {self.mesh_max_length_m!r}")
            object.__setattr__(self, "mesh_max_length_m", max_len)
        if self.mesh_max_elements is not None:
            if isinstance(self.mesh_max_elements, bool) or not isinstance(self.mesh_max_elements, int) or self.mesh_max_elements < 1:
                raise ValueError(f"mesh_max_elements must be an int >= 1, got {self.mesh_max_elements!r}")
        if self.cores is not None:
            if isinstance(self.cores, bool) or not isinstance(self.cores, int) or self.cores < 1:
                raise ValueError(f"cores must be an int >= 1, got {self.cores!r}")
        padding = _safe_float(self.region_padding_percent)
        if padding is None or padding <= 0.0 or padding > 1000.0:
            raise ValueError(f"region_padding_percent must be in (0, 1000], got {self.region_padding_percent!r}")
        object.__setattr__(self, "region_padding_percent", padding)

        base = Via3DConfig(
            project_name=self.project_name,
            design_name=self.design_name,
            solution_type="EddyCurrent",  # only to reuse strict geometry/material validation
            setup_name=self.setup_name,
            aedt_version=self.aedt_version,
            non_graphical=True,
            top_copper_thickness_m=self.top_copper_thickness_m,
            top_copper_width_m=self.top_copper_width_m,
            top_copper_length_m=self.top_copper_length_m,
            bottom_copper_thickness_m=self.bottom_copper_thickness_m,
            bottom_copper_width_m=self.bottom_copper_width_m,
            bottom_copper_length_m=self.bottom_copper_length_m,
            via_finished_diameter_m=self.via_finished_diameter_m,
            via_plating_thickness_m=self.via_plating_thickness_m,
            via_barrel_length_m=self.via_barrel_length_m,
            via_layout=self.via_layout,
            via_pitch_m=self.via_pitch_m,
            via_pitch_y_m=self.via_pitch_y_m,
            via_centers_m=self.via_centers_m,
            copper_material_name=self.copper_material_name,
            copper_conductivity_s_per_m=self.copper_conductivity_s_per_m,
            frequencies_hz=(100.0,),
            current_rms_a=self.current_a,
            maximum_passes=self.maximum_passes,
            minimum_passes=self.minimum_passes,
            percent_error=self.percent_error,
            region_padding_percent=self.region_padding_percent,
            mesh_max_length_m=self.mesh_max_length_m,
            mesh_max_elements=self.mesh_max_elements,
            cores=self.cores,
        )
        object.__setattr__(self, "_via3d", base)

    @property
    def base_via3d_config(self) -> Via3DConfig:
        return self._via3d

    @property
    def rho_ohm_m(self) -> float:
        return 1.0 / self._via3d.copper_conductivity_s_per_m

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {}
        for item in fields(self):
            if not item.init:
                continue
            data[item.name] = getattr(self, item.name)
        return _json_safe(data)

    def canonical_geometry_signature(self) -> str:
        canon = self._via3d.to_dict()
        canon.update(_V014_CANONICAL_NAMES)
        return via_validation.geometry_signature(canon)

    def geometry_signature(self) -> str:
        return via_validation.geometry_signature(self._via3d)

    def to_dc_plan(self) -> dict[str, Any]:
        """DC Conduction plan (geometry copied from Via3DConfig; DC boundaries/setup/postprocess)."""
        base = self._via3d.to_geometry_plan()
        mm = _runner._to_mm
        geometry_objects = [obj for obj in base.get("objects", []) if obj.get("op") != "region"]
        setup_props = {
            "MaximumPasses": self.maximum_passes,
            "MinimumPasses": self.minimum_passes,
            "MinimumConvergedPasses": self.minimum_converged_passes,
            "PercentError": self.percent_error,
            "PercentRefinement": self.percent_refinement,
        }
        top_center = [0.0, 0.0, mm(self._via3d.top_copper_z_min_m + self.top_copper_thickness_m / 2.0)]
        bottom_center = [0.0, 0.0, mm(self.bottom_copper_thickness_m / 2.0)]
        return {
            "schema_version": "maxwell_via_dc_plan_v1",
            "solver_label": "Ansys Maxwell 3D DC Conduction (PyAEDT 1.9.0)",
            "solution_type": "DC Conduction",
            "model_scope": MODEL_SCOPE,
            "hardware_release_status": HARDWARE_RELEASE_STATUS,
            "units": base.get("units"),
            "stackup_mm": base.get("stackup_mm"),
            "via_array": base.get("via_array"),
            "material_plan": {
                "copper": {
                    "name": self.copper_material_name,
                    "conductivity_s_per_m": self.copper_conductivity_s_per_m,
                    "role": "DC conduction domain: custom copper with sigma=58 MS/m; permeability not used by DC Conduction",
                    "api_calls": [
                        {"target": "m3d.materials.add_material", "kwargs": {"name": self.copper_material_name}},
                        {"target": "material.conductivity", "kwargs": {"value_s_per_m": self.copper_conductivity_s_per_m}},
                        {"target": "material.update", "kwargs": {}},
                    ],
                },
                "region": {"created": False, "reason": API_BASELINE["boundaries_region"]["example_evidence"]},
            },
            "geometry_objects": geometry_objects,
            "geometry_note": (
                "Copper primitives and boolean operations reused verbatim from Via3DConfig.to_geometry_plan(); "
                "the Region operation is NOT executed because DC Conduction solves current inside conductors."
            ),
            "boundary_policy": {
                "region_created": False,
                "eddy_effects": "not applicable to DC Conduction; m3d.eddy_effects_on is NOT called",
                "outer_faces": "default natural/Neumann boundaries; no current crosses non-excited outer copper faces",
                "reference": "AEDT 2026 R1 DC Conduction example + Maxwell Help 11-82..11-83",
            },
            "excitation_plan": {
                "type": "dc_current_injection_plus_sink",
                "current_a": self.current_a,
                "terminals": [
                    {
                        "name": TERMINAL_IN_NAME,
                        "boundary": "Current",
                        "object_after_unite": TOP_COPPER_NAME,
                        "expected_face_center_mm": top_center,
                        "swap_direction": False,
                        "role": "inject 1 A DC current into the top strip x-min face",
                    },
                    {
                        "name": SINK_NAME,
                        "boundary": "Sink",
                        "object_after_unite": TOP_COPPER_NAME,
                        "expected_face_center_mm": bottom_center,
                        "role": "current sink / 0 V electric-potential reference on the bottom strip x-min face",
                    },
                ],
                "api_calls": [
                    {
                        "target": "m3d.assign_current",
                        "kwargs": {"assignment": ["<top planar face id>"], "amplitude": f"{self.current_a:.12g}A", "swap_direction": False, "name": TERMINAL_IN_NAME},
                    },
                    {
                        "target": "m3d.assign_sink",
                        "kwargs": {"assignment": ["<bottom planar face id>"], "name": SINK_NAME},
                    },
                ],
                "convention_note": "DC steady conduction: P_ohmic = I^2 * R_dc; no peak/RMS phasor factor. V_terminal = P_ohmic / I (sink at 0 V).",
            },
            "mesh_and_setup_plan": {
                "model_units": "mm",
                "length_mesh_op": {
                    "target": "m3d.mesh.assign_length_mesh",
                    "kwargs": {
                        "assignment": [TOP_COPPER_NAME],
                        "inside_selection": True,
                        "maximum_length": None if self.mesh_max_length_m is None else f"{mm(self.mesh_max_length_m):.12g}mm",
                        "maximum_elements": self.mesh_max_elements,
                        "name": MESH_OP_NAME,
                    },
                },
                "setup": {
                    "target": "m3d.create_setup",
                    "kwargs": {"name": self.setup_name, "setup_type": "DC Conduction"},
                    "props_after_create": setup_props,
                    "then": ["setup.update()", "read back setup.props (MaximumPasses/MinimumPasses/MinimumConvergedPasses/PercentError/PercentRefinement)"],
                    "not_applicable": ["Frequency", "sweep (add_eddy_current_sweep)"],
                },
                "cores": self.cores,
                "save_project": {"target": "m3d.save_project", "kwargs": {"file_name": "<workdir>/<project_name>.aedt", "overwrite": True}},
                "solve": {"target": "m3d.analyze", "kwargs": {"setup": self.setup_name, "blocking": True, "cores": self.cores}, "max_calls": 1, "executed_in_plan": False, "requires_explicit_execute_true": True},
                "post_solve_check": "setup.is_solved must be True; runtime solution type must be DC Conduction; otherwise FAILED/UNVERIFIED",
            },
            "postprocess_plan": {
                "report_enumeration": "m3d.post.available_report_types -> available_display_types -> available_quantities_categories -> available_report_quantities",
                "primary_ohmic_loss": API_BASELINE["postprocess"]["primary"],
                "crosscheck_ohmic_loss": API_BASELINE["postprocess"]["crosscheck"],
                "terminal_voltage": API_BASELINE["postprocess"]["terminal_voltage_check"],
                "formula": "R_dc = P_ohmic / I^2; V_terminal = P_ohmic / I; P_ohmic from solver Ohmic_Loss volume integral",
                "raw_files_examined": [".profile", "convergence.prop", "*_meshstats.ms", "*.fld", "*.sd"],
            },
            "required_postchecks_before_verified_live_dc": [
                "analyze returned True, setup.is_solved True, analyze called once",
                "runtime solution type is DC Conduction (no EddyCurrent fallback)",
                "normal completion message with no solver error entries",
                "adaptive passes recorded and converged; Energy Error (%) and Delta Energy (%) <= PercentError",
                "mesh statistics captured (total elements > 0, top_copper tets > 0)",
                "model units mm, material conductivity readback 58 MS/m, setup props readback match requested DC settings",
                "I_in current props (1 A, Point out of terminal False) and Sink_out faces recorded",
                "raw Ohmic loss extracted and finite positive; independent sources agree within 2 % when >1 source exists",
                "R_dc = P_ohmic / I^2 finite positive; V*I == P_ohmic; independent max-potential voltage agrees within 2 % when available",
                "R_dc within +/-10 % of improved 1-D ladder reference and +/-15 % of naive 1-D segment reference",
                "total budget <= 700 s respected; memory gate >= 5 GB; no residual AEDT processes; temp dir hash-cleaned and removed; old summaries unchanged",
            ],
            "limitations": _limitations(),
        }


def _limitations() -> list[str]:
    return [
        "Simplified coupon only: two 12x3x0.035 mm copper strips + two plated via barrels; NOT a transformer, winding or full PCB stackup.",
        "Single coarse mesh (0.20 mm max edge inside copper, 150k max elements) identical to V0.1.4/V0.1.7 copper mesh; no multi-level mesh convergence was run (only one DC Conduction attempt allowed).",
        "DC Conduction model has no Region/eddy-effect boundary/sweep; outer copper faces use default natural/Neumann boundaries per AEDT 2026 R1 DC Conduction example/help.",
        "No capture pads, antipads, solder mask, dielectric loss, core, temperature dependence or surface roughness.",
        "R_dc = P_ohmic / I^2 uses applied 1 A current and total Ohmic loss; independent terminal voltage is only available if the Fields Calculator Voltage expression is present on this build (otherwise V = P/I is derived). No independent terminal-current surface integral was probed.",
        "Only one DC Conduction solve was attempted; no retry and no separate fine-mesh DC point. Results are a simplified-coupon anchor only.",
        "Old V0.1.4/V0.1.5/V0.1.6/V0.1.7 artifacts are read-only and unchanged; this V0.1.8 DC anchor is not merged into their statuses or validators.",
        "Raw .aedt/.aedtresults/.fld files are deleted after per-file SHA-256/size manifests; only compact evidence remains in this JSON/MD summary.",
        "Hardware remains NOT_RELEASED; no fabrication, insulation, thermal or energization claim is made.",
    ]


# ---------------------------------------------------------------------------
# Reference bundle (read-only)
# ---------------------------------------------------------------------------
def load_reference_bundle(root: str | Path = ROOT) -> dict[str, Any]:
    root_path = Path(root)
    loaded = via_validation.load_reference_v014(root_path / V014_RELPATH)
    v014_keys = (
        "available", "valid", "real_solved", "status", "relpath", "relpath", "source_sha256",
        "frequency_hz", "raw_solid_loss_w", "r_ac_equivalent_ohm", "r_ac_mohm",
        "total_mesh_elements", "top_copper_tets", "mesh_max_length_mm", "mesh_max_elements",
        "adaptive_passes", "energy_error_pct", "delta_energy_pct", "geometry_signature_sha256",
    )
    v014 = {k: loaded.get(k) for k in v014_keys}
    v014["relpath"] = V014_RELPATH
    v014["error"] = loaded.get("error")

    v017_path = root_path / V017_RELPATH
    v017_ref: dict[str, Any] = {
        "available": False,
        "relpath": V017_RELPATH,
        "source_sha256": None,
        "status": None,
        "error": None,
        "r_ac_100hz_ohm": None,
        "r_ac_100hz_mohm": None,
        "raw_solid_loss_100hz_w": None,
        "r_ac_1khz_optional_ohm": None,
        "r_ac_1khz_optional_mohm": None,
    }
    if v017_path.is_file():
        try:
            raw = json.loads(v017_path.read_text(encoding="utf-8"))
            anchor = (raw or {}).get("lowfreq_anchor") if isinstance(raw, dict) else None
            anchor = anchor if isinstance(anchor, dict) else {}
            r100 = _safe_float(anchor.get("r_ac_equivalent_ohm"))
            opt = anchor.get("optional_higher_lowfreq") if isinstance(anchor.get("optional_higher_lowfreq"), dict) else {}
            r1k = _safe_float(opt.get("r_ac_equivalent_ohm"))
            v017_ref.update(
                {
                    "available": True,
                    "source_sha256": _sha256_file(v017_path),
                    "status": raw.get("status") if isinstance(raw, dict) else None,
                    "r_ac_100hz_ohm": r100,
                    "r_ac_100hz_mohm": _mohm(r100),
                    "raw_solid_loss_100hz_w": _safe_float(anchor.get("raw_solid_loss_w")),
                    "r_ac_1khz_optional_ohm": r1k,
                    "r_ac_1khz_optional_mohm": _mohm(r1k),
                    "kind": anchor.get("kind"),
                    "is_certified_rdc": anchor.get("is_certified_rdc"),
                }
            )
        except Exception as exc:
            v017_ref["error"] = f"{type(exc).__name__}: {exc}"
    else:
        v017_ref["error"] = "file not found"

    v016_path = root_path / V016_COMPLETE_RELPATH
    v016_ref: dict[str, Any] = {"available": False, "relpath": V016_COMPLETE_RELPATH, "source_sha256": None, "status": None, "error": None}
    if v016_path.is_file():
        try:
            raw016 = json.loads(v016_path.read_text(encoding="utf-8"))
            v016_ref.update(
                {
                    "available": True,
                    "source_sha256": _sha256_file(v016_path),
                    "status": raw016.get("status") if isinstance(raw016, dict) else None,
                }
            )
        except Exception as exc:
            v016_ref["error"] = f"{type(exc).__name__}: {exc}"
    else:
        v016_ref["error"] = "file not found"

    anchor_path = root_path / ANCHOR_PLAN_RELPATH
    anchor_ref: dict[str, Any] = {"relpath": ANCHOR_PLAN_RELPATH, "exists": anchor_path.is_file(), "sha256": None}
    if anchor_path.is_file():
        anchor_ref["sha256"] = _sha256_file(anchor_path)

    plan_cfg = ViaAnchorPlanConfig(cores=DEFAULT_CORES)
    naive = naive_dc_reference(plan_cfg)
    ladder = ladder_dc_references(plan_cfg)
    analytical = {
        "kind": "L0_analytical_references_not_solver_results",
        "conductivity_s_per_m": plan_cfg.copper_conductivity_s_per_m,
        "rho_ohm_m": plan_cfg.rho_ohm_m,
        "naive_v014_style": naive,
        "ladder_1d_series_parallel": ladder,
        "usage_note": (
            "L0 numbers are plausibility/scale references only. Neither naive 2.510810 mOhm nor improved 1-D "
            "ladder 2.417879 mOhm is a DC-Conduction-solved R_dc."
        ),
    }
    return {
        "policy": "old summaries are read-only; only relative repository paths and SHA-256 hashes are recorded",
        "v014_100k": v014,
        "v016_complete": v016_ref,
        "v017_lowfreq": v017_ref,
        "anchor_plan_reference": anchor_ref,
        "analytical_l0": analytical,
    }


def old_summary_snapshot(root: str | Path = ROOT) -> list[dict[str, Any]]:
    root_path = Path(root)
    out: list[dict[str, Any]] = []
    for rel in OLD_SUMMARY_RELPATHS:
        path = root_path / rel
        item: dict[str, Any] = {"relpath": rel, "exists": False, "size_bytes": None, "sha256": None}
        if path.is_file():
            try:
                item["size_bytes"] = int(path.stat().st_size)
                item["sha256"] = _sha256_file(path)
                item["exists"] = True
            except OSError as exc:
                item["error"] = f"{type(exc).__name__}: {exc}"
        out.append(item)
    return out


# ---------------------------------------------------------------------------
# Dry-run payload / CLI args
# ---------------------------------------------------------------------------
def build_case_spec(args: argparse.Namespace) -> dict[str, Any]:
    return {
        "case_id": CASE_ID,
        "mesh_level": "coarse",
        "required": True,
        "purpose": "single real Maxwell 3D DC Conduction solve (1 A current injection + sink) on the V0.1.4 copper coupon geometry/mesh",
        "aedt_version": str(args.aedt_version),
        "maximum_passes": int(args.max_passes),
        "minimum_passes": int(args.min_passes),
        "minimum_converged_passes": int(args.min_converged_passes),
        "percent_error": float(args.percent_error),
        "percent_refinement": float(args.percent_refinement),
        "cores": int(args.cores),
        "current_a": float(args.current_a),
        "mesh_max_length_mm": float(args.mesh_max_length_mm),
        "mesh_max_elements": int(args.mesh_max_elements),
    }


def build_config_from_spec(spec: dict[str, Any]) -> ViaDCConfig:
    return ViaDCConfig(
        project_name="pmdos_via_dc_v018",
        design_name="via3d_coupon_DC",
        setup_name="Setup_DC_via3d",
        aedt_version=spec.get("aedt_version", DEFAULT_AEDT_VERSION),
        non_graphical=True,
        current_a=float(spec.get("current_a", DEFAULT_CURRENT_A)),
        maximum_passes=int(spec.get("maximum_passes", DEFAULT_MAX_PASSES)),
        minimum_passes=int(spec.get("minimum_passes", DEFAULT_MIN_PASSES)),
        minimum_converged_passes=int(spec.get("minimum_converged_passes", DEFAULT_MIN_CONVERGED_PASSES)),
        percent_error=float(spec.get("percent_error", DEFAULT_PERCENT_ERROR)),
        percent_refinement=float(spec.get("percent_refinement", DEFAULT_PERCENT_REFINEMENT)),
        mesh_max_length_m=float(spec["mesh_max_length_mm"]) * 1.0e-3,
        mesh_max_elements=int(spec["mesh_max_elements"]),
        cores=int(spec.get("cores", DEFAULT_CORES)),
    )


def build_case_config(args: argparse.Namespace) -> ViaDCConfig:
    return build_config_from_spec(build_case_spec(args))


def build_dry_run_payload(args: argparse.Namespace, run_id: str) -> dict[str, Any]:
    spec = build_case_spec(args)
    config = build_config_from_spec(spec)
    env = environment_preflight(str(args.aedt_version))
    refs = load_reference_bundle(ROOT)
    plan = config.to_dc_plan()
    return {
        "schema_version": DRY_RUN_SCHEMA_VERSION,
        "status": STATUS_DRY_RUN_PLAN,
        "campaign_label": CAMPAIGN_LABEL,
        "executed": False,
        "solve_executed": False,
        "verified_live": False,
        "is_solver_result": False,
        "is_certified_rdc": False,
        "hardware_release_status": HARDWARE_RELEASE_STATUS,
        "generated_at_utc": utc_now(),
        "run_id": run_id,
        "note": (
            "Dry run only: no ansys.aedt.core import, no AEDT session, no model build, no solve, no temp "
            "directory or artifact writes. Pass --execute (one attempt) for the real DC Conduction solve."
        ),
        "budget": {
            "total_budget_s": float(args.total_budget_s),
            "hard_budget_cap_s": HARD_BUDGET_CAP_S,
            "case_timebox_s": float(args.case_timebox_s),
            "cleanup_reserve_s": CLEANUP_RESERVE_S,
            "memory_gate_gb": float(args.memory_gate_gb),
            "cores": int(args.cores),
        },
        "process_names_checked": list(PROCESS_NAMES),
        "workdir_name": WORKDIR_NAME,
        "workdir_prefix": WORKDIR_PREFIX,
        "temp_root": str(args.temp_root),
        "outputs_dir": str(ensure_safe_outdir(args.outdir)),
        "output_files": [SUMMARY_JSON_NAME, SUMMARY_MD_NAME],
        "max_summary_bytes": MAX_SUMMARY_BYTES,
        "environment_preflight_readonly": env,
        "api_baseline": API_BASELINE,
        "primary_config": config.to_dict(),
        "geometry_plan": plan,
        "cases_planned": [
            {
                "case_id": CASE_ID,
                "required": True,
                "mesh_max_length_mm": float(spec["mesh_max_length_mm"]),
                "mesh_max_elements": int(spec["mesh_max_elements"]),
                "maximum_passes": int(spec["maximum_passes"]),
                "minimum_passes": int(spec["minimum_passes"]),
                "minimum_converged_passes": int(spec["minimum_converged_passes"]),
                "percent_error": float(spec["percent_error"]),
                "percent_refinement": float(spec["percent_refinement"]),
                "cores": int(spec["cores"]),
                "current_a": float(spec["current_a"]),
                "solution_type": "DC Conduction",
                "config": config.to_dict(),
            }
        ],
        "references": refs,
        "hardware_release_status_note": "Hardware remains NOT_RELEASED; no fabrication, insulation, thermal or energization claim.",
    }


def validate_campaign_args(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    if bool(getattr(args, "validate_only", None)):
        return
    total = float(args.total_budget_s)
    if not math.isfinite(total) or total <= 0.0:
        parser.error("--total-budget-s must be finite and > 0")
    if total > HARD_BUDGET_CAP_S + 1e-9:
        parser.error(f"--total-budget-s must be <= {HARD_BUDGET_CAP_S:g} s (V0.1.8 hard budget cap)")
    case_tb = float(args.case_timebox_s)
    if not math.isfinite(case_tb) or case_tb <= 0.0:
        parser.error("--case-timebox-s must be finite and > 0")
    if case_tb > total + 1e-9:
        parser.error("--case-timebox-s must be <= --total-budget-s")
    gate = float(args.memory_gate_gb)
    if not math.isfinite(gate) or gate < 0.0:
        parser.error("--memory-gate-gb must be finite and >= 0")
    for name in ("max_passes", "min_passes", "min_converged_passes", "cores", "mesh_max_elements"):
        if int(getattr(args, name)) < 1:
            parser.error(f"--{name.replace('_', '-')} must be >= 1")
    if int(args.min_passes) > int(args.max_passes):
        parser.error("--min-passes must be <= --max-passes")
    if int(args.min_converged_passes) > int(args.max_passes):
        parser.error("--min-converged-passes must be <= --max-passes")
    if not (math.isfinite(float(args.percent_error)) and 0.0 < float(args.percent_error) <= 50.0):
        parser.error("--percent-error must be in (0, 50]")
    if not (math.isfinite(float(args.percent_refinement)) and 0.0 < float(args.percent_refinement) <= 100.0):
        parser.error("--percent-refinement must be in (0, 100]")
    if not (math.isfinite(float(args.mesh_max_length_mm)) and float(args.mesh_max_length_mm) > 0.0):
        parser.error("--mesh-max-length-mm must be finite and > 0")
    if not (math.isfinite(float(args.current_a)) and float(args.current_a) > 0.0):
        parser.error("--current-a must be finite and > 0")
    if not isinstance(args.aedt_version, str) or not re.fullmatch(r"\d{4}\.\d", args.aedt_version):
        parser.error("--aedt-version must look like '2026.1'")
    if args.run_id is not None and not _RUN_ID_RE.match(str(args.run_id)):
        parser.error(f"--run-id must match {_RUN_ID_RE.pattern}")
    try:
        ensure_safe_outdir(args.outdir)
        config = build_case_config(args)
        if not bool(getattr(args, "_dc_child", False)):
            resolve_workdir(None, allowed_root=args.temp_root)
        _ = config.to_dc_plan()
    except ValueError as exc:
        parser.error(str(exc))


# ---------------------------------------------------------------------------
# DC Conduction post-processing (child-side raw evidence + parent-side summary)
# ---------------------------------------------------------------------------
def _check_dc_api_static(aedt_core: Any) -> dict[str, Any]:
    """Inspect imported PyAEDT module for the DC Conduction API surface (no AEDT session)."""
    missing: list[str] = []
    details: dict[str, Any] = {}
    try:
        m3d_cls = getattr(aedt_core, "Maxwell3d", None)
        details["Maxwell3d_present"] = callable(m3d_cls)
        if not callable(m3d_cls):
            missing.append("Maxwell3d class missing")
        details["assign_sink"] = callable(getattr(m3d_cls, "assign_sink", None))
        details["assign_current"] = callable(getattr(m3d_cls, "assign_current", None))
        details["assign_voltage"] = callable(getattr(m3d_cls, "assign_voltage", None))
        details["assign_matrix"] = callable(getattr(m3d_cls, "assign_matrix", None))
        details["create_setup"] = callable(getattr(m3d_cls, "create_setup", None))
        for key in ("assign_sink", "assign_current", "create_setup"):
            if not details.get(key):
                missing.append(f"Maxwell3d.{key} missing")
    except Exception as exc:
        missing.append(f"Maxwell3d inspect error: {exc!r}")
    try:
        from ansys.aedt.core.generic.constants import SolutionsMaxwell3D  # type: ignore

        dc_value = getattr(SolutionsMaxwell3D, "DCConduction", None)
        details["SolutionsMaxwell3D.DCConduction"] = dc_value
        if dc_value != "DC Conduction":
            missing.append(f"SolutionsMaxwell3D.DCConduction != 'DC Conduction' ({dc_value!r})")
    except Exception as exc:
        missing.append(f"SolutionsMaxwell3D inspect error: {exc!r}")
    try:
        from ansys.aedt.core.generic.aedt_constants import Maxwell3dConstants  # type: ignore

        sol_types = getattr(Maxwell3dConstants, "solution_types", {})
        entry = sol_types.get("DC Conduction") if isinstance(sol_types, dict) else None
        details["Maxwell3dConstants.solution_types['DC Conduction']"] = _json_safe(entry)
        if not (isinstance(entry, dict) and entry.get("name") == "DCConduction"):
            missing.append("Maxwell3dConstants.solution_types['DC Conduction'] missing or not DCConduction")
    except Exception as exc:
        missing.append(f"Maxwell3dConstants inspect error: {exc!r}")
    try:
        from ansys.aedt.core.modules.setup_templates import DCConduction as DCSetupTemplate  # type: ignore

        keys = sorted(str(k) for k in (DCSetupTemplate.keys() if isinstance(DCSetupTemplate, dict) else []))
        details["setup_template_keys"] = keys
        for required in ("MaximumPasses", "MinimumPasses", "MinimumConvergedPasses", "PercentError", "PercentRefinement"):
            if required not in keys:
                missing.append(f"DCConduction setup template missing {required}")
    except Exception as exc:
        missing.append(f"DCConduction setup template inspect error: {exc!r}")
    try:
        from ansys.aedt.core.visualization.post.fields_calculator import FieldsCalculator  # type: ignore

        for meth in ("get_expressions", "add_expression", "write"):
            ok = callable(getattr(FieldsCalculator, meth, None))
            details[f"FieldsCalculator.{meth}"] = ok
            if not ok:
                missing.append(f"FieldsCalculator.{meth} missing")
    except Exception as exc:
        missing.append(f"FieldsCalculator inspect error: {exc!r}")
    return {"ok": not missing, "missing": missing, "details": details}


def _collect_dc_postprocess_raw(m3d: Any, config: ViaDCConfig, workdir: Path) -> dict[str, Any]:
    """Best-effort enumeration/extraction of DC Conduction post-processing (never raises)."""
    out: dict[str, Any] = {
        "attempted": True,
        "setup_sweep_name": None,
        "report_types": [],
        "report_enumeration": {},
        "report_extractions": {},
        "fields_calculator": {
            "attempted": False,
            "get_expressions_ok": False,
            "ohmic_expression_names": [],
            "voltage_expression_names": [],
            "ohmic_attempts": [],
            "voltage_attempts": [],
            "errors": [],
        },
        "sd_ohmic_candidates": [],
        "errors": [],
        "notes": [],
    }
    post = getattr(m3d, "post", None)
    if post is None:
        out["errors"].append("m3d.post unavailable")
        return out

    setup_sweep: str | None = None
    try:
        nominal = getattr(m3d, "nominal_adaptive", None)
        if nominal:
            setup_sweep = str(nominal)
    except Exception as exc:
        out["notes"].append(f"nominal_adaptive error: {type(exc).__name__}: {exc}"[:200])
    if not setup_sweep:
        setup_sweep = f"{config.setup_name} : LastAdaptive"
    out["setup_sweep_name"] = setup_sweep

    # ---- 1) enumerate report types / categories / quantities -----------------
    types: list[str] = []
    try:
        types = [str(t) for t in list(post.available_report_types or [])]
        out["report_types"] = types[:12]
    except Exception as exc:
        out["errors"].append(f"available_report_types: {type(exc).__name__}: {exc}"[:300])
    candidate_cats: list[str] = []
    for cat in list(types) + ["DC Conduction", "DCConduction", "Fields"]:
        if cat not in candidate_cats:
            candidate_cats.append(cat)
    candidate_cats = candidate_cats[:5]

    for cat in candidate_cats:
        enum: dict[str, Any] = {"display_types": [], "chosen_display_type": None, "categories": {}, "quantities": []}
        dts: list[str] = []
        try:
            dts = [str(d) for d in list(post.available_display_types(cat) or [])]
        except Exception as exc:
            enum["display_types_error"] = f"{type(exc).__name__}: {exc}"[:200]
        enum["display_types"] = dts[:10]
        chosen_dt = None
        for pref in ("Data Table", "Rectangular Plot"):
            if pref in dts:
                chosen_dt = pref
                break
        if chosen_dt is None:
            chosen_dt = dts[0] if dts else "Data Table"
        enum["chosen_display_type"] = chosen_dt
        qcats: list[str] = []
        try:
            qcats = [str(q) for q in list(post.available_quantities_categories(cat, chosen_dt, solution=setup_sweep) or [])]
        except Exception as exc:
            enum["categories_error"] = f"{type(exc).__name__}: {exc}"[:200]
        qs_all: list[str] = []
        if qcats:
            for qc in qcats[:6]:
                try:
                    qs = [str(q) for q in list(post.available_report_quantities(cat, chosen_dt, solution=setup_sweep, quantities_category=qc) or [])]
                except Exception as exc:
                    enum["categories"][qc] = {"error": f"{type(exc).__name__}: {exc}"[:200]}
                    continue
                enum["categories"][qc] = qs[:80]
                qs_all.extend(qs)
        else:
            try:
                qs = [str(q) for q in list(post.available_report_quantities(cat, chosen_dt, solution=setup_sweep) or [])]
                qs_all.extend(qs)
            except Exception as exc:
                enum["quantities_error"] = f"{type(exc).__name__}: {exc}"[:200]
        seen: set[str] = set()
        enum["quantities"] = [q for q in qs_all if not (q in seen or seen.add(q))][:120]
        out["report_enumeration"][cat] = enum

    # ---- 2) bounded report extraction attempts --------------------------------
    attempts: list[tuple[str, str, Any]] = []
    for cat, enum in out["report_enumeration"].items():
        for q in enum.get("quantities") or []:
            ql = str(q).lower()
            if (
                any(tok in ql for tok in ("ohmic", "loss", "power", "voltage", "current", "resistance", "terminal"))
                and len(attempts) < 16
                and (cat, q, None) not in attempts
            ):
                attempts.append((cat, q, None))
    for cat in candidate_cats[:4]:
        for expr in ("Ohmic_Loss", "OhmicLoss", "Ohmic Loss", "Ohmic-Loss", "Voltage", "Power"):
            key = (cat, expr, None)
            if key not in attempts and len(attempts) < 26:
                attempts.append(key)
    for cat in candidate_cats[:3]:
        for expr in ("Ohmic_Loss", "OhmicLoss", "Voltage"):
            key = (cat, expr, TOP_COPPER_NAME)
            if key not in attempts and len(attempts) < 30:
                attempts.append(key)

    for cat, expr, ctx in attempts:
        key = f"{cat}::{expr}" + (f"@{ctx}" if ctx else "")
        entry: dict[str, Any] = {
            "report_category": cat,
            "expression": expr,
            "context": ctx,
            "setup_sweep_name": setup_sweep,
            "ok": False,
        }
        try:
            data = post.get_solution_data(expressions=expr, setup_sweep_name=setup_sweep, report_category=cat, context=ctx)
            if not data:
                entry["error"] = "get_solution_data returned falsy"
                out["report_extractions"][key] = entry
                continue
            x_vals, y_vals = data.get_expression_data(expression=expr, formula="real", convert_to_SI=True)
            xs = [float(v) for v in list(x_vals)][:20]
            ys = [float(v) for v in list(y_vals)][:20]
            if not ys:
                entry["error"] = "empty expression data"
                out["report_extractions"][key] = entry
                continue
            entry.update({"ok": True, "si_convert": True, "x_as_returned": xs, "si_values": ys, "value_si": ys[-1]})
            try:
                _x2, y2 = data.get_expression_data(expression=expr, formula="real")
                entry["display_values"] = [float(v) for v in list(y2)][:20]
            except Exception as exc:
                entry["display_values_error"] = f"{type(exc).__name__}: {exc}"[:200]
        except Exception as exc:
            entry["error"] = f"{type(exc).__name__}: {exc}"[:300]
        out["report_extractions"][key] = entry

    # ---- 3) Fields Calculator volume integral / maximum ------------------------
    fc_info = out["fields_calculator"]
    fc = getattr(post, "fields_calculator", None)
    if fc is None:
        fc_info["errors"].append("m3d.post.fields_calculator unavailable")
    else:
        fc_info["attempted"] = True
        exprs: dict[str, Any] = {}
        for field_type in ("Fields", "", None):
            try:
                exprs = fc.get_expressions(field_type) or {}
                fc_info["fields_type_used"] = field_type
                fc_info["get_expressions_ok"] = isinstance(exprs, dict) and bool(exprs)
                if fc_info["get_expressions_ok"]:
                    break
                fc_info["errors"].append(f"get_expressions({field_type!r}) returned empty")
            except Exception as exc:
                fc_info["errors"].append(f"get_expressions({field_type!r}): {type(exc).__name__}: {exc}"[:250])
        keys = [str(k) for k in exprs.keys()] if isinstance(exprs, dict) else []
        fc_info["expression_count"] = len(keys)
        fc_info["expression_names_sample"] = keys[:140]
        ohmic_keys = [k for k in keys if "ohmic" in k.lower()]
        voltage_keys = [k for k in keys if ("voltage" in k.lower() or k.lower() in ("phi", "potential"))]
        fc_info["ohmic_expression_names"] = ohmic_keys[:10]
        fc_info["voltage_expression_names"] = voltage_keys[:10]
        fc_info["definitions"] = {str(k): str(exprs[k])[:300] for k in (ohmic_keys[:5] + voltage_keys[:3]) if k in exprs}

        def _calc_attempt(ops: list[str], name: str, fld_name: str, source_expression: str, operation: str) -> tuple[dict[str, Any], float | None]:
            entry: dict[str, Any] = {
                "source_expression": source_expression,
                "registered_name": name,
                "operation": operation,
                "operations": list(ops),
                "ok": False,
            }
            fld_path = workdir / fld_name
            try:
                expr_dict = {
                    "name": name,
                    "description": f"PM-DOS V0.1.8 {operation} of {source_expression} over {TOP_COPPER_NAME}",
                    "design_type": ["Maxwell 3D"],
                    "fields_type": ["Fields"],
                    "solution_type": "DCConduction",
                    "primary_sweep": "",
                    "assignment": TOP_COPPER_NAME,
                    "assignment_type": ["Solid"],
                    "operations": list(ops),
                    "dependent_expressions": [],
                    "report": ["Data Table"],
                }
                registered = fc.add_expression(expr_dict, None, name=name)
                entry["add_expression_returned"] = _json_safe(registered)
                if not registered:
                    entry["error"] = "add_expression returned falsy"
                    return entry, None
                entry["registered_name"] = str(registered)
                wrote = fc.write(str(registered), str(fld_path), setup=setup_sweep)
                entry["write_returned"] = _json_safe(wrote)
                if fld_path.is_file():
                    raw_bytes = fld_path.read_bytes()
                    entry["fld_file"] = fld_name
                    entry["fld_size_bytes"] = len(raw_bytes)
                    entry["fld_sha256"] = hashlib.sha256(raw_bytes).hexdigest()
                    text = raw_bytes.decode("utf-8", errors="replace")
                    entry["text_tail"] = _sanitize_text(text[-700:], workdir)
                    value = _parse_fld_value(text)
                    entry["parsed_value"] = value
                    entry["ok"] = value is not None and math.isfinite(value)
                else:
                    entry["error"] = f".fld file not written at {fld_name}"
            except Exception as exc:
                entry["error"] = f"{type(exc).__name__}: {exc}"[:300]
            return entry, _safe_float(entry.get("parsed_value"))

        ohmic_expr_candidates: list[str] = []
        for key in ohmic_keys[:3] + ["Ohmic_Loss", "Ohmic-Loss", "OhmicLoss"]:
            if key not in ohmic_expr_candidates:
                ohmic_expr_candidates.append(key)
        for idx, key in enumerate(ohmic_expr_candidates[:4]):
            ops = [f"NameOfExpression('{key}')", f"EnterVolume('{TOP_COPPER_NAME}')", "Operation('VolumeValue')", "Operation('Integrate')"]
            entry, value = _calc_attempt(ops, f"pmdos_dc_ohmic_{idx}", f"pmdos_dc_ohmic_{idx}.fld", key, "Integrate")
            fc_info["ohmic_attempts"].append(entry)
            if entry.get("ok") and value is not None and value > 0.0:
                break
        if not any(a.get("ok") and (_safe_float(a.get("parsed_value")) or 0.0) > 0.0 for a in fc_info["ohmic_attempts"]):
            for idx, qty in enumerate(("Ohmic_Loss", "Ohmic-Loss", "OhmicLoss", "ohmic_loss")):
                ops = [f"Fundamental_Quantity('{qty}')", f"EnterVolume('{TOP_COPPER_NAME}')", "Operation('VolumeValue')", "Operation('Integrate')"]
                entry, value = _calc_attempt(ops, f"pmdos_dc_ohmic_f{idx}", f"pmdos_dc_ohmic_f{idx}.fld", qty, "Integrate")
                entry["fundamental_quantity"] = True
                fc_info["ohmic_attempts"].append(entry)
                if entry.get("ok") and value is not None and value > 0.0:
                    break

        voltage_expr_candidates: list[str] = []
        for key in voltage_keys[:2] + ["Voltage"]:
            if key not in voltage_expr_candidates:
                voltage_expr_candidates.append(key)
        for idx, key in enumerate(voltage_expr_candidates[:3]):
            ops = [f"NameOfExpression('{key}')", f"EnterVolume('{TOP_COPPER_NAME}')", "Operation('VolumeValue')", "Operation('Maximum')"]
            entry, value = _calc_attempt(ops, f"pmdos_dc_vmax_{idx}", f"pmdos_dc_vmax_{idx}.fld", key, "Maximum")
            fc_info["voltage_attempts"].append(entry)
            if entry.get("ok") and value is not None and value >= 0.0:
                break
        if not any(a.get("ok") for a in fc_info["voltage_attempts"]):
            for idx, qty in enumerate(("Voltage", "Phi")):
                ops = [f"Fundamental_Quantity('{qty}')", f"EnterVolume('{TOP_COPPER_NAME}')", "Operation('VolumeValue')", "Operation('Maximum')"]
                entry, value = _calc_attempt(ops, f"pmdos_dc_vmax_f{idx}", f"pmdos_dc_vmax_f{idx}.fld", qty, "Maximum")
                entry["fundamental_quantity"] = True
                fc_info["voltage_attempts"].append(entry)
                if entry.get("ok") and value is not None and value >= 0.0:
                    break

    # ---- 4) raw *.sd scan for Ohmic-like tags ---------------------------------
    try:
        results_root = workdir / f"{config.project_name}.aedtresults"
        if results_root.exists():
            for path in sorted(results_root.rglob("*.sd")):
                if not path.is_file():
                    continue
                text = path.read_text(encoding="utf-8", errors="replace")
                parsed = _parse_sd_ohmic_values(text)
                for expr_name, values in parsed.items():
                    for value in values:
                        if value > 0.0:
                            out["sd_ohmic_candidates"].append(
                                {
                                    "relative_path": path.relative_to(workdir).as_posix(),
                                    "size_bytes": int(path.stat().st_size),
                                    "sha256": via_live.sha256_file(path),
                                    "expression": expr_name,
                                    "value_w": value,
                                }
                            )
    except Exception as exc:
        out["errors"].append(f"sd scan: {type(exc).__name__}: {exc}"[:300])

    return out


def summarize_dc_postprocess(post: Any) -> dict[str, Any]:
    """Derive candidates/selection/crosscheck from raw postprocess evidence (pure, testable)."""
    post = post if isinstance(post, dict) else {}
    definitions: list[dict[str, Any]] = []
    ohmic_candidates: list[dict[str, Any]] = []
    voltage_candidates: list[dict[str, Any]] = []

    fc = post.get("fields_calculator") if isinstance(post.get("fields_calculator"), dict) else {}
    for attempt in fc.get("ohmic_attempts") or []:
        if not isinstance(attempt, dict):
            continue
        value = _safe_float(attempt.get("parsed_value"))
        entry = {
            "source": "fields_calculator_volume_integral",
            "expression": str(attempt.get("source_expression")),
            "operation": str(attempt.get("operation") or "Integrate"),
            "value_w": value,
            "fld_file": attempt.get("fld_file"),
            "fld_sha256": attempt.get("fld_sha256"),
            "ok": bool(attempt.get("ok") and value is not None and value > 0.0 and attempt.get("operation") == "Integrate"),
        }
        definitions.append(entry)
        ohmic_candidates.append(entry)
    for attempt in fc.get("voltage_attempts") or []:
        if not isinstance(attempt, dict):
            continue
        value = _safe_float(attempt.get("parsed_value"))
        entry = {
            "source": "fields_calculator_volume_max_voltage",
            "expression": str(attempt.get("source_expression")),
            "operation": str(attempt.get("operation") or "Maximum"),
            "value_v": value,
            "fld_file": attempt.get("fld_file"),
            "fld_sha256": attempt.get("fld_sha256"),
            "ok": bool(attempt.get("ok") and value is not None and value >= 0.0 and attempt.get("operation") == "Maximum"),
        }
        definitions.append(entry)
        voltage_candidates.append(entry)

    for _key, item in sorted((post.get("report_extractions") or {}).items()):
        if not isinstance(item, dict) or not item.get("ok"):
            continue
        expr = str(item.get("expression") or "")
        el = expr.lower()
        value = _safe_float(item.get("value_si"))
        base_entry = {
            "source": f"pyaedt_report:{item.get('report_category')}",
            "expression": expr,
            "report_category": item.get("report_category"),
            "setup_sweep_name": item.get("setup_sweep_name"),
            "value_si": value,
            "context": item.get("context"),
        }
        if value is not None and value > 0.0 and any(tok in el for tok in ("ohmic", "loss", "power")):
            entry = dict(base_entry)
            entry["value_w"] = value
            entry["ok"] = True
            definitions.append(entry)
            ohmic_candidates.append(entry)
        if value is not None and ("voltage" in el or "potential" in el) and "loss" not in el:
            entry = dict(base_entry)
            entry["value_v"] = value
            entry["ok"] = True
            definitions.append(entry)
            voltage_candidates.append(entry)
        if value is not None and "current" in el and "density" not in el:
            entry = dict(base_entry)
            entry["value_a"] = value
            entry["ok"] = True
            definitions.append(entry)

    for item in post.get("sd_ohmic_candidates") or []:
        if not isinstance(item, dict):
            continue
        value = _safe_float(item.get("value_w"))
        if value is not None and value > 0.0:
            entry = {
                "source": "raw_sd",
                "expression": str(item.get("expression") or "Ohmic_Loss"),
                "value_w": value,
                "relative_path": item.get("relative_path"),
                "sha256": item.get("sha256"),
                "ok": True,
            }
            definitions.append(entry)
            ohmic_candidates.append(entry)

    def _pick(cands: list[dict[str, Any]], predicates: list[Any]) -> dict[str, Any] | None:
        for predicate in predicates:
            for cand in cands:
                if cand.get("ok") and predicate(cand):
                    return cand
        for cand in cands:
            if cand.get("ok"):
                return cand
        return None

    selected = _pick(
        ohmic_candidates,
        [
            lambda c: c.get("source") == "fields_calculator_volume_integral",
            lambda c: str(c.get("source", "")).startswith("pyaedt_report:") and "ohmic" in str(c.get("expression", "")).lower(),
            lambda c: str(c.get("source", "")).startswith("pyaedt_report:"),
            lambda c: c.get("source") == "raw_sd",
        ],
    )
    groups: dict[str, float] = {}
    for cand in ohmic_candidates:
        if not cand.get("ok"):
            continue
        group = str(cand.get("source", "")).split(":")[0]
        if group not in groups:
            groups[group] = float(cand["value_w"])
    crosscheck: dict[str, Any] = {
        "available": len(groups) >= 2,
        "groups_w": groups,
        "selected_w": selected.get("value_w") if selected else None,
        "max_relative_difference": None,
        "tolerance_relative": OHMIC_CROSSCHECK_REL,
        "single_source": len(groups) <= 1,
        "passed": True,
    }
    if len(groups) >= 2 and selected is not None:
        base = float(selected["value_w"])
        rels = [abs(v - base) / abs(base) for v in groups.values()] if base else []
        max_rel = max(rels) if rels else None
        crosscheck["max_relative_difference"] = max_rel
        crosscheck["passed"] = bool(max_rel is not None and max_rel <= OHMIC_CROSSCHECK_REL + 1e-12)
        crosscheck["single_source"] = False
    elif not groups:
        crosscheck["passed"] = False
        crosscheck["single_source"] = False

    selected_v = _pick(
        voltage_candidates,
        [
            lambda c: c.get("source") == "fields_calculator_volume_max_voltage",
            lambda c: str(c.get("source", "")).startswith("pyaedt_report:"),
        ],
    )
    return {
        "attempted": bool(post.get("attempted", False)),
        "ok": bool(selected is not None),
        "setup_sweep_name": post.get("setup_sweep_name"),
        "report_types": post.get("report_types") or [],
        "report_enumeration": post.get("report_enumeration") if isinstance(post.get("report_enumeration"), dict) else {},
        "report_extractions": post.get("report_extractions") if isinstance(post.get("report_extractions"), dict) else {},
        "fields_calculator": fc,
        "sd_ohmic_candidates": post.get("sd_ohmic_candidates") or [],
        "candidates": definitions,
        "ohmic_candidates": ohmic_candidates,
        "selected_ohmic_loss_w": _safe_float(selected.get("value_w")) if selected else None,
        "selected_source": selected.get("source") if selected else None,
        "selected_expression": selected.get("expression") if selected else None,
        "ohmic_crosscheck": crosscheck,
        "voltage_candidates": voltage_candidates,
        "selected_terminal_voltage_v": _safe_float(selected_v.get("value_v")) if selected_v else None,
        "terminal_voltage_source": (selected_v.get("source") if selected_v else None),
        "errors": [str(e)[:300] for e in (post.get("errors") or [])],
        "notes": [str(e)[:300] for e in (post.get("notes") or [])],
    }


# ---------------------------------------------------------------------------
# Live DC Conduction runner (only reached with --execute in the managed child)
# ---------------------------------------------------------------------------
class _DcRunnerBlocked(Exception):
    """Raised internally when the static DC Conduction API check fails before launch."""


def _execute_live_dc(config: ViaDCConfig, workdir: Path, *, progress: Any | None = None) -> dict[str, Any]:
    """One real non-graphical Maxwell 3D DC Conduction attempt.  Never raises."""
    started = utc_now()
    base = config.base_via3d_config
    result: dict[str, Any] = {
        "schema_version": "maxwell_via3d_dc_runner_result_v1",
        "status": RUNNER_STATUS_FAILED,
        "solver": "Ansys Maxwell 3D DC Conduction (PyAEDT)",
        "execute_requested": True,
        "executed": True,
        "session_opened": False,
        "model_built": False,
        "project_saved": False,
        "project_saved_after_solve": False,
        "solve_executed": False,
        "solve_completed": False,
        "analyze_called": False,
        "analyze_calls": 0,
        "analyze_returned": None,
        "is_solved": None,
        "desktop_released": None,
        "verified_live": False,
        "is_solver_result": False,
        "hardware_release_status": HARDWARE_RELEASE_STATUS,
        "workdir": str(workdir),
        "project_file": str(workdir / f"{config.project_name}.aedt"),
        "pyaedt_version": None,
        "aedt_version_requested": config.aedt_version,
        "aedt_version_id_runtime": None,
        "aedt_process_id": None,
        "runtime_solution_type": None,
        "runtime_design_type": None,
        "dc_api_check": None,
        "model_units_readback": None,
        "material_conductivity_readback_s_per_m": None,
        "united_copper_object": None,
        "object_names_after_unite": None,
        "object_names_after_region": None,
        "region": {"created": False, "reason": "DC Conduction solves current inside conductors; Region not required (AEDT 2026 R1 example/help)"},
        "eddy_effects": {"called": False, "reason": "not applicable to DC Conduction"},
        "terminal_face_ids": {},
        "terminal_props": {},
        "boundary_names": None,
        "mesh_op_name": None,
        "mesh_operation_names": None,
        "setup_props_before": {},
        "setup_props_requested": {},
        "setup_props_readback": {},
        "setup_props_after": {},
        "profile_entries": [],
        "profile_error": None,
        "mesh_stats_file": None,
        "mesh_stats_text": None,
        "mesh_stats_error": None,
        "convergence_file": None,
        "convergence_text": None,
        "convergence_error": None,
        "postprocess": None,
        "aedt_messages": [],
        "messages_error": None,
        "calls": [],
        "warnings": [],
        "error": None,
        "error_stage": None,
        "release_error": None,
        "started_at_utc": started,
        "finished_at_utc": None,
        "note": "",
    }
    calls: list[dict[str, Any]] = result["calls"]

    def _emit(stage: str, **details: Any) -> None:
        if progress is not None:
            try:
                progress(stage, _json_safe(details))
            except Exception:
                pass

    m3d: Any = None
    setup: Any = None
    messages_captured = False
    stage = "workdir"
    try:
        workdir.mkdir(parents=True, exist_ok=True)
        if not workdir.is_dir():
            raise NotADirectoryError(str(workdir))

        stage = "import"
        import ansys.aedt.core as aedt_core  # type: ignore

        result["pyaedt_version"] = str(getattr(aedt_core, "__version__", None))
        stage = "api_check"
        api_check = _check_dc_api_static(aedt_core)
        result["dc_api_check"] = api_check
        if not api_check.get("ok"):
            result["status"] = RUNNER_STATUS_BLOCKED
            result["error_stage"] = "api_check"
            result["error"] = "DC Conduction API check failed before launch: " + "; ".join(api_check.get("missing") or [])
            result["note"] = "BLOCKED: installed PyAEDT does not expose the required DC Conduction API; AEDT was not launched."
            _emit("api_check_failed", missing=api_check.get("missing"))
            raise _DcRunnerBlocked(result["error"])
        _emit("api_check_ok")

        # ---- construct Maxwell 3D DC Conduction session ----------------------
        stage = "construct"
        init_kwargs = {
            "project": result["project_file"],
            "design": config.design_name,
            "solution_type": "DC Conduction",
            "version": config.aedt_version,
            "non_graphical": True,
            "new_desktop": True,
            "close_on_exit": True,
        }
        m3d = aedt_core.Maxwell3d(**init_kwargs)
        calls.append({"target": "ansys.aedt.core.Maxwell3d", "kwargs": _json_safe(init_kwargs)})
        if m3d is None:
            raise RuntimeError("Maxwell3d(...) returned None")
        result["session_opened"] = True
        try:
            result["runtime_solution_type"] = str(getattr(m3d, "solution_type", None))
        except Exception as exc:
            result["warnings"].append(f"reading m3d.solution_type failed: {exc!r}")
        try:
            result["runtime_design_type"] = str(getattr(m3d, "design_type", None))
        except Exception:
            result["runtime_design_type"] = None
        desktop = getattr(m3d, "desktop_class", None)
        try:
            pid_raw = getattr(desktop, "aedt_process_id", None)
            result["aedt_process_id"] = int(pid_raw) if pid_raw is not None else None
        except (TypeError, ValueError):
            result["aedt_process_id"] = None
        if desktop is not None:
            result["aedt_version_id_runtime"] = str(getattr(desktop, "aedt_version_id", None) or "") or None
        _emit(
            "session_constructed",
            runtime_solution_type=result["runtime_solution_type"],
            aedt_process_id=result["aedt_process_id"],
        )

        # ---- model units / material -----------------------------------------
        stage = "model_units"
        m3d.modeler.model_units = "mm"
        calls.append({"target": "m3d.modeler.model_units", "kwargs": {"value": "mm"}})
        units_readback = str(getattr(m3d.modeler, "model_units", ""))
        result["model_units_readback"] = units_readback
        if units_readback != "mm":
            raise RuntimeError(f"modeler.model_units readback is {units_readback!r}, expected 'mm'")

        stage = "material"
        material = m3d.materials.add_material(config.copper_material_name)
        calls.append({"target": "m3d.materials.add_material", "kwargs": {"name": config.copper_material_name}})
        if material is None or material is False:
            raise RuntimeError("materials.add_material returned falsy")
        material.conductivity = config.copper_conductivity_s_per_m
        calls.append({"target": "material.conductivity", "kwargs": {"value_s_per_m": config.copper_conductivity_s_per_m}})
        mat_updated = material.update()
        calls.append({"target": "material.update", "kwargs": {}})
        if mat_updated is False:
            raise RuntimeError("material.update returned False")
        cond_probe = getattr(material, "conductivity", None)
        cond_probe = getattr(cond_probe, "value", cond_probe)
        try:
            cond_readback: float | None = float(cond_probe)
        except (TypeError, ValueError):
            cond_readback = None
        result["material_conductivity_readback_s_per_m"] = cond_readback
        if cond_readback is not None and not math.isclose(cond_readback, config.copper_conductivity_s_per_m, rel_tol=1e-9):
            raise RuntimeError(
                f"material conductivity readback {cond_readback} S/m != requested {config.copper_conductivity_s_per_m} S/m"
            )
        _emit("material_ready", conductivity_readback_s_per_m=cond_readback)

        # ---- geometry: identical copper coupon primitives / booleans --------
        mm = _runner._to_mm
        stage = "geometry:top_copper"
        top_origin = [0.0, mm(-base.top_copper_width_m / 2.0), mm(base.top_copper_z_min_m)]
        top_sizes = [mm(base.top_copper_length_m), mm(base.top_copper_width_m), mm(base.top_copper_thickness_m)]
        box = m3d.modeler.create_box(origin=top_origin, sizes=top_sizes, name=TOP_COPPER_NAME, material=config.copper_material_name)
        calls.append({"target": "m3d.modeler.create_box", "kwargs": {"origin": top_origin, "sizes": top_sizes, "name": TOP_COPPER_NAME, "material": config.copper_material_name}})
        if not box:
            raise RuntimeError("modeler.create_box(top_copper) returned falsy")

        stage = "geometry:bottom_copper"
        bottom_origin = [0.0, mm(-base.bottom_copper_width_m / 2.0), 0.0]
        bottom_sizes = [mm(base.bottom_copper_length_m), mm(base.bottom_copper_width_m), mm(base.bottom_copper_thickness_m)]
        box = m3d.modeler.create_box(origin=bottom_origin, sizes=bottom_sizes, name=_runner.BOTTOM_COPPER_NAME, material=config.copper_material_name)
        calls.append({"target": "m3d.modeler.create_box", "kwargs": {"origin": bottom_origin, "sizes": bottom_sizes, "name": _runner.BOTTOM_COPPER_NAME, "material": config.copper_material_name}})
        if not box:
            raise RuntimeError("modeler.create_box(bottom_copper) returned falsy")

        barrel_height = mm(config.via_barrel_length_m)
        barrel_names: list[str] = []
        for idx, (cx, cy) in enumerate(base.via_centers_resolved_m):
            via_base = [mm(cx), mm(cy), 0.0]
            outer_name = _runner._via_barrel_name(idx)
            hole_name = _runner._via_hole_name(idx)
            cutout_name = _runner._via_cutout_name(idx)
            barrel_names.append(outer_name)

            stage = f"geometry:via_{idx}_barrel_outer"
            outer_kwargs = {
                "orientation": "Z",
                "origin": list(via_base),
                "radius": mm(config.via_outer_radius_m),
                "height": barrel_height,
                "num_sides": 0,
                "name": outer_name,
                "material": config.copper_material_name,
            }
            outer_cyl = m3d.modeler.create_cylinder(**outer_kwargs)
            calls.append({"target": "m3d.modeler.create_cylinder", "kwargs": dict(outer_kwargs)})
            if not outer_cyl:
                raise RuntimeError(f"modeler.create_cylinder({outer_name}) returned falsy")

            stage = f"geometry:via_{idx}_hole"
            hole_kwargs = {
                "orientation": "Z",
                "origin": list(via_base),
                "radius": mm(config.via_inner_radius_m),
                "height": barrel_height,
                "num_sides": 0,
                "name": hole_name,
                "material": "vacuum",
            }
            hole_cyl = m3d.modeler.create_cylinder(**hole_kwargs)
            calls.append({"target": "m3d.modeler.create_cylinder", "kwargs": dict(hole_kwargs)})
            if not hole_cyl:
                raise RuntimeError(f"modeler.create_cylinder({hole_name}) returned falsy")

            stage = f"geometry:via_{idx}_subtract_hole"
            subtract_kwargs = {"blank_list": [outer_name], "tool_list": [hole_name], "keep_originals": False}
            ok = m3d.modeler.subtract(**subtract_kwargs)
            calls.append({"target": "m3d.modeler.subtract", "kwargs": dict(subtract_kwargs)})
            if not ok:
                raise RuntimeError(f"modeler.subtract(hole from {outer_name}) returned falsy")

            stage = f"geometry:via_{idx}_plate_cutout"
            cutout_kwargs = {
                "orientation": "Z",
                "origin": list(via_base),
                "radius": mm(config.via_outer_radius_m),
                "height": barrel_height,
                "num_sides": 0,
                "name": cutout_name,
                "material": "vacuum",
            }
            cutout_cyl = m3d.modeler.create_cylinder(**cutout_kwargs)
            calls.append({"target": "m3d.modeler.create_cylinder", "kwargs": dict(cutout_kwargs)})
            if not cutout_cyl:
                raise RuntimeError(f"modeler.create_cylinder({cutout_name}) returned falsy")

            stage = f"geometry:via_{idx}_subtract_plate_cutout"
            cut_kwargs = {
                "blank_list": [TOP_COPPER_NAME, _runner.BOTTOM_COPPER_NAME],
                "tool_list": [cutout_name],
                "keep_originals": False,
            }
            ok = m3d.modeler.subtract(**cut_kwargs)
            calls.append({"target": "m3d.modeler.subtract", "kwargs": dict(cut_kwargs)})
            if not ok:
                raise RuntimeError(f"modeler.subtract(plate cutout for via {idx}) returned falsy")
            _emit(f"geometry_via_{idx}_done", object_names=_runner._object_names(m3d))

        stage = "geometry:unite"
        unite_assignment = [TOP_COPPER_NAME, _runner.BOTTOM_COPPER_NAME] + barrel_names
        united = m3d.modeler.unite(assignment=unite_assignment, purge=False, keep_originals=False)
        calls.append({"target": "m3d.modeler.unite", "kwargs": {"assignment": list(unite_assignment), "purge": False, "keep_originals": False}})
        if not united:
            raise RuntimeError("modeler.unite returned falsy")
        result["united_copper_object"] = str(united)
        result["object_names_after_unite"] = _runner._object_names(m3d)
        result["object_names_after_region"] = result["object_names_after_unite"]
        _emit("geometry_united", united_copper_object=result["united_copper_object"], object_names=result["object_names_after_unite"])

        # NOTE: no Region object and no eddy_effects_on call for DC Conduction.

        # ---- excitations: 1 A Current on top x-min face + Sink on bottom x-min face ----
        stage = "terminals"
        top_center = [0.0, 0.0, mm(base.top_copper_z_min_m + base.top_copper_thickness_m / 2.0)]
        bottom_center = [0.0, 0.0, mm(base.bottom_copper_thickness_m / 2.0)]
        top_face_id = _runner._select_face_id_near(m3d, TOP_COPPER_NAME, top_center)
        bottom_face_id = _runner._select_face_id_near(m3d, TOP_COPPER_NAME, bottom_center)
        if top_face_id == bottom_face_id:
            raise RuntimeError("top and bottom terminal face selection returned the same face id")
        result["terminal_face_ids"] = {"top_in": top_face_id, "bottom_out": bottom_face_id}
        in_kwargs = {
            "assignment": [top_face_id],
            "amplitude": f"{config.current_a:.12g}A",
            "swap_direction": False,
            "name": TERMINAL_IN_NAME,
        }
        b_in = m3d.assign_current(**in_kwargs)
        calls.append({"target": "m3d.assign_current", "kwargs": _json_safe(in_kwargs)})
        if not b_in:
            raise RuntimeError("assign_current(I_in) returned falsy")
        sink_kwargs = {"assignment": [bottom_face_id], "name": SINK_NAME}
        b_sink = m3d.assign_sink(**sink_kwargs)
        calls.append({"target": "m3d.assign_sink", "kwargs": _json_safe(sink_kwargs)})
        if not b_sink:
            raise RuntimeError("assign_sink(Sink_out) returned falsy")
        try:
            result["terminal_props"] = {
                TERMINAL_IN_NAME: _json_safe(dict(getattr(b_in, "props", {}) or {})),
                SINK_NAME: _json_safe(dict(getattr(b_sink, "props", {}) or {})),
            }
        except Exception as exc:
            result["warnings"].append(f"reading terminal props failed: {exc!r}")
        try:
            boundary_names = []
            for b in list(getattr(m3d, "boundaries", []) or []):
                boundary_names.append(str(getattr(b, "name", b)))
            result["boundary_names"] = boundary_names
        except Exception as exc:
            result["warnings"].append(f"reading boundary names failed: {exc!r}")
        _emit("terminals_assigned", terminal_face_ids=result["terminal_face_ids"], terminal_props=result["terminal_props"])

        # ---- length mesh inside copper (same coarse settings) ----------------
        if config.mesh_max_length_m is not None or config.mesh_max_elements is not None:
            stage = "mesh"
            mesh_kwargs = {
                "assignment": [TOP_COPPER_NAME],
                "inside_selection": True,
                "maximum_length": None if config.mesh_max_length_m is None else f"{mm(config.mesh_max_length_m):.12g}mm",
                "maximum_elements": config.mesh_max_elements,
                "name": MESH_OP_NAME,
            }
            mesh_op = m3d.mesh.assign_length_mesh(**mesh_kwargs)
            calls.append({"target": "m3d.mesh.assign_length_mesh", "kwargs": _json_safe(mesh_kwargs)})
            if mesh_op is None or mesh_op is False:
                raise RuntimeError("mesh.assign_length_mesh returned falsy")
            result["mesh_op_name"] = str(getattr(mesh_op, "name", mesh_op))
            try:
                result["mesh_operation_names"] = _json_safe(list(getattr(m3d.mesh, "meshoperation_names", []) or []))
            except Exception:
                pass
            _emit("mesh_assigned", mesh_op_name=result["mesh_op_name"])

        # ---- DC Conduction setup ---------------------------------------------
        stage = "setup"
        setup_kwargs = {"name": config.setup_name, "setup_type": "DC Conduction"}
        setup = m3d.create_setup(**setup_kwargs)
        calls.append({"target": "m3d.create_setup", "kwargs": dict(setup_kwargs)})
        if not setup:
            raise RuntimeError("create_setup(setup_type='DC Conduction') returned falsy")
        props = setup.props
        try:
            result["setup_props_before"] = _json_safe(dict(props))
        except Exception as exc:
            result["warnings"].append(f"reading setup props before update failed: {exc!r}")
        requested_props = {
            "MaximumPasses": config.maximum_passes,
            "MinimumPasses": config.minimum_passes,
            "MinimumConvergedPasses": config.minimum_converged_passes,
            "PercentError": config.percent_error,
            "PercentRefinement": config.percent_refinement,
        }
        for key, value in requested_props.items():
            props[key] = value
        calls.append({"target": "setup.props", "kwargs": dict(requested_props)})
        setup.update()
        calls.append({"target": "setup.update", "kwargs": {}})
        result["setup_props_requested"] = dict(requested_props)
        try:
            result["setup_props_after"] = _json_safe(dict(props))
            readback = {}
            for key in (
                "MaximumPasses",
                "MinimumPasses",
                "MinimumConvergedPasses",
                "PercentError",
                "PercentRefinement",
                "PercentRefinement",
                "SolveMatrixAtLast",
                "UseNonLinearIterNum",
                "UseIterativeSolver",
                "RelativeResidual",
                "NonLinearResidual",
                "SolveFieldOnly",
                "Enabled",
            ):
                if key in props:
                    readback[key] = _json_safe(props.get(key))
            result["setup_props_readback"] = readback
        except Exception as exc:
            result["warnings"].append(f"reading setup props readback failed: {exc!r}")
        _emit("setup_updated", setup_props_readback=result.get("setup_props_readback"))

        # ---- save before solve ------------------------------------------------
        stage = "save_before_solve"
        save_kwargs = {"file_name": result["project_file"], "overwrite": True}
        saved = m3d.save_project(**save_kwargs)
        calls.append({"target": "m3d.save_project", "kwargs": dict(save_kwargs)})
        if not saved:
            raise RuntimeError("save_project returned falsy before analyze")
        result["project_saved"] = True
        result["model_built"] = True
        _emit("saved_before_solve")

        # ---- the ONLY analyze call in this script -----------------------------
        stage = "analyze"
        analyze_kwargs = {"setup": config.setup_name, "blocking": True, "cores": config.cores}
        result["analyze_called"] = True
        result["analyze_calls"] = result["analyze_calls"] + 1
        result["solve_executed"] = True
        _emit("analyze_started", analyze_kwargs=dict(analyze_kwargs))
        analyze_ret = m3d.analyze(**analyze_kwargs)
        calls.append({"target": "m3d.analyze", "kwargs": dict(analyze_kwargs)})
        result["analyze_returned"] = bool(analyze_ret)
        messages_captured = _runner._capture_aedt_messages(m3d, result)
        _emit("analyze_returned", analyze_returned=bool(analyze_ret))
        if not analyze_ret:
            raise RuntimeError(f"m3d.analyze returned falsy ({analyze_ret!r})")

        stage = "post_solve_check"
        is_solved_value = bool(setup.is_solved)
        result["is_solved"] = is_solved_value
        if not is_solved_value:
            raise RuntimeError("setup.is_solved is False after analyze(); no solution data to accept")
        result["solve_completed"] = True
        _emit("solve_confirmed", is_solved=True)

        # ---- diagnostics (best effort, never fail the run) -------------------
        _runner._capture_profile_entries(m3d, config.setup_name, result)
        _runner._capture_solved_diagnostics(m3d, config, workdir, result)
        _emit("diagnostics_done")

        stage = "save_after_solve"
        save2_kwargs = {"file_name": result["project_file"], "overwrite": True}
        try:
            saved2 = m3d.save_project(**save2_kwargs)
            calls.append({"target": "m3d.save_project", "kwargs": dict(save2_kwargs)})
            result["project_saved_after_solve"] = bool(saved2)
            if not saved2:
                result["warnings"].append("save_project after solve returned falsy")
        except Exception as exc:
            calls.append({"target": "m3d.save_project", "kwargs": dict(save2_kwargs), "error": repr(exc)})
            result["warnings"].append(f"save_project after solve failed: {exc!r}")

        # ---- DC post-processing extraction (best effort) ---------------------
        stage = "postprocess"
        try:
            result["postprocess"] = _json_safe(_collect_dc_postprocess_raw(m3d, config, workdir))
        except Exception as exc:
            result["postprocess"] = {"attempted": True, "errors": [f"{type(exc).__name__}: {exc}"[:300]]}
        _emit("postprocess_done")
    except _DcRunnerBlocked:
        pass
    except Exception as exc:
        result["error_stage"] = stage
        result["error"] = f"{type(exc).__name__}: {exc}"
        _emit("runner_exception", error_stage=stage, error=result["error"])
    finally:
        if m3d is not None:
            if not messages_captured:
                _runner._capture_aedt_messages(m3d, result)
            _emit("releasing_desktop")
            release_kwargs = {"close_projects": True, "close_desktop": True}
            try:
                released = m3d.release_desktop(**release_kwargs)
                calls.append({"target": "m3d.release_desktop", "kwargs": dict(release_kwargs)})
                result["desktop_released"] = bool(released)
                if not released:
                    if result["error"] is None:
                        result["error_stage"] = "release_desktop"
                        result["error"] = "release_desktop returned falsy"
                    else:
                        result["release_error"] = "release_desktop returned falsy"
            except Exception as exc:
                calls.append({"target": "m3d.release_desktop", "kwargs": dict(release_kwargs), "error": repr(exc)})
                result["desktop_released"] = False
                result["release_error"] = f"{type(exc).__name__}: {exc}"
                if result["error"] is None:
                    result["error_stage"] = "release_desktop"
                    result["error"] = result["release_error"]
            _emit("desktop_released", desktop_released=result.get("desktop_released"))
        else:
            result["desktop_released"] = None

    if result["status"] != RUNNER_STATUS_BLOCKED:
        if result["error"] is None and result["solve_completed"]:
            result["status"] = RUNNER_STATUS_SOLVED
            result["note"] = (
                "Raw live Maxwell 3D DC Conduction solve completed (analyze returned True, setup.is_solved True). "
                "Parent post-checks decide VERIFIED_LIVE_DC vs UNVERIFIED_LIVE; this runner never self-certifies."
            )
        else:
            result["status"] = RUNNER_STATUS_FAILED
            if result["error"] is None:
                result["error"] = "live attempt ended without a completed, confirmed DC Conduction solve"
                result["error_stage"] = result["error_stage"] or "unknown"
            result["note"] = "Live DC Conduction attempt FAILED; the recorded error is real. No solver result is claimed."
    result["finished_at_utc"] = utc_now()
    try:
        write_json_atomic(workdir / "dc_runner_result.json", _json_safe(result))
    except Exception as exc:
        result["warnings"].append(f"runner result write failed: {type(exc).__name__}: {exc}")
    return result


def run_dc_live(config: ViaDCConfig, workdir: Path, *, progress: Any | None = None) -> dict[str, Any]:
    if not isinstance(config, ViaDCConfig):
        raise TypeError("config must be a ViaDCConfig instance")
    return _execute_live_dc(config, workdir, progress=progress)


# ---------------------------------------------------------------------------
# Raw workdir collection (parent side)
# ---------------------------------------------------------------------------
def _empty_raw_data() -> dict[str, Any]:
    return {
        "results_root_exists": False,
        "profile_files": [],
        "profile_file": None,
        "profile_text": "",
        "adaptive_passes": [],
        "profile_converged_footnote": None,
        "mesh_stats_text": None,
        "mesh_statistics": {"total_mesh_elements": None, "objects": {}},
        "convergence_text": None,
        "sd_files": [],
        "fld_files": [],
    }


def collect_raw_workdir_data(workdir: Path, config: ViaDCConfig, runner_result: dict[str, Any] | None) -> dict[str, Any]:
    rr = runner_result if isinstance(runner_result, dict) else {}
    workdir = Path(workdir)
    results_root = workdir / f"{config.project_name}.aedtresults"
    out = _empty_raw_data()
    out["results_root_exists"] = bool(results_root.exists())
    if not workdir.exists():
        return out

    profiles = sorted(results_root.rglob("*.profile")) if results_root.exists() else []
    profile_files = [p.relative_to(workdir).as_posix() for p in profiles if p.is_file()]
    out["profile_files"] = profile_files
    chosen_profile: Path | None = None
    chosen_text = ""
    chosen_passes: list[dict[str, Any]] = []
    for path in profiles:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        passes = parse_adaptive_passes(text)
        if chosen_profile is None or (passes and not chosen_passes):
            chosen_profile, chosen_text, chosen_passes = path, text, passes
        if passes:
            break
    if chosen_profile is not None:
        out["profile_file"] = chosen_profile.relative_to(workdir).as_posix()
        out["profile_text"] = chosen_text
        out["adaptive_passes"] = chosen_passes
        out["profile_converged_footnote"] = "Adaptive Passes converged" in chosen_text

    mesh_text = rr.get("mesh_stats_text") if isinstance(rr.get("mesh_stats_text"), str) and rr.get("mesh_stats_text") else None
    if not mesh_text:
        ms_path = workdir / f"{config.project_name}_meshstats.ms"
        if ms_path.is_file():
            try:
                mesh_text = ms_path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                mesh_text = None
    out["mesh_stats_text"] = mesh_text
    out["mesh_statistics"] = parse_mesh_stats(mesh_text) if mesh_text else {"total_mesh_elements": None, "objects": {}}

    conv_text = rr.get("convergence_text") if isinstance(rr.get("convergence_text"), str) and rr.get("convergence_text") else None
    if not conv_text:
        conv_path = workdir / "convergence.prop"
        if conv_path.is_file():
            try:
                conv_text = conv_path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                conv_text = None
    out["convergence_text"] = conv_text

    if results_root.exists():
        sd_files: list[dict[str, Any]] = []
        for path in sorted(results_root.rglob("*.sd")):
            if not path.is_file():
                continue
            try:
                raw = path.read_bytes()
                text = raw.decode("utf-8", errors="replace")
                sd_files.append(
                    {
                        "relative_path": path.relative_to(workdir).as_posix(),
                        "size_bytes": len(raw),
                        "sha256": hashlib.sha256(raw).hexdigest(),
                        "excerpt": _sanitize_text(text[:1200], workdir),
                    }
                )
            except OSError:
                continue
        out["sd_files"] = sd_files[:24]

    fld_files: list[dict[str, Any]] = []
    for path in sorted(workdir.rglob("*.fld")):
        if not path.is_file():
            continue
        try:
            raw = path.read_bytes()
            text = raw.decode("utf-8", errors="replace")
            fld_files.append(
                {
                    "relative_path": path.relative_to(workdir).as_posix(),
                    "size_bytes": len(raw),
                    "sha256": hashlib.sha256(raw).hexdigest(),
                    "excerpt_tail": _sanitize_text(text[-700:], workdir),
                    "parsed_value": _parse_fld_value(text),
                }
            )
        except OSError:
            continue
    out["fld_files"] = fld_files[:12]
    return out


# ---------------------------------------------------------------------------
# Case record construction
# ---------------------------------------------------------------------------
def _chk(passed: Any, required: bool, detail: Any, **extra: Any) -> dict[str, Any]:
    out = {"passed": bool(passed), "required": bool(required), "detail": detail}
    out.update(extra)
    return out


def _comparison(r_dc_ohm: float, reference_ohm: float, *, reference_name: str) -> dict[str, Any]:
    ratio = r_dc_ohm / reference_ohm if reference_ohm else None
    return {
        "reference_name": reference_name,
        "r_dc_ohm": r_dc_ohm,
        "r_dc_mohm": r_dc_ohm * 1e3,
        "reference_ohm": reference_ohm,
        "reference_mohm": reference_ohm * 1e3,
        "ratio": ratio,
        "relative_difference_pct": ((ratio - 1.0) * 100.0) if ratio is not None else None,
        "r_dc_le_reference": bool(r_dc_ohm <= reference_ohm),
    }


def build_case_record(
    *,
    spec: dict[str, Any],
    workdir: Path,
    config: ViaDCConfig,
    references: dict[str, Any] | None,
    runner_result: dict[str, Any] | None,
    child_status: dict[str, Any] | None,
    child_exit_code: int | None,
    timed_out: bool,
    timebox_s: float,
    effective_timebox_s: float,
    timebox_limited_by_budget: bool,
    checkpoints: list[dict[str, Any]],
    timeout_last_stage: str | None,
    child_log_tail: list[str],
    process_info: dict[str, Any],
    started_at_utc: str,
    finished_at_utc: str,
    elapsed_s: float,
    memory_before: dict[str, Any] | None = None,
    memory_after: dict[str, Any] | None = None,
) -> dict[str, Any]:
    rr = runner_result if isinstance(runner_result, dict) else {}
    runner_present = bool(rr)
    current_a = float(config.current_a)
    if runner_present or workdir.exists():
        raw = collect_raw_workdir_data(workdir, config, rr)
    else:
        raw = _empty_raw_data()
    post = _sanitize_obj(summarize_dc_postprocess(rr.get("postprocess") if isinstance(rr.get("postprocess"), dict) else {}), workdir)
    messages = [str(m) for m in (rr.get("aedt_messages") or [])]
    messages_error = _sanitize_text(rr.get("messages_error"), workdir)
    analyze_returned = rr.get("analyze_returned")
    is_solved = rr.get("is_solved")
    solve_completed_flag = bool(rr.get("solve_completed"))
    analyze_called = bool(rr.get("analyze_called", False))
    analyze_calls = rr.get("analyze_calls", 0)
    runner_status = rr.get("status")
    runner_error = _sanitize_text(rr.get("error"), workdir)
    runner_error_stage = rr.get("error_stage")
    runtime_solution_type = rr.get("runtime_solution_type")
    runtime_is_dc = _normalize_solution_type(runtime_solution_type) == "dcconduction"

    # ---- references ----------------------------------------------------------
    refs = references if isinstance(references, dict) else {}
    analytical = refs.get("analytical_l0") if isinstance(refs.get("analytical_l0"), dict) else {}
    naive_ohm = _safe_float(((analytical.get("naive_v014_style") or {}).get("r_dc_naive_total_ohm")))
    ladder_ohm = _safe_float(((analytical.get("ladder_1d_series_parallel") or {}).get("r_dc_ladder_opt_ohm")))
    v014 = refs.get("v014_100k") if isinstance(refs.get("v014_100k"), dict) else {}
    v017_ref = refs.get("v017_lowfreq") if isinstance(refs.get("v017_lowfreq"), dict) else {}
    v014_r = _safe_float(v014.get("r_ac_equivalent_ohm"))
    v017_100_r = _safe_float(v017_ref.get("r_ac_100hz_ohm"))
    v017_1k_r = _safe_float(v017_ref.get("r_ac_1khz_optional_ohm"))

    # ---- results / R_dc ------------------------------------------------------
    loss_w = _safe_float(post.get("selected_ohmic_loss_w"))
    r_dc = (loss_w / (current_a * current_a)) if (loss_w is not None and loss_w > 0.0 and current_a > 0.0) else None
    v_derived = (loss_w / current_a) if (loss_w is not None and loss_w > 0.0 and current_a > 0.0) else None
    v_indep = _safe_float(post.get("selected_terminal_voltage_v"))
    voltage_crosscheck: dict[str, Any] = {
        "available": False,
        "independent_voltage_v": None,
        "derived_voltage_v": v_derived,
        "relative_difference": None,
        "tolerance_relative": VOLTAGE_CROSSCHECK_REL,
        "passed": True,
        "note": "No independent terminal-voltage probe; V = P_ohmic/I derived from energy balance.",
    }
    if v_indep is not None and v_indep > 0.0 and v_derived is not None and v_derived > 0.0:
        rel_v = abs(v_indep - v_derived) / v_derived
        voltage_crosscheck = {
            "available": True,
            "independent_voltage_v": v_indep,
            "independent_source": post.get("terminal_voltage_source"),
            "derived_voltage_v": v_derived,
            "relative_difference": rel_v,
            "tolerance_relative": VOLTAGE_CROSSCHECK_REL,
            "passed": bool(rel_v <= VOLTAGE_CROSSCHECK_REL + 1e-12),
            "note": "Independent max-potential (Fields Calculator Voltage maximum over copper) vs P_ohmic/I.",
        }
    terminal_voltage_v = v_indep if (v_indep is not None and v_indep > 0.0) else v_derived
    terminal_voltage_source = (
        post.get("terminal_voltage_source") if (v_indep is not None and v_indep > 0.0) else "derived_from_ohmic_loss_P_over_I"
    )

    comparisons: dict[str, Any] = {}
    if r_dc is not None:
        if naive_ohm:
            comparisons["vs_naive_1d_segments"] = _comparison(r_dc, naive_ohm, reference_name="R_dc_naive (V0.1.4 1-D series/parallel segments; scale reference only)")
        if ladder_ohm:
            comparisons["vs_ladder_1d_opt"] = _comparison(r_dc, ladder_ohm, reference_name="R_dc_ladder_1d_opt (improved 1-D series/parallel; L0 plausibility reference only)")
        if v014_r:
            comparisons["vs_v014_100khz_coarse"] = _comparison(r_dc, v014_r, reference_name="V0.1.4 100 kHz coarse (UNVERIFIED_LIVE, same copper geometry/coarse mesh)")
        if v017_100_r:
            comparisons["vs_v017_100hz"] = _comparison(r_dc, v017_100_r, reference_name="V0.1.7 100 Hz EddyCurrent quasi-DC anchor (UNVERIFIED_LIVE, same copper geometry/coarse mesh)")
        if v017_1k_r:
            comparisons["vs_v017_1khz_optional"] = _comparison(r_dc, v017_1k_r, reference_name="V0.1.7 optional 1 kHz EddyCurrent point (UNVERIFIED_LIVE)")

    # ---- solver / convergence flags -----------------------------------------
    normal_found = any("normal completion of simulation" in m.lower() for m in messages)
    error_messages = [m for m in messages if any(tok in m.lower() for tok in ERROR_MESSAGE_TOKENS)]
    explicit_solver_error = bool(error_messages)
    passes = raw.get("adaptive_passes") or []
    profile_footnote = raw.get("profile_converged_footnote")
    convergence_blob = "\n".join([*messages, raw.get("profile_text") or "", raw.get("convergence_text") or ""])
    adaptive_warning = "adaptive passes did not converge" in convergence_blob.lower()
    stats = raw.get("mesh_statistics") or {}
    objects = stats.get("objects") if isinstance(stats, dict) and isinstance(stats.get("objects"), dict) else {}
    copper_stats = objects.get("top_copper") if isinstance(objects.get("top_copper"), dict) else None
    total_mesh = stats.get("total_mesh_elements") if isinstance(stats, dict) else None
    copper_tets = copper_stats.get("num_tets") if isinstance(copper_stats, dict) else None
    mesh_stats_ok = bool(isinstance(total_mesh, int) and total_mesh > 0 and isinstance(copper_tets, int) and copper_tets > 0)
    convergence = via_validation.parse_convergence_prop(raw.get("convergence_text"))
    energy = via_validation.evaluate_energy_posterior(convergence, config.percent_error)

    # ---- settings / boundary readback ---------------------------------------
    setup_requested = {
        "MaximumPasses": config.maximum_passes,
        "MinimumPasses": config.minimum_passes,
        "MinimumConvergedPasses": config.minimum_converged_passes,
        "PercentError": config.percent_error,
        "PercentRefinement": config.percent_refinement,
    }
    readback = rr.get("setup_props_readback") if isinstance(rr.get("setup_props_readback"), dict) else {}
    setup_readback_problems: list[str] = []
    if not readback:
        setup_readback_problems.append("setup_props_readback missing")
    else:
        for key, expected in (("MaximumPasses", config.maximum_passes), ("MinimumPasses", config.minimum_passes), ("MinimumConvergedPasses", config.minimum_converged_passes)):
            try:
                actual_int = int(float(readback.get(key)))
            except (TypeError, ValueError):
                actual_int = None
            if actual_int != int(expected):
                setup_readback_problems.append(f"{key} readback {readback.get(key)!r} != {expected}")
        for key, expected_f in (("PercentError", config.percent_error), ("PercentRefinement", config.percent_refinement)):
            actual_f = _safe_float(readback.get(key))
            if actual_f is None or not math.isclose(actual_f, float(expected_f), rel_tol=1e-9, abs_tol=0.0):
                setup_readback_problems.append(f"{key} readback {readback.get(key)!r} != {expected_f}")

    cond_readback = _safe_float(rr.get("material_conductivity_readback_s_per_m"))
    cond_ok = bool(cond_readback is not None and math.isclose(cond_readback, float(config.copper_conductivity_s_per_m), rel_tol=1e-9))
    units_ok = rr.get("model_units_readback") == "mm"
    mesh_settings_ok = bool(
        config.mesh_max_length_m is not None
        and config.mesh_max_elements is not None
        and config.mesh_max_length_m > 0
        and config.mesh_max_elements > 0
        and units_ok
    )

    face_ids = rr.get("terminal_face_ids") if isinstance(rr.get("terminal_face_ids"), dict) else {}
    top_face = face_ids.get("top_in")
    bottom_face = face_ids.get("bottom_out")
    terminal_props = rr.get("terminal_props") if isinstance(rr.get("terminal_props"), dict) else {}
    in_props = terminal_props.get(TERMINAL_IN_NAME) if isinstance(terminal_props.get(TERMINAL_IN_NAME), dict) else {}
    sink_props = terminal_props.get(SINK_NAME) if isinstance(terminal_props.get(SINK_NAME), dict) else {}
    boundary_problems: list[str] = []
    if top_face is None or bottom_face is None:
        boundary_problems.append("terminal face ids missing")
    elif int(top_face) == int(bottom_face):
        boundary_problems.append("top and bottom terminal face ids are identical")
    in_faces = in_props.get("Faces")
    if top_face is not None:
        if not (isinstance(in_faces, list) and [int(x) for x in in_faces] == [int(top_face)]):
            boundary_problems.append(f"I_in props Faces {in_faces!r} != [{top_face}]")
    cur_a = _parse_amplitude_a(in_props.get("Current"))
    if cur_a is None or not math.isclose(cur_a, current_a, rel_tol=1e-9, abs_tol=0.0):
        boundary_problems.append(f"I_in props Current {in_props.get('Current')!r} != {current_a} A")
    if in_props.get("Point out of terminal") not in (False, 0, "false", "False"):
        boundary_problems.append(f"I_in props 'Point out of terminal' {in_props.get('Point out of terminal')!r} != False")
    sink_faces = sink_props.get("Faces")
    if bottom_face is not None:
        if not (isinstance(sink_faces, list) and [int(x) for x in sink_faces] == [int(bottom_face)]):
            boundary_problems.append(f"Sink_out props Faces {sink_faces!r} != [{bottom_face}]")
    boundary_names = rr.get("boundary_names")
    boundary_names_ok = True
    if isinstance(boundary_names, list) and boundary_names:
        boundary_names_ok = TERMINAL_IN_NAME in boundary_names and SINK_NAME in boundary_names
        if not boundary_names_ok:
            boundary_problems.append(f"boundary names {boundary_names!r} missing {TERMINAL_IN_NAME}/{SINK_NAME}")
    region_obj = rr.get("region") if isinstance(rr.get("region"), dict) else {}
    settings_ok = bool(
        mesh_settings_ok
        and not setup_readback_problems
        and not boundary_problems
        and units_ok
        and cond_ok
        and region_obj.get("created") is False
    )

    # ---- postchecks -----------------------------------------------------------
    solve_ok = bool(analyze_returned is True and is_solved is True and solve_completed_flag)
    solved = bool(
        (not timed_out)
        and runner_present
        and solve_ok
        and runner_status == RUNNER_STATUS_SOLVED
        and not explicit_solver_error
        and runtime_is_dc
    )
    normal_ok = bool(normal_found and not error_messages and not messages_error)
    adaptive_ok = bool(len(passes) >= 1 and not adaptive_warning)
    ohmic_ok = bool(loss_w is not None and loss_w > 0.0)
    r_dc_ok = bool(r_dc is not None and r_dc > 0.0)
    energy_ok = bool(energy.get("passed"))
    ladder_ratio = _safe_float((comparisons.get("vs_ladder_1d_opt") or {}).get("ratio"))
    naive_ratio = _safe_float((comparisons.get("vs_naive_1d_segments") or {}).get("ratio"))
    ladder_ok = bool(ladder_ratio is not None and abs(ladder_ratio - 1.0) <= PLAUSIBILITY_BAND_LADDER_REL + 1e-12)
    naive_ok = bool(naive_ratio is not None and abs(naive_ratio - 1.0) <= PLAUSIBILITY_BAND_NAIVE_REL + 1e-12)
    cross = post.get("ohmic_crosscheck") if isinstance(post.get("ohmic_crosscheck"), dict) else {}
    cross_ok = bool(cross.get("passed"))
    vp_ok = bool(loss_w is not None and r_dc is not None and v_derived is not None and math.isclose(v_derived * current_a, loss_w, rel_tol=1e-9, abs_tol=0.0) and math.isclose(r_dc * current_a * current_a, loss_w, rel_tol=1e-9, abs_tol=0.0))

    postchecks: dict[str, Any] = {
        "solve_completed": {
            "passed": bool(solve_ok and not timed_out),
            "required": True,
            "detail": f"analyze_returned={analyze_returned!r}, setup.is_solved={is_solved!r}, solve_completed={solve_completed_flag}",
        },
        "dc_conduction_solution_type": {
            "passed": runtime_is_dc,
            "required": True,
            "detail": f"runtime solution_type={runtime_solution_type!r} (normalized '{_normalize_solution_type(runtime_solution_type)}'), requested 'DC Conduction'",
            "runtime_solution_type": runtime_solution_type,
        },
        "normal_completion_message": {
            "passed": normal_ok,
            "required": True,
            "detail": "AEDT messages contain 'Normal completion of simulation' with no [error]/execution-error entries",
            "normal_completion_found": normal_found,
            "error_message_count": len(error_messages),
            "messages_error": messages_error,
        },
        "adaptive_mesh_converged": {
            "passed": adaptive_ok,
            "required": True,
            "detail": "At least one adaptive pass recorded and no 'Adaptive Passes did not converge' warning; energy posterior checked separately",
            "adaptive_passes_recorded": len(passes),
            "non_convergence_warning_present": adaptive_warning,
            "profile_converged_footnote": profile_footnote,
        },
        "mesh_statistics_captured": {
            "passed": mesh_stats_ok,
            "required": True,
            "detail": "export_mesh_stats parsed total element count and top_copper tetrahedra",
            "total_mesh_elements": total_mesh,
            "top_copper_tets": copper_tets,
        },
        "energy_posterior": {
            "passed": energy_ok,
            "required": True,
            "detail": energy,
            "criterion": energy.get("criterion"),
            "energy_error_pct": energy.get("energy_error_pct"),
            "delta_energy_pct": energy.get("delta_energy_pct"),
            "total_energy_j": energy.get("total_energy_j"),
            "completed_passes": energy.get("completed_passes"),
            "max_passes": energy.get("max_passes"),
            "problems": energy.get("problems"),
        },
        "geometry_mesh_settings_recorded": {
            "passed": settings_ok,
            "required": True,
            "detail": "model_units=mm, conductivity readback=58 MS/m, setup props readback matches requested DC Conduction settings, boundary props match, no Region created",
            "setup_props_requested": setup_requested,
            "setup_props_readback": readback,
            "mesh_max_length_m": config.mesh_max_length_m,
            "mesh_max_elements": config.mesh_max_elements,
            "cores": config.cores,
            "model_units_readback": rr.get("model_units_readback"),
            "material_conductivity_readback_s_per_m": cond_readback,
            "setup_readback_problems": setup_readback_problems,
            "boundary_problems": boundary_problems,
            "region_created": (rr.get("region") or {}).get("created") if isinstance(rr.get("region"), dict) else None,
        },
        "dc_excitations_recorded": {
            "passed": not boundary_problems,
            "required": True,
            "detail": "I_in Current (1 A, Point out of terminal False) on top x-min face and Sink_out on bottom x-min face with distinct face ids",
            "terminal_face_ids": face_ids,
            "boundary_problems": boundary_problems,
        },
        "raw_ohmic_loss_extracted": {
            "passed": ohmic_ok,
            "required": True,
            "detail": "Total Ohmic loss (W) extracted from DC Conduction post-processing raw evidence",
            "selected_source": post.get("selected_source"),
            "selected_expression": post.get("selected_expression"),
            "value_w": loss_w,
            "candidate_count": len([c for c in (post.get("ohmic_candidates") or []) if isinstance(c, dict) and c.get("ok")]),
        },
        "ohmic_loss_source_crosscheck": {
            "passed": cross_ok,
            "required": True,
            "detail": cross,
        },
        "r_dc_finite_positive": {
            "passed": r_dc_ok,
            "required": True,
            "detail": "R_dc = P_ohmic / I^2 finite and positive",
            "r_dc_ohm": r_dc,
            "r_dc_mohm": _mohm(r_dc),
        },
        "r_dc_rederived_from_ohmic_loss": {
            "passed": bool(r_dc_ok and loss_w and math.isclose(r_dc, loss_w / (current_a * current_a), rel_tol=1e-9, abs_tol=0.0)),
            "required": True,
            "detail": {"r_dc_ohm": r_dc, "raw_ohmic_loss_w": loss_w, "current_a": current_a},
        },
        "voltage_current_power_consistent": {
            "passed": vp_ok,
            "required": True,
            "detail": {"terminal_voltage_v": terminal_voltage_v, "terminal_voltage_derived_v": v_derived, "current_a": current_a, "raw_ohmic_loss_w": loss_w, "P_minus_VI": (loss_w - v_derived * current_a) if (loss_w is not None and v_derived is not None) else None},
        },
        "terminal_voltage_crosscheck": {
            "passed": bool(voltage_crosscheck.get("passed")),
            "required": True,
            "detail": voltage_crosscheck,
        },
        "r_dc_within_10pct_of_ladder_1d": {
            "passed": ladder_ok,
            "required": True,
            "detail": {
                "r_dc_mohm": _mohm(r_dc),
                "r_dc_ladder_1d_opt_mohm": _mohm(ladder_ohm),
                "ratio": ladder_ratio,
                "band_relative": PLAUSIBILITY_BAND_LADDER_REL,
                "note": "plausibility band vs 1-D ladder reference, NOT a certification of transformer/manufacturing accuracy",
            },
        },
        "r_dc_within_15pct_of_naive_1d": {
            "passed": naive_ok,
            "required": True,
            "detail": {
                "r_dc_mohm": _mohm(r_dc),
                "r_dc_naive_mohm": _mohm(naive_ohm),
                "ratio": naive_ratio,
                "band_relative": PLAUSIBILITY_BAND_NAIVE_REL,
                "note": "wide plausibility band vs naive 1-D segment scale reference",
            },
        },
        "ordering_r_dc_le_v017_100hz": {
            "passed": bool(r_dc is not None and v017_100_r is not None and r_dc <= v017_100_r),
            "required": False,
            "detail": {"r_dc_mohm": _mohm(r_dc), "r_ac_100hz_v017_mohm": _mohm(v017_100_r), "criterion": "R_dc <= R_ac(100 Hz, V0.1.7)"},
        },
        "ordering_r_dc_le_v014_100khz": {
            "passed": bool(r_dc is not None and v014_r is not None and r_dc <= v014_r),
            "required": False,
            "detail": {"r_dc_mohm": _mohm(r_dc), "r_ac_100khz_v014_mohm": _mohm(v014_r), "criterion": "R_dc <= R_ac(100 kHz, V0.1.4)"},
        },
    }
    failed_postchecks = [name for name, item in postchecks.items() if item.get("required") and not item.get("passed")]
    postchecks_passed = not failed_postchecks

    if timed_out:
        case_status = "TIMEOUT"
    elif solved:
        case_status = "SOLVED"
    else:
        case_status = "FAILED"

    if case_status == "SOLVED":
        failure_reason = None
    elif case_status == "TIMEOUT":
        failure_reason = (
            f"timebox of {effective_timebox_s:g} s exceeded; last checkpoint stage {timeout_last_stage!r}; "
            "child tree and newly spawned AEDT processes were terminated by the managed harness"
        )
    elif not runner_present:
        child_info = child_status if isinstance(child_status, dict) else {}
        child_error = _sanitize_text(child_info.get("error"), workdir) or "unknown child failure"
        failure_reason = f"live child produced no runner result (exit code {child_exit_code!r}): {child_error}"
    elif runner_error:
        failure_reason = f"runner {runner_status} at stage {runner_error_stage!r}: {runner_error}"
    elif explicit_solver_error:
        failure_reason = "solver error text recorded: " + " | ".join(m[:200] for m in error_messages[:3])
    elif solve_ok and not runtime_is_dc:
        failure_reason = f"runtime solution type {runtime_solution_type!r} is not DC Conduction; solve rejected (no EddyCurrent fallback allowed)"
    else:
        failure_reason = f"runner status {runner_status!r}; solve_completed={solve_completed_flag}, is_solved={is_solved!r}, analyze_returned={analyze_returned!r}"

    memory_failure = via_validation.detect_memory_failure(
        {"failure_reason": failure_reason, "solve": {"aedt_messages_tail": [m[:500] for m in messages[-8:]]}}
    )

    geo_sig = config.geometry_signature()
    canon_sig = config.canonical_geometry_signature()
    ref_sig = v014.get("geometry_signature_sha256")
    geometry_matches_reference = (canon_sig == ref_sig) if ref_sig else None
    geometry_matches_v014_canonical = bool(canon_sig == _V014_CANONICAL_SIGNATURE)

    solve_s = via_live._stage_duration_s(checkpoints, "runner:analyze_started", "runner:solve_confirmed")
    if solve_s is None:
        solve_s = via_live._stage_duration_s(checkpoints, "runner:analyze_started", "runner:analyze_returned")

    api_sequence = [str(call.get("target")) for call in (rr.get("calls") or []) if isinstance(call, dict)]
    geometry_mesh_settings = {
        "project_name": config.project_name,
        "design_name": config.design_name,
        "setup_name": config.setup_name,
        "solution_type_requested": "DC Conduction",
        "runtime_solution_type": runtime_solution_type,
        "aedt_version_requested": config.aedt_version,
        "non_graphical": config.non_graphical,
        "current_a": current_a,
        "excitation_type": "dc_current_injection_plus_sink",
        "mesh_max_length_m": config.mesh_max_length_m,
        "mesh_max_length_mm": round(config.mesh_max_length_m * 1e3, 12) if config.mesh_max_length_m is not None else None,
        "mesh_max_elements": config.mesh_max_elements,
        "mesh_operation": {
            "name": MESH_OP_NAME,
            "assignment": [TOP_COPPER_NAME],
            "inside_selection": True,
            "maximum_length": f"{round(config.mesh_max_length_m * 1e3, 12):.12g}mm" if config.mesh_max_length_m is not None else None,
            "maximum_elements": config.mesh_max_elements,
        },
        "maximum_passes": config.maximum_passes,
        "minimum_passes": config.minimum_passes,
        "minimum_converged_passes": config.minimum_converged_passes,
        "percent_error": config.percent_error,
        "percent_refinement": config.percent_refinement,
        "cores": config.cores,
        "region_created": False,
        "region": rr.get("region"),
        "model_units_readback": rr.get("model_units_readback"),
        "material_conductivity_readback_s_per_m": cond_readback,
        "united_copper_object": rr.get("united_copper_object"),
        "object_names_after_unite": rr.get("object_names_after_unite"),
        "object_names_after_region": rr.get("object_names_after_region"),
        "terminal_face_ids": face_ids,
        "terminal_props": terminal_props,
        "boundary_names": boundary_names,
        "setup_props_requested": setup_requested,
        "setup_props_readback": readback,
        "geometry_signature_sha256": geo_sig,
        "canonical_geometry_signature_sha256": canon_sig,
        "reference_v014_geometry_signature_sha256": ref_sig,
        "geometry_signature_matches_reference_v014": geometry_matches_reference,
        "matches_v014_canonical_signature": geometry_matches_v014_canonical,
    }

    result_row = {
        "current_a": current_a,
        "raw_ohmic_loss_w": loss_w,
        "power_source": post.get("selected_source"),
        "power_expression": post.get("selected_expression"),
        "r_dc_ohm": r_dc,
        "r_dc_mohm": _mohm(r_dc),
        "terminal_voltage_v": terminal_voltage_v,
        "terminal_voltage_source": terminal_voltage_source,
        "terminal_voltage_derived_v": v_derived,
        "formula": "R_dc = P_ohmic / I^2 (DC steady conduction, I = applied current_a; V = P_ohmic / I)",
        "excitation": "1 A DC current on top x-min face (I_in) and Sink_out on bottom x-min face (0 V reference); applied current is exact input, not a measured terminal current",
        "r_dc_naive_segments_ohm": naive_ohm,
        "r_dc_ladder_1d_opt_ohm": ladder_ohm,
        "r_dc_over_r_dc_naive": (r_dc / naive_ohm) if (r_dc is not None and naive_ohm) else None,
        "r_dc_over_r_dc_ladder_1d": (r_dc / ladder_ohm) if (r_dc is not None and ladder_ohm) else None,
        "comparisons": comparisons,
    }

    checkpoints_compact = [
        {
            "stage": item.get("stage"),
            "status": item.get("status"),
            "at_utc": item.get("at_utc"),
            "elapsed_s": item.get("elapsed_s"),
        }
        for item in checkpoints[-14:]
        if isinstance(item, dict)
    ]
    last_checkpoint_stage = checkpoints[-1].get("stage") if checkpoints else None

    harness = {
        "python_version": platform.python_version(),
        "platform": platform.platform(),
        "pyaedt_version": rr.get("pyaedt_version"),
        "aedt_version_requested": config.aedt_version,
        "aedt_version_id_runtime": rr.get("aedt_version_id_runtime"),
        "solution_type_requested": "DC Conduction",
        "solution_type_runtime": runtime_solution_type,
        "non_graphical": True,
        "child_exit_code": child_exit_code,
        "child_status": _sanitize_obj(child_status, workdir) if isinstance(child_status, dict) else None,
        "timebox_s": float(effective_timebox_s),
        "configured_case_timebox_s": float(timebox_s),
        "timebox_limited_by_budget": bool(timebox_limited_by_budget),
        "timed_out": bool(timed_out),
        "timeout_last_stage": timeout_last_stage if timed_out else None,
        "last_checkpoint_stage": last_checkpoint_stage,
        "process_names_checked": list(PROCESS_NAMES),
        "pids_before": process_info.get("pids_before"),
        "pids_after": process_info.get("pids_after"),
        "killed_pids": process_info.get("killed_pids", []),
        "leftover_pids": process_info.get("leftover_pids", {}),
        "process_cleanup_ok": bool(process_info.get("cleanup_ok", False)),
        "owned_aedt_process_id": rr.get("aedt_process_id"),
        "desktop_released": rr.get("desktop_released"),
        "release_error": _sanitize_text(rr.get("release_error"), workdir),
        "memory_before": memory_before,
        "memory_after": memory_after,
        "workdir_label": f"<TEMP>/{workdir.name}",
        "temp_dir_removed_after_cleanup": None,
    }

    return {
        "case_id": spec.get("case_id", CASE_ID),
        "required": bool(spec.get("required", True)),
        "attempted": True,
        "purpose": spec.get("purpose"),
        "mesh_max_length_mm": geometry_mesh_settings["mesh_max_length_mm"],
        "mesh_max_elements": config.mesh_max_elements,
        "case_status": case_status,
        "solved": solved,
        "runtime_solution_type_is_dc_conduction": runtime_is_dc,
        "explicit_solver_error": explicit_solver_error,
        "memory_failure": memory_failure,
        "geometry_signature_matches_reference_v014": geometry_matches_reference,
        "postchecks_passed": postchecks_passed,
        "failed_postchecks": failed_postchecks,
        "failure_reason": failure_reason,
        "started_at_utc": started_at_utc,
        "finished_at_utc": finished_at_utc,
        "elapsed_s": round(float(elapsed_s), 2),
        "geometry_mesh_settings": geometry_mesh_settings,
        "solve": {
            "attempted": bool(analyze_called or rr.get("solve_executed")),
            "analyze_called": analyze_called,
            "analyze_calls": analyze_calls,
            "analyze_returned": analyze_returned,
            "is_solved": is_solved,
            "solve_completed": solve_completed_flag,
            "runner_status": runner_status,
            "runtime_solution_type": runtime_solution_type,
            "runtime_design_type": rr.get("runtime_design_type"),
            "solve_s": solve_s,
            "aedt_messages_tail": [str(_sanitize_text(m, workdir))[:500] for m in messages[-8:]],
            "aedt_message_count": len(messages),
            "messages_error": messages_error,
            "profile_entries": _sanitize_obj(rr.get("profile_entries") or [], workdir),
            "profile_error": _sanitize_text(rr.get("profile_error"), workdir),
            "runner_error": runner_error,
            "runner_error_stage": runner_error_stage,
            "api_call_count": len(rr.get("calls") or []),
            "api_call_sequence": api_sequence,
            "dc_api_check": _sanitize_obj(rr.get("dc_api_check"), workdir),
            "warnings": _sanitize_list(rr.get("warnings") or [], workdir),
        },
        "mesh_and_convergence": {
            "statistics": raw.get("mesh_statistics"),
            "statistics_raw_text": _truncate_text(raw.get("mesh_stats_text"), 6000),
            "profile_file": _sanitize_text(raw.get("profile_file"), workdir),
            "profile_files": _sanitize_list(raw.get("profile_files") or [], workdir),
            "adaptive_passes": passes,
            "profile_converged_footnote": profile_footnote,
            "adaptive_converged_warning_present": adaptive_warning,
            "convergence": convergence,
            "energy_posterior": energy,
            "convergence_text_tail": _truncate_text(raw.get("convergence_text"), 4000),
            "mesh_convergence_study_performed": False,
        },
        "postprocess": post,
        "raw_extraction": {
            "authoritative_note": (
                "DC Conduction Ohmic loss extracted from Fields Calculator volume integral / PyAEDT report solution "
                "data over the solved DC Conduction field; raw .fld/.sd excerpts and SHA-256 recorded; source files "
                "are listed in raw_cleanup.deleted_files before deletion."
            ),
            "results_root_exists": raw.get("results_root_exists"),
            "sd_files": raw.get("sd_files") or [],
            "fld_files": raw.get("fld_files") or [],
            "profile_file": _sanitize_text(raw.get("profile_file"), workdir),
            "mesh_stats_file": _sanitize_text(rr.get("mesh_stats_file"), workdir),
            "convergence_file": _sanitize_text(rr.get("convergence_file"), workdir),
        },
        "results": [result_row] if solved else [],
        "r_dc_naive_reference_ohm": naive_ohm,
        "r_dc_ladder_1d_reference_ohm": ladder_ohm,
        "postchecks": postchecks,
        "checkpoints": checkpoints_compact,
        "child_log_tail": _sanitize_list(child_log_tail, workdir),
        "child_argv_summary": None,
        "harness": harness,
    }


def not_run_case_record(spec: dict[str, Any], status: str, reason: str, at_utc: str) -> dict[str, Any]:
    return {
        "case_id": spec.get("case_id", CASE_ID),
        "required": bool(spec.get("required", True)),
        "attempted": False,
        "purpose": spec.get("purpose"),
        "mesh_max_length_mm": float(spec.get("mesh_max_length_mm", DEFAULT_MESH_MAX_LENGTH_MM)),
        "mesh_max_elements": int(spec.get("mesh_max_elements", DEFAULT_MESH_MAX_ELEMENTS)),
        "case_status": status,
        "solved": False,
        "runtime_solution_type_is_dc_conduction": False,
        "explicit_solver_error": False,
        "memory_failure": None,
        "geometry_signature_matches_reference_v014": None,
        "postchecks_passed": None,
        "failed_postchecks": [],
        "failure_reason": reason,
        "started_at_utc": None,
        "finished_at_utc": at_utc,
        "elapsed_s": 0.0,
        "results": [],
        "postchecks": {},
        "raw_cleanup": None,
        "harness": {},
    }


# ---------------------------------------------------------------------------
# Summary construction
# ---------------------------------------------------------------------------
_COMPARISON_KEYS_ORDER = (
    "vs_naive_1d_segments",
    "vs_ladder_1d_opt",
    "vs_v014_100khz_coarse",
    "vs_v017_100hz",
    "vs_v017_1khz_optional",
)


def build_summary(
    *,
    args: argparse.Namespace,
    run_id: str,
    cases: list[dict[str, Any]],
    references: dict[str, Any],
    old_before: list[dict[str, Any]],
    old_after: list[dict[str, Any]],
    pids_before: dict[str, list[int]],
    pids_after: dict[str, list[int]],
    memory_before: dict[str, Any],
    memory_after: dict[str, Any],
    started_at_utc: str,
    finished_at_utc: str,
    elapsed_s: float,
    env_info: dict[str, Any] | None = None,
) -> dict[str, Any]:
    spec = build_case_spec(args)
    config = build_config_from_spec(spec)
    plan = config.to_dc_plan()
    case = cases[0] if cases and isinstance(cases[0], dict) else {}
    results = case.get("results") if isinstance(case.get("results"), list) else []
    row = results[0] if results and isinstance(results[0], dict) else {}
    r_dc = _safe_float(row.get("r_dc_ohm"))
    r_dc_mohm = _mohm(r_dc)
    loss_w = _safe_float(row.get("raw_ohmic_loss_w"))
    solved = bool(case.get("solved"))
    post_ok = bool(case.get("postchecks_passed")) and not (case.get("failed_postchecks") or [])
    comparisons = row.get("comparisons") if isinstance(row.get("comparisons"), dict) else {}
    post = case.get("postprocess") if isinstance(case.get("postprocess"), dict) else {}

    refs = references if isinstance(references, dict) else {}
    analytical = refs.get("analytical_l0") if isinstance(refs.get("analytical_l0"), dict) else {}
    naive = analytical.get("naive_v014_style") if isinstance(analytical.get("naive_v014_style"), dict) else {}
    ladder = analytical.get("ladder_1d_series_parallel") if isinstance(analytical.get("ladder_1d_series_parallel"), dict) else {}
    naive_ohm = _safe_float(naive.get("r_dc_naive_total_ohm"))
    ladder_ohm = _safe_float(ladder.get("r_dc_ladder_opt_ohm"))
    v014 = refs.get("v014_100k") if isinstance(refs.get("v014_100k"), dict) else {}
    v017_ref = refs.get("v017_lowfreq") if isinstance(refs.get("v017_lowfreq"), dict) else {}

    # ---- cleanup / process / old summaries -----------------------------------
    attempted = [c for c in cases if c.get("attempted") and c.get("case_status") in ("SOLVED", "FAILED", "TIMEOUT")]
    cleanups = [c.get("raw_cleanup") for c in attempted if isinstance(c.get("raw_cleanup"), dict)]
    total_files = int(sum(int(cu.get("deleted_file_count", 0) or 0) for cu in cleanups))
    total_bytes = int(sum(int(cu.get("total_bytes_deleted", 0) or 0) for cu in cleanups))
    all_removed = bool(len(cleanups) == len(attempted) and all(cu.get("removed") is True for cu in cleanups))
    per_case_cleanup = []
    for c in attempted:
        cu = c.get("raw_cleanup") if isinstance(c.get("raw_cleanup"), dict) else {}
        per_case_cleanup.append(
            {
                "case_id": c.get("case_id"),
                "workdir": cu.get("workdir"),
                "deleted_file_count": cu.get("deleted_file_count"),
                "total_bytes_deleted": cu.get("total_bytes_deleted"),
                "removed": cu.get("removed"),
                "status": cu.get("status"),
                "error": cu.get("error"),
            }
        )
    raw_cleanup_totals = {
        "attempted_case_count": len(attempted),
        "solved_case_count": sum(1 for c in cases if c.get("case_status") == "SOLVED"),
        "failed_case_count": sum(1 for c in attempted if c.get("case_status") in ("FAILED", "TIMEOUT")),
        "not_run_case_count": sum(1 for c in cases if c.get("case_status") in ("NOT_RUN", "BLOCKED_PREFLIGHT", "SKIPPED_BUDGET")),
        "executed_cases_with_cleanup": len(cleanups),
        "deleted_file_count": total_files,
        "total_bytes_deleted": total_bytes,
        "all_removed": all_removed,
        "per_case": per_case_cleanup,
    }
    leftover = _new_pids(pids_after, pids_before)
    case_process_ok = True
    for c in attempted:
        h = c.get("harness") if isinstance(c.get("harness"), dict) else {}
        if not bool(h.get("process_cleanup_ok", False)) or any((h.get("leftover_pids") or {}).values()):
            case_process_ok = False
    process_ok = (not any(leftover.values())) and case_process_ok
    old_unchanged = bool(old_before == old_after and all(item.get("exists") for item in old_after))
    cleanup_proof = {
        "process_names_checked": list(PROCESS_NAMES),
        "pids_before_run": pids_before,
        "pids_after_run": pids_after,
        "leftover_pids_after_run": leftover,
        "no_residual_aedt_processes": not any(leftover.values()),
        "case_process_cleanup_all_ok": case_process_ok,
        "process_cleanup_ok": process_ok,
        "all_workdirs_removed": all_removed,
        "total_deleted_files": total_files,
        "total_bytes_deleted": total_bytes,
        "old_summaries_unchanged": old_unchanged,
        "final_process_snapshot": pids_after,
        "cleanup_note": (
            "Per-file relative paths, sizes and SHA-256 hashes are kept in each attempted case's "
            "raw_cleanup.deleted_files; temp dir under <TEMP>/v018_maxwell_dc_tmp was deleted after hashing."
        ),
    }

    # ---- preflight block ------------------------------------------------------
    env = env_info if isinstance(env_info, dict) else {}
    avail_mem = _safe_float(memory_before.get("available_physical_gb")) if isinstance(memory_before, dict) else None
    memory_gate_gb = float(args.memory_gate_gb)
    memory_gate_passed = bool(avail_mem is not None and avail_mem >= memory_gate_gb - 1e-9)
    preflight = {
        "pyaedt_distribution_version": env.get("pyaedt_distribution_version"),
        "ansys_aedt_core_distribution_version": env.get("ansys_aedt_core_distribution_version"),
        "pyaedt_1_9_available": bool(env.get("pyaedt_1_9_available")),
        "aedt_version_requested": str(args.aedt_version),
        "aedt_2026_1_available": bool(env.get("aedt_2026_1_available")),
        "ansysedt_found_count": env.get("ansysedt_found_count"),
        "ansysedt_version_infos": env.get("ansysedt_version_infos") or [],
        "memory_gate_gb": memory_gate_gb,
        "memory_before": memory_before,
        "memory_available_gb": avail_mem,
        "memory_gate_passed": memory_gate_passed,
        "pids_before_run": pids_before,
        "no_residual_aedt_processes_before": not any(pids_before.values()),
        "all_gates_passed": bool(
            env.get("pyaedt_1_9_available")
            and env.get("aedt_2026_1_available")
            and memory_gate_passed
            and not any(pids_before.values())
        ),
        "note": (
            "Pre-flight gates are evaluated before any AEDT launch: PyAEDT 1.9.x distribution present, "
            "ansysedt.exe 2026.1 present, available physical memory >= gate (5 GB default), no pre-existing "
            "ansysedt.exe/MAXWELLCOMENGINE.exe/3dedy.exe process."
        ),
    }

    # ---- anchor checks --------------------------------------------------------
    anchor_checks: dict[str, Any] = {}
    req_evidence_ok = bool(solved and post_ok and r_dc is not None and r_dc > 0.0)
    anchor_checks["required_dc_conduction_case_solved_and_postchecks_passed"] = _chk(
        req_evidence_ok,
        True,
        {
            "case_status": case.get("case_status"),
            "solved": case.get("solved"),
            "postchecks_passed": case.get("postchecks_passed"),
            "failed_postchecks": case.get("failed_postchecks"),
            "runtime_solution_type": (case.get("solve") or {}).get("runtime_solution_type"),
        },
        case_id=CASE_ID,
    )
    ladder_ratio = _safe_float((comparisons.get("vs_ladder_1d_opt") or {}).get("ratio"))
    naive_ratio = _safe_float((comparisons.get("vs_naive_1d_segments") or {}).get("ratio"))
    anchor_checks["r_dc_within_10pct_of_ladder_1d"] = _chk(
        ladder_ratio is not None and abs(ladder_ratio - 1.0) <= PLAUSIBILITY_BAND_LADDER_REL + 1e-12,
        True,
        {
            "r_dc_mohm": r_dc_mohm,
            "r_dc_ladder_1d_opt_mohm": _mohm(ladder_ohm),
            "ratio": ladder_ratio,
            "band_relative": PLAUSIBILITY_BAND_LADDER_REL,
            "note": "plausibility band vs improved 1-D ladder reference, NOT a certification of transformer/manufacturing accuracy",
        },
    )
    anchor_checks["r_dc_within_15pct_of_naive_1d"] = _chk(
        naive_ratio is not None and abs(naive_ratio - 1.0) <= PLAUSIBILITY_BAND_NAIVE_REL + 1e-12,
        True,
        {
            "r_dc_mohm": r_dc_mohm,
            "r_dc_naive_mohm": _mohm(naive_ohm),
            "ratio": naive_ratio,
            "band_relative": PLAUSIBILITY_BAND_NAIVE_REL,
            "note": "wide plausibility band vs naive 1-D segment reference",
        },
    )
    for check_name, comp_key in (
        ("ordering_r_dc_le_v017_100hz", "vs_v017_100hz"),
        ("ordering_r_dc_le_v014_100khz", "vs_v014_100khz_coarse"),
    ):
        comp = comparisons.get(comp_key) if isinstance(comparisons.get(comp_key), dict) else {}
        anchor_checks[check_name] = _chk(
            bool(r_dc is not None and comp.get("reference_ohm") is not None and r_dc <= float(comp["reference_ohm"])),
            False,
            {
                "r_dc_mohm": r_dc_mohm,
                "reference_mohm": comp.get("reference_mohm"),
                "criterion": f"R_dc <= reference ({comp_key})",
            },
        )
    anchor_checks["total_budget_respected"] = _chk(
        float(elapsed_s) <= float(args.total_budget_s) + 1e-6,
        True,
        {"total_budget_s": float(args.total_budget_s), "elapsed_s": round(float(elapsed_s), 2), "hard_budget_cap_s": HARD_BUDGET_CAP_S},
    )
    anchor_checks["preflight_gates_passed"] = _chk(
        bool(preflight["all_gates_passed"]),
        True,
        {
            "pyaedt_1_9_available": preflight["pyaedt_1_9_available"],
            "aedt_2026_1_available": preflight["aedt_2026_1_available"],
            "memory_gate_passed": memory_gate_passed,
            "memory_available_gb": avail_mem,
            "memory_gate_gb": memory_gate_gb,
            "no_residual_aedt_processes_before": preflight["no_residual_aedt_processes_before"],
        },
    )
    anchor_checks["raw_cleanup_complete"] = _chk(all_removed and len(cleanups) == len(attempted), True, raw_cleanup_totals)
    anchor_checks["no_residual_aedt_processes"] = _chk(
        bool(process_ok and not any(leftover.values())),
        True,
        cleanup_proof,
    )
    anchor_checks["old_summaries_unchanged"] = _chk(old_unchanged, True, {"unchanged": old_unchanged, "count": len(old_after)})

    failed_postchecks: list[str] = []
    if isinstance(case.get("failed_postchecks"), list):
        failed_postchecks.extend(str(x) for x in (case.get("failed_postchecks") or []))
    for name, item in anchor_checks.items():
        if item.get("required") and not item.get("passed") and name not in failed_postchecks:
            failed_postchecks.append(name)

    # ---- status decision ------------------------------------------------------
    has_live_loss_result = bool(r_dc is not None and r_dc > 0.0)
    blocked_case = case.get("case_status") == "BLOCKED_PREFLIGHT" or not attempted
    if blocked_case:
        status = STATUS_BLOCKED
        base_reason = str(case.get("failure_reason") or "pre-flight gate failed")
        status_reason = base_reason if base_reason.startswith("Pre-flight BLOCKED") else "Pre-flight BLOCKED before launching AEDT: " + base_reason
    elif not solved:
        status = STATUS_FAILED
        if case.get("case_status") == "TIMEOUT":
            base_reason = f"Required DC Conduction case TIMEOUT: {case.get('failure_reason')}"
        elif case.get("memory_failure"):
            base_reason = (
                "Required DC Conduction case FAILED with memory/3dedy failure evidence: "
                + json.dumps(case.get("memory_failure"), ensure_ascii=False)[:500]
            )
        elif case.get("explicit_solver_error"):
            base_reason = f"Required DC Conduction case FAILED with explicit solver error: {case.get('failure_reason')}"
        else:
            base_reason = f"Required DC Conduction case {case.get('case_status')!r} did not solve: {case.get('failure_reason')}"
        status_reason = base_reason + " No retry was attempted; no EddyCurrent fallback was used."
    else:
        if failed_postchecks:
            status = STATUS_UNVERIFIED_LIVE
            r_txt = f"{r_dc_mohm:.9f} mOhm" if r_dc_mohm is not None else "None"
            status_reason = (
                f"Real Maxwell 3D DC Conduction solve completed (analyze=True, is_solved=True, runtime='{case.get('solve', {}).get('runtime_solution_type')}', "
                f"P_ohmic={loss_w} W, R_dc={r_txt}) but required post-checks failed: " + ", ".join(failed_postchecks)
            )
        else:
            status = STATUS_VERIFIED_LIVE_DC
            energy = (case.get("mesh_and_convergence") or {}).get("energy_posterior") or {}
            status_reason = (
                f"Real Maxwell 3D DC Conduction solve completed on the simplified 2via coupon: analyze=True, is_solved=True, "
                f"runtime solution_type={case.get('solve', {}).get('runtime_solution_type')!r}, normal completion, "
                f"{len((case.get('mesh_and_convergence') or {}).get('adaptive_passes') or [])} adaptive pass(es), "
                f"P_ohmic={loss_w} W, R_dc = P_ohmic / I^2 = {r_dc_mohm:.9f} mOhm (I = 1 A, sigma = 58 MS/m, coarse mesh 0.20 mm / 150k). "
                "All required post-checks passed. Scope is limited to this simplified coupon on one coarse mesh (no multi-level mesh convergence; "
                "not a full transformer or PCB stackup; hardware NOT_RELEASED)."
            )

    verified_live = status == STATUS_VERIFIED_LIVE_DC
    is_solver_result = status in (STATUS_VERIFIED_LIVE_DC, STATUS_UNVERIFIED_LIVE)
    real_dc_solved = bool(solved)

    # ---- model / geometry / setup blocks --------------------------------------
    gms = case.get("geometry_mesh_settings") if isinstance(case.get("geometry_mesh_settings"), dict) else {}
    geo_sig = config.geometry_signature()
    canon_sig = config.canonical_geometry_signature()
    ref_sig = v014.get("geometry_signature_sha256")
    model = {
        "scope": MODEL_SCOPE,
        "description": ARTIFACT_DESCRIPTION,
        "config": config.to_dict(),
        "base_via3d_config": config.base_via3d_config.to_dict(),
        "stackup_mm": plan["stackup_mm"],
        "via_array": plan["via_array"],
        "material": {
            "name": config.copper_material_name,
            "conductivity_s_per_m_set": float(config.copper_conductivity_s_per_m),
            "conductivity_s_per_m_readback": gms.get("material_conductivity_readback_s_per_m"),
            "model_units_readback": gms.get("model_units_readback"),
        },
        "region": {"created": False, "reason": API_BASELINE["boundaries_region"]["example_evidence"]},
        "eddy_effects": {"called": False, "reason": API_BASELINE["setup"]["not_applicable_props"][3]},
        "united_copper_object": gms.get("united_copper_object"),
        "object_names_after_unite": gms.get("object_names_after_unite"),
        "terminal_face_ids": gms.get("terminal_face_ids") or {},
        "boundary_props": gms.get("terminal_props") or {},
        "boundary_names": gms.get("boundary_names"),
    }
    geometry = {
        "model_scope": MODEL_SCOPE,
        "geometry_signature_sha256": geo_sig,
        "canonical_geometry_signature_sha256": canon_sig,
        "reference_v014_geometry_signature_sha256": ref_sig,
        "matches_reference_v014": (canon_sig == ref_sig) if ref_sig else None,
        "matches_v014_canonical_signature": bool(canon_sig == _V014_CANONICAL_SIGNATURE),
        "note": (
            "geometry_signature_sha256 includes the DC project/design/setup names; canonical_geometry_signature_sha256 "
            "replaces them with the V0.1.4 names to compare the geometric/material/current definition."
        ),
    }
    operating_point = {
        "current_a": config.current_a,
        "excitation_type": "dc_current_injection_plus_sink",
        "boundary_names": [TERMINAL_IN_NAME, SINK_NAME],
        "terminal_in": "top copper strip x-min face, Current 1 A",
        "terminal_out": "bottom copper strip x-min face, Sink (0 V electric-potential reference)",
        "region_created": False,
        "formula": "R_dc = P_ohmic / I^2; V_terminal = P_ohmic / I (DC steady conduction, no peak/RMS phasor factor)",
        "current_convention_note": (
            "DC Conduction: the applied current is the static 1 A excitation; ohmic loss is steady-state power P = I^2 R. "
            "No peak/RMS convention applies (unlike AC Magnetic assign_current)."
        ),
    }
    setup_block = {
        "name": config.setup_name,
        "setup_type_requested": "DC Conduction",
        "setup_props_requested": gms.get("setup_props_requested") or {},
        "setup_props_readback": gms.get("setup_props_readback") or {},
        "runtime_solution_type": gms.get("runtime_solution_type"),
        "cores": config.cores,
        "frequency_sweep": None,
        "note": "DC Conduction setup uses DCConduction template keys; Frequency/sweep are EddyCurrent-only and not set.",
    }

    dc_anchor = {
        "kind": "MAXWELL_3D_DC_CONDUCTION_COUPON_RDC",
        "is_real_dc_conduction_result": real_dc_solved,
        "is_certified_rdc_coupon_scope": bool(status == STATUS_VERIFIED_LIVE_DC),
        "not_full_transformer": True,
        "not_manufacturing_release": True,
        "current_a": config.current_a,
        "raw_ohmic_loss_w": loss_w,
        "ohmic_loss_source": post.get("selected_source"),
        "ohmic_loss_expression": post.get("selected_expression"),
        "ohmic_crosscheck": post.get("ohmic_crosscheck"),
        "terminal_voltage_v": row.get("terminal_voltage_v"),
        "terminal_voltage_derived_v": row.get("terminal_voltage_derived_v"),
        "terminal_voltage_source": row.get("terminal_voltage_source"),
        "r_dc_ohm": r_dc,
        "r_dc_mohm": r_dc_mohm,
        "formula": "R_dc = P_ohmic / I^2 (DC steady conduction, I = 1 A); V = P_ohmic / I",
        "comparisons": comparisons,
        "source_note": (
            "Real Maxwell 3D DC Conduction Ohmic-loss anchor on the simplified 2via coupon only. It is NOT a full "
            "transformer/winding/PCB result, NOT mesh-converged across refinement levels, and NOT a manufacturing release."
        ),
    }

    harness = {
        "python_version": platform.python_version(),
        "platform": platform.platform(),
        "pyaedt_version": (case.get("harness") or {}).get("pyaedt_version") if isinstance(case.get("harness"), dict) else None,
        "aedt_version_requested": str(args.aedt_version),
        "aedt_version_id_runtime": (case.get("harness") or {}).get("aedt_version_id_runtime") if isinstance(case.get("harness"), dict) else None,
        "solution_type_requested": "DC Conduction",
        "solution_type_runtime": (case.get("harness") or {}).get("solution_type_runtime") if isinstance(case.get("harness"), dict) else None,
        "non_graphical": True,
        "campaign_label": CAMPAIGN_LABEL,
        "total_budget_s": float(args.total_budget_s),
        "case_timebox_s": float(args.case_timebox_s),
        "cleanup_reserve_s": CLEANUP_RESERVE_S,
        "memory_gate_gb": memory_gate_gb,
        "elapsed_s": round(float(elapsed_s), 2),
        "budget_respected": bool(float(elapsed_s) <= float(args.total_budget_s) + 1e-6),
        "cores": int(args.cores),
        "process_names_checked": list(PROCESS_NAMES),
        "pids_before": pids_before,
        "pids_after": pids_after,
        "killed_pids": [],
        "leftover_pids": leftover,
        "process_cleanup_ok": process_ok,
        "memory_before": memory_before,
        "memory_after": memory_after,
    }
    for c in attempted:
        h = c.get("harness") if isinstance(c.get("harness"), dict) else {}
        harness["killed_pids"].extend(h.get("killed_pids") or [])

    summary: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "run_id": run_id,
        "campaign_label": CAMPAIGN_LABEL,
        "status": status,
        "status_reason": status_reason,
        "status_qualifier": "REAL_DC_CONDUCTION_SIMPLIFIED_2VIA_COUPON_COARSE_MESH_NOT_TRANSFORMER_NOT_RELEASED",
        "verified_live": verified_live,
        "is_solver_result": is_solver_result,
        "is_dc_conduction_result": real_dc_solved,
        "is_certified_rdc": verified_live,
        "rdc_certification_scope": "SIMPLIFIED_2VIA_COUPON_SINGLE_COARSE_MESH_ONLY_NOT_TRANSFORMER_NOT_MANUFACTURING_RELEASE",
        "real_dc_conduction_solved": real_dc_solved,
        "has_live_loss_result": has_live_loss_result,
        "hardware_release_status": HARDWARE_RELEASE_STATUS,
        "source_tier": "L3_MAXWELL_3D_LIVE_DC_CONDUCTION",
        "solver": "Ansys Maxwell 3D DC Conduction (PyAEDT 1.9.0 / AEDT 2026 R1)",
        "generated_at_utc": utc_now(),
        "started_at_utc": started_at_utc,
        "finished_at_utc": finished_at_utc,
        "elapsed_s": round(float(elapsed_s), 2),
        "budget": {
            "total_budget_s": float(args.total_budget_s),
            "hard_budget_cap_s": HARD_BUDGET_CAP_S,
            "case_timebox_s": float(args.case_timebox_s),
            "cleanup_reserve_s": CLEANUP_RESERVE_S,
            "memory_gate_gb": memory_gate_gb,
            "elapsed_s": round(float(elapsed_s), 2),
            "budget_respected": bool(float(elapsed_s) <= float(args.total_budget_s) + 1e-6),
            "remaining_s": round(max(0.0, float(args.total_budget_s) - round(float(elapsed_s), 2)), 2),
        },
        "preflight": preflight,
        "harness": harness,
        "api_baseline": API_BASELINE,
        "model": model,
        "geometry": geometry,
        "operating_point": operating_point,
        "setup": setup_block,
        "references": refs,
        "cases": cases,
        "dc_anchor": dc_anchor,
        "anchor_checks": anchor_checks,
        "failed_postchecks": failed_postchecks,
        "postchecks_passed": not failed_postchecks,
        "postchecks_not_performed": [
            "multi-level DC mesh convergence (second finer mesh level) - only one DC Conduction attempt allowed in V0.1.8",
            "independent terminal-current surface integral ∫J·n dS over terminal faces (applied 1 A current is exact input)",
            "full transformer/winding/core/dielectric/thermal model or experimental (L4) validation",
            "separate fine-mesh DC point (0.15 mm) and RMS/peak AC convention cross-check (not applicable to DC Conduction)",
        ],
        "raw_cleanup_totals": raw_cleanup_totals,
        "cleanup_and_process_proof": cleanup_proof,
        "scope_isolation": {
            "old_summaries_read_only": {
                "before": old_before,
                "after": old_after,
                "unchanged": old_unchanged,
            },
            "merged_into_old_campaign_status": False,
            "old_v014_status": v014.get("status"),
            "old_v016_status": ((refs.get("v016_complete") or {}) if isinstance(refs.get("v016_complete"), dict) else {}).get("status"),
            "old_v017_status": v017_ref.get("status"),
            "main_db_touched": False,
            "v003_model_touched": False,
            "files_written_by_this_script": [
                "artifacts/maxwell_via3d_dc_v018/via3d_dc_summary.json",
                "artifacts/maxwell_via3d_dc_v018/via3d_dc_summary.md",
            ],
            "note": (
                "This script only writes the two compact summary files in artifacts/maxwell_via3d_dc_v018/. "
                "It never opens/writes the main DB, v003 model, or old V0.1.4..V0.1.7 artifacts; old summaries are "
                "hashed before and after the run and must be identical."
            ),
        },
        "limitations": _limitations(),
    }
    return summary


# ---------------------------------------------------------------------------
# Independent read-only validator (also exposed via --validate-only)
# ---------------------------------------------------------------------------
def independent_validate_summary(
    summary: Any,
    *,
    raw_size_bytes: int | None = None,
    max_bytes: int = MAX_SUMMARY_BYTES,
) -> dict[str, Any]:
    """Re-derive arithmetic, evidence, cleanup and status consistency from the summary itself.

    Read-only: takes a parsed summary dict and never writes or mutates it.  Does NOT
    certify transformer/manufacturing accuracy; only checks that the artifact is
    internally consistent with its own rules and recorded evidence.
    """
    problems: list[str] = []
    checks: dict[str, dict[str, Any]] = {}

    def check(name: str, passed: Any, detail: Any = None) -> bool:
        ok = bool(passed)
        checks[name] = {"passed": ok, "detail": detail}
        if not ok:
            problems.append(name)
        return ok

    if not isinstance(summary, dict):
        return {
            "schema_version": VALIDATOR_SCHEMA_VERSION,
            "validator": "independent_validate_summary (read-only, in-artifact)",
            "read_only": True,
            "artifact_consistent": False,
            "verdict": "ARTIFACT_INCONSISTENT",
            "problems": ["summary is not a JSON object"],
            "checks": {},
            "checks_passed": 0,
            "checks_total": 1,
            "physical_scope_note": "ARTIFACT_CONSISTENT only means internal evidence/arithmetic consistency; it never certifies transformer/manufacturing release.",
        }
    s = summary
    required_keys = (
        "schema_version", "run_id", "campaign_label", "status", "status_reason", "status_qualifier",
        "verified_live", "is_solver_result", "is_dc_conduction_result", "is_certified_rdc",
        "rdc_certification_scope", "real_dc_conduction_solved", "has_live_loss_result",
        "hardware_release_status", "source_tier", "solver", "generated_at_utc", "started_at_utc",
        "finished_at_utc", "elapsed_s", "budget", "preflight", "harness", "api_baseline", "model",
        "geometry", "operating_point", "setup", "references", "cases", "dc_anchor", "anchor_checks",
        "failed_postchecks", "postchecks_passed", "postchecks_not_performed", "raw_cleanup_totals",
        "cleanup_and_process_proof", "scope_isolation", "limitations",
    )
    check("required_top_level_keys", all(k in s for k in required_keys), [k for k in required_keys if k not in s])
    check("schema_version", s.get("schema_version") == SCHEMA_VERSION, s.get("schema_version"))
    check("campaign_label", s.get("campaign_label") == CAMPAIGN_LABEL, s.get("campaign_label"))
    check("run_id_nonempty", isinstance(s.get("run_id"), str) and len(s.get("run_id") or "") > 0, s.get("run_id"))
    status = s.get("status")
    check("status_vocabulary", status in ALLOWED_SUMMARY_STATUSES, status)
    check("verified_live_matches_status", s.get("verified_live") is (status == STATUS_VERIFIED_LIVE_DC), s.get("verified_live"))
    check("is_solver_result_matches_status", s.get("is_solver_result") is (status in (STATUS_VERIFIED_LIVE_DC, STATUS_UNVERIFIED_LIVE)), s.get("is_solver_result"))
    check("is_certified_rdc_matches_status", s.get("is_certified_rdc") is (status == STATUS_VERIFIED_LIVE_DC), s.get("is_certified_rdc"))
    check("hardware_not_released", s.get("hardware_release_status") == HARDWARE_RELEASE_STATUS, s.get("hardware_release_status"))
    check("status_qualifier", s.get("status_qualifier") == "REAL_DC_CONDUCTION_SIMPLIFIED_2VIA_COUPON_COARSE_MESH_NOT_TRANSFORMER_NOT_RELEASED", s.get("status_qualifier"))
    check("rdc_certification_scope", s.get("rdc_certification_scope") == "SIMPLIFIED_2VIA_COUPON_SINGLE_COARSE_MESH_ONLY_NOT_TRANSFORMER_NOT_MANUFACTURING_RELEASE", s.get("rdc_certification_scope"))
    check("status_reason_nonempty", isinstance(s.get("status_reason"), str) and len(s.get("status_reason") or "") > 20, s.get("status_reason"))
    check("source_tier", s.get("source_tier") == "L3_MAXWELL_3D_LIVE_DC_CONDUCTION", s.get("source_tier"))
    check("summary_size_within_limit", raw_size_bytes is None or int(raw_size_bytes) < int(max_bytes), {"raw_size_bytes": raw_size_bytes, "max_bytes": max_bytes})

    api = s.get("api_baseline") if isinstance(s.get("api_baseline"), dict) else {}
    check("api_baseline_present", bool(
        api.get("pyaedt_version_expected") == DEFAULT_EXPECTED_PYAEDT_VERSION
        and api.get("aedt_version_expected") == DEFAULT_AEDT_VERSION
        and api.get("dc_solution_type_requested") == "DC Conduction"
        and isinstance(api.get("verification_sources"), list) and len(api.get("verification_sources") or []) >= 3
        and isinstance(api.get("excitations"), dict) and "assign_sink" in str(api.get("excitations", {}).get("sink"))
    ), {"dc_solution_type_requested": api.get("dc_solution_type_requested")})

    # ---- preflight / budget ---------------------------------------------------
    pre = s.get("preflight") if isinstance(s.get("preflight"), dict) else {}
    budget = s.get("budget") if isinstance(s.get("budget"), dict) else {}
    harness = s.get("harness") if isinstance(s.get("harness"), dict) else {}
    elapsed = _safe_float(budget.get("elapsed_s"))
    total_b = _safe_float(budget.get("total_budget_s"))
    gate = _safe_float(pre.get("memory_gate_gb"))
    avail = _safe_float(pre.get("memory_available_gb"))
    check("preflight_gate_5gb", gate is not None and gate >= 5.0 - 1e-9, {"memory_gate_gb": gate})
    check("preflight_solution_gates_consistent", bool(
        pre.get("all_gates_passed") == (bool(pre.get("pyaedt_1_9_available")) and bool(pre.get("aedt_2026_1_available")) and bool(pre.get("memory_gate_passed")) and not any((pre.get("pids_before_run") or {}).values()))
    ), {"all_gates_passed": pre.get("all_gates_passed")})
    check("preflight_memory_gate_rederived", bool(gate is not None and avail is not None and pre.get("memory_gate_passed") is (avail >= gate - 1e-9)), {"available": avail, "gate": gate, "stored": pre.get("memory_gate_passed")})
    pb_pre = pre.get("pids_before_run") if isinstance(pre.get("pids_before_run"), dict) else {}
    check("preflight_no_residual_before_rederived", bool(pre.get("no_residual_aedt_processes_before") is not any((pb_pre or {}).values())), {"pids_before": pb_pre})
    mem_before = pre.get("memory_before") if isinstance(pre.get("memory_before"), dict) else {}
    check("preflight_memory_before_consistent", bool(_safe_float(mem_before.get("available_physical_gb")) == avail and pre.get("memory_gate_passed") is (avail is not None and gate is not None and avail >= gate - 1e-9)), {"memory_before": mem_before, "avail": avail})
    check("preflight_pyaedt_1_9_flag", isinstance(pre.get("pyaedt_1_9_available"), bool) and isinstance(pre.get("pyaedt_distribution_version"), str) and pre.get("pyaedt_1_9_available") == str(pre.get("pyaedt_distribution_version") or "").startswith("1.9"), {"version": pre.get("pyaedt_distribution_version"), "flag": pre.get("pyaedt_1_9_available")})
    infos_pre = pre.get("ansysedt_version_infos") if isinstance(pre.get("ansysedt_version_infos"), list) else []
    check("preflight_aedt_flag_consistent", bool(
        isinstance(pre.get("aedt_2026_1_available"), bool)
        and (
            not pre.get("aedt_2026_1_available")
            or (isinstance(pre.get("ansysedt_found_count"), int) and pre.get("ansysedt_found_count") >= 1 and any(isinstance(i, dict) and i.get("is_requested_version") is True for i in infos_pre))
        )
    ), {"found": pre.get("ansysedt_found_count"), "available": pre.get("aedt_2026_1_available")})
    check("preflight_all_gates_rederived", bool(pre.get("all_gates_passed") == (bool(pre.get("pyaedt_1_9_available")) and bool(pre.get("aedt_2026_1_available")) and bool(pre.get("memory_gate_passed")) and not any((pb_pre or {}).values()))), {"all_gates_passed": pre.get("all_gates_passed")})
    check("budget_within_700s", bool(elapsed is not None and total_b is not None and total_b <= HARD_BUDGET_CAP_S + 1e-9 and elapsed <= total_b + 1e-6 and budget.get("budget_respected") is True and harness.get("budget_respected") is True), {"elapsed_s": elapsed, "total_budget_s": total_b})
    check("budget_elapsed_consistent", bool(elapsed is not None and _close(s.get("elapsed_s"), elapsed, rel=1e-9, abs_tol=1e-6) and harness.get("elapsed_s") == elapsed), {"summary_elapsed": s.get("elapsed_s"), "budget_elapsed": elapsed, "harness_elapsed": harness.get("elapsed_s")})
    check("harness_basic_fields", bool(harness.get("non_graphical") is True and harness.get("solution_type_requested") == "DC Conduction" and harness.get("process_names_checked") == list(PROCESS_NAMES) and _safe_float(harness.get("memory_gate_gb")) is not None), {"non_graphical": harness.get("non_graphical"), "solution_type_requested": harness.get("solution_type_requested")})
    check("preflight_not_blocked_when_solved", bool(status not in (STATUS_VERIFIED_LIVE_DC, STATUS_UNVERIFIED_LIVE) or pre.get("all_gates_passed") is True), {"status": status, "all_gates_passed": pre.get("all_gates_passed")})

    # ---- model / geometry / setup ---------------------------------------------
    model = s.get("model") if isinstance(s.get("model"), dict) else {}
    cfg = model.get("config") if isinstance(model.get("config"), dict) else {}
    check("model_scope_coupon", isinstance(model.get("scope"), str) and "TWO_LAYER_COPPER_STRIPS" in str(model.get("scope")) and "NOT_A_TRANSFORMER" in str(model.get("scope")), model.get("scope"))
    check("model_geometry_dimensions", bool(
        _close(cfg.get("top_copper_length_m"), 12e-3) and _close(cfg.get("top_copper_width_m"), 3e-3) and _close(cfg.get("top_copper_thickness_m"), 35e-6)
        and _close(cfg.get("bottom_copper_length_m"), 12e-3) and _close(cfg.get("bottom_copper_width_m"), 3e-3) and _close(cfg.get("bottom_copper_thickness_m"), 35e-6)
        and _close(cfg.get("via_finished_diameter_m"), 0.3e-3) and _close(cfg.get("via_plating_thickness_m"), 25e-6)
        and _close(cfg.get("via_barrel_length_m"), 1.6e-3) and cfg.get("via_layout") == "2via"
    ), {"top_L": cfg.get("top_copper_length_m"), "via_d": cfg.get("via_finished_diameter_m")})
    check("model_material_sigma_58e6", _close(cfg.get("copper_conductivity_s_per_m"), 58.0e6), cfg.get("copper_conductivity_s_per_m"))
    check("model_current_1a", _close(cfg.get("current_a"), 1.0), cfg.get("current_a"))
    check("model_mesh_max_length_0p2mm", _close(cfg.get("mesh_max_length_m"), 0.2e-3), cfg.get("mesh_max_length_m"))
    check("model_mesh_max_elements_150k", cfg.get("mesh_max_elements") == 150_000, cfg.get("mesh_max_elements"))
    check("model_cores_2", cfg.get("cores") == 2, cfg.get("cores"))
    check("model_setup_props_requested", bool(
        cfg.get("maximum_passes") == 12 and cfg.get("minimum_passes") == 1 and cfg.get("minimum_converged_passes") == 1
        and _close(cfg.get("percent_error"), 1.0) and _close(cfg.get("percent_refinement"), 30.0)
    ), {"max": cfg.get("maximum_passes"), "min": cfg.get("minimum_passes"), "pct": cfg.get("percent_error"), "ref": cfg.get("percent_refinement")})
    check("geometry_signature_rederived", bool(
        isinstance(model.get("base_via3d_config"), dict)
        and via_validation.geometry_signature(model.get("base_via3d_config")) == (s.get("geometry") or {}).get("geometry_signature_sha256")
    ), {"stored": (s.get("geometry") or {}).get("geometry_signature_sha256")})
    canon_cfg = dict(model.get("base_via3d_config") or {})
    canon_cfg.update(_V014_CANONICAL_NAMES)
    try:
        canon_re = via_validation.geometry_signature(canon_cfg) if canon_cfg else None
    except Exception:
        canon_re = None
    check("geometry_matches_v014_canonical", bool(
        canon_re == _V014_CANONICAL_SIGNATURE
        and (s.get("geometry") or {}).get("canonical_geometry_signature_sha256") == canon_re
        and (s.get("geometry") or {}).get("matches_reference_v014") is True
        and (s.get("geometry") or {}).get("matches_v014_canonical_signature") is True
    ), {"canonical_recomputed": canon_re, "stored": (s.get("geometry") or {}).get("canonical_geometry_signature_sha256")})
    model_material = model.get("material") if isinstance(model.get("material"), dict) else {}
    solved_status_expected = status in (STATUS_VERIFIED_LIVE_DC, STATUS_UNVERIFIED_LIVE)
    cond_rb = model_material.get("conductivity_s_per_m_readback")
    units_rb = model_material.get("model_units_readback")
    check("material_readback_matches_58e6", bool(_close(cond_rb, 58.0e6) or (cond_rb is None and not solved_status_expected)), cond_rb)
    check("model_units_mm", bool(units_rb == "mm" or (units_rb is None and not solved_status_expected)), units_rb)
    region = model.get("region") if isinstance(model.get("region"), dict) else {}
    check("region_not_created", region.get("created") is False, region.get("created"))
    op = s.get("operating_point") if isinstance(s.get("operating_point"), dict) else {}
    check("operating_point_current_and_excitation", bool(_close(op.get("current_a"), 1.0) and op.get("excitation_type") == "dc_current_injection_plus_sink" and op.get("region_created") is False), {"current_a": op.get("current_a"), "type": op.get("excitation_type")})
    setup_s = s.get("setup") if isinstance(s.get("setup"), dict) else {}
    check("setup_dc_type_declared", setup_s.get("setup_type_requested") == "DC Conduction" and setup_s.get("cores") == 2, {"setup_type": setup_s.get("setup_type_requested"), "cores": setup_s.get("cores")})

    # ---- references -----------------------------------------------------------
    refs = s.get("references") if isinstance(s.get("references"), dict) else {}
    analytical = refs.get("analytical_l0") if isinstance(refs.get("analytical_l0"), dict) else {}
    naive_ohm = _safe_float(((analytical.get("naive_v014_style") or {}).get("r_dc_naive_total_ohm")))
    ladder_ohm = _safe_float(((analytical.get("ladder_1d_series_parallel") or {}).get("r_dc_ladder_opt_ohm")))
    check("analytical_naive_ref_present", bool(naive_ohm and naive_ohm > 0 and math.isclose(naive_ohm, 0.0025108102652911645, rel_tol=1e-12)), naive_ohm)
    check("analytical_ladder_ref_present", bool(ladder_ohm and ladder_ohm > 0 and math.isclose(ladder_ohm, 0.002417879470618752, rel_tol=1e-12)), ladder_ohm)
    v014 = refs.get("v014_100k") if isinstance(refs.get("v014_100k"), dict) else {}
    v014_r = _safe_float(v014.get("r_ac_equivalent_ohm"))
    check("v014_100khz_ref_present", bool(v014_r and math.isclose(v014_r, 0.002416328138, rel_tol=1e-12) and v014.get("status") == "UNVERIFIED_LIVE"), {"r": v014_r, "status": v014.get("status")})
    v017_ref = refs.get("v017_lowfreq") if isinstance(refs.get("v017_lowfreq"), dict) else {}
    v017_100_r = _safe_float(v017_ref.get("r_ac_100hz_ohm"))
    v017_1k_r = _safe_float(v017_ref.get("r_ac_1khz_optional_ohm"))
    check("v017_100hz_ref_present", bool(v017_100_r and math.isclose(v017_100_r, 0.002386988992, rel_tol=1e-12) and v017_ref.get("status") == "UNVERIFIED_LIVE"), {"r": v017_100_r, "status": v017_ref.get("status")})

    # ---- per-case checks -------------------------------------------------------
    cases = s.get("cases") if isinstance(s.get("cases"), list) else []
    cleanup_list: list[dict[str, Any]] = []
    solved_any = False
    check("cases_nonempty", len(cases) >= 1 and isinstance(cases[0], dict), len(cases))
    first = cases[0] if cases and isinstance(cases[0], dict) else {}
    check("first_case_id", first.get("case_id") == CASE_ID and first.get("required") is True, {"case_id": first.get("case_id"), "required": first.get("required")})
    carrier = first.get("case_id") if isinstance(first.get("case_id"), str) else "case"
    attempt_statuses = ("SOLVED", "FAILED", "TIMEOUT")
    for idx, case in enumerate(cases):
        if not isinstance(case, dict):
            check(f"case[{idx}]_is_object", False)
            continue
        cid = str(case.get("case_id"))
        st = case.get("case_status")
        check(f"case[{cid}]_status_vocabulary", st in ALLOWED_CASE_STATUSES, st)
        if st in ("NOT_RUN", "BLOCKED_PREFLIGHT", "SKIPPED_BUDGET"):
            check(f"case[{cid}]_not_attempted_no_results", case.get("attempted") is False and (case.get("results") or []) == [] and case.get("solved") is False, {"attempted": case.get("attempted"), "results_len": len(case.get("results") or [])})
            check(f"case[{cid}]_not_attempted_has_reason", bool(case.get("failure_reason")), case.get("failure_reason"))
            continue
        if st not in attempt_statuses:
            continue
        check(f"case[{cid}]_attempted_true", case.get("attempted") is True, case.get("attempted"))
        solve = case.get("solve") if isinstance(case.get("solve"), dict) else {}
        harness_c = case.get("harness") if isinstance(case.get("harness"), dict) else {}
        if st == "SOLVED":
            solved_any = True
            check(f"case[{cid}]_solve_flags", solve.get("analyze_returned") is True and solve.get("is_solved") is True and solve.get("solve_completed") is True, {"analyze_returned": solve.get("analyze_returned"), "is_solved": solve.get("is_solved"), "solve_completed": solve.get("solve_completed")})
            check(f"case[{cid}]_analyze_called_once", solve.get("analyze_called") is True and solve.get("analyze_calls") == 1, {"analyze_called": solve.get("analyze_called"), "analyze_calls": solve.get("analyze_calls")})
            check(f"case[{cid}]_runner_status", solve.get("runner_status") == RUNNER_STATUS_SOLVED, solve.get("runner_status"))
            check(f"case[{cid}]_solved_flag_and_no_explicit_error", case.get("solved") is True and case.get("explicit_solver_error") is False, {"solved": case.get("solved"), "explicit_solver_error": case.get("explicit_solver_error")})
            rt = solve.get("runtime_solution_type")
            check(f"case[{cid}]_runtime_solution_type_dc_conduction", _normalize_solution_type(rt) == "dcconduction" and case.get("runtime_solution_type_is_dc_conduction") is True, rt)
            check(f"case[{cid}]_pyaedt_version_1_9", str(harness_c.get("pyaedt_version") or "").startswith("1.9"), harness_c.get("pyaedt_version"))
            check(f"case[{cid}]_aedt_runtime_version_2026_1", str(harness_c.get("aedt_version_id_runtime") or "").startswith("2026.1"), harness_c.get("aedt_version_id_runtime"))
            check(f"case[{cid}]_desktop_released", harness_c.get("desktop_released") is True, harness_c.get("desktop_released"))
            check(f"case[{cid}]_aedt_normal_completion_message", any("normal completion of simulation" in str(m).lower() for m in (solve.get("aedt_messages_tail") or [])), solve.get("aedt_messages_tail"))
            error_tokens = tuple(ERROR_MESSAGE_TOKENS)
            check(f"case[{cid}]_no_error_messages", not any(any(tok in str(m).lower() for tok in error_tokens) for m in (solve.get("aedt_messages_tail") or [])), solve.get("aedt_messages_tail"))
            check(f"case[{cid}]_timed_out_false", harness_c.get("timed_out") is False, harness_c.get("timed_out"))
            check(f"case[{cid}]_no_memory_failure", case.get("memory_failure") is None, case.get("memory_failure"))

            rows = case.get("results") if isinstance(case.get("results"), list) else []
            check(f"case[{cid}]_one_result_row", len(rows) == 1 and isinstance(rows[0], dict), len(rows))
            row = rows[0] if rows and isinstance(rows[0], dict) else {}
            pc = case.get("postchecks") if isinstance(case.get("postchecks"), dict) else {}
            amp = _safe_float(row.get("current_a"))
            loss = _safe_float(row.get("raw_ohmic_loss_w"))
            r_dc = _safe_float(row.get("r_dc_ohm"))
            loss_ok = bool(loss is not None and loss > 0.0)
            check(f"case[{cid}]_row_current_1a", _close(amp, 1.0), amp)
            check(f"case[{cid}]_raw_ohmic_loss_positive_finite", loss_ok, loss)
            if loss_ok:
                check(f"case[{cid}]_r_dc_positive_finite", bool(r_dc is not None and r_dc > 0.0), r_dc)
                recomputed = (loss / (amp * amp)) if (loss is not None and amp is not None and amp > 0) else None
                check(f"case[{cid}]_r_dc_rederived_from_ohmic_loss", bool(recomputed is not None and r_dc is not None and _close(recomputed, r_dc, rel=1e-9, abs_tol=0.0)), {"recomputed_ohm": recomputed, "recorded_ohm": r_dc})
                check(f"case[{cid}]_r_dc_mohm_consistent", bool(r_dc is not None and _is_number(row.get("r_dc_mohm")) and _close(row.get("r_dc_mohm"), r_dc * 1e3, rel=1e-9)), row.get("r_dc_mohm"))
                v_derived = _safe_float(row.get("terminal_voltage_derived_v"))
                v_term = _safe_float(row.get("terminal_voltage_v"))
                check(f"case[{cid}]_terminal_voltage_derived_rederived", bool(loss is not None and amp and v_derived is not None and _close(v_derived, loss / amp, rel=1e-9, abs_tol=0.0)), {"derived": v_derived, "expected": (loss / amp) if (loss and amp) else None})
                check(f"case[{cid}]_voltage_current_power_consistent", bool(v_derived is not None and amp is not None and loss is not None and _close(v_derived * amp, loss, rel=1e-9, abs_tol=0.0)), {"V": v_derived, "I": amp, "P": loss})
                v_cross = pc.get("terminal_voltage_crosscheck", {}).get("detail") if isinstance(pc.get("terminal_voltage_crosscheck"), dict) else {}
                v_cross = v_cross if isinstance(v_cross, dict) else {}
                if v_cross.get("available") is True:
                    v_ind = _safe_float(v_cross.get("independent_voltage_v"))
                    rel_v = _safe_float(v_cross.get("relative_difference"))
                    ok_v = bool(v_ind is not None and v_derived is not None and rel_v is not None and v_derived > 0 and math.isclose(rel_v, abs(v_ind - v_derived) / v_derived, rel_tol=1e-9, abs_tol=1e-12) and rel_v <= VOLTAGE_CROSSCHECK_REL + 1e-12 and v_term == v_ind and v_cross.get("passed") is True)
                else:
                    ok_v = bool(v_term == v_derived and row.get("terminal_voltage_source") == "derived_from_ohmic_loss_P_over_I" and v_cross.get("passed") is True)
                check(f"case[{cid}]_terminal_voltage_crosscheck_rederived", ok_v, {"v_terminal": v_term, "v_derived": v_derived, "crosscheck": v_cross})

                post = case.get("postprocess") if isinstance(case.get("postprocess"), dict) else {}
                cands = [c for c in (post.get("ohmic_candidates") or []) if isinstance(c, dict) and c.get("ok")]
                sel_loss = _safe_float(post.get("selected_ohmic_loss_w"))
                check(f"case[{cid}]_row_power_matches_postprocess_selection", bool(loss is not None and sel_loss is not None and _close(loss, sel_loss, rel=1e-12, abs_tol=0.0) and row.get("power_source") == post.get("selected_source") and row.get("power_expression") == post.get("selected_expression")), {"row_loss": loss, "post_selected": sel_loss, "row_source": row.get("power_source"), "post_source": post.get("selected_source")})
                check(f"case[{cid}]_ohmic_candidates_rederived_from_raw_evidence", bool(cands and any(_close(c.get("value_w"), loss, rel=1e-12, abs_tol=0.0) for c in cands)), {"candidate_count": len(cands)})
                fc_ev = post.get("fields_calculator") if isinstance(post.get("fields_calculator"), dict) else {}
                fc_attempts = {str(a.get("source_expression")): a for a in (fc_ev.get("ohmic_attempts") or []) if isinstance(a, dict)}
                fc_cands = [c for c in cands if c.get("source") == "fields_calculator_volume_integral"]
                fc_ok = True
                for c in fc_cands:
                    att = fc_attempts.get(str(c.get("expression")))
                    if not att or _safe_float(att.get("parsed_value")) != _safe_float(c.get("value_w")) or att.get("fld_sha256") != c.get("fld_sha256"):
                        fc_ok = False
                check(f"case[{cid}]_fields_calc_candidates_match_raw_attempts", fc_ok, {"fc_candidates": len(fc_cands), "fc_attempts": len(fc_attempts)})
                rep = post.get("report_extractions") if isinstance(post.get("report_extractions"), dict) else {}
                rep_vals = {(_safe_float(v.get("value_si")), str(v.get("expression"))) for v in rep.values() if isinstance(v, dict) and v.get("ok")}
                rep_cands = [c for c in cands if str(c.get("source", "")).startswith("pyaedt_report:")]
                check(f"case[{cid}]_report_candidates_match_raw_extractions", all((_safe_float(c.get("value_w")), str(c.get("expression"))) in rep_vals for c in rep_cands), {"report_candidates": len(rep_cands)})
                groups: dict[str, float] = {}
                for c in cands:
                    grp = str(c.get("source", "")).split(":")[0]
                    if grp not in groups:
                        groups[grp] = float(c["value_w"])
                cross_stored = post.get("ohmic_crosscheck") if isinstance(post.get("ohmic_crosscheck"), dict) else {}
                if len(groups) >= 2 and sel_loss:
                    max_rel = max(abs(v - sel_loss) / abs(sel_loss) for v in groups.values())
                    cross_ok = bool(cross_stored.get("available") is True and cross_stored.get("passed") is (max_rel <= OHMIC_CROSSCHECK_REL + 1e-12) and _close(cross_stored.get("max_relative_difference"), max_rel, rel=1e-9, abs_tol=1e-12) and cross_stored.get("single_source") is False)
                else:
                    max_rel = None
                    cross_ok = bool(len(groups) == 1 and cross_stored.get("available") is False and cross_stored.get("passed") is True and cross_stored.get("single_source") is True)
                check(f"case[{cid}]_ohmic_crosscheck_rederived", cross_ok, {"groups": groups, "selected": sel_loss, "stored": {k: cross_stored.get(k) for k in ("available", "passed", "max_relative_difference", "single_source")}})
            else:
                check(f"case[{cid}]_r_dc_absent_when_loss_missing", r_dc is None, {"r_dc": r_dc})
                check(f"case[{cid}]_raw_loss_postcheck_failed", pc.get("raw_ohmic_loss_extracted", {}).get("passed") is False and pc.get("raw_ohmic_loss_extracted", {}).get("required") is True, {"postcheck": pc.get("raw_ohmic_loss_extracted")})

            # postchecks consistency
            required_pc = {k: v for k, v in pc.items() if isinstance(v, dict) and v.get("required")}
            failed_pc = sorted(k for k, v in required_pc.items() if not v.get("passed"))
            check(f"case[{cid}]_failed_postchecks_consistent", failed_pc == sorted(case.get("failed_postchecks") or []) and case.get("postchecks_passed") == (not failed_pc), {"computed_failed": failed_pc, "stored_failed": case.get("failed_postchecks"), "postchecks_passed": case.get("postchecks_passed")})
            core_keys = ("solve_completed", "dc_conduction_solution_type", "normal_completion_message", "adaptive_mesh_converged", "mesh_statistics_captured", "energy_posterior", "geometry_mesh_settings_recorded", "dc_excitations_recorded", "raw_ohmic_loss_extracted", "ohmic_loss_source_crosscheck", "r_dc_finite_positive", "r_dc_rederived_from_ohmic_loss", "voltage_current_power_consistent", "terminal_voltage_crosscheck", "r_dc_within_10pct_of_ladder_1d", "r_dc_within_15pct_of_naive_1d")
            check(f"case[{cid}]_core_postchecks_present", all(k in pc and isinstance(pc.get(k), dict) and pc.get(k, {}).get("required") is True for k in core_keys), [k for k in core_keys if not (k in pc and isinstance(pc.get(k), dict) and pc.get(k, {}).get("required") is True)])

            # mesh / convergence re-derivation
            mc = case.get("mesh_and_convergence") if isinstance(case.get("mesh_and_convergence"), dict) else {}
            stats = mc.get("statistics") if isinstance(mc.get("statistics"), dict) else {}
            total_el = stats.get("total_mesh_elements")
            objects = stats.get("objects") if isinstance(stats.get("objects"), dict) else {}
            tets = (objects.get("top_copper") or {}).get("num_tets") if isinstance(objects.get("top_copper"), dict) else None
            check(f"case[{cid}]_mesh_stats_positive_ints", isinstance(total_el, int) and not isinstance(total_el, bool) and total_el > 0 and isinstance(tets, int) and not isinstance(tets, bool) and tets > 0, {"total": total_el, "top_copper_tets": tets})
            passes = mc.get("adaptive_passes") if isinstance(mc.get("adaptive_passes"), list) else []
            check(f"case[{cid}]_adaptive_passes_nonempty", len(passes) >= 1 and all(isinstance(p, dict) and isinstance(p.get("pass"), int) for p in passes), passes[:4])
            energy = mc.get("energy_posterior") if isinstance(mc.get("energy_posterior"), dict) else {}
            last = energy.get("last_pass") if isinstance(energy.get("last_pass"), dict) else {}
            ee = _safe_float(last.get("energy_error_pct"))
            de = _safe_float(last.get("delta_energy_pct"))
            pct_err = _safe_float(cfg.get("percent_error"))
            energy_re = bool(energy.get("passed") is True and ee is not None and de is not None and pct_err is not None and ee <= pct_err + 1e-9 and de <= pct_err + 1e-9 and isinstance(last.get("tetrahedra"), int) and last.get("tetrahedra") > 0 and _is_number(last.get("total_energy_j")) and last.get("total_energy_j") > 0)
            check(f"case[{cid}]_energy_posterior_rederived", energy_re, {"energy_error_pct": ee, "delta_energy_pct": de, "percent_error": pct_err, "last_pass": last})
            check(f"case[{cid}]_energy_postcheck_matches", bool(pc.get("energy_posterior", {}).get("passed") is energy_re), {"postcheck_flag": pc.get("energy_posterior", {}).get("passed"), "rederived": energy_re})
            conv = mc.get("convergence") if isinstance(mc.get("convergence"), dict) else {}
            cp, mp = conv.get("completed_passes"), conv.get("max_passes")
            check(f"case[{cid}]_convergence_passes_consistent", isinstance(cp, int) and isinstance(mp, int) and 1 <= cp <= mp and len(passes) == cp, {"completed": cp, "max": mp, "passes_len": len(passes)})
            check(f"case[{cid}]_adaptive_warning_absent", mc.get("adaptive_converged_warning_present") is False, mc.get("adaptive_converged_warning_present"))

            # settings / boundary readback
            gms = case.get("geometry_mesh_settings") if isinstance(case.get("geometry_mesh_settings"), dict) else {}
            rb = gms.get("setup_props_readback") if isinstance(gms.get("setup_props_readback"), dict) else {}
            requested_s = gms.get("setup_props_requested") if isinstance(gms.get("setup_props_requested"), dict) else {}
            check(f"case[{cid}]_setup_props_requested_consistent", bool(requested_s.get("MaximumPasses") == 12 and requested_s.get("MinimumPasses") == 1 and requested_s.get("MinimumConvergedPasses") == 1 and _close(requested_s.get("PercentError"), 1.0) and _close(requested_s.get("PercentRefinement"), 30.0)), requested_s)
            check(f"case[{cid}]_setup_readback_max_passes", rb.get("MaximumPasses") == 12, rb.get("MaximumPasses"))
            check(f"case[{cid}]_setup_readback_min_passes", rb.get("MinimumPasses") == 1, rb.get("MinimumPasses"))
            check(f"case[{cid}]_setup_readback_min_converged", rb.get("MinimumConvergedPasses") == 1, rb.get("MinimumConvergedPasses"))
            check(f"case[{cid}]_setup_readback_percent_error", _close(rb.get("PercentError"), 1.0), rb.get("PercentError"))
            check(f"case[{cid}]_setup_readback_percent_refinement", _close(rb.get("PercentRefinement"), 30.0), rb.get("PercentRefinement"))
            check(f"case[{cid}]_mesh_settings_match_model", bool(_close(gms.get("mesh_max_length_mm"), 0.2) and gms.get("mesh_max_elements") == 150_000 and gms.get("cores") == 2 and gms.get("model_units_readback") == "mm" and gms.get("region_created") is False), {"length_mm": gms.get("mesh_max_length_mm"), "elements": gms.get("mesh_max_elements"), "cores": gms.get("cores"), "units": gms.get("model_units_readback")})
            check(f"case[{cid}]_material_readback_58e6", _close(gms.get("material_conductivity_readback_s_per_m"), 58.0e6), gms.get("material_conductivity_readback_s_per_m"))
            fids = gms.get("terminal_face_ids") if isinstance(gms.get("terminal_face_ids"), dict) else {}
            tprops = gms.get("terminal_props") if isinstance(gms.get("terminal_props"), dict) else {}
            in_p = tprops.get(TERMINAL_IN_NAME) if isinstance(tprops.get(TERMINAL_IN_NAME), dict) else {}
            sink_p = tprops.get(SINK_NAME) if isinstance(tprops.get(SINK_NAME), dict) else {}
            face_top, face_bot = fids.get("top_in"), fids.get("bottom_out")
            check(f"case[{cid}]_boundary_current_props", bool(face_top is not None and face_bot is not None and int(face_top) != int(face_bot) and isinstance(in_p.get("Faces"), list) and [int(x) for x in in_p["Faces"]] == [int(face_top)] and _close(_parse_amplitude_a(in_p.get("Current")), 1.0) and in_p.get("Point out of terminal") in (False, 0, "false", "False")), {"faces": in_p.get("Faces"), "current": in_p.get("Current"), "swap": in_p.get("Point out of terminal")})
            check(f"case[{cid}]_boundary_sink_props", bool(face_bot is not None and isinstance(sink_p.get("Faces"), list) and [int(x) for x in sink_p["Faces"]] == [int(face_bot)]), {"faces": sink_p.get("Faces")})
            pc_gms = pc.get("geometry_mesh_settings_recorded", {}).get("detail") if isinstance(pc.get("geometry_mesh_settings_recorded"), dict) else {}
            pc_gms = pc_gms if isinstance(pc_gms, dict) else {}
            settings_expected = bool(
                not (pc_gms.get("setup_readback_problems") or pc_gms.get("boundary_problems"))
                and rb.get("MaximumPasses") == 12
                and rb.get("MinimumPasses") == 1
                and rb.get("MinimumConvergedPasses") == 1
                and _close(rb.get("PercentError"), 1.0)
                and _close(rb.get("PercentRefinement"), 30.0)
                and _close(gms.get("material_conductivity_readback_s_per_m"), 58.0e6)
                and gms.get("model_units_readback") == "mm"
                and _close(gms.get("mesh_max_length_mm"), 0.2)
                and gms.get("mesh_max_elements") == 150_000
                and gms.get("cores") == 2
                and gms.get("region_created") is False
            )
            check(f"case[{cid}]_settings_postcheck_matches_readback", bool(pc.get("geometry_mesh_settings_recorded", {}).get("passed") == settings_expected), {"flag": pc.get("geometry_mesh_settings_recorded", {}).get("passed"), "expected": settings_expected})

            # raw files hashed evidence
            raw_ext = case.get("raw_extraction") if isinstance(case.get("raw_extraction"), dict) else {}
            all_raw = list(raw_ext.get("sd_files") or []) + list(raw_ext.get("fld_files") or [])
            raw_shaped = all(isinstance(f, dict) and isinstance(f.get("relative_path"), str) and ":" not in str(f.get("relative_path")) and isinstance(f.get("sha256"), str) and _SHA256_RE.match(str(f.get("sha256"))) and isinstance(f.get("size_bytes"), int) and f.get("size_bytes", -1) >= 0 for f in all_raw)
            check(f"case[{cid}]_raw_files_hashed", bool(all_raw and raw_shaped), {"raw_file_count": len(all_raw)})
            fld_sha_ok = True
            if str(post.get("selected_source")) == "fields_calculator_volume_integral":
                sel_fld = next((c for c in cands if c.get("source") == "fields_calculator_volume_integral" and _close(c.get("value_w"), loss, rel=1e-12, abs_tol=0.0)), None)
                fld_hashes = {f.get("relative_path"): f.get("sha256") for f in (raw_ext.get("fld_files") or []) if isinstance(f, dict)}
                fld_sha_ok = bool(sel_fld and sel_fld.get("fld_file") in fld_hashes and fld_hashes.get(sel_fld.get("fld_file")) == sel_fld.get("fld_sha256"))
            check(f"case[{cid}]_selected_fld_hash_matches_raw_extraction", fld_sha_ok, {"selected_source": post.get("selected_source")})
            check(f"case[{cid}]_api_call_sequence_has_dc_calls", bool(all(t in (solve.get("api_call_sequence") or []) for t in ("ansys.aedt.core.Maxwell3d", "m3d.modeler.create_box", "m3d.modeler.unite", "m3d.assign_current", "m3d.assign_sink", "m3d.mesh.assign_length_mesh", "m3d.create_setup", "m3d.analyze", "m3d.release_desktop")) and "m3d.eddy_effects_on" not in (solve.get("api_call_sequence") or [])), solve.get("api_call_sequence"))

            # comparisons re-derivation
            comps = row.get("comparisons") if isinstance(row.get("comparisons"), dict) else {}
            if r_dc is not None:
                for key, ref_val, name in (
                    ("vs_naive_1d_segments", naive_ohm, "naive"),
                    ("vs_ladder_1d_opt", ladder_ohm, "ladder"),
                    ("vs_v014_100khz_coarse", v014_r, "v014"),
                    ("vs_v017_100hz", v017_100_r, "v017_100hz"),
                    ("vs_v017_1khz_optional", v017_1k_r, "v017_1khz"),
                ):
                    comp = comps.get(key) if isinstance(comps.get(key), dict) else {}
                    if ref_val is None:
                        check(f"case[{cid}]_comparison_{name}_present", not comp, {"reference": ref_val})
                        continue
                    ratio = r_dc / ref_val
                    check(f"case[{cid}]_comparison_{name}_rederived", bool(_is_number(comp.get("ratio")) and _close(comp.get("ratio"), ratio, rel=1e-9) and _close(comp.get("relative_difference_pct"), (ratio - 1.0) * 100.0, rel=1e-9, abs_tol=1e-9) and _close(comp.get("r_dc_ohm"), r_dc, rel=1e-12) and comp.get("r_dc_le_reference") is (r_dc <= ref_val)), {"stored_ratio": comp.get("ratio"), "recomputed_ratio": ratio})
            else:
                check(f"case[{cid}]_comparisons_empty_without_r_dc", comps == {}, sorted(comps.keys()))
        else:
            check(f"case[{cid}]_not_solved_flag", case.get("solved") is False, case.get("solved"))
            check(f"case[{cid}]_failed_has_reason", bool(case.get("failure_reason")), case.get("failure_reason"))
            check(f"case[{cid}]_failed_has_no_results", (case.get("results") or []) == [], len(case.get("results") or []))
            check(f"case[{cid}]_failed_postchecks_recorded", isinstance(case.get("failed_postchecks"), list) and len(case.get("failed_postchecks") or []) >= 1, case.get("failed_postchecks"))

        # cleanup manifest checks for every attempted case
        cu = case.get("raw_cleanup") if isinstance(case.get("raw_cleanup"), dict) else None
        cleanup_ok = False
        if isinstance(cu, dict):
            cleanup_list.append(cu)
            files = cu.get("deleted_files") if isinstance(cu.get("deleted_files"), list) else []
            files_shaped = all(
                isinstance(f, dict)
                and isinstance(f.get("relative_path"), str)
                and bool(f["relative_path"])
                and ":" not in f["relative_path"]
                and not f["relative_path"].startswith(("/", "\\"))
                and isinstance(f.get("sha256"), str)
                and _SHA256_RE.match(f["sha256"]) is not None
                and isinstance(f.get("size_bytes"), int)
                and not isinstance(f.get("size_bytes"), bool)
                and f["size_bytes"] >= 0
                for f in files
            )
            bytes_sum = int(sum(int(f.get("size_bytes", 0)) for f in files if isinstance(f, dict) and isinstance(f.get("size_bytes"), int)))
            workdir_label = str(cu.get("workdir") or "")
            cleanup_ok = bool(
                cu.get("removed") is True
                and cu.get("status") == "deleted_after_hash_manifest"
                and cu.get("error") is None
                and cu.get("deleted_file_count") == len(files)
                and cu.get("total_bytes_deleted") == bytes_sum
                and files_shaped
                and workdir_label == "<TEMP>/" + WORKDIR_NAME
                and cu.get("allowed_root") == "<TEMP>"
                and harness_c.get("temp_dir_removed_after_cleanup") is True
            )
        check(f"case[{cid}]_raw_cleanup_manifest_consistent", cleanup_ok, {"deleted_file_count": (cu or {}).get("deleted_file_count"), "total_bytes_deleted": (cu or {}).get("total_bytes_deleted"), "removed": (cu or {}).get("removed"), "workdir": (cu or {}).get("workdir")})
        pb = harness_c.get("pids_before") if isinstance(harness_c.get("pids_before"), dict) else {}
        pa = harness_c.get("pids_after") if isinstance(harness_c.get("pids_after"), dict) else {}
        lp = harness_c.get("leftover_pids") if isinstance(harness_c.get("leftover_pids"), dict) else {}
        new_left = _new_pids(pa, pb) if pb and pa else {}
        check(f"case[{cid}]_process_cleanup_ok", bool(harness_c.get("process_cleanup_ok") is True and not any((lp or {}).values()) and not any(new_left.values()) and isinstance(harness_c.get("memory_before"), dict) and isinstance(harness_c.get("memory_after"), dict)), {"process_cleanup_ok": harness_c.get("process_cleanup_ok"), "leftover_pids": lp})
        check(f"case[{cid}]_no_timeout_on_solved", st != "SOLVED" or harness_c.get("timed_out") is False, harness_c.get("timed_out"))

    if not cases or (cases and not isinstance(cases[0], dict)):
        check("solved_case_evidence_present", False, "no case record")

    # ---- dc anchor / comparisons / anchor checks --------------------------------
    anchor = s.get("dc_anchor") if isinstance(s.get("dc_anchor"), dict) else {}
    anchor_checks = s.get("anchor_checks") if isinstance(s.get("anchor_checks"), dict) else {}
    req_rows = first.get("results") if isinstance(first.get("results"), list) else []
    req_row = req_rows[0] if req_rows and isinstance(req_rows[0], dict) else {}
    r_dc_anchor = _safe_float(anchor.get("r_dc_ohm"))
    loss_anchor = _safe_float(anchor.get("raw_ohmic_loss_w"))
    check("anchor_kind", anchor.get("kind") == "MAXWELL_3D_DC_CONDUCTION_COUPON_RDC", anchor.get("kind"))
    check("anchor_not_full_transformer", anchor.get("not_full_transformer") is True and anchor.get("not_manufacturing_release") is True, {"not_full_transformer": anchor.get("not_full_transformer"), "not_manufacturing_release": anchor.get("not_manufacturing_release")})
    check("anchor_flags_consistent", bool(anchor.get("is_real_dc_conduction_result") == (first.get("solved") is True) and anchor.get("is_certified_rdc_coupon_scope") == (status == STATUS_VERIFIED_LIVE_DC)), {"real": anchor.get("is_real_dc_conduction_result"), "cert": anchor.get("is_certified_rdc_coupon_scope"), "status": status})
    check("anchor_current_1a", _close(anchor.get("current_a"), 1.0), anchor.get("current_a"))
    if r_dc_anchor is None:
        check("anchor_no_result_without_case_row", not req_row or _safe_float(req_row.get("r_dc_ohm")) is None, {"anchor_r_dc": None})
    else:
        check("anchor_matches_case_row", bool(_is_number(req_row.get("r_dc_ohm")) and _close(r_dc_anchor, req_row.get("r_dc_ohm"), rel=1e-12) and _close(loss_anchor, req_row.get("raw_ohmic_loss_w"), rel=1e-12) and anchor.get("ohmic_loss_source") == req_row.get("power_source")), {"anchor_r": r_dc_anchor, "row_r": req_row.get("r_dc_ohm")})
        check("anchor_r_dc_rederived_from_loss", bool(loss_anchor and _close(r_dc_anchor, loss_anchor / 1.0, rel=1e-9, abs_tol=0.0)), {"r_dc": r_dc_anchor, "loss": loss_anchor})
        anchor_comps = anchor.get("comparisons") if isinstance(anchor.get("comparisons"), dict) else {}
        check("anchor_comparisons_match_case_row", anchor_comps == (req_row.get("comparisons") or {}), {"anchor_keys": sorted(anchor_comps.keys()), "row_keys": sorted((req_row.get("comparisons") or {}).keys())})
        ac_ladder = anchor_checks.get("r_dc_within_10pct_of_ladder_1d") or {}
        ac_naive = anchor_checks.get("r_dc_within_15pct_of_naive_1d") or {}
        if ladder_ohm:
            ratio_l = r_dc_anchor / ladder_ohm
            check("anchor_check_ladder_band_rederived", bool(ac_ladder.get("passed") == (abs(ratio_l - 1.0) <= PLAUSIBILITY_BAND_LADDER_REL + 1e-12) and ac_ladder.get("required") is True), {"stored": ac_ladder.get("passed"), "ratio": ratio_l})
        else:
            check("anchor_check_ladder_band_rederived", False, "ladder ref missing")
        if naive_ohm:
            ratio_n = r_dc_anchor / naive_ohm
            check("anchor_check_naive_band_rederived", bool(ac_naive.get("passed") == (abs(ratio_n - 1.0) <= PLAUSIBILITY_BAND_NAIVE_REL + 1e-12) and ac_naive.get("required") is True), {"stored": ac_naive.get("passed"), "ratio": ratio_n})
        else:
            check("anchor_check_naive_band_rederived", False, "naive ref missing")
        comps_row = req_row.get("comparisons") if isinstance(req_row.get("comparisons"), dict) else {}
        for check_name, comp_key in (("ordering_r_dc_le_v017_100hz", "vs_v017_100hz"), ("ordering_r_dc_le_v014_100khz", "vs_v014_100khz_coarse")):
            ac = anchor_checks.get(check_name) or {}
            comp = comps_row.get(comp_key) if isinstance(comps_row.get(comp_key), dict) else {}
            ref_r = _safe_float(comp.get("reference_ohm"))
            check(f"anchor_{check_name}_rederived", bool(ac.get("required") is False and (ref_r is None or ac.get("passed") == (r_dc_anchor <= ref_r))), {"stored": ac.get("passed"), "ref": ref_r})
    check("anchor_checks_required_evidence_rederived", bool((anchor_checks.get("required_dc_conduction_case_solved_and_postchecks_passed") or {}).get("passed") == bool(first.get("solved") is True and first.get("postchecks_passed") is True and not (first.get("failed_postchecks") or []) and r_dc_anchor is not None and r_dc_anchor > 0.0)), {"stored": (anchor_checks.get("required_dc_conduction_case_solved_and_postchecks_passed") or {}).get("passed")})

    # ---- cleanup totals / process proof / scope isolation -----------------------
    totals = s.get("raw_cleanup_totals") if isinstance(s.get("raw_cleanup_totals"), dict) else {}
    sum_files = int(sum(int(cu.get("deleted_file_count", 0) or 0) for cu in cleanup_list))
    sum_bytes = int(sum(int(cu.get("total_bytes_deleted", 0) or 0) for cu in cleanup_list))
    attempted_cases = [c for c in cases if isinstance(c, dict) and c.get("attempted") and c.get("case_status") in attempt_statuses]
    check("cleanup_totals_rederived", bool(totals.get("deleted_file_count") == sum_files and totals.get("total_bytes_deleted") == sum_bytes and totals.get("executed_cases_with_cleanup") == len(cleanup_list) and totals.get("attempted_case_count") == len(attempted_cases) and totals.get("solved_case_count") == sum(1 for c in cases if isinstance(c, dict) and c.get("case_status") == "SOLVED") and totals.get("all_removed") == (len(cleanup_list) == len(attempted_cases) and all(cu.get("removed") is True for cu in cleanup_list))), {"files": sum_files, "bytes": sum_bytes, "stored": {k: totals.get(k) for k in ("deleted_file_count", "total_bytes_deleted", "executed_cases_with_cleanup", "attempted_case_count", "all_removed")}})
    proof = s.get("cleanup_and_process_proof") if isinstance(s.get("cleanup_and_process_proof"), dict) else {}
    pb = harness.get("pids_before") if isinstance(harness.get("pids_before"), dict) else {}
    pa = harness.get("pids_after") if isinstance(harness.get("pids_after"), dict) else {}
    leftover = _new_pids(pa, pb) if pa and pb else {}
    check("process_proof_rederived", bool(proof.get("process_names_checked") == list(PROCESS_NAMES) and proof.get("no_residual_aedt_processes") is True and proof.get("process_cleanup_ok") is True and not any(leftover.values()) and not any((proof.get("leftover_pids_after_run") or {}).values()) and proof.get("pids_after_run") == pa and proof.get("pids_before_run") == pb and proof.get("all_workdirs_removed") is True and proof.get("total_deleted_files") == sum_files and proof.get("total_bytes_deleted") == sum_bytes), {"process_names_checked": proof.get("process_names_checked"), "leftover_recomputed": leftover, "proof_total_bytes": proof.get("total_bytes_deleted"), "sum_bytes": sum_bytes})
    iso = s.get("scope_isolation") if isinstance(s.get("scope_isolation"), dict) else {}
    old = iso.get("old_summaries_read_only") if isinstance(iso.get("old_summaries_read_only"), dict) else {}
    old_before = old.get("before") if isinstance(old.get("before"), list) else []
    old_after = old.get("after") if isinstance(old.get("after"), list) else []
    check("old_summaries_unchanged_proof", bool(iso.get("merged_into_old_campaign_status") is False and old.get("unchanged") is True and old_before == old_after and len(old_after) == len(OLD_SUMMARY_RELPATHS) and all(item.get("exists") is True and isinstance(item.get("sha256"), str) and _SHA256_RE.match(item["sha256"]) for item in old_after)), {"unchanged": old.get("unchanged"), "count": len(old_after)})
    check("scope_isolation_declarations", bool(iso.get("main_db_touched") is False and iso.get("v003_model_touched") is False and isinstance(iso.get("files_written_by_this_script"), list) and len(iso.get("files_written_by_this_script") or []) == 2), {"main_db_touched": iso.get("main_db_touched")})

    # ---- failed_postchecks / status consistency ---------------------------------
    recomputed_failed: list[str] = []
    for name in first.get("failed_postchecks") or []:
        if str(name) not in recomputed_failed:
            recomputed_failed.append(str(name))
    for name, item in anchor_checks.items():
        if isinstance(item, dict) and item.get("required") and not item.get("passed") and name not in recomputed_failed:
            recomputed_failed.append(name)
    if elapsed is None or total_b is None or elapsed > total_b + 1e-6 or total_b > HARD_BUDGET_CAP_S + 1e-9:
        if "total_budget_respected" not in recomputed_failed:
            recomputed_failed.append("total_budget_respected")
    check("failed_postchecks_consistent", sorted(recomputed_failed) == sorted(str(x) for x in (s.get("failed_postchecks") or [])) and s.get("postchecks_passed") == (not recomputed_failed), {"recomputed": recomputed_failed, "stored": s.get("failed_postchecks"), "postchecks_passed": s.get("postchecks_passed")})

    all_case_post_ok = bool(first.get("case_status") == "SOLVED" and first.get("postchecks_passed") is True and not (first.get("failed_postchecks") or []))
    cleanup_ok_all = bool(len(cleanup_list) == len(attempted_cases) and all(cu.get("removed") is True for cu in cleanup_list)) if attempted_cases else True
    if status == STATUS_VERIFIED_LIVE_DC:
        check("status_verified_requires_all_evidence", bool(
            first.get("case_status") == "SOLVED" and first.get("solved") is True and all_case_post_ok
            and _normalize_solution_type((first.get("solve") or {}).get("runtime_solution_type")) == "dcconduction"
            and r_dc_anchor is not None and r_dc_anchor > 0.0 and s.get("real_dc_conduction_solved") is True
            and s.get("verified_live") is True and s.get("is_solver_result") is True and s.get("is_certified_rdc") is True
            and (s.get("failed_postchecks") or []) == [] and s.get("postchecks_passed") is True
            and proof.get("process_ok", proof.get("process_cleanup_ok")) is True and proof.get("all_workdirs_removed") is True
            and proof.get("old_summaries_unchanged") is True and cleanup_ok_all and pre.get("all_gates_passed") is True
            and elapsed is not None and total_b is not None and elapsed <= total_b + 1e-6 and total_b <= HARD_BUDGET_CAP_S + 1e-9
            and all(anchor_checks.get(k, {}).get("passed") is True for k in ("required_dc_conduction_case_solved_and_postchecks_passed", "total_budget_respected", "preflight_gates_passed", "raw_cleanup_complete", "no_residual_aedt_processes", "old_summaries_unchanged"))
        ), {"case_status": first.get("case_status"), "postchecks_passed": first.get("postchecks_passed"), "r_dc": r_dc_anchor})
    elif status == STATUS_UNVERIFIED_LIVE:
        check("status_unverified_live_consistent", bool(
            first.get("case_status") == "SOLVED" and first.get("solved") is True and r_dc_anchor is not None and r_dc_anchor > 0.0
            and s.get("real_dc_conduction_solved") is True and s.get("verified_live") is False and s.get("is_solver_result") is True
            and s.get("is_certified_rdc") is False and (s.get("failed_postchecks") or []) and s.get("postchecks_passed") is False
        ), {"case_status": first.get("case_status"), "failed_postchecks": s.get("failed_postchecks")})
    elif status == STATUS_FAILED:
        check("status_failed_consistent", bool(
            first.get("solved") is not True and s.get("real_dc_conduction_solved") is False
            and s.get("has_live_loss_result") is (r_dc_anchor is not None and r_dc_anchor > 0.0)
            and s.get("verified_live") is False and s.get("is_certified_rdc") is False and s.get("is_solver_result") is False
        ), {"case_status": first.get("case_status"), "solved": first.get("solved"), "r_dc": r_dc_anchor})
    elif status == STATUS_BLOCKED:
        check("status_blocked_consistent", bool(
            (not attempted_cases) and first.get("attempted") is False and first.get("solved") is False
            and s.get("real_dc_conduction_solved") is False and s.get("has_live_loss_result") is False
            and s.get("verified_live") is False and s.get("is_certified_rdc") is False and s.get("is_solver_result") is False
        ), {"attempted_cases": len(attempted_cases), "case_status": first.get("case_status")})
    else:
        check("status_known_for_consistency", False, status)

    check("has_live_loss_result_rederived", bool(s.get("has_live_loss_result") == bool(r_dc_anchor is not None and r_dc_anchor > 0.0 and first.get("solved") is True)), {"stored": s.get("has_live_loss_result"), "r_dc": r_dc_anchor, "solved": first.get("solved")})
    check("real_dc_conduction_solved_rederived", bool(s.get("real_dc_conduction_solved") == (first.get("solved") is True and _normalize_solution_type((first.get("solve") or {}).get("runtime_solution_type")) == "dcconduction")), {"stored": s.get("real_dc_conduction_solved")})
    lims = s.get("limitations") if isinstance(s.get("limitations"), list) else []
    check("limitations_present", bool(len(lims) >= 5 and any("NOT_RELEASED" in str(x) for x in lims) and any("coupon" in str(x).lower() for x in lims) and any("coarse mesh" in str(x).lower() for x in lims)), len(lims))
    pnp = s.get("postchecks_not_performed") if isinstance(s.get("postchecks_not_performed"), list) else []
    check("postchecks_not_performed_present", bool(len(pnp) >= 3 and any("mesh convergence" in str(x).lower() for x in pnp)), len(pnp))
    check("source_tier_matches_solver", "DC Conduction" in str(s.get("solver")) and "PyAEDT" in str(s.get("solver")), s.get("solver"))

    # ---- no host absolute paths leaked in the summary text ----------------------
    try:
        blob = json.dumps(s, ensure_ascii=False)
    except Exception:
        blob = str(s)
    host_tokens = re.findall(r"(?<![A-Za-z0-9_])[A-Za-z]:[\\/]", blob)
    check("no_host_absolute_paths", len(host_tokens) == 0 and "D:\\\\Temp" not in blob and "D:/Temp" not in blob, {"host_drive_token_count": len(host_tokens)})
    check("temp_placeholder_present", "<TEMP>/" + WORKDIR_NAME in blob or status == STATUS_BLOCKED, WORKDIR_NAME)

    passed_n = sum(1 for item in checks.values() if item.get("passed"))
    return {
        "schema_version": VALIDATOR_SCHEMA_VERSION,
        "validator": "independent_validate_summary (in-artifact read-only re-derivation; also available via --validate-only)",
        "read_only": True,
        "artifact_consistent": not problems,
        "verdict": "ARTIFACT_CONSISTENT" if not problems else "ARTIFACT_INCONSISTENT",
        "problems": problems,
        "checks": checks,
        "checks_passed": passed_n,
        "checks_total": len(checks),
        "status": status,
        "status_consistent": not any(p.startswith("status_") or p == "failed_postchecks_consistent" for p in problems),
        "dc_anchor_summary": {
            "r_dc_ohm": r_dc_anchor,
            "r_dc_mohm": _mohm(r_dc_anchor),
            "raw_ohmic_loss_w": loss_anchor,
            "within_10pct_ladder": (anchor_checks.get("r_dc_within_10pct_of_ladder_1d") or {}).get("passed"),
            "within_15pct_naive": (anchor_checks.get("r_dc_within_15pct_of_naive_1d") or {}).get("passed"),
        },
        "physical_scope_note": (
            "ARTIFACT_CONSISTENT validates internal arithmetic, evidence, cleanup and status consistency only. "
            "It does NOT certify a full transformer, multi-level mesh convergence, or manufacturing release; "
            "VERIFIED_LIVE_DC is scoped to the simplified 2via coupon on the single coarse mesh."
        ),
    }


def validate_only(path: str | Path) -> tuple[int, dict[str, Any]]:
    path = Path(path)
    if not path.is_file():
        return 1, {
            "schema_version": VALIDATOR_SCHEMA_VERSION,
            "validator": "validate_only (read-only CLI)",
            "read_only": True,
            "artifact_consistent": False,
            "verdict": "FILE_NOT_FOUND",
            "problems": ["summary file not found"],
            "checks_passed": 0,
            "checks_total": 0,
            "summary_size_bytes": None,
            "summary_sha256": None,
        }
    raw = path.read_bytes()
    size = len(raw)
    sha = hashlib.sha256(raw).hexdigest()
    try:
        doc = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        return 1, {
            "schema_version": VALIDATOR_SCHEMA_VERSION,
            "validator": "validate_only (read-only CLI)",
            "read_only": True,
            "artifact_consistent": False,
            "verdict": "JSON_PARSE_ERROR",
            "problems": [f"{type(exc).__name__}: {exc}"],
            "checks_passed": 0,
            "checks_total": 0,
            "summary_size_bytes": size,
            "summary_sha256": sha,
        }
    result = independent_validate_summary(doc, raw_size_bytes=size)
    result["summary_size_bytes"] = size
    result["summary_sha256"] = sha
    return (0 if result["artifact_consistent"] else 1), result


# ---------------------------------------------------------------------------
# Compactness / schema / Markdown
# ---------------------------------------------------------------------------
def _json_text(payload: dict[str, Any], *, indent: int = 2) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=indent, allow_nan=False) + "\n"


def ensure_compact_summary(summary: dict[str, Any], max_bytes: int = MAX_SUMMARY_BYTES) -> dict[str, Any]:
    def _size() -> int:
        return len(_json_text(summary).encode("utf-8"))

    if _size() <= max_bytes - 2048:
        return summary
    summary.setdefault("compactness_adjustments", [])
    for case in summary.get("cases") or []:
        if not isinstance(case, dict):
            continue
        mc = case.get("mesh_and_convergence") if isinstance(case.get("mesh_and_convergence"), dict) else {}
        for key, limit in (("statistics_raw_text", 1500), ("convergence_text_tail", 1000)):
            val = mc.get(key)
            if isinstance(val, str) and len(val) > limit:
                mc[key] = val[-limit:]
                summary["compactness_adjustments"].append(f"{case.get('case_id')}.mesh_and_convergence.{key} trimmed")
        if isinstance(case.get("child_log_tail"), list) and len(case["child_log_tail"]) > 12:
            case["child_log_tail"] = case["child_log_tail"][-12:]
            summary["compactness_adjustments"].append("child_log_tail trimmed")
        if isinstance(case.get("checkpoints"), list) and len(case["checkpoints"]) > 8:
            case["checkpoints"] = case["checkpoints"][-8:]
            summary["compactness_adjustments"].append("checkpoints trimmed")
        post = case.get("postprocess") if isinstance(case.get("postprocess"), dict) else {}
        fc = post.get("fields_calculator") if isinstance(post.get("fields_calculator"), dict) else {}
        sample = fc.get("expression_names_sample")
        if isinstance(sample, list) and len(sample) > 50:
            fc["expression_names_sample"] = sample[:50]
            summary["compactness_adjustments"].append("fields_calculator.expression_names_sample trimmed")
        for att in (fc.get("ohmic_attempts") or []) + (fc.get("voltage_attempts") or []):
            if isinstance(att, dict) and isinstance(att.get("text_tail"), str) and len(att["text_tail"]) > 300:
                att["text_tail"] = att["text_tail"][-300:]
                summary["compactness_adjustments"].append("fields_calculator attempt text_tail trimmed")
        enum = post.get("report_enumeration") if isinstance(post.get("report_enumeration"), dict) else {}
        for cat, item in enum.items():
            if isinstance(item, dict) and isinstance(item.get("quantities"), list) and len(item["quantities"]) > 40:
                item["quantities"] = item["quantities"][:40]
                if isinstance(item.get("categories"), dict):
                    for qc, qv in list(item["categories"].items()):
                        if isinstance(qv, list) and len(qv) > 40:
                            item["categories"][qc] = qv[:40]
                summary["compactness_adjustments"].append(f"report_enumeration[{cat}] trimmed")
        raw_ext = case.get("raw_extraction") if isinstance(case.get("raw_extraction"), dict) else {}
        for item in raw_ext.get("sd_files") or []:
            if isinstance(item, dict) and isinstance(item.get("excerpt"), str) and len(item["excerpt"]) > 400:
                item["excerpt"] = item["excerpt"][:400]
                summary["compactness_adjustments"].append("sd_files excerpt trimmed")
        for item in raw_ext.get("fld_files") or []:
            if isinstance(item, dict) and isinstance(item.get("excerpt_tail"), str) and len(item["excerpt_tail"]) > 300:
                item["excerpt_tail"] = item["excerpt_tail"][-300:]
                summary["compactness_adjustments"].append("fld_files excerpt_tail trimmed")
        if _size() <= max_bytes - 2048:
            break
    return summary


def validate_summary_schema(summary: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    if not isinstance(summary, dict):
        return ["summary must be a JSON object"]
    required = (
        "schema_version", "run_id", "campaign_label", "status", "status_reason", "status_qualifier",
        "verified_live", "is_solver_result", "is_dc_conduction_result", "is_certified_rdc",
        "rdc_certification_scope", "real_dc_conduction_solved", "has_live_loss_result",
        "hardware_release_status", "source_tier", "solver", "elapsed_s", "budget", "preflight",
        "harness", "api_baseline", "model", "geometry", "operating_point", "setup", "references",
        "cases", "dc_anchor", "anchor_checks", "failed_postchecks", "postchecks_passed",
        "postchecks_not_performed", "raw_cleanup_totals", "cleanup_and_process_proof",
        "scope_isolation", "limitations", "independent_validation",
    )
    for key in required:
        if key not in summary:
            problems.append(f"missing required key: {key}")
    if summary.get("schema_version") != SCHEMA_VERSION:
        problems.append(f"schema_version must be {SCHEMA_VERSION!r}")
    if summary.get("campaign_label") != CAMPAIGN_LABEL:
        problems.append(f"campaign_label must be {CAMPAIGN_LABEL!r}")
    if summary.get("status") not in ALLOWED_SUMMARY_STATUSES:
        problems.append(f"status must be one of {ALLOWED_SUMMARY_STATUSES!r}")
    if summary.get("verified_live") is not (summary.get("status") == STATUS_VERIFIED_LIVE_DC):
        problems.append("verified_live must match VERIFIED_LIVE_DC status")
    if summary.get("is_solver_result") is not (summary.get("status") in (STATUS_VERIFIED_LIVE_DC, STATUS_UNVERIFIED_LIVE)):
        problems.append("is_solver_result inconsistent with status")
    if summary.get("is_certified_rdc") is not (summary.get("status") == STATUS_VERIFIED_LIVE_DC):
        problems.append("is_certified_rdc inconsistent with status")
    if summary.get("hardware_release_status") != HARDWARE_RELEASE_STATUS:
        problems.append("hardware_release_status must be NOT_RELEASED")
    validation = summary.get("independent_validation")
    if not isinstance(validation, dict) or validation.get("artifact_consistent") is not True:
        problems.append("independent_validation.artifact_consistent must be true")
    return problems


def render_markdown(summary: dict[str, Any]) -> str:
    def fmt(value: Any, digits: int = 6) -> str:
        if value is None:
            return "—"
        if isinstance(value, bool):
            return "true" if value else "false"
        if isinstance(value, float):
            return f"{value:.{digits}g}"
        return str(value)

    s = summary
    harness = s.get("harness") or {}
    pre = s.get("preflight") or {}
    anchor = s.get("dc_anchor") or {}
    comps = anchor.get("comparisons") or {}
    checks = s.get("anchor_checks") or {}
    cases = s.get("cases") or []
    case = cases[0] if cases and isinstance(cases[0], dict) else {}
    row = ((case.get("results") or [{}])[0] if case.get("results") else {})
    totals = s.get("raw_cleanup_totals") or {}
    proof = s.get("cleanup_and_process_proof") or {}
    iso = s.get("scope_isolation") or {}
    old_iso = iso.get("old_summaries_read_only") or {}
    validation = s.get("independent_validation") or {}
    refs = s.get("references") or {}
    analytical = refs.get("analytical_l0") or {}
    naive = analytical.get("naive_v014_style") or {}
    ladder = analytical.get("ladder_1d_series_parallel") or {}
    v014 = refs.get("v014_100k") or {}
    v017_ref = refs.get("v017_lowfreq") or {}
    post = case.get("postprocess") or {}
    mc = case.get("mesh_and_convergence") or {}
    setup = s.get("setup") or {}
    model = s.get("model") or {}
    gms = case.get("geometry_mesh_settings") or {}
    energy = mc.get("energy_posterior") or {}
    last_pass = energy.get("last_pass") or {}
    lines: list[str] = []
    add = lines.append

    add(f"# Maxwell 3D 2via coupon 真实 DC Conduction 电阻锚点（{CAMPAIGN_LABEL}）")
    add("")
    add(f"- 生成时间（UTC）：{s.get('generated_at_utc')}")
    add(f"- run_id：`{s.get('run_id')}`；campaign：`{s.get('campaign_label')}`")
    add(f"- **状态：`{s.get('status')}`** — {s.get('status_reason')}")
    add(f"- `verified_live = {fmt(s.get('verified_live'))}`；`is_solver_result = {fmt(s.get('is_solver_result'))}`；`real_dc_conduction_solved = {fmt(s.get('real_dc_conduction_solved'))}`；`is_certified_rdc = {fmt(s.get('is_certified_rdc'))}`（范围：`{s.get('rdc_certification_scope')}`）；**硬件：`{s.get('hardware_release_status')}`**")
    add(f"- 总耗时 {fmt(s.get('elapsed_s'))} s；预算 {fmt((s.get('budget') or {}).get('total_budget_s'))} s（上限 {HARD_BUDGET_CAP_S:g} s），`budget_respected = {fmt((s.get('budget') or {}).get('budget_respected'))}`。")
    add(f"- 预检：PyAEDT `{fmt(pre.get('pyaedt_distribution_version'))}`（1.9 可用={fmt(pre.get('pyaedt_1_9_available'))}）；AEDT 2026.1 可执行文件可用={fmt(pre.get('aedt_2026_1_available'))}；可用物理内存 {fmt(pre.get('memory_available_gb'))} GB（门槛 {fmt(pre.get('memory_gate_gb'))} GB，通过={fmt(pre.get('memory_gate_passed'))}）；运行前残留进程 `{pre.get('pids_before_run')}`；全部预检通过={fmt(pre.get('all_gates_passed'))}。")
    add("")
    add("> 口径声明：这是 **Ansys Maxwell 3D DC Conduction（真实直流传导）** 在简化 2via 双层铜 coupon 单粗网格上的真实求解；`R_dc = P_ohmic / I^2`（I = 1 A）。不是完整变压器/绕组/PCB，未做多级网格收敛，不授权制造/绝缘/热/通电；硬件 `NOT_RELEASED`。")
    add("")

    add("## 1. 结论速览")
    add("")
    add("| 项目 | 结果 |")
    add("|---|---|")
    if anchor.get("r_dc_mohm") is not None:
        add(f"| 真实 DC Conduction 电阻 | **{fmt(anchor.get('r_dc_mohm'))} mΩ**（`R_dc = P_ohmic / I²`；P_ohmic = {fmt(anchor.get('raw_ohmic_loss_w'))} W，I = {fmt(anchor.get('current_a'))} A，V = {fmt(anchor.get('terminal_voltage_v'))} V；来源 `{fmt(anchor.get('ohmic_loss_source'))}` / `{fmt(anchor.get('ohmic_loss_expression'))}`） |")
    else:
        add("| 真实 DC Conduction 电阻 | 无有限结果（详见失败/阻塞证据） |")
    if comps:
        c = comps.get("vs_naive_1d_segments") or {}
        add(f"| vs naive 1-D 分段参考 {fmt(naive.get('r_dc_naive_total_mohm'))} mΩ | ratio {fmt(c.get('ratio'))}，相对差 {fmt(c.get('relative_difference_pct'))} %（±15% 带内={fmt((checks.get('r_dc_within_15pct_of_naive_1d') or {}).get('passed'))}） |")
        c = comps.get("vs_ladder_1d_opt") or {}
        add(f"| vs 改进 1-D 梯形串并联参考 {fmt(ladder.get('r_dc_ladder_opt_mohm'))} mΩ | ratio {fmt(c.get('ratio'))}，相对差 {fmt(c.get('relative_difference_pct'))} %（±10% 带内={fmt((checks.get('r_dc_within_10pct_of_ladder_1d') or {}).get('passed'))}） |")
        c = comps.get("vs_v014_100khz_coarse") or {}
        add(f"| vs V0.1.4 100 kHz coarse {fmt(v014.get('r_ac_mohm'))} mΩ | ratio {fmt(c.get('ratio'))}，相对差 {fmt(c.get('relative_difference_pct'))} %；`R_dc <= R_ac(100k)` = **{fmt(c.get('r_dc_le_reference'))}** |")
        c = comps.get("vs_v017_100hz") or {}
        add(f"| vs V0.1.7 100 Hz 准直流锚点 {fmt(v017_ref.get('r_ac_100hz_mohm'))} mΩ | ratio {fmt(c.get('ratio'))}，相对差 {fmt(c.get('relative_difference_pct'))} %；`R_dc <= R_ac(100 Hz)` = **{fmt(c.get('r_dc_le_reference'))}** |")
        c = comps.get("vs_v017_1khz_optional") or {}
        if c:
            add(f"| vs V0.1.7 可选 1 kHz {fmt(v017_ref.get('r_ac_1khz_optional_mohm'))} mΩ | ratio {fmt(c.get('ratio'))}，相对差 {fmt(c.get('relative_difference_pct'))} % |")
    add(f"| 必需后验检查失败项 | {', '.join(s.get('failed_postchecks') or []) or '无'} |")
    add(f"| 独立只读校验 | `{validation.get('verdict')}`（{validation.get('checks_passed')}/{validation.get('checks_total')} 项通过；只校验工件内部一致性，不认证超出 coupon 范围的结论） |")
    add("")

    add("## 2. 求解器、实际 DC Conduction API/字段、模型与设置")
    add("")
    add(f"- 求解器：AEDT 请求 `{fmt(harness.get('aedt_version_requested'))}`，运行期 `{fmt(harness.get('aedt_version_id_runtime'))}`；PyAEDT `{fmt(harness.get('pyaedt_version'))}`；非图形 `{fmt(harness.get('non_graphical'))}`；请求 `DC Conduction`，运行期 `solution_type = {fmt((case.get('solve') or {}).get('runtime_solution_type'))}`，`design_type = {fmt((case.get('solve') or {}).get('runtime_design_type'))}`。")
    add(f"- 实际 API/字段（本机 PyAEDT 1.9.0 源码 + AEDT 2026 R1 自带 DC Conduction 示例 + Maxwell Help 只读核对）：构造 `Maxwell3d(solution_type='DC Conduction')` → `SolutionsMaxwell3D.DCConduction == 'DC Conduction'`；setup `create_setup(setup_type='DC Conduction')`，模板字段 `MaximumPasses/MinimumPasses/MinimumConvergedPasses/PercentError/PercentRefinement/...`（无 `Frequency`/sweep）；激励 `assign_current(Faces, Current='1A', 'Point out of terminal'=False)` + `assign_sink(Faces)`；无 `Region`（DC Conduction 示例明确一般不需要 Region，外表面默认自然/Neumann 边界）；未调用 `eddy_effects_on`。")
    add(f"- 几何签名 `{fmt((s.get('geometry') or {}).get('geometry_signature_sha256'))}`；canonical/V0.1.4 几何签名 `{fmt((s.get('geometry') or {}).get('canonical_geometry_signature_sha256'))}`；与 V0.1.4 几何匹配 = {fmt((s.get('geometry') or {}).get('matches_reference_v014'))}。")
    add(f"- 几何：双层铜 {fmt(model.get('config', {}).get('top_copper_length_m'))} × {fmt(model.get('config', {}).get('top_copper_width_m'))} × {fmt(model.get('config', {}).get('top_copper_thickness_m'))} m（m 单位 SI；即 12×3×0.035 mm 双层）；2 via：成品孔 {fmt(model.get('config', {}).get('via_finished_diameter_m'))} m、镀层 {fmt(model.get('config', {}).get('via_plating_thickness_m'))} m、桶长 {fmt(model.get('config', {}).get('via_barrel_length_m'))} m；统一铜体 `{fmt(model.get('united_copper_object'))}`。")
    add(f"- 材料：`{fmt((model.get('material') or {}).get('name'))}`，σ 设置 {fmt((model.get('material') or {}).get('conductivity_s_per_m_set'))} S/m，回读 {fmt((model.get('material') or {}).get('conductivity_s_per_m_readback'))} S/m；模型单位回读 `{fmt((model.get('material') or {}).get('model_units_readback'))}`。")
    add(f"- 网格：`Length_Copper` max edge {fmt(gms.get('mesh_max_length_mm'))} mm、max elements {fmt(gms.get('mesh_max_elements'))}；`MaximumPasses={fmt(setup.get('setup_props_requested', {}).get('MaximumPasses'))}`、`MinimumPasses={fmt(setup.get('setup_props_requested', {}).get('MinimumPasses'))}`、`MinimumConvergedPasses={fmt(setup.get('setup_props_requested', {}).get('MinimumConvergedPasses'))}`、`PercentError={fmt(setup.get('setup_props_requested', {}).get('PercentError'))}`、`PercentRefinement={fmt(setup.get('setup_props_requested', {}).get('PercentRefinement'))}`、`cores={fmt(setup.get('cores'))}`；setup 回读 `{setup.get('setup_props_readback')}`。")
    add(f"- 边界/激励：顶条 x-min 面 `I_in`（Current 1 A，`Point out of terminal` = `{fmt(((model.get('boundary_props') or {}).get('I_in') or {}).get('Point out of terminal'))}`）；底条 x-min 面 `Sink_out`（Sink，0 V 参考）；面 ID `{fmt(model.get('terminal_face_ids'))}`；边界属性 `{model.get('boundary_props')}`；无 Region、无 eddy effects。")
    add("")

    add("## 3. 实际求解证据（单次尝试）")
    add("")
    add("| case | 状态 | analyze / is_solved | analyze 调用 | 运行期解类型 | 总单元 | 铜 tets | passes | Energy Error (%) | Delta Energy (%) | 求解耗时 (s) |")
    add("|---|---|---|---|---|---|---|---|---|---|---|")
    if case:
        sv = case.get("solve") or {}
        stats = mc.get("statistics") or {}
        objs = stats.get("objects") or {}
        top = objs.get("top_copper") or {}
        add(
            f"| `{case.get('case_id')}` | `{case.get('case_status')}` | {fmt(sv.get('analyze_returned'))} / {fmt(sv.get('is_solved'))} | "
            f"{fmt(sv.get('analyze_calls'))} | `{fmt(sv.get('runtime_solution_type'))}` | {fmt(stats.get('total_mesh_elements'))} | "
            f"{fmt(top.get('num_tets'))} | {len(mc.get('adaptive_passes') or [])} | {fmt(last_pass.get('energy_error_pct'))} | "
            f"{fmt(last_pass.get('delta_energy_pct'))} | {fmt(sv.get('solve_s'))} |"
        )
    add("")
    if case:
        sv = case.get("solve") or {}
        h = case.get("harness") or {}
        cu = case.get("raw_cleanup") or {}
        add(f"- case 结果：`analyze_calls={sv.get('analyze_calls')}`，`analyze_returned={fmt(sv.get('analyze_returned'))}`，`is_solved={fmt(sv.get('is_solved'))}`，`solve_completed={fmt(sv.get('solve_completed'))}`，`runner_status={fmt(sv.get('runner_status'))}`；`postchecks_passed={fmt(case.get('postchecks_passed'))}`；失败后验 `{case.get('failed_postchecks')}`；`failure_reason={fmt(case.get('failure_reason'))}`。")
        add(f"- AEDT 消息尾部：{sv.get('aedt_messages_tail')}")
        add(f"- 收敛：`completed_passes={fmt((mc.get('convergence') or {}).get('completed_passes'))}` / `max_passes={fmt((mc.get('convergence') or {}).get('max_passes'))}`；adaptive passes `{mc.get('adaptive_passes')}`；profile 收敛脚注 `{fmt(mc.get('profile_converged_footnote'))}`；能量后验通过 `{fmt(energy.get('passed'))}`（Energy Error {fmt(energy.get('energy_error_pct'))} %，Delta Energy {fmt(energy.get('delta_energy_pct'))} %，目标 ≤ {fmt(energy.get('target_percent'))} %，最终 total energy {fmt(energy.get('total_energy_j'))} J）。")
        add(f"- 后处理来源：`{fmt(post.get('selected_source'))}` / `{fmt(post.get('selected_expression'))}`；候选 `{[(c.get('source'), c.get('expression'), c.get('value_w')) for c in (post.get('ohmic_candidates') or []) if c.get('ok')]}`；交叉校验 `{post.get('ohmic_crosscheck')}`。")
        add(f"- 端电压：V = {fmt(row.get('terminal_voltage_v'))} V（来源 `{fmt(row.get('terminal_voltage_source'))}`，P/I 导出值 {fmt(row.get('terminal_voltage_derived_v'))} V）；电流 I = {fmt(row.get('current_a'))} A（施加值）；功率 P_ohmic = {fmt(row.get('raw_ohmic_loss_w'))} W；`R_dc = {fmt(row.get('r_dc_ohm'))} Ω = {fmt(row.get('r_dc_mohm'))} mΩ`。")
        add(f"- 进程/时间：pids_before `{h.get('pids_before')}`；pids_after `{h.get('pids_after')}`；killed `{h.get('killed_pids')}`；leftover `{h.get('leftover_pids')}`；`process_cleanup_ok={fmt(h.get('process_cleanup_ok'))}`；`desktop_released={fmt(h.get('desktop_released'))}`；子进程退出码 `{fmt(h.get('child_exit_code'))}`；timed_out `{fmt(h.get('timed_out'))}`；timebox `{fmt(h.get('timebox_s'))}` s；最后 checkpoint `{fmt(h.get('last_checkpoint_stage'))}`；内存 before/after `{fmt((h.get('memory_before') or {}).get('available_physical_gb'))}`/`{fmt((h.get('memory_after') or {}).get('available_physical_gb'))}` GB。")
        add(f"- 原始清理：`{cu.get('status')}`，{cu.get('deleted_file_count')} 文件 / {cu.get('total_bytes_deleted')} B（`removed={fmt(cu.get('removed'))}`）。")
    add("- 未执行/未覆盖（`postchecks_not_performed`）：" + "; ".join(s.get("postchecks_not_performed") or []))
    add("")

    add("## 4. 与解析/一维参考及 V0.1.4/V0.1.7 对比")
    add("")
    add("| 参考 | 值 (mΩ) | 口径/来源 |")
    add("|---|---|---|")
    add(f"| V0.1.8 真实 DC Conduction `R_dc = P/I²` | **{fmt(anchor.get('r_dc_mohm'))}** | 本次真实 DC Conduction 求解，单粗网格 0.20 mm / 150k / cores=2 |")
    add(f"| V0.1.7 100 Hz EddyCurrent 准直流锚点 | {fmt(v017_ref.get('r_ac_100hz_mohm'))} | 只读旧 summary `UNVERIFIED_LIVE`，同几何/粗网格，EddyCurrent 非 DC |")
    add(f"| V0.1.7 可选 1 kHz | {fmt(v017_ref.get('r_ac_1khz_optional_mohm'))} | 只读旧 summary |")
    add(f"| V0.1.4 100 kHz coarse | {fmt(v014.get('r_ac_mohm'))} | 只读旧 summary `UNVERIFIED_LIVE`，同几何/0.20 mm 网格 |")
    add(f"| naive 1-D 分段参考 | {fmt(naive.get('r_dc_naive_total_mohm'))} | L0 尺度参考，非 DC 求解/非验收锚点 |")
    add(f"| 改进 1-D 梯形串并联参考 | {fmt(ladder.get('r_dc_ladder_opt_mohm'))} | L0 合理性参考（±10% 作为合理性带），非验收锚点 |")
    add("")
    if comps:
        add("| 对比 | ratio (R_dc/ref) | 相对差 (%) | R_dc ≤ ref |")
        add("|---|---|---|---|")
        for key in _COMPARISON_KEYS_ORDER:
            c = comps.get(key)
            if not isinstance(c, dict):
                continue
            add(f"| `{key}` | {fmt(c.get('ratio'))} | {fmt(c.get('relative_difference_pct'))} | {fmt(c.get('r_dc_le_reference'))} |")
        add("")
    add("说明：DC 是无频散稳态传导；100 Hz/100 kHz/400 kHz 的 EddyCurrent 结果包含（微小到显著的）涡流/邻近效应与不同网格/边界（Region）设置，因此 `R_dc` 略低于 V0.1.7 100 Hz / V0.1.4 100 kHz 是物理上预期的方向；1-D 参考只作量级/合理性检查。")
    add("")

    add("## 5. 后验与锚点检查")
    add("")
    add("| 检查 | 必需 | 通过 | 详情 |")
    add("|---|---|---|---|")
    for name, item in checks.items():
        if not isinstance(item, dict):
            continue
        detail = item.get("detail")
        if not isinstance(detail, str):
            detail = json.dumps(detail, ensure_ascii=False)
        add(f"| `{name}` | {fmt(item.get('required'))} | {fmt(item.get('passed'))} | {detail.replace('|', '/')[:300]} |")
    add("")
    if case.get("postchecks"):
        add("Case 级 postchecks：")
        add("")
        add("| postcheck | 必需 | 通过 |")
        add("|---|---|---|")
        for name, item in (case.get("postchecks") or {}).items():
            if isinstance(item, dict):
                add(f"| `{name}` | {fmt(item.get('required'))} | {fmt(item.get('passed'))} |")
        add("")

    add("## 6. 临时文件清理、无残留进程与旧 summary 只读证明")
    add("")
    add(f"- 临时目录：`<TEMP>/{WORKDIR_NAME}`（唯一允许的临时工程/结果目录）；尝试 case {totals.get('attempted_case_count')} 个，清理完成 `all_removed={fmt(totals.get('all_removed'))}`；删除文件 **{totals.get('deleted_file_count')}** 个，共 **{totals.get('total_bytes_deleted')} B**。逐文件相对路径/大小/SHA-256 见 JSON `cases[].raw_cleanup.deleted_files`。")
    add(f"- 进程检查名单：`{proof.get('process_names_checked')}`；运行前 `{proof.get('pids_before_run')}`；运行后 `{proof.get('pids_after_run')}`；遗留新进程 `{proof.get('leftover_pids_after_run')}`；`no_residual_aedt_processes={fmt(proof.get('no_residual_aedt_processes'))}`；`process_cleanup_ok={fmt(proof.get('process_cleanup_ok'))}`；`all_workdirs_removed={fmt(proof.get('all_workdirs_removed'))}`。")
    add(f"- 旧 summary 只读：`unchanged={fmt(old_iso.get('unchanged'))}`；未并入旧 campaign（`merged_into_old_campaign_status={fmt(iso.get('merged_into_old_campaign_status'))}`）；旧状态 V0.1.4 `{fmt(iso.get('old_v014_status'))}` / V0.1.7 `{fmt(iso.get('old_v017_status'))}`；主 DB/v003 未触碰（`main_db_touched={fmt(iso.get('main_db_touched'))}`）。")
    for item in old_iso.get("after") or []:
        add(f"  - `{item.get('relpath')}`：{item.get('size_bytes')} B，SHA-256 `{item.get('sha256')}`")
    add("")

    add("## 7. 限制与状态边界")
    add("")
    for item in s.get("limitations") or []:
        add(f"- {item}")
    add("")
    return "\n".join(lines) + "\n"


def write_summary_artifacts(summary: dict[str, Any], outdir: str | Path) -> tuple[Path, Path]:
    outdir_path = ensure_safe_outdir(outdir)
    outdir_path.mkdir(parents=True, exist_ok=True)
    ensure_compact_summary(summary)
    base = {k: v for k, v in summary.items() if k != "independent_validation"}
    validation = independent_validate_summary(base, raw_size_bytes=None)
    summary["independent_validation"] = validation
    problems = validate_summary_schema(summary)
    if problems:
        raise ValueError("summary schema validation failed: " + "; ".join(problems))
    text = _json_text(summary)
    size_bytes = len(text.encode("utf-8"))
    if size_bytes >= MAX_SUMMARY_BYTES:
        raise ValueError(f"summary JSON would be {size_bytes} bytes, above {MAX_SUMMARY_BYTES} bytes")
    validation2 = independent_validate_summary(base, raw_size_bytes=size_bytes, max_bytes=MAX_SUMMARY_BYTES)
    validation2["summary_size_bytes_at_validation"] = size_bytes
    summary["independent_validation"] = validation2
    problems2 = validate_summary_schema(summary)
    if problems2:
        raise ValueError("summary schema validation failed: " + "; ".join(problems2))
    text = _json_text(summary)
    md_text = render_markdown(summary)
    json_path = outdir_path / SUMMARY_JSON_NAME
    md_path = outdir_path / SUMMARY_MD_NAME
    tmp_json = json_path.with_name(json_path.name + ".tmp")
    tmp_json.write_text(text, encoding="utf-8")
    os.replace(tmp_json, json_path)
    tmp_md = md_path.with_name(md_path.name + ".tmp")
    tmp_md.write_text(md_text, encoding="utf-8")
    os.replace(tmp_md, md_path)
    return json_path, md_path


# ---------------------------------------------------------------------------
# Parent orchestration
# ---------------------------------------------------------------------------
def build_child_command(workdir: Path, run_id: str, timebox_s: float, temp_root: str | Path = DEFAULT_TEMP_ROOT) -> list[str]:
    return [
        sys.executable,
        "-u",
        str(Path(__file__).resolve()),
        "--execute",
        "--_dc-child",
        "--workdir",
        str(workdir),
        "--run-id",
        run_id,
        "--timebox-s",
        f"{float(timebox_s):g}",
        "--temp-root",
        str(temp_root),
    ]


def _child_argv_summary(workdir_name: str, run_id: str, timebox_s: float) -> list[str]:
    return [
        "python",
        "-u",
        "scripts/run_maxwell_via_dc_v018.py",
        "--execute",
        "--_dc-child",
        "--workdir",
        f"<TEMP>/{workdir_name}",
        "--run-id",
        run_id,
        "--timebox-s",
        f"{float(timebox_s):g}",
    ]


def run_dc_child(args: argparse.Namespace) -> int:
    workdir = Path(args.workdir).resolve()
    allowed = Path(args.temp_root).resolve()
    if not is_safe_workdir(workdir, allowed_root=allowed, prefix=WORKDIR_PREFIX):
        raise ValueError(f"unsafe child workdir: {workdir}")
    workdir.mkdir(parents=True, exist_ok=True)
    spec_path = workdir / "dc_spec.json"
    if spec_path.is_file():
        spec = json.loads(spec_path.read_text(encoding="utf-8"))
        if not isinstance(spec, dict):
            raise ValueError("dc_spec.json root must be an object")
    else:
        spec = build_case_spec(args)
    config = build_config_from_spec(spec)
    tracker = via_live.CheckpointTracker(workdir / "checkpoint.json", args.run_id)
    tracker.advance(
        "child:runner_invoked",
        details={"case_id": CASE_ID, "solution_type": "DC Conduction", "current_a": config.current_a, "timebox_s": float(args.timebox_s)},
    )

    def _progress(stage: str, info: dict[str, Any]) -> None:
        tracker.advance(f"runner:{stage}", details=info if isinstance(info, dict) else {"info": info})

    status_path = workdir / "live_child_status.json"
    try:
        result = run_dc_live(config, workdir, progress=_progress)
        tracker.advance(
            "child:runner_returned",
            status=str(result.get("status")),
            details={
                "runner_status": result.get("status"),
                "is_solved": result.get("is_solved"),
                "runtime_solution_type": result.get("runtime_solution_type"),
                "error_stage": result.get("error_stage"),
                "error": result.get("error"),
            },
        )
        write_json_atomic(
            status_path,
            {
                "ok": True,
                "case_id": CASE_ID,
                "runner_status": result.get("status"),
                "error": result.get("error"),
                "error_stage": result.get("error_stage"),
                "finished_at_utc": utc_now(),
            },
        )
        return 0
    except BaseException as exc:  # noqa: BLE001 - record and report to parent
        tb = traceback.format_exc()[-4000:]
        tracker.advance("child:exception", status="FAILED", details={"error": repr(exc)})
        try:
            write_json_atomic(
                status_path,
                {"ok": False, "case_id": CASE_ID, "error": f"{type(exc).__name__}: {exc}", "traceback_tail": tb, "finished_at_utc": utc_now()},
            )
        except Exception:
            pass
        print(f"DC CASE CHILD EXCEPTION: {exc!r}", flush=True)
        return 1


def run_live_parent(
    args: argparse.Namespace,
    run_id: str,
    *,
    allowed_root: str | Path | None = None,
    outdir: str | Path | None = None,
    snapshot_fn=None,
    run_managed_child_fn=None,
    memory_snapshot_fn=None,
    env_check_fn=None,
    ref_bundle: dict[str, Any] | None = None,
) -> dict[str, Any]:
    allowed = Path(allowed_root if allowed_root is not None else args.temp_root).resolve()
    outdir_path = ensure_safe_outdir(outdir if outdir is not None else args.outdir)
    snapshot_fn = snapshot_fn or PROCESS_SNAPSHOT
    run_managed_child_fn = run_managed_child_fn or RUN_MANAGED_CHILD
    memory_snapshot_fn = memory_snapshot_fn or MEMORY_SNAPSHOT
    env_check_fn = env_check_fn or (lambda: environment_preflight(str(args.aedt_version)))
    refs = ref_bundle if ref_bundle is not None else load_reference_bundle(ROOT)
    spec = build_case_spec(args)
    total_budget = float(args.total_budget_s)
    case_timebox = float(args.case_timebox_s)
    t0 = time.monotonic()
    started_at = utc_now()
    pids_before = snapshot_fn()
    memory_before = memory_snapshot_fn()
    old_before = old_summary_snapshot(ROOT)
    env_info = env_check_fn()
    if not isinstance(env_info, dict):
        env_info = {}
    env_info = _compact_env(env_info)
    cases: list[dict[str, Any]] = []
    workdir: Path | None = None

    def _elapsed() -> float:
        return time.monotonic() - t0

    print(
        f"[via3d-dc-v018] run_id={run_id} total_budget={total_budget:g}s case_timebox={case_timebox:g}s "
        f"memory_gate={float(args.memory_gate_gb):g}GB cores={int(args.cores)} current={float(args.current_a):g}A",
        flush=True,
    )
    print(f"[via3d-dc-v018] pids_before={pids_before} memory_before={memory_before} env_checks_ok={env_info.get('checks_ok')}", flush=True)

    # ---- pre-flight gates (no AEDT launch if any fails) ----------------------
    pids_nonempty = any((pids_before or {}).values())
    avail_before = _safe_float(memory_before.get("available_physical_gb")) if isinstance(memory_before, dict) else None
    gate_gb = float(args.memory_gate_gb)
    memory_ok = bool(avail_before is not None and avail_before >= gate_gb - 1e-9)
    pyaedt_ok = bool(env_info.get("pyaedt_1_9_available"))
    aedt_ok = bool(env_info.get("aedt_2026_1_available"))
    preflight_problems: list[str] = []
    if not pyaedt_ok:
        preflight_problems.append(f"PyAEDT 1.9.x distribution not available (found {env_info.get('pyaedt_distribution_version')!r})")
    if not aedt_ok:
        preflight_problems.append(f"ansysedt.exe {args.aedt_version} not found")
    if not memory_ok:
        preflight_problems.append(f"available physical memory {avail_before} GB < gate {gate_gb:g} GB")
    if pids_nonempty:
        preflight_problems.append(f"pre-existing AEDT-related processes found: {pids_before}")

    if preflight_problems:
        reason = "Pre-flight BLOCKED before launching AEDT: " + "; ".join(preflight_problems)
        print(f"[via3d-dc-v018] {reason}", flush=True)
        cases.append(not_run_case_record(spec, "BLOCKED_PREFLIGHT", reason, utc_now()))
    else:
        try:
            workdir = resolve_workdir(None, allowed_root=allowed)
        except ValueError as exc:
            reason = f"Pre-flight BLOCKED: {exc}"
            cases.append(not_run_case_record(spec, "BLOCKED_PREFLIGHT", reason, utc_now()))
            workdir = None
        if workdir is not None:
            remaining = total_budget - _elapsed()
            effective_timebox = effective_case_timebox(case_timebox, remaining)
            if effective_timebox <= 0.0:
                reason = f"Pre-flight BLOCKED: remaining budget {remaining:.2f} s leaves effective timebox {effective_timebox:.2f} s <= 0"
                cases.append(not_run_case_record(spec, "BLOCKED_PREFLIGHT", reason, utc_now()))
            else:
                limited_by_budget = bool(effective_timebox < case_timebox - 1e-9)
                case_start = utc_now()
                # Re-check gates immediately before creating the workdir / spawning.
                case_pids_before = snapshot_fn()
                mem_before_case = memory_snapshot_fn()
                avail_case = _safe_float(mem_before_case.get("available_physical_gb")) if isinstance(mem_before_case, dict) else None
                if any((case_pids_before or {}).values()) or avail_case is None or avail_case < gate_gb - 1e-9:
                    reason = (
                        f"Pre-flight BLOCKED immediately before spawn: pids={case_pids_before}, "
                        f"available_physical_gb={avail_case} (gate {gate_gb:g} GB)"
                    )
                    cases.append(not_run_case_record(spec, "BLOCKED_PREFLIGHT", reason, utc_now()))
                else:
                    workdir.mkdir(parents=True, exist_ok=True)
                    write_json_atomic(workdir / "dc_spec.json", spec)
                    tracker = via_live.CheckpointTracker(workdir / "checkpoint.json", run_id)
                    tracker.advance(
                        "parent:spawn_prepared",
                        details={"case_id": CASE_ID, "effective_timebox_s": effective_timebox, "limited_by_budget": limited_by_budget},
                    )
                    cmd = build_child_command(workdir, run_id, effective_timebox, args.temp_root)
                    print(
                        f"[via3d-dc-v018] case {CASE_ID} workdir={workdir} effective_timebox={effective_timebox:g}s remaining={remaining:g}s",
                        flush=True,
                    )
                    managed = run_managed_child_fn(cmd, workdir, effective_timebox, pids_before=case_pids_before, snapshot_fn=snapshot_fn)
                    runner_result = read_json_if_exists(workdir / "dc_runner_result.json")
                    child_status = read_json_if_exists(workdir / "live_child_status.json")
                    checkpoints, last_stage, _ = via_live.read_checkpoint_history(workdir / "checkpoint.json")
                    if not checkpoints:
                        checkpoints = [{"stage": "parent:spawn_prepared", "status": "RUNNING", "at_utc": case_start, "elapsed_s": 0.0}]
                    case_finished = utc_now()
                    mem_after_case = memory_snapshot_fn()
                    record = build_case_record(
                        spec=spec,
                        workdir=workdir,
                        config=build_config_from_spec(spec),
                        references=refs,
                        runner_result=runner_result if isinstance(runner_result, dict) else None,
                        child_status=child_status if isinstance(child_status, dict) else None,
                        child_exit_code=managed.get("child_exit_code"),
                        timed_out=bool(managed.get("timed_out")),
                        timebox_s=case_timebox,
                        effective_timebox_s=effective_timebox,
                        timebox_limited_by_budget=limited_by_budget,
                        checkpoints=checkpoints,
                        timeout_last_stage=(last_stage if managed.get("timed_out") else None),
                        child_log_tail=managed.get("child_log_tail") or [],
                        process_info=managed.get("process_info") or {},
                        started_at_utc=case_start,
                        finished_at_utc=case_finished,
                        elapsed_s=float(managed.get("elapsed_s") or 0.0),
                        memory_before=mem_before_case,
                        memory_after=mem_after_case,
                    )
                    record["child_argv_summary"] = _child_argv_summary(workdir.name, run_id, effective_timebox)
                    cleanup = cleanup_workdir_with_manifest(workdir, allowed_root=allowed, prefix=WORKDIR_PREFIX)
                    sanitized = sanitize_cleanup_manifest(cleanup, workdir)
                    sanitized["workdir_name"] = workdir.name
                    record["raw_cleanup"] = sanitized
                    record["harness"]["temp_dir_removed_after_cleanup"] = bool(sanitized.get("removed") and not workdir.exists())
                    cases.append(record)
                    row0 = (record.get("results") or [{}])[0] if record.get("results") else {}
                    print(
                        f"[via3d-dc-v018] case {CASE_ID} finished status={record['case_status']} solved={record['solved']} "
                        f"r_dc={row0.get('r_dc_mohm')} mOhm postchecks_passed={record['postchecks_passed']} "
                        f"elapsed={record['elapsed_s']}s cleanup_removed={sanitized.get('removed')} "
                        f"bytes={sanitized.get('total_bytes_deleted')} files={sanitized.get('deleted_file_count')}",
                        flush=True,
                    )

    pids_after = snapshot_fn()
    memory_after = memory_snapshot_fn()
    old_after = old_summary_snapshot(ROOT)
    finished_at = utc_now()
    elapsed = _elapsed()
    summary = build_summary(
        args=args,
        run_id=run_id,
        cases=cases,
        references=refs,
        old_before=old_before,
        old_after=old_after,
        pids_before=pids_before,
        pids_after=pids_after,
        memory_before=memory_before,
        memory_after=memory_after,
        started_at_utc=started_at,
        finished_at_utc=finished_at,
        elapsed_s=elapsed,
        env_info=env_info,
    )
    json_path, md_path = write_summary_artifacts(summary, outdir_path)
    print(
        f"[via3d-dc-v018] FINAL status={summary['status']} json={json_path} ({json_path.stat().st_size} bytes) md={md_path}",
        flush=True,
    )
    print(
        f"[via3d-dc-v018] cleanup files={summary['raw_cleanup_totals']['deleted_file_count']} "
        f"bytes={summary['raw_cleanup_totals']['total_bytes_deleted']} "
        f"leftover_pids={summary['cleanup_and_process_proof']['leftover_pids_after_run']} "
        f"budget_respected={summary['budget']['budget_respected']}",
        flush=True,
    )
    return summary


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python scripts/run_maxwell_via_dc_v018.py",
        description=(
            "Maxwell 3D DC Conduction 2via coupon REAL DC resistance anchor V0.1.8 "
            "(dry-run by default; --execute opt-in, single attempt, total AEDT budget <= 700 s)."
        ),
    )
    parser.add_argument("--execute", action="store_true", help="Opt in to the single budgeted non-graphical DC Conduction attempt (default: dry-run)")
    parser.add_argument("--validate-only", default=None, metavar="SUMMARY_JSON", help="Read-only independent consistency validation of an existing summary JSON; writes nothing")
    parser.add_argument("--total-budget-s", type=float, default=DEFAULT_TOTAL_BUDGET_S, help="Total wall-clock budget in seconds (default 700, hard cap 700)")
    parser.add_argument("--case-timebox-s", type=float, default=DEFAULT_CASE_TIMEBOX_S, help="Per-case wall-clock timebox in seconds (default 600)")
    parser.add_argument("--memory-gate-gb", type=float, default=DEFAULT_MEMORY_GATE_GB, help="Available physical memory gate in GB before launch (default 5.0)")
    parser.add_argument("--temp-root", default=str(DEFAULT_TEMP_ROOT), help="Allowed temp root (default D:\\Temp\\19863\\opencode)")
    parser.add_argument("--outdir", default=str(DEFAULT_ARTIFACT_DIR), help="Compact artifact directory (default artifacts/maxwell_via3d_dc_v018)")
    parser.add_argument("--run-id", default=None, help="Optional run id used in checkpoint/workdir names")
    parser.add_argument("--aedt-version", default=DEFAULT_AEDT_VERSION, help="AEDT version (default 2026.1)")
    parser.add_argument("--max-passes", type=int, default=DEFAULT_MAX_PASSES, help="DC Conduction MaximumPasses (default 12)")
    parser.add_argument("--min-passes", type=int, default=DEFAULT_MIN_PASSES, help="DC Conduction MinimumPasses (default 1)")
    parser.add_argument("--min-converged-passes", type=int, default=DEFAULT_MIN_CONVERGED_PASSES, help="DC Conduction MinimumConvergedPasses (default 1)")
    parser.add_argument("--percent-error", type=float, default=DEFAULT_PERCENT_ERROR, help="DC Conduction PercentError (default 1.0)")
    parser.add_argument("--percent-refinement", type=float, default=DEFAULT_PERCENT_REFINEMENT, help="DC Conduction PercentRefinement (default 30)")
    parser.add_argument("--mesh-max-length-mm", type=float, default=DEFAULT_MESH_MAX_LENGTH_MM, help="Length mesh max edge inside copper in mm (default 0.2)")
    parser.add_argument("--mesh-max-elements", type=int, default=DEFAULT_MESH_MAX_ELEMENTS, help="Length mesh max elements (default 150000)")
    parser.add_argument("--cores", type=int, default=DEFAULT_CORES, help="Solver cores (default 2)")
    parser.add_argument("--current-a", type=float, default=DEFAULT_CURRENT_A, help="Applied DC current in A (default 1.0)")
    # hidden child switches
    parser.add_argument("--_dc-child", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--workdir", default=None, help=argparse.SUPPRESS)
    parser.add_argument("--timebox-s", type=float, default=DEFAULT_CASE_TIMEBOX_S, help=argparse.SUPPRESS)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if bool(getattr(args, "validate_only", None)):
        code, result = validate_only(args.validate_only)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return int(code)
    validate_campaign_args(parser, args)
    run_id = args.run_id or default_run_id()
    if bool(getattr(args, "_dc_child", False)):
        if not args.workdir:
            parser.error("--workdir is required for --_dc-child")
        return int(run_dc_child(args))
    if bool(args.execute):
        summary = run_live_parent(args, run_id)
        if summary["status"] in (STATUS_VERIFIED_LIVE_DC, STATUS_UNVERIFIED_LIVE):
            return 0
        if summary["status"] == STATUS_BLOCKED:
            return 3
        return 1
    payload = build_dry_run_payload(args, run_id)
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


# Module-level hooks (patchable in offline tests; never patched in live runs)
PROCESS_SNAPSHOT = process_snapshot
MEMORY_SNAPSHOT = memory_snapshot
RUN_MANAGED_CHILD = run_managed_child


if __name__ == "__main__":
    sys.exit(main())
