#!/usr/bin/env python
"""Maxwell 3D EddyCurrent 2via coupon LOW-FREQUENCY / quasi-DC anchor (V0.1.7, opt-in).

Purpose
-------
V0.1.6 closed the 100/400 kHz mesh-convergence gap of the simplified 2via coupon but
still lacked a low-frequency / DC anchor.  This script attempts ONE managed,
non-graphical Maxwell 3D EddyCurrent solve at **100 Hz** on the same coupon geometry
and the same coarse mesh as V0.1.4 (0.20 mm max edge inside copper, 150,000 max
elements, 12 max passes / 1 min pass / 1 % energy criterion, cores=2) to obtain a
quasi-DC anchor ``R_ac(100 Hz) = 2*P_solid/I_peak^2``.  If the 100 Hz solve succeeds
and the total wall-clock budget (strictly <= 700 s) and available memory permit, a
second serial setup at **1 kHz** on the same mesh is attempted; if 100 Hz fails the
run stops and records the failure without retry.

Default behaviour (without ``--execute``)
-----------------------------------------
Validate the SI configuration, build the planned case list / dry-run JSON document
and print it to stdout.  It never imports ``ansys.aedt.core``, never creates a
working directory or artifact and never launches AEDT.

``--execute``
-------------
Parent/child subprocess harness (same design as V0.1.4/V0.1.5/V0.1.6):

* each case runs in its own empty temp dir
  ``D:\\Temp\\19863\\opencode\\maxwell_via_lowfreq_tmp_<run_id>_<case_id>``;
* a real wall-clock timebox is enforced on the child; on timeout the child tree and
  only newly spawned ``ansysedt.exe`` / ``MAXWELLCOMENGINE.exe`` / ``3dedy.exe``
  PIDs are killed (never pre-existing processes);
* raw ``.aedt`` / ``.aedtresults`` files stay only in the temp dir; after the case
  every file is hashed (relative path, size, SHA-256) into a sanitized cleanup
  manifest and the temp dir is deleted;
* only compact ``via3d_lowfreq_summary.json`` (< 300 KB) and
  ``via3d_lowfreq_summary.md`` are written to
  ``artifacts/maxwell_via3d_lowfreq_v017/``.

Status vocabulary (strict)
--------------------------
* ``UNVERIFIED_LIVE`` - the required 100 Hz case is a real completed solve
  (``analyze`` returned True, ``is_solved`` True, normal completion, adaptive-pass
  energy posterior, mesh statistics and raw ``.sd`` SolidLoss captured, finite
  R_ac) and optional 1 kHz either solved or was skipped/failed without affecting
  the required case.  Required post-check failures (including physics comparison
  criteria) are listed in ``failed_postchecks`` and in ``status_reason``.
  It is NEVER ``VERIFIED_LIVE``: a low-frequency EddyCurrent point is NOT a DC
  Conduction solve, is NOT a certified R_dc, and has no multi-level mesh
  convergence or terminal KCL/power-balance postprocessing.
* ``FAILED`` - the required 100 Hz attempt failed (launch/build/solve/timebox/
  memory error or explicit solver error text).  Optional 1 kHz failures alone do
  not turn a solved 100 Hz anchor into FAILED; they are recorded per case.
* ``UNVERIFIED_DRY_RUN_NOT_EXECUTED`` - dry-run JSON only, nothing executed.

The new V0.1.7 artifact is isolated: old V0.1.4/V0.1.5/V0.1.6 summaries are read
only (SHA-256 before/after recorded) and their statuses are never modified.
Hardware remains ``NOT_RELEASED``.

CLI
---
``python scripts/run_maxwell_via_lowfreq_v017.py``
    dry-run JSON to stdout (no writes, no AEDT).
``python scripts/run_maxwell_via_lowfreq_v017.py --execute``
    one budgeted live low-frequency attempt (100 Hz, optional 1 kHz).
``python scripts/run_maxwell_via_lowfreq_v017.py --validate-only <summary.json>``
    independent read-only consistency validator for an existing summary.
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
import signal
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

from planarmag.analytical.conductor import skin_depth  # noqa: E402
from planarmag.solvers.maxwell.via3d_runner import (  # noqa: E402
    HARDWARE_RELEASE_STATUS,
    MODEL_SCOPE,
    RESULT_FILENAME as RUNNER_RESULT_FILENAME,
    STATUS_UNVERIFIED_LIVE as RUNNER_STATUS_UNVERIFIED_LIVE,
    Via3DConfig,
    run_via3d_simulation,
)
from planarmag.solvers.maxwell.via_anchor_plan import (  # noqa: E402
    ViaAnchorPlanConfig,
    ladder_dc_references,
    naive_dc_reference,
)


def _load_script_module(module_name: str, filename: str) -> Any:
    path = ROOT / "scripts" / filename
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


# Reuse the already-tested V0.1.5/V0.1.6 helpers read-only (never launched here).
via_validation = _load_script_module("pmdos_run_maxwell_via_validation", "run_maxwell_via_validation.py")
via_live = via_validation.via_live

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
SCHEMA_VERSION = "maxwell_via3d_lowfreq_v017_v1"
DRY_RUN_SCHEMA_VERSION = "maxwell_via3d_lowfreq_v017_dry_run_v1"
VALIDATOR_SCHEMA_VERSION = "maxwell_via3d_lowfreq_v017_validator_v1"
CHECKPOINT_SCHEMA_VERSION = "maxwell_via3d_lowfreq_v017_checkpoint_v1"
CAMPAIGN_LABEL = "V0.1.7"

DEFAULT_TEMP_ROOT = Path(r"D:\Temp\19863\opencode")
WORKDIR_PREFIX = "maxwell_via_lowfreq_tmp_"
DEFAULT_ARTIFACT_DIR = ROOT / "artifacts" / "maxwell_via3d_lowfreq_v017"
SUMMARY_JSON_NAME = "via3d_lowfreq_summary.json"
SUMMARY_MD_NAME = "via3d_lowfreq_summary.md"
MAX_SUMMARY_BYTES = 300 * 1024

STATUS_UNVERIFIED_LIVE = "UNVERIFIED_LIVE"
STATUS_FAILED = "FAILED"
STATUS_DRY_RUN = "UNVERIFIED_DRY_RUN"
STATUS_DRY_RUN_PLAN = "UNVERIFIED_DRY_RUN_NOT_EXECUTED"

DEFAULT_FREQ_HZ = 100.0
DEFAULT_OPTIONAL_FREQ_HZ = 1000.0
LOWFREQ_MIN_HZ = 1.0
LOWFREQ_MAX_HZ = 5000.0
DEFAULT_TOTAL_BUDGET_S = 700.0
HARD_BUDGET_CAP_S = 700.0
DEFAULT_CASE_TIMEBOX_S = 600.0
CLEANUP_RESERVE_S = 10.0
DEFAULT_OPTIONAL_MIN_BUDGET_S = 220.0
DEFAULT_MEMORY_GATE_GB = 4.0
DEFAULT_AEDT_VERSION = "2026.1"
DEFAULT_MESH_MAX_LENGTH_MM = 0.2
DEFAULT_MESH_MAX_ELEMENTS = 150_000
DEFAULT_MAX_PASSES = 12
DEFAULT_MIN_PASSES = 1
DEFAULT_PERCENT_ERROR = 1.0
DEFAULT_CORES = 2
DEFAULT_CURRENT_A = 1.0

REQUIRED_CASE_ID = "100hz_coarse"
OPTIONAL_CASE_ID = "1khz_coarse_optional"

PROCESS_NAMES = ("ansysedt.exe", "MAXWELLCOMENGINE.exe", "3dedy.exe", "3dedy")
ERROR_MESSAGE_TOKENS = tuple(via_validation.ERROR_MESSAGE_TOKENS)
MEMORY_FAILURE_TOKENS = tuple(via_validation.MEMORY_FAILURE_TOKENS)

LOWFREQ_PLAUSIBILITY_BAND_REL = 0.05  # +/-5 % vs 1-D naive and 1-D ladder references
ALLOWED_CASE_STATUSES = ("SOLVED", "FAILED", "TIMEOUT", "NOT_RUN", "SKIPPED_BUDGET", "SKIPPED_MEMORY", "NOT_PLANNED")

OLD_SUMMARY_RELPATHS = (
    "artifacts/maxwell_via3d/via3d_live_summary.json",
    "artifacts/maxwell_via3d_validation/via3d_validation_summary.json",
    "artifacts/maxwell_via3d_validation_v016/via3d_validation_summary.json",
    "artifacts/maxwell_via3d_validation_v016_complete/via3d_validation_summary.json",
    "artifacts/maxwell_via_anchor_plan_v016.json",
)
PROTECTED_OLD_DIRS = (
    ROOT / "artifacts" / "maxwell_via3d",
    ROOT / "artifacts" / "maxwell_via3d_validation",
    ROOT / "artifacts" / "maxwell_via3d_validation_v016",
    ROOT / "artifacts" / "maxwell_via3d_validation_v016_complete",
    ROOT / "artifacts" / "validation",
)
V014_RELPATH = "artifacts/maxwell_via3d/via3d_live_summary.json"
V016_COMPLETE_RELPATH = "artifacts/maxwell_via3d_validation_v016_complete/via3d_validation_summary.json"
ANCHOR_PLAN_RELPATH = "artifacts/maxwell_via_anchor_plan_v016.json"

_RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
_CASE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

PROCESS_SNAPSHOT = None  # assigned after process_snapshot definition
MEMORY_SNAPSHOT = None  # assigned after memory_snapshot definition
RUN_MANAGED_CHILD = None  # assigned after run_managed_child definition


# ---------------------------------------------------------------------------
# Small utilities
# ---------------------------------------------------------------------------
def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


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


def _truncate_text(text: str | None, max_chars: int) -> str | None:
    if not text:
        return text
    if len(text) <= max_chars:
        return text
    return "...<truncated>...\n" + text[-max_chars:]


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


def _sanitize_text(
    value: Any,
    workdir: str | Path | None = None,
    allowed_root: str | Path | None = DEFAULT_TEMP_ROOT,
) -> Any:
    if not isinstance(value, str):
        return value
    return via_validation.sanitize_host_paths(value, workdir=workdir, allowed_root=allowed_root)


def _sanitize_list(
    values: Any,
    workdir: str | Path | None = None,
    allowed_root: str | Path | None = DEFAULT_TEMP_ROOT,
) -> list[str]:
    return [str(_sanitize_text(str(v), workdir, allowed_root)) for v in (values or [])]


def _sanitize_workdir_token(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", str(value))


def default_run_id() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + f"_{os.getpid()}"


def hz_to_aedt_string(freq_hz: float) -> str:
    return via_validation.hz_to_aedt_string(freq_hz)


def memory_snapshot() -> dict[str, Any]:
    return via_validation.memory_snapshot()


# ---------------------------------------------------------------------------
# Process snapshot / managed cleanup (ansysedt, MAXWELLCOMENGINE, 3dedy)
# ---------------------------------------------------------------------------
def list_process_pids(image_name: str) -> list[int]:
    try:
        completed = subprocess.run(
            ["tasklist", "/FI", f"IMAGENAME eq {image_name}", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            timeout=15,
        )
    except Exception:
        return []
    pids: list[int] = []
    for line in completed.stdout.splitlines():
        parts = [part.strip().strip('"') for part in line.split('","')]
        if len(parts) >= 2 and parts[0].lower() == image_name.lower():
            try:
                pids.append(int(parts[1]))
            except ValueError:
                pass
    return sorted(set(pids))


def process_snapshot() -> dict[str, list[int]]:
    return {name: list_process_pids(name) for name in PROCESS_NAMES}


def _new_pids(after: dict[str, list[int]], before: dict[str, list[int]]) -> dict[str, list[int]]:
    out: dict[str, list[int]] = {}
    for name in PROCESS_NAMES:
        prior = set(int(pid) for pid in before.get(name, []))
        fresh = [int(pid) for pid in after.get(name, []) if int(pid) not in prior]
        if fresh:
            out[name] = sorted(set(fresh))
    return out


def _kill_pid_tree(pid: int, *, tree: bool = True) -> dict[str, Any]:
    if os.name != "nt":
        # POSIX fallback for offline tests/CI; real AEDT campaigns run on Windows.
        try:
            os.kill(int(pid), signal.SIGKILL)
            return {"pid": int(pid), "returncode": 0, "stdout_tail": "", "stderr_tail": "", "signal": "SIGKILL"}
        except Exception as exc:
            return {"pid": int(pid), "error": f"{type(exc).__name__}: {exc}"}
    cmd = ["taskkill", "/PID", str(int(pid)), "/F"]
    if tree:
        cmd.insert(3, "/T")
    try:
        cp = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
        return {"pid": int(pid), "returncode": int(cp.returncode), "stdout_tail": cp.stdout[-300:], "stderr_tail": cp.stderr[-300:]}
    except Exception as exc:
        return {"pid": int(pid), "error": f"{type(exc).__name__}: {exc}"}


def cleanup_new_aedt_processes(
    pids_before: dict[str, list[int]],
    *,
    wait_first_s: float = 20.0,
    kill_wait_s: float = 10.0,
    snapshot_fn=process_snapshot,
) -> dict[str, Any]:
    """Wait for child-launched AEDT engines; kill only PIDs absent from ``pids_before``."""
    deadline = time.monotonic() + max(0.0, float(wait_first_s))
    pending = _new_pids(snapshot_fn(), pids_before)
    while pending and time.monotonic() < deadline:
        time.sleep(0.5)
        pending = _new_pids(snapshot_fn(), pids_before)
    before_kill = _new_pids(snapshot_fn(), pids_before)
    killed: list[dict[str, Any]] = []
    for name, pids in before_kill.items():
        for pid in pids:
            killed.append({"image": name, **_kill_pid_tree(pid, tree=True)})
    if killed:
        deadline = time.monotonic() + max(0.0, float(kill_wait_s))
        while any(_new_pids(snapshot_fn(), pids_before).values()) and time.monotonic() < deadline:
            time.sleep(0.5)
    after = snapshot_fn()
    leftover = _new_pids(after, pids_before)
    return {
        "pids_after": after,
        "new_pids_before_kill": before_kill,
        "killed_pids": killed,
        "leftover_pids": leftover,
        "cleanup_ok": not any(leftover.values()),
    }


def is_safe_workdir(
    path: str | Path,
    *,
    allowed_root: str | Path = DEFAULT_TEMP_ROOT,
    prefix: str = WORKDIR_PREFIX,
) -> bool:
    return via_live.is_safe_workdir(path, allowed_root=allowed_root, prefix=prefix)


def resolve_workdir(
    workdir_arg: str | Path | None,
    run_id: str,
    case_id: str,
    *,
    allowed_root: str | Path = DEFAULT_TEMP_ROOT,
) -> Path:
    root = Path(allowed_root).resolve()
    if workdir_arg is None:
        token = _sanitize_workdir_token(case_id)
        candidate = root / f"{WORKDIR_PREFIX}{run_id}_{token}"
    else:
        candidate = Path(workdir_arg)
    if not is_safe_workdir(candidate, allowed_root=root, prefix=WORKDIR_PREFIX):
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


def cleanup_workdir_with_manifest(
    workdir: str | Path,
    *,
    allowed_root: str | Path = DEFAULT_TEMP_ROOT,
    prefix: str = WORKDIR_PREFIX,
) -> dict[str, Any]:
    return via_live.cleanup_workdir_with_manifest(workdir, allowed_root=allowed_root, prefix=prefix)


def sanitize_cleanup_manifest(manifest: dict[str, Any], workdir: Path) -> dict[str, Any]:
    out = via_validation.sanitize_cleanup_manifest(manifest, workdir)
    out["workdir_name"] = workdir.name
    out["workdir"] = f"<TEMP>/{workdir.name}"
    out["allowed_root"] = "<TEMP>"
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


# ---------------------------------------------------------------------------
# Wall-clock managed child
# ---------------------------------------------------------------------------
def run_managed_child(
    cmd: list[str],
    workdir: str | Path,
    timebox_s: float,
    *,
    pids_before: dict[str, list[int]] | None = None,
    snapshot_fn=None,
    post_wait_s: float = 20.0,
    kill_wait_s: float = 10.0,
    poll_interval_s: float = 0.25,
) -> dict[str, Any]:
    """Run ``cmd`` with a hard wall-clock timebox; clean up only newly spawned AEDT PIDs."""
    workdir = Path(workdir)
    snapshot_fn = snapshot_fn or PROCESS_SNAPSHOT
    pids_before = pids_before if pids_before is not None else snapshot_fn()
    log_path = workdir / "live_child.log"
    started_mono = time.monotonic()
    timed_out = False
    proc: subprocess.Popen[bytes] | None = None
    with open(log_path, "wb") as log_handle:
        creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        proc = subprocess.Popen(
            cmd,
            cwd=str(ROOT),
            stdout=log_handle,
            stderr=subprocess.STDOUT,
            creationflags=creationflags,
        )
        while True:
            rc = proc.poll()
            if rc is not None:
                break
            if time.monotonic() - started_mono >= float(timebox_s):
                timed_out = True
                _kill_pid_tree(proc.pid, tree=True)
                try:
                    proc.wait(timeout=15)
                except Exception:
                    _kill_pid_tree(proc.pid, tree=True)
                break
            time.sleep(poll_interval_s)
    child_exit_code = proc.poll() if proc is not None else None
    process_info = cleanup_new_aedt_processes(
        pids_before,
        wait_first_s=(1.0 if timed_out else post_wait_s),
        kill_wait_s=kill_wait_s,
        snapshot_fn=snapshot_fn,
    )
    try:
        log_text = log_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        log_text = ""
    return {
        "timed_out": timed_out,
        "child_exit_code": child_exit_code,
        "elapsed_s": round(time.monotonic() - started_mono, 2),
        "pids_before": pids_before,
        "process_info": {**process_info, "pids_before": pids_before},
        "child_log_tail": _tail_lines(log_text.splitlines(), 60, 9000),
    }


PROCESS_SNAPSHOT = process_snapshot
MEMORY_SNAPSHOT = memory_snapshot
RUN_MANAGED_CHILD = run_managed_child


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
        "mesh_max_length_mm": float(args.mesh_max_length_mm),
        "mesh_max_elements": int(args.mesh_max_elements),
        "mesh_level": "coarse",
    }
    specs = [
        {
            "case_id": REQUIRED_CASE_ID,
            "frequency_hz": float(args.freq_hz),
            "required": True,
            "purpose": (
                "required 100 Hz quasi-DC low-frequency EddyCurrent anchor on the V0.1.4 coarse mesh "
                "(0.20 mm max edge, 150k max elements)"
            ),
            **common,
        }
    ]
    if not bool(getattr(args, "no_optional_1khz", False)):
        specs.append(
            {
                "case_id": OPTIONAL_CASE_ID,
                "frequency_hz": float(args.optional_freq_hz),
                "required": False,
                "purpose": (
                    "optional 1 kHz second serial low-frequency point on the same coarse mesh; attempted only if "
                    "the 100 Hz case solved and remaining total budget/memory permit"
                ),
                **common,
            }
        )
    return specs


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


def decide_optional_case(
    required_solved: bool,
    remaining_s: float,
    optional_min_budget_s: float,
    memory: dict[str, Any] | None,
    memory_gate_gb: float,
    *,
    cleanup_reserve_s: float = CLEANUP_RESERVE_S,
) -> dict[str, Any]:
    """Decide whether the optional 1 kHz case may start (pure function, testable)."""
    if not required_solved:
        return {
            "run": False,
            "case_status": "NOT_RUN",
            "reason": "required 100 Hz case did not solve; optional 1 kHz not attempted (no retry)",
            "remaining_s": round(float(remaining_s), 2),
        }
    if float(remaining_s) < float(optional_min_budget_s) + float(cleanup_reserve_s):
        return {
            "run": False,
            "case_status": "SKIPPED_BUDGET",
            "reason": (
                f"remaining budget {float(remaining_s):.2f} s < optional minimum {float(optional_min_budget_s):.2f} s "
                f"+ cleanup reserve {float(cleanup_reserve_s):.2f} s"
            ),
            "remaining_s": round(float(remaining_s), 2),
        }
    avail = _safe_float(memory.get("available_physical_gb")) if isinstance(memory, dict) else None
    if float(memory_gate_gb) > 0.0 and (avail is None or avail < float(memory_gate_gb)):
        return {
            "run": False,
            "case_status": "SKIPPED_MEMORY",
            "reason": (
                f"available physical memory {avail} GB is below gate {float(memory_gate_gb):.2f} GB "
                "(or unknown); optional 1 kHz skipped"
            ),
            "remaining_s": round(float(remaining_s), 2),
            "available_physical_gb": avail,
        }
    return {
        "run": True,
        "case_status": "PLANNED",
        "reason": None,
        "remaining_s": round(float(remaining_s), 2),
        "available_physical_gb": avail,
    }


def effective_case_timebox(
    case_timebox_s: float,
    remaining_s: float,
    *,
    cleanup_reserve_s: float = CLEANUP_RESERVE_S,
) -> float:
    """Per-case wall-clock timebox bounded by the remaining total budget minus cleanup reserve."""
    return min(float(case_timebox_s), float(remaining_s) - float(cleanup_reserve_s))


def validate_campaign_args(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    total = float(args.total_budget_s)
    if not math.isfinite(total) or total <= 0.0:
        parser.error("--total-budget-s must be finite and > 0")
    if total > HARD_BUDGET_CAP_S + 1e-9:
        parser.error(f"--total-budget-s must be <= {HARD_BUDGET_CAP_S:g} s (V0.1.7 hard budget cap)")
    case_tb = float(args.case_timebox_s)
    if not math.isfinite(case_tb) or case_tb <= 0.0:
        parser.error("--case-timebox-s must be finite and > 0")
    if case_tb > total + 1e-9:
        parser.error("--case-timebox-s must be <= --total-budget-s")
    optional_min = float(args.optional_min_budget_s)
    if not math.isfinite(optional_min) or optional_min < 0.0:
        parser.error("--optional-min-budget-s must be finite and >= 0")
    gate = float(args.memory_gate_gb)
    if not math.isfinite(gate) or gate < 0.0:
        parser.error("--memory-gate-gb must be finite and >= 0")
    freq = float(args.freq_hz)
    if not math.isfinite(freq) or freq < LOWFREQ_MIN_HZ or freq > LOWFREQ_MAX_HZ:
        parser.error(f"--freq-hz must be in [{LOWFREQ_MIN_HZ:g}, {LOWFREQ_MAX_HZ:g}] Hz (quasi-DC low-frequency band)")
    if bool(getattr(args, "no_optional_1khz", False)):
        opt_freq = None
    else:
        opt_freq = float(args.optional_freq_hz)
        if not math.isfinite(opt_freq) or opt_freq < LOWFREQ_MIN_HZ or opt_freq > LOWFREQ_MAX_HZ:
            parser.error(f"--optional-freq-hz must be in [{LOWFREQ_MIN_HZ:g}, {LOWFREQ_MAX_HZ:g}] Hz")
        if opt_freq <= freq:
            parser.error("--optional-freq-hz must be strictly greater than --freq-hz")
    for name in ("max_passes", "min_passes", "cores", "mesh_max_elements"):
        if int(getattr(args, name)) < 1:
            parser.error(f"--{name.replace('_', '-')} must be >= 1")
    if int(args.min_passes) > int(args.max_passes):
        parser.error("--min-passes must be <= --max-passes")
    if not (math.isfinite(float(args.percent_error)) and 0.0 < float(args.percent_error) <= 50.0):
        parser.error("--percent-error must be in (0, 50]")
    if not (math.isfinite(float(args.mesh_max_length_mm)) and float(args.mesh_max_length_mm) > 0.0):
        parser.error("--mesh-max-length-mm must be finite and > 0")
    if not (math.isfinite(float(args.current_a)) and float(args.current_a) > 0.0):
        parser.error("--current-a must be finite and > 0")
    if not (math.isfinite(float(args.cores)) and int(args.cores) >= 1):
        parser.error("--cores must be >= 1")
    if not isinstance(args.aedt_version, str) or not re.fullmatch(r"\d{4}\.\d", args.aedt_version):
        parser.error("--aedt-version must look like '2026.1'")
    if args.run_id is not None and not _RUN_ID_RE.match(str(args.run_id)):
        parser.error(f"--run-id must match {_RUN_ID_RE.pattern}")
    try:
        ensure_safe_outdir(args.outdir)
        for spec in build_case_specs(args):
            build_case_config(spec)
        resolve_workdir(None, args.run_id or "dryrun", REQUIRED_CASE_ID, allowed_root=args.temp_root)
    except ValueError as exc:
        parser.error(str(exc))


# ---------------------------------------------------------------------------
# Read-only reference evidence
# ---------------------------------------------------------------------------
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


def _compact_v016_summary(raw: dict[str, Any]) -> dict[str, Any]:
    cases: dict[str, Any] = {}
    for case in raw.get("cases") or []:
        if not isinstance(case, dict):
            continue
        cid = str(case.get("case_id"))
        rows = case.get("results") if isinstance(case.get("results"), list) else []
        row = rows[0] if rows and isinstance(rows[0], dict) else {}
        mesh = case.get("mesh_and_convergence") if isinstance(case.get("mesh_and_convergence"), dict) else {}
        stats = mesh.get("statistics") if isinstance(mesh.get("statistics"), dict) else {}
        objects = stats.get("objects") if isinstance(stats.get("objects"), dict) else {}
        top = objects.get("top_copper") if isinstance(objects.get("top_copper"), dict) else {}
        conv = mesh.get("convergence") if isinstance(mesh.get("convergence"), dict) else {}
        last = conv.get("last_pass") if isinstance(conv.get("last_pass"), dict) else {}
        cases[cid] = {
            "case_status": case.get("case_status"),
            "frequency_hz": _safe_float(case.get("frequency_hz")),
            "raw_solid_loss_w": _safe_float(row.get("raw_solid_loss_w")),
            "r_ac_equivalent_ohm": _safe_float(row.get("r_ac_equivalent_ohm")),
            "r_ac_mohm": _safe_float(row.get("r_ac_mohm")),
            "mesh_max_length_mm": _safe_float(case.get("mesh_max_length_mm")),
            "mesh_max_elements": case.get("mesh_max_elements"),
            "total_mesh_elements": stats.get("total_mesh_elements"),
            "top_copper_tets": top.get("num_tets"),
            "adaptive_passes": mesh.get("adaptive_passes") or [],
            "completed_passes": conv.get("completed_passes"),
            "energy_error_pct": last.get("energy_error_pct"),
            "delta_energy_pct": last.get("delta_energy_pct"),
        }
    return {
        "available": True,
        "relpath": V016_COMPLETE_RELPATH,
        "status": raw.get("status"),
        "campaign_complete": raw.get("campaign_complete"),
        "generated_at_utc": raw.get("generated_at_utc"),
        "geometry_signature_sha256": ((raw.get("geometry") or {}).get("geometry_signature_sha256") if isinstance(raw.get("geometry"), dict) else None),
        "cases": cases,
        "note": "V0.1.6 complete campaign summary quoted read-only; status/file is never modified by V0.1.7.",
    }


def load_reference_bundle(root: str | Path = ROOT, freq_hz: float = DEFAULT_FREQ_HZ) -> dict[str, Any]:
    """Load V0.1.4/V0.1.6/plan references read-only and recompute L0 analytical references."""
    root_path = Path(root)
    # --- V0.1.4 ---
    v014_path = root_path / V014_RELPATH
    loaded = via_validation.load_reference_v014(v014_path)
    v014 = {
        "available": bool(loaded.get("available")),
        "relpath": V014_RELPATH,
        "source_sha256": loaded.get("source_sha256"),
        "status": loaded.get("status"),
        "valid": loaded.get("valid"),
        "real_solved": loaded.get("real_solved"),
        "frequency_hz": loaded.get("frequency_hz"),
        "raw_solid_loss_w": loaded.get("raw_solid_loss_w"),
        "r_ac_equivalent_ohm": loaded.get("r_ac_equivalent_ohm"),
        "r_ac_mohm": loaded.get("r_ac_mohm"),
        "total_mesh_elements": loaded.get("total_mesh_elements"),
        "top_copper_tets": loaded.get("top_copper_tets"),
        "mesh_max_length_mm": loaded.get("mesh_max_length_mm"),
        "mesh_max_elements": loaded.get("mesh_max_elements"),
        "adaptive_passes": loaded.get("adaptive_passes") or [],
        "energy_error_pct": loaded.get("energy_error_pct"),
        "delta_energy_pct": loaded.get("delta_energy_pct"),
        "geometry_signature_sha256": loaded.get("geometry_signature_sha256"),
        "geometry_config_present": loaded.get("geometry_config_present"),
        "error": loaded.get("error"),
    }
    # --- V0.1.6 complete ---
    v016_path = root_path / V016_COMPLETE_RELPATH
    v016: dict[str, Any] = {
        "available": False,
        "relpath": V016_COMPLETE_RELPATH,
        "source_sha256": None,
        "status": None,
        "cases": {},
        "error": None,
    }
    if v016_path.is_file():
        try:
            raw016 = json.loads(v016_path.read_text(encoding="utf-8"))
            if isinstance(raw016, dict):
                v016 = _compact_v016_summary(raw016)
                v016["source_sha256"] = _sha256_file(v016_path)
            else:
                v016["error"] = "summary JSON root is not an object"
        except Exception as exc:
            v016["error"] = f"{type(exc).__name__}: {exc}"
    else:
        v016["error"] = "file not found"
    # --- V0.1.6 anchor plan provenance hash (no plan values used as solver results) ---
    anchor_path = root_path / ANCHOR_PLAN_RELPATH
    anchor_plan_ref: dict[str, Any] = {"relpath": ANCHOR_PLAN_RELPATH, "exists": anchor_path.is_file(), "sha256": None}
    if anchor_path.is_file():
        anchor_plan_ref["sha256"] = _sha256_file(anchor_path)
    # --- L0 analytical references recomputed from geometry ---
    plan_cfg = ViaAnchorPlanConfig(lowfreq_frequencies_hz=(float(freq_hz),), balance_frequency_hz=100_000.0, cores=DEFAULT_CORES)
    naive = naive_dc_reference(plan_cfg)
    ladder = ladder_dc_references(plan_cfg)
    base = plan_cfg.base_via3d_config
    rho = 1.0 / base.copper_conductivity_s_per_m
    thickest = max(base.top_copper_thickness_m, base.bottom_copper_thickness_m)
    skin_rows = []
    for label, f in (("primary_lowfreq", float(freq_hz)), ("optional_lowfreq", DEFAULT_OPTIONAL_FREQ_HZ), ("v014_100khz", 100_000.0), ("v016_400khz", 400_000.0)):
        delta = skin_depth(f, rho)
        skin_rows.append(
            {
                "role": label,
                "frequency_hz": f,
                "skin_depth_m": delta,
                "skin_depth_mm": delta * 1e3,
                "thickest_copper_m": thickest,
                "thickness_over_skin_depth": thickest / delta,
            }
        )
    analytical = {
        "kind": "L0_analytical_references_not_solver_results",
        "conductivity_s_per_m": base.copper_conductivity_s_per_m,
        "rho_ohm_m": rho,
        "naive_v014_style": naive,
        "ladder_1d_series_parallel": ladder,
        "skin_depth": skin_rows,
        "usage_note": (
            "L0 numbers are plausibility/scale references only. Neither naive 2.510810 mOhm nor improved 1-D "
            "series/parallel ladder 2.417879 mOhm is a measured or DC-Conduction-solved R_dc."
        ),
    }
    return {
        "policy": "old summaries are read-only; only relative repository paths and SHA-256 hashes are recorded",
        "v014_100k": v014,
        "v016_complete": v016,
        "anchor_plan_reference": anchor_plan_ref,
        "analytical_l0": analytical,
    }


# ---------------------------------------------------------------------------
# Dry-run payload
# ---------------------------------------------------------------------------
def build_dry_run_payload(args: argparse.Namespace, run_id: str) -> dict[str, Any]:
    specs = build_case_specs(args)
    planned = []
    for spec in specs:
        config = build_case_config(spec)
        planned.append(
            {
                "case_id": spec["case_id"],
                "frequency_hz": float(spec["frequency_hz"]),
                "frequency_aedt_string": hz_to_aedt_string(float(spec["frequency_hz"])),
                "required": bool(spec["required"]),
                "purpose": spec["purpose"],
                "mesh_level": spec["mesh_level"],
                "mesh_max_length_mm": float(spec["mesh_max_length_mm"]),
                "mesh_max_elements": int(spec["mesh_max_elements"]),
                "maximum_passes": int(spec["maximum_passes"]),
                "minimum_passes": int(spec["minimum_passes"]),
                "percent_error": float(spec["percent_error"]),
                "cores": int(spec["cores"]),
                "config": config.to_dict(),
            }
        )
    primary_cfg = build_case_config(specs[0])
    refs = load_reference_bundle(ROOT, float(args.freq_hz))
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
            "directory or artifact writes. Pass --execute for one budgeted non-graphical low-frequency attempt."
        ),
        "budget": {
            "total_budget_s": float(args.total_budget_s),
            "hard_budget_cap_s": HARD_BUDGET_CAP_S,
            "case_timebox_s": float(args.case_timebox_s),
            "cleanup_reserve_s": CLEANUP_RESERVE_S,
            "optional_min_budget_s": float(args.optional_min_budget_s),
            "memory_gate_gb": float(args.memory_gate_gb),
            "cores": int(args.cores),
        },
        "process_names_checked": list(PROCESS_NAMES),
        "workdir_prefix": WORKDIR_PREFIX,
        "temp_root": str(args.temp_root),
        "outputs_dir": str(ensure_safe_outdir(args.outdir)),
        "output_files": [SUMMARY_JSON_NAME, SUMMARY_MD_NAME],
        "max_summary_bytes": MAX_SUMMARY_BYTES,
        "primary_config": primary_cfg.to_dict(),
        "geometry_plan": primary_cfg.to_geometry_plan(),
        "cases_planned": planned,
        "references": refs,
        "hardware_release_status_note": "Hardware remains NOT_RELEASED; no fabrication, insulation, thermal or energization claim.",
    }


# ---------------------------------------------------------------------------
# Child process body
# ---------------------------------------------------------------------------
def run_case_child(args: argparse.Namespace) -> int:
    workdir = Path(args.workdir).resolve()
    allowed = Path(args.temp_root).resolve()
    if not is_safe_workdir(workdir, allowed_root=allowed):
        raise ValueError(f"unsafe child workdir: {workdir}")
    spec_path = Path(args.case_spec).resolve()
    if workdir not in spec_path.parents and spec_path.parent != workdir:
        raise ValueError(f"case_spec must be inside workdir: {spec_path}")
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    if not isinstance(spec, dict):
        raise ValueError("case_spec JSON root must be an object")
    workdir.mkdir(parents=True, exist_ok=True)
    config = build_case_config(spec)
    tracker = via_live.CheckpointTracker(workdir / "checkpoint.json", args.run_id)
    tracker.advance(
        "child:runner_invoked",
        details={
            "case_id": spec.get("case_id"),
            "freq_hz": float(config.frequencies_hz[0]),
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
                "case_id": spec.get("case_id"),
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
                "case_id": spec.get("case_id"),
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
                {
                    "ok": False,
                    "case_id": spec.get("case_id"),
                    "error": f"{type(exc).__name__}: {exc}",
                    "traceback_tail": tb,
                    "finished_at_utc": utc_now(),
                },
            )
        except Exception:
            pass
        print(f"LOWFREQ CASE CHILD EXCEPTION: {exc!r}", flush=True)
        return 1


def build_child_command(spec: dict[str, Any], workdir: Path, run_id: str, timebox_s: float) -> list[str]:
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
        f"{float(timebox_s):g}",
    ]


def _child_argv_summary(spec: dict[str, Any], workdir_name: str, run_id: str, timebox_s: float) -> list[str]:
    return [
        "python",
        "-u",
        "scripts/run_maxwell_via_lowfreq_v017.py",
        "--execute",
        "--_case-child",
        "--workdir",
        f"<TEMP>/{workdir_name}",
        "--run-id",
        run_id,
        "--case-spec",
        f"<TEMP>/{workdir_name}/case_spec.json",
        "--timebox-s",
        f"{float(timebox_s):g}",
    ]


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
    refs: dict[str, Any] | None = None,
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
    messages = _sanitize_list(rr.get("aedt_messages") or [], workdir=workdir)
    messages_error = _sanitize_text(rr.get("messages_error"), workdir)
    analyze_returned = rr.get("analyze_returned")
    is_solved = rr.get("is_solved")
    solve_completed_flag = bool(rr.get("solve_completed"))
    runner_status = rr.get("status")
    runner_error = _sanitize_text(rr.get("error"), workdir)
    runner_error_stage = rr.get("error_stage")

    ladder_ref: dict[str, Any] = {}
    if isinstance(refs, dict) and isinstance(refs.get("analytical_l0"), dict):
        ladder_ref = refs["analytical_l0"].get("ladder_1d_series_parallel") or {}
    r_dc_ladder = _safe_float(ladder_ref.get("r_dc_ladder_opt_ohm"))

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
                "r_dc_ladder_1d_opt_ohm": r_dc_ladder,
                "r_ac_over_r_dc_naive": (r_ac / rd) if (r_ac is not None and rd) else None,
                "r_ac_over_r_dc_ladder_1d": (r_ac / r_dc_ladder) if (r_ac is not None and r_dc_ladder) else None,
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

    convergence = via_validation.parse_convergence_prop(raw.get("convergence_text"))
    energy = via_validation.evaluate_energy_posterior(convergence, config.percent_error)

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
    status_ok = runner_status == RUNNER_STATUS_UNVERIFIED_LIVE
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
        failure_reason = None
    elif case_status == "TIMEOUT":
        failure_reason = (
            f"timebox of {effective_timebox_s:g} s exceeded; last checkpoint stage {timeout_last_stage!r}; "
            "child tree and newly spawned AEDT processes were terminated"
        )
    elif not runner_present:
        child_info = child_status if isinstance(child_status, dict) else {}
        child_error = _sanitize_text(child_info.get("error"), workdir) or "unknown child failure"
        failure_reason = f"live child produced no runner result (exit code {child_exit_code!r}): {child_error}"
    elif runner_error:
        failure_reason = f"runner FAILED at stage {runner_error_stage!r}: {runner_error}"
    elif explicit_solver_error:
        failure_reason = "solver error text recorded: " + " | ".join(m[:200] for m in error_messages[:3])
    else:
        failure_reason = f"runner status {runner_status!r}; solve_completed={solve_completed_flag}, is_solved={is_solved!r}"

    memory_failure = via_validation.detect_memory_failure(
        {
            "failure_reason": failure_reason,
            "solve": {"aedt_messages_tail": [m[:500] for m in messages[-8:]]},
        }
    )

    geo_sig = via_validation.geometry_signature(config)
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
    }

    solve_s = via_live._stage_duration_s(checkpoints, "runner:analyze_started", "runner:solve_confirmed")
    if solve_s is None:
        solve_s = via_live._stage_duration_s(checkpoints, "runner:analyze_started", "runner:analyze_returned")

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

    sd_files_compact = [
        {
            "relative_path": item.get("relative_path"),
            "size_bytes": item.get("size_bytes"),
            "sha256": item.get("sha256"),
        }
        for item in (raw.get("sd_files") or [])
        if isinstance(item, dict)
    ]
    return {
        "case_id": spec["case_id"],
        "frequency_hz": float(config.frequencies_hz[0]),
        "frequency_khz": float(config.frequencies_hz[0]) / 1e3,
        "mesh_level": spec["mesh_level"],
        "required": bool(spec.get("required", True)),
        "attempted": True,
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
            "aedt_messages_tail": [m[:500] for m in messages[-6:]],
            "aedt_message_count": len(messages),
            "messages_error": messages_error,
            "profile_entries": rr.get("profile_entries") or [],
            "profile_error": _sanitize_text(rr.get("profile_error"), workdir),
            "runner_error": runner_error,
            "runner_error_stage": runner_error_stage,
            "api_call_count": len(rr.get("calls") or []),
            "api_call_sequence": [str(call.get("target")) for call in (rr.get("calls") or []) if isinstance(call, dict)],
        },
        "mesh_and_convergence": {
            "statistics": raw["mesh_statistics"],
            "statistics_raw_text": _truncate_text(raw["mesh_stats_text"], 6000),
            "profile_file": _sanitize_text(raw["profile_file"], workdir),
            "profile_files": _sanitize_list(raw["profile_files"], workdir),
            "adaptive_passes": passes,
            "profile_converged_footnote": profile_footnote,
            "adaptive_converged_warning_present": adaptive_warning,
            "convergence": convergence,
            "energy_posterior": energy,
            "convergence_text_tail": _truncate_text(raw["convergence_text"], 4000),
            "mesh_convergence_study_performed": False,
        },
        "postprocess": post,
        "raw_extraction": {
            "authoritative_source": "solver raw *.sd SolidLoss SL(<watts>); SI time-average watts",
            "results_root_exists": raw["results_root_exists"],
            "sd_files": sd_files_compact,
            "raw_points": raw_points,
            "indexed_loss_table_entries": (raw["indexed_loss_table_entries"] or [])[:30],
            "notes": (raw["notes"] or [])[:20],
            "pyaedt_vs_raw_unit_crosscheck": crosscheck,
        },
        "results": results,
        "r_dc_naive_reference_ohm": ref["r_dc_naive_total_ohm"],
        "r_dc_ladder_1d_reference_ohm": r_dc_ladder,
        "postchecks": postchecks,
        "checkpoints": checkpoints_compact,
        "child_log_tail": _sanitize_list(child_log_tail, workdir),
        "child_argv_summary": None,
        "harness": harness,
    }


def not_run_case_record(spec: dict[str, Any], status: str, reason: str, at_utc: str) -> dict[str, Any]:
    config = build_case_config(spec)
    return {
        "case_id": spec["case_id"],
        "frequency_hz": float(config.frequencies_hz[0]),
        "frequency_khz": float(config.frequencies_hz[0]) / 1e3,
        "mesh_level": spec["mesh_level"],
        "required": bool(spec.get("required", True)),
        "attempted": False,
        "purpose": spec.get("purpose"),
        "mesh_max_length_mm": round(config.mesh_max_length_m * 1e3, 12) if config.mesh_max_length_m is not None else None,
        "mesh_max_elements": config.mesh_max_elements,
        "case_status": status,
        "solved": False,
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
    }


# ---------------------------------------------------------------------------
# Summary construction
# ---------------------------------------------------------------------------
def _comparison(r_ac_ohm: float, reference_ohm: float, *, reference_name: str, reference_mohm: float | None = None) -> dict[str, Any]:
    ratio = r_ac_ohm / reference_ohm if reference_ohm else None
    return {
        "reference_name": reference_name,
        "r_ac_ohm": r_ac_ohm,
        "r_ac_mohm": r_ac_ohm * 1e3,
        "reference_ohm": reference_ohm,
        "reference_mohm": reference_mohm if reference_mohm is not None else reference_ohm * 1e3,
        "ratio": ratio,
        "relative_difference_pct": ((ratio - 1.0) * 100.0) if ratio is not None else None,
    }


def _chk(passed: bool, required: bool, detail: Any, **extra: Any) -> dict[str, Any]:
    out = {"passed": bool(passed), "required": bool(required), "detail": detail}
    out.update(extra)
    return out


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
) -> dict[str, Any]:
    specs = build_case_specs(args)
    primary_spec = specs[0]
    primary_cfg = build_case_config(primary_spec)
    primary_plan = primary_cfg.to_geometry_plan()
    required_case = next((c for c in cases if c.get("case_id") == REQUIRED_CASE_ID), None)
    optional_case = next((c for c in cases if c.get("case_id") == OPTIONAL_CASE_ID), None)
    required_case = required_case if isinstance(required_case, dict) else {}
    req_results = required_case.get("results") if isinstance(required_case.get("results"), list) else []
    req_row = req_results[0] if req_results and isinstance(req_results[0], dict) else None
    r_ac_low = _safe_float(req_row.get("r_ac_equivalent_ohm")) if req_row else None
    lowfreq_mohm = r_ac_low * 1e3 if r_ac_low is not None else None
    req_solved = bool(required_case.get("solved"))

    analytical = references.get("analytical_l0") if isinstance(references.get("analytical_l0"), dict) else {}
    naive_ohm = _safe_float(((analytical.get("naive_v014_style") or {}).get("r_dc_naive_total_ohm")))
    ladder_ohm = _safe_float(((analytical.get("ladder_1d_series_parallel") or {}).get("r_dc_ladder_opt_ohm")))
    v014 = references.get("v014_100k") if isinstance(references.get("v014_100k"), dict) else {}
    v016 = references.get("v016_complete") if isinstance(references.get("v016_complete"), dict) else {}
    v016_cases = v016.get("cases") if isinstance(v016.get("cases"), dict) else {}
    v014_r = _safe_float(v014.get("r_ac_equivalent_ohm"))
    v016_100k_r = _safe_float((v016_cases.get("100k_fine") or {}).get("r_ac_equivalent_ohm"))
    v016_400k_c_r = _safe_float((v016_cases.get("400k_coarse") or {}).get("r_ac_equivalent_ohm"))
    v016_400k_f_r = _safe_float((v016_cases.get("400k_fine") or {}).get("r_ac_equivalent_ohm"))

    comparisons: dict[str, Any] = {}
    if r_ac_low is not None and naive_ohm:
        comparisons["vs_naive_1d_segments"] = _comparison(r_ac_low, naive_ohm, reference_name="R_dc_naive (V0.1.4 1-D series/parallel segments; scale reference only)")
    if r_ac_low is not None and ladder_ohm:
        comparisons["vs_ladder_1d_opt"] = _comparison(r_ac_low, ladder_ohm, reference_name="R_dc_ladder_1d_opt (improved 1-D series/parallel; L0 plausibility reference only)")
    for key, ref_name, ref_r in (
        ("vs_v014_100khz_coarse", "V0.1.4 100 kHz coarse (UNVERIFIED_LIVE, same geometry/mesh)", v014_r),
        ("vs_v016_100khz_fine", "V0.1.6 100 kHz fine (VERIFIED_LIVE_BENCHMARK campaign, 0.15 mm mesh)", v016_100k_r),
        ("vs_v016_400khz_coarse", "V0.1.6 400 kHz coarse (0.20 mm mesh)", v016_400k_c_r),
        ("vs_v016_400khz_fine", "V0.1.6 400 kHz fine (0.15 mm mesh)", v016_400k_f_r),
    ):
        if r_ac_low is not None and ref_r:
            comp = _comparison(r_ac_low, ref_r, reference_name=ref_name)
            comp["r_ac_reference_ge_lowfreq"] = bool(ref_r >= r_ac_low)
            comparisons[key] = comp

    # optional 1 kHz result
    opt_row = None
    if isinstance(optional_case, dict):
        opt_rows = optional_case.get("results") if isinstance(optional_case.get("results"), list) else []
        if opt_rows and isinstance(opt_rows[0], dict):
            opt_row = opt_rows[0]
    optional_block: dict[str, Any] = {
        "applicable": optional_case is not None,
        "case_status": optional_case.get("case_status") if isinstance(optional_case, dict) else "NOT_PLANNED",
        "frequency_hz": optional_case.get("frequency_hz") if isinstance(optional_case, dict) else None,
        "r_ac_equivalent_ohm": _safe_float(opt_row.get("r_ac_equivalent_ohm")) if opt_row else None,
        "r_ac_mohm": (_safe_float(opt_row.get("r_ac_equivalent_ohm")) * 1e3) if opt_row else None,
        "raw_solid_loss_w": _safe_float(opt_row.get("raw_solid_loss_w")) if opt_row else None,
        "comparisons": {},
        "vs_100hz": None,
        "failure_reason": optional_case.get("failure_reason") if isinstance(optional_case, dict) else None,
    }
    if opt_row:
        opt_r = _safe_float(opt_row.get("r_ac_equivalent_ohm"))
        if opt_r is not None:
            if naive_ohm:
                optional_block["comparisons"]["vs_naive_1d_segments"] = _comparison(opt_r, naive_ohm, reference_name="R_dc_naive (scale reference only)")
            if ladder_ohm:
                optional_block["comparisons"]["vs_ladder_1d_opt"] = _comparison(opt_r, ladder_ohm, reference_name="R_dc_ladder_1d_opt (L0 plausibility reference only)")
            if v014_r:
                optional_block["comparisons"]["vs_v014_100khz_coarse"] = _comparison(opt_r, v014_r, reference_name="V0.1.4 100 kHz coarse")
            if r_ac_low:
                ratio = opt_r / r_ac_low
                optional_block["vs_100hz"] = {
                    "r_ac_1khz_over_100hz": ratio,
                    "relative_change_pct": (ratio - 1.0) * 100.0,
                    "r_ac_1khz_ge_100hz": bool(opt_r >= r_ac_low),
                }

    anchor_checks: dict[str, Any] = {}
    req_evidence_ok = bool(req_solved and required_case.get("postchecks_passed") is True and not (required_case.get("failed_postchecks") or []))
    anchor_checks["required_100hz_lowfreq_solved"] = _chk(
        req_evidence_ok,
        True,
        {
            "case_status": required_case.get("case_status"),
            "solved": required_case.get("solved"),
            "postchecks_passed": required_case.get("postchecks_passed"),
            "failed_postchecks": required_case.get("failed_postchecks"),
        },
        case_id=REQUIRED_CASE_ID,
    )
    ladder_ratio = _safe_float((comparisons.get("vs_ladder_1d_opt") or {}).get("ratio"))
    naive_ratio = _safe_float((comparisons.get("vs_naive_1d_segments") or {}).get("ratio"))
    anchor_checks["lowfreq_within_5pct_of_ladder_1d"] = _chk(
        ladder_ratio is not None and abs(ladder_ratio - 1.0) <= LOWFREQ_PLAUSIBILITY_BAND_REL + 1e-12,
        True,
        {
            "r_ac_lowfreq_mohm": lowfreq_mohm,
            "r_dc_ladder_1d_opt_mohm": ladder_ohm * 1e3 if ladder_ohm else None,
            "ratio": ladder_ratio,
            "band_relative": LOWFREQ_PLAUSIBILITY_BAND_REL,
            "note": "plausibility band vs improved 1-D ladder reference, NOT a DC certification",
        },
    )
    anchor_checks["lowfreq_within_5pct_of_naive_1d"] = _chk(
        naive_ratio is not None and abs(naive_ratio - 1.0) <= LOWFREQ_PLAUSIBILITY_BAND_REL + 1e-12,
        True,
        {
            "r_ac_lowfreq_mohm": lowfreq_mohm,
            "r_dc_naive_mohm": naive_ohm * 1e3 if naive_ohm else None,
            "ratio": naive_ratio,
            "band_relative": LOWFREQ_PLAUSIBILITY_BAND_REL,
            "note": "plausibility band vs naive 1-D segment scale reference, NOT a DC certification",
        },
    )
    anchor_checks["r_ac_100khz_v014_coarse_ge_lowfreq"] = _chk(
        bool(r_ac_low is not None and v014_r is not None and v014_r >= r_ac_low),
        True,
        {
            "r_ac_100khz_v014_coarse_mohm": v014_r * 1e3 if v014_r else None,
            "r_ac_lowfreq_mohm": lowfreq_mohm,
            "difference_mohm": (v014_r * 1e3 - lowfreq_mohm) if (v014_r is not None and lowfreq_mohm is not None) else None,
            "criterion": "R_ac(100 kHz, V0.1.4 coarse) >= R_ac(low frequency)",
        },
        case_id=REQUIRED_CASE_ID,
    )
    for name, ref_r in (
        ("r_ac_100khz_v016_fine_ge_lowfreq", v016_100k_r),
        ("r_ac_400khz_v016_coarse_ge_lowfreq", v016_400k_c_r),
        ("r_ac_400khz_v016_fine_ge_lowfreq", v016_400k_f_r),
    ):
        anchor_checks[name] = _chk(
            bool(r_ac_low is not None and ref_r is not None and ref_r >= r_ac_low),
            False,
            {
                "reference_r_ac_mohm": ref_r * 1e3 if ref_r else None,
                "r_ac_lowfreq_mohm": lowfreq_mohm,
            },
        )
    opt_solved = bool(isinstance(optional_case, dict) and optional_case.get("solved"))
    anchor_checks["optional_1khz_solved"] = _chk(
        opt_solved,
        False,
        {
            "applicable": optional_case is not None,
            "case_status": optional_case.get("case_status") if isinstance(optional_case, dict) else "NOT_PLANNED",
            "reason": optional_case.get("failure_reason") if isinstance(optional_case, dict) else None,
        },
    )
    if opt_solved and opt_row:
        opt_r = _safe_float(opt_row.get("r_ac_equivalent_ohm"))
        anchor_checks["optional_1khz_within_5pct_of_ladder_1d"] = _chk(
            bool(opt_r is not None and ladder_ohm and abs(opt_r / ladder_ohm - 1.0) <= LOWFREQ_PLAUSIBILITY_BAND_REL + 1e-12),
            False,
            {"optional_1khz_mohm": opt_r * 1e3 if opt_r else None, "r_dc_ladder_1d_opt_mohm": ladder_ohm * 1e3 if ladder_ohm else None},
        )
        if r_ac_low is not None and v014_r is not None and opt_r is not None:
            anchor_checks["optional_1khz_ordered_100hz_le_1khz_le_100khz"] = _chk(
                bool(r_ac_low <= opt_r <= v014_r),
                False,
                {"r_ac_100hz_mohm": lowfreq_mohm, "r_ac_1khz_mohm": opt_r * 1e3, "r_ac_100khz_v014_mohm": v014_r * 1e3},
            )
    else:
        anchor_checks["optional_1khz_within_5pct_of_ladder_1d"] = _chk(False, False, {"applicable": optional_case is not None, "reason": "optional 1 kHz not solved"})

    failed_postchecks: list[str] = []
    if isinstance(required_case.get("failed_postchecks"), list):
        failed_postchecks.extend(str(x) for x in required_case.get("failed_postchecks") or [])
    for name, item in anchor_checks.items():
        if item.get("required") and not item.get("passed") and name not in failed_postchecks:
            failed_postchecks.append(name)

    # ---- cleanup totals / process proof ----
    attempted = [c for c in cases if c.get("attempted") and c.get("case_status") in ("SOLVED", "FAILED", "TIMEOUT")]
    cleanups = [c.get("raw_cleanup") for c in attempted if isinstance(c.get("raw_cleanup"), dict)]
    total_files = int(sum(int(cu.get("deleted_file_count", 0) or 0) for cu in cleanups))
    total_bytes = int(sum(int(cu.get("total_bytes_deleted", 0) or 0) for cu in cleanups))
    all_removed = bool(cleanups) and len(cleanups) == len(attempted) and all(cu.get("removed") is True for cu in cleanups)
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
        "not_run_case_count": sum(1 for c in cases if c.get("case_status") in ("NOT_RUN", "SKIPPED_BUDGET", "SKIPPED_MEMORY", "NOT_PLANNED")),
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
            "Per-file relative paths, sizes and SHA-256 hashes are kept in each attempted case's raw_cleanup.deleted_files; "
            "temp dirs under <TEMP>/maxwell_via_lowfreq_tmp_* were deleted after hashing."
        ),
    }

    # ---- status decision ----
    total_budget_s = float(args.total_budget_s)
    elapsed_total = round(float(elapsed_s), 2)
    budget_respected = bool(elapsed_total <= total_budget_s + 1e-6)
    anchor_checks["total_budget_respected"] = _chk(
        budget_respected,
        True,
        {"total_budget_s": total_budget_s, "elapsed_s": elapsed_total, "hard_budget_cap_s": HARD_BUDGET_CAP_S},
    )
    if not budget_respected and "total_budget_respected" not in failed_postchecks:
        failed_postchecks.append("total_budget_respected")

    required_memory_failure = required_case.get("memory_failure")
    required_explicit_error = bool(required_case.get("explicit_solver_error"))
    if not req_solved:
        status = STATUS_FAILED
        if required_case.get("case_status") == "TIMEOUT":
            base_reason = f"Required 100 Hz low-frequency case TIMEOUT: {required_case.get('failure_reason')}"
        elif required_memory_failure:
            base_reason = (
                "Required 100 Hz low-frequency case FAILED with memory/3dedy failure evidence: "
                f"{json.dumps(required_memory_failure, ensure_ascii=False)[:500]}"
            )
        elif required_explicit_error:
            base_reason = f"Required 100 Hz low-frequency case FAILED with explicit solver error: {required_case.get('failure_reason')}"
        else:
            base_reason = (
                f"Required 100 Hz low-frequency case {required_case.get('case_status')!r} did not solve: "
                f"{required_case.get('failure_reason')}"
            )
        status_reason = base_reason + " No retry was attempted; optional 1 kHz was not run."
    else:
        status = STATUS_UNVERIFIED_LIVE
        r_ac_txt = f"{lowfreq_mohm:.6f} mOhm" if lowfreq_mohm is not None else "None"
        if failed_postchecks:
            status_reason = (
                f"Real 100 Hz EddyCurrent solve completed (R_ac={r_ac_txt}) but required post-checks failed: "
                + ", ".join(failed_postchecks)
            )
        else:
            status_reason = (
                f"Real 100 Hz low-frequency EddyCurrent solve completed (analyze=True, is_solved=True, normal completion, "
                f"raw SolidLoss={_safe_float((req_row or {}).get('raw_solid_loss_w'))} W, R_ac={r_ac_txt}) and "
                "matched the 1-D naive/ladder plausibility bands; R_ac(100 kHz, V0.1.4 coarse) >= R_ac(100 Hz). Status stays "
                "UNVERIFIED_LIVE: this is a quasi-DC low-frequency EddyCurrent anchor, NOT a DC Conduction solve, NOT a "
                "certified R_dc, with a single coarse mesh and no terminal KCL/power-balance extraction."
            )

    has_live_loss_result = bool(req_solved and r_ac_low is not None and r_ac_low > 0.0)
    first_harness: dict[str, Any] = {}
    for c in cases:
        if isinstance(c.get("harness"), dict) and isinstance(c.get("solve"), dict) and c.get("attempted"):
            first_harness = c["harness"]
            break
    killed_all: list[dict[str, Any]] = []
    for c in attempted:
        h = c.get("harness") if isinstance(c.get("harness"), dict) else {}
        killed_all.extend(h.get("killed_pids") or [])

    harness = {
        "python_version": platform.python_version(),
        "platform": platform.platform(),
        "pyaedt_version": first_harness.get("pyaedt_version"),
        "aedt_version_requested": str(args.aedt_version),
        "aedt_version_id_runtime": first_harness.get("aedt_version_id_runtime"),
        "solution_type_requested": "EddyCurrent",
        "solution_type_runtime": first_harness.get("solution_type_runtime"),
        "non_graphical": True,
        "campaign_label": CAMPAIGN_LABEL,
        "total_budget_s": total_budget_s,
        "case_timebox_s": float(args.case_timebox_s),
        "cleanup_reserve_s": CLEANUP_RESERVE_S,
        "optional_min_budget_s": float(args.optional_min_budget_s),
        "memory_gate_gb": float(args.memory_gate_gb),
        "elapsed_s": elapsed_total,
        "budget_respected": budget_respected,
        "cores": int(args.cores),
        "process_names_checked": list(PROCESS_NAMES),
        "pids_before": pids_before,
        "pids_after": pids_after,
        "killed_pids": killed_all,
        "leftover_pids": leftover,
        "process_cleanup_ok": process_ok,
        "memory_before": memory_before,
        "memory_after": memory_after,
    }

    model_cfg = primary_cfg.to_dict()
    readback = (required_case.get("geometry_mesh_settings") or {}).get("material_conductivity_readback_s_per_m") if isinstance(required_case.get("geometry_mesh_settings"), dict) else None
    model = {
        "scope": MODEL_SCOPE,
        "description": (
            "Simplified two-layer copper strip + two plated via barrel coupon (NOT a transformer, no capture pads/"
            "antipads/core/dielectric loss). Current enters top strip x-min face and leaves bottom strip x-min face."
        ),
        "config": model_cfg,
        "stackup_mm": primary_plan["stackup_mm"],
        "via_array": primary_plan["via_array"],
        "material": {
            "name": primary_cfg.copper_material_name,
            "conductivity_s_per_m_set": float(primary_cfg.copper_conductivity_s_per_m),
            "conductivity_s_per_m_readback": readback,
        },
        "region": ((required_case.get("geometry_mesh_settings") or {}).get("region") if isinstance(required_case.get("geometry_mesh_settings"), dict) else None),
        "united_copper_object": ((required_case.get("geometry_mesh_settings") or {}).get("united_copper_object") if isinstance(required_case.get("geometry_mesh_settings"), dict) else None),
        "object_names_after_region": ((required_case.get("geometry_mesh_settings") or {}).get("object_names_after_region") if isinstance(required_case.get("geometry_mesh_settings"), dict) else None),
        "terminal_face_ids": ((required_case.get("geometry_mesh_settings") or {}).get("terminal_face_ids") if isinstance(required_case.get("geometry_mesh_settings"), dict) else None),
        "terminal_props": ((required_case.get("geometry_mesh_settings") or {}).get("terminal_props") if isinstance(required_case.get("geometry_mesh_settings"), dict) else None),
        "model_units_readback": ((required_case.get("geometry_mesh_settings") or {}).get("model_units_readback") if isinstance(required_case.get("geometry_mesh_settings"), dict) else None),
    }
    primary_sig = via_validation.geometry_signature(primary_cfg)
    v014_sig = v014.get("geometry_signature_sha256")
    geometry = {
        "model_scope": MODEL_SCOPE,
        "geometry_signature_sha256": primary_sig,
        "reference_v014_geometry_signature_sha256": v014_sig,
        "matches_reference_v014": (primary_sig == v014_sig) if v014_sig else None,
        "note": "Same 2via coupon geometry signature as V0.1.4; only the solve frequency changed (100 Hz primary, optional 1 kHz).",
    }
    frequencies = [float(s["frequency_hz"]) for s in specs]
    operating_point = {
        "frequencies_planned_hz": frequencies,
        "required_frequency_hz": float(args.freq_hz),
        "optional_frequency_hz": None if bool(getattr(args, "no_optional_1khz", False)) else float(args.optional_freq_hz),
        "current_amplitude_a": float(args.current_a),
        "config_field_name": "current_rms_a",
        "applied_amplitude_convention": "peak_phasor_AEDT_assign_current_numeric",
        "r_ac_formula": "R_ac = 2*P_solid/I_peak^2",
        "amplitude_convention_note": (
            "The config field is named current_rms_a, but Maxwell AC Magnetic assign_current numeric amplitudes are "
            "peak phasors and SolidLoss is time-averaged (block benchmark + V0.1.4 convention). The 100 Hz point is "
            "consistent with the 1-D DC-scale references; no DC Conduction solve was executed to independently confirm "
            "the convention, so this remains an assumption supported by consistency, not a certified calibration."
        ),
    }

    lowfreq_anchor = {
        "kind": "QUASI_DC_LOWFREQUENCY_EDDYCURRENT_ANCHOR",
        "is_certified_rdc": False,
        "is_dc_conduction_result": False,
        "frequency_hz": float(args.freq_hz),
        "case_id": REQUIRED_CASE_ID,
        "case_status": required_case.get("case_status"),
        "r_ac_equivalent_ohm": r_ac_low,
        "r_ac_mohm": lowfreq_mohm,
        "raw_solid_loss_w": _safe_float((req_row or {}).get("raw_solid_loss_w")) if req_row else None,
        "amplitude_a": _safe_float((req_row or {}).get("amplitude_a")) if req_row else float(args.current_a),
        "amplitude_convention": "peak_phasor_AEDT_assign_current_numeric",
        "loss_convention": "R_ac = 2*P_solid_w/I_peak^2 (time-average loss, peak phasor)",
        "comparisons": comparisons,
        "optional_higher_lowfreq": optional_block,
        "source_note": (
            "Quasi-DC low-frequency EddyCurrent anchor only. At 100 Hz the skin depth (~6.61 mm) is ~189x the 35 um "
            "copper thickness (t/delta ~0.0053), so eddy/proximity losses are small but nonzero; numerical rounding "
            "and the coarse mesh bound the accuracy. Do NOT call this value a certified DC resistance: a real DC "
            "Conduction solve (with KCL/terminal power/voltage checks) was not executed in V0.1.7."
        ),
    }

    limitations = [
        "Low-frequency EddyCurrent at 100 Hz is a quasi-DC anchor only: it is NOT a DC Conduction solve and NOT a certified R_dc.",
        "At 100 Hz the skin depth is ~6.61 mm vs 0.035 mm copper thickness (t/delta ~0.0053); eddy/proximity effects are physically tiny but nonzero, and solver numerical rounding limits how small a frequency trend can be resolved.",
        "Single coarse mesh (0.20 mm max edge inside copper, 150k max elements) identical to V0.1.4; no multi-level mesh convergence at low frequency, so R_ac(100 Hz) inherits coarse-mesh discretization error.",
        "R_ac = 2*P_solid/I_peak^2 uses the peak-phasor convention; the low-frequency point is consistent with the 1-D DC-scale references (supports, does not prove) the convention. No DC Conduction solve, terminal voltage/KCL or power-balance extraction was performed.",
        "Simplified coupon only: two 12x3x0.035 mm copper strips + two plated via barrels; no capture pads, antipads, solder mask, dielectric loss, core, temperature dependence or surface roughness.",
        "Optional 1 kHz is attempted only if 100 Hz solved and remaining total budget/memory permit; it is never retried. A 100 Hz failure stops the run without retry.",
        "Old V0.1.4/V0.1.5/V0.1.6 summaries are read-only and unchanged; this V0.1.7 low-frequency anchor is not merged into the V0.1.6 campaign status.",
        "Raw .aedt/.aedtresults files are deleted after per-file SHA-256/size manifests; only compact evidence remains in this JSON/MD summary.",
        "Hardware remains NOT_RELEASED; no fabrication, insulation, thermal or energization claim is made.",
    ]

    summary: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "run_id": run_id,
        "campaign_label": CAMPAIGN_LABEL,
        "status": status,
        "status_reason": status_reason,
        "status_qualifier": "QUASI_DC_LOWFREQUENCY_EDDYCURRENT_ANCHOR_NOT_DC_CONDUCTION",
        "verified_live": False,
        "is_solver_result": False,
        "has_live_loss_result": has_live_loss_result,
        "is_certified_rdc": False,
        "anchor_kind": "LOW_FREQUENCY_EDDYCURRENT_QUASI_DC",
        "hardware_release_status": HARDWARE_RELEASE_STATUS,
        "source_tier": "L3_MAXWELL_3D_LIVE_LOWFREQ_ANCHOR",
        "solver": "Ansys Maxwell 3D EddyCurrent (PyAEDT) low-frequency live attempt",
        "generated_at_utc": utc_now(),
        "started_at_utc": started_at_utc,
        "finished_at_utc": finished_at_utc,
        "elapsed_s": elapsed_total,
        "budget": {
            "total_budget_s": total_budget_s,
            "hard_budget_cap_s": HARD_BUDGET_CAP_S,
            "case_timebox_s": float(args.case_timebox_s),
            "cleanup_reserve_s": CLEANUP_RESERVE_S,
            "optional_min_budget_s": float(args.optional_min_budget_s),
            "memory_gate_gb": float(args.memory_gate_gb),
            "elapsed_s": elapsed_total,
            "budget_respected": budget_respected,
            "remaining_s": round(max(0.0, total_budget_s - elapsed_total), 2),
        },
        "harness": harness,
        "model": model,
        "geometry": geometry,
        "operating_point": operating_point,
        "references": references,
        "cases": cases,
        "lowfreq_anchor": lowfreq_anchor,
        "anchor_checks": anchor_checks,
        "failed_postchecks": failed_postchecks,
        "postchecks_passed": not failed_postchecks,
        "postchecks_not_performed": [
            "real DC Conduction solve for a certified R_dc (V0.1.6 plan only; not executed)",
            "multi-level mesh convergence at 100 Hz / 1 kHz",
            "terminal current balance (KCL), via current split and terminal voltage/power balance extraction",
            "RMS-vs-peak excitation confirmation by an independent DC Conduction power comparison",
            "separate fine-mesh low-frequency point (0.15 mm mesh)",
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
            "old_v016_status": v016.get("status"),
            "note": (
                "V0.1.4 UNVERIFIED_LIVE, V0.1.5 FAILED and V0.1.6 VERIFIED_LIVE_BENCHMARK summaries are read-only "
                "historical evidence; this V0.1.7 low-frequency addendum does not change them or their validators."
            ),
        },
        "limitations": limitations,
    }
    return summary


# ---------------------------------------------------------------------------
# Independent read-only validator (also exposed via --validate-only)
# ---------------------------------------------------------------------------
def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _close(a: float, b: float, rel: float = 1e-9, abs_tol: float = 1e-15) -> bool:
    return math.isclose(float(a), float(b), rel_tol=rel, abs_tol=abs_tol)


def independent_validate_summary(
    summary: Any,
    *,
    raw_size_bytes: int | None = None,
    max_bytes: int = MAX_SUMMARY_BYTES,
) -> dict[str, Any]:
    """Re-derive arithmetic, evidence and cleanup consistency from the summary itself.

    Read-only: takes a parsed summary dict and never writes or mutates it.  This
    validator does NOT certify R_dc, a benchmark or hardware release; it only checks
    that the artifact is internally consistent with its own evidence and rules.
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
            "physical_scope_note": "ARTIFACT_CONSISTENT only means internal evidence/arithmetic consistency; it never certifies R_dc or hardware release.",
        }
    s = summary
    required_keys = (
        "schema_version", "run_id", "campaign_label", "status", "status_reason", "status_qualifier",
        "verified_live", "is_solver_result", "has_live_loss_result", "is_certified_rdc", "anchor_kind",
        "hardware_release_status", "generated_at_utc", "harness", "model", "geometry", "operating_point",
        "references", "cases", "lowfreq_anchor", "anchor_checks", "failed_postchecks", "raw_cleanup_totals",
        "cleanup_and_process_proof", "scope_isolation", "limitations",
    )
    check("required_top_level_keys", all(k in s for k in required_keys), [k for k in required_keys if k not in s])
    check("schema_version", s.get("schema_version") == SCHEMA_VERSION, s.get("schema_version"))
    check("campaign_label", s.get("campaign_label") == CAMPAIGN_LABEL, s.get("campaign_label"))
    check("status_vocabulary", s.get("status") in (STATUS_UNVERIFIED_LIVE, STATUS_FAILED), s.get("status"))
    check("verified_live_false", s.get("verified_live") is False, s.get("verified_live"))
    check("is_solver_result_false", s.get("is_solver_result") is False, s.get("is_solver_result"))
    check("not_certified_rdc", s.get("is_certified_rdc") is False, s.get("is_certified_rdc"))
    check("anchor_kind", s.get("anchor_kind") == "LOW_FREQUENCY_EDDYCURRENT_QUASI_DC", s.get("anchor_kind"))
    check("hardware_not_released", s.get("hardware_release_status") == HARDWARE_RELEASE_STATUS, s.get("hardware_release_status"))
    check("status_qualifier", s.get("status_qualifier") == "QUASI_DC_LOWFREQUENCY_EDDYCURRENT_ANCHOR_NOT_DC_CONDUCTION", s.get("status_qualifier"))
    check("summary_size_within_limit", raw_size_bytes is None or int(raw_size_bytes) < int(max_bytes), {"raw_size_bytes": raw_size_bytes, "max_bytes": max_bytes})

    cases = s.get("cases") if isinstance(s.get("cases"), list) else []
    check("cases_nonempty", len(cases) >= 1, len(cases))
    required_case = cases[0] if cases and isinstance(cases[0], dict) else {}
    check("first_case_is_required_100hz", required_case.get("case_id") == REQUIRED_CASE_ID and required_case.get("required") is True and _is_number(required_case.get("frequency_hz")) and _close(required_case.get("frequency_hz"), 100.0, rel=1e-9), {"case_id": required_case.get("case_id"), "frequency_hz": required_case.get("frequency_hz")})

    refs = s.get("references") if isinstance(s.get("references"), dict) else {}
    analytical = refs.get("analytical_l0") if isinstance(refs.get("analytical_l0"), dict) else {}
    naive_ohm = _safe_float(((analytical.get("naive_v014_style") or {}).get("r_dc_naive_total_ohm")))
    ladder_ohm = _safe_float(((analytical.get("ladder_1d_series_parallel") or {}).get("r_dc_ladder_opt_ohm")))
    check("analytical_naive_ref_present", bool(naive_ohm and naive_ohm > 0), naive_ohm)
    check("analytical_ladder_ref_present", bool(ladder_ohm and ladder_ohm > 0), ladder_ohm)
    v014 = refs.get("v014_100k") if isinstance(refs.get("v014_100k"), dict) else {}
    v014_r = _safe_float(v014.get("r_ac_equivalent_ohm"))
    check("v014_reference_present", bool(v014_r and v014_r > 0), v014_r)

    # ---- per-case checks ----
    case_statuses: dict[str, Any] = {}
    cleanup_list: list[dict[str, Any]] = []
    for idx, case in enumerate(cases):
        if not isinstance(case, dict):
            check(f"case[{idx}]_is_object", False)
            continue
        cid = str(case.get("case_id"))
        st = case.get("case_status")
        case_statuses[cid] = st
        check(f"case[{cid}]_status_vocabulary", st in ALLOWED_CASE_STATUSES, st)
        check(f"case[{cid}]_frequency_positive", _is_number(case.get("frequency_hz")) and float(case["frequency_hz"]) > 0, case.get("frequency_hz"))
        if cid == OPTIONAL_CASE_ID and st != "NOT_PLANNED":
            check(f"case[{cid}]_frequency_is_1khz", _is_number(case.get("frequency_hz")) and _close(case.get("frequency_hz"), 1000.0, rel=1e-9), case.get("frequency_hz"))
        if st in ("NOT_RUN", "SKIPPED_BUDGET", "SKIPPED_MEMORY", "NOT_PLANNED"):
            check(f"case[{cid}]_not_attempted_no_results", case.get("attempted") is False and (case.get("results") or []) == [], {"attempted": case.get("attempted"), "results_len": len(case.get("results") or [])})
            check(f"case[{cid}]_not_attempted_has_reason", bool(case.get("failure_reason")), case.get("failure_reason"))
            continue
        if st not in ("SOLVED", "FAILED", "TIMEOUT"):
            continue
        check(f"case[{cid}]_attempted_true", case.get("attempted") is True, case.get("attempted"))
        solve = case.get("solve") if isinstance(case.get("solve"), dict) else {}
        harness = case.get("harness") if isinstance(case.get("harness"), dict) else {}
        if st == "SOLVED":
            check(f"case[{cid}]_solve_flags", solve.get("analyze_returned") is True and solve.get("is_solved") is True and solve.get("solve_completed") is True, {"analyze_returned": solve.get("analyze_returned"), "is_solved": solve.get("is_solved"), "solve_completed": solve.get("solve_completed")})
            check(f"case[{cid}]_analyze_called_once", solve.get("analyze_called") is True and solve.get("analyze_calls") == 1, {"analyze_called": solve.get("analyze_called"), "analyze_calls": solve.get("analyze_calls")})
            check(f"case[{cid}]_runner_status", solve.get("runner_status") == RUNNER_STATUS_UNVERIFIED_LIVE, solve.get("runner_status"))
            check(f"case[{cid}]_solved_flag_and_no_explicit_error", case.get("solved") is True and case.get("explicit_solver_error") is False, {"solved": case.get("solved"), "explicit_solver_error": case.get("explicit_solver_error")})
            rows = case.get("results") if isinstance(case.get("results"), list) else []
            check(f"case[{cid}]_one_result_row", len(rows) == 1 and isinstance(rows[0], dict), len(rows))
            row = rows[0] if rows and isinstance(rows[0], dict) else {}
            loss = _safe_float(row.get("raw_solid_loss_w"))
            amp = _safe_float(row.get("amplitude_a"))
            r_ac = _safe_float(row.get("r_ac_equivalent_ohm"))
            recomputed = (2.0 * loss / (amp * amp)) if (loss and amp and amp > 0) else None
            check(f"case[{cid}]_raw_loss_frequency_matches", _is_number(row.get("frequency_hz")) and _close(row.get("frequency_hz"), case.get("frequency_hz"), rel=1e-9), {"row_freq": row.get("frequency_hz"), "case_freq": case.get("frequency_hz")})
            check(f"case[{cid}]_raw_loss_positive_and_finite", bool(loss and loss > 0), loss)
            check(f"case[{cid}]_amplitude_positive", bool(amp and amp > 0), amp)
            check(f"case[{cid}]_r_ac_finite_positive", bool(r_ac and r_ac > 0), r_ac)
            check(f"case[{cid}]_r_ac_rederived_from_solidloss", bool(recomputed is not None and r_ac is not None and _close(recomputed, r_ac, rel=1e-9)), {"recomputed_ohm": recomputed, "recorded_ohm": r_ac})
            check(f"case[{cid}]_r_ac_mohm_consistent", bool(r_ac is not None and _is_number(row.get("r_ac_mohm")) and _close(row.get("r_ac_mohm"), r_ac * 1e3, rel=1e-9)), {"r_ac_mohm": row.get("r_ac_mohm")})
            check(f"case[{cid}]_convention_declared", "peak" in str(row.get("amplitude_convention", "")).lower() and "2*P" in str(row.get("loss_convention", "")).replace(" ", ""), {"amplitude_convention": row.get("amplitude_convention"), "loss_convention": row.get("loss_convention")})
            check(f"case[{cid}]_geometry_signature_v014_match", case.get("geometry_signature_matches_reference_v014") is True, case.get("geometry_signature_matches_reference_v014"))
            # postchecks
            pc = case.get("postchecks") if isinstance(case.get("postchecks"), dict) else {}
            required_pc = {k: v for k, v in pc.items() if isinstance(v, dict) and v.get("required")}
            failed_pc = sorted(k for k, v in required_pc.items() if not v.get("passed"))
            check(f"case[{cid}]_failed_postchecks_consistent", failed_pc == sorted(case.get("failed_postchecks") or []) and case.get("postchecks_passed") == (not failed_pc), {"computed_failed": failed_pc, "stored_failed": case.get("failed_postchecks"), "postchecks_passed": case.get("postchecks_passed")})
            check(f"case[{cid}]_core_evidence_postchecks_passed", all(pc.get(k, {}).get("passed") is True for k in ("solve_completed", "normal_completion_message", "adaptive_mesh_converged", "mesh_statistics_captured", "raw_loss_points_complete", "r_ac_finite_positive", "geometry_mesh_settings_recorded", "energy_posterior")), failed_pc)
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
            pct_err = _safe_float((case.get("geometry_mesh_settings") or {}).get("percent_error"))
            check(f"case[{cid}]_energy_posterior_rederived", bool(energy.get("passed") is True and ee is not None and de is not None and pct_err is not None and ee <= pct_err + 1e-9 and de <= pct_err + 1e-9 and isinstance(last.get("tetrahedra"), int) and last.get("tetrahedra") > 0 and _is_number(last.get("total_energy_j")) and last.get("total_energy_j") > 0), {"energy_error_pct": ee, "delta_energy_pct": de, "percent_error": pct_err, "last_pass": last})
            conv = mc.get("convergence") if isinstance(mc.get("convergence"), dict) else {}
            cp, mp = conv.get("completed_passes"), conv.get("max_passes")
            check(f"case[{cid}]_convergence_passes_consistent", isinstance(cp, int) and isinstance(mp, int) and 1 <= cp <= mp and len(passes) == cp, {"completed": cp, "max": mp, "passes_len": len(passes)})
            # setup readback
            gms = case.get("geometry_mesh_settings") if isinstance(case.get("geometry_mesh_settings"), dict) else {}
            rb = gms.get("setup_props_readback") if isinstance(gms.get("setup_props_readback"), dict) else {}
            expected_freq_str = hz_to_aedt_string(float(case.get("frequency_hz")))
            check(f"case[{cid}]_setup_readback_frequency", rb.get("Frequency") == expected_freq_str, {"readback": rb.get("Frequency"), "expected": expected_freq_str})
            model_cfg_v = ((s.get("model") or {}).get("config") or {}) if isinstance(s.get("model"), dict) else {}
            exp_len_mm = (_safe_float(model_cfg_v.get("mesh_max_length_m")) * 1e3) if _is_number(model_cfg_v.get("mesh_max_length_m")) else None
            check(f"case[{cid}]_mesh_length_max_elements", _is_number(gms.get("mesh_max_length_mm")) and exp_len_mm is not None and _close(gms.get("mesh_max_length_mm"), exp_len_mm, rel=1e-9) and gms.get("mesh_max_elements") == model_cfg_v.get("mesh_max_elements") and gms.get("cores") == model_cfg_v.get("cores"), {"mesh_max_length_mm": gms.get("mesh_max_length_mm"), "expected_mesh_max_length_mm": exp_len_mm, "mesh_max_elements": gms.get("mesh_max_elements"), "cores": gms.get("cores"), "model_config": {"mesh_max_length_m": model_cfg_v.get("mesh_max_length_m"), "mesh_max_elements": model_cfg_v.get("mesh_max_elements"), "cores": model_cfg_v.get("cores")}})
            check(f"case[{cid}]_raw_sd_files_hashed", bool(isinstance(case.get("raw_extraction"), dict) and case["raw_extraction"].get("sd_files") and all(isinstance(f, dict) and isinstance(f.get("sha256"), str) and _SHA256_RE.match(f["sha256"]) and isinstance(f.get("size_bytes"), int) and f["size_bytes"] >= 0 for f in case["raw_extraction"]["sd_files"])), len((case.get("raw_extraction") or {}).get("sd_files") or []))
            check(f"case[{cid}]_delivered_runtime_solution_type", harness.get("solution_type_runtime") == "AC Magnetic", harness.get("solution_type_runtime"))
            check(f"case[{cid}]_aedt_normal_completion_message", any("normal completion of simulation" in m.lower() for m in (solve.get("aedt_messages_tail") or [])), solve.get("aedt_messages_tail"))
        else:
            check(f"case[{cid}]_not_solved_flag", case.get("solved") is False, case.get("solved"))
            check(f"case[{cid}]_failed_has_reason", bool(case.get("failure_reason")), case.get("failure_reason"))
            check(f"case[{cid}]_failed_has_no_results", (case.get("results") or []) == [], len(case.get("results") or []))
        # cleanup manifest checks for every attempted case
        cu = case.get("raw_cleanup") if isinstance(case.get("raw_cleanup"), dict) else None
        cleanup_ok = False
        if isinstance(cu, dict):
            cleanup_list.append(cu)
            files = cu.get("deleted_files") if isinstance(cu.get("deleted_files"), list) else []
            files_shaped = all(
                isinstance(f, dict)
                and isinstance(f.get("relative_path"), str)
                and f["relative_path"]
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
                and workdir_label.startswith("<TEMP>/" + WORKDIR_PREFIX)
                and cu.get("allowed_root") == "<TEMP>"
                and harness.get("temp_dir_removed_after_cleanup") is True
            )
        check(f"case[{cid}]_raw_cleanup_manifest_consistent", cleanup_ok, {"deleted_file_count": (cu or {}).get("deleted_file_count"), "total_bytes_deleted": (cu or {}).get("total_bytes_deleted"), "removed": (cu or {}).get("removed")})
        # process proof per case
        pb = harness.get("pids_before") if isinstance(harness.get("pids_before"), dict) else {}
        pa = harness.get("pids_after") if isinstance(harness.get("pids_after"), dict) else {}
        lp = harness.get("leftover_pids") if isinstance(harness.get("leftover_pids"), dict) else {}
        new_left = _new_pids(pa, pb) if pb and pa else {}
        check(f"case[{cid}]_process_cleanup_ok", bool(harness.get("process_cleanup_ok") is True and not any((lp or {}).values()) and not any(new_left.values()) and isinstance(harness.get("memory_before"), dict) and isinstance(harness.get("memory_after"), dict)), {"process_cleanup_ok": harness.get("process_cleanup_ok"), "leftover_pids": lp})
        check(f"case[{cid}]_no_timeout_on_solved", st != "SOLVED" or harness.get("timed_out") is False, harness.get("timed_out"))

    # ---- lowfreq anchor / comparisons re-derivation ----
    anchor = s.get("lowfreq_anchor") if isinstance(s.get("lowfreq_anchor"), dict) else {}
    anchor_checks = s.get("anchor_checks") if isinstance(s.get("anchor_checks"), dict) else {}
    req_rows = required_case.get("results") if isinstance(required_case.get("results"), list) else []
    req_row = req_rows[0] if req_rows and isinstance(req_rows[0], dict) else {}
    r_ac_low = _safe_float(anchor.get("r_ac_equivalent_ohm"))
    check("anchor_frequency_100hz", _is_number(anchor.get("frequency_hz")) and _close(anchor.get("frequency_hz"), 100.0, rel=1e-9), anchor.get("frequency_hz"))
    check("anchor_kind_not_certified", anchor.get("kind") == "QUASI_DC_LOWFREQUENCY_EDDYCURRENT_ANCHOR" and anchor.get("is_certified_rdc") is False and anchor.get("is_dc_conduction_result") is False, {"kind": anchor.get("kind")})
    req_r_ac = _safe_float(req_row.get("r_ac_equivalent_ohm")) if req_row else None
    if r_ac_low is None:
        check("anchor_matches_required_case_result", not req_row or req_r_ac is None, {"anchor_r_ac": None, "case_r_ac": req_r_ac})
    else:
        check("anchor_matches_required_case_result", bool(req_row and req_r_ac is not None and _close(r_ac_low, req_row.get("r_ac_equivalent_ohm"), rel=1e-12) and _close(anchor.get("raw_solid_loss_w"), req_row.get("raw_solid_loss_w"), rel=1e-12)), {"anchor_r_ac": r_ac_low, "case_r_ac": req_r_ac})
    comps = anchor.get("comparisons") if isinstance(anchor.get("comparisons"), dict) else {}
    if r_ac_low is None:
        opt_block = anchor.get("optional_higher_lowfreq") if isinstance(anchor.get("optional_higher_lowfreq"), dict) else {}
        check("no_lowfreq_result_no_comparisons", comps == {} and _safe_float(opt_block.get("r_ac_equivalent_ohm")) is None and required_case.get("case_status") != "SOLVED", {"comparisons_keys": sorted(comps.keys()), "required_case_status": required_case.get("case_status")})
    elif naive_ohm and ladder_ohm:
        c_naive = comps.get("vs_naive_1d_segments") or {}
        c_ladder = comps.get("vs_ladder_1d_opt") or {}
        naive_ratio = r_ac_low / naive_ohm
        ladder_ratio = r_ac_low / ladder_ohm
        check("comparison_naive_rederived", bool(_is_number(c_naive.get("ratio")) and _close(c_naive.get("ratio"), naive_ratio, rel=1e-9) and _close(c_naive.get("relative_difference_pct"), (naive_ratio - 1.0) * 100.0, rel=1e-9, abs_tol=1e-9)), {"stored": c_naive.get("ratio"), "recomputed": naive_ratio})
        check("comparison_ladder_rederived", bool(_is_number(c_ladder.get("ratio")) and _close(c_ladder.get("ratio"), ladder_ratio, rel=1e-9) and _close(c_ladder.get("relative_difference_pct"), (ladder_ratio - 1.0) * 100.0, rel=1e-9, abs_tol=1e-9)), {"stored": c_ladder.get("ratio"), "recomputed": ladder_ratio})
        # anchor checks vs re-derived values
        ac_naive = anchor_checks.get("lowfreq_within_5pct_of_naive_1d") or {}
        ac_ladder = anchor_checks.get("lowfreq_within_5pct_of_ladder_1d") or {}
        check("anchor_check_naive_band_rederived", bool(ac_naive.get("passed") == (abs(naive_ratio - 1.0) <= LOWFREQ_PLAUSIBILITY_BAND_REL + 1e-12) and ac_naive.get("required") is True), {"stored_passed": ac_naive.get("passed"), "ratio": naive_ratio})
        check("anchor_check_ladder_band_rederived", bool(ac_ladder.get("passed") == (abs(ladder_ratio - 1.0) <= LOWFREQ_PLAUSIBILITY_BAND_REL + 1e-12) and ac_ladder.get("required") is True), {"stored_passed": ac_ladder.get("passed"), "ratio": ladder_ratio})
        c_v014 = comps.get("vs_v014_100khz_coarse") or {}
        if v014_r:
            ratio = r_ac_low / v014_r
            check("comparison_v014_100k_rederived", bool(_is_number(c_v014.get("ratio")) and _close(c_v014.get("ratio"), ratio, rel=1e-9) and c_v014.get("r_ac_reference_ge_lowfreq") == (v014_r >= r_ac_low)), {"stored_ratio": c_v014.get("ratio"), "recomputed_ratio": ratio})
            ac_order = anchor_checks.get("r_ac_100khz_v014_coarse_ge_lowfreq") or {}
            check("anchor_check_100khz_ge_lowfreq_rederived", bool(ac_order.get("passed") == (v014_r >= r_ac_low) and ac_order.get("required") is True), {"stored_passed": ac_order.get("passed"), "v014_ge_low": v014_r >= r_ac_low})
        # optional 1 kHz comparisons if solved
        opt = anchor.get("optional_higher_lowfreq") if isinstance(anchor.get("optional_higher_lowfreq"), dict) else {}
        opt_r = _safe_float(opt.get("r_ac_equivalent_ohm"))
        if opt.get("case_status") == "SOLVED" and opt_r is not None:
            vs100 = opt.get("vs_100hz") if isinstance(opt.get("vs_100hz"), dict) else {}
            check("optional_1khz_vs_100hz_rederived", bool(_is_number(vs100.get("r_ac_1khz_over_100hz")) and _close(vs100.get("r_ac_1khz_over_100hz"), opt_r / r_ac_low, rel=1e-9) and vs100.get("r_ac_1khz_ge_100hz") == (opt_r >= r_ac_low)), {"stored": vs100.get("r_ac_1khz_over_100hz"), "recomputed": opt_r / r_ac_low})
    else:
        check("anchor_comparisons_available", False, "low-frequency result exists but analytical references are missing")

    # ---- cleanup totals / process proof / scope isolation ----
    totals = s.get("raw_cleanup_totals") if isinstance(s.get("raw_cleanup_totals"), dict) else {}
    sum_files = int(sum(int(cu.get("deleted_file_count", 0) or 0) for cu in cleanup_list))
    sum_bytes = int(sum(int(cu.get("total_bytes_deleted", 0) or 0) for cu in cleanup_list))
    check("cleanup_totals_rederived", bool(totals.get("deleted_file_count") == sum_files and totals.get("total_bytes_deleted") == sum_bytes and totals.get("executed_cases_with_cleanup") == len(cleanup_list) and totals.get("all_removed") == (bool(cleanup_list) and all(cu.get("removed") is True for cu in cleanup_list))), {"files": sum_files, "bytes": sum_bytes, "stored": {k: totals.get(k) for k in ("deleted_file_count", "total_bytes_deleted", "executed_cases_with_cleanup", "all_removed")}})
    proof = s.get("cleanup_and_process_proof") if isinstance(s.get("cleanup_and_process_proof"), dict) else {}
    harness = s.get("harness") if isinstance(s.get("harness"), dict) else {}
    pb = harness.get("pids_before") if isinstance(harness.get("pids_before"), dict) else {}
    pa = harness.get("pids_after") if isinstance(harness.get("pids_after"), dict) else {}
    leftover = _new_pids(pa, pb) if pa and pb else {}
    check("process_proof_rederived", bool(proof.get("process_names_checked") == list(PROCESS_NAMES) and proof.get("no_residual_aedt_processes") is True and proof.get("process_cleanup_ok") is True and not any(leftover.values()) and not any((proof.get("leftover_pids_after_run") or {}).values()) and proof.get("pids_after_run") == pa and proof.get("pids_before_run") == pb and proof.get("all_workdirs_removed") is True and proof.get("total_deleted_files") == sum_files and proof.get("total_bytes_deleted") == sum_bytes), {"process_names_checked": proof.get("process_names_checked"), "leftover_recomputed": leftover, "proof_total_bytes": proof.get("total_bytes_deleted"), "sum_bytes": sum_bytes})
    iso = s.get("scope_isolation") if isinstance(s.get("scope_isolation"), dict) else {}
    old = iso.get("old_summaries_read_only") if isinstance(iso.get("old_summaries_read_only"), dict) else {}
    old_before = old.get("before") if isinstance(old.get("before"), list) else []
    old_after = old.get("after") if isinstance(old.get("after"), list) else []
    check("old_summaries_unchanged_proof", bool(iso.get("merged_into_old_campaign_status") is False and old.get("unchanged") is True and old_before == old_after and len(old_after) == len(OLD_SUMMARY_RELPATHS) and all(item.get("exists") is True and isinstance(item.get("sha256"), str) and _SHA256_RE.match(item["sha256"]) for item in old_after)), {"unchanged": old.get("unchanged"), "count": len(old_after)})

    # ---- budget / status consistency ----
    budget = s.get("budget") if isinstance(s.get("budget"), dict) else {}
    elapsed = _safe_float(budget.get("elapsed_s"))
    total_b = _safe_float(budget.get("total_budget_s"))
    check("budget_within_700s", bool(elapsed is not None and total_b is not None and total_b <= HARD_BUDGET_CAP_S + 1e-9 and elapsed <= total_b + 1e-6 and budget.get("budget_respected") is True and (anchor_checks.get("total_budget_respected") or {}).get("passed") is True), {"elapsed_s": elapsed, "total_budget_s": total_b})
    # failed_postchecks recomputed from required case + required anchor checks + budget
    recomputed_failed: list[str] = []
    for name in required_case.get("failed_postchecks") or []:
        recomputed_failed.append(str(name))
    for name, item in anchor_checks.items():
        if isinstance(item, dict) and item.get("required") and not item.get("passed") and name not in recomputed_failed:
            recomputed_failed.append(name)
    if not budget.get("budget_respected", False) and "total_budget_respected" not in recomputed_failed:
        recomputed_failed.append("total_budget_respected")
    check("failed_postchecks_consistent", sorted(recomputed_failed) == sorted(str(x) for x in (s.get("failed_postchecks") or [])) and s.get("postchecks_passed") == (not recomputed_failed), {"recomputed": recomputed_failed, "stored": s.get("failed_postchecks")})
    status = s.get("status")
    has_live = s.get("has_live_loss_result")
    if status == STATUS_UNVERIFIED_LIVE:
        check("status_unverified_live_requires_solved_100hz", bool(required_case.get("case_status") == "SOLVED" and required_case.get("solved") is True and r_ac_low is not None and r_ac_low > 0 and has_live is True and anchor_checks.get("required_100hz_lowfreq_solved", {}).get("passed") is True), {"required_status": required_case.get("case_status"), "r_ac_low": r_ac_low, "has_live_loss_result": has_live})
    elif status == STATUS_FAILED:
        check("status_failed_consistent", bool(required_case.get("solved") is not True and has_live is False and anchor_checks.get("required_100hz_lowfreq_solved", {}).get("passed") is False), {"required_solved": required_case.get("solved"), "has_live_loss_result": has_live})
    check("status_reason_nonempty", isinstance(s.get("status_reason"), str) and len(s.get("status_reason")) > 20, s.get("status_reason"))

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
        "lowfreq_anchor_summary": {
            "frequency_hz": anchor.get("frequency_hz"),
            "r_ac_mohm": anchor.get("r_ac_mohm"),
            "within_5pct_ladder": (anchor_checks.get("lowfreq_within_5pct_of_ladder_1d") or {}).get("passed"),
            "within_5pct_naive": (anchor_checks.get("lowfreq_within_5pct_of_naive_1d") or {}).get("passed"),
            "r_ac_100khz_v014_ge_lowfreq": (anchor_checks.get("r_ac_100khz_v014_coarse_ge_lowfreq") or {}).get("passed"),
        },
        "physical_scope_note": (
            "ARTIFACT_CONSISTENT validates internal arithmetic, evidence, cleanup and status consistency only. It does NOT "
            "certify R_dc, a calibration benchmark or hardware release: 100 Hz low-frequency EddyCurrent is a quasi-DC "
            "anchor, not a DC Conduction solve."
        ),
    }


