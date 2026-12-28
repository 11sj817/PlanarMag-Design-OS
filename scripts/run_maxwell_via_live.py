#!/usr/bin/env python
"""Live Maxwell 3D EddyCurrent via/double-layer-copper coupon runner (opt-in).

Default behaviour (without ``--execute``)
-----------------------------------------
Validate the SI :class:`Via3DConfig`, build the geometry/setup plan and print a
dry-run JSON document to stdout.  It never imports ``ansys.aedt.core``, never
creates a working directory and never launches AEDT.

``--execute``
-------------
Run one real non-graphical Ansys Maxwell 3D EddyCurrent attempt on the simplified
2-via coupon defined by ``Via3DConfig``:

* top + bottom copper strips 12 x 3 x 0.035 mm, two plated via barrels
  (finished hole 0.30 mm, plating 25 um, barrel length 1.6 mm, centres at
  x = 5.5/6.5 mm, y = 0);
* live Region uses zero +/-X padding (Absolute Offset) so both x-min current
  terminal faces border the region (AEDT external-terminal requirement);
* one frequency (default 100 kHz), length mesh max 0.2 mm inside copper, then
  ``analyze`` once, ``setup.is_solved`` plus AEDT messages/profile/.sd evidence.

The run is wrapped in a parent/child subprocess harness so ``--timebox-s``
(default 900 s) is a real wall-clock limit: on timeout the child process tree
and any newly spawned ``ansysedt.exe`` / ``MAXWELLCOMENGINE.exe`` are killed.
Every stage is checkpointed to ``<workdir>/checkpoint.json``.

While the live child runs, raw AEDT/result files stay only in
``D:\\Temp\\19863\\opencode\\maxwell_via_live_tmp_*``.  After the child exits,
per-file sizes and SHA-256 hashes are written to the compact summary and the
temp directory is deleted.  Outputs are ONLY:

* ``artifacts/maxwell_via3d/via3d_live_summary.json`` (< 200 KB)
* ``artifacts/maxwell_via3d/via3d_live_summary.md``

Status vocabulary: ``UNVERIFIED_LIVE`` when a real solve completed
(``analyze`` True, ``is_solved`` True, normal-completion message and finite raw
SolidLoss) - never ``VERIFIED_LIVE`` because multi-level mesh convergence,
current/power balance and a via-specific peak/RMS convention check are not
performed; ``FAILED`` for launch/build/solve/timebox failures.  Hardware is
always ``NOT_RELEASED``.

Exit codes: 0 dry-run or ``UNVERIFIED_LIVE`` summary written; 1 live attempt
``FAILED`` (summary still written); 2 bad arguments / harness setup error.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import re
import shutil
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

from planarmag.solvers.maxwell.live_benchmark import (  # noqa: E402
    collect_sd_losses,
    dc_resistance_ohm,
    extract_raw_loss_points,
    parse_adaptive_passes,
    parse_mesh_stats,
)
from planarmag.solvers.maxwell.via3d_runner import (  # noqa: E402
    HARDWARE_RELEASE_STATUS,
    MODEL_SCOPE,
    RESULT_FILENAME as RUNNER_RESULT_FILENAME,
    STATUS_FAILED,
    STATUS_UNVERIFIED_LIVE,
    Via3DConfig,
    run_via3d_simulation,
)

SCHEMA_VERSION = "maxwell_via3d_live_v1"
DRY_RUN_SCHEMA_VERSION = "maxwell_via3d_live_dry_run_v1"
CHECKPOINT_SCHEMA_VERSION = "maxwell_via3d_live_checkpoint_v1"

DEFAULT_TEMP_ROOT = Path(r"D:\Temp\19863\opencode")
WORKDIR_PREFIX = "maxwell_via_live_tmp_"
DEFAULT_ARTIFACT_DIR = ROOT / "artifacts" / "maxwell_via3d"
SUMMARY_JSON_NAME = "via3d_live_summary.json"
SUMMARY_MD_NAME = "via3d_live_summary.md"
MAX_SUMMARY_BYTES = 200 * 1024

DEFAULT_TIMEBOX_S = 900.0
DEFAULT_FREQ_HZ = 100_000.0
DEFAULT_AEDT_VERSION = "2026.1"
DEFAULT_MESH_MAX_LENGTH_MM = 0.2
DEFAULT_MESH_MAX_ELEMENTS = 150_000
DEFAULT_CORES = 4

PROCESS_NAMES = ("ansysedt.exe", "MAXWELLCOMENGINE.exe")
_RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
MU0 = 4.0e-7 * math.pi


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


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def file_manifest(root: str | Path) -> list[dict[str, Any]]:
    root = Path(root)
    out: list[dict[str, Any]] = []
    if not root.exists():
        return out
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        try:
            out.append(
                {
                    "relative_path": rel,
                    "size_bytes": int(path.stat().st_size),
                    "sha256": sha256_file(path),
                }
            )
        except OSError as exc:
            out.append({"relative_path": rel, "error": f"{type(exc).__name__}: {exc}"})
    return out


def _safe_float(value: Any) -> float | None:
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


def _parse_iso(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _stage_duration_s(checkpoints: list[dict[str, Any]], start_stage: str, end_stage: str) -> float | None:
    start = next((c for c in checkpoints if c.get("stage") == start_stage), None)
    end = next((c for c in checkpoints if c.get("stage") == end_stage), None)
    if not start or not end:
        return None
    t0, t1 = _parse_iso(start.get("at_utc")), _parse_iso(end.get("at_utc"))
    if t0 is None or t1 is None:
        return None
    return round((t1 - t0).total_seconds(), 2)


# ---------------------------------------------------------------------------
# Process snapshot / safe cleanup
# ---------------------------------------------------------------------------
def list_process_pids(image_name: str) -> list[int]:
    """Best-effort Windows ``tasklist`` PID lookup (returns [] on any failure)."""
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
    try:
        resolved = Path(path).resolve()
        root = Path(allowed_root).resolve()
        same_parent = os.path.normcase(str(resolved.parent)) == os.path.normcase(str(root))
        return same_parent and resolved.name.startswith(prefix) and resolved != root
    except Exception:
        return False


def cleanup_workdir_with_manifest(
    workdir: str | Path,
    *,
    allowed_root: str | Path = DEFAULT_TEMP_ROOT,
    prefix: str = WORKDIR_PREFIX,
) -> dict[str, Any]:
    """Hash-record every file below a dedicated temp dir, then delete it safely."""
    allowed = Path(allowed_root).resolve()
    if not is_safe_workdir(workdir, allowed_root=allowed, prefix=prefix):
        raise ValueError(
            f"refusing to delete {workdir!r}: only direct children named {prefix}* of {allowed} may be removed"
        )
    resolved = Path(workdir).resolve()
    manifest: dict[str, Any] = {
        "workdir": str(resolved),
        "allowed_root": str(allowed),
        "existed_before_cleanup": resolved.exists(),
        "removed": False,
        "deleted_file_count": 0,
        "total_bytes_deleted": 0,
        "deleted_files": [],
        "deleted_dirs": [],
        "error": None,
        "status": "cleanup_failed",
    }
    if not resolved.exists():
        manifest["removed"] = True
        manifest["status"] = "not_present_before_cleanup"
        return manifest
    files = file_manifest(resolved)
    manifest["deleted_files"] = files
    manifest["deleted_file_count"] = len(files)
    manifest["total_bytes_deleted"] = int(sum(int(item.get("size_bytes", 0)) for item in files if "size_bytes" in item))
    manifest["deleted_dirs"] = sorted(
        path.relative_to(resolved).as_posix() for path in resolved.rglob("*") if path.is_dir()
    )
    last_error: str | None = None
    for _ in range(5):
        try:
            shutil.rmtree(resolved)
            last_error = None
            break
        except Exception as exc:  # pragma: no cover - filesystem timing dependent
            last_error = f"{type(exc).__name__}: {exc}"
            time.sleep(0.5)
    manifest["error"] = last_error
    manifest["removed"] = not resolved.exists()
    manifest["status"] = "deleted_after_hash_manifest" if manifest["removed"] else "cleanup_failed"
    return manifest


# ---------------------------------------------------------------------------
# Configuration / dry-run
# ---------------------------------------------------------------------------
def default_run_id() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + f"_{os.getpid()}"


def build_config(args: argparse.Namespace) -> Via3DConfig:
    mesh_max_length_m = None
    if getattr(args, "mesh_max_length_mm", None) is not None:
        mesh_max_length_m = float(args.mesh_max_length_mm) * 1.0e-3
    return Via3DConfig(
        project_name="pmdos_via3d_coupon",
        design_name="via3d_coupon_EC",
        solution_type="EddyCurrent",
        setup_name="Setup_EC_via3d",
        aedt_version=args.aedt_version,
        non_graphical=True,
        frequencies_hz=(float(args.freq_hz),),
        current_rms_a=float(args.current_a),
        maximum_passes=int(args.max_passes),
        minimum_passes=int(args.min_passes),
        percent_error=float(args.percent_error),
        region_padding_percent=100.0,
        mesh_max_length_m=mesh_max_length_m,
        mesh_max_elements=args.mesh_max_elements,
        cores=args.cores,
    )


def resolve_workdir(
    workdir_arg: str | Path | None,
    run_id: str,
    *,
    allowed_root: str | Path = DEFAULT_TEMP_ROOT,
) -> Path:
    root = Path(allowed_root).resolve()
    if workdir_arg is None:
        candidate = root / f"{WORKDIR_PREFIX}{run_id}"
    else:
        candidate = Path(workdir_arg)
    if not is_safe_workdir(candidate, allowed_root=root):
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


def build_dry_run_payload(args: argparse.Namespace, config: Via3DConfig, run_id: str) -> dict[str, Any]:
    plan = config.to_geometry_plan()
    return {
        "schema_version": DRY_RUN_SCHEMA_VERSION,
        "status": "UNVERIFIED_DRY_RUN_NOT_EXECUTED",
        "executed": False,
        "solve_executed": False,
        "verified_live": False,
        "is_solver_result": False,
        "hardware_release_status": HARDWARE_RELEASE_STATUS,
        "generated_at_utc": utc_now(),
        "run_id": run_id,
        "note": (
            "Dry run only: no ansys.aedt.core import, no AEDT session, no model build, no solve, "
            "no temp directory or artifact writes. Pass --execute for one timeboxed live attempt."
        ),
        "timebox_s": float(args.timebox_s),
        "config": config.to_dict(),
        "live_region_pad_mm": config.live_region_pad_mm(),
        "geometry_plan": plan,
    }


# ---------------------------------------------------------------------------
# Checkpoints
# ---------------------------------------------------------------------------
class CheckpointTracker:
    def __init__(self, path: str | Path, run_id: str, *, echo: bool = True):
        self.path = Path(path)
        self.run_id = run_id
        self.echo = echo
        self.history: list[dict[str, Any]] = []
        self.t0 = time.monotonic()
        existing = read_json_if_exists(self.path)
        if isinstance(existing, dict) and isinstance(existing.get("history"), list):
            self.history = [item for item in existing["history"] if isinstance(item, dict)][-80:]
        self.last_stage: str | None = None

    def advance(self, stage: str, *, status: str = "RUNNING", details: dict[str, Any] | None = None) -> dict[str, Any]:
        now = utc_now()
        elapsed = round(time.monotonic() - self.t0, 3)
        entry = {"stage": stage, "at_utc": now, "elapsed_s": elapsed}
        self.history.append(entry)
        self.history = self.history[-80:]
        self.last_stage = stage
        payload = {
            "schema_version": CHECKPOINT_SCHEMA_VERSION,
            "run_id": self.run_id,
            "stage": stage,
            "status": status,
            "at_utc": now,
            "elapsed_s": elapsed,
            "details": details or {},
            "history": self.history,
        }
        write_json_atomic(self.path, payload)
        if self.echo:
            print(f"[checkpoint {elapsed:7.2f}s] {stage} ({status})", flush=True)
        return payload


def read_checkpoint_history(path: str | Path) -> tuple[list[dict[str, Any]], str | None, dict[str, Any]]:
    data = read_json_if_exists(path)
    if not isinstance(data, dict):
        return [], None, {}
    history = data.get("history")
    clean = [item for item in history if isinstance(item, dict)] if isinstance(history, list) else []
    return clean, data.get("stage") if isinstance(data.get("stage"), str) else None, data


# ---------------------------------------------------------------------------
# Parent/child timeboxed execution
# ---------------------------------------------------------------------------
def build_child_command(args: argparse.Namespace, workdir: str | Path, run_id: str) -> list[str]:
    return [
        sys.executable,
        "-u",
        str(Path(__file__).resolve()),
        "--execute",
        "--_live-child",
        "--workdir",
        str(workdir),
        "--run-id",
        run_id,
        "--timebox-s",
        str(float(args.timebox_s)),
        "--freq-hz",
        str(float(args.freq_hz)),
        "--aedt-version",
        str(args.aedt_version),
        "--max-passes",
        str(int(args.max_passes)),
        "--min-passes",
        str(int(args.min_passes)),
        "--percent-error",
        str(float(args.percent_error)),
        "--mesh-max-length-mm",
        str(float(args.mesh_max_length_mm)),
        "--mesh-max-elements",
        str(int(args.mesh_max_elements)),
        "--cores",
        str(int(args.cores)),
        "--current-a",
        str(float(args.current_a)),
    ]


def run_managed_child(
    cmd: list[str],
    workdir: str | Path,
    timebox_s: float,
    *,
    pids_before: dict[str, list[int]] | None = None,
    snapshot_fn=process_snapshot,
    post_wait_s: float = 20.0,
    kill_wait_s: float = 10.0,
    poll_interval_s: float = 0.25,
) -> dict[str, Any]:
    """Run ``cmd`` with a hard wall-clock timebox; clean up only newly spawned AEDT PIDs."""
    workdir = Path(workdir)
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


def run_live_child(args: argparse.Namespace, config: Via3DConfig) -> int:
    """Child process body: invoke the real runner with stage checkpoints."""
    workdir = Path(args.workdir).resolve()
    if not is_safe_workdir(workdir):
        raise ValueError(f"unsafe child workdir: {workdir}")
    workdir.mkdir(parents=True, exist_ok=True)
    tracker = CheckpointTracker(workdir / "checkpoint.json", args.run_id)
    tracker.advance(
        "child:runner_invoked",
        details={"freq_hz": float(config.frequencies_hz[0]), "timebox_s": float(args.timebox_s)},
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
                {"ok": False, "error": f"{type(exc).__name__}: {exc}", "traceback_tail": tb, "finished_at_utc": utc_now()},
            )
        except Exception:
            pass
        print(f"LIVE CHILD EXCEPTION: {exc!r}", flush=True)
        return 1


# ---------------------------------------------------------------------------
# Raw data / physics / post-check evaluation
# ---------------------------------------------------------------------------
def compute_reference(config: Via3DConfig) -> dict[str, Any]:
    sigma = float(config.copper_conductivity_s_per_m)
    centers = list(config.via_centers_resolved_m)
    mean_x = sum(float(c[0]) for c in centers) / len(centers)
    r_strip_one = dc_resistance_ohm(mean_x, config.top_copper_width_m, config.top_copper_thickness_m, sigma)
    r_strips = 2.0 * r_strip_one
    r_in = float(config.via_inner_radius_m)
    r_out = float(config.via_outer_radius_m)
    area = math.pi * (r_out * r_out - r_in * r_in)
    r_barrel_one = float(config.via_barrel_length_m) / (sigma * area)
    r_barrels = r_barrel_one / len(centers)
    r_dc_naive = r_strips + r_barrels
    per_freq: list[dict[str, Any]] = []
    for freq in config.frequencies_hz:
        delta = math.sqrt(2.0 / (2.0 * math.pi * float(freq) * MU0 * sigma))
        per_freq.append(
            {
                "frequency_hz": float(freq),
                "skin_depth_m": delta,
                "strip_thickness_over_skin_depth": float(config.top_copper_thickness_m) / delta,
            }
        )
    return {
        "kind": "naive_1d_series_parallel_segments_not_a_validated_via_model",
        "mean_via_x_from_terminal_m": mean_x,
        "strip_one_way_ohm": r_strip_one,
        "strips_two_way_ohm": r_strips,
        "barrel_single_ohm": r_barrel_one,
        "barrels_parallel_ohm": r_barrels,
        "r_dc_naive_total_ohm": r_dc_naive,
        "formula": (
            "R_dc_naive = 2*R_strip(mean_via_x) + R_barrel_perforation/n_vias; "
            "R_strip=L/(sigma*w*t); R_barrel=hbarrel/(sigma*pi*(r_out^2-r_in^2)). "
            "Ignores current spreading/crowding around vias and dead-end stubs, so it is a scale reference only."
        ),
        "skin_depth": per_freq,
    }


def collect_raw_workdir_data(workdir: Path, config: Via3DConfig, runner_result: dict[str, Any]) -> dict[str, Any]:
    results_root = workdir / f"{config.project_name}.aedtresults"
    sd = collect_sd_losses(results_root)
    raw_points, notes = extract_raw_loss_points(sd["entries"], config.frequencies_hz)
    requested = [float(f) for f in config.frequencies_hz]
    indexed_entries: list[dict[str, Any]] = []
    for entry in sd["entries"]:
        freq = _safe_float(entry.get("frequency_hz"))
        if freq is None:
            continue
        match = any(math.isclose(freq, req, rel_tol=1e-6, abs_tol=1e-9) for req in requested)
        if not match:
            indexed_entries.append(dict(entry))
    sd_files_compact: list[dict[str, Any]] = []
    for item in sd["files"]:
        sd_files_compact.append(
            {
                "relative_path": f"{config.project_name}.aedtresults/{item['relative_path']}",
                "size_bytes": item["size_bytes"],
                "sha256": item["sha256"],
                "entries": item["entries"],
            }
        )

    profiles = sorted(results_root.rglob("*.profile")) if results_root.exists() else []
    profile_files = [path.relative_to(workdir).as_posix() for path in profiles]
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
    profile_footnote = "Adaptive Passes converged" in chosen_text if chosen_text else None

    mesh_stats_text = runner_result.get("mesh_stats_text") if isinstance(runner_result, dict) else None
    if not mesh_stats_text:
        ms_path = workdir / f"{config.project_name}_meshstats.ms"
        if ms_path.is_file():
            mesh_stats_text = ms_path.read_text(encoding="utf-8", errors="replace")
    mesh_stats_text = str(mesh_stats_text) if mesh_stats_text else None
    mesh_statistics = parse_mesh_stats(mesh_stats_text) if mesh_stats_text else {"total_mesh_elements": None, "objects": {}}

    convergence_text = runner_result.get("convergence_text") if isinstance(runner_result, dict) else None
    if not convergence_text:
        conv_path = workdir / "convergence.prop"
        if conv_path.is_file():
            convergence_text = conv_path.read_text(encoding="utf-8", errors="replace")
    convergence_text = str(convergence_text) if convergence_text else None

    return {
        "results_root_exists": bool(sd["results_root_exists"]),
        "sd_files": sd_files_compact,
        "raw_points": raw_points,
        "indexed_loss_table_entries": indexed_entries,
        "notes": notes,
        "profile_files": profile_files,
        "profile_file": chosen_profile.relative_to(workdir).as_posix() if chosen_profile is not None else None,
        "profile_text": chosen_text,
        "adaptive_passes": chosen_passes,
        "profile_converged_footnote": profile_footnote,
        "mesh_stats_text": mesh_stats_text,
        "mesh_statistics": mesh_statistics,
        "convergence_text": convergence_text,
    }


def _compact_postprocess(post: Any) -> dict[str, Any]:
    if not isinstance(post, dict):
        return {"attempted": False, "ok": False, "active_category": None, "available_quantities": [], "extracted": {}, "errors": []}
    categories: dict[str, Any] = {}
    for cat, item in (post.get("categories") or {}).items():
        if isinstance(item, dict) and "quantities" in item:
            categories[str(cat)] = {"quantities": [str(q) for q in (item.get("quantities") or [])]}
        elif isinstance(item, dict) and "error" in item:
            categories[str(cat)] = {"error": str(item["error"])[:300]}
        else:
            categories[str(cat)] = item
    extracted: dict[str, Any] = {}
    for expr, item in (post.get("extracted") or {}).items():
        if isinstance(item, dict) and "value_as_returned" in item:
            extracted[str(expr)] = {
                "x_as_returned": item.get("x_as_returned"),
                "value_as_returned": item.get("value_as_returned"),
            }
        elif isinstance(item, dict) and "error" in item:
            extracted[str(expr)] = {"error": str(item["error"])[:300]}
    return {
        "attempted": bool(post.get("attempted", False)),
        "ok": bool(post.get("ok", False)),
        "active_category": post.get("active_category"),
        "categories": categories,
        "available_quantities": [str(q) for q in (post.get("available_quantities") or [])],
        "loss_expression_candidates": [str(q) for q in (post.get("loss_expression_candidates") or [])],
        "extracted": extracted,
        "errors": [str(e)[:300] for e in (post.get("errors") or [])],
    }


def _pyaedt_raw_crosscheck(post: dict[str, Any], raw_points: list[dict[str, Any]]) -> dict[str, Any]:
    solid = (post.get("extracted") or {}).get("SolidLoss") if isinstance(post, dict) else None
    values = solid.get("value_as_returned") if isinstance(solid, dict) else None
    pyaedt_val: float | None = None
    if isinstance(values, list):
        finite_values = [v for v in (_safe_float(x) for x in values) if v is not None]
        if finite_values:
            pyaedt_val = finite_values[0] if len(finite_values) == 1 else finite_values[-1]
    raw_val = _safe_float(raw_points[0].get("solid_loss_w")) if len(raw_points) == 1 else None
    if pyaedt_val is None or raw_val is None or pyaedt_val == 0.0:
        return {
            "available": False,
            "reason": "SolidLoss absent from PyAEDT postprocess output or raw .sd points",
            "pyaedt_value": pyaedt_val,
            "raw_w": raw_val,
        }
    ratio = raw_val / pyaedt_val
    rel = abs(ratio - 1.0)
    return {
        "available": True,
        "pyaedt_value": pyaedt_val,
        "raw_w": raw_val,
        "raw_over_pyaedt_ratio": ratio,
        "relative_difference": rel,
        "consistent": rel <= 0.02,
        "note": (
            "PyAEDT value requested via get_expression_data(convert_to_SI=True); raw .sd SL(<W>) is authoritative. "
            "Ratio ~1 means PyAEDT cross-check agrees in W; ratio ~0.001 indicates a mW display value."
        ),
    }


def build_live_summary(
    *,
    workdir: Path,
    config: Via3DConfig,
    run_id: str,
    runner_result: dict[str, Any] | None,
    child_status: dict[str, Any] | None,
    child_exit_code: int | None,
    timed_out: bool,
    timebox_s: float,
    checkpoints: list[dict[str, Any]],
    timeout_last_stage: str | None,
    child_log_tail: list[str],
    process_info: dict[str, Any],
    started_at_utc: str,
    finished_at_utc: str,
    elapsed_s: float,
) -> dict[str, Any]:
    rr = runner_result if isinstance(runner_result, dict) else {}
    runner_present = bool(rr)
    plan = config.to_geometry_plan()
    cfg_dict = config.to_dict()
    ref = compute_reference(config)
    raw = collect_raw_workdir_data(workdir, config, rr)
    raw_points = list(raw["raw_points"])
    post = _compact_postprocess(rr.get("postprocess"))
    messages = [str(m) for m in (rr.get("aedt_messages") or [])]
    messages_error = rr.get("messages_error")

    analyze_returned = rr.get("analyze_returned")
    is_solved = rr.get("is_solved")
    solve_completed = bool(rr.get("solve_completed"))
    runner_status = rr.get("status")
    runner_error = rr.get("error")
    runner_error_stage = rr.get("error_stage")

    # ---- results / R_ac ----
    amplitude_a = float(config.current_rms_a)
    results: list[dict[str, Any]] = []
    for point in raw_points:
        freq = float(point["frequency_hz"])
        loss_w = float(point["solid_loss_w"])
        r_ac = 2.0 * loss_w / (amplitude_a * amplitude_a) if amplitude_a else None
        rd = float(ref["r_dc_naive_total_ohm"])
        ratio = (r_ac / rd) if (r_ac is not None and rd) else None
        results.append(
            {
                "frequency_hz": freq,
                "raw_solid_loss_w": loss_w,
                "source": list(point.get("sources") or []),
                "amplitude_a": amplitude_a,
                "amplitude_convention": "peak_phasor_AEDT_assign_current_numeric",
                "loss_convention": "R_ac = 2*P_solid_w/I_peak^2 (time-average loss, peak phasor)",
                "r_ac_equivalent_ohm": r_ac,
                "r_dc_naive_segments_ohm": rd,
                "r_ac_over_r_dc_naive": ratio,
            }
        )

    # ---- postchecks ----
    normal_found = any("normal completion of simulation" in m.lower() for m in messages)
    error_tokens = ("[error]", "simulation completed with execution error", "engine detected error")
    error_messages = [m for m in messages if any(tok in m.lower() for tok in error_tokens)]
    convergence_blob = "\n".join(
        [*messages, raw.get("profile_text") or "", raw.get("convergence_text") or ""]
    )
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
        len(raw_points) == len(config.frequencies_hz)
        and all(
            bool(p.get("consistent"))
            and (_safe_float(p.get("solid_loss_w")) or 0.0) > 0.0
            for p in raw_points
        )
    )
    r_ac_ok = bool(results) and all(
        (_safe_float(r.get("r_ac_equivalent_ohm")) or 0.0) > 0.0 for r in results
    )
    sanity_ok = bool(results) and all(
        0.5 <= float(r["r_ac_over_r_dc_naive"]) <= 5.0 for r in results if r.get("r_ac_over_r_dc_naive") is not None
    )
    crosscheck = _pyaedt_raw_crosscheck(post, raw_points)

    solve_ok = bool(analyze_returned is True and is_solved is True and solve_completed)
    normal_ok = bool(normal_found and not error_messages and not messages_error)
    adaptive_ok = bool((not adaptive_warning) and bool(profile_footnote) and len(passes) >= 1)

    postchecks: dict[str, Any] = {
        "solve_completed": {
            "passed": solve_ok,
            "required": True,
            "detail": f"analyze_returned={analyze_returned!r}, setup.is_solved={is_solved!r}, solve_completed={solve_completed}",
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
            "detail": "Raw solver .sd SolidLoss SL(<W>) present, consistent and positive for every requested frequency",
            "requested_frequencies_hz": [float(f) for f in config.frequencies_hz],
            "raw_points": [float(p["frequency_hz"]) for p in raw_points],
        },
        "r_ac_finite_positive": {
            "passed": r_ac_ok,
            "required": True,
            "detail": "Derived R_ac = 2*SolidLoss/I_peak^2 finite and positive",
            "r_ac_equivalent_ohm": [r.get("r_ac_equivalent_ohm") for r in results],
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
    failed_postchecks = [
        name for name, item in postchecks.items() if item.get("required") and not item.get("passed")
    ]
    not_performed = [
        "multi-level mesh convergence (>=2 refinement levels)",
        "terminal current balance / power balance extraction",
        "via-model low-frequency or DC point to re-confirm peak-vs-RMS amplitude convention",
    ]

    # ---- status decision ----
    explicit_solver_error = bool(error_messages)
    if timed_out:
        status = STATUS_FAILED
        status_reason = (
            f"Timebox of {timebox_s:g} s exceeded; last checkpoint stage: {timeout_last_stage!r}. "
            "Child tree and newly spawned AEDT processes were terminated."
        )
    elif not runner_present:
        child_info = child_status if isinstance(child_status, dict) else {}
        status = STATUS_FAILED
        status_reason = (
            f"Live child produced no runner result (exit code {child_exit_code!r}): "
            f"{child_info.get('error') or 'unknown child failure'}"
        )
    elif runner_status != STATUS_UNVERIFIED_LIVE or not solve_ok:
        status = STATUS_FAILED
        status_reason = (
            f"Runner FAILED at stage {runner_error_stage!r}: {runner_error}"
            if runner_error
            else f"Runner status {runner_status!r}; solve_completed={solve_completed}, is_solved={is_solved!r}"
        )
    elif explicit_solver_error:
        status = STATUS_FAILED
        status_reason = (
            "is_solved was True but AEDT messages contain solver error text; solve is not accepted: "
            + " | ".join(m[:200] for m in error_messages[:3])
        )
    elif not normal_found and not raw_loss_ok:
        status = STATUS_FAILED
        status_reason = (
            "is_solved was True but normal completion message is absent and no finite raw SolidLoss was extracted"
        )
    else:
        status = STATUS_UNVERIFIED_LIVE
        if failed_postchecks:
            status_reason = (
                "Real solve completed with finite raw SolidLoss, but required post-checks failed/missing: "
                + ", ".join(failed_postchecks)
            )
        else:
            status_reason = (
                "Real solve completed (analyze=True, is_solved=True, normal completion) with finite raw SolidLoss/R_ac. "
                "Status stays UNVERIFIED_LIVE: multi-level mesh convergence, terminal current/power balance and a "
                "via-specific low-frequency peak/RMS convention check were not performed."
            )

    if timed_out:
        last_stage = timeout_last_stage
    else:
        last_stage = checkpoints[-1].get("stage") if checkpoints else None

    solve_s = _stage_duration_s(checkpoints, "runner:analyze_started", "runner:solve_confirmed")
    if solve_s is None:
        solve_s = _stage_duration_s(checkpoints, "runner:analyze_started", "runner:analyze_returned")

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
        "timebox_s": timebox_s,
        "timed_out": timed_out,
        "timeout_last_stage": timeout_last_stage if timed_out else None,
        "last_checkpoint_stage": last_stage,
        "pids_before": process_info.get("pids_before"),
        "pids_after": process_info.get("pids_after"),
        "killed_pids": process_info.get("killed_pids", []),
        "leftover_pids": process_info.get("leftover_pids", {}),
        "process_cleanup_ok": bool(process_info.get("cleanup_ok", False)),
        "owned_aedt_process_id": rr.get("aedt_process_id"),
        "desktop_released": rr.get("desktop_released"),
        "release_error": rr.get("release_error"),
    }

    summary: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "run_id": run_id,
        "status": status,
        "status_reason": status_reason,
        "verified_live": False,
        "is_solver_result": False,
        "has_live_loss_result": bool(results),
        "source_tier": "L3_MAXWELL_3D_LIVE",
        "hardware_release_status": HARDWARE_RELEASE_STATUS,
        "solver": "Ansys Maxwell 3D EddyCurrent (PyAEDT) live attempt",
        "generated_at_utc": utc_now(),
        "started_at_utc": started_at_utc,
        "finished_at_utc": finished_at_utc,
        "elapsed_s": round(float(elapsed_s), 2),
        "timebox_s": timebox_s,
        "timed_out": timed_out,
        "runner_present": runner_present,
        "harness": harness,
        "model": {
            "scope": MODEL_SCOPE,
            "description": (
                "Simplified two-layer copper strip + two plated via barrel coupon (NOT a transformer, "
                "no capture pads/antipads/core/dielectric loss). Current enters top strip x-min face and "
                "leaves bottom strip x-min face; both x-min faces lie on the Region x=0 boundary."
            ),
            "config": cfg_dict,
            "stackup_mm": plan["stackup_mm"],
            "via_array": plan["via_array"],
            "material": {
                "name": config.copper_material_name,
                "conductivity_s_per_m_set": float(config.copper_conductivity_s_per_m),
                "conductivity_s_per_m_readback": rr.get("material_conductivity_readback_s_per_m"),
            },
            "region": rr.get("region")
            or {
                "name": "Region",
                "pad_type": "Absolute Offset",
                "pad_value_mm": config.live_region_pad_mm(),
                "bounding_box_mm": None,
                "note": "Live region override planned; run did not reach region creation.",
            },
            "united_copper_object": rr.get("united_copper_object"),
            "object_names_after_unite": rr.get("object_names_after_unite"),
            "object_names_after_region": rr.get("object_names_after_region"),
            "terminal_face_ids": rr.get("terminal_face_ids") or {},
            "terminal_props": rr.get("terminal_props") or {},
            "model_units_readback": rr.get("model_units_readback"),
        },
        "operating_point": {
            "frequencies_hz": [float(f) for f in config.frequencies_hz],
            "current_amplitude_a": amplitude_a,
            "config_field_name": "current_rms_a",
            "applied_amplitude_convention": "peak_phasor_AEDT_assign_current_numeric",
            "r_ac_formula": "R_ac = 2*P_solid/I_peak^2",
            "note": (
                "The existing config field is named current_rms_a, but Maxwell AC Magnetic assign_current numeric "
                "amplitudes are peak phasors and solid losses are time-averaged (confirmed on the block benchmark "
                "at 1 kHz). R_ac here therefore uses the peak convention; this was not re-confirmed on the via coupon."
            ),
        },
        "setup": {
            "name": config.setup_name,
            "setup_type_requested": "EddyCurrent",
            "props_readback": rr.get("setup_props_readback") or {},
            "requested": {
                "Frequency": f"{float(config.frequencies_hz[0]) / 1e3:.12g}kHz",
                "MaximumPasses": config.maximum_passes,
                "MinimumPasses": config.minimum_passes,
                "PercentError": config.percent_error,
            },
            "mesh_operation": {
                "enabled": bool(config.mesh_max_length_m is not None or config.mesh_max_elements is not None),
                "name": "Length_Copper",
                "assignment": ["top_copper"],
                "inside_selection": True,
                "maximum_length_m": config.mesh_max_length_m,
                "maximum_elements": config.mesh_max_elements,
            },
            "cores": config.cores,
        },
        "solve": {
            "attempted": bool(rr.get("analyze_called", False)),
            "analyze_called": bool(rr.get("analyze_called", False)),
            "analyze_calls": rr.get("analyze_calls", 0),
            "analyze_returned": analyze_returned,
            "is_solved": is_solved,
            "solve_completed": solve_completed,
            "runner_status": runner_status,
            "solve_s": solve_s,
            "aedt_messages": [m[:600] for m in messages[-20:]],
            "messages_error": messages_error,
            "profile_entries": rr.get("profile_entries") or [],
            "profile_error": rr.get("profile_error"),
            "runner_error": runner_error,
            "runner_error_stage": runner_error_stage,
            "child_log_tail": child_log_tail,
            "api_call_count": len(rr.get("calls") or []),
            "api_call_sequence": [str(call.get("target")) for call in (rr.get("calls") or []) if isinstance(call, dict)],
        },
        "mesh_and_convergence": {
            "statistics": raw["mesh_statistics"],
            "statistics_raw_text": _truncate_text(raw["mesh_stats_text"], 6000),
            "profile_file": raw["profile_file"],
            "profile_files": raw["profile_files"],
            "adaptive_passes": raw["adaptive_passes"],
            "profile_converged_footnote": raw["profile_converged_footnote"],
            "adaptive_converged_warning_present": adaptive_warning,
            "convergence_text_tail": _truncate_text(raw["convergence_text"], 4000),
            "mesh_convergence_study_performed": False,
        },
        "postprocess": post,
        "raw_extraction": {
            "authoritative_source": "solver raw *.sd SolidLoss SL(<watts>); SI time-average watts",
            "results_root_exists": raw["results_root_exists"],
            "sd_files": raw["sd_files"],
            "raw_points": raw_points,
            "indexed_loss_table_entries": raw["indexed_loss_table_entries"][:30],
            "notes": raw["notes"][:20],
            "pyaedt_vs_raw_unit_crosscheck": crosscheck,
        },
        "r_dc_naive_reference": ref,
        "results": results,
        "postchecks": postchecks,
        "failed_postchecks": failed_postchecks,
        "postchecks_not_performed": not_performed,
        "checkpoints": checkpoints,
        "limitations": [
            "Simplified coupon only: two copper strips + two plated via barrels; NOT a transformer, winding or PCB stackup.",
            "No capture pads, antipads, solder mask, dielectric loss, core, temperature dependence or roughness.",
            "Status is UNVERIFIED_LIVE at most: no multi-level mesh convergence study and no terminal current/power balance.",
            "R_dc_naive is a 1-D series/parallel segment estimate that ignores current crowding/spreading around vias; it is a sanity reference only.",
            "Amplitude peak-vs-RMS convention is inherited from the separately validated block benchmark (no low-frequency via point in this run).",
            "Hardware remains NOT_RELEASED; no fabrication, insulation, thermal or energization claim is made.",
        ],
        "raw_cleanup": {
            "status": "pending_cleanup",
            "removed": False,
            "note": "Raw AEDT files are hashed and deleted after the summary is built.",
        },
    }
    return summary


# ---------------------------------------------------------------------------
# Compactness / schema validation
# ---------------------------------------------------------------------------
def _json_text(payload: dict[str, Any], *, indent: int = 2) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=indent, allow_nan=False) + "\n"


def ensure_compact_summary(summary: dict[str, Any], max_bytes: int = MAX_SUMMARY_BYTES) -> dict[str, Any]:
    """Shrink optional long text fields if needed so the JSON stays below ``max_bytes``."""
    def _size() -> int:
        return len(_json_text(summary).encode("utf-8"))

    if _size() <= max_bytes - 512:
        return summary
    summary.setdefault("compactness_adjustments", [])
    # 1) keep only the last 20 checkpoints
    if len(summary.get("checkpoints") or []) > 20:
        summary["checkpoints"] = summary["checkpoints"][-20:]
        summary["compactness_adjustments"].append("checkpoints trimmed to last 20")
    # 2) truncate long solver/debug text fields
    for section, key, limit in (
        ("mesh_and_convergence", "statistics_raw_text", 1500),
        ("mesh_and_convergence", "convergence_text_tail", 1000),
        ("solve", "child_log_tail", 2000),
    ):
        value = (summary.get(section) or {}).get(key)
        if isinstance(value, list) and len(value) > 15:
            summary[section][key] = value[-15:]
            summary["compactness_adjustments"].append(f"{section}.{key} trimmed")
        elif isinstance(value, str) and len(value) > limit:
            summary[section][key] = value[-limit:]
            summary["compactness_adjustments"].append(f"{section}.{key} truncated")
    if _size() <= max_bytes - 512:
        return summary
    # 3) drop per-file .sd entry payloads (hashes remain), then truncate checkpoint details
    for item in (summary.get("raw_extraction") or {}).get("sd_files") or []:
        if "entries" in item:
            item.pop("entries", None)
    summary["compactness_adjustments"].append("raw_extraction.sd_files entries removed (hashes kept)")
    if _size() <= max_bytes - 512:
        return summary
    for entry in summary.get("checkpoints") or []:
        entry.pop("details", None)
    if len(summary.get("checkpoints") or []) > 8:
        summary["checkpoints"] = summary["checkpoints"][-8:]
    summary["compactness_adjustments"].append("checkpoint details removed / trimmed to last 8")
    return summary


def validate_summary_schema(summary: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    if not isinstance(summary, dict):
        return ["summary must be a JSON object"]
    required = (
        "schema_version",
        "run_id",
        "status",
        "status_reason",
        "verified_live",
        "hardware_release_status",
        "harness",
        "model",
        "setup",
        "solve",
        "postchecks",
        "results",
        "raw_extraction",
        "raw_cleanup",
        "checkpoints",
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
    if summary.get("hardware_release_status") != HARDWARE_RELEASE_STATUS:
        problems.append("hardware_release_status must be NOT_RELEASED")
    if summary.get("status") == STATUS_UNVERIFIED_LIVE:
        solve = summary.get("solve") or {}
        if solve.get("is_solved") is not True or solve.get("analyze_returned") is not True:
            problems.append("UNVERIFIED_LIVE requires solve.is_solved=true and solve.analyze_returned=true")
    cleanup = summary.get("raw_cleanup") or {}
    if not isinstance(cleanup, dict):
        problems.append("raw_cleanup must be an object")
    else:
        for field in ("deleted_file_count", "total_bytes_deleted", "deleted_files", "removed"):
            if field not in cleanup:
                problems.append(f"raw_cleanup missing {field}")
        files = cleanup.get("deleted_files")
        if isinstance(files, list):
            for idx, item in enumerate(files[:5]):
                if not isinstance(item, dict) or "relative_path" not in item or "sha256" not in item:
                    problems.append(f"raw_cleanup.deleted_files[{idx}] missing relative_path/sha256")
            if cleanup.get("deleted_file_count") != len(files):
                problems.append("raw_cleanup.deleted_file_count != len(deleted_files)")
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
        if abs(value) < 1e-3 or abs(value) >= 1e5:
            return f"{value:.{digits}g}"
        return f"{value:.{digits}g}"
    return str(value)


def render_markdown(summary: dict[str, Any]) -> str:
    status = summary.get("status")
    solve = summary.get("solve") or {}
    harness = summary.get("harness") or {}
    model = summary.get("model") or {}
    stack = model.get("stackup_mm") or {}
    arr = model.get("via_array") or {}
    results = summary.get("results") or []
    postchecks = summary.get("postchecks") or {}
    raw_ext = summary.get("raw_extraction") or {}
    mesh = summary.get("mesh_and_convergence") or {}
    cleanup = summary.get("raw_cleanup") or {}
    lines: list[str] = []
    add = lines.append

    add("# Maxwell 3D EddyCurrent 过孔/双层铜 coupon 实跑记录（via3d live）")
    add("")
    add(f"- 生成时间（UTC）：{summary.get('generated_at_utc')}")
    add(f"- run_id：`{summary.get('run_id')}`")
    add(f"- **状态：`{status}`** — {summary.get('status_reason')}")
    add(f"- `verified_live = {_fmt(summary.get('verified_live'))}`；`has_live_loss_result = {_fmt(summary.get('has_live_loss_result'))}`；**硬件：`{summary.get('hardware_release_status')}`**")
    add(f"- 总耗时 {summary.get('elapsed_s')} s（timebox {summary.get('timebox_s')} s，timed_out={_fmt(summary.get('timed_out'))}）；求解耗时 {_fmt(solve.get('solve_s'))} s")
    add("")
    add("> 范围：两层 12×3×0.035 mm 铜条 + 两个电镀过孔桶的**简化 coupon**，非变压器/绕组/完整 PCB 叠层；无捕获盘、反焊盘、介质损耗、磁芯、温升或表面粗糙度。状态最高 `UNVERIFIED_LIVE`，不是制造或绝缘放行。")
    add("")

    add("## 1. 结论速览")
    add("")
    add("| 项目 | 结果 |")
    add("|---|---|")
    add(f"| analyze / is_solved | {_fmt(solve.get('analyze_returned'))} / {_fmt(solve.get('is_solved'))}（调用 {solve.get('analyze_calls', 0)} 次，runner_status={_fmt(solve.get('runner_status'))}） |")
    add(f"| 正常结束消息 | {_fmt((postchecks.get('normal_completion_message') or {}).get('passed'))}；错误消息数 {_fmt((postchecks.get('normal_completion_message') or {}).get('error_message_count'))} |")
    add(f"| 网格/自适应 | 总单元 {_fmt(((postchecks.get('mesh_statistics_captured') or {}).get('total_mesh_elements')))}；top_copper tets {_fmt(((postchecks.get('mesh_statistics_captured') or {}).get('top_copper_tets')))}；自适应 pass 数 {_fmt(len(mesh.get('adaptive_passes') or []))}；profile 收敛脚注 {_fmt(mesh.get('profile_converged_footnote'))} |")
    if results:
        for r in results:
            add(f"| {_fmt(r.get('frequency_hz'))} Hz | SolidLoss = **{_fmt(r.get('raw_solid_loss_w'))} W**（raw `.sd`）；R_ac = **{_fmt(r.get('r_ac_equivalent_ohm'))} Ω**（峰值约定 2P/I²，I={_fmt(r.get('amplitude_a'))} A）；R_ac/R_dc_naive = {_fmt(r.get('r_ac_over_r_dc_naive'))} |")
    else:
        add("| 损耗 / R_ac | 无有限 raw SolidLoss 结果（详见失败证据） |")
    add(f"| 必需后验检查失败项 | {', '.join(summary.get('failed_postchecks') or []) or '无'} |")
    add("")

    add("## 2. 模型、材料与激励")
    add("")
    add(f"- 求解器：AEDT 请求 `{_fmt(harness.get('aedt_version_requested'))}`，运行期 `aedt_version_id={_fmt(harness.get('aedt_version_id_runtime'))}`，PyAEDT `{_fmt(harness.get('pyaedt_version'))}`，非图形 `{_fmt(harness.get('non_graphical'))}`；运行期 `solution_type={_fmt(harness.get('solution_type_runtime'))}`（构造请求 `EddyCurrent`）。")
    add(f"- 铜：`{model.get('material', {}).get('name')}`，σ 设置 {_fmt(model.get('material', {}).get('conductivity_s_per_m_set'))} S/m，回读 {_fmt(model.get('material', {}).get('conductivity_s_per_m_readback'))} S/m。")
    add(f"- 叠层（mm）：底层 z∈[{_fmt(stack.get('bottom_copper_z_min_mm'))}, {_fmt(stack.get('bottom_copper_z_max_mm'))}]，顶层 z∈[{_fmt(stack.get('top_copper_z_min_mm'))}, {_fmt(stack.get('top_copper_z_max_mm'))}]，铜条 {_fmt(stack.get('top_copper_length_mm'))}×{_fmt(stack.get('top_copper_width_mm'))}×{_fmt(stack.get('top_copper_thickness_mm'))}，介质间隙 {_fmt(stack.get('dielectric_gap_mm'))}。")
    add(f"- 过孔：layout `{arr.get('layout')}`，数量 {arr.get('via_count')}，中心 {arr.get('centers_xy_mm')} mm，成品孔径 {_fmt(arr.get('finished_inner_diameter_mm'))} mm，镀层 {_fmt(arr.get('plating_thickness_mm'))} mm，外径 {_fmt(arr.get('outer_diameter_mm'))} mm，桶长 {_fmt(arr.get('barrel_length_mm'))} mm。")
    region = model.get("region") or {}
    add(f"- 区域 Region（live 覆写）：pad_type=`{region.get('pad_type')}`，pad_value_mm=`{region.get('pad_value_mm')}`（±X 为 0，使 x=0 两个端子面位于问题域边界），实测包围盒 `{region.get('bounding_box_mm')}` mm。")
    add(f"- 联合导体对象：`{_fmt(model.get('united_copper_object'))}`；unite 后对象 `{model.get('object_names_after_unite')}`；region 后对象 `{model.get('object_names_after_region')}`。")
    add(f"- 端子面 ID：`{model.get('terminal_face_ids')}`；边界属性：`{model.get('terminal_props')}`（I_in 流入、I_out 流出，IsSolid=True）。")
    add(f"- 激励约定：配置字段 `current_rms_a`={_fmt((summary.get('operating_point') or {}).get('current_amplitude_a'))} A；实际 AEDT assign_current 幅值按**峰值相量**处理，SolidLoss 为时间平均，因此 `R_ac = 2·P_solid / I_peak²`。该约定由 block 基准 1 kHz 点验证，本轮 via 模型未做低频/RMS 复核。")
    add("")

    add("## 3. 设置、求解证据与日志")
    add("")
    setup = summary.get("setup") or {}
    add(f"- Setup `{setup.get('name')}`，请求 `{setup.get('requested')}`，回读 `{setup.get('props_readback')}`；网格操作 `{setup.get('mesh_operation')}`。")
    add(f"- 进程：启动前 `{harness.get('pids_before')}`；结束后 `{harness.get('pids_after')}`；清理终止 PID `{harness.get('killed_pids')}`；遗留 `{harness.get('leftover_pids')}`；process_cleanup_ok={_fmt(harness.get('process_cleanup_ok'))}；owned_aedt_pid={_fmt(harness.get('owned_aedt_process_id'))}；desktop_released={_fmt(harness.get('desktop_released'))}。")
    add(f"- 子进程退出码 `{_fmt(harness.get('child_exit_code'))}`；最后 checkpoint 阶段 `{_fmt(harness.get('last_checkpoint_stage'))}`；timeout_last_stage `{_fmt(harness.get('timeout_last_stage'))}`。")
    if solve.get("aedt_messages"):
        add("- AEDT 消息：")
        for msg in solve.get("aedt_messages") or []:
            add(f"  - `{msg.replace('`', '')}`")
    else:
        add(f"- AEDT 消息：无（messages_error={_fmt(solve.get('messages_error'))}）")
    add("")
    add("### 3.1 原始 `.sd` 与 PyAEDT 交叉核对")
    add("")
    add(f"- `{raw_ext.get('authoritative_source')}`；results_root_exists={_fmt(raw_ext.get('results_root_exists'))}")
    for r in results:
        add(f"- {_fmt(r.get('frequency_hz'))} Hz: raw SolidLoss = {_fmt(r.get('raw_solid_loss_w'))} W，来源 `{r.get('source')}`")
    cross = raw_ext.get("pyaedt_vs_raw_unit_crosscheck") or {}
    add(f"- PyAEDT 交叉核对：available={_fmt(cross.get('available'))}，pyaedt_value={_fmt(cross.get('pyaedt_value'))}，raw_w={_fmt(cross.get('raw_w'))}，raw/pyaedt={_fmt(cross.get('raw_over_pyaedt_ratio'))}，consistent={_fmt(cross.get('consistent'))}。raw `.sd` 为权威瓦特值。")
    if raw_ext.get("notes"):
        add(f"- 原始解析备注：{raw_ext.get('notes')}")
    add(f"- 索引损耗表条目（非请求频率，已排除出 R_ac）：{len(raw_ext.get('indexed_loss_table_entries') or [])} 条。")
    add("")

    add("## 4. 网格与收敛")
    add("")
    stats = mesh.get("statistics") or {}
    add(f"- 总单元：{_fmt(stats.get('total_mesh_elements'))}；各对象：`{stats.get('objects')}`")
    passes = mesh.get("adaptive_passes") or []
    if passes:
        add(f"- 自适应 pass：`{passes}`")
    else:
        add("- 自适应 pass：未捕获")
    add(f"- profile 文件：`{mesh.get('profile_file')}`；所有 profile：`{mesh.get('profile_files')}`；收敛脚注 `{_fmt(mesh.get('profile_converged_footnote'))}`；未收敛警告存在 `{_fmt(mesh.get('adaptive_converged_warning_present'))}`。")
    add(f"- 多级网格收敛研究：本次未执行（`mesh_convergence_study_performed={_fmt(mesh.get('mesh_convergence_study_performed'))}`）。")
    add("")

    add("## 5. 后验检查")
    add("")
    add("| 检查 | 必需 | 通过 | 详情 |")
    add("|---|---|---|---|")
    for name, item in postchecks.items():
        detail = item.get("detail")
        if not isinstance(detail, str):
            detail = json.dumps(detail, ensure_ascii=False)
        add(f"| `{name}` | {_fmt(item.get('required'))} | {_fmt(item.get('passed'))} | {str(detail).replace('|', '/')[:400]} |")
    add("")
    add(f"- 未执行/未覆盖：{'; '.join(summary.get('postchecks_not_performed') or []) or '无'}")
    add(f"- R_dc 仅作尺度参考（非验证模型）：{_fmt((summary.get('r_dc_naive_reference') or {}).get('r_dc_naive_total_ohm'))} Ω；分量 `{summary.get('r_dc_naive_reference')}`")
    add("")

    add("## 6. 临时文件清理与进程确认")
    add("")
    add(f"- 临时目录：`{cleanup.get('workdir')}`；状态 `{cleanup.get('status')}`；removed={_fmt(cleanup.get('removed'))}；文件数 {cleanup.get('deleted_file_count')}；总字节 {cleanup.get('total_bytes_deleted')}；error={_fmt(cleanup.get('error'))}。")
    add(f"- 逐文件大小与 SHA-256 清单见 `{SUMMARY_JSON_NAME}` 的 `raw_cleanup.deleted_files`；结束后 `ansysedt.exe`/`MAXWELLCOMENGINE.exe` 遗留 `{harness.get('leftover_pids')}`。")
    add("")

    if status == STATUS_FAILED:
        add("## 7. 失败根因与日志尾部")
        add("")
        add(f"- 根因：{summary.get('status_reason')}")
        add(f"- runner error：`{solve.get('runner_error')}`（stage `{solve.get('runner_error_stage')}`）")
        if solve.get("aedt_messages"):
            add(f"- AEDT 消息尾部：`{solve.get('aedt_messages')[-6:]}`")
        if solve.get("child_log_tail"):
            add("")
            add("```text")
            lines.extend(str(x) for x in (solve.get("child_log_tail") or [])[-30:])
            add("```")
        add("")

    limitations_section = 8 if status == STATUS_FAILED else 7
    add(f"## {limitations_section}. 限制与状态边界")
    add("")
    for item in summary.get("limitations") or []:
        add(f"- {item}")
    add("")
    return "\n".join(lines) + "\n"


def write_summary_artifacts(summary: dict[str, Any], outdir: str | Path) -> tuple[Path, Path]:
    outdir = Path(outdir)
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
# Parent live orchestration
# ---------------------------------------------------------------------------
def run_live_parent(
    args: argparse.Namespace,
    config: Via3DConfig,
    run_id: str,
    *,
    allowed_root: str | Path = DEFAULT_TEMP_ROOT,
    snapshot_fn=process_snapshot,
) -> dict[str, Any]:
    """Run one timeboxed live attempt, hash+delete raw files, write compact artifacts."""
    allowed = Path(allowed_root).resolve()
    workdir = resolve_workdir(args.workdir, run_id, allowed_root=allowed)
    outdir = Path(args.outdir).resolve() if getattr(args, "outdir", None) is not None else DEFAULT_ARTIFACT_DIR
    started_at = utc_now()
    t0 = time.monotonic()
    pids_before = snapshot_fn()
    workdir.mkdir(parents=True, exist_ok=True)
    checkpoint_path = workdir / "checkpoint.json"
    tracker = CheckpointTracker(checkpoint_path, run_id)
    tracker.advance(
        "parent:spawn_prepared",
        details={"freq_hz": float(config.frequencies_hz[0]), "timebox_s": float(args.timebox_s)},
    )
    cmd = build_child_command(args, workdir, run_id)
    print(f"[via3d-live] workdir={workdir}", flush=True)
    print(f"[via3d-live] launching timeboxed child (timebox {args.timebox_s:g} s, freq {config.frequencies_hz[0]:g} Hz)", flush=True)
    managed = run_managed_child(
        cmd,
        workdir,
        float(args.timebox_s),
        pids_before=pids_before,
        snapshot_fn=snapshot_fn,
    )
    runner_result = read_json_if_exists(workdir / RUNNER_RESULT_FILENAME)
    child_status = read_json_if_exists(workdir / "live_child_status.json")
    checkpoints, last_checkpoint_stage, _ = read_checkpoint_history(checkpoint_path)
    if not checkpoints:
        checkpoints = [{"stage": "parent:spawn_prepared", "at_utc": started_at, "elapsed_s": 0.0}]
    finished_at = utc_now()
    elapsed = time.monotonic() - t0
    summary = build_live_summary(
        workdir=workdir,
        config=config,
        run_id=run_id,
        runner_result=runner_result if isinstance(runner_result, dict) else None,
        child_status=child_status if isinstance(child_status, dict) else None,
        child_exit_code=managed["child_exit_code"],
        timed_out=bool(managed["timed_out"]),
        timebox_s=float(args.timebox_s),
        checkpoints=checkpoints,
        timeout_last_stage=(last_checkpoint_stage if managed["timed_out"] else None),
        child_log_tail=managed["child_log_tail"],
        process_info=managed["process_info"],
        started_at_utc=started_at,
        finished_at_utc=finished_at,
        elapsed_s=elapsed,
    )
    summary["child_command"] = [str(x) for x in cmd]
    # raw files are now hashed and removed
    cleanup = cleanup_workdir_with_manifest(workdir, allowed_root=allowed)
    summary["raw_cleanup"] = cleanup
    if managed["timed_out"]:
        summary["raw_cleanup"]["timebox_note"] = "Raw dir cleaned after timeout kill."
    json_path, md_path = write_summary_artifacts(summary, outdir)
    print(f"[via3d-live] status={summary['status']} json={json_path} ({json_path.stat().st_size} bytes) md={md_path}", flush=True)
    print(f"[via3d-live] raw_cleanup removed={cleanup['removed']} files={cleanup['deleted_file_count']} bytes={cleanup['total_bytes_deleted']}", flush=True)
    return summary


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python scripts/run_maxwell_via_live.py",
        description="Maxwell 3D EddyCurrent via/double-layer-copper coupon live runner (dry-run by default; --execute opt-in).",
    )
    parser.add_argument("--execute", action="store_true", help="Opt in to one real non-graphical AEDT attempt (default: dry-run only)")
    parser.add_argument("--timebox-s", type=float, default=DEFAULT_TIMEBOX_S, help="Wall-clock timebox in seconds (default 900)")
    parser.add_argument("--workdir", default=None, help="Optional empty temp workdir: direct child named maxwell_via_live_tmp_* under D:\\Temp\\19863\\opencode")
    parser.add_argument("--outdir", default=str(DEFAULT_ARTIFACT_DIR), help="Compact artifact directory (default artifacts/maxwell_via3d)")
    parser.add_argument("--run-id", default=None, help="Optional run id used in checkpoint/workdir names")
    parser.add_argument("--freq-hz", type=float, default=DEFAULT_FREQ_HZ, help="Single solve frequency in Hz (default 100000)")
    parser.add_argument("--aedt-version", default=DEFAULT_AEDT_VERSION, help="AEDT version string (default 2026.1)")
    parser.add_argument("--max-passes", type=int, default=12)
    parser.add_argument("--min-passes", type=int, default=1)
    parser.add_argument("--percent-error", type=float, default=1.0)
    parser.add_argument("--mesh-max-length-mm", type=float, default=DEFAULT_MESH_MAX_LENGTH_MM, help="Length mesh max edge inside copper, mm (default 0.2)")
    parser.add_argument("--mesh-max-elements", type=int, default=DEFAULT_MESH_MAX_ELEMENTS)
    parser.add_argument("--cores", type=int, default=DEFAULT_CORES)
    parser.add_argument("--current-a", type=float, default=1.0, help="AEDT assign_current amplitude in A (peak phasor; default 1.0)")
    parser.add_argument("--_live-child", action="store_true", help=argparse.SUPPRESS)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    run_id = args.run_id or default_run_id()
    if not _RUN_ID_RE.match(run_id):
        parser.error(f"--run-id must match {_RUN_ID_RE.pattern}")
    if not math.isfinite(float(args.timebox_s)) or float(args.timebox_s) <= 0.0:
        parser.error("--timebox-s must be finite and > 0")
    if not math.isfinite(float(args.mesh_max_length_mm)) or float(args.mesh_max_length_mm) <= 0.0:
        parser.error("--mesh-max-length-mm must be finite and > 0")
    try:
        config = build_config(args)
    except (TypeError, ValueError) as exc:
        parser.error(str(exc))

    if args._live_child:
        if not args.execute:
            parser.error("--_live-child requires --execute")
        if args.workdir is None:
            parser.error("--_live-child requires --workdir")
        return run_live_child(args, config)

    if not args.execute:
        payload = build_dry_run_payload(args, config, run_id)
        print(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False))
        return 0

    try:
        summary = run_live_parent(args, config, run_id)
    except ValueError as exc:
        parser.error(str(exc))
    except Exception as exc:  # pragma: no cover - defensive harness failure
        print(f"via3d live harness error: {type(exc).__name__}: {exc}", file=sys.stderr)
        traceback.print_exc()
        return 2
    return 0 if summary.get("status") == STATUS_UNVERIFIED_LIVE else 1


if __name__ == "__main__":
    raise SystemExit(main())
