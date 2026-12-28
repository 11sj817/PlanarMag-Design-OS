#!/usr/bin/env python
"""Maxwell 3D EddyCurrent 2via coupon validation campaign runner (V0.1.5, opt-in).

Default behaviour (without ``--execute``)
----------------------------------------
Validate the SI :class:`Via3DConfig`, build the planned campaign (mesh/frequency
matrix, criteria, read-only V0.1.4 reference digest) and print a dry-run JSON
document to stdout.  It never imports ``ansys.aedt.core``, never creates a working
directory or artifact and never launches AEDT.

``--execute``
-------------
Runs a small timeboxed, non-graphical Maxwell 3D EddyCurrent validation campaign on
the same simplified 2via double-layer copper coupon used by V0.1.4:

* ``400k_coarse``       - required first solve, 400 kHz, coarse mesh (0.20 mm max edge)
* ``100k_fine``         - required, 100 kHz, finer mesh (0.15 mm default)
* ``400k_fine``         - required, 400 kHz, same finer mesh
* ``100k_coarse_repro`` - optional exact V0.1.4 mesh reproduction (0.20 mm) if the
  total wall-clock budget still has room after the three required cases.

The V0.1.4 100 kHz coarse result is reused **read-only** from
``artifacts/maxwell_via3d/via3d_live_summary.json``; that directory is never
modified.  Each case runs in its own managed child process under
``D:\\Temp\\19863\\opencode\\maxwell_via_validation_tmp_<run_id>_<case_id>`` with
its own wall-clock timebox and an overall campaign budget (default 1200 s).
Per-case raw AEDT files are hashed (relative path, size, SHA-256) and deleted
immediately after the case; only compact JSON/MD summaries are written to
``artifacts/maxwell_via3d_validation/``.

Status vocabulary (strict):
* ``VERIFIED_LIVE_BENCHMARK`` - only when every required case is a real completed
  solve, all required post-checks pass (including adaptive-pass energy posterior),
  two mesh levels exist at both 100 kHz and 400 kHz with real mesh refinement and
  |R_ac_fine - R_ac_coarse| / R_ac_coarse <= 5 %, frequency trend is positive
  (R_ac(400 kHz) > R_ac(100 kHz) on both meshes), an executed optional reproduction
  matches V0.1.4, and process/temp cleanup is confirmed.
* ``UNVERIFIED_LIVE`` - at least one real solve exists but the campaign is
  incomplete or at least one required criterion failed.
* ``FAILED`` - no real solve completed, or explicit solver error messages were
  recorded, or a harness failure occurred.

Optional memory guard (backward compatible; defaults preserve V0.1.5 behaviour):

* ``--stop-after-first-memory-failure`` stops the campaign after the first case
  whose real AEDT messages contain ``Process '3dedy' terminated abnormally`` or
  ``Memory allocation error``; remaining planned cases are recorded as
  ``NOT_RUN`` with the stop reason instead of spending more AEDT budget.
* ``--memory-gate-gb`` gates cases after the first required case using physical
  available-memory snapshots.  The first required case is always attempted;
  later required cases need either the first required case SOLVED or enough
  available memory; optional cases need enough available memory.  Default 0
  disables the gate.
* ``--campaign-label`` only changes the presentation label (default ``V0.1.5``).
* ``--resume-from PATH`` reuses SOLVED cases from an earlier schema-valid
  summary (read-only, retaining their evidence/cleanup manifests) and attempts
  only the missing/failed/skipped cases under the new budget.  The new merged
  summary must be written to a different ``--outdir`` so the source campaign is
  never overwritten in place.

Hardware remains ``NOT_RELEASED``.  Exit codes: 0 dry-run or summary written with
VERIFIED/UNVERIFIED status; 1 live campaign FAILED (summary still written);
2 bad arguments / harness setup error.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import math
import os
import platform
import re
import subprocess
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.solvers.maxwell.via3d_runner import (  # noqa: E402
    HARDWARE_RELEASE_STATUS,
    MODEL_SCOPE,
    RESULT_FILENAME as RUNNER_RESULT_FILENAME,
    STATUS_FAILED,
    STATUS_UNVERIFIED_LIVE,
    Via3DConfig,
    run_via3d_simulation,
)


def _load_via_live_module() -> Any:
    path = ROOT / "scripts" / "run_maxwell_via_live.py"
    spec = importlib.util.spec_from_file_location("pmdos_run_maxwell_via_live", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


via_live = _load_via_live_module()

SCHEMA_VERSION = "maxwell_via3d_validation_v1"
DRY_RUN_SCHEMA_VERSION = "maxwell_via3d_validation_dry_run_v1"
CHECKPOINT_SCHEMA_VERSION = "maxwell_via3d_validation_checkpoint_v1"

DEFAULT_TEMP_ROOT = Path(r"D:\Temp\19863\opencode")
WORKDIR_PREFIX = "maxwell_via_validation_tmp_"
DEFAULT_ARTIFACT_DIR = ROOT / "artifacts" / "maxwell_via3d_validation"
OLD_ARTIFACT_DIR = (ROOT / "artifacts" / "maxwell_via3d").resolve()
REFERENCE_SUMMARY_PATH = ROOT / "artifacts" / "maxwell_via3d" / "via3d_live_summary.json"
REFERENCE_SUMMARY_REL = "artifacts/maxwell_via3d/via3d_live_summary.json"
SUMMARY_JSON_NAME = "via3d_validation_summary.json"
SUMMARY_MD_NAME = "via3d_validation_summary.md"
MAX_SUMMARY_BYTES = 300 * 1024

STATUS_VERIFIED = "VERIFIED_LIVE_BENCHMARK"
STATUS_UNVERIFIED = STATUS_UNVERIFIED_LIVE
STATUS_FAILED_TOP = STATUS_FAILED

DEFAULT_TIMEBOX_S = 600.0
DEFAULT_TOTAL_BUDGET_S = 1200.0
DEFAULT_MIN_CASE_BUDGET_S = 90.0
DEFAULT_OPTIONAL_MIN_BUDGET_S = 300.0
CLEANUP_RESERVE_S = 15.0
DEFAULT_AEDT_VERSION = "2026.1"
DEFAULT_COARSE_MESH_MM = 0.2
DEFAULT_FINE_MESH_MM = 0.15
DEFAULT_COARSE_MAX_ELEMENTS = 150_000
DEFAULT_FINE_MAX_ELEMENTS = 300_000
DEFAULT_MAX_PASSES = 12
DEFAULT_MIN_PASSES = 1
DEFAULT_PERCENT_ERROR = 1.0
DEFAULT_CORES = 4
DEFAULT_CURRENT_A = 1.0
FREQ_BASE_HZ = 100_000.0
FREQ_TEST_HZ = 400_000.0

MESH_CONVERGENCE_TOL_REL = 0.05
REPRO_TOL_REL = 0.01

PROCESS_NAMES = via_live.PROCESS_NAMES
PROCESS_SNAPSHOT = via_live.process_snapshot
RUN_MANAGED_CHILD = via_live.run_managed_child
CLEANUP_NEW_AEDT_PROCESSES = via_live.cleanup_new_aedt_processes
CHECKPOINT_TRACKER = via_live.CheckpointTracker

_RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
_CASE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
_NUMBER_RE = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?"
_HOST_PATH_RE = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z]:[\\/][^\s\"'<>|`]+")

ERROR_MESSAGE_TOKENS = ("[error]", "simulation completed with execution error", "engine detected error")
MEMORY_FAILURE_TOKENS = ("process '3dedy' terminated abnormally", "memory allocation error")
DEFAULT_MEMORY_GATE_GB = 0.0
DEFAULT_CAMPAIGN_LABEL = "V0.1.5"

GEOMETRY_SIGNATURE_FIELDS = (
    "project_name",
    "design_name",
    "setup_name",
    "top_copper_thickness_m",
    "top_copper_width_m",
    "top_copper_length_m",
    "bottom_copper_thickness_m",
    "bottom_copper_width_m",
    "bottom_copper_length_m",
    "via_finished_diameter_m",
    "via_plating_thickness_m",
    "via_barrel_length_m",
    "via_layout",
    "via_pitch_m",
    "via_pitch_y_m",
    "via_centers_m",
    "copper_material_name",
    "copper_conductivity_s_per_m",
    "current_rms_a",
    "region_padding_percent",
)

LIMITATIONS = [
    "Simplified coupon only: two 12x3x0.035 mm copper strips + two plated via barrels; NOT a transformer, winding or PCB stackup.",
    "No capture pads, antipads, solder mask, dielectric loss, core, temperature dependence or surface roughness.",
    "Mesh convergence is checked with two mesh levels at 100 kHz and 400 kHz (coarse 0.20 mm + fine default 0.15 mm max edge inside copper), not a formal asymptotic multi-level grid study.",
    "R_ac uses the peak-phasor convention R_ac = 2*P_solid/I_peak^2 inherited from the separately validated block benchmark; no DC/low-frequency anchor on the via coupon itself.",
    "R_dc_naive is a 1-D series/parallel segment scale reference, not a validated via model.",
    "Terminal current balance / power balance extraction and field exports are not performed; the energy posterior is the adaptive-pass Energy Error/Delta Energy from convergence.prop.",
    "Raw .aedt/.aedtresults files are deleted after per-file SHA-256/size manifests; only compact key evidence is retained in the JSON/MD summary.",
    "The optional exact-mesh 100 kHz reproduction is only run when the total budget allows; 100 kHz fine vs V0.1.4 coarse is a mesh-change comparison, not exact reproducibility.",
    "Hardware remains NOT_RELEASED; no fabrication, insulation, thermal or energization claim is made.",
]


# ---------------------------------------------------------------------------
# Small utilities
# ---------------------------------------------------------------------------
def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def memory_snapshot() -> dict[str, Any]:
    """Best-effort physical-memory snapshot in GiB; never raises."""
    out: dict[str, Any] = {
        "available_physical_gb": None,
        "total_physical_gb": None,
        "source": "unavailable",
        "error": None,
    }
    try:
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes

            class _MemoryStatusEx(ctypes.Structure):
                _fields_ = [
                    ("dwLength", wintypes.DWORD),
                    ("dwMemoryLoad", wintypes.DWORD),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            status = _MemoryStatusEx()
            status.dwLength = ctypes.sizeof(_MemoryStatusEx)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                out["error"] = "GlobalMemoryStatusEx returned false"
                return out
            out["available_physical_gb"] = round(status.ullAvailPhys / float(1024**3), 3)
            out["total_physical_gb"] = round(status.ullTotalPhys / float(1024**3), 3)
            out["source"] = "GlobalMemoryStatusEx"
            return out
        page_size = int(os.sysconf("SC_PAGE_SIZE"))
        out["available_physical_gb"] = round(
            int(os.sysconf("SC_AVPHYS_PAGES")) * page_size / float(1024**3), 3
        )
        out["total_physical_gb"] = round(int(os.sysconf("SC_PHYS_PAGES")) * page_size / float(1024**3), 3)
        out["source"] = "sysconf"
        return out
    except Exception as exc:
        out["error"] = f"{type(exc).__name__}: {exc}"
        return out


def detect_memory_failure(record: dict[str, Any] | None) -> dict[str, Any] | None:
    """Return matched explicit memory-failure evidence from a case record, else None."""
    if not isinstance(record, dict):
        return None
    solve = record.get("solve") if isinstance(record.get("solve"), dict) else {}
    messages = [str(m) for m in (solve.get("aedt_messages_tail") or []) if m is not None]
    texts = [*messages, str(record.get("failure_reason") or "")]
    blob = "\n".join(texts).lower()
    matched = [token for token in MEMORY_FAILURE_TOKENS if token in blob]
    if not matched:
        return None
    return {
        "tokens": matched,
        "aedt_messages_tail": [str(m)[:500] for m in messages[-8:]],
        "failure_reason": record.get("failure_reason"),
    }


def write_json_atomic(path: str | Path, payload: dict[str, Any]) -> None:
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


def _truncate_text(text: str | None, max_chars: int) -> str:
    if not text:
        return ""
    if len(text) <= max_chars:
        return text
    return "...<truncated>...\n" + text[-max_chars:]


def _tail_lines(lines: list[str], max_lines: int = 50, max_chars: int = 8000) -> list[str]:
    out = [str(line) for line in lines[-max_lines:]]
    while out and sum(len(line) for line in out) > max_chars:
        out = out[1:]
    return out


def _stage_duration_s(checkpoints: list[dict[str, Any]], start_stage: str, end_stage: str) -> float | None:
    return via_live._stage_duration_s(checkpoints, start_stage, end_stage)


def default_run_id() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + f"_{os.getpid()}"


def hz_to_aedt_string(freq_hz: float) -> str:
    for scale, unit in ((1e9, "GHz"), (1e6, "MHz"), (1e3, "kHz"), (1.0, "Hz")):
        if freq_hz >= scale:
            return f"{freq_hz / scale:.12g}{unit}"
    return f"{freq_hz:.12g}Hz"


def _sanitize_workdir_token(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", value)


def sanitize_host_paths(
    value: Any,
    *,
    workdir: str | Path | None = None,
    allowed_root: str | Path | None = None,
) -> Any:
    """Replace host temp paths in display/log strings with ``<TEMP>/...`` placeholders."""
    if not isinstance(value, str):
        return value
    text = value
    if workdir is not None:
        wd = Path(workdir)
        placeholder = f"<TEMP>/{wd.name}"
        for prefix in sorted({str(wd), str(wd).replace("\\", "/")}, key=len, reverse=True):
            if prefix:
                text = text.replace(prefix, placeholder)
    if allowed_root is not None:
        root = Path(allowed_root)
        for prefix in sorted({str(root), str(root).replace("\\", "/")}, key=len, reverse=True):
            if prefix:
                text = text.replace(prefix, "<TEMP>")
    return _HOST_PATH_RE.sub("<HOST>", text)


# ---------------------------------------------------------------------------
# Config / case plan
# ---------------------------------------------------------------------------
def build_case_specs(args: argparse.Namespace) -> list[dict[str, Any]]:
    common = {
        "aedt_version": str(args.aedt_version),
        "maximum_passes": int(args.max_passes),
        "minimum_passes": int(args.min_passes),
        "percent_error": float(args.percent_error),
        "cores": int(args.cores),
        "current_a": float(args.current_a),
    }
    coarse_mm = float(args.coarse_mesh_mm)
    fine_mm = float(args.fine_mesh_mm)
    return [
        {
            "case_id": "400k_coarse",
            "frequency_hz": FREQ_TEST_HZ,
            "mesh_level": "coarse",
            "mesh_max_length_mm": coarse_mm,
            "mesh_max_elements": int(args.coarse_max_elements),
            "required": True,
            "purpose": "first required 400 kHz solve on the V0.1.4 coarse mesh",
            **common,
        },
        {
            "case_id": "100k_fine",
            "frequency_hz": FREQ_BASE_HZ,
            "mesh_level": "fine",
            "mesh_max_length_mm": fine_mm,
            "mesh_max_elements": int(args.fine_max_elements),
            "required": True,
            "purpose": "100 kHz finer-mesh solve to pair with read-only V0.1.4 100 kHz coarse result",
            **common,
        },
        {
            "case_id": "400k_fine",
            "frequency_hz": FREQ_TEST_HZ,
            "mesh_level": "fine",
            "mesh_max_length_mm": fine_mm,
            "mesh_max_elements": int(args.fine_max_elements),
            "required": True,
            "purpose": "400 kHz solve on the same finer mesh (400 kHz mesh convergence pair)",
            **common,
        },
        {
            "case_id": "100k_coarse_repro",
            "frequency_hz": FREQ_BASE_HZ,
            "mesh_level": "coarse",
            "mesh_max_length_mm": coarse_mm,
            "mesh_max_elements": int(args.coarse_max_elements),
            "required": False,
            "purpose": "optional exact V0.1.4 mesh/geometry 100 kHz reproduction if total budget remains",
            **common,
        },
    ]


def build_case_config(spec: dict[str, Any]) -> Via3DConfig:
    return Via3DConfig(
        project_name="pmdos_via3d_coupon",
        design_name="via3d_coupon_EC",
        solution_type="EddyCurrent",
        setup_name="Setup_EC_via3d",
        aedt_version=spec.get("aedt_version", DEFAULT_AEDT_VERSION),
        non_graphical=True,
        frequencies_hz=(float(spec["frequency_hz"]),),
        current_rms_a=float(spec.get("current_a", DEFAULT_CURRENT_A)),
        maximum_passes=int(spec.get("maximum_passes", DEFAULT_MAX_PASSES)),
        minimum_passes=int(spec.get("minimum_passes", DEFAULT_MIN_PASSES)),
        percent_error=float(spec.get("percent_error", DEFAULT_PERCENT_ERROR)),
        region_padding_percent=100.0,
        mesh_max_length_m=float(spec["mesh_max_length_mm"]) * 1.0e-3,
        mesh_max_elements=int(spec["mesh_max_elements"]),
        cores=int(spec.get("cores", DEFAULT_CORES)),
    )


def _normalize_geometry_value(key: str, value: Any) -> Any:
    if key == "via_centers_m":
        if value is None:
            return None
        return [[round(float(pair[0]), 12), round(float(pair[1]), 12)] for pair in value]
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        number = float(value)
        return None if key == "via_pitch_y_m" and value is None else round(number, 12)
    return value


def geometry_signature(config_or_dict: Via3DConfig | dict[str, Any]) -> str:
    if isinstance(config_or_dict, Via3DConfig):
        raw = {key: getattr(config_or_dict, key) for key in GEOMETRY_SIGNATURE_FIELDS}
    else:
        raw = {key: config_or_dict.get(key) for key in GEOMETRY_SIGNATURE_FIELDS}
    payload = {key: _normalize_geometry_value(key, raw.get(key)) for key in sorted(GEOMETRY_SIGNATURE_FIELDS)}
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def criteria_thresholds(mesh_tol: float = MESH_CONVERGENCE_TOL_REL, repro_tol: float = REPRO_TOL_REL) -> dict[str, Any]:
    return {
        "mesh_convergence_max_abs_relative_change": float(mesh_tol),
        "mesh_convergence_formula": "abs(R_ac_fine - R_ac_coarse) / R_ac_coarse",
        "mesh_refinement_requires": "fine total elements > coarse total elements, fine top_copper tets > coarse tets, fine mesh_max_length_mm < coarse",
        "energy_posterior": "final adaptive pass Energy Error (%) <= PercentError AND Delta Energy (%) <= PercentError",
        "percent_error_target": DEFAULT_PERCENT_ERROR,
        "frequency_trend": "R_ac(400 kHz) > R_ac(100 kHz) for both coarse and fine mesh",
        "reproducibility_100k_coarse_max_abs_relative_difference": float(repro_tol),
        "reproducibility_rule": "required only if the optional 100k_coarse_repro case is executed; must then match V0.1.4 geometry signature, mesh settings and R_ac within tolerance",
        "required_new_cases": ["400k_coarse", "100k_fine", "400k_fine"],
        "optional_new_cases": ["100k_coarse_repro"],
        "reference_case": "V0.1.4 100 kHz coarse result reused read-only from artifacts/maxwell_via3d/via3d_live_summary.json",
    }


# ---------------------------------------------------------------------------
# Reference V0.1.4 (read-only)
# ---------------------------------------------------------------------------
def parse_convergence_prop(text: str | None) -> dict[str, Any]:
    out: dict[str, Any] = {
        "available": False,
        "completed_passes": None,
        "max_passes": None,
        "min_passes": None,
        "criterion": None,
        "target": None,
        "current": None,
        "passes": [],
        "last_pass": None,
        "problems": [],
    }
    if not text or not str(text).strip():
        out["problems"].append("convergence text missing")
        return out
    blob = str(text)

    def _int(pattern: str) -> int | None:
        match = re.search(pattern, blob)
        return int(match.group(1)) if match else None

    def _pair(prefix: str) -> list[float] | None:
        match = re.search(prefix + r"\s*\(\s*(" + _NUMBER_RE + r")\s*,\s*(" + _NUMBER_RE + r")\s*\)", blob)
        if not match:
            return None
        try:
            return [float(match.group(1)), float(match.group(2))]
        except ValueError:
            return None

    out["completed_passes"] = _int(r"Completed\s*:\s*(\d+)")
    out["max_passes"] = _int(r"Maximum\s*:\s*(\d+)")
    out["min_passes"] = _int(r"Minimum\s*:\s*(\d+)")
    match = re.search(r"Criterion\s*:\s*(.+)", blob)
    out["criterion"] = match.group(1).strip() if match else None
    out["target"] = _pair(r"Target\s*:")
    out["current"] = _pair(r"Current\s*:")
    passes: list[dict[str, Any]] = []
    for line in blob.splitlines():
        if "|" not in line:
            continue
        parts = [part.strip() for part in line.split("|")]
        if len(parts) < 5 or not re.fullmatch(r"\d+", parts[0]):
            continue
        try:
            pass_no = int(parts[0])
            tetrahedra = int(parts[1])
            total_energy = float(parts[2])
            energy_error = float(parts[3])
        except ValueError:
            continue
        try:
            delta_energy: float | None = float(parts[4])
        except ValueError:
            delta_energy = None
        passes.append(
            {
                "pass": pass_no,
                "tetrahedra": tetrahedra,
                "total_energy_j": total_energy,
                "energy_error_pct": energy_error,
                "delta_energy_pct": delta_energy,
            }
        )
    out["passes"] = passes
    out["last_pass"] = passes[-1] if passes else None
    out["available"] = bool(passes) or bool(out["current"])
    if not passes:
        out["problems"].append("no adaptive pass rows parsed from convergence text")
    return out


def evaluate_energy_posterior(convergence: dict[str, Any] | None, percent_error: float) -> dict[str, Any]:
    target = float(percent_error)
    conv = convergence if isinstance(convergence, dict) else {}
    last = conv.get("last_pass")
    problems: list[str] = []
    if not isinstance(last, dict):
        problems.append("no final adaptive pass row")
    else:
        ee = last.get("energy_error_pct")
        de = last.get("delta_energy_pct")
        tets = last.get("tetrahedra")
        total = last.get("total_energy_j")
        if _safe_float(ee) is None:
            problems.append("Energy Error (%) missing/non-finite")
        elif float(ee) > target + 1e-9:
            problems.append(f"Energy Error (%) {ee} > {target}")
        if _safe_float(de) is None:
            problems.append("Delta Energy (%) missing/N/A on final pass")
        elif float(de) > target + 1e-9:
            problems.append(f"Delta Energy (%) {de} > {target}")
        if not isinstance(tets, int) or tets <= 0:
            problems.append("final pass tetrahedra missing/non-positive")
        if _safe_float(total) is None or float(total) <= 0.0:
            problems.append("final pass total energy missing/non-positive")
    completed = conv.get("completed_passes")
    max_passes = conv.get("max_passes")
    if isinstance(completed, int) and isinstance(max_passes, int) and completed > max_passes:
        problems.append(f"completed passes {completed} > max passes {max_passes}")
    return {
        "passed": not problems and isinstance(last, dict),
        "criterion": f"final adaptive pass Energy Error (%) <= {target:g} AND Delta Energy (%) <= {target:g}",
        "target_percent": target,
        "last_pass": last,
        "completed_passes": completed,
        "max_passes": max_passes,
        "energy_error_pct": last.get("energy_error_pct") if isinstance(last, dict) else None,
        "delta_energy_pct": last.get("delta_energy_pct") if isinstance(last, dict) else None,
        "total_energy_j": last.get("total_energy_j") if isinstance(last, dict) else None,
        "problems": problems,
    }


def load_reference_v014(path: str | Path = REFERENCE_SUMMARY_PATH) -> dict[str, Any]:
    path = Path(path)
    base: dict[str, Any] = {
        "available": False,
        "valid": False,
        "real_solved": False,
        "source_path": REFERENCE_SUMMARY_REL,
        "source_sha256": None,
        "note": "V0.1.4 100 kHz coarse result reused read-only; never rewritten by the validation campaign.",
    }
    if not path.is_file():
        base["error"] = f"reference summary not found: {REFERENCE_SUMMARY_REL}"
        return base
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        base["error"] = f"{type(exc).__name__}: {exc}"
        return base
    if not isinstance(raw, dict):
        base["error"] = "reference summary is not a JSON object"
        return base
    try:
        source_sha = via_live.sha256_file(path)
    except OSError as exc:
        source_sha = None
        base["sha256_error"] = f"{type(exc).__name__}: {exc}"
    solve = raw.get("solve") if isinstance(raw.get("solve"), dict) else {}
    mesh = raw.get("mesh_and_convergence") if isinstance(raw.get("mesh_and_convergence"), dict) else {}
    setup = raw.get("setup") if isinstance(raw.get("setup"), dict) else {}
    mesh_op = setup.get("mesh_operation") if isinstance(setup.get("mesh_operation"), dict) else {}
    model = raw.get("model") if isinstance(raw.get("model"), dict) else {}
    config = model.get("config") if isinstance(model.get("config"), dict) else {}
    stats = mesh.get("statistics") if isinstance(mesh.get("statistics"), dict) else {}
    objects = stats.get("objects") if isinstance(stats.get("objects"), dict) else {}
    top = objects.get("top_copper") if isinstance(objects.get("top_copper"), dict) else {}
    rows = raw.get("results") if isinstance(raw.get("results"), list) else []
    row0 = rows[0] if rows and isinstance(rows[0], dict) else {}
    conv_text = mesh.get("convergence_text_tail") or mesh.get("convergence_text")
    convergence = parse_convergence_prop(conv_text)
    percent_error = _safe_float((setup.get("requested") or {}).get("PercentError")) or DEFAULT_PERCENT_ERROR
    energy = evaluate_energy_posterior(convergence, percent_error)
    raw_loss = _safe_float(row0.get("raw_solid_loss_w"))
    r_ac = _safe_float(row0.get("r_ac_equivalent_ohm"))
    max_len_m = _safe_float(mesh_op.get("maximum_length_m"))
    real_solved = bool(
        raw.get("status") == STATUS_UNVERIFIED_LIVE
        and solve.get("analyze_returned") is True
        and solve.get("is_solved") is True
        and solve.get("solve_completed", True) is True
    )
    valid = bool(real_solved and raw_loss is not None and raw_loss > 0 and r_ac is not None and r_ac > 0)
    try:
        geo_sig = geometry_signature(config) if config else None
    except Exception:
        geo_sig = None
    cross = (raw.get("raw_extraction") or {}).get("pyaedt_vs_raw_unit_crosscheck") or {}
    base.update(
        {
            "available": True,
            "valid": valid,
            "real_solved": real_solved,
            "status": raw.get("status"),
            "run_id": raw.get("run_id"),
            "generated_at_utc": raw.get("generated_at_utc"),
            "frequency_hz": _safe_float(row0.get("frequency_hz")),
            "mesh_max_length_mm": round(max_len_m * 1e3, 12) if max_len_m is not None else None,
            "mesh_max_elements": mesh_op.get("maximum_elements"),
            "maximum_passes": (setup.get("requested") or {}).get("MaximumPasses"),
            "minimum_passes": (setup.get("requested") or {}).get("MinimumPasses"),
            "percent_error": percent_error,
            "current_a": _safe_float(row0.get("amplitude_a")) or _safe_float(config.get("current_rms_a")),
            "analyze_returned": solve.get("analyze_returned"),
            "is_solved": solve.get("is_solved"),
            "solve_completed": solve.get("solve_completed"),
            "solve_s": solve.get("solve_s"),
            "adaptive_passes": mesh.get("adaptive_passes") or [],
            "total_mesh_elements": stats.get("total_mesh_elements"),
            "top_copper_tets": top.get("num_tets"),
            "top_copper_stats": top,
            "convergence": convergence,
            "energy_error_pct": energy.get("energy_error_pct"),
            "delta_energy_pct": energy.get("delta_energy_pct"),
            "energy_posterior": energy,
            "raw_solid_loss_w": raw_loss,
            "r_ac_equivalent_ohm": r_ac,
            "r_ac_mohm": r_ac * 1000.0 if r_ac is not None else None,
            "r_ac_over_r_dc_naive": _safe_float(row0.get("r_ac_over_r_dc_naive")),
            "pyaedt_sd_consistent": bool(cross.get("consistent")),
            "aedt_messages_tail": [str(m)[:500] for m in (solve.get("aedt_messages") or [])[-4:]],
            "source_sha256": source_sha,
            "geometry_signature_sha256": geo_sig,
            "geometry_config_present": bool(config),
            "config_digest": {
                key: config.get(key)
                for key in (
                    "top_copper_thickness_m",
                    "top_copper_width_m",
                    "top_copper_length_m",
                    "bottom_copper_thickness_m",
                    "bottom_copper_width_m",
                    "bottom_copper_length_m",
                    "via_finished_diameter_m",
                    "via_plating_thickness_m",
                    "via_barrel_length_m",
                    "via_layout",
                    "via_pitch_m",
                    "copper_material_name",
                    "copper_conductivity_s_per_m",
                    "current_rms_a",
                )
                if key in config
            },
        }
    )
    return base


# ---------------------------------------------------------------------------
# Workdir confinement / sanitized cleanup manifest
# ---------------------------------------------------------------------------
def is_safe_validation_workdir(path: str | Path, *, allowed_root: str | Path = DEFAULT_TEMP_ROOT) -> bool:
    return via_live.is_safe_workdir(path, allowed_root=allowed_root, prefix=WORKDIR_PREFIX)


def resolve_validation_workdir(
    workdir: str | Path | None,
    run_id: str,
    case_id: str,
    *,
    allowed_root: str | Path = DEFAULT_TEMP_ROOT,
) -> Path:
    root = Path(allowed_root).resolve()
    if workdir is None:
        token = _sanitize_workdir_token(case_id)
        candidate = root / f"{WORKDIR_PREFIX}{run_id}_{token}"
    else:
        candidate = Path(workdir)
    if not is_safe_validation_workdir(candidate, allowed_root=root):
        raise ValueError(
            f"workdir must be a direct child named {WORKDIR_PREFIX}* under {root}; got {candidate}"
        )
    resolved = candidate.resolve()
    if resolved.exists():
        if not resolved.is_dir():
            raise ValueError(f"workdir exists and is not a directory: {resolved}")
        if any(resolved.iterdir()):
            raise ValueError(f"refusing to reuse non-empty workdir: {resolved}")
    return resolved


def sanitize_cleanup_manifest(manifest: dict[str, Any], workdir: Path) -> dict[str, Any]:
    out = dict(manifest)
    out["workdir_name"] = workdir.name
    out["workdir"] = f"<TEMP>/{workdir.name}"
    out["allowed_root"] = "<TEMP>"
    files = out.get("deleted_files")
    if isinstance(files, list):
        out["deleted_files"] = [item for item in files if isinstance(item, dict)]
        out["deleted_file_count"] = len(out["deleted_files"])
        out["total_bytes_deleted"] = int(sum(int(item.get("size_bytes", 0)) for item in out["deleted_files"] if "size_bytes" in item))
    return out


def ensure_safe_outdir(outdir: str | Path) -> Path:
    resolved = Path(outdir).resolve()
    if resolved == OLD_ARTIFACT_DIR or OLD_ARTIFACT_DIR in resolved.parents:
        raise ValueError(f"refusing to write into the V0.1.4 artifact directory {OLD_ARTIFACT_DIR}")
    return resolved


# ---------------------------------------------------------------------------
# Case record construction
# ---------------------------------------------------------------------------
def _empty_raw_data() -> dict[str, Any]:
    return {
        "results_root_exists": False,
        "sd_files": [],
        "raw_points": [],
        "indexed_loss_table_entries": [],
        "notes": [],
        "profile_files": [],
        "profile_file": None,
        "profile_text": "",
        "adaptive_passes": [],
        "profile_converged_footnote": None,
        "mesh_stats_text": None,
        "mesh_statistics": {"total_mesh_elements": None, "objects": {}},
        "convergence_text": None,
    }


def build_case_record(
    *,
    spec: dict[str, Any],
    workdir: Path,
    config: Via3DConfig,
    reference: dict[str, Any] | None,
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
    amplitude_a = float(config.current_rms_a)
    ref = via_live.compute_reference(config)
    if runner_present or workdir.exists():
        raw = via_live.collect_raw_workdir_data(workdir, config, rr)
    else:
        raw = _empty_raw_data()
    raw_points = list(raw.get("raw_points") or [])
    post = via_live._compact_postprocess(rr.get("postprocess"))
    messages = [str(m) for m in (rr.get("aedt_messages") or [])]
    messages_error = sanitize_host_paths(rr.get("messages_error"), workdir=workdir)
    analyze_returned = rr.get("analyze_returned")
    is_solved = rr.get("is_solved")
    solve_completed_flag = bool(rr.get("solve_completed"))
    runner_status = rr.get("status")
    runner_error = sanitize_host_paths(rr.get("error"), workdir=workdir)
    runner_error_stage = rr.get("error_stage")

    # ---- results / R_ac ----
    results: list[dict[str, Any]] = []
    for point in raw_points:
        freq = float(point["frequency_hz"])
        loss_w = float(point["solid_loss_w"])
        r_ac = 2.0 * loss_w / (amplitude_a * amplitude_a) if amplitude_a else None
        rd = float(ref["r_dc_naive_total_ohm"])
        results.append(
            {
                "frequency_hz": freq,
                "raw_solid_loss_w": loss_w,
                "source": list(point.get("sources") or []),
                "amplitude_a": amplitude_a,
                "amplitude_convention": "peak_phasor_AEDT_assign_current_numeric",
                "loss_convention": "R_ac = 2*P_solid_w/I_peak^2 (time-average loss, peak phasor)",
                "r_ac_equivalent_ohm": r_ac,
                "r_ac_mohm": r_ac * 1000.0 if r_ac is not None else None,
                "r_dc_naive_segments_ohm": rd,
                "r_ac_over_r_dc_naive": (r_ac / rd) if (r_ac is not None and rd) else None,
            }
        )

    # ---- convergence / mesh / postchecks ----
    normal_found = any("normal completion of simulation" in m.lower() for m in messages)
    error_messages = [m for m in messages if any(tok in m.lower() for tok in ERROR_MESSAGE_TOKENS)]
    explicit_solver_error = bool(error_messages)
    convergence_blob = "\n".join([*messages, raw.get("profile_text") or "", raw.get("convergence_text") or ""])
    adaptive_warning = "adaptive passes did not converge" in convergence_blob.lower()
    passes = raw.get("adaptive_passes") or []
    profile_footnote = raw.get("profile_converged_footnote")
    stats = raw.get("mesh_statistics") or {}
    objects = stats.get("objects") if isinstance(stats, dict) else {}
    copper_stats = objects.get("top_copper") if isinstance(objects, dict) else None
    total_mesh = stats.get("total_mesh_elements") if isinstance(stats, dict) else None
    copper_tets = copper_stats.get("num_tets") if isinstance(copper_stats, dict) else None
    mesh_stats_ok = bool(isinstance(total_mesh, int) and total_mesh > 0 and isinstance(copper_tets, int) and copper_tets > 0)
    raw_loss_ok = (
        len(raw_points) == 1
        and all(bool(p.get("consistent")) and (_safe_float(p.get("solid_loss_w")) or 0.0) > 0.0 for p in raw_points)
    )
    r_ac_ok = bool(results) and all((_safe_float(r.get("r_ac_equivalent_ohm")) or 0.0) > 0.0 for r in results)
    sanity_ok = bool(results) and all(
        0.5 <= float(r["r_ac_over_r_dc_naive"]) <= 5.0 for r in results if r.get("r_ac_over_r_dc_naive") is not None
    )
    crosscheck = via_live._pyaedt_raw_crosscheck(post, raw_points)

    convergence = parse_convergence_prop(raw.get("convergence_text"))
    energy = evaluate_energy_posterior(convergence, config.percent_error)

    readback = rr.get("setup_props_readback") if isinstance(rr.get("setup_props_readback"), dict) else {}
    expected_freq = hz_to_aedt_string(config.frequencies_hz[0])
    setup_readback_problems: list[str] = []
    if not readback:
        setup_readback_problems.append("setup_props_readback missing")
    else:
        if str(readback.get("Frequency")) != expected_freq:
            setup_readback_problems.append(f"Frequency readback {readback.get('Frequency')!r} != {expected_freq!r}")
        for key, expected_int in (("MaximumPasses", config.maximum_passes), ("MinimumPasses", config.minimum_passes)):
            try:
                actual_int = int(float(readback.get(key)))
            except (TypeError, ValueError):
                actual_int = None
            if actual_int != expected_int:
                setup_readback_problems.append(f"{key} readback {readback.get(key)!r} != {expected_int}")
        actual_pct = _safe_float(readback.get("PercentError"))
        if actual_pct is None or not math.isclose(actual_pct, config.percent_error, rel_tol=1e-9, abs_tol=0.0):
            setup_readback_problems.append(f"PercentError readback {readback.get('PercentError')!r} != {config.percent_error}")
    mesh_settings_ok = bool(
        config.mesh_max_length_m is not None
        and config.mesh_max_elements is not None
        and config.mesh_max_length_m > 0
        and config.mesh_max_elements > 0
        and rr.get("model_units_readback") == "mm"
    )
    settings_ok = mesh_settings_ok and not setup_readback_problems

    solve_ok = bool(analyze_returned is True and is_solved is True and solve_completed_flag)
    status_ok = runner_status == STATUS_UNVERIFIED_LIVE
    normal_ok = bool(normal_found and not error_messages and not messages_error)
    adaptive_ok = bool((not adaptive_warning) and profile_footnote is True and len(passes) >= 1)

    solved = bool(
        (not timed_out)
        and runner_present
        and solve_ok
        and status_ok
        and not explicit_solver_error
    )
    case_status = "TIMEOUT" if timed_out else ("SOLVED" if solved else "FAILED")

    postchecks: dict[str, Any] = {
        "solve_completed": {
            "passed": bool(solve_ok and not timed_out),
            "required": True,
            "detail": f"analyze_returned={analyze_returned!r}, setup.is_solved={is_solved!r}, solve_completed={solve_completed_flag}",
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
            "detail": "No 'Adaptive Passes did not converge' warning; profile has 'Adaptive Passes converged' and >=1 pass",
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
        "raw_loss_points_complete": {
            "passed": raw_loss_ok,
            "required": True,
            "detail": "Raw solver .sd SolidLoss SL(<W>) present, consistent and positive for the requested frequency",
            "requested_frequencies_hz": [float(f) for f in config.frequencies_hz],
            "raw_points": [float(p["frequency_hz"]) for p in raw_points],
        },
        "r_ac_finite_positive": {
            "passed": r_ac_ok,
            "required": True,
            "detail": "Derived R_ac = 2*SolidLoss/I_peak^2 finite and positive",
            "r_ac_equivalent_ohm": [r.get("r_ac_equivalent_ohm") for r in results],
        },
        "geometry_mesh_settings_recorded": {
            "passed": settings_ok,
            "required": True,
            "detail": "SI geometry/mesh settings recorded, model_units=mm and setup readback matches requested frequency/passes/PercentError",
            "setup_props_readback": readback,
            "setup_props_requested": {
                "Frequency": expected_freq,
                "MaximumPasses": config.maximum_passes,
                "MinimumPasses": config.minimum_passes,
                "PercentError": config.percent_error,
            },
            "mesh_max_length_m": config.mesh_max_length_m,
            "mesh_max_elements": config.mesh_max_elements,
            "model_units_readback": rr.get("model_units_readback"),
            "problems": setup_readback_problems,
        },
        "energy_posterior": {
            "passed": bool(energy["passed"]),
            "required": True,
            "detail": energy,
            "criterion": energy["criterion"],
            "energy_error_pct": energy["energy_error_pct"],
            "delta_energy_pct": energy["delta_energy_pct"],
            "total_energy_j": energy["total_energy_j"],
            "completed_passes": energy["completed_passes"],
            "max_passes": energy["max_passes"],
            "problems": energy["problems"],
        },
        "pyaedt_sd_unit_crosscheck": {
            "passed": bool(crosscheck.get("available") and crosscheck.get("consistent")),
            "required": False,
            "detail": crosscheck,
        },
        "r_ac_sanity_vs_naive_dc": {
            "passed": sanity_ok,
            "required": False,
            "detail": "Wide sanity band 0.5 <= R_ac/R_dc_naive <= 5; scale check only, NOT model validation",
            "r_ac_over_r_dc_naive": [r.get("r_ac_over_r_dc_naive") for r in results],
        },
    }
    failed_postchecks = [name for name, item in postchecks.items() if item.get("required") and not item.get("passed")]
    postchecks_passed = not failed_postchecks

    if case_status == "SOLVED":
        failure_reason = None if postchecks_passed else "required postchecks failed: " + ", ".join(failed_postchecks)
    elif case_status == "TIMEOUT":
        failure_reason = (
            f"timebox of {effective_timebox_s:g} s exceeded; last checkpoint stage {timeout_last_stage!r}; "
            "child tree and newly spawned AEDT processes were terminated"
        )
    elif not runner_present:
        child_info = child_status if isinstance(child_status, dict) else {}
        child_error = sanitize_host_paths(child_info.get("error"), workdir=workdir) or "unknown child failure"
        failure_reason = f"live child produced no runner result (exit code {child_exit_code!r}): {child_error}"
    elif runner_error:
        failure_reason = f"runner FAILED at stage {runner_error_stage!r}: {runner_error}"
    elif explicit_solver_error:
        failure_reason = "solver error text recorded: " + " | ".join(m[:200] for m in error_messages[:3])
    else:
        failure_reason = f"runner status {runner_status!r}; solve_completed={solve_completed_flag}, is_solved={is_solved!r}"

    memory_failure = detect_memory_failure(
        {
            "failure_reason": failure_reason,
            "solve": {"aedt_messages_tail": [sanitize_host_paths(m, workdir=workdir)[:500] for m in messages[-8:]]},
        }
    )

    geo_sig = geometry_signature(config)
    ref_sig = reference.get("geometry_signature_sha256") if isinstance(reference, dict) else None
    geometry_matches_reference = (geo_sig == ref_sig) if ref_sig else None

    geometry_mesh_settings = {
        "project_name": config.project_name,
        "design_name": config.design_name,
        "setup_name": config.setup_name,
        "aedt_version_requested": config.aedt_version,
        "non_graphical": config.non_graphical,
        "frequency_hz": float(config.frequencies_hz[0]),
        "frequency_aedt_string": expected_freq,
        "current_amplitude_a": amplitude_a,
        "current_field_name": "current_rms_a",
        "current_applied_convention": "peak_phasor_AEDT_assign_current_numeric",
        "mesh_max_length_m": config.mesh_max_length_m,
        "mesh_max_length_mm": round(config.mesh_max_length_m * 1e3, 12) if config.mesh_max_length_m is not None else None,
        "mesh_max_elements": config.mesh_max_elements,
        "mesh_operation": {
            "name": "Length_Copper",
            "assignment": ["top_copper"],
            "inside_selection": True,
            "maximum_length": f"{round(config.mesh_max_length_m * 1e3, 12):.12g}mm" if config.mesh_max_length_m is not None else None,
            "maximum_elements": config.mesh_max_elements,
        },
        "maximum_passes": config.maximum_passes,
        "minimum_passes": config.minimum_passes,
        "percent_error": config.percent_error,
        "region_padding_percent": config.region_padding_percent,
        "live_region_pad_mm": config.live_region_pad_mm(),
        "cores": config.cores,
        "model_units_readback": rr.get("model_units_readback"),
        "material_conductivity_readback_s_per_m": rr.get("material_conductivity_readback_s_per_m"),
        "region": rr.get("region"),
        "united_copper_object": rr.get("united_copper_object"),
        "object_names_after_region": rr.get("object_names_after_region"),
        "terminal_face_ids": rr.get("terminal_face_ids") or {},
        "terminal_props": rr.get("terminal_props") or {},
        "setup_props_requested": postchecks["geometry_mesh_settings_recorded"]["setup_props_requested"],
        "setup_props_readback": readback,
        "geometry_signature_sha256": geo_sig,
        "geometry_signature_matches_reference_v014": geometry_matches_reference,
        "nodes_note": "AEDT export_mesh_stats reports tetrahedra and edge lengths; node count is not separately exported.",
    }

    solve_s = _stage_duration_s(checkpoints, "runner:analyze_started", "runner:solve_confirmed")
    if solve_s is None:
        solve_s = _stage_duration_s(checkpoints, "runner:analyze_started", "runner:analyze_returned")

    checkpoints_compact = [
        {
            "stage": item.get("stage"),
            "status": item.get("status"),
            "at_utc": item.get("at_utc"),
            "elapsed_s": item.get("elapsed_s"),
        }
        for item in checkpoints[-16:]
        if isinstance(item, dict)
    ]
    last_checkpoint_stage = checkpoints[-1].get("stage") if checkpoints else None

    harness = {
        "python_version": platform.python_version(),
        "platform": platform.platform(),
        "pyaedt_version": rr.get("pyaedt_version"),
        "aedt_version_requested": config.aedt_version,
        "aedt_version_id_runtime": rr.get("aedt_version_id_runtime"),
        "solution_type_requested": "EddyCurrent",
        "solution_type_runtime": rr.get("runtime_solution_type"),
        "non_graphical": True,
        "child_exit_code": child_exit_code,
        "child_status": child_status if isinstance(child_status, dict) else None,
        "timebox_s": float(effective_timebox_s),
        "configured_case_timebox_s": float(timebox_s),
        "timebox_limited_by_total_budget": bool(timebox_limited_by_budget),
        "timed_out": bool(timed_out),
        "timeout_last_stage": timeout_last_stage if timed_out else None,
        "last_checkpoint_stage": last_checkpoint_stage,
        "pids_before": process_info.get("pids_before"),
        "pids_after": process_info.get("pids_after"),
        "killed_pids": process_info.get("killed_pids", []),
        "leftover_pids": process_info.get("leftover_pids", {}),
        "process_cleanup_ok": bool(process_info.get("cleanup_ok", False)),
        "owned_aedt_process_id": rr.get("aedt_process_id"),
        "desktop_released": rr.get("desktop_released"),
        "release_error": rr.get("release_error"),
        "memory_before": memory_before,
        "memory_after": memory_after,
    }

    return {
        "case_id": spec["case_id"],
        "frequency_hz": float(config.frequencies_hz[0]),
        "frequency_khz": float(config.frequencies_hz[0]) / 1e3,
        "mesh_level": spec["mesh_level"],
        "required": bool(spec.get("required", True)),
        "purpose": spec.get("purpose"),
        "mesh_max_length_mm": geometry_mesh_settings["mesh_max_length_mm"],
        "mesh_max_elements": config.mesh_max_elements,
        "case_status": case_status,
        "solved": solved,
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
            "attempted": bool(rr.get("analyze_called", False)),
            "analyze_called": bool(rr.get("analyze_called", False)),
            "analyze_calls": rr.get("analyze_calls", 0),
            "analyze_returned": analyze_returned,
            "is_solved": is_solved,
            "solve_completed": solve_completed_flag,
            "runner_status": runner_status,
            "solve_s": solve_s,
            "aedt_messages_tail": [sanitize_host_paths(m, workdir=workdir)[:500] for m in messages[-8:]],
            "aedt_message_count": len(messages),
            "messages_error": messages_error,
            "profile_entries": rr.get("profile_entries") or [],
            "profile_error": rr.get("profile_error"),
            "runner_error": runner_error,
            "runner_error_stage": runner_error_stage,
            "api_call_count": len(rr.get("calls") or []),
            "api_call_sequence": [str(call.get("target")) for call in (rr.get("calls") or []) if isinstance(call, dict)],
        },
        "mesh_and_convergence": {
            "statistics": stats,
            "statistics_raw_text": _truncate_text(raw.get("mesh_stats_text"), 1500),
            "profile_file": raw.get("profile_file"),
            "profile_files": raw.get("profile_files") or [],
            "adaptive_passes": passes,
            "profile_converged_footnote": profile_footnote,
            "adaptive_converged_warning_present": adaptive_warning,
            "convergence": convergence,
            "convergence_text_tail": _truncate_text(sanitize_host_paths(raw.get("convergence_text"), workdir=workdir), 2000),
            "mesh_convergence_study_role": "per-case mesh; campaign mesh convergence computed in summary.mesh_convergence",
        },
        "postprocess": post,
        "raw_extraction": {
            "authoritative_source": "solver raw *.sd SolidLoss SL(<watts>); SI time-average watts",
            "results_root_exists": raw.get("results_root_exists"),
            "sd_files": [
                {
                    "relative_path": item.get("relative_path"),
                    "size_bytes": item.get("size_bytes"),
                    "sha256": item.get("sha256"),
                }
                for item in (raw.get("sd_files") or [])
                if isinstance(item, dict)
            ],
            "raw_points": raw_points,
            "indexed_loss_table_entries": (raw.get("indexed_loss_table_entries") or [])[:10],
            "notes": (raw.get("notes") or [])[:10],
            "pyaedt_vs_raw_unit_crosscheck": crosscheck,
        },
        "results": results,
        "r_dc_naive_reference_ohm": float(ref["r_dc_naive_total_ohm"]),
        "postchecks": postchecks,
        "checkpoints": checkpoints_compact,
        "child_log_tail": [
            sanitize_host_paths(line, workdir=workdir) for line in _tail_lines(child_log_tail, 25, 4000)
        ],
        "harness": harness,
    }


def skipped_case_record(spec: dict[str, Any], status: str, reason: str) -> dict[str, Any]:
    return {
        "case_id": spec["case_id"],
        "frequency_hz": float(spec["frequency_hz"]),
        "frequency_khz": float(spec["frequency_hz"]) / 1e3,
        "mesh_level": spec["mesh_level"],
        "required": bool(spec.get("required", True)),
        "purpose": spec.get("purpose"),
        "mesh_max_length_mm": float(spec["mesh_max_length_mm"]),
        "mesh_max_elements": int(spec["mesh_max_elements"]),
        "case_status": status,
        "solved": False,
        "explicit_solver_error": False,
        "postchecks_passed": False,
        "failed_postchecks": ["not_executed"],
        "failure_reason": None,
        "skipped_reason": reason,
        "results": [],
        "postchecks": {},
        "raw_cleanup": None,
    }


# ---------------------------------------------------------------------------
# Child process (runs the real runner for one case)
# ---------------------------------------------------------------------------
def run_case_child(args: argparse.Namespace) -> int:
    workdir = Path(args.workdir).resolve()
    allowed_root = Path(args.temp_root).resolve() if args.temp_root else DEFAULT_TEMP_ROOT.resolve()
    if not is_safe_validation_workdir(workdir, allowed_root=allowed_root):
        raise ValueError(f"unsafe child workdir: {workdir}")
    spec = read_json_if_exists(args.case_spec)
    if not isinstance(spec, dict) or not isinstance(spec.get("case_id"), str):
        raise ValueError(f"invalid or missing case spec: {args.case_spec}")
    config = build_case_config(spec)
    workdir.mkdir(parents=True, exist_ok=True)
    tracker = CHECKPOINT_TRACKER(workdir / "checkpoint.json", str(args.run_id))
    tracker.advance(
        "child:runner_invoked",
        details={
            "case_id": spec["case_id"],
            "freq_hz": float(config.frequencies_hz[0]),
            "mesh_max_length_mm": float(spec["mesh_max_length_mm"]),
            "mesh_max_elements": int(spec["mesh_max_elements"]),
            "timebox_s": float(args.timebox_s),
        },
    )

    def _progress(stage: str, info: dict[str, Any]) -> None:
        tracker.advance(f"runner:{stage}", details=info if isinstance(info, dict) else {"info": info})

    status_path = workdir / "live_child_status.json"
    try:
        result = run_via3d_simulation(config, workdir, execute=True, progress=_progress)
        tracker.advance(
            "child:runner_returned",
            status=str(result.get("status")),
            details={
                "case_id": spec["case_id"],
                "runner_status": result.get("status"),
                "is_solved": result.get("is_solved"),
                "error_stage": result.get("error_stage"),
                "error": result.get("error"),
            },
        )
        write_json_atomic(
            status_path,
            {
                "ok": True,
                "case_id": spec["case_id"],
                "runner_status": result.get("status"),
                "error": result.get("error"),
                "error_stage": result.get("error_stage"),
                "finished_at_utc": utc_now(),
            },
        )
        return 0
    except BaseException as exc:  # noqa: BLE001 - record and report to parent
        tb = traceback.format_exc()[-4000:]
        tracker.advance("child:exception", status="FAILED", details={"case_id": spec["case_id"], "error": repr(exc)})
        try:
            write_json_atomic(
                status_path,
                {
                    "ok": False,
                    "case_id": spec["case_id"],
                    "error": f"{type(exc).__name__}: {exc}",
                    "traceback_tail": tb,
                    "finished_at_utc": utc_now(),
                },
            )
        except Exception:
            pass
        print(f"VALIDATION CHILD EXCEPTION: {exc!r}", flush=True)
        return 1


# ---------------------------------------------------------------------------
# Parent: per-case managed execution + cleanup
# ---------------------------------------------------------------------------
def build_case_child_command(
    workdir: Path,
    run_id: str,
    *,
    allowed_root: Path,
    timebox_s: float,
) -> list[str]:
    return [
        sys.executable,
        "-u",
        str(Path(__file__).resolve()),
        "--execute",
        "--_case-child",
        "--workdir",
        str(workdir),
        "--run-id",
        run_id,
        "--case-spec",
        str(workdir / "case_spec.json"),
        "--timebox-s",
        str(float(timebox_s)),
        "--temp-root",
        str(allowed_root),
    ]


def _sanitized_child_argv(cmd: list[str], allowed_root: Path, workdir: Path) -> list[str]:
    out = []
    script_path = str(Path(__file__).resolve())
    for item in cmd:
        text = str(item)
        if text == script_path or text == str(Path(__file__).parent / Path(__file__).name):
            out.append("scripts/run_maxwell_via_validation.py")
        elif text == sys.executable:
            out.append("python")
        else:
            out.append(sanitize_host_paths(text, workdir=workdir, allowed_root=allowed_root))
    return out


def run_one_case(
    spec: dict[str, Any],
    *,
    run_id: str,
    allowed_root: Path,
    reference: dict[str, Any],
    timebox_s: float,
    effective_timebox_s: float,
    timebox_limited_by_budget: bool,
    snapshot_fn=PROCESS_SNAPSHOT,
    run_managed_child_fn=None,
    memory_before: dict[str, Any] | None = None,
    memory_after_fn=None,
) -> dict[str, Any]:
    run_managed_child_fn = run_managed_child_fn or RUN_MANAGED_CHILD
    workdir = resolve_validation_workdir(None, run_id, spec["case_id"], allowed_root=allowed_root)
    config = build_case_config(spec)
    started_at = utc_now()
    t0 = time.monotonic()
    if memory_before is None:
        memory_before = memory_snapshot()
    pids_before = snapshot_fn()
    workdir.mkdir(parents=True, exist_ok=True)
    write_json_atomic(workdir / "case_spec.json", spec)
    checkpoint_path = workdir / "checkpoint.json"
    tracker = CHECKPOINT_TRACKER(checkpoint_path, f"{run_id}_{_sanitize_workdir_token(spec['case_id'])}")
    tracker.advance(
        "parent:spawn_prepared",
        details={
            "case_id": spec["case_id"],
            "freq_hz": float(config.frequencies_hz[0]),
            "effective_timebox_s": float(effective_timebox_s),
        },
    )
    cmd = build_case_child_command(
        workdir,
        f"{run_id}_{_sanitize_workdir_token(spec['case_id'])}",
        allowed_root=allowed_root,
        timebox_s=effective_timebox_s,
    )
    print(
        f"[via3d-validation] case={spec['case_id']} freq={config.frequencies_hz[0]:g}Hz "
        f"mesh={spec['mesh_max_length_mm']:g}mm timebox={effective_timebox_s:g}s workdir={workdir}",
        flush=True,
    )
    managed = run_managed_child_fn(
        cmd,
        workdir,
        float(effective_timebox_s),
        pids_before=pids_before,
        snapshot_fn=snapshot_fn,
    )
    runner_result = read_json_if_exists(workdir / RUNNER_RESULT_FILENAME)
    child_status = read_json_if_exists(workdir / "live_child_status.json")
    checkpoints, last_stage, _ = via_live.read_checkpoint_history(checkpoint_path)
    if not checkpoints:
        checkpoints = [{"stage": "parent:spawn_prepared", "at_utc": started_at, "elapsed_s": 0.0}]
    finished_at = utc_now()
    elapsed = time.monotonic() - t0
    record = build_case_record(
        spec=spec,
        workdir=workdir,
        config=config,
        reference=reference,
        runner_result=runner_result if isinstance(runner_result, dict) else None,
        child_status=child_status if isinstance(child_status, dict) else None,
        child_exit_code=managed.get("child_exit_code"),
        timed_out=bool(managed.get("timed_out")),
        timebox_s=float(timebox_s),
        effective_timebox_s=float(effective_timebox_s),
        timebox_limited_by_budget=bool(timebox_limited_by_budget),
        checkpoints=checkpoints,
        timeout_last_stage=(last_stage if managed.get("timed_out") else None),
        child_log_tail=managed.get("child_log_tail") or [],
        process_info=managed.get("process_info") or {},
        started_at_utc=started_at,
        finished_at_utc=finished_at,
        elapsed_s=elapsed,
        memory_before=memory_before,
        memory_after=None,
    )
    record["child_argv_summary"] = _sanitized_child_argv(cmd, allowed_root, workdir)
    cleanup = via_live.cleanup_workdir_with_manifest(workdir, allowed_root=allowed_root, prefix=WORKDIR_PREFIX)
    clean = sanitize_cleanup_manifest(cleanup, workdir)
    if managed.get("timed_out"):
        clean["timebox_note"] = "Raw dir cleaned after timeout kill."
    record["raw_cleanup"] = clean
    memory_after = memory_after_fn() if callable(memory_after_fn) else memory_snapshot()
    record["harness"]["memory_after"] = memory_after
    print(
        f"[via3d-validation] case={spec['case_id']} status={record['case_status']} "
        f"elapsed={record['elapsed_s']}s cleanup_removed={clean.get('removed')} "
        f"files={clean.get('deleted_file_count')} bytes={clean.get('total_bytes_deleted')}",
        flush=True,
    )
    return record


# ---------------------------------------------------------------------------
# Criteria evaluation
# ---------------------------------------------------------------------------
def _eval_item(passed: bool, required: bool, detail: Any, **extra: Any) -> dict[str, Any]:
    item = {"passed": bool(passed), "required": bool(required), "detail": detail}
    item.update(extra)
    return item


def _case_r_ac(case: dict[str, Any] | None) -> float | None:
    if not isinstance(case, dict) or case.get("case_status") != "SOLVED" or case.get("solved") is not True:
        return None
    rows = case.get("results") or []
    if len(rows) != 1:
        return None
    value = _safe_float(rows[0].get("r_ac_equivalent_ohm"))
    return value if value is not None and value > 0 else None


def _case_mesh_stats(case: dict[str, Any] | None) -> tuple[int | None, int | None]:
    if not isinstance(case, dict):
        return (None, None)
    mc = case.get("mesh_and_convergence") if isinstance(case.get("mesh_and_convergence"), dict) else {}
    stats = mc.get("statistics") if isinstance(mc.get("statistics"), dict) else {}
    total = stats.get("total_mesh_elements")
    objects = stats.get("objects") if isinstance(stats.get("objects"), dict) else {}
    top = objects.get("top_copper") if isinstance(objects.get("top_copper"), dict) else {}
    tets = top.get("num_tets")
    return (total if isinstance(total, int) else None, tets if isinstance(tets, int) else None)


def _reference_r_ac(reference: dict[str, Any] | None) -> float | None:
    if not isinstance(reference, dict) or reference.get("valid") is not True:
        return None
    value = _safe_float(reference.get("r_ac_equivalent_ohm"))
    return value if value is not None and value > 0 else None


def evaluate_validation(
    *,
    reference: dict[str, Any],
    cases: list[dict[str, Any]],
    specs: list[dict[str, Any]],
    mesh_tol_rel: float = MESH_CONVERGENCE_TOL_REL,
    repro_tol_rel: float = REPRO_TOL_REL,
    process_cleanup_ok: bool = True,
    temp_dirs_remaining: list[str] | None = None,
    campaign_complete: bool = True,
) -> dict[str, Any]:
    by_id = {c.get("case_id"): c for c in cases if isinstance(c, dict) and c.get("case_id")}
    required_ids = [s["case_id"] for s in specs if s.get("required")]
    optional_ids = [s["case_id"] for s in specs if not s.get("required")]
    ref_r = _reference_r_ac(reference)
    ref_valid = bool(
        isinstance(reference, dict)
        and reference.get("available") is True
        and reference.get("real_solved") is True
        and ref_r is not None
    )

    req_cases = [by_id.get(cid) for cid in required_ids]
    missing_req = [cid for cid, case in zip(required_ids, req_cases) if case is None]
    unsolved_req = [
        cid
        for cid, case in zip(required_ids, req_cases)
        if not (isinstance(case, dict) and case.get("solved") is True and case.get("case_status") == "SOLVED")
    ]
    failed_pc: dict[str, list[str]] = {}
    for cid, case in zip(required_ids, req_cases):
        if isinstance(case, dict) and case.get("failed_postchecks"):
            failed_pc[cid] = list(case.get("failed_postchecks") or [])

    energy_entries: dict[str, Any] = {}
    for cid, case in zip(required_ids, req_cases):
        if not isinstance(case, dict):
            energy_entries[cid] = {"passed": False, "problems": ["case missing"]}
            continue
        ep = (case.get("postchecks") or {}).get("energy_posterior") if isinstance(case.get("postchecks"), dict) else None
        if isinstance(ep, dict):
            energy_entries[cid] = {
                "passed": bool(ep.get("passed")),
                "energy_error_pct": ep.get("energy_error_pct"),
                "delta_energy_pct": ep.get("delta_energy_pct"),
                "criterion": ep.get("criterion"),
                "problems": ep.get("problems") or [],
            }
        else:
            energy_entries[cid] = {"passed": False, "problems": ["energy_posterior postcheck missing"]}
    energy_ok = bool(required_ids) and all(item["passed"] for item in energy_entries.values())

    # ---- mesh convergence pairs ----
    ref_mesh = (
        reference.get("total_mesh_elements") if isinstance(reference, dict) else None,
        reference.get("top_copper_tets") if isinstance(reference, dict) else None,
    )
    ref_len = reference.get("mesh_max_length_mm") if isinstance(reference, dict) else None
    pair_inputs = [
        ("100k", FREQ_BASE_HZ, "V0.1.4_100k_coarse", None, "100k_fine"),
        ("400k", FREQ_TEST_HZ, "400k_coarse", by_id.get("400k_coarse"), "400k_fine"),
    ]
    pairs: dict[str, Any] = {}
    for label, freq_hz, coarse_id, coarse_case, fine_id in pair_inputs:
        if coarse_case is None:
            c_total, c_tets = ref_mesh
            c_len = _safe_float(ref_len)
            coarse = {
                "source": "artifacts/maxwell_via3d/via3d_live_summary.json",
                "case_id": "v014_100k_coarse",
                "valid": ref_valid,
                "r_ac_equivalent_ohm": ref_r,
                "r_ac_mohm": ref_r * 1000.0 if ref_r is not None else None,
                "total_mesh_elements": c_total if isinstance(c_total, int) else None,
                "top_copper_tets": c_tets if isinstance(c_tets, int) else None,
                "mesh_max_length_mm": c_len,
            }
        else:
            c_r = _case_r_ac(coarse_case)
            c_total, c_tets = _case_mesh_stats(coarse_case)
            c_len = _safe_float(((coarse_case.get("geometry_mesh_settings") or {}).get("mesh_max_length_mm")))
            coarse = {
                "source": coarse_id,
                "case_id": coarse_id,
                "valid": c_r is not None,
                "r_ac_equivalent_ohm": c_r,
                "r_ac_mohm": c_r * 1000.0 if c_r is not None else None,
                "total_mesh_elements": c_total,
                "top_copper_tets": c_tets,
                "mesh_max_length_mm": c_len,
            }
        fine_case = by_id.get(fine_id)
        f_r = _case_r_ac(fine_case)
        f_total, f_tets = _case_mesh_stats(fine_case)
        f_len = _safe_float(((fine_case or {}).get("geometry_mesh_settings") or {}).get("mesh_max_length_mm"))
        fine = {
            "source": fine_id,
            "case_id": fine_id,
            "valid": f_r is not None,
            "r_ac_equivalent_ohm": f_r,
            "r_ac_mohm": f_r * 1000.0 if f_r is not None else None,
            "total_mesh_elements": f_total,
            "top_copper_tets": f_tets,
            "mesh_max_length_mm": f_len,
        }
        cr = coarse["r_ac_equivalent_ohm"]
        fr = fine["r_ac_equivalent_ohm"]
        rel = abs(fr - cr) / abs(cr) if (cr and fr and cr > 0 and fr > 0) else None
        signed = (fr - cr) / cr if rel is not None else None
        mesh_increased = bool(
            isinstance(coarse["total_mesh_elements"], int)
            and isinstance(fine["total_mesh_elements"], int)
            and fine["total_mesh_elements"] > coarse["total_mesh_elements"]
            and isinstance(coarse["top_copper_tets"], int)
            and isinstance(fine["top_copper_tets"], int)
            and fine["top_copper_tets"] > coarse["top_copper_tets"]
        )
        len_decreased = bool(
            coarse["mesh_max_length_mm"] is not None
            and fine["mesh_max_length_mm"] is not None
            and fine["mesh_max_length_mm"] < coarse["mesh_max_length_mm"]
        )
        passed = bool(coarse["valid"] and fine["valid"] and rel is not None and rel <= mesh_tol_rel and mesh_increased and len_decreased)
        reasons = []
        if not coarse["valid"] or not fine["valid"]:
            reasons.append("coarse or fine solve invalid/missing")
        if rel is None:
            reasons.append("relative change unavailable")
        elif rel > mesh_tol_rel:
            reasons.append(f"abs relative change {rel:.6g} > tolerance {mesh_tol_rel:g}")
        if not mesh_increased:
            reasons.append("mesh elements/tets did not increase from coarse to fine")
        if not len_decreased:
            reasons.append("mesh_max_length_mm did not decrease from coarse to fine")
        pairs[label] = {
            "frequency_hz": freq_hz,
            "coarse": coarse,
            "fine": fine,
            "delta_r_ac_mohm": (fr - cr) * 1000.0 if rel is not None else None,
            "signed_relative_change_pct": signed * 100.0 if signed is not None else None,
            "abs_relative_change": rel,
            "tolerance_relative": float(mesh_tol_rel),
            "mesh_element_increase": mesh_increased,
            "mesh_max_length_decreased": len_decreased,
            "passed": passed,
            "problems": reasons,
        }
    mesh_convergence = {
        "criterion": f"abs(R_ac_fine - R_ac_coarse)/R_ac_coarse <= {mesh_tol_rel:g} at 100 kHz and 400 kHz, with real mesh refinement",
        "tolerance_relative": float(mesh_tol_rel),
        "per_frequency": pairs,
        "all_passed": bool(pairs["100k"]["passed"] and pairs["400k"]["passed"]),
    }

    mesh_refinement_real = bool(
        pairs["100k"]["mesh_element_increase"]
        and pairs["100k"]["mesh_max_length_decreased"]
        and pairs["400k"]["mesh_element_increase"]
        and pairs["400k"]["mesh_max_length_decreased"]
    )

    # ---- frequency trend ----
    def _ratio(new: float | None, old: float | None) -> float | None:
        if new is None or old is None or new <= 0 or old <= 0:
            return None
        return new / old

    coarse_100 = pairs["100k"]["coarse"]
    fine_100 = pairs["100k"]["fine"]
    coarse_400 = pairs["400k"]["coarse"]
    fine_400 = pairs["400k"]["fine"]
    ratio_coarse = _ratio(coarse_400["r_ac_equivalent_ohm"], coarse_100["r_ac_equivalent_ohm"])
    ratio_fine = _ratio(fine_400["r_ac_equivalent_ohm"], fine_100["r_ac_equivalent_ohm"])
    trend_passed = bool(
        coarse_100["valid"]
        and fine_100["valid"]
        and coarse_400["valid"]
        and fine_400["valid"]
        and ratio_coarse is not None
        and ratio_fine is not None
        and ratio_coarse > 1.0
        and ratio_fine > 1.0
    )
    frequency_trend = {
        "criterion": "R_ac(400 kHz) > R_ac(100 kHz) for both coarse and fine mesh (positive skin/proximity trend)",
        "coarse": {
            "r_ac_100k_mohm": coarse_100["r_ac_mohm"],
            "r_ac_400k_mohm": coarse_400["r_ac_mohm"],
            "ratio_400k_over_100k": ratio_coarse,
            "relative_change_400k_vs_100k_pct": (ratio_coarse - 1.0) * 100.0 if ratio_coarse is not None else None,
        },
        "fine": {
            "r_ac_100k_mohm": fine_100["r_ac_mohm"],
            "r_ac_400k_mohm": fine_400["r_ac_mohm"],
            "ratio_400k_over_100k": ratio_fine,
            "relative_change_400k_vs_100k_pct": (ratio_fine - 1.0) * 100.0 if ratio_fine is not None else None,
        },
        "direction": "increasing" if trend_passed else "not_confirmed_increasing",
        "passed": trend_passed,
    }

    # ---- V0.1.4 comparison and optional exact reproduction ----
    ref_mohm = ref_r * 1000.0 if ref_r is not None else None
    comparisons: list[dict[str, Any]] = []
    for case in cases:
        if not isinstance(case, dict):
            continue
        r_value = _case_r_ac(case)
        if r_value is None:
            continue
        freq = _safe_float(case.get("frequency_hz"))
        mesh_mm = _safe_float(((case.get("geometry_mesh_settings") or {}).get("mesh_max_length_mm")))
        diff = (r_value - ref_r) / ref_r if ref_r else None
        same_mesh = bool(ref_len is not None and mesh_mm is not None and abs(float(mesh_mm) - float(ref_len)) < 1e-9)
        comparisons.append(
            {
                "case_id": case.get("case_id"),
                "frequency_hz": freq,
                "mesh_max_length_mm": mesh_mm,
                "r_ac_mohm": r_value * 1000.0,
                "relative_difference_vs_v014": diff,
                "same_mesh_as_v014": same_mesh,
                "note": "same coarse mesh as V0.1.4"
                if same_mesh
                else "mesh differs from V0.1.4 (mesh-convergence comparison, not exact reproducibility)",
            }
        )

    repro_id = optional_ids[0] if optional_ids else None
    repro_case = by_id.get(repro_id) if repro_id else None
    repro_executed = bool(repro_case and repro_case.get("case_status") not in ("NOT_RUN", "SKIPPED_BUDGET"))
    if not repro_executed:
        skipped_reason = (
            (repro_case or {}).get("skipped_reason")
            if isinstance(repro_case, dict)
            else ("optional case not planned" if repro_id is None else "optional case not executed")
        )
        reproducibility = {
            "case_id": repro_id,
            "performed": False,
            "required": False,
            "passed": None,
            "tolerance_relative": float(repro_tol_rel),
            "note": "Optional same-geometry/same-mesh 100 kHz reproduction was not executed (budget); exact reproducibility vs V0.1.4 is therefore not confirmed. The 100 kHz fine vs V0.1.4 coarse difference is reported as the mesh-change comparison.",
            "skipped_reason": skipped_reason,
        }
        repro_eval = _eval_item(True, False, "optional 100k_coarse_repro not executed; not required for VERIFIED", performed=False)
    else:
        gms = repro_case.get("geometry_mesh_settings") if isinstance(repro_case.get("geometry_mesh_settings"), dict) else {}
        same_geom = gms.get(
            "geometry_signature_matches_reference_v014",
            repro_case.get("geometry_signature_matches_reference_v014"),
        )
        g_mm = _safe_float(gms.get("mesh_max_length_mm"))
        g_el = gms.get("mesh_max_elements")
        ref_mm = _safe_float(reference.get("mesh_max_length_mm")) if isinstance(reference, dict) else None
        ref_el = reference.get("mesh_max_elements") if isinstance(reference, dict) else None
        ref_maxp = reference.get("maximum_passes") if isinstance(reference, dict) else None
        ref_minp = reference.get("minimum_passes") if isinstance(reference, dict) else None
        ref_pct = _safe_float(reference.get("percent_error")) if isinstance(reference, dict) else None
        same_mesh_settings = bool(
            g_mm is not None
            and ref_mm is not None
            and abs(g_mm - ref_mm) < 1e-9
            and isinstance(g_el, int)
            and isinstance(ref_el, int)
            and g_el == ref_el
            and gms.get("maximum_passes") == ref_maxp
            and gms.get("minimum_passes") == ref_minp
            and _safe_float(gms.get("percent_error")) is not None
            and ref_pct is not None
            and abs(float(gms.get("percent_error")) - ref_pct) < 1e-12
        )
        repro_r = _case_r_ac(repro_case)
        rel_repro = abs(repro_r - ref_r) / abs(ref_r) if (repro_r and ref_r and ref_r > 0) else None
        repro_case_tets = _case_mesh_stats(repro_case)
        mesh_stats_identical = bool(repro_case_tets == ref_mesh)
        passed_repro = bool(
            repro_case.get("solved") is True
            and repro_case.get("case_status") == "SOLVED"
            and not (repro_case.get("failed_postchecks") or [])
            and same_geom is True
            and same_mesh_settings
            and rel_repro is not None
            and rel_repro <= repro_tol_rel
        )
        reproducibility = {
            "case_id": repro_id,
            "performed": True,
            "required": True,
            "passed": passed_repro,
            "tolerance_relative": float(repro_tol_rel),
            "case_status": repro_case.get("case_status"),
            "reference_r_ac_mohm": ref_mohm,
            "repro_r_ac_mohm": repro_r * 1000.0 if repro_r is not None else None,
            "relative_difference": (repro_r - ref_r) / ref_r if rel_repro is not None and ref_r else None,
            "abs_relative_difference": rel_repro,
            "same_geometry_signature": same_geom,
            "same_mesh_settings": same_mesh_settings,
            "mesh_stats_identical": mesh_stats_identical,
            "note": "Same geometry signature + same mesh settings as V0.1.4; R_ac relative difference must be <= tolerance.",
        }
        repro_eval = _eval_item(
            passed_repro,
            True,
            f"same_geometry={same_geom}, same_mesh_settings={same_mesh_settings}, abs_rel_diff={rel_repro}",
            performed=True,
        )

    comparison_to_v014 = {
        "reference_r_ac_mohm": ref_mohm,
        "reference_frequency_hz": reference.get("frequency_hz") if isinstance(reference, dict) else None,
        "reference_mesh_max_length_mm": ref_len,
        "reference_mesh_max_elements": reference.get("mesh_max_elements") if isinstance(reference, dict) else None,
        "reference_total_mesh_elements": ref_mesh[0],
        "reference_top_copper_tets": ref_mesh[1],
        "cases": comparisons,
        "explanation": (
            "V0.1.4 100 kHz coarse result (R_ac=2.4163 mOhm scale) is reused read-only. "
            "100k_fine differs from V0.1.4 by mesh refinement, so its R_ac difference is the 100 kHz mesh-convergence change. "
            "Exact same-mesh reproducibility is only checked by the optional 100k_coarse_repro case when executed."
        ),
    }

    # ---- cleanup / solver errors ----
    executed = [c for c in cases if isinstance(c, dict) and c.get("case_status") not in ("NOT_RUN", "SKIPPED_BUDGET")]
    cleanup_problems: list[str] = []
    for case in executed:
        rc = case.get("raw_cleanup")
        if not isinstance(rc, dict):
            cleanup_problems.append(f"{case.get('case_id')}: raw_cleanup missing")
        elif rc.get("removed") is not True or rc.get("status") != "deleted_after_hash_manifest":
            cleanup_problems.append(
                f"{case.get('case_id')}: workdir cleanup {rc.get('status')} removed={rc.get('removed')}"
            )
    if not process_cleanup_ok:
        cleanup_problems.append("final process cleanup not confirmed / leftover AEDT processes")
    remaining_dirs = [str(x) for x in (temp_dirs_remaining or [])]
    if remaining_dirs:
        cleanup_problems.append("temp dirs remaining: " + ", ".join(remaining_dirs))
    cleanup_passed = not cleanup_problems
    solver_error_cases = [str(c.get("case_id")) for c in cases if isinstance(c, dict) and c.get("explicit_solver_error") is True]

    evaluations: dict[str, Any] = {
        "reference_v014_valid": _eval_item(
            ref_valid,
            True,
            f"V0.1.4 read-only 100 kHz coarse reference valid={ref_valid}, R_ac={ref_mohm} mOhm",
            reference_status=reference.get("status") if isinstance(reference, dict) else None,
        ),
        "no_explicit_solver_errors": _eval_item(
            not solver_error_cases,
            True,
            f"cases with explicit solver error messages: {solver_error_cases}",
            cases=solver_error_cases,
        ),
        "required_cases_all_solved": _eval_item(
            (not missing_req) and (not unsolved_req),
            True,
            f"required={required_ids}, missing={missing_req}, unsolved={unsolved_req}",
            required_ids=required_ids,
            missing=missing_req,
            unsolved=unsolved_req,
        ),
        "required_case_postchecks_passed": _eval_item(
            (not unsolved_req) and (not failed_pc),
            True,
            f"failed required postchecks: {failed_pc}",
            failed_postchecks=failed_pc,
        ),
        "energy_posterior_all_passed": _eval_item(
            energy_ok,
            True,
            f"final-pass Energy Error/Delta Energy <= PercentError for all required cases: {energy_entries}",
            per_case=energy_entries,
        ),
        "mesh_refinement_real": _eval_item(
            mesh_refinement_real,
            True,
            {
                "100k": {
                    "coarse_total": pairs["100k"]["coarse"]["total_mesh_elements"],
                    "coarse_tets": pairs["100k"]["coarse"]["top_copper_tets"],
                    "fine_total": pairs["100k"]["fine"]["total_mesh_elements"],
                    "fine_tets": pairs["100k"]["fine"]["top_copper_tets"],
                    "coarse_max_len_mm": pairs["100k"]["coarse"]["mesh_max_length_mm"],
                    "fine_max_len_mm": pairs["100k"]["fine"]["mesh_max_length_mm"],
                },
                "400k": {
                    "coarse_total": pairs["400k"]["coarse"]["total_mesh_elements"],
                    "coarse_tets": pairs["400k"]["coarse"]["top_copper_tets"],
                    "fine_total": pairs["400k"]["fine"]["total_mesh_elements"],
                    "fine_tets": pairs["400k"]["fine"]["top_copper_tets"],
                    "coarse_max_len_mm": pairs["400k"]["coarse"]["mesh_max_length_mm"],
                    "fine_max_len_mm": pairs["400k"]["fine"]["mesh_max_length_mm"],
                },
            },
        ),
        "mesh_convergence_100k": _eval_item(
            pairs["100k"]["passed"],
            True,
            {
                "abs_relative_change": pairs["100k"]["abs_relative_change"],
                "tolerance": mesh_tol_rel,
                "problems": pairs["100k"]["problems"],
            },
        ),
        "mesh_convergence_400k": _eval_item(
            pairs["400k"]["passed"],
            True,
            {
                "abs_relative_change": pairs["400k"]["abs_relative_change"],
                "tolerance": mesh_tol_rel,
                "problems": pairs["400k"]["problems"],
            },
        ),
        "frequency_trend_positive": _eval_item(
            trend_passed,
            True,
            {
                "coarse_ratio_400k_over_100k": ratio_coarse,
                "fine_ratio_400k_over_100k": ratio_fine,
                "criterion": frequency_trend["criterion"],
            },
        ),
        "reproducibility_100k_coarse": repro_eval,
        "process_and_temp_cleanup": _eval_item(
            cleanup_passed,
            True,
            {"problems": cleanup_problems},
        ),
    }
    failed_criteria = [name for name, item in evaluations.items() if item.get("required") and not item.get("passed")]
    passed_criteria = [name for name, item in evaluations.items() if item.get("passed")]
    all_passed = not failed_criteria
    criteria = {
        "thresholds": criteria_thresholds(mesh_tol_rel, repro_tol_rel),
        "evaluations": evaluations,
        "all_passed": all_passed,
        "failed_criteria": failed_criteria,
        "passed_criteria": passed_criteria,
    }

    any_solved = any(isinstance(c, dict) and c.get("solved") is True for c in cases)
    failed_cases = [
        f"{c.get('case_id')}:{c.get('case_status')}"
        for c in cases
        if isinstance(c, dict) and c.get("case_status") in ("FAILED", "TIMEOUT")
    ]
    if not campaign_complete:
        status = STATUS_UNVERIFIED
        status_reason = "Campaign in progress: provisional summary written after a case; remaining planned cases not yet attempted."
    elif not any_solved:
        status = STATUS_FAILED_TOP
        case_details = [
            f"{c.get('case_id')}: {str(c.get('failure_reason') or c.get('skipped_reason') or c.get('case_status'))[:240]}"
            for c in cases
            if isinstance(c, dict)
        ]
        status_reason = (
            "No real Maxwell solve completed (analyze/is_solved/normal completion not achieved); failed cases: "
            + "; ".join(case_details)
        )
    elif solver_error_cases:
        status = STATUS_FAILED_TOP
        status_reason = "Explicit solver error text recorded in cases: " + ", ".join(solver_error_cases)
    elif all_passed:
        status = STATUS_VERIFIED
        status_reason = (
            "All required cases are real solved Maxwell 3D runs; energy posterior, two-level mesh convergence "
            f"(<= {mesh_tol_rel:g} at 100 kHz and 400 kHz), positive 100->400 kHz trend, optional reproduction "
            "(if executed) and process/temp cleanup all passed. Coupon benchmark only; hardware NOT_RELEASED."
        )
    else:
        reasons = []
        if failed_cases:
            reasons.append("failed cases: " + ", ".join(failed_cases))
        reason_bits = []
        for name in failed_criteria:
            ev = evaluations[name]
            reason_bits.append(f"{name} ({ev.get('detail')})")
        status = STATUS_UNVERIFIED
        status_reason = "Real solve result(s) exist, but required validation criteria did not all pass: " + "; ".join(
            (["failed cases: " + ", ".join(failed_cases)] if failed_cases else [])
            + [f"{name}={evaluations[name].get('detail')}" for name in failed_criteria]
        )
    verified = status == STATUS_VERIFIED
    return {
        "status": status,
        "status_reason": status_reason,
        "verified_live_benchmark": verified,
        "verified_live": verified,
        "any_solved": any_solved,
        "failed_cases": failed_cases,
        "mesh_convergence": mesh_convergence,
        "frequency_trend": frequency_trend,
        "reproducibility": reproducibility,
        "comparison_to_v014": comparison_to_v014,
        "criteria": criteria,
    }


# ---------------------------------------------------------------------------
# Campaign summary
# ---------------------------------------------------------------------------
def build_geometry_summary(base_config: Via3DConfig, reference: dict[str, Any]) -> dict[str, Any]:
    plan = base_config.to_geometry_plan()
    sig = geometry_signature(base_config)
    ref_sig = reference.get("geometry_signature_sha256") if isinstance(reference, dict) else None
    return {
        "model_scope": MODEL_SCOPE,
        "description": (
            "Simplified two-layer copper strip + two plated via barrel coupon (NOT a transformer, "
            "no capture pads/antipads/core/dielectric loss). Current enters the top strip x-min face and "
            "leaves the bottom strip x-min face; both x-min faces border the Region x=0 boundary."
        ),
        "stackup_mm": plan["stackup_mm"],
        "via_array": plan["via_array"],
        "material": {
            "name": base_config.copper_material_name,
            "conductivity_s_per_m": base_config.copper_conductivity_s_per_m,
            "relative_permeability_note": "non-magnetic copper assumption; relative permeability not modified by the runner",
        },
        "excitation": {
            "current_field_name": "current_rms_a",
            "amplitude_a": base_config.current_rms_a,
            "applied_amplitude_convention": "peak_phasor_AEDT_assign_current_numeric",
            "r_ac_formula": "R_ac = 2*P_solid/I_peak^2 (time-average loss, peak phasor)",
        },
        "live_region_pad_mm": base_config.live_region_pad_mm(),
        "geometry_signature_sha256": sig,
        "reference_v014_geometry_signature_sha256": ref_sig,
        "matches_reference_v014": (sig == ref_sig) if ref_sig else None,
    }


def build_r_dc_reference(base_config: Via3DConfig) -> dict[str, Any]:
    ref = via_live.compute_reference(base_config)
    ref["skin_depth"] = [
        {
            "frequency_hz": freq,
            "skin_depth_m": math.sqrt(2.0 / (2.0 * math.pi * freq * 4.0e-7 * math.pi * base_config.copper_conductivity_s_per_m)),
            "strip_thickness_over_skin_depth": base_config.top_copper_thickness_m
            / math.sqrt(2.0 / (2.0 * math.pi * freq * 4.0e-7 * math.pi * base_config.copper_conductivity_s_per_m)),
        }
        for freq in (FREQ_BASE_HZ, FREQ_TEST_HZ)
    ]
    return ref


def build_campaign_summary(
    *,
    run_id: str,
    reference: dict[str, Any],
    specs: list[dict[str, Any]],
    cases: list[dict[str, Any]],
    campaign_meta: dict[str, Any],
    checkpoint_meta: dict[str, Any],
    process_cleanup: dict[str, Any],
    temp_dirs_remaining: list[str],
    campaign_complete: bool,
    started_at_utc: str | None,
    finished_at_utc: str | None,
    elapsed_s: float | None,
    memory: dict[str, Any] | None = None,
) -> dict[str, Any]:
    base_config = build_case_config(specs[0])
    mesh_tol = float(campaign_meta.get("mesh_tolerance_rel", MESH_CONVERGENCE_TOL_REL))
    repro_tol = float(campaign_meta.get("repro_tolerance_rel", REPRO_TOL_REL))
    process_ok = bool(process_cleanup.get("cleanup_ok")) and bool(process_cleanup.get("temp_cleanup_ok"))
    evaluation = evaluate_validation(
        reference=reference,
        cases=cases,
        specs=specs,
        mesh_tol_rel=mesh_tol,
        repro_tol_rel=repro_tol,
        process_cleanup_ok=process_ok,
        temp_dirs_remaining=temp_dirs_remaining,
        campaign_complete=campaign_complete,
    )

    executed_with_cleanup = [c for c in cases if isinstance(c, dict) and isinstance(c.get("raw_cleanup"), dict)]
    raw_cleanup_total = {
        "executed_cases_with_cleanup": len(executed_with_cleanup),
        "deleted_file_count": int(sum(int((c.get("raw_cleanup") or {}).get("deleted_file_count", 0)) for c in executed_with_cleanup)),
        "total_bytes_deleted": int(sum(int((c.get("raw_cleanup") or {}).get("total_bytes_deleted", 0)) for c in executed_with_cleanup)),
        "all_removed": bool(executed_with_cleanup) and all((c.get("raw_cleanup") or {}).get("removed") is True for c in executed_with_cleanup),
        "per_case": [
            {
                "case_id": c.get("case_id"),
                "workdir": (c.get("raw_cleanup") or {}).get("workdir"),
                "deleted_file_count": (c.get("raw_cleanup") or {}).get("deleted_file_count"),
                "total_bytes_deleted": (c.get("raw_cleanup") or {}).get("total_bytes_deleted"),
                "removed": (c.get("raw_cleanup") or {}).get("removed"),
                "status": (c.get("raw_cleanup") or {}).get("status"),
            }
            for c in executed_with_cleanup
        ],
    }
    campaign = {
        **campaign_meta,
        "executed_case_count": len([c for c in cases if c.get("case_status") not in ("NOT_RUN", "SKIPPED_BUDGET")]),
        "solved_case_count": len([c for c in cases if c.get("solved") is True]),
        "failed_case_count": len([c for c in cases if c.get("case_status") in ("FAILED", "TIMEOUT")]),
        "skipped_case_count": len([c for c in cases if c.get("case_status") in ("SKIPPED_BUDGET", "NOT_RUN")]),
        "skipped_budget_count": len([c for c in cases if c.get("case_status") == "SKIPPED_BUDGET"]),
        "not_run_count": len([c for c in cases if c.get("case_status") == "NOT_RUN"]),
        "budget_exhausted": any(c.get("case_status") == "SKIPPED_BUDGET" for c in cases),
    }
    summary: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "run_id": run_id,
        "status": evaluation["status"],
        "status_reason": evaluation["status_reason"],
        "verified_live_benchmark": evaluation["verified_live_benchmark"],
        "verified_live": evaluation["verified_live"],
        "is_solver_result": evaluation["any_solved"],
        "has_live_loss_result": evaluation["any_solved"],
        "campaign_complete": bool(campaign_complete),
        "hardware_release_status": HARDWARE_RELEASE_STATUS,
        "source_tier": "L3_MAXWELL_3D_LIVE",
        "solver": "Ansys Maxwell 3D EddyCurrent (PyAEDT) live validation campaign",
        "generated_at_utc": utc_now(),
        "started_at_utc": started_at_utc,
        "finished_at_utc": finished_at_utc,
        "elapsed_s": round(float(elapsed_s), 2) if elapsed_s is not None else None,
        "campaign": campaign,
        "checkpoint_meta": checkpoint_meta,
        "reference_v014": reference,
        "geometry": build_geometry_summary(base_config, reference),
        "r_dc_naive_reference": build_r_dc_reference(base_config),
        "cases": cases,
        "mesh_convergence": evaluation["mesh_convergence"],
        "frequency_trend": evaluation["frequency_trend"],
        "reproducibility": evaluation["reproducibility"],
        "comparison_to_v014": evaluation["comparison_to_v014"],
        "criteria": evaluation["criteria"],
        "process_cleanup": process_cleanup,
        "raw_cleanup_total": raw_cleanup_total,
        "memory": memory if isinstance(memory, dict) else {"gate_enabled": False, "note": "memory snapshot not recorded"},
        "limitations": list(LIMITATIONS),
    }
    return summary


# ---------------------------------------------------------------------------
# Compactness / schema validation
# ---------------------------------------------------------------------------
def _json_text(payload: dict[str, Any], *, indent: int = 2) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=indent, allow_nan=False) + "\n"


def ensure_compact_summary(summary: dict[str, Any], max_bytes: int = MAX_SUMMARY_BYTES) -> dict[str, Any]:
    def _size() -> int:
        return len(_json_text(summary).encode("utf-8"))

    if _size() <= max_bytes - 1500:
        return summary
    summary.setdefault("compactness_adjustments", [])

    for case in summary.get("cases") or []:
        if not isinstance(case, dict):
            continue
        solve = case.get("solve") or {}
        if isinstance(solve.get("aedt_messages_tail"), list) and len(solve["aedt_messages_tail"]) > 3:
            solve["aedt_messages_tail"] = [str(x)[:300] for x in solve["aedt_messages_tail"][-3:]]
            summary["compactness_adjustments"].append(f"{case.get('case_id')}: aedt_messages_tail trimmed to 3")
        if isinstance(case.get("child_log_tail"), list) and len(case["child_log_tail"]) > 8:
            case["child_log_tail"] = [str(x)[:250] for x in case["child_log_tail"][-8:]]
            summary["compactness_adjustments"].append(f"{case.get('case_id')}: child_log_tail trimmed to 8")
        if isinstance(case.get("checkpoints"), list) and len(case["checkpoints"]) > 8:
            case["checkpoints"] = case["checkpoints"][-8:]
            summary["compactness_adjustments"].append(f"{case.get('case_id')}: checkpoints trimmed to 8")
    if _size() <= max_bytes - 1500:
        return summary

    for case in summary.get("cases") or []:
        if not isinstance(case, dict):
            continue
        mc = case.get("mesh_and_convergence") or {}
        if isinstance(mc, dict):
            mc.pop("statistics_raw_text", None)
            mc.pop("convergence_text_tail", None)
            mc.pop("profile_files", None)
        case.pop("child_log_tail", None)
        rc = case.get("raw_cleanup") or {}
        if isinstance(rc, dict):
            rc.pop("deleted_dirs", None)
        post = case.get("postprocess") or {}
        if isinstance(post, dict):
            post.pop("categories", None)
    summary["compactness_adjustments"].append("removed raw mesh/convergence text, child logs, deleted_dirs and postprocess categories")
    if _size() <= max_bytes - 1500:
        return summary

    for case in summary.get("cases") or []:
        if not isinstance(case, dict):
            continue
        case.pop("postprocess", None)
        case.pop("checkpoints", None)
        rex = case.get("raw_extraction") or {}
        if isinstance(rex, dict):
            rex.pop("indexed_loss_table_entries", None)
            rex.pop("notes", None)
            rex.pop("sd_files", None)
        conv = (case.get("mesh_and_convergence") or {}).get("convergence")
        if isinstance(conv, dict):
            conv.pop("passes", None)
    summary["compactness_adjustments"].append("removed per-case postprocess/checkpoints/indexed entries/convergence pass list")
    return summary


def _validate_cleanup_manifest(rc: Any, label: str, problems: list[str], *, require_removed: bool = False) -> None:
    if not isinstance(rc, dict):
        problems.append(f"{label}: raw_cleanup must be an object")
        return
    for field in ("deleted_file_count", "total_bytes_deleted", "deleted_files", "removed", "status"):
        if field not in rc:
            problems.append(f"{label}: raw_cleanup missing {field}")
    files = rc.get("deleted_files")
    if not isinstance(files, list):
        problems.append(f"{label}: raw_cleanup.deleted_files must be a list")
    else:
        if rc.get("deleted_file_count") != len(files):
            problems.append(f"{label}: deleted_file_count != len(deleted_files)")
        total = 0
        for idx, item in enumerate(files):
            if not isinstance(item, dict):
                problems.append(f"{label}: deleted_files[{idx}] is not an object")
                continue
            rel = item.get("relative_path")
            if not isinstance(rel, str) or not rel or "\\" in rel or re.match(r"^[A-Za-z]:", rel) or rel.startswith("/"):
                problems.append(f"{label}: deleted_files[{idx}] invalid relative_path {rel!r}")
            size = item.get("size_bytes")
            sha = item.get("sha256")
            if not isinstance(size, int) or size < 0:
                problems.append(f"{label}: deleted_files[{idx}] invalid size_bytes")
            else:
                total += size
            if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{64}", sha):
                problems.append(f"{label}: deleted_files[{idx}] invalid sha256")
        if rc.get("total_bytes_deleted") != total:
            problems.append(f"{label}: total_bytes_deleted != sum(size_bytes)")
    workdir = rc.get("workdir")
    if isinstance(workdir, str) and (re.match(r"^[A-Za-z]:[\\/]", workdir) or workdir.startswith("\\\\")):
        problems.append(f"{label}: raw_cleanup.workdir must not contain an absolute host path")
    if require_removed and (rc.get("removed") is not True or rc.get("status") != "deleted_after_hash_manifest"):
        problems.append(f"{label}: workdir cleanup not confirmed (removed={rc.get('removed')}, status={rc.get('status')})")


def validate_summary_schema(summary: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    if not isinstance(summary, dict):
        return ["summary must be a JSON object"]
    required_keys = (
        "schema_version",
        "run_id",
        "status",
        "status_reason",
        "verified_live_benchmark",
        "verified_live",
        "hardware_release_status",
        "campaign_complete",
        "campaign",
        "reference_v014",
        "geometry",
        "cases",
        "mesh_convergence",
        "frequency_trend",
        "reproducibility",
        "comparison_to_v014",
        "criteria",
        "process_cleanup",
        "raw_cleanup_total",
        "limitations",
    )
    for key in required_keys:
        if key not in summary:
            problems.append(f"missing required key: {key}")
    if summary.get("schema_version") != SCHEMA_VERSION:
        problems.append(f"schema_version must be {SCHEMA_VERSION!r}")
    status = summary.get("status")
    if status not in (STATUS_VERIFIED, STATUS_UNVERIFIED, STATUS_FAILED_TOP):
        problems.append(f"status must be one of {(STATUS_VERIFIED, STATUS_UNVERIFIED, STATUS_FAILED_TOP)}")
    if summary.get("hardware_release_status") != HARDWARE_RELEASE_STATUS:
        problems.append("hardware_release_status must be NOT_RELEASED")
    complete = summary.get("campaign_complete")
    if not isinstance(complete, bool):
        problems.append("campaign_complete must be a bool")
    if summary.get("verified_live_benchmark") is not (status == STATUS_VERIFIED):
        problems.append("verified_live_benchmark must be true iff status == VERIFIED_LIVE_BENCHMARK")
    if summary.get("verified_live") is not (status == STATUS_VERIFIED):
        problems.append("verified_live must be true iff status == VERIFIED_LIVE_BENCHMARK")

    cases = summary.get("cases")
    if not isinstance(cases, list) or not cases:
        problems.append("cases must be a non-empty list")
        cases = []
    seen_ids: list[Any] = []
    required_cases: list[dict[str, Any]] = []
    for idx, case in enumerate(cases):
        label = f"cases[{idx}]"
        if not isinstance(case, dict):
            problems.append(f"{label} must be an object")
            continue
        case_id = case.get("case_id")
        label = f"case {case_id!r}"
        if not isinstance(case_id, str) or not _CASE_ID_RE.match(case_id):
            problems.append(f"{label}: invalid case_id")
        seen_ids.append(case_id)
        if not isinstance(case.get("frequency_hz"), (int, float)) or float(case["frequency_hz"]) <= 0:
            problems.append(f"{label}: frequency_hz must be positive")
        cs = case.get("case_status")
        if cs not in ("SOLVED", "FAILED", "TIMEOUT", "SKIPPED_BUDGET", "NOT_RUN"):
            problems.append(f"{label}: invalid case_status {cs!r}")
        if not isinstance(case.get("required"), bool):
            problems.append(f"{label}: required must be bool")
        if case.get("required") is True and cs != "NOT_RUN":
            required_cases.append(case)
        if cs == "SOLVED":
            if case.get("solved") is not True:
                problems.append(f"{label}: SOLVED case must have solved=true")
            solve = case.get("solve") if isinstance(case.get("solve"), dict) else {}
            if solve.get("analyze_returned") is not True or solve.get("is_solved") is not True:
                problems.append(f"{label}: SOLVED requires analyze_returned=true and is_solved=true")
            if solve.get("solve_completed") is not True:
                problems.append(f"{label}: SOLVED requires solve_completed=true")
            rows = case.get("results")
            if not isinstance(rows, list) or len(rows) != 1:
                problems.append(f"{label}: SOLVED requires exactly one result row")
            else:
                row = rows[0]
                loss = _safe_float(row.get("raw_solid_loss_w"))
                amp = _safe_float(row.get("amplitude_a"))
                r_ac = _safe_float(row.get("r_ac_equivalent_ohm"))
                if loss is None or loss <= 0:
                    problems.append(f"{label}: raw_solid_loss_w must be finite positive")
                if amp is None or amp <= 0:
                    problems.append(f"{label}: amplitude_a must be finite positive")
                if r_ac is None or r_ac <= 0:
                    problems.append(f"{label}: r_ac_equivalent_ohm must be finite positive")
                if loss is not None and amp is not None and amp > 0 and r_ac is not None:
                    expected = 2.0 * loss / (amp * amp)
                    if abs(expected - r_ac) > 1e-9 * max(1.0, abs(r_ac)):
                        problems.append(f"{label}: r_ac_equivalent_ohm != 2*SolidLoss/I_peak^2")
                if r_ac is not None and _safe_float(row.get("r_ac_mohm")) is not None:
                    if abs(float(row["r_ac_mohm"]) - 1000.0 * r_ac) > 1e-6 * max(1.0, abs(1000.0 * r_ac)):
                        problems.append(f"{label}: r_ac_mohm != 1000*r_ac_equivalent_ohm")
                if _safe_float(case.get("frequency_hz")) is not None and _safe_float(row.get("frequency_hz")) is not None:
                    if abs(float(row["frequency_hz"]) - float(case["frequency_hz"])) > 1e-6 * float(case["frequency_hz"]):
                        problems.append(f"{label}: result frequency != case frequency")
            _validate_cleanup_manifest(case.get("raw_cleanup"), label, problems, require_removed=False)
        elif cs in ("FAILED", "TIMEOUT"):
            if case.get("solved") is True:
                problems.append(f"{label}: {cs} case must not have solved=true")
            if case.get("raw_cleanup") is not None:
                _validate_cleanup_manifest(case.get("raw_cleanup"), label, problems, require_removed=False)
        elif cs == "SKIPPED_BUDGET":
            if case.get("raw_cleanup") is not None:
                _validate_cleanup_manifest(case.get("raw_cleanup"), label, problems, require_removed=False)
    if len(set(seen_ids)) != len(seen_ids):
        problems.append("duplicate case_id entries")

    criteria = summary.get("criteria")
    if not isinstance(criteria, dict):
        problems.append("criteria must be an object")
    else:
        evals = criteria.get("evaluations")
        if not isinstance(evals, dict) or not evals:
            problems.append("criteria.evaluations must be a non-empty object")
        else:
            computed_all = True
            for name, item in evals.items():
                if not isinstance(item, dict) or not isinstance(item.get("passed"), bool) or not isinstance(item.get("required"), bool):
                    problems.append(f"criteria.evaluations[{name!r}] malformed")
                    computed_all = False
                    continue
                if item["required"] and not item["passed"]:
                    computed_all = False
            if criteria.get("all_passed") is not computed_all:
                problems.append("criteria.all_passed != all(required evaluations passed)")
            if status == STATUS_VERIFIED:
                if not computed_all:
                    problems.append("VERIFIED_LIVE_BENCHMARK requires all required criteria passed")
                for name, item in evals.items():
                    if isinstance(item, dict) and item.get("required") and not item.get("passed"):
                        problems.append(f"VERIFIED_LIVE_BENCHMARK with failed required criterion {name!r}")
            elif complete is True and computed_all:
                problems.append("campaign complete and all required criteria passed, but status is not VERIFIED_LIVE_BENCHMARK")

    if status == STATUS_VERIFIED:
        if complete is not True:
            problems.append("VERIFIED requires campaign_complete=true")
        mc = summary.get("mesh_convergence") if isinstance(summary.get("mesh_convergence"), dict) else {}
        if mc.get("all_passed") is not True:
            problems.append("VERIFIED requires mesh_convergence.all_passed=true")
        per_freq = mc.get("per_frequency") if isinstance(mc.get("per_frequency"), dict) else {}
        for freq_label in ("100k", "400k"):
            pair = per_freq.get(freq_label) if isinstance(per_freq.get(freq_label), dict) else {}
            if pair.get("passed") is not True:
                problems.append(f"VERIFIED requires mesh_convergence.per_frequency.{freq_label}.passed=true")
        ft = summary.get("frequency_trend") if isinstance(summary.get("frequency_trend"), dict) else {}
        if ft.get("passed") is not True:
            problems.append("VERIFIED requires frequency_trend.passed=true")
        rep = summary.get("reproducibility") if isinstance(summary.get("reproducibility"), dict) else {}
        if rep.get("performed") is True and rep.get("passed") is not True:
            problems.append("VERIFIED requires executed optional reproducibility case to pass")
        pc = summary.get("process_cleanup") if isinstance(summary.get("process_cleanup"), dict) else {}
        if pc.get("cleanup_ok") is not True or pc.get("temp_cleanup_ok") is not True:
            problems.append("VERIFIED requires process_cleanup cleanup_ok=true and temp_cleanup_ok=true")
        if pc.get("leftover_pids"):
            problems.append("VERIFIED requires no leftover AEDT PIDs")
        rt = summary.get("raw_cleanup_total") if isinstance(summary.get("raw_cleanup_total"), dict) else {}
        if rt.get("all_removed") is not True:
            problems.append("VERIFIED requires raw_cleanup_total.all_removed=true")
        for case in required_cases:
            if case.get("case_status") != "SOLVED":
                problems.append(f"VERIFIED requires required case {case.get('case_id')!r} SOLVED")
                continue
            if case.get("failed_postchecks"):
                problems.append(f"VERIFIED requires no failed postchecks for {case.get('case_id')!r}")
            rc = case.get("raw_cleanup")
            _validate_cleanup_manifest(rc, f"case {case.get('case_id')!r}", problems, require_removed=True)
            ep = ((case.get("postchecks") or {}).get("energy_posterior")) if isinstance(case.get("postchecks"), dict) else None
            if not isinstance(ep, dict) or ep.get("passed") is not True:
                problems.append(f"VERIFIED requires energy_posterior passed for {case.get('case_id')!r}")

    rt = summary.get("raw_cleanup_total")
    if isinstance(rt, dict) and isinstance(cases, list):
        manifests = [c.get("raw_cleanup") for c in cases if isinstance(c, dict) and isinstance(c.get("raw_cleanup"), dict)]
        if rt.get("executed_cases_with_cleanup") != len(manifests):
            problems.append("raw_cleanup_total.executed_cases_with_cleanup != number of per-case cleanup manifests")
        if rt.get("deleted_file_count") != sum(int(m.get("deleted_file_count", 0) or 0) for m in manifests):
            problems.append("raw_cleanup_total.deleted_file_count != sum of per-case manifests")
        if rt.get("total_bytes_deleted") != sum(int(m.get("total_bytes_deleted", 0) or 0) for m in manifests):
            problems.append("raw_cleanup_total.total_bytes_deleted != sum of per-case manifests")
        expected_all_removed = bool(manifests) and all(m.get("removed") is True for m in manifests)
        if rt.get("all_removed") is not expected_all_removed:
            problems.append("raw_cleanup_total.all_removed inconsistent with per-case manifests")
    if "memory" in summary and not isinstance(summary.get("memory"), dict):
        problems.append("memory must be an object when present")
    return problems


# ---------------------------------------------------------------------------
# Markdown rendering
# ---------------------------------------------------------------------------
def _fmt(value: Any, digits: int = 6) -> str:
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        if value == 0.0:
            return "0"
        return f"{value:.{digits}g}"
    return str(value)


def _pct(value: Any, digits: int = 3) -> str:
    number = _safe_float(value)
    if number is None:
        return "—"
    return f"{100.0 * number:+.{digits}f}%"


def render_markdown(summary: dict[str, Any]) -> str:
    lines: list[str] = []
    add = lines.append
    status = summary.get("status")
    campaign = summary.get("campaign") or {}
    ref = summary.get("reference_v014") or {}
    criteria = summary.get("criteria") or {}
    mc = summary.get("mesh_convergence") or {}
    ft = summary.get("frequency_trend") or {}
    repro = summary.get("reproducibility") or {}
    cmp = summary.get("comparison_to_v014") or {}
    cleanup = summary.get("process_cleanup") or {}
    cleanup_total = summary.get("raw_cleanup_total") or {}
    memory = summary.get("memory") if isinstance(summary.get("memory"), dict) else {}
    cases = summary.get("cases") or []
    campaign_label = str(campaign.get("campaign_label") or DEFAULT_CAMPAIGN_LABEL)

    add(f"# Maxwell 3D 2via 双层铜 coupon 验证数据集（{campaign_label}）")
    add("")
    add(f"- 生成时间（UTC）：{summary.get('generated_at_utc')}")
    add(f"- run_id：`{summary.get('run_id')}`；campaign_complete={_fmt(summary.get('campaign_complete'))}")
    resume_meta = campaign.get("resume") if isinstance(campaign.get("resume"), dict) else None
    if resume_meta:
        add(
            f"- 续跑/合并（resume）：source=`{resume_meta.get('resume_from')}` SHA-256 `{resume_meta.get('resume_source_sha256')}`；"
            f"原 run_id=`{resume_meta.get('prior_run_id')}`；复用 case `{resume_meta.get('reused_case_ids')}`；"
            f"本轮补跑 `{resume_meta.get('pending_case_ids')}`；原清理累计 {resume_meta.get('prior_raw_cleanup_total')}。"
        )
        if resume_meta.get("cumulative_elapsed_s") is not None:
            add(
                f"- 续跑耗时：本轮 {_fmt(resume_meta.get('resume_elapsed_s'))} s + 原始 "
                f"{_fmt(resume_meta.get('prior_elapsed_s'))} s = 累计 {_fmt(resume_meta.get('cumulative_elapsed_s'))} s"
            )
    add(f"- **状态：`{status}`** — {summary.get('status_reason')}")
    add(
        f"- `verified_live_benchmark = {_fmt(summary.get('verified_live_benchmark'))}`；"
        f"`hardware_release_status = {summary.get('hardware_release_status')}`"
    )
    add(
        f"- 总耗时 {_fmt(summary.get('elapsed_s'), 5)} s；总预算 {_fmt(campaign.get('total_budget_s'))} s；"
        f"单 case timebox 配置 {_fmt(campaign.get('per_case_timebox_s'))} s；"
        f"已执行 {campaign.get('executed_case_count')} / 求解成功 {campaign.get('solved_case_count')} / 失败 {campaign.get('failed_case_count')} / 跳过 {campaign.get('skipped_case_count')}"
    )
    add("")
    add(
        "> 范围：两层 12×3×0.035 mm 铜条 + 两个电镀过孔桶的简化 coupon（非变压器/绕组/完整 PCB 叠层；无捕获盘、反焊盘、介质损耗、磁芯、温升或粗糙度）。"
        "铜电导率 58 MS/m，非图形 AEDT 2026.1 + PyAEDT 1.9.0；仅 coupon 基准验证，**硬件 NOT_RELEASED**。"
    )
    add("")

    add("## 1. 求解 case 结果")
    add("")
    add("| case | f (kHz) | mesh | max_len (mm) | max_el | 状态 | analyze/is_solved | 总单元 | 铜 tets | passes | 末 pass Energy err / ΔErr | SolidLoss (W) | R_ac (mΩ) | R_ac/R_dc_naive | solve s | elapsed s |")
    add("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for case in cases:
        solve = case.get("solve") or {}
        rows = case.get("results") or []
        row = rows[0] if rows else {}
        mc_case = case.get("mesh_and_convergence") or {}
        stats = mc_case.get("statistics") or {}
        top = ((stats.get("objects") or {}).get("top_copper") or {}) if isinstance(stats.get("objects"), dict) else {}
        ep = ((case.get("postchecks") or {}).get("energy_posterior") or {}) if isinstance(case.get("postchecks"), dict) else {}
        ee = _safe_float(ep.get("energy_error_pct"))
        de = _safe_float(ep.get("delta_energy_pct"))
        energy_txt = "—" if ee is None else f"{ee:g}% / " + ("N/A" if de is None else f"{de:g}%")
        add(
            f"| `{case.get('case_id')}` | {_fmt(case.get('frequency_khz'))} | {case.get('mesh_level')} | "
            f"{_fmt(case.get('mesh_max_length_mm'))} | {_fmt(case.get('mesh_max_elements'))} | **{case.get('case_status')}** | "
            f"{_fmt(solve.get('analyze_returned'))}/{_fmt(solve.get('is_solved'))} | {_fmt(stats.get('total_mesh_elements'))} | "
            f"{_fmt(top.get('num_tets'))} | {len(mc_case.get('adaptive_passes') or [])} | {energy_txt} | "
            f"{_fmt(row.get('raw_solid_loss_w'), 7)} | {_fmt(row.get('r_ac_mohm'), 7)} | {_fmt(row.get('r_ac_over_r_dc_naive'), 5)} | "
            f"{_fmt(solve.get('solve_s'), 5)} | {_fmt(case.get('elapsed_s'), 5)} |"
        )
    add("")
    for case in cases:
        add(f"### `{case.get('case_id')}` ({case.get('frequency_khz')} kHz, {case.get('mesh_level')}, required={_fmt(case.get('required'))})")
        add("")
        if case.get("case_status") in ("SKIPPED_BUDGET", "NOT_RUN"):
            add(f"- 未执行：{_fmt(case.get('skipped_reason'))}")
            add("")
            continue
        solve = case.get("solve") or {}
        gms = case.get("geometry_mesh_settings") or {}
        add(
            f"- 网格设置：mesh_max_length={_fmt(gms.get('mesh_max_length_mm'))} mm, mesh_max_elements={_fmt(gms.get('mesh_max_elements'))}, "
            f"operation=`{_fmt((gms.get('mesh_operation') or {}).get('name'))}` inside_selection={_fmt((gms.get('mesh_operation') or {}).get('inside_selection'))}; "
            f"setup 请求 `{gms.get('setup_props_requested')}`，回读 `{gms.get('setup_props_readback')}`。"
        )
        add(
            f"- analyze_returned={_fmt(solve.get('analyze_returned'))}；is_solved={_fmt(solve.get('is_solved'))}；solve_completed={_fmt(solve.get('solve_completed'))}；"
            f"runner_status={_fmt(solve.get('runner_status'))}；engine mesh geometry signature matches V0.1.4={_fmt(gms.get('geometry_signature_matches_reference_v014'))}；"
            f"child_cleanup_ok={_fmt((case.get('harness') or {}).get('process_cleanup_ok'))}；timed_out={_fmt((case.get('harness') or {}).get('timed_out'))}。"
        )
        if case.get("failure_reason"):
            add(f"- 失败原因：{case.get('failure_reason')}")
        if case.get("failed_postchecks"):
            add(f"- 必需后验失败项：{', '.join(case.get('failed_postchecks') or [])}")
        msgs = solve.get("aedt_messages_tail") or []
        if msgs:
            add("- AEDT messages 尾部：")
            for msg in msgs[-4:]:
                add(f"  - `{str(msg)[:400].replace('`', '')}`")
        else:
            add(f"- AEDT messages：无（messages_error={_fmt(solve.get('messages_error'))}）")
        passes = (case.get("mesh_and_convergence") or {}).get("adaptive_passes") or []
        add(f"- profile adaptive passes：`{passes}`；profile_converged_footnote={_fmt((case.get('mesh_and_convergence') or {}).get('profile_converged_footnote'))}")
        rc = case.get("raw_cleanup") or {}
        if rc:
            add(
                f"- 临时清理：`{rc.get('workdir')}`；status={_fmt(rc.get('status'))}；removed={_fmt(rc.get('removed'))}；"
                f"文件 {rc.get('deleted_file_count')} 个 / {rc.get('total_bytes_deleted')} bytes；逐文件 SHA-256 见 JSON `cases[].raw_cleanup.deleted_files`。"
            )
        add("")

    add("## 2. 网格收敛")
    add("")
    add(f"- 判据：{mc.get('criterion')}；`all_passed={_fmt(mc.get('all_passed'))}`")
    add("")
    add("| 频率 | 粗网格来源 | 粗 R_ac (mΩ) | 粗 总单元/铜 tets | 粗 max_len (mm) | 细网格来源 | 细 R_ac (mΩ) | 细 总单元/铜 tets | 细 max_len (mm) | 带符号变化 | 绝对相对变化 / 容差 | 网格增密 | 结果 |")
    add("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for label in ("100k", "400k"):
        pair = ((mc.get("per_frequency") or {}).get(label) or {})
        coarse = pair.get("coarse") or {}
        fine = pair.get("fine") or {}
        add(
            f"| {label} | {coarse.get('source')} | {_fmt(coarse.get('r_ac_mohm'), 7)} | "
            f"{_fmt(coarse.get('total_mesh_elements'))} / {_fmt(coarse.get('top_copper_tets'))} | {_fmt(coarse.get('mesh_max_length_mm'))} | "
            f"{fine.get('source')} | {_fmt(fine.get('r_ac_mohm'), 7)} | {_fmt(fine.get('total_mesh_elements'))} / {_fmt(fine.get('top_copper_tets'))} | "
            f"{_fmt(fine.get('mesh_max_length_mm'))} | {_pct(pair.get('signed_relative_change_pct'))} | "
            f"{_fmt(pair.get('abs_relative_change'), 5)} / {_fmt(pair.get('tolerance_relative'))} | "
            f"{_fmt(pair.get('mesh_element_increase'))} | **{'PASS' if pair.get('passed') else 'FAIL'}** |"
        )
    add("")

    add("## 3. 频率趋势（100 kHz → 400 kHz）")
    add("")
    add(f"- 判据：{ft.get('criterion')}；`passed={_fmt(ft.get('passed'))}`；direction=`{ft.get('direction')}`")
    add("")
    add("| 网格档 | R_ac 100 kHz (mΩ) | R_ac 400 kHz (mΩ) | 比值 400k/100k | 相对变化 |")
    add("|---|---|---|---|---|")
    for label in ("coarse", "fine"):
        item = ft.get(label) or {}
        add(
            f"| {label} | {_fmt(item.get('r_ac_100k_mohm'), 7)} | {_fmt(item.get('r_ac_400k_mohm'), 7)} | "
            f"{_fmt(item.get('ratio_400k_over_100k'), 6)} | {_pct((item.get('relative_change_400k_vs_100k_pct') or 0.0) / 100.0) if item.get('relative_change_400k_vs_100k_pct') is not None else '—'} |"
        )
    add("")

    add("## 4. 对照 V0.1.4 100 kHz 结果与可复现性")
    add("")
    add(
        f"- V0.1.4 只读参考：status=`{ref.get('status')}`，run_id=`{ref.get('run_id')}`，{_fmt(ref.get('frequency_hz'))} Hz，"
        f"mesh_max_length={_fmt(ref.get('mesh_max_length_mm'))} mm / max_el={_fmt(ref.get('mesh_max_elements'))}，"
        f"SolidLoss={_fmt(ref.get('raw_solid_loss_w'), 7)} W，**R_ac={_fmt(ref.get('r_ac_mohm'), 7)} mΩ**，"
        f"总单元 {_fmt(ref.get('total_mesh_elements'))} / 铜 tets {_fmt(ref.get('top_copper_tets'))}，"
        f"energy err / ΔErr = {_fmt(ref.get('energy_error_pct'))}% / {_fmt(ref.get('delta_energy_pct'))}%。"
    )
    add(f"- 来源 `{ref.get('source_path')}` SHA-256 `{ref.get('source_sha256')}`；几何签名匹配 V0.1.4：{_fmt((summary.get('geometry') or {}).get('matches_reference_v014'))}。")
    add("")
    add("| case | f (kHz) | max_len (mm) | R_ac (mΩ) | 相对 V0.1.4 | 同网格 | 说明 |")
    add("|---|---|---|---|---|---|---|")
    for row in cmp.get("cases") or []:
        add(
            f"| `{row.get('case_id')}` | {_fmt(row.get('frequency_hz') and float(row['frequency_hz']) / 1e3)} | {_fmt(row.get('mesh_max_length_mm'))} | "
            f"{_fmt(row.get('r_ac_mohm'), 7)} | {_pct(row.get('relative_difference_vs_v014'))} | {_fmt(row.get('same_mesh_as_v014'))} | {row.get('note')} |"
        )
    add("")
    if repro.get("performed"):
        add(
            f"- 同几何同网格复现 `{repro.get('case_id')}`：status=`{repro.get('case_status')}`，R_ac={_fmt(repro.get('repro_r_ac_mohm'), 7)} mΩ vs V0.1.4 {_fmt(repro.get('reference_r_ac_mohm'), 7)} mΩ，"
            f"相对差 {_fmt(repro.get('relative_difference'), 6)}（绝对 {_fmt(repro.get('abs_relative_difference'), 6)} / 容差 {_fmt(repro.get('tolerance_relative'))}），"
            f"same_geometry={_fmt(repro.get('same_geometry_signature'))}，same_mesh_settings={_fmt(repro.get('same_mesh_settings'))}，mesh_stats_identical={_fmt(repro.get('mesh_stats_identical'))}，"
            f"**passed={_fmt(repro.get('passed'))}**。"
        )
    else:
        add(f"- 同几何同网格复现（`{repro.get('case_id')}`）未执行：{_fmt(repro.get('skipped_reason'))}。{repro.get('note')}")
    add("")

    add("## 5. 判据清单")
    add("")
    add("| 判据 | 必需 | 通过 | 详情 |")
    add("|---|---|---|---|")
    for name, item in (criteria.get("evaluations") or {}).items():
        detail = item.get("detail")
        if not isinstance(detail, str):
            detail = json.dumps(detail, ensure_ascii=False)
        add(f"| `{name}` | {_fmt(item.get('required'))} | {_fmt(item.get('passed'))} | {detail.replace('|', '/')[:500]} |")
    add("")
    add(f"- `criteria.all_passed = {_fmt(criteria.get('all_passed'))}`；失败判据：{criteria.get('failed_criteria') or '无'}")
    add("")

    add("## 6. 临时文件清理与进程确认")
    add("")
    add("| case | workdir | 文件数 | 字节 | removed | status |")
    add("|---|---|---|---|---|---|")
    for item in cleanup_total.get("per_case") or []:
        add(
            f"| `{item.get('case_id')}` | `{item.get('workdir')}` | {item.get('deleted_file_count')} | "
            f"{item.get('total_bytes_deleted')} | {_fmt(item.get('removed'))} | {item.get('status')} |"
        )
    add("")
    add(
        f"- 合计：文件 {cleanup_total.get('deleted_file_count')} 个，{cleanup_total.get('total_bytes_deleted')} bytes（{_fmt((cleanup_total.get('total_bytes_deleted') or 0) / 1e6, 5)} MB），"
        f"all_removed={_fmt(cleanup_total.get('all_removed'))}；临时工程根 `<TEMP>`（D:\\Temp\\19863\\opencode），"
        f"结束后残留目录 `{cleanup.get('temp_dirs_remaining_after')}`。"
    )
    add(
        f"- 进程快照：campaign 前 `{cleanup.get('pids_before_campaign')}`；最终 `{cleanup.get('pids_after_final')}`；"
        f"新增终止 PID `{cleanup.get('killed_pids')}`；遗留 `{cleanup.get('leftover_pids')}`；"
        f"cleanup_ok={_fmt(cleanup.get('cleanup_ok'))}，temp_cleanup_ok={_fmt(cleanup.get('temp_cleanup_ok'))}。"
    )

    def _mem_txt(item: Any) -> str:
        if not isinstance(item, dict):
            return "—"
        avail = _safe_float(item.get("available_physical_gb"))
        total = _safe_float(item.get("total_physical_gb"))
        if avail is not None and total is not None:
            return f"可用 {avail:.3f} GB / 总 {total:.3f} GB"
        if avail is not None:
            return f"可用 {avail:.3f} GB"
        return "不可用"

    add(
        f"- 内存快照（物理内存 GB）：start={_mem_txt(memory.get('start'))}；end={_mem_txt(memory.get('end'))}；"
        f"memory_gate_gb={_fmt(memory.get('gate_gb'))}；"
        f"stop_after_first_memory_failure={_fmt(memory.get('stop_after_first_memory_failure'))}。"
    )
    for case in cases:
        harness = case.get("harness") if isinstance(case.get("harness"), dict) else {}
        if harness.get("memory_before") or harness.get("memory_after"):
            mf = case.get("memory_failure") if isinstance(case.get("memory_failure"), dict) else None
            extra = f"；memory_failure_tokens={mf.get('tokens')}" if mf else ""
            add(
                f"  - `{case.get('case_id')}`：before={_mem_txt(harness.get('memory_before'))}；"
                f"after={_mem_txt(harness.get('memory_after'))}{extra}"
            )
    early = memory.get("early_stop") if isinstance(memory.get("early_stop"), dict) else None
    if early:
        add(
            f"- **内存失败早停**：case `{early.get('case_id')}` 命中显式内存错误 tokens={early.get('tokens')}；"
            "后续 case 未启动（`--stop-after-first-memory-failure`），保留剩余预算。"
        )
    gate_skips = [g for g in (memory.get("gate_skips") or []) if isinstance(g, dict)]
    if gate_skips:
        add(
            "- **内存门控跳过**："
            + ", ".join(
                f"`{g.get('case_id')}` (available={g.get('available_physical_gb')} GB, gate={g.get('gate_gb')} GB)"
                for g in gate_skips
            )
        )
    add("")

    failed_cases = [c for c in cases if c.get("case_status") in ("FAILED", "TIMEOUT")]
    if failed_cases:
        add("## 7. 失败 case 证据")
        add("")
        for case in failed_cases:
            solve = case.get("solve") or {}
            harness = case.get("harness") if isinstance(case.get("harness"), dict) else {}
            add(f"- `{case.get('case_id')}`：{case.get('case_status')} — {_fmt(case.get('failure_reason'))}")
            add(f"  - runner_error=`{_fmt(solve.get('runner_error'))}` (stage `{_fmt(solve.get('runner_error_stage'))}`)，last_checkpoint=`{_fmt(harness.get('last_checkpoint_stage'))}`，timeout_last_stage=`{_fmt(harness.get('timeout_last_stage'))}`")
            add(
                f"  - 内存快照：before={_mem_txt(harness.get('memory_before'))}；"
                f"after={_mem_txt(harness.get('memory_after'))}"
            )
            for msg in (solve.get("aedt_messages_tail") or [])[-3:]:
                add(f"  - AEDT: `{str(msg)[:300].replace('`', '')}`")
        add("")

    add("## 8. 限制与边界")
    add("")
    for item in summary.get("limitations") or []:
        add(f"- {item}")
    add("")
    return "\n".join(lines) + "\n"


def _display_path_label(path: str | Path) -> str:
    """Repo-relative POSIX path when possible; otherwise only the basename (no absolute host path)."""
    resolved = Path(path).resolve()
    try:
        return resolved.relative_to(ROOT.resolve()).as_posix()
    except ValueError:
        return resolved.name


def prepare_resume_records(
    summary_path: str | Path,
    specs: list[dict[str, Any]],
    reference: dict[str, Any],
) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """Load SOLVED cases from a prior schema-valid summary with strict spec/reference checks."""
    path = Path(summary_path).resolve()
    if not path.is_file():
        raise ValueError(f"resume source summary not found: {path.name}")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ValueError(f"resume source is not valid JSON: {type(exc).__name__}: {exc}") from exc
    problems = validate_summary_schema(raw)
    if problems:
        raise ValueError("resume source summary failed schema validation: " + "; ".join(problems[:5]))
    old_ref = raw.get("reference_v014") if isinstance(raw.get("reference_v014"), dict) else {}
    current_sha = reference.get("source_sha256") if isinstance(reference, dict) else None
    old_sha = old_ref.get("source_sha256")
    if old_ref.get("valid") is not True:
        raise ValueError("resume source reference_v014 is not valid")
    # The reference hash was recorded on the host that ran V0.1.4/V0.1.5
    # (Windows git checkout has CRLF text); Linux git checkouts use LF.  Accept
    # raw or equivalent LF/CRLF hashes of the same read-only JSON source so a
    # resume summary remains portable across hosts.
    ref_sha_variants: set[str] = set()
    if REFERENCE_SUMMARY_PATH.is_file():
        raw_ref = REFERENCE_SUMMARY_PATH.read_bytes()
        lf_ref = raw_ref.replace(b"\r\n", b"\n")
        crlf_ref = lf_ref.replace(b"\n", b"\r\n")
        ref_sha_variants = {
            hashlib.sha256(b).hexdigest() for b in (raw_ref, lf_ref, crlf_ref)
        }
    if current_sha:
        ref_sha_variants.add(str(current_sha))
    if not old_sha or not ref_sha_variants or str(old_sha) not in ref_sha_variants:
        raise ValueError(
            "resume source reference_v014 source_sha256 does not match the current read-only V0.1.4 reference"
        )
    ref_sig = reference.get("geometry_signature_sha256") if isinstance(reference, dict) else None
    old_cases = {
        str(c.get("case_id")): c
        for c in (raw.get("cases") or [])
        if isinstance(c, dict) and c.get("case_id")
    }
    reused: dict[str, dict[str, Any]] = {}
    pending_reasons: dict[str, str] = {}
    for spec in specs:
        cid = spec["case_id"]
        old = old_cases.get(cid)
        if not isinstance(old, dict):
            pending_reasons[cid] = "not present in resume source"
            continue
        if old.get("case_status") != "SOLVED" or old.get("solved") is not True:
            pending_reasons[cid] = f"prior status {old.get('case_status')!r}"
            continue
        if old.get("failed_postchecks"):
            pending_reasons[cid] = "prior SOLVED case had failed postchecks: " + ", ".join(
                str(x) for x in old.get("failed_postchecks") or []
            )
            continue
        param_problems: list[str] = []
        if _safe_float(old.get("frequency_hz")) is None or not math.isclose(
            float(old["frequency_hz"]), float(spec["frequency_hz"]), rel_tol=1e-12, abs_tol=1e-9
        ):
            param_problems.append("frequency_hz mismatch")
        if old.get("mesh_level") != spec["mesh_level"]:
            param_problems.append("mesh_level mismatch")
        if bool(old.get("required")) != bool(spec.get("required")):
            param_problems.append("required flag mismatch")
        if _safe_float(old.get("mesh_max_length_mm")) is None or not math.isclose(
            float(old["mesh_max_length_mm"]), float(spec["mesh_max_length_mm"]), rel_tol=1e-12, abs_tol=1e-12
        ):
            param_problems.append("mesh_max_length_mm mismatch")
        if old.get("mesh_max_elements") != int(spec["mesh_max_elements"]):
            param_problems.append("mesh_max_elements mismatch")
        gms = old.get("geometry_mesh_settings") if isinstance(old.get("geometry_mesh_settings"), dict) else {}
        if not gms:
            param_problems.append("geometry_mesh_settings missing")
        else:
            if _safe_float(gms.get("frequency_hz")) is None or not math.isclose(
                float(gms["frequency_hz"]), float(spec["frequency_hz"]), rel_tol=1e-12, abs_tol=1e-9
            ):
                param_problems.append("recorded frequency_hz mismatch")
            if _safe_float(gms.get("mesh_max_length_mm")) is None or not math.isclose(
                float(gms["mesh_max_length_mm"]), float(spec["mesh_max_length_mm"]), rel_tol=1e-12, abs_tol=1e-12
            ):
                param_problems.append("recorded mesh_max_length_mm mismatch")
            if gms.get("mesh_max_elements") != int(spec["mesh_max_elements"]):
                param_problems.append("recorded mesh_max_elements mismatch")
            if gms.get("maximum_passes") != int(spec.get("maximum_passes", DEFAULT_MAX_PASSES)):
                param_problems.append("maximum_passes mismatch")
            if gms.get("minimum_passes") != int(spec.get("minimum_passes", DEFAULT_MIN_PASSES)):
                param_problems.append("minimum_passes mismatch")
            if _safe_float(gms.get("percent_error")) is None or not math.isclose(
                float(gms["percent_error"]), float(spec.get("percent_error", DEFAULT_PERCENT_ERROR)), rel_tol=1e-12, abs_tol=1e-12
            ):
                param_problems.append("percent_error mismatch")
            if gms.get("aedt_version_requested") != str(spec.get("aedt_version", DEFAULT_AEDT_VERSION)):
                param_problems.append("aedt_version mismatch")
            if _safe_float(gms.get("current_amplitude_a")) is None or not math.isclose(
                float(gms["current_amplitude_a"]), float(spec.get("current_a", DEFAULT_CURRENT_A)), rel_tol=1e-12, abs_tol=1e-12
            ):
                param_problems.append("current amplitude mismatch")
            if gms.get("model_units_readback") != "mm":
                param_problems.append("model_units_readback is not 'mm'")
            if ref_sig and gms.get("geometry_signature_sha256") != ref_sig:
                param_problems.append("geometry signature does not match V0.1.4 reference")
        if old.get("geometry_signature_matches_reference_v014") is not True:
            param_problems.append("geometry_signature_matches_reference_v014 is not true")
        if param_problems:
            raise ValueError(
                f"cannot reuse resume case {cid!r}: " + "; ".join(param_problems)
            )
        reused[cid] = json.loads(json.dumps(old))
    prior_cleanup = raw.get("raw_cleanup_total") if isinstance(raw.get("raw_cleanup_total"), dict) else {}
    meta = {
        "resume_from": _display_path_label(path),
        "resume_source_sha256": via_live.sha256_file(path),
        "prior_run_id": raw.get("run_id"),
        "prior_status": raw.get("status"),
        "prior_elapsed_s": raw.get("elapsed_s"),
        "prior_raw_cleanup_total": {
            "deleted_file_count": prior_cleanup.get("deleted_file_count"),
            "total_bytes_deleted": prior_cleanup.get("total_bytes_deleted"),
            "all_removed": prior_cleanup.get("all_removed"),
        },
        "reused_case_ids": [s["case_id"] for s in specs if s["case_id"] in reused],
        "pending_case_ids": [s["case_id"] for s in specs if s["case_id"] not in reused],
        "pending_reasons": pending_reasons,
    }
    return reused, meta


def write_summary_artifacts(summary: dict[str, Any], outdir: str | Path) -> tuple[Path, Path]:
    outdir = ensure_safe_outdir(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    ensure_compact_summary(summary)
    problems = validate_summary_schema(summary)
    if problems:
        raise ValueError("summary schema validation failed: " + "; ".join(problems))
    json_text = _json_text(summary)
    json_bytes = len(json_text.encode("utf-8"))
    if json_bytes >= MAX_SUMMARY_BYTES:
        raise ValueError(f"summary JSON would be {json_bytes} bytes, above {MAX_SUMMARY_BYTES} bytes")
    md_text = render_markdown(summary)
    json_path = outdir / SUMMARY_JSON_NAME
    md_path = outdir / SUMMARY_MD_NAME
    tmp_json = json_path.with_name(json_path.name + ".tmp")
    tmp_json.write_text(json_text, encoding="utf-8")
    os.replace(tmp_json, json_path)
    tmp_md = md_path.with_name(md_path.name + ".tmp")
    tmp_md.write_text(md_text, encoding="utf-8")
    os.replace(tmp_md, md_path)
    return json_path, md_path


# ---------------------------------------------------------------------------
# Parent campaign orchestration
# ---------------------------------------------------------------------------
def run_validation_parent(
    args: argparse.Namespace,
    *,
    allowed_root: str | Path | None = None,
    snapshot_fn=PROCESS_SNAPSHOT,
    run_managed_child_fn=None,
    memory_snapshot_fn=None,
) -> dict[str, Any]:
    """Run the timeboxed validation campaign, cleanup raw files, write compact artifacts."""
    allowed = Path(allowed_root).resolve() if allowed_root is not None else Path(args.temp_root).resolve()
    outdir = ensure_safe_outdir(args.outdir)
    run_id = args.run_id or default_run_id()
    specs = build_case_specs(args)
    reference = load_reference_v014(REFERENCE_SUMMARY_PATH)
    resumed_cases: dict[str, dict[str, Any]] = {}
    resume_meta: dict[str, Any] | None = None
    resume_from = getattr(args, "resume_from", None)
    if resume_from:
        resume_path = Path(resume_from).resolve()
        if resume_path.parent == outdir:
            raise ValueError("refusing in-place resume: --outdir must differ from the --resume-from source directory")
        resumed_cases, resume_meta = prepare_resume_records(resume_path, specs, reference)
    started_at = utc_now()
    t0 = time.monotonic()
    deadline = t0 + float(args.total_budget_s)
    pids_before = snapshot_fn()
    baseline_temp_dirs = sorted(p.name for p in allowed.glob(f"{WORKDIR_PREFIX}*")) if allowed.exists() else []
    records_by_id: dict[str, dict[str, Any]] = dict(resumed_cases)
    reused_ids = set(resumed_cases)
    planned_skips: dict[str, dict[str, Any]] = {}
    if memory_snapshot_fn is None:
        memory_snapshot_fn = memory_snapshot
    memory_gate_gb = float(getattr(args, "memory_gate_gb", DEFAULT_MEMORY_GATE_GB))
    stop_after_memory = bool(getattr(args, "stop_after_first_memory_failure", False))
    first_required_id = next((s["case_id"] for s in specs if s.get("required")), None)
    memory_log: dict[str, Any] = {
        "gate_gb": memory_gate_gb,
        "gate_enabled": memory_gate_gb > 0.0,
        "stop_after_first_memory_failure": stop_after_memory,
        "start": memory_snapshot_fn(),
        "before_cases": {},
        "after_cases": {},
        "gate_skips": [],
        "early_stop": None,
        "end": None,
        "note": "Physical memory snapshots in GiB; gate/short-circuit decisions are recorded here.",
    }
    early_stop: dict[str, Any] | None = None

    campaign_meta = {
        "total_budget_s": float(args.total_budget_s),
        "per_case_timebox_s": float(args.timebox_s),
        "min_case_budget_s": float(args.min_case_budget_s),
        "optional_min_budget_s": float(args.optional_min_budget_s),
        "cleanup_reserve_s": float(CLEANUP_RESERVE_S),
        "fine_mesh_mm": float(args.fine_mesh_mm),
        "coarse_mesh_mm": float(args.coarse_mesh_mm),
        "fine_max_elements": int(args.fine_max_elements),
        "coarse_max_elements": int(args.coarse_max_elements),
        "aedt_version": str(args.aedt_version),
        "maximum_passes": int(args.max_passes),
        "minimum_passes": int(args.min_passes),
        "percent_error": float(args.percent_error),
        "cores": int(args.cores),
        "current_a": float(args.current_a),
        "mesh_tolerance_rel": float(MESH_CONVERGENCE_TOL_REL),
        "repro_tolerance_rel": float(REPRO_TOL_REL),
        "required_case_ids": [s["case_id"] for s in specs if s.get("required")],
        "optional_case_ids": [s["case_id"] for s in specs if not s.get("required")],
        "campaign_label": str(getattr(args, "campaign_label", DEFAULT_CAMPAIGN_LABEL)),
        "memory_gate_gb": memory_gate_gb,
        "stop_after_first_memory_failure": stop_after_memory,
    }
    if resume_meta is not None:
        campaign_meta["resume"] = resume_meta

    def _checkpoint_meta(*, provisional: bool) -> dict[str, Any]:
        completed = sorted(records_by_id.keys())
        return {
            "provisional": provisional,
            "completed_case_ids": completed,
            "reused_case_ids": sorted(reused_ids),
            "new_case_ids": sorted(set(completed) - reused_ids),
        }

    def _aligned_cases(default_future_status: str, default_future_reason: str) -> list[dict[str, Any]]:
        out = []
        for spec in specs:
            case_id = spec["case_id"]
            record = records_by_id.get(case_id)
            if record is None:
                record = planned_skips.get(case_id)
            if record is None:
                out.append(skipped_case_record(spec, default_future_status, default_future_reason))
            else:
                out.append(record)
        return out

    def _write_provisional() -> None:
        cases_so_far = _aligned_cases("NOT_RUN", "not yet attempted")
        summary_partial = build_campaign_summary(
            run_id=run_id,
            reference=reference,
            specs=specs,
            cases=cases_so_far,
            campaign_meta=campaign_meta,
            checkpoint_meta=_checkpoint_meta(provisional=True),
            process_cleanup={
                "cleanup_ok": True,
                "temp_cleanup_ok": True,
                "leftover_pids": {},
                "note": "provisional summary written before campaign end; final process/temp check happens at campaign end",
            },
            temp_dirs_remaining=[],
            campaign_complete=False,
            started_at_utc=started_at,
            finished_at_utc=None,
            elapsed_s=time.monotonic() - t0,
            memory={**memory_log, "provisional": True},
        )
        try:
            write_summary_artifacts(summary_partial, outdir)
            print(f"[via3d-validation] provisional summary saved ({summary_partial['status']})", flush=True)
        except Exception as exc:  # pragma: no cover - defensive
            print(f"[via3d-validation] WARNING: provisional summary write failed: {exc!r}", flush=True)

    resume_print = ""
    if resume_meta is not None:
        resume_print = (
            f" resume_from={resume_meta.get('resume_from')} reused={resume_meta.get('reused_case_ids')} "
            f"pending={resume_meta.get('pending_case_ids')}"
        )
    print(
        f"[via3d-validation] run_id={run_id} outdir={outdir} budget={args.total_budget_s:g}s case_timebox={args.timebox_s:g}s "
        f"coarse={args.coarse_mesh_mm:g}mm fine={args.fine_mesh_mm:g}mm cores={args.cores} "
        f"memory_gate_gb={memory_gate_gb:g} stop_after_first_memory_failure={stop_after_memory} "
        f"start_memory={memory_log['start'].get('available_physical_gb')}GB{resume_print}",
        flush=True,
    )
    for idx, spec in enumerate(specs):
        case_id = spec["case_id"]
        if case_id in reused_ids:
            reused_case = records_by_id[case_id]
            print(
                f"[via3d-validation] case={case_id} REUSED from resume source: status={reused_case.get('case_status')} "
                "(no AEDT launch)",
                flush=True,
            )
            continue
        remaining = deadline - time.monotonic()
        gate = float(args.min_case_budget_s) if spec.get("required") else max(float(args.min_case_budget_s), float(args.optional_min_budget_s))
        available = remaining - CLEANUP_RESERVE_S
        if available < gate:
            reason = (
                f"skipped: remaining budget {remaining:.1f} s - reserve {CLEANUP_RESERVE_S:g} s = {available:.1f} s "
                f"< gate {gate:g} s"
            )
            records_by_id[case_id] = skipped_case_record(spec, "SKIPPED_BUDGET", reason)
            print(f"[via3d-validation] case={case_id} {reason}", flush=True)
            continue
        memory_before = memory_snapshot_fn()
        memory_log["before_cases"][case_id] = memory_before
        if memory_gate_gb > 0.0 and case_id != first_required_id:
            available_gb = _safe_float(memory_before.get("available_physical_gb"))
            first_record = records_by_id.get(first_required_id) if first_required_id else None
            first_required_solved = bool(
                isinstance(first_record, dict)
                and first_record.get("case_status") == "SOLVED"
                and first_record.get("solved") is True
            )
            if spec.get("required"):
                mem_ok = first_required_solved or (available_gb is not None and available_gb >= memory_gate_gb)
                gate_rule = "required_after_first: first_required_solved OR available_physical_gb >= gate"
            else:
                mem_ok = available_gb is not None and available_gb >= memory_gate_gb
                gate_rule = "optional: available_physical_gb >= gate"
            if not mem_ok:
                available_txt = f"{available_gb:.3f}" if available_gb is not None else "unknown"
                reason = (
                    f"skipped: memory gate {memory_gate_gb:g} GB not met "
                    f"(available={available_txt} GB, first_required_solved={first_required_solved}, rule={gate_rule})"
                )
                planned_skips[case_id] = skipped_case_record(spec, "NOT_RUN", reason)
                memory_log["gate_skips"].append(
                    {
                        "case_id": case_id,
                        "required": bool(spec.get("required")),
                        "available_physical_gb": available_gb,
                        "gate_gb": memory_gate_gb,
                        "first_required_solved": first_required_solved,
                        "rule": gate_rule,
                    }
                )
                print(f"[via3d-validation] case={case_id} {reason}", flush=True)
                continue
        effective = min(float(args.timebox_s), float(available))
        limited = effective < float(args.timebox_s) - 1e-9
        try:
            record = run_one_case(
                spec,
                run_id=run_id,
                allowed_root=allowed,
                reference=reference,
                timebox_s=float(args.timebox_s),
                effective_timebox_s=float(effective),
                timebox_limited_by_budget=limited,
                snapshot_fn=snapshot_fn,
                run_managed_child_fn=run_managed_child_fn,
                memory_before=memory_before,
                memory_after_fn=memory_snapshot_fn,
            )
        except Exception as exc:  # pragma: no cover - defensive harness failure; keep completed cases
            print(f"[via3d-validation] case={case_id} HARNESS ERROR: {type(exc).__name__}: {exc}", flush=True)
            traceback.print_exc()
            skipped = skipped_case_record(spec, "FAILED", f"harness error before/around child: {type(exc).__name__}: {exc}")
            skipped["solved"] = False
            records_by_id[case_id] = skipped
            memory_log["after_cases"][case_id] = memory_snapshot_fn()
        else:
            records_by_id[case_id] = record
            memory_log["after_cases"][case_id] = (record.get("harness") or {}).get("memory_after")
            failure = record.get("memory_failure") if isinstance(record.get("memory_failure"), dict) else detect_memory_failure(record)
            if failure is not None:
                record["memory_failure"] = failure
                if stop_after_memory and early_stop is None:
                    early_stop = {
                        "case_id": case_id,
                        "detected_at_utc": utc_now(),
                        "tokens": list(failure.get("tokens") or []),
                        "aedt_messages_tail": list(failure.get("aedt_messages_tail") or []),
                        "failure_reason": failure.get("failure_reason"),
                    }
                    memory_log["early_stop"] = early_stop
                    campaign_meta["early_stop_case_id"] = case_id
                    reason = (
                        f"not attempted: stopped after explicit memory failure in {case_id} "
                        "(--stop-after-first-memory-failure); remaining AEDT budget preserved"
                    )
                    for later in specs[idx + 1 :]:
                        planned_skips[later["case_id"]] = skipped_case_record(later, "NOT_RUN", reason)
                    print(
                        f"[via3d-validation] STOP after explicit memory failure in case={case_id}: tokens={early_stop['tokens']}",
                        flush=True,
                    )
        _write_provisional()
        if early_stop is not None:
            break

    final_cases = _aligned_cases("SKIPPED_BUDGET", "not executed: campaign budget gate reached before this case")
    final_process = CLEANUP_NEW_AEDT_PROCESSES(
        pids_before,
        wait_first_s=1.0,
        kill_wait_s=10.0,
        snapshot_fn=snapshot_fn,
    )
    memory_log["end"] = memory_snapshot_fn()
    remaining_dirs_all = sorted(p.name for p in allowed.glob(f"{WORKDIR_PREFIX}*")) if allowed.exists() else []
    new_remaining = [name for name in remaining_dirs_all if name not in baseline_temp_dirs]
    process_cleanup = {
        "pids_before_campaign": pids_before,
        "pids_after_final": final_process.get("pids_after"),
        "new_pids_before_kill": final_process.get("new_pids_before_kill"),
        "killed_pids": final_process.get("killed_pids", []),
        "leftover_pids": final_process.get("leftover_pids", {}),
        "cleanup_ok": bool(final_process.get("cleanup_ok", False)),
        "temp_root": "<TEMP>",
        "baseline_temp_dirs": baseline_temp_dirs,
        "temp_dirs_remaining_after": remaining_dirs_all,
        "new_temp_dirs_remaining": new_remaining,
        "temp_cleanup_ok": not new_remaining,
    }
    finished_at = utc_now()
    elapsed = time.monotonic() - t0
    if resume_meta is not None:
        updated_resume = dict(resume_meta)
        updated_resume["resume_elapsed_s"] = round(elapsed, 2)
        if isinstance(resume_meta.get("prior_elapsed_s"), (int, float)):
            updated_resume["cumulative_elapsed_s"] = round(float(resume_meta["prior_elapsed_s"]) + elapsed, 2)
        campaign_meta["resume"] = updated_resume
    summary = build_campaign_summary(
        run_id=run_id,
        reference=reference,
        specs=specs,
        cases=final_cases,
        campaign_meta=campaign_meta,
        checkpoint_meta=_checkpoint_meta(provisional=False),
        process_cleanup=process_cleanup,
        temp_dirs_remaining=new_remaining,
        campaign_complete=True,
        started_at_utc=started_at,
        finished_at_utc=finished_at,
        elapsed_s=elapsed,
        memory=memory_log,
    )
    json_path, md_path = write_summary_artifacts(summary, outdir)
    print(
        f"[via3d-validation] FINAL status={summary['status']} json={json_path} ({json_path.stat().st_size} bytes) md={md_path}",
        flush=True,
    )
    print(
        f"[via3d-validation] cleanup files={summary['raw_cleanup_total']['deleted_file_count']} "
        f"bytes={summary['raw_cleanup_total']['total_bytes_deleted']} leftover_pids={process_cleanup['leftover_pids']} "
        f"temp_dirs_remaining={process_cleanup['temp_dirs_remaining_after']}",
        flush=True,
    )
    return summary


# ---------------------------------------------------------------------------
# Dry-run payload
# ---------------------------------------------------------------------------
def build_dry_run_payload(
    args: argparse.Namespace,
    run_id: str,
    specs: list[dict[str, Any]],
    reference: dict[str, Any],
) -> dict[str, Any]:
    planned = []
    for spec in specs:
        config = build_case_config(spec)
        planned.append(
            {
                "case_id": spec["case_id"],
                "frequency_hz": float(spec["frequency_hz"]),
                "mesh_level": spec["mesh_level"],
                "required": bool(spec["required"]),
                "purpose": spec["purpose"],
                "mesh_max_length_mm": float(spec["mesh_max_length_mm"]),
                "mesh_max_elements": int(spec["mesh_max_elements"]),
                "config": config.to_dict(),
            }
        )
    coarse_cfg = build_case_config(specs[0])
    return {
        "schema_version": DRY_RUN_SCHEMA_VERSION,
        "status": "UNVERIFIED_DRY_RUN_NOT_EXECUTED",
        "executed": False,
        "solve_executed": False,
        "verified_live": False,
        "verified_live_benchmark": False,
        "is_solver_result": False,
        "hardware_release_status": HARDWARE_RELEASE_STATUS,
        "generated_at_utc": utc_now(),
        "run_id": run_id,
        "note": (
            "Dry run only: no ansys.aedt.core import, no AEDT session, no model build, no solve, no temp directory "
            "or artifact writes. Pass --execute for the timeboxed live validation campaign."
        ),
        "total_budget_s": float(args.total_budget_s),
        "per_case_timebox_s": float(args.timebox_s),
        "min_case_budget_s": float(args.min_case_budget_s),
        "optional_min_budget_s": float(args.optional_min_budget_s),
        "coarse_mesh_mm": float(args.coarse_mesh_mm),
        "fine_mesh_mm": float(args.fine_mesh_mm),
        "cores": int(args.cores),
        "memory_gate_gb": float(getattr(args, "memory_gate_gb", DEFAULT_MEMORY_GATE_GB)),
        "stop_after_first_memory_failure": bool(getattr(args, "stop_after_first_memory_failure", False)),
        "campaign_label": str(getattr(args, "campaign_label", DEFAULT_CAMPAIGN_LABEL)),
        "resume_from": _display_path_label(args.resume_from) if getattr(args, "resume_from", None) else None,
        "geometry_plan": coarse_cfg.to_geometry_plan(),
        "cases_planned": planned,
        "reference_v014": reference,
        "criteria": criteria_thresholds(),
        "artifact_outputs": [SUMMARY_JSON_NAME, SUMMARY_MD_NAME],
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python scripts/run_maxwell_via_validation.py",
        description="Maxwell 3D EddyCurrent 2via coupon validation campaign (dry-run by default; --execute opt-in).",
    )
    parser.add_argument("--execute", action="store_true", help="Opt in to the real timeboxed non-graphical AEDT validation campaign (default: dry-run only)")
    parser.add_argument("--timebox-s", type=float, default=DEFAULT_TIMEBOX_S, help="Per-case wall-clock timebox in seconds (default 600)")
    parser.add_argument("--total-budget-s", type=float, default=DEFAULT_TOTAL_BUDGET_S, help="Total campaign wall-clock budget in seconds (default 1200)")
    parser.add_argument("--min-case-budget-s", type=float, default=DEFAULT_MIN_CASE_BUDGET_S, help="Minimum remaining budget required to start a required case")
    parser.add_argument("--optional-min-budget-s", type=float, default=DEFAULT_OPTIONAL_MIN_BUDGET_S, help="Minimum remaining budget required to start the optional 100k_coarse_repro case")
    parser.add_argument("--temp-root", default=str(DEFAULT_TEMP_ROOT), help="Allowed temp root (default D:\\Temp\\19863\\opencode)")
    parser.add_argument("--outdir", default=str(DEFAULT_ARTIFACT_DIR), help="Compact artifact directory (default artifacts/maxwell_via3d_validation)")
    parser.add_argument("--run-id", default=None, help="Optional run id used in workdir names")
    parser.add_argument(
        "--resume-from",
        default=None,
        help=(
            "Optional prior schema-valid validation summary JSON to resume/merge read-only: SOLVED cases are reused, "
            "missing/failed/skipped cases are attempted under this run's budget. Output --outdir must differ from the source directory."
        ),
    )
    parser.add_argument("--aedt-version", default=DEFAULT_AEDT_VERSION, help="AEDT version string (default 2026.1)")
    parser.add_argument("--coarse-mesh-mm", type=float, default=DEFAULT_COARSE_MESH_MM, help="Coarse mesh max edge length inside copper in mm (default 0.2, same as V0.1.4)")
    parser.add_argument("--fine-mesh-mm", type=float, default=DEFAULT_FINE_MESH_MM, help="Fine mesh max edge length inside copper in mm (default 0.15, must be < coarse)")
    parser.add_argument("--coarse-max-elements", type=int, default=DEFAULT_COARSE_MAX_ELEMENTS, help="Coarse mesh maximum_elements (default 150000, same as V0.1.4)")
    parser.add_argument("--fine-max-elements", type=int, default=DEFAULT_FINE_MAX_ELEMENTS, help="Fine mesh maximum_elements (default 300000)")
    parser.add_argument("--max-passes", type=int, default=DEFAULT_MAX_PASSES)
    parser.add_argument("--min-passes", type=int, default=DEFAULT_MIN_PASSES)
    parser.add_argument("--percent-error", type=float, default=DEFAULT_PERCENT_ERROR)
    parser.add_argument("--cores", type=int, default=DEFAULT_CORES)
    parser.add_argument("--current-a", type=float, default=DEFAULT_CURRENT_A, help="AEDT assign_current amplitude in A (peak phasor; default 1.0)")
    parser.add_argument(
        "--stop-after-first-memory-failure",
        action="store_true",
        help=(
            "Stop after the first case whose AEDT messages contain Process '3dedy' terminated abnormally "
            "or Memory allocation error; remaining cases are recorded NOT_RUN. Default: disabled."
        ),
    )
    parser.add_argument(
        "--memory-gate-gb",
        type=float,
        default=DEFAULT_MEMORY_GATE_GB,
        help=(
            "Available-physical-memory gate in GB (default 0 = disabled). The first required case is always attempted; "
            "later required cases need the first required case SOLVED or available >= gate; optional cases need available >= gate."
        ),
    )
    parser.add_argument(
        "--campaign-label",
        default=DEFAULT_CAMPAIGN_LABEL,
        help="Campaign label used in the Markdown title and campaign metadata (default V0.1.5)",
    )
    parser.add_argument("--_case-child", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--workdir", default=None, help=argparse.SUPPRESS)
    parser.add_argument("--case-spec", default=None, help=argparse.SUPPRESS)
    return parser


def _validate_campaign_args(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    for name in ("timebox_s", "total_budget_s"):
        value = float(getattr(args, name))
        if not math.isfinite(value) or value <= 0.0:
            parser.error(f"--{name.replace('_', '-')} must be finite and > 0")
    for name in ("min_case_budget_s", "optional_min_budget_s"):
        value = float(getattr(args, name))
        if not math.isfinite(value) or value < 0.0:
            parser.error(f"--{name.replace('_', '-')} must be finite and >= 0")
    for name in ("coarse_mesh_mm", "fine_mesh_mm"):
        value = float(getattr(args, name))
        if not math.isfinite(value) or value <= 0.0:
            parser.error(f"--{name.replace('_', '-')} must be finite and > 0")
    if not float(args.fine_mesh_mm) < float(args.coarse_mesh_mm):
        parser.error("--fine-mesh-mm must be strictly smaller than --coarse-mesh-mm (real mesh refinement)")
    for name in ("coarse_max_elements", "fine_max_elements", "max_passes", "min_passes", "cores"):
        if int(getattr(args, name)) < 1:
            parser.error(f"--{name.replace('_', '-')} must be >= 1")
    if int(args.min_passes) > int(args.max_passes):
        parser.error("--min-passes must be <= --max-passes")
    if not (math.isfinite(float(args.percent_error)) and 0.0 < float(args.percent_error) <= 50.0):
        parser.error("--percent-error must be in (0, 50]")
    if not (math.isfinite(float(args.current_a)) and float(args.current_a) > 0.0):
        parser.error("--current-a must be finite and > 0")
    if not (math.isfinite(float(args.memory_gate_gb)) and float(args.memory_gate_gb) >= 0.0):
        parser.error("--memory-gate-gb must be finite and >= 0")
    if not isinstance(args.campaign_label, str) or not args.campaign_label.strip() or len(args.campaign_label) > 60:
        parser.error("--campaign-label must be a non-empty string <= 60 chars")
    if not isinstance(args.aedt_version, str) or not re.fullmatch(r"\d{4}\.\d", args.aedt_version):
        parser.error("--aedt-version must look like '2026.1'")
    if args.run_id is not None and not _RUN_ID_RE.match(str(args.run_id)):
        parser.error(f"--run-id must match {_RUN_ID_RE.pattern}")
    try:
        resolve_validation_workdir(None, args.run_id or "dryrun", "400k_coarse", allowed_root=args.temp_root)
        ensure_safe_outdir(args.outdir)
    except ValueError as exc:
        parser.error(str(exc))
    if getattr(args, "resume_from", None):
        try:
            resume_path = Path(args.resume_from).resolve()
            out_path = Path(args.outdir).resolve()
        except OSError as exc:
            parser.error(f"invalid --resume-from path: {exc}")
        if not resume_path.is_file():
            parser.error(f"--resume-from summary not found: {resume_path}")
        if resume_path.parent == out_path:
            parser.error("--resume-from source directory must differ from --outdir (refusing in-place overwrite)")


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args._case_child:
        if not args.execute:
            parser.error("--_case-child requires --execute")
        if not args.workdir or not args.case_spec or not args.run_id:
            parser.error("--_case-child requires --workdir, --case-spec and --run-id")
        try:
            return run_case_child(args)
        except Exception as exc:
            print(f"validation case child harness error: {type(exc).__name__}: {exc}", file=sys.stderr)
            traceback.print_exc()
            return 2

    _validate_campaign_args(parser, args)
    run_id = args.run_id or default_run_id()
    if not args.execute:
        specs = build_case_specs(args)
        reference = load_reference_v014(REFERENCE_SUMMARY_PATH)
        payload = build_dry_run_payload(args, run_id, specs, reference)
        print(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False))
        return 0

    try:
        summary = run_validation_parent(args)
    except ValueError as exc:
        parser.error(str(exc))
    except Exception as exc:  # pragma: no cover - defensive harness failure
        print(f"via3d validation harness error: {type(exc).__name__}: {exc}", file=sys.stderr)
        traceback.print_exc()
        return 2
    return 0 if summary.get("status") in (STATUS_VERIFIED, STATUS_UNVERIFIED) else 1


if __name__ == "__main__":
    raise SystemExit(main())