# ---------------------------------------------------------------------------
# Compactness / schema / Markdown
# ---------------------------------------------------------------------------
def _json_text(payload: dict[str, Any], *, indent: int = 2) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=indent, allow_nan=False) + "\n"


def ensure_compact_summary(summary: dict[str, Any], max_bytes: int = MAX_SUMMARY_BYTES) -> dict[str, Any]:
    def _size() -> int:
        return len(_json_text(summary).encode("utf-8"))

    if _size() <= max_bytes - 1024:
        return summary
    summary.setdefault("compactness_adjustments", [])
    for case in summary.get("cases") or []:
        if not isinstance(case, dict):
            continue
        mc = case.get("mesh_and_convergence") if isinstance(case.get("mesh_and_convergence"), dict) else {}
        if isinstance(mc.get("statistics_raw_text"), str) and len(mc["statistics_raw_text"]) > 1200:
            mc["statistics_raw_text"] = mc["statistics_raw_text"][-1200:]
            summary["compactness_adjustments"].append(f"{case.get('case_id')}.statistics_raw_text trimmed")
        if isinstance(mc.get("convergence_text_tail"), str) and len(mc["convergence_text_tail"]) > 800:
            mc["convergence_text_tail"] = mc["convergence_text_tail"][-800:]
            summary["compactness_adjustments"].append(f"{case.get('case_id')}.convergence_text_tail trimmed")
        if isinstance(case.get("child_log_tail"), list) and len(case["child_log_tail"]) > 15:
            case["child_log_tail"] = case["child_log_tail"][-15:]
            summary["compactness_adjustments"].append(f"{case.get('case_id')}.child_log_tail trimmed")
        if isinstance(case.get("checkpoints"), list) and len(case["checkpoints"]) > 10:
            case["checkpoints"] = case["checkpoints"][-10:]
            summary["compactness_adjustments"].append(f"{case.get('case_id')}.checkpoints trimmed")
    return summary


def validate_summary_schema(summary: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    if not isinstance(summary, dict):
        return ["summary must be a JSON object"]
    required = (
        "schema_version", "run_id", "campaign_label", "status", "status_reason", "verified_live",
        "is_solver_result", "has_live_loss_result", "is_certified_rdc", "hardware_release_status",
        "harness", "model", "geometry", "operating_point", "references", "cases", "lowfreq_anchor",
        "anchor_checks", "failed_postchecks", "raw_cleanup_totals", "cleanup_and_process_proof",
        "scope_isolation", "limitations", "independent_validation",
    )
    for key in required:
        if key not in summary:
            problems.append(f"missing required key: {key}")
    if summary.get("schema_version") != SCHEMA_VERSION:
        problems.append(f"schema_version must be {SCHEMA_VERSION!r}")
    if summary.get("status") not in (STATUS_UNVERIFIED_LIVE, STATUS_FAILED):
        problems.append(f"status must be {STATUS_UNVERIFIED_LIVE!r} or {STATUS_FAILED!r}")
    if summary.get("verified_live") is not False:
        problems.append("verified_live must be false")
    if summary.get("is_solver_result") is not False:
        problems.append("is_solver_result must be false")
    if summary.get("is_certified_rdc") is not False:
        problems.append("is_certified_rdc must be false")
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
    anchor = s.get("lowfreq_anchor") or {}
    comps = anchor.get("comparisons") or {}
    checks = s.get("anchor_checks") or {}
    cases = s.get("cases") or []
    req = cases[0] if cases and isinstance(cases[0], dict) else {}
    opt = next((c for c in cases[1:] if isinstance(c, dict)), None)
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
    v016 = refs.get("v016_complete") or {}
    lines: list[str] = []
    add = lines.append

    add(f"# Maxwell 3D EddyCurrent 2via coupon 低频/准直流电阻锚点（{CAMPAIGN_LABEL}）")
    add("")
    add(f"- 生成时间（UTC）：{s.get('generated_at_utc')}")
    add(f"- run_id：`{s.get('run_id')}`；campaign：`{s.get('campaign_label')}`")
    add(f"- **状态：`{s.get('status')}`** — {s.get('status_reason')}")
    add(f"- `verified_live = {fmt(s.get('verified_live'))}`；`is_solver_result = {fmt(s.get('is_solver_result'))}`；`has_live_loss_result = {fmt(s.get('has_live_loss_result'))}`；`is_certified_rdc = {fmt(s.get('is_certified_rdc'))}`；**硬件：`{s.get('hardware_release_status')}`**")
    add(f"- 总耗时 {fmt(s.get('elapsed_s'))} s；预算 {fmt((s.get('budget') or {}).get('total_budget_s'))} s，`budget_respected = {fmt((s.get('budget') or {}).get('budget_respected'))}`；求解器预算上限 {HARD_BUDGET_CAP_S:g} s。")
    add("")
    add("> 口径声明：100 Hz 低频 EddyCurrent 是**准直流锚点**，不是 DC Conduction 求解，也不是经过认证的 `R_dc`；没有多级低频网格收敛、端子 KCL/功率平衡或端电压提取。简单 coupon（两层 12×3×0.035 mm 铜条 + 2 个电镀过孔桶），不是完整变压器/绕组/PCB。")
    add("")

    add("## 1. 结论速览")
    add("")
    add("| 项目 | 结果 |")
    add("|---|---|")
    if anchor.get("r_ac_mohm") is not None:
        add(f"| 100 Hz 准直流锚点 | raw SolidLoss = **{fmt(anchor.get('raw_solid_loss_w'))} W**；`R_ac = 2P/I_peak^2` = **{fmt(anchor.get('r_ac_mohm'))} mΩ**（I_peak = {fmt(anchor.get('amplitude_a'))} A） |")
    else:
        add("| 100 Hz 准直流锚点 | 无有限结果（详见失败证据） |")
    if comps:
        c = comps.get("vs_naive_1d_segments") or {}
        add(f"| vs naive 1-D 分段参考 {fmt(naive.get('r_dc_naive_total_mohm'))} mΩ | ratio {fmt(c.get('ratio'))}，相对差 {fmt(c.get('relative_difference_pct'))} %（5% 带内={fmt((checks.get('lowfreq_within_5pct_of_naive_1d') or {}).get('passed'))}） |")
        c = comps.get("vs_ladder_1d_opt") or {}
        add(f"| vs 改进 1-D 梯形/梯形串并联参考 {fmt(ladder.get('r_dc_ladder_opt_mohm'))} mΩ | ratio {fmt(c.get('ratio'))}，相对差 {fmt(c.get('relative_difference_pct'))} %（5% 带内={fmt((checks.get('lowfreq_within_5pct_of_ladder_1d') or {}).get('passed'))}） |")
        c = comps.get("vs_v014_100khz_coarse") or {}
        add(f"| vs V0.1.4 100 kHz coarse {fmt(v014.get('r_ac_mohm'))} mΩ | ratio {fmt(c.get('ratio'))}，相对差 {fmt(c.get('relative_difference_pct'))} %；`R_ac(100k) >= R_ac(low)` = **{fmt(c.get('r_ac_reference_ge_lowfreq'))}** |")
        c = comps.get("vs_v016_100khz_fine") or {}
        add(f"| vs V0.1.6 100 kHz fine {fmt(c.get('reference_mohm'))} mΩ | ratio {fmt(c.get('ratio'))}，相对差 {fmt(c.get('relative_difference_pct'))} %；100k fine >= low = {fmt(c.get('r_ac_reference_ge_lowfreq'))} |")
        c = comps.get("vs_v016_400khz_coarse") or {}
        add(f"| vs V0.1.6 400 kHz coarse {fmt(c.get('reference_mohm'))} mΩ | ratio {fmt(c.get('ratio'))}，相对差 {fmt(c.get('relative_difference_pct'))} % |")
        c = comps.get("vs_v016_400khz_fine") or {}
        add(f"| vs V0.1.6 400 kHz fine {fmt(c.get('reference_mohm'))} mΩ | ratio {fmt(c.get('ratio'))}，相对差 {fmt(c.get('relative_difference_pct'))} % |")
    add(f"| 必需后验检查失败项 | {', '.join(s.get('failed_postchecks') or []) or '无'} |")
    add(f"| 独立只读校验 | `{validation.get('verdict')}`（{validation.get('checks_passed')}/{validation.get('checks_total')} 项通过；只校验工件内部一致性，不认证 R_dc） |")
    add("")

    add("## 2. 求解器、模型与设置")
    add("")
    model = s.get("model") or {}
    gms = req.get("geometry_mesh_settings") or {}
    add(f"- 求解器：AEDT 请求 `{fmt(harness.get('aedt_version_requested'))}`，运行期 `{fmt(harness.get('aedt_version_id_runtime'))}`，PyAEDT `{fmt(harness.get('pyaedt_version'))}`，非图形 `{fmt(harness.get('non_graphical'))}`；请求 `EddyCurrent`，运行期 `solution_type = {fmt(harness.get('solution_type_runtime'))}`。")
    add(f"- 几何签名 `{fmt((s.get('geometry') or {}).get('geometry_signature_sha256'))}`；与 V0.1.4 匹配 = {fmt((s.get('geometry') or {}).get('matches_reference_v014'))}。")
    add(f"- 铜 `{fmt((model.get('material') or {}).get('name'))}`：σ 设置 {fmt((model.get('material') or {}).get('conductivity_s_per_m_set'))} S/m，回读 {fmt((model.get('material') or {}).get('conductivity_s_per_m_readback'))} S/m；结构 `{fmt(model.get('scope'))}`。")
    add(f"- 网格：`Length_Copper` max edge {fmt(req.get('mesh_max_length_mm'))} mm、max elements {fmt(req.get('mesh_max_elements'))}；`MaximumPasses=12`，`MinimumPasses=1`，`PercentError=1.0`，`cores=2`。")
    add(f"- 激励：`current_rms_a` 配置字段 = {fmt((s.get('operating_point') or {}).get('current_amplitude_a'))} A（AEDT 数值按峰值相量处理），`R_ac = 2*P_solid/I_peak^2`。")
    add("")

    add("## 3. 实际求解 case 与收敛证据")
    add("")
    add("| case | 频率 (Hz) | 状态 | analyze / is_solved | 总单元 | 铜 tets | passes | Energy Error (%) | Delta Energy (%) | solve (s) | 备注 |")
    add("|---|---|---|---|---|---|---|---|---|---|---|")
    for c in cases:
        if not isinstance(c, dict):
            continue
        sv = c.get("solve") or {}
        mc = c.get("mesh_and_convergence") or {}
        stats = mc.get("statistics") or {}
        objs = stats.get("objects") or {}
        top = objs.get("top_copper") or {}
        last = ((mc.get("energy_posterior") or {}).get("last_pass") or {})
        note = c.get("failure_reason") or ("通过" if c.get("postchecks_passed") else "后验失败: " + ", ".join(c.get("failed_postchecks") or []))
        add(
            f"| `{c.get('case_id')}` | {fmt(c.get('frequency_hz'))} | `{c.get('case_status')}` | "
            f"{fmt(sv.get('analyze_returned'))} / {fmt(sv.get('is_solved'))} | {fmt(stats.get('total_mesh_elements'))} | "
            f"{fmt(top.get('num_tets'))} | {len(mc.get('adaptive_passes') or [])} | {fmt(last.get('energy_error_pct'))} | "
            f"{fmt(last.get('delta_energy_pct'))} | {fmt(sv.get('solve_s'))} | {str(note)[:160]} |"
        )
    add("")
    for c in cases:
        if not isinstance(c, dict) or not c.get("attempted"):
            continue
        sv = c.get("solve") or {}
        h = c.get("harness") or {}
        cu = c.get("raw_cleanup") or {}
        mc = c.get("mesh_and_convergence") or {}
        add(f"- `{c.get('case_id')}`：`analyze_calls={sv.get('analyze_calls')}`，`runner_status={fmt(sv.get('runner_status'))}`，`solve_completed={fmt(sv.get('solve_completed'))}`；profile 收敛脚注 `{fmt(mc.get('profile_converged_footnote'))}`；自适应 passes `{mc.get('adaptive_passes')}`。")
        add(f"  - AEDT 消息：{sv.get('aedt_messages_tail')}")
        add(f"  - 进程：pids_before `{h.get('pids_before')}`；pids_after `{h.get('pids_after')}`；killed `{h.get('killed_pids')}`；leftover `{h.get('leftover_pids')}`；`process_cleanup_ok={fmt(h.get('process_cleanup_ok'))}`；`desktop_released={fmt(h.get('desktop_released'))}`；内存 before/after `{fmt((h.get('memory_before') or {}).get('available_physical_gb'))}`/`{fmt((h.get('memory_after') or {}).get('available_physical_gb'))}` GB。")
        add(f"  - 子进程退出码 `{fmt(h.get('child_exit_code'))}`；timed_out `{fmt(h.get('timed_out'))}`；timebox `{fmt(h.get('timebox_s'))}` s；最后 checkpoint `{fmt(h.get('last_checkpoint_stage'))}`；raw 清理 `{cu.get('status')}`，{cu.get('deleted_file_count')} 文件 / {cu.get('total_bytes_deleted')} B。")
    if opt is not None and not opt.get("attempted"):
        add(f"- `{opt.get('case_id')}`：未运行（`{opt.get('case_status')}`）— {opt.get('failure_reason')}")
    add("")

    add("## 4. 与解析/一维参考及 100 kHz/400 kHz 对比")
    add("")
    add("| 参考 | 值 (mΩ) | 来源/口径 |")
    add("|---|---|---|")
    add(f"| 100 Hz 低频 EddyCurrent 锚点 | **{fmt(anchor.get('r_ac_mohm'))}** | 本次 raw `.sd` SolidLoss，`2P/I_peak^2`，单粗网格 |")
    add(f"| V0.1.4 100 kHz coarse | {fmt(v014.get('r_ac_mohm'))} | 只读旧 summary，同几何/同 0.20 mm 网格 |")
    add(f"| V0.1.6 100 kHz fine | {fmt(((v016.get('cases') or {}).get('100k_fine') or {}).get('r_ac_mohm'))} | 只读旧 summary，0.15 mm 网格 |")
    add(f"| V0.1.6 400 kHz coarse/fine | {fmt(((v016.get('cases') or {}).get('400k_coarse') or {}).get('r_ac_mohm'))} / {fmt(((v016.get('cases') or {}).get('400k_fine') or {}).get('r_ac_mohm'))} | 只读旧 summary |")
    add(f"| naive 1-D 分段参考 | {fmt(naive.get('r_dc_naive_total_mohm'))} | L0 尺度参考，非 DC 求解/非验收锚点 |")
    add(f"| 改进 1-D 梯形串并联参考 | {fmt(ladder.get('r_dc_ladder_opt_mohm'))} | L0 合理性参考，非 DC 求解/非验收锚点 |")
    add("")
    skin_rows = analytical.get("skin_depth") or []
    if skin_rows:
        add("趋肤深度检查（L0，峰值/材料相同 σ=58 MS/m）：")
        add("")
        add("| 频率 (Hz) | δ (mm) | 最厚铜 (mm) | t/δ |")
        add("|---|---|---|---|")
        for r in skin_rows:
            add(f"| {fmt(r.get('frequency_hz'))} | {fmt(r.get('skin_depth_mm'))} | {fmt(r.get('thickest_copper_m') * 1e3 if r.get('thickest_copper_m') is not None else None)} | {fmt(r.get('thickness_over_skin_depth'))} |")
        add("")
    opt_anchor = anchor.get("optional_higher_lowfreq") or {}
    if opt_anchor.get("r_ac_mohm") is not None:
        add(f"- 可选 1 kHz 点：R_ac = {fmt(opt_anchor.get('r_ac_mohm'))} mΩ；相对 100 Hz 变化 {fmt(((opt_anchor.get('vs_100hz') or {}).get('relative_change_pct')))} %（若 100 Hz 有值）；状态 `{opt_anchor.get('case_status')}`。")
    add("")

    add("## 5. 锚点检查")
    add("")
    add("| 检查 | 必需 | 通过 | 详情 |")
    add("|---|---|---|---|")
    for name, item in checks.items():
        if not isinstance(item, dict):
            continue
        detail = item.get("detail")
        if not isinstance(detail, str):
            detail = json.dumps(detail, ensure_ascii=False)
        add(f"| `{name}` | {fmt(item.get('required'))} | {fmt(item.get('passed'))} | {detail.replace('|', '/')[:320]} |")
    add("")
    add(f"- 未执行/未覆盖：{'; '.join(s.get('postchecks_not_performed') or [])}")
    add("")

    add("## 6. 临时文件清理、无残留进程与旧 summary 只读证明")
    add("")
    add(f"- 临时目录：`<TEMP>/{WORKDIR_PREFIX}*`；尝试 case {totals.get('attempted_case_count')} 个，全部清理 `all_removed={fmt(totals.get('all_removed'))}`；删除文件 {totals.get('deleted_file_count')} 个，共 **{totals.get('total_bytes_deleted')} B**。逐文件相对路径/大小/SHA-256 见 JSON `cases[].raw_cleanup.deleted_files`。")
    add(f"- 进程检查名单：`{proof.get('process_names_checked')}`；运行前 `{proof.get('pids_before_run')}`；运行后 `{proof.get('pids_after_run')}`；遗留新进程 `{proof.get('leftover_pids_after_run')}`；`no_residual_aedt_processes={fmt(proof.get('no_residual_aedt_processes'))}`；`process_cleanup_ok={fmt(proof.get('process_cleanup_ok'))}`。")
    add(f"- 旧 summary 只读：`unchanged={fmt(old_iso.get('unchanged'))}`；未并入旧 campaign（`merged_into_old_campaign_status={fmt(iso.get('merged_into_old_campaign_status'))}`）；旧状态 V0.1.4 `{fmt(iso.get('old_v014_status'))}` / V0.1.6 `{fmt(iso.get('old_v016_status'))}` 保持只读。")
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
    # keep validation block identical in verdict; add measured size without changing consistency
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
def run_live_parent(
    args: argparse.Namespace,
    run_id: str,
    *,
    allowed_root: str | Path | None = None,
    outdir: str | Path | None = None,
    snapshot_fn=None,
    run_managed_child_fn=None,
    memory_snapshot_fn=None,
    ref_bundle: dict[str, Any] | None = None,
) -> dict[str, Any]:
    allowed = Path(allowed_root if allowed_root is not None else args.temp_root).resolve()
    outdir_path = ensure_safe_outdir(outdir if outdir is not None else args.outdir)
    snapshot_fn = snapshot_fn or PROCESS_SNAPSHOT
    run_managed_child_fn = run_managed_child_fn or RUN_MANAGED_CHILD
    memory_snapshot_fn = memory_snapshot_fn or MEMORY_SNAPSHOT
    refs = ref_bundle if ref_bundle is not None else load_reference_bundle(ROOT, float(args.freq_hz))
    specs = build_case_specs(args)
    total_budget = float(args.total_budget_s)
    case_timebox = float(args.case_timebox_s)
    t0 = time.monotonic()
    started_at = utc_now()
    pids_before = snapshot_fn()
    memory_before = memory_snapshot_fn()
    old_before = old_summary_snapshot(ROOT)
    cases: list[dict[str, Any]] = []
    required_solved = False

    def _elapsed() -> float:
        return time.monotonic() - t0

    print(
        f"[via3d-lowfreq] run_id={run_id} total_budget={total_budget:g}s case_timebox={case_timebox:g}s "
        f"cores={int(args.cores)} freq={float(args.freq_hz):g}Hz optional={None if bool(getattr(args, 'no_optional_1khz', False)) else float(args.optional_freq_hz)}Hz",
        flush=True,
    )
    print(f"[via3d-lowfreq] pids_before={pids_before} memory_before={memory_before}", flush=True)

    for spec in specs:
        case_start = utc_now()
        if not spec["required"]:
            remaining = total_budget - _elapsed()
            decision = decide_optional_case(
                required_solved,
                remaining,
                float(args.optional_min_budget_s),
                memory_snapshot_fn(),
                float(args.memory_gate_gb),
            )
            if not decision["run"]:
                print(f"[via3d-lowfreq] optional case {spec['case_id']} skipped: {decision['reason']}", flush=True)
                cases.append(not_run_case_record(spec, str(decision["case_status"]), str(decision["reason"]), utc_now()))
                continue

        remaining = total_budget - _elapsed()
        effective_timebox = effective_case_timebox(case_timebox, remaining)
        if effective_timebox <= 0.0 or (not spec["required"] and effective_timebox < float(args.optional_min_budget_s)):
            cases.append(
                not_run_case_record(
                    spec,
                    "SKIPPED_BUDGET",
                    f"remaining budget {remaining:.2f} s leaves effective timebox {effective_timebox:.2f} s <= 0/minimum",
                    utc_now(),
                )
            )
            if spec["required"]:
                required_solved = False
            continue
        limited_by_budget = bool(effective_timebox < case_timebox - 1e-9)

        workdir = resolve_workdir(None, run_id, spec["case_id"], allowed_root=allowed)
        workdir.mkdir(parents=True, exist_ok=True)
        write_json_atomic(workdir / "case_spec.json", dict(spec))
        tracker = via_live.CheckpointTracker(workdir / "checkpoint.json", run_id)
        tracker.advance(
            "parent:spawn_prepared",
            details={
                "case_id": spec["case_id"],
                "freq_hz": float(spec["frequency_hz"]),
                "effective_timebox_s": effective_timebox,
                "limited_by_budget": limited_by_budget,
            },
        )
        config = build_case_config(spec)
        cmd = build_child_command(spec, workdir, run_id, effective_timebox)
        print(
            f"[via3d-lowfreq] case {spec['case_id']} freq={float(spec['frequency_hz']):g}Hz workdir={workdir} "
            f"effective_timebox={effective_timebox:g}s remaining={remaining:g}s",
            flush=True,
        )
        case_pids_before = snapshot_fn()
        mem_before_case = memory_snapshot_fn()
        managed = run_managed_child_fn(cmd, workdir, effective_timebox, pids_before=case_pids_before, snapshot_fn=snapshot_fn)
        runner_result = read_json_if_exists(workdir / RUNNER_RESULT_FILENAME)
        child_status = read_json_if_exists(workdir / "live_child_status.json")
        checkpoints, last_stage, _ = via_live.read_checkpoint_history(workdir / "checkpoint.json")
        if not checkpoints:
            checkpoints = [
                {"stage": "parent:spawn_prepared", "status": "RUNNING", "at_utc": case_start, "elapsed_s": 0.0}
            ]
        case_finished = utc_now()
        mem_after_case = memory_snapshot_fn()
        record = build_case_record(
            spec=spec,
            workdir=workdir,
            config=config,
            reference=refs.get("v014_100k") if isinstance(refs, dict) else None,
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
            refs=refs,
        )
        record["child_argv_summary"] = _child_argv_summary(spec, workdir.name, run_id, effective_timebox)
        cleanup = cleanup_workdir_with_manifest(workdir, allowed_root=allowed)
        sanitized = sanitize_cleanup_manifest(cleanup, workdir)
        sanitized["workdir_name"] = workdir.name
        record["raw_cleanup"] = sanitized
        record["harness"]["temp_dir_removed_after_cleanup"] = bool(sanitized.get("removed"))
        cases.append(record)
        print(
            f"[via3d-lowfreq] case {spec['case_id']} finished status={record['case_status']} solved={record['solved']} "
            f"r_ac={((record.get('results') or [{}])[0].get('r_ac_mohm') if record.get('results') else None)} mOhm "
            f"elapsed={record['elapsed_s']}s cleanup_removed={sanitized.get('removed')} "
            f"bytes={sanitized.get('total_bytes_deleted')} files={sanitized.get('deleted_file_count')}",
            flush=True,
        )
        if spec["required"]:
            required_solved = bool(record.get("solved"))
            if not required_solved:
                print(
                    f"[via3d-lowfreq] required case {spec['case_id']} did NOT solve ({record.get('case_status')}); "
                    "stopping without retry",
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
    )
    json_path, md_path = write_summary_artifacts(summary, outdir_path)
    print(
        f"[via3d-lowfreq] FINAL status={summary['status']} json={json_path} ({json_path.stat().st_size} bytes) md={md_path}",
        flush=True,
    )
    print(
        f"[via3d-lowfreq] cleanup files={summary['raw_cleanup_totals']['deleted_file_count']} "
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
        prog="python scripts/run_maxwell_via_lowfreq_v017.py",
        description=(
            "Maxwell 3D EddyCurrent 2via coupon low-frequency/quasi-DC resistance anchor V0.1.7 "
            "(dry-run by default; --execute opt-in; total AEDT budget <= 700 s)."
        ),
    )
    parser.add_argument("--execute", action="store_true", help="Opt in to the budgeted non-graphical AEDT low-frequency attempt (default: dry-run only)")
    parser.add_argument("--validate-only", default=None, metavar="SUMMARY_JSON", help="Read-only independent consistency validation of an existing summary JSON; writes nothing")
    parser.add_argument("--total-budget-s", type=float, default=DEFAULT_TOTAL_BUDGET_S, help="Total wall-clock budget in seconds (default 700, hard cap 700)")
    parser.add_argument("--case-timebox-s", type=float, default=DEFAULT_CASE_TIMEBOX_S, help="Per-case wall-clock timebox in seconds (default 600)")
    parser.add_argument("--optional-min-budget-s", type=float, default=DEFAULT_OPTIONAL_MIN_BUDGET_S, help="Minimum remaining budget (plus cleanup reserve) required to start optional 1 kHz (default 220)")
    parser.add_argument("--memory-gate-gb", type=float, default=DEFAULT_MEMORY_GATE_GB, help="Available physical memory gate in GB for the optional 1 kHz case (default 4.0; 100 Hz is always attempted)")
    parser.add_argument("--temp-root", default=str(DEFAULT_TEMP_ROOT), help="Allowed temp root (default D:\\Temp\\19863\\opencode)")
    parser.add_argument("--outdir", default=str(DEFAULT_ARTIFACT_DIR), help="Compact artifact directory (default artifacts/maxwell_via3d_lowfreq_v017)")
    parser.add_argument("--run-id", default=None, help="Optional run id used in checkpoint/workdir names")
    parser.add_argument("--freq-hz", type=float, default=DEFAULT_FREQ_HZ, help="Required low frequency in Hz (default 100)")
    parser.add_argument("--optional-freq-hz", type=float, default=DEFAULT_OPTIONAL_FREQ_HZ, help="Optional second low frequency in Hz (default 1000)")
    parser.add_argument("--no-optional-1khz", action="store_true", help="Plan/run only the required 100 Hz case (no optional 1 kHz case)")
    parser.add_argument("--aedt-version", default=DEFAULT_AEDT_VERSION, help="AEDT version string (default 2026.1)")
    parser.add_argument("--max-passes", type=int, default=DEFAULT_MAX_PASSES)
    parser.add_argument("--min-passes", type=int, default=DEFAULT_MIN_PASSES)
    parser.add_argument("--percent-error", type=float, default=DEFAULT_PERCENT_ERROR)
    parser.add_argument("--mesh-max-length-mm", type=float, default=DEFAULT_MESH_MAX_LENGTH_MM, help="Length mesh max edge inside copper in mm (default 0.2, same as V0.1.4 coarse)")
    parser.add_argument("--mesh-max-elements", type=int, default=DEFAULT_MESH_MAX_ELEMENTS, help="Length mesh maximum_elements (default 150000, same as V0.1.4 coarse)")
    parser.add_argument("--cores", type=int, default=DEFAULT_CORES, help="AEDT analyze cores (default 2, memory-safe)")
    parser.add_argument("--current-a", type=float, default=DEFAULT_CURRENT_A, help="AEDT assign_current numeric amplitude in A (peak phasor; default 1.0)")
    parser.add_argument("--_case-child", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--workdir", default=None, help=argparse.SUPPRESS)
    parser.add_argument("--case-spec", default=None, help=argparse.SUPPRESS)
    parser.add_argument("--timebox-s", type=float, default=DEFAULT_CASE_TIMEBOX_S, help=argparse.SUPPRESS)
    return parser


def validate_only(path: str | Path) -> tuple[int, dict[str, Any]]:
    summary_path = Path(path)
    if not summary_path.is_file():
        return 2, {
            "schema_version": VALIDATOR_SCHEMA_VERSION,
            "read_only": True,
            "artifact_consistent": False,
            "error": f"file not found: {summary_path}",
        }
    raw = summary_path.read_bytes()
    try:
        summary = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        return 2, {
            "schema_version": VALIDATOR_SCHEMA_VERSION,
            "read_only": True,
            "artifact_consistent": False,
            "error": f"JSON parse failed: {type(exc).__name__}: {exc}",
        }
    result = independent_validate_summary(summary, raw_size_bytes=len(raw), max_bytes=MAX_SUMMARY_BYTES)
    result["validated_path"] = str(summary_path)
    result["summary_size_bytes"] = len(raw)
    return (0 if result.get("artifact_consistent") else 1), result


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
            print(f"lowfreq case child harness error: {type(exc).__name__}: {exc}", file=sys.stderr)
            traceback.print_exc()
            return 2

    if args.validate_only:
        code, result = validate_only(args.validate_only)
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
        return code

    validate_campaign_args(parser, args)
    run_id = args.run_id or default_run_id()
    if not args.execute:
        payload = build_dry_run_payload(args, run_id)
        print(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False))
        return 0

    try:
        summary = run_live_parent(args, run_id)
    except ValueError as exc:
        parser.error(str(exc))
    except Exception as exc:  # pragma: no cover - defensive harness failure
        print(f"via3d lowfreq harness error: {type(exc).__name__}: {exc}", file=sys.stderr)
        traceback.print_exc()
        return 2
    return 0 if summary.get("status") == STATUS_UNVERIFIED_LIVE else 1


if __name__ == "__main__":
    raise SystemExit(main())
