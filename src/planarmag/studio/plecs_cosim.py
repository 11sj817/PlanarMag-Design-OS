"""Studio V1 PLECS steady-window automation and Maxwell<->PLECS co-simulation exchange.

Public API
----------
``preflight_plecs(...) -> dict``
    Read-only pre-flight before an authorized PLECS run: installation, source
    model SHA-256, measured-coefficient seed SHA-256, read-only TCP probe of
    ``127.0.0.1:1080`` (connect + close, **no XML-RPC payload**), process list
    (read-only ``tasklist``), unresolved campaign locks, memory, disk and
    existing result evidence.  Never sends RPC, never starts/stops/kills a
    PLECS process, never writes a file.  Missing prerequisites produce
    ``ok=False, status="BLOCKED"`` (never raise for environment issues).
``catalog_plecs_evidence(...) -> dict``
    Read-only catalog of existing real PLECS evidence: the 48 V ``eqA48_5``
    hot-start 16-cycle window (1.2 ms simulation, last 240 us / 29 complete
    raw cycles, 123.9157 kHz, Pin/Pout/unallocated), the 20+20 task-book gap
    (needs 40 complete cycles -> UNVERIFIED), the old V0.1.7 0.2 ms startup
    partial window (0 GH edges / zero power -> rejected) and the unverified
    cold start.  Missing/unreadable files degrade gracefully to ``missing``.
``validate_waveform_arrays(t, values, ...) -> dict`` and
``assess_steady_window(window, cycles=16, samples_per_cycle=256) -> dict``
    Independent offline steady-window assessment: own hysteretic rising-edge
    detection, cycle slicing, uniform resampling, mean/RMS, half-window drift,
    Pin/Pout/T1 power, LLC KCL, FFT harmonics 1..15 with complex phasors, and
    the task-book 20+20 two-window criterion.  Windows with < 40 complete
    cycles are reported as ``task_20plus20_status="UNVERIFIED"`` (not
    evaluable, not satisfiable).  Zero-edge / zero-power startup windows are
    ``REJECTED``.  ``window`` may be a dict of arrays, an analysis summary
    dict or a path (``wave.npz``, raw PLECS JSON, compact/cycles CSV, analysis
    ``result.json`` with linked ``wave.npz``, or a directory).
``build_cosim_exchange(project, maxwell_result=None, plecs_result=None) -> dict``
    Bidirectional interface document.  PLECS -> Maxwell excitation carries
    Ir/Ia/Ib RMS, fundamental and 2..15 harmonic complex phasors, frequency and
    operating condition (temperature etc.) from the existing hot-start window
    or a supplied result.  Maxwell -> PLECS back-fill normalises Lm, leakage
    inductance, winding R_dc/R_ac/F_R, ports, source and SI units.  A duplicate
    accounting audit lists the parameters already contained in the PLECS
    model (Lmag3, L_ext+Lp3+L_stray, R_wp, R_ws) and forbids simply adding
    Maxwell-extracted inductance/resistance on top: choose *override* or
    *loss post-process* (replace the existing term), never both.  Missing data
    stays ``UNVERIFIED``.
``plan_steady_window_run(project=None, target_cycles=40, ...) -> dict``
    Planning-only specification for a 48 V ``eqA48_5`` hot-start 1.2 ms
    simulation whose OutputTimes cover 0.8-1.2 ms (20001 points at 20 ns,
    about 49 complete cycles, worst-case >= 48) so that two consecutive
    20-cycle windows (40 cycles) can be evaluated.  Includes hashes, timeouts,
    cost bracket, temp-copy/cleanup rules, failure retention and acceptance
    gates.  Default ``executed=False, status="PLANNED"``.
``run_hot_start_window(spec, out_dir, allow_live=False) -> dict``
    Default **dry-run**: validates the spec and writes nothing, sends no RPC.
    Only ``allow_live=True`` (never used by this subagent; requires parent/
    user authorization) runs the single continuous ``plecs.simulate`` call on
    a uniquely renamed temporary copy through the existing bounded XML-RPC
    adapter, saves ``wave.npz``/``rpc.json``/``result.json``/``run.log`` and
    ``cleanup_manifest.json`` to ``out_dir``, deletes the temporary directory,
    verifies the source model SHA-256 is unchanged and reports real
    ``FAILED``/``BLOCKED`` outcomes.  All live-path exceptions are caught.

Status honesty
--------------
``PLANNED``/``PLANNED_DRY_RUN``/``READY_FOR_AUTHORIZED_LIVE_RUN`` are not
simulation results.  ``PASS_20PLUS20_HOT_START_NUMERICS_ONLY`` (if ever
produced by an authorized live run) is limited to the 48 V hot-start 20+20
numerical criterion; cold start, long-term thermal steady state, per-device
loss closure and hardware remain UNVERIFIED / ``NOT_RELEASED``.  A 1.2158 W
unallocated residual is a simulation algebraic residual, **not** a measured
loss.  The old 0.2 ms window stays rejected.  Hardware is **NOT_RELEASED**.

CLI (read-only; no live execution entry point)::

    python -m planarmag.studio.plecs_cosim preflight
    python -m planarmag.studio.plecs_cosim catalog
    python -m planarmag.studio.plecs_cosim plan
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import importlib.util
import io
import json
import math
import os
import re
import socket
import sys
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from planarmag.solvers.plecs import adapter as plecs_adapter
from planarmag.studio import environment as _studio_environment

try:  # numpy is a project dependency; lazy failures are turned into clear errors
    import numpy as _np
except Exception:  # pragma: no cover - environment dependent
    _np = None

__all__ = [
    "HARDWARE",
    "DEFAULT_PORT",
    "DEFAULT_HOST",
    "EXPECTED_MODEL_SHA256",
    "EXPECTED_SEED_SHA256",
    "preflight_plecs",
    "catalog_plecs_evidence",
    "validate_waveform_arrays",
    "assess_steady_window",
    "build_cosim_exchange",
    "plan_steady_window_run",
    "run_hot_start_window",
    "main",
]

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

HARDWARE = "NOT_RELEASED"
MODULE_SCHEMA = "studio_plecs_cosim_v1"
PREFLIGHT_SCHEMA = "studio_plecs_preflight_v1"
CATALOG_SCHEMA = "studio_plecs_evidence_catalog_v1"
ASSESS_SCHEMA = "studio_plecs_steady_assessment_v1"
COSIM_SCHEMA = "studio_plecs_cosim_exchange_v1"
PLAN_SCHEMA = "studio_plecs_steady_window_plan_v1"
RUN_SCHEMA = "studio_plecs_steady_window_run_v1"

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_TEMP_ROOT = Path(r"D:\Temp\19863\opencode")
DEFAULT_TEMP_ROOT_ENV = "PMDOS_PLECS_TEMP_ROOT"

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 1080
DEFAULT_PORT_PROBE_TIMEOUT_S = 1.0
MIN_FREE_MEMORY_GIB = 3.0
MIN_FREE_DISK_GIB = 1.0
GIB = 1024 ** 3

EXPECTED_MODEL_SHA256 = "8b416f4b64bcb9bbd43393e3d4b0ef6827192e2fef80083dfcd754b5f41e78b7"
EXPECTED_SEED_SHA256 = "4cf5aae8db93a379d6d565c051c2555e76ca765e89e8b0800f5afe821775362d"

EXPERIMENT_ID = "PM020-20261229-01a2c024"
ANALYSIS_REL = f"artifacts/experiments/{EXPERIMENT_ID}/analysis/1798527798-a9087ff1"
RUN_REL = f"artifacts/experiments/{EXPERIMENT_ID}/runs/plecs/86e5e229acd97900/1798527798-a9087ff1"
EXPERIMENT_REL = f"artifacts/experiments/{EXPERIMENT_ID}"
PLECS_LIVE_REL = "artifacts/plecs_live"
CAMPAIGN_REL = "projects/EXPERIMENT-020/campaign.json"
STUDIO_RUN_ROOT_REL = "artifacts/v1_studio/plecs_runs"

OLD_STARTUP_WINDOW_END_S = 0.0002
GATE_DRIVE_EARLIEST_S = 0.003222857142857143  # Pdel cold-start default (structure JSON)
HOT_DURATION_S = 0.0012
HOT_LAST_WINDOW_S = 0.00024
HOT_NOMINAL_FREQUENCY_HZ = 123915.73729863699
HOT_BASELINE_SIMULATE_S = 29.88422559999981
HOT_BASELINE_OUTPUT_POINTS = 12001
HOT_REQUIRED_40_CYCLES_S = 40.0 / HOT_NOMINAL_FREQUENCY_HZ  # ~322.79 us
TASK_CYCLES_PER_WINDOW = 20
TASK_TOTAL_CYCLES = 40

DEFAULT_53_MAP = {
    "Ir_A": 0,
    "Im_A": 1,
    "Vp_V": 5,
    "Ia_A": 6,
    "Ib_A": 7,
    "Iin_A": 8,
    "GH": 12,
    "Vload_V": 51,
    "Iload_A": 52,
}
WINDING_CURRENT_NAMES = ("Ir_A", "Im_A", "Ip_A", "Ia_A", "Ib_A")
HARMONIC_DEFAULT_LLC = ("Ir_A", "Im_A", "Ip_A", "Ia_A", "Ib_A", "Vp_V")
REQUIRED_EXCITATION_CURRENTS = ("Ir_A", "Ia_A", "Ib_A")

#: Parameters already present in the LLC16K.plecs model (read-only literals from
#: the recorded hot-start model copy, SHA 8b416f4b...).  They are parsed from the
#: live source file when readable; these values are the recorded fallback.
RECORDED_PLECS_BUILTINS = {
    "Lmag3_h": 1.2238751426830944e-05,
    "L_m_h": 1.1970800954476011e-05,
    "L_ext_h": 3.3372922299999998e-06,
    "Lp3_h": 1.0658729087905526e-07,
    "L_stray_h": 0.0,
    "L_series_h": 3.443879520879055e-06,
    "R_wp_ohm": 0.0125,
    "R_ws_ohm": 0.00371405,
    "na3": 2.2472258528184392,
    "nb3": 2.240889653957258,
    "V_DC_V": 48.0,
}

#: Recorded 16-cycle hot-start winding loss split (result.json.losses_w.winding).
RECORDED_WINDING_LOSS_W = {
    "total_w": 0.7226471625857592,
    "primary_w": 0.0125 * 5.253085400903159**2,
    "secondary_w": 0.00371405 * (7.103586347316496**2 + 7.157995074450169**2),
}

_UNIT_SCALES: dict[str, dict[str, float]] = {
    "H": {"h": 1.0, "mh": 1e-3, "uh": 1e-6, "µh": 1e-6, "μh": 1e-6, "nh": 1e-9, "ph": 1e-12},
    "ohm": {
        "ohm": 1.0,
        "ohms": 1.0,
        "ω": 1.0,
        "mohm": 1e-3,
        "mω": 1e-3,
        "uohm": 1e-6,
        "µohm": 1e-6,
        "kohm": 1e3,
        "kω": 1e3,
    },
    "Hz": {"hz": 1.0, "khz": 1e3, "mhz": 1e6},
    "-": {"-": 1.0, "1": 1.0, "": 1.0, "ratio": 1.0, "dimensionless": 1.0},
}


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _compact_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _short_error(exc: BaseException, limit: int = 240) -> str:
    text = f"{type(exc).__name__}: {exc}".replace("\r", " ").replace("\n", " ")
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _check(name: str, status: str, detail: str, required: bool) -> dict[str, Any]:
    return {"name": name, "status": status, "detail": detail, "required": bool(required)}


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _require_numpy():
    if _np is None:
        raise RuntimeError("numpy is required for waveform assessment / co-simulation exchange")
    return _np


def _as_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _as_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(number) or not number.is_integer():
        return None
    return int(number)


def _first_float(container: Mapping[str, Any] | None, keys: Sequence[str]) -> float | None:
    if not isinstance(container, Mapping):
        return None
    for key in keys:
        if key in container:
            value = _as_float(container[key])
            if value is not None:
                return value
    return None


def _json_clean(value: Any) -> Any:
    """Convert numpy/Path values and non-finite floats into strict JSON-safe data."""
    if isinstance(value, Mapping):
        return {str(key): _json_clean(item) for key, item in value.items()}
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, (str, type(None))):
        return value
    if isinstance(value, (bytes, bytearray)):
        return value.decode("utf-8", errors="replace")
    if hasattr(value, "tolist") and callable(getattr(value, "tolist")):
        try:
            return _json_clean(value.tolist())
        except Exception:
            pass
    if hasattr(value, "item") and callable(getattr(value, "item")):
        try:
            return _json_clean(value.item())
        except Exception:
            pass
    if isinstance(value, (list, tuple, set)):
        return [_json_clean(item) for item in value]
    return str(value)


def _json_dumps(value: Any, *, indent: int | None = None) -> str:
    return json.dumps(_json_clean(value), ensure_ascii=False, indent=indent, allow_nan=False)


def _read_json_safe(path: Path) -> tuple[Any | None, str | None]:
    try:
        if not path.exists():
            return None, "file_not_found"
        if not path.is_file():
            return None, "not_a_file"
        return json.loads(path.read_text(encoding="utf-8-sig")), None
    except Exception as exc:
        return None, _short_error(exc)


def _write_text_atomic(path: Path, text: str) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=target.name + ".", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return target


def _write_json_atomic(path: Path, data: Any) -> Path:
    return _write_text_atomic(Path(path), _json_dumps(data, indent=2) + "\n")


def _file_meta(path: Path, *, with_hash: bool = True) -> dict[str, Any]:
    meta: dict[str, Any] = {"path": str(path), "exists": False, "size_bytes": None, "sha256": None}
    try:
        if path.is_file():
            meta["exists"] = True
            meta["size_bytes"] = path.stat().st_size
            if with_hash:
                meta["sha256"] = _sha256_file(path)
    except OSError as exc:
        meta["error"] = _short_error(exc)
    return meta


def _rel_to_root(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except Exception:
        return str(path)


def _resolve_temp_root(temp_root: str | os.PathLike[str] | None = None) -> Path:
    if temp_root is not None:
        return Path(temp_root)
    env = os.environ.get(DEFAULT_TEMP_ROOT_ENV)
    if env:
        return Path(env)
    return DEFAULT_TEMP_ROOT


def _nearest_writable(path: Path) -> dict[str, Any]:
    probe = Path(path)
    try:
        probe = probe.resolve()
    except OSError:
        pass
    candidate = probe
    while not candidate.exists() and candidate.parent != candidate:
        candidate = candidate.parent
    writable = bool(candidate.exists() and os.access(candidate, os.W_OK))
    return {
        "path": str(path),
        "nearest_existing": str(candidate),
        "writable_probe": writable,
        "exists": probe.exists(),
        "note": "os.access only; nothing created or written",
    }


# ---------------------------------------------------------------------------
# Default model / seed path resolution (read-only)
# ---------------------------------------------------------------------------


def _default_model_path() -> Path | None:
    resolver = getattr(plecs_adapter, "_default_sibling_model_path", None)
    if not callable(resolver):
        return None
    try:
        return Path(resolver())
    except Exception:
        return None


def _default_seed_path_from_model(model_path: Path) -> Path:
    return model_path.parents[1] / "07_核验记录" / "原始数据" / "开关输入" / "终版系数.json"


def _resolve_model_and_seed(
    model_path: str | os.PathLike[str] | None = None,
    seed_path: str | os.PathLike[str] | None = None,
) -> tuple[Path | None, Path | None]:
    model = Path(model_path) if model_path is not None else _default_model_path()
    if seed_path is not None:
        seed = Path(seed_path)
    elif model is not None:
        seed = _default_seed_path_from_model(model)
    else:
        seed = None
    return model, seed


def _parse_model_params_from_text(text: str) -> dict[str, float]:
    """Parse numeric ``"NAME = value;"`` initialization literals from .plecs text."""
    params: dict[str, float] = {}
    for key, raw in re.findall(r'^"(\w+) = ([-+0-9.eE]+);', text, flags=re.M):
        value = _as_float(raw)
        if value is not None:
            params[key] = value
    return params


def _inspect_model_source(path: Path | None, expected_sha256: str | None) -> dict[str, Any]:
    out: dict[str, Any] = {
        "path": str(path) if path is not None else None,
        "exists": False,
        "is_file": False,
        "size_bytes": None,
        "sha256": None,
        "expected_sha256": expected_sha256,
        "matches_expected": None,
        "readable": False,
        "header_name": None,
        "header_version": None,
        "header_time_span_s": None,
        "error": None,
        "read_only": True,
    }
    if path is None:
        out["error"] = "model_path_unresolved"
        return out
    try:
        if not path.exists():
            out["error"] = "file_not_found"
            return out
        if not path.is_file():
            out["error"] = "not_a_file"
            return out
        raw = path.read_bytes()
        out["exists"] = True
        out["is_file"] = True
        out["size_bytes"] = len(raw)
        out["sha256"] = _sha256_bytes(raw)
        out["readable"] = True
        out["matches_expected"] = (
            out["sha256"] == expected_sha256 if isinstance(expected_sha256, str) and expected_sha256 else None
        )
        text = raw.decode("utf-8", errors="replace")
        header = plecs_adapter.parse_plecs_header_text(text)
        fields = header.get("header_fields") or {}
        out["header_name"] = fields.get("Name")
        out["header_version"] = fields.get("Version")
        out["header_time_span_s"] = _as_float(fields.get("TimeSpan"))
        out["is_native_plecs_text"] = bool(header.get("is_native_plecs_text"))
    except Exception as exc:
        out["error"] = _short_error(exc)
    return out


def _inspect_seed_source(path: Path | None, expected_sha256: str | None, case: str = "eqA48_5") -> dict[str, Any]:
    out: dict[str, Any] = {
        "path": str(path) if path is not None else None,
        "exists": False,
        "is_file": False,
        "size_bytes": None,
        "sha256": None,
        "expected_sha256": expected_sha256,
        "matches_expected": None,
        "readable": False,
        "case": case,
        "seed_model_sha256": None,
        "case_found": False,
        "case_duration_ms": None,
        "case_params": None,
        "error": None,
    }
    if path is None:
        out["error"] = "seed_path_unresolved"
        return out
    try:
        if not path.exists():
            out["error"] = "file_not_found"
            return out
        if not path.is_file():
            out["error"] = "not_a_file"
            return out
        raw = path.read_bytes()
        out["exists"] = True
        out["is_file"] = True
        out["size_bytes"] = len(raw)
        out["sha256"] = _sha256_bytes(raw)
        out["readable"] = True
        out["matches_expected"] = (
            out["sha256"] == expected_sha256 if isinstance(expected_sha256, str) and expected_sha256 else None
        )
        data = json.loads(raw.decode("utf-8-sig"))
        out["seed_model_sha256"] = data.get("model")
        for row in data.get("jobs") or []:
            try:
                if isinstance(row, (list, tuple)) and len(row) >= 3 and row[0] == case:
                    out["case"] = row[0]
                    out["case_found"] = True
                    out["case_duration_ms"] = _as_float(row[1])
                    out["case_params"] = dict(row[2]) if isinstance(row[2], Mapping) else None
                    break
            except Exception:
                continue
    except Exception as exc:
        out["error"] = _short_error(exc)
    return out


# ---------------------------------------------------------------------------
# Read-only environment probes
# ---------------------------------------------------------------------------


def _probe_tcp_port(
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    timeout_s: float = DEFAULT_PORT_PROBE_TIMEOUT_S,
    socket_factory: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Read-only TCP reachability probe: connect then immediately close; no bytes sent."""
    factory = socket_factory or socket.socket
    out: dict[str, Any] = {
        "host": host,
        "port": int(port),
        "timeout_s": float(timeout_s),
        "listening": False,
        "state": "UNKNOWN",
        "error_type": None,
        "error": None,
        "probe": "tcp_connect_then_close_no_bytes_sent",
        "checked_at": _utc_now_iso(),
    }
    sock: Any = None
    try:
        sock = factory(socket.AF_INET, socket.SOCK_STREAM)
        if hasattr(sock, "settimeout"):
            sock.settimeout(timeout_s)
        try:
            sock.connect((host, int(port)))
        except AttributeError:
            rc = sock.connect_ex((host, int(port)))
            if rc != 0:
                out["state"] = "CLOSED"
                out["error_type"] = "ConnectionRefusedError"
                out["error"] = f"connect_ex rc={rc}"
                return out
        out["listening"] = True
        out["state"] = "LISTENING"
    except ConnectionRefusedError as exc:
        out["state"] = "CLOSED"
        out["error_type"] = type(exc).__name__
        out["error"] = _short_error(exc)
    except (socket.timeout, TimeoutError) as exc:
        out["state"] = "TIMEOUT"
        out["error_type"] = type(exc).__name__
        out["error"] = _short_error(exc)
    except OSError as exc:
        out["state"] = "ERROR"
        out["error_type"] = type(exc).__name__
        out["error"] = _short_error(exc)
    except Exception as exc:  # pragma: no cover - defensive for mocked factories
        out["state"] = "ERROR"
        out["error_type"] = type(exc).__name__
        out["error"] = _short_error(exc)
    finally:
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass
    return out


def _discover_plecs_installation(install_roots: Sequence[str | os.PathLike[str]] | None = None) -> dict[str, Any]:
    try:
        roots = [str(r) for r in install_roots] if install_roots is not None else None
        install = plecs_adapter._discover_installation(roots)
        return {
            "found": bool(install.get("found")),
            "version": install.get("version"),
            "primary_executable": install.get("primary_executable"),
            "server_executable": install.get("server_executable"),
            "executable_paths": list(install.get("executable_paths") or []),
            "roots_checked": list(install.get("roots_checked") or []),
            "launch_attempted": False,
        }
    except Exception as exc:
        return {
            "found": False,
            "version": None,
            "primary_executable": None,
            "server_executable": None,
            "executable_paths": [],
            "roots_checked": [],
            "launch_attempted": False,
            "error": _short_error(exc),
        }


def _list_plecs_processes(process_lister: Callable[[], Any] | None = None) -> dict[str, Any]:
    """List PLECS.exe / PLECS_server.exe processes read-only (never kills/starts)."""
    out: dict[str, Any] = {
        "available": False,
        "processes": [],
        "names_checked": ["PLECS.exe", "PLECS_server.exe"],
        "method": "injected_process_lister" if process_lister is not None else "tasklist/ps (read-only)",
        "error": None,
    }
    try:
        raw = process_lister() if process_lister is not None else _studio_environment._list_processes()
        if isinstance(raw, Mapping) and "processes" in raw:
            out["available"] = bool(raw.get("available", True))
            procs = raw.get("processes") or {}
            if isinstance(procs, Mapping):
                for name, entries in procs.items():
                    if str(name).lower() in ("plecs.exe", "plecs_server.exe"):
                        for entry in entries or []:
                            if isinstance(entry, Mapping):
                                out["processes"].append(
                                    {
                                        "name": entry.get("name", name),
                                        "pid": entry.get("pid"),
                                        "memory": entry.get("memory"),
                                    }
                                )
            elif isinstance(procs, list):
                for entry in procs:
                    if isinstance(entry, Mapping) and str(entry.get("name", "")).lower() in (
                        "plecs.exe",
                        "plecs_server.exe",
                    ):
                        out["processes"].append(dict(entry))
            if raw.get("error"):
                out["error"] = str(raw.get("error"))
        elif isinstance(raw, (list, tuple)):
            out["available"] = True
            for entry in raw:
                if isinstance(entry, Mapping) and str(entry.get("name", "")).lower() in (
                    "plecs.exe",
                    "plecs_server.exe",
                ):
                    out["processes"].append(dict(entry))
        else:
            out["available"] = False
            out["error"] = f"unexpected process_lister result type {type(raw).__name__}"
    except Exception as exc:
        out["available"] = False
        out["error"] = _short_error(exc)
    return out


def _inspect_campaign_locks(root: Path) -> dict[str, Any]:
    experiment_dir = root / EXPERIMENT_REL
    pending: list[str] = []
    try:
        if experiment_dir.is_dir():
            for marker in sorted((experiment_dir / "runs").glob("*/*/*/pending.json")):
                pending.append(_rel_to_root(marker, root))
    except OSError:
        pass
    studio_pending: list[str] = []
    studio_root = root / STUDIO_RUN_ROOT_REL
    try:
        if studio_root.is_dir():
            for marker in sorted(studio_root.glob("*/pending.json")):
                studio_pending.append(_rel_to_root(marker, root))
    except OSError:
        pass
    writer_marker = experiment_dir / ".writer"
    return {
        "experiment_dir": str(experiment_dir),
        "experiment_dir_exists": experiment_dir.is_dir(),
        "pending_markers": pending,
        "studio_pending_markers": studio_pending,
        "unresolved_pending": bool(pending or studio_pending),
        "writer_marker_exists": writer_marker.exists(),
        "writer_marker_note": (
            "campaign.py uses an OS lease on .writer; existence alone is not proof of an active lock "
            "and preflight never opens/locks/writes it (read-only)."
        ),
    }


def preflight_plecs(
    *,
    root: str | os.PathLike[str] | None = None,
    model_path: str | os.PathLike[str] | None = None,
    seed_path: str | os.PathLike[str] | None = None,
    temp_root: str | os.PathLike[str] | None = None,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    timeout_s: float = DEFAULT_PORT_PROBE_TIMEOUT_S,
    socket_factory: Callable[..., Any] | None = None,
    process_lister: Callable[[], Any] | None = None,
    install_roots: Sequence[str | os.PathLike[str]] | None = None,
    memory_reader: Callable[[], Mapping[str, Any]] | None = None,
    disk_reader: Callable[[str | os.PathLike[str]], Mapping[str, Any]] | None = None,
    expected_model_sha256: str | None = None,
    expected_seed_sha256: str | None = None,
) -> dict[str, Any]:
    """Read-only PLECS pre-flight; never sends RPC, never starts/stops processes."""
    root_path = Path(root).resolve() if root is not None else PROJECT_ROOT
    port_int = _as_int(port)
    if port_int is None or not (1 <= port_int <= 65535):
        raise ValueError(f"invalid port: {port!r}")
    timeout_val = _as_float(timeout_s)
    if timeout_val is None or timeout_val <= 0:
        raise ValueError(f"invalid timeout_s: {timeout_s!r}")
    exp_model = expected_model_sha256 or EXPECTED_MODEL_SHA256
    exp_seed = expected_seed_sha256 or EXPECTED_SEED_SHA256

    checks: list[dict[str, Any]] = []
    diagnostics: list[str] = []

    # 1) installation
    installation = _discover_plecs_installation(install_roots)
    if installation["found"]:
        checks.append(
            _check(
                "plecs_installation",
                "PASS",
                f"PLECS 可执行文件存在: {installation['primary_executable']} "
                f"(version {installation['version'] or '未知'}；只读检查，未启动)。",
                True,
            )
        )
    else:
        checks.append(
            _check(
                "plecs_installation",
                "FAIL",
                "未定位到 PLECS.exe / PLECS_server.exe（只读检查 D:\\PLECS、Program Files、PLECS_HOME 与注册表）。",
                True,
            )
        )
        diagnostics.append("未找到 PLECS 安装：真实运行将 BLOCKED；本预检未启动 PLECS、未写注册表/首选项。")

    # 2) source model
    model, seed = _resolve_model_and_seed(model_path, seed_path)
    model_info = _inspect_model_source(model, exp_model)
    if model_info["exists"] and model_info["matches_expected"]:
        checks.append(
            _check(
                "model_source_sha256",
                "PASS",
                f"LLC 模型存在且 SHA-256 与已识别基线一致 ({model_info['sha256']})；"
                f"header Name={model_info.get('header_name')!r}, TimeSpan={model_info.get('header_time_span_s')} s；只读。",
                True,
            )
        )
    elif model_info["exists"]:
        checks.append(
            _check(
                "model_source_sha256",
                "FAIL",
                f"LLC 模型存在但 SHA-256 不匹配: actual={model_info['sha256']} expected={exp_model}；"
                "hot_window 会拒绝未识别模型。",
                True,
            )
        )
        diagnostics.append("源模型哈希与已识别基线不一致：请确认模型版本，不要直接运行。")
    else:
        checks.append(
            _check(
                "model_source_sha256",
                "FAIL",
                f"未找到 LLC 源模型（{model_info.get('path')}；error={model_info.get('error')}）；冷启动/热启动真实运行均需可验证模型。",
                True,
            )
        )
        diagnostics.append("LLC16K.plecs 不可定位或不可读：真实运行将 BLOCKED（已按 graceful 处理，未抛异常）。")

    # 3) measured-coefficient seed
    seed_info = _inspect_seed_source(seed, exp_seed, case="eqA48_5")
    seed_ok = bool(
        seed_info["exists"]
        and seed_info["matches_expected"]
        and seed_info["case_found"]
        and seed_info["case_duration_ms"] == 1.2
        and isinstance(seed_info["case_params"], Mapping)
        and seed_info["case_params"].get("V_DC") == 48
        and seed_info["case_params"].get("labHot") == 1
        and seed_info["case_params"].get("Ctl") == 0
    )
    if seed_ok:
        checks.append(
            _check(
                "seed_eqA48_5_sha256",
                "PASS",
                f"终版系数.json SHA-256 一致 ({seed_info['sha256']})；eqA48_5 = 1.2 ms, "
                "V_DC=48, labHot=1, Ctl=0（只读解析）。",
                True,
            )
        )
    else:
        checks.append(
            _check(
                "seed_eqA48_5_sha256",
                "FAIL",
                f"终版系数.json 缺失/哈希不符/eqA48_5 工况不符（exists={seed_info['exists']}, "
                f"sha_match={seed_info['matches_expected']}, case_found={seed_info['case_found']}, "
                f"duration={seed_info['case_duration_ms']}, error={seed_info['error']}）。",
                True,
            )
        )
        diagnostics.append("热启动种子文件不可用：真实运行将 BLOCKED（需要 V_DC=48, labHot=1, Ctl=0, 1.2 ms）。")

    # 4) read-only TCP port probe
    port_info = _probe_tcp_port(host, port_int, timeout_val, socket_factory)
    if port_info["listening"]:
        checks.append(
            _check(
                "port_1080_listening",
                "PASS",
                f"{host}:{port_int} 正在监听（只读 TCP connect+close，未发送任何 RPC 负载字节）。",
                True,
            )
        )
    else:
        checks.append(
            _check(
                "port_1080_listening",
                "FAIL",
                f"{host}:{port_int} 未监听（state={port_info['state']}, error={port_info['error']}）；"
                "真实 RPC 运行将 BLOCKED，但离线评估/规划不受影响。",
                True,
            )
        )
        diagnostics.append(
            f"PLECS XML-RPC 端口 {host}:{port_int} 未监听：请由用户手动启动已开启 RPC 的 PLECS；本预检不会启动进程。"
        )

    # 5) read-only process list
    processes = _list_plecs_processes(process_lister)
    if processes["available"] and processes["processes"]:
        checks.append(
            _check(
                "plecs_processes",
                "INFO",
                f"检测到运行中的 PLECS 进程: {processes['processes']}（只读 tasklist/注入列表，未终止/未操作）。",
                False,
            )
        )
    elif processes["available"]:
        checks.append(
            _check(
                "plecs_processes",
                "WARN",
                "未检测到 PLECS.exe / PLECS_server.exe 运行中的进程（只读；未启动）。",
                False,
            )
        )
        diagnostics.append("未检测到 PLECS 进程：RPC 端口通常也不会监听；需要用户手动启动 PLECS。")
    else:
        checks.append(
            _check(
                "plecs_processes",
                "WARN",
                f"进程列表只读探测不可用（{processes['error']}）；无法确认 PLECS 是否运行，未进行任何进程控制。",
                False,
            )
        )

    # 6) locks / pending / existing results
    locks = _inspect_campaign_locks(root_path)
    if locks["unresolved_pending"]:
        checks.append(
            _check(
                "unresolved_pending_markers",
                "FAIL",
                f"发现未解决的 pending.json: {locks['pending_markers'] + locks['studio_pending_markers']}；"
                "实时运行应先确认/清理未决 worker（本预检不删除任何文件）。",
                True,
            )
        )
        diagnostics.append("存在未决 pending.json：可能占用 PLECS 会话，真实运行将 BLOCKED。")
    else:
        checks.append(
            _check("unresolved_pending_markers", "PASS", "未发现 runs/*/*/*/pending.json 未决标记。", True)
        )
    analysis_result = root_path / ANALYSIS_REL / "result.json"
    analysis_obj, _analysis_err = _read_json_safe(analysis_result)
    existing = {
        "hot_start_analysis_exists": analysis_result.is_file(),
        "hot_start_analysis_state": analysis_obj.get("state") if isinstance(analysis_obj, Mapping) else None,
        "hot_start_cycles": analysis_obj.get("cycles") if isinstance(analysis_obj, Mapping) else None,
        "hot_start_frequency_hz": analysis_obj.get("hz") if isinstance(analysis_obj, Mapping) else None,
        "writer_marker_exists": locks["writer_marker_exists"],
        "pending_markers": locks["pending_markers"] + locks["studio_pending_markers"],
        "studio_runs_root": str(root_path / STUDIO_RUN_ROOT_REL),
    }
    checks.append(
        _check(
            "existing_results",
            "INFO",
            f"现有热启动分析: exists={existing['hot_start_analysis_exists']}, "
            f"state={existing['hot_start_analysis_state']}, cycles={existing['hot_start_cycles']}；"
            f"writer 标记存在={existing['writer_marker_exists']}（只读，未尝试加锁）。",
            False,
        )
    )

    # 7) memory
    mem_source = "environment._memory_info"
    try:
        mem = dict(memory_reader()) if memory_reader is not None else dict(_studio_environment._memory_info())
    except Exception as exc:
        mem = {"ok": False, "available_gb": None, "total_gb": None, "source": mem_source, "error": _short_error(exc)}
    avail_gb = _as_float(mem.get("available_gb"))
    if avail_gb is None:
        avail_gb = _as_float(mem.get("available_gib"))
    if mem.get("ok") and avail_gb is not None:
        if avail_gb >= MIN_FREE_MEMORY_GIB:
            checks.append(
                _check(
                    "memory_available",
                    "PASS",
                    f"可用内存 {avail_gb} GiB >= {MIN_FREE_MEMORY_GIB} GiB（source={mem.get('source')}）。",
                    True,
                )
            )
        else:
            checks.append(
                _check(
                    "memory_available",
                    "FAIL",
                    f"可用内存 {avail_gb} GiB < {MIN_FREE_MEMORY_GIB} GiB（source={mem.get('source')}）。",
                    True,
                )
            )
            diagnostics.append("可用内存低于 3 GiB：建议释放内存后再授权实时运行。")
    else:
        checks.append(
            _check(
                "memory_available",
                "WARN",
                f"内存状态未知（{mem.get('error') or 'reader unavailable'}）；不阻塞但无法核对资源门槛。",
                True,
            )
        )

    # 8) disk
    temp_root_path = _resolve_temp_root(temp_root)
    disk_source = "environment._disk_info"
    try:
        disk_reader_fn = disk_reader or _studio_environment._disk_info
        disk_root = dict(disk_reader_fn(root_path))
        disk_temp = dict(disk_reader_fn(temp_root_path))
    except Exception as exc:
        disk_root = {"ok": False, "free_gb": None, "error": _short_error(exc)}
        disk_temp = {"ok": False, "free_gb": None, "error": _short_error(exc)}
    free_root = _as_float(disk_root.get("free_gb"))
    free_temp = _as_float(disk_temp.get("free_gb"))
    if (
        disk_root.get("ok")
        and disk_temp.get("ok")
        and free_root is not None
        and free_temp is not None
        and min(free_root, free_temp) >= MIN_FREE_DISK_GIB
    ):
        checks.append(
            _check(
                "disk_free",
                "PASS",
                f"磁盘可用空间: project={free_root} GiB, temp={free_temp} GiB >= {MIN_FREE_DISK_GIB} GiB（source={disk_source}）。",
                True,
            )
        )
    else:
        checks.append(
            _check(
                "disk_free",
                "FAIL",
                f"磁盘空间不足或未知: project={disk_root}, temp={disk_temp}。",
                True,
            )
        )
        diagnostics.append("磁盘可用空间不足/未知：请检查 D:\\Temp\\19863\\opencode 与项目盘。")

    # 9) read-only RPC preference discovery (never modified)
    rpc_cfg: dict[str, Any] = {"state": "unknown", "enabled": False, "port": None, "config_modified": False}
    try:
        cfg = plecs_adapter.probe_plecs_rpc_config(version=installation.get("version"))
        if isinstance(cfg, Mapping):
            rpc_cfg = {
                "state": cfg.get("state", "unknown"),
                "enabled": bool(cfg.get("enabled", False)),
                "port": cfg.get("port"),
                "registry_key": cfg.get("registry_key"),
                "source": cfg.get("source"),
                "config_modified": False,
            }
    except Exception as exc:
        rpc_cfg["error"] = _short_error(exc)
    checks.append(
        _check(
            "rpc_config_readonly",
            "INFO",
            f"PLECS RPC 首选项只读状态: state={rpc_cfg.get('state')}, enabled={rpc_cfg.get('enabled')}, "
            f"port={rpc_cfg.get('port')}（未写注册表/首选项）。",
            False,
        )
    )

    # 10) studio output root (read-only writability probe)
    out_probe = _nearest_writable(root_path / STUDIO_RUN_ROOT_REL)
    if out_probe["writable_probe"]:
        checks.append(
            _check(
                "studio_run_root_writable",
                "PASS",
                f"Studio 运行输出根目录可写探测通过: {out_probe['path']}（os.access 只读探测，未创建目录）。",
                False,
            )
        )
    else:
        checks.append(
            _check(
                "studio_run_root_writable",
                "WARN",
                f"Studio 运行输出根目录不可写或无法探测: {out_probe['path']}（最近存在祖先 {out_probe['nearest_existing']}）。",
                False,
            )
        )

    failed_required = [c["name"] for c in checks if c["status"] == "FAIL" and c["required"]]
    ok = not failed_required
    status = "READY_FOR_AUTHORIZED_LIVE_RUN" if ok else "BLOCKED"
    if not ok and not diagnostics:
        diagnostics.append("预检未通过：" + ", ".join(failed_required))
    return _json_clean(
        {
            "schema_version": PREFLIGHT_SCHEMA,
            "capability": "M09_PLECS",
            "generated_at": _utc_now_iso(),
            "ok": ok,
            "status": status,
            "hardware": HARDWARE,
            "read_only": True,
            "rpc_called": False,
            "network_rpc_sent": False,
            "launch_attempted": False,
            "process_control_attempted": False,
            "files_written": False,
            "checks": checks,
            "diagnostics": diagnostics,
            "failed_required_checks": failed_required,
            "environment": {
                "installation": installation,
                "rpc_config": rpc_cfg,
                "port": port_info,
                "processes": processes,
                "memory": mem,
                "disk": {"project": disk_root, "temp_root": str(temp_root_path), "temp": disk_temp},
                "temp_root": str(temp_root_path),
                "studio_run_root": out_probe,
            },
            "model": model_info,
            "seed": seed_info,
            "existing": existing,
            "locks": locks,
            "safety": {
                "port_probe": "tcp_connect_then_close_no_bytes_sent",
                "rpc_sent": False,
                "processes_started_or_stopped": False,
                "files_written": False,
                "note": "preflight 只读；真实运行需主控/用户授权并显式 allow_live=True。",
            },
        }
    )


# ---------------------------------------------------------------------------
# Evidence catalog (read-only)
# ---------------------------------------------------------------------------


def _catalog_sources(root: Path) -> dict[str, Path]:
    return {
        "analysis_dir": root / ANALYSIS_REL,
        "run_dir": root / RUN_REL,
        "plecs_live_dir": root / PLECS_LIVE_REL,
        "campaign": root / CAMPAIGN_REL,
        "structure": root / "artifacts" / "plecs_llc16k_structure.json",
    }


def _catalog_hot_start(root: Path, sources: dict[str, Path], missing: list[str]) -> tuple[dict[str, Any], dict[str, Any]]:
    np = _np
    analysis_dir = sources["analysis_dir"]
    run_dir = sources["run_dir"]
    result_path = analysis_dir / "result.json"
    rpc_path = run_dir / "rpc.json"
    job_path = run_dir / "job.json"
    wave_path = run_dir / "wave.npz"
    harmonics_path = analysis_dir / "harmonics.json"

    result, res_err = _read_json_safe(result_path)
    if not isinstance(result, Mapping):
        missing.append(_rel_to_root(result_path, root))
        result = {}
    rpc, rpc_err = _read_json_safe(rpc_path)
    if not isinstance(rpc, Mapping):
        missing.append(_rel_to_root(rpc_path, root))
        rpc = {}
    job, _job_err = _read_json_safe(job_path)
    if not isinstance(job, Mapping):
        missing.append(_rel_to_root(job_path, root))
        job = {}

    result_ok = bool(result)
    rpc_ok = bool(rpc)
    seed_params = rpc.get("params") if isinstance(rpc.get("params"), Mapping) else {}
    spec = job.get("spec") if isinstance(job.get("spec"), Mapping) else {}
    plecs_cfg = spec.get("plecs") if isinstance(spec.get("plecs"), Mapping) else {}
    ratios = result.get("ratios") if isinstance(result.get("ratios"), list) else None

    raw_info: dict[str, Any] = {"available": False, "error": None}
    assessment: dict[str, Any] | None = None
    if np is not None and wave_path.is_file():
        try:
            with np.load(wave_path, allow_pickle=False) as wave:
                t = np.asarray(wave["t"], dtype=float).reshape(-1)
                values = np.asarray(wave["values"], dtype=float)
            raw_info.update(
                {
                    "available": True,
                    "raw_samples": int(t.size),
                    "signal_count": int(values.shape[1]) if values.ndim == 2 else None,
                    "values_shape": list(values.shape),
                    "t_first_s": float(t[0]) if t.size else None,
                    "t_last_s": float(t[-1]) if t.size else None,
                    "window_duration_us": float((t[-1] - t[0]) * 1e6) if t.size > 1 else None,
                    "dt_ns": float(np.median(np.diff(t)) * 1e9) if t.size > 1 else None,
                }
            )
            params: dict[str, Any] = {"V_DC": 48.0}
            if isinstance(ratios, list) and len(ratios) >= 2:
                params["na3"] = ratios[0]
                params["nb3"] = ratios[1]
            if seed_params.get("Pdel") is not None:
                params["Pdel"] = seed_params.get("Pdel")
            if seed_params.get("labHot") is not None:
                params["labHot"] = seed_params.get("labHot")
            assessment = validate_waveform_arrays(
                t,
                values,
                params=params,
                cycles=16,
                samples_per_cycle=256,
            )
            raw_info["rising_edges_raw"] = int(len(assessment.get("edge_times_s") or []))
            raw_info["available_complete_cycles"] = assessment.get("available_complete_cycles")
            raw_info["raw_frequency_hz"] = assessment.get("frequency_hz")
            raw_info["old_startup_window_rejected"] = assessment.get("old_startup_window_rejected")
        except Exception as exc:
            raw_info["error"] = _short_error(exc)
            missing.append(_rel_to_root(wave_path, root) + f" (unreadable: {raw_info['error']})")
    else:
        if not wave_path.is_file():
            missing.append(_rel_to_root(wave_path, root))

    harmonics_meta = _file_meta(harmonics_path, with_hash=True) if harmonics_path.is_file() else None
    if harmonics_meta is None:
        missing.append(_rel_to_root(harmonics_path, root))

    available_cycles = raw_info.get("available_complete_cycles")
    if available_cycles is None and result_ok:
        # result.json alone carries the 16-cycle analysis window (17 edges) only.
        available_cycles = int(result.get("cycles")) if _as_int(result.get("cycles")) is not None else None

    loss_sum = None
    if isinstance(result.get("losses_w"), Mapping):
        vals = [_as_float(v) for v in result["losses_w"].values()]
        if vals and all(v is not None for v in vals):
            loss_sum = float(sum(vals))  # type: ignore[arg-type]

    pin = _as_float(result.get("pin_w"))
    pout = _as_float(result.get("pout_w"))
    unalloc = _as_float(result.get("unallocated_w"))
    hz = _as_float(result.get("hz"))
    cycles_analysis = _as_int(result.get("cycles"))
    samples_analysis = _as_int(result.get("samples"))
    edges = result.get("edge_times_s") if isinstance(result.get("edge_times_s"), list) else []
    checks = result.get("checks") if isinstance(result.get("checks"), Mapping) else {}
    signals = result.get("signals") if isinstance(result.get("signals"), Mapping) else {}
    max_drift_pct = None
    if signals:
        drifts = [_as_float(s.get("drift")) for s in signals.values() if isinstance(s, Mapping)]
        drifts = [d for d in drifts if d is not None]
        if drifts:
            max_drift_pct = float(max(drifts) * 100.0)

    required_cycles = TASK_TOTAL_CYCLES
    shortfall = None
    if available_cycles is not None:
        shortfall = max(0, required_cycles - int(available_cycles))
    task_status = "UNVERIFIED"
    evaluable = False
    satisfied = False
    if available_cycles is not None and int(available_cycles) >= required_cycles:
        # Existing evidence is a 16-cycle hot window; even if raw cycles >= 40,
        # 20+20 is only PASS when an independent assessment confirms it.
        if assessment is not None and assessment.get("task_20plus20_status") in ("PASS", "FAIL"):
            task_status = assessment["task_20plus20_status"]
            evaluable = bool(assessment.get("task_20plus20", {}).get("evaluable"))
            satisfied = bool(assessment.get("task_20plus20", {}).get("satisfied"))
        else:
            task_status = "UNVERIFIED"

    hot_status = "MISSING"
    if result_ok and rpc_ok:
        hot_status = "AVAILABLE_WITH_TASK_20PLUS20_UNVERIFIED" if task_status == "UNVERIFIED" else "AVAILABLE"
    elif result_ok or rpc_ok or raw_info.get("available"):
        hot_status = "PARTIAL"

    hot_start = {
        "status": hot_status,
        "evidence_scope": "48 V R1.6K eqA48_5 hot-start (labHot=1, Pdel=0, Bus_Td=-1) near-steady numerical window; simulation post-processing only",
        "case": rpc.get("case") or result.get("seed") or "eqA48_5",
        "voltage_v": _as_float(seed_params.get("V_DC")),
        "lab_hot": seed_params.get("labHot"),
        "ctl": seed_params.get("Ctl"),
        "simulation_duration_ms": _as_float(rpc.get("duration_s")) * 1e3 if _as_float(rpc.get("duration_s")) is not None else None,
        "output_times_s": rpc.get("output_times_s"),
        "returned_window_start_s": raw_info.get("t_first_s") if raw_info.get("available") else (
            rpc["output_times_s"][0] if isinstance(rpc.get("output_times_s"), list) and rpc["output_times_s"] else None
        ),
        "returned_window_end_s": raw_info.get("t_last_s") if raw_info.get("available") else (
            rpc["output_times_s"][1] if isinstance(rpc.get("output_times_s"), list) and len(rpc["output_times_s"]) > 1 else None
        ),
        "returned_window_duration_us": raw_info.get("window_duration_us"),
        "raw_samples": raw_info.get("raw_samples") if raw_info.get("available") else _as_int(result.get("raw_samples")),
        "native_dt_ns": raw_info.get("dt_ns"),
        "raw_signal_count": raw_info.get("signal_count"),
        "configured_cycles": _as_int(plecs_cfg.get("cycles")),
        "configured_samples_per_cycle": _as_int(plecs_cfg.get("samples_per_cycle")),
        "cycles": cycles_analysis,
        "samples": samples_analysis,
        "frequency_hz": hz,
        "frequency_khz": hz / 1e3 if hz is not None else None,
        "window_start_s": edges[0] if edges else None,
        "window_end_s": edges[-1] if edges else None,
        "command_hz": _as_float(result.get("command_hz")),
        "switching_span_hz": result.get("switching_span_hz"),
        "pin_w": pin,
        "pout_w": pout,
        "efficiency_pct": (pout / pin * 100.0) if (pin and pout is not None and pin > 0) else None,
        "allocated_losses_w": loss_sum,
        "losses_w": result.get("losses_w") if isinstance(result.get("losses_w"), Mapping) else None,
        "delta_e_over_t_w": _as_float(result.get("delta_E_over_T_w")),
        "unallocated_w": unalloc,
        "unallocated_fraction_of_pin": (_as_float(checks.get("plecs_balance_fraction"))),
        "unallocated_is_measured": False,
        "unallocated_note": "未分配残差 1.2158 W 是仿真代数量（Pin 的约 1.17%），不是实测损耗，也不等于已分解的开关/缓冲/辅助/磁芯损耗。",
        "steady_fraction": _as_float(checks.get("steady_fraction")),
        "max_half_window_drift_pct": max_drift_pct,
        "kcl_fraction": _as_float(checks.get("kcl_fraction")),
        "analysis_state": result.get("state"),
        "analysis_verified_scope": "existing 16-cycle hot-start numerical analysis only",
        "available_complete_cycles": available_cycles,
        "raw_rising_edges": raw_info.get("rising_edges_raw"),
        "task_20plus20": {
            "required_cycles": required_cycles,
            "cycles_per_window": TASK_CYCLES_PER_WINDOW,
            "required_duration_us": HOT_REQUIRED_40_CYCLES_S * 1e6,
            "required_duration_formula": "40 / 123.915737 kHz = 322.79 us",
            "available_complete_cycles": available_cycles,
            "shortfall_cycles": shortfall,
            "status": task_status,
            "evaluable": evaluable,
            "satisfied": satisfied,
            "unsatisfiable_with_current_evidence": bool(available_cycles is not None and int(available_cycles) < required_cycles),
            "reason": (
                "raw 0.96-1.2 ms window has only 29 complete GH cycles (<40); task-book 20+20 cannot be evaluated "
                "and is NOT satisfied by the 16-cycle (8+8) half-window check"
                if available_cycles is not None and int(available_cycles) < required_cycles
                else (assessment.get("task_20plus20", {}).get("reason") if assessment else "no raw waveform / independent 20+20 assessment unavailable")
            ),
        },
        "task_20plus20_status": task_status,
        "half_window_check_16_cycles": assessment.get("half_window_check") if assessment else (
            "PASS" if (max_drift_pct is not None and max_drift_pct < 1.0) else None
        ),
        "rpc": {
            "calls": [c.get("method") for c in rpc.get("calls", []) if isinstance(c, Mapping)] if rpc_ok else [],
            "call_statuses": [c.get("status") for c in rpc.get("calls", []) if isinstance(c, Mapping)] if rpc_ok else [],
            "simulate_runtime_s": next(
                (_as_float(c.get("runtime_s")) for c in rpc.get("calls", []) if isinstance(c, Mapping) and c.get("method") == "plecs.simulate"),
                None,
            )
            if rpc_ok
            else None,
            "original_unchanged": rpc.get("original_unchanged") if rpc_ok else None,
            "output_times_points": (rpc.get("output_times_s") or [None, None, None])[2]
            if isinstance(rpc.get("output_times_s"), list) and len(rpc.get("output_times_s")) > 2
            else None,
        },
        "source_model_sha256": rpc.get("source_sha256") if rpc_ok else None,
        "seed_sha256": rpc.get("seed_sha256") if rpc_ok else None,
        "sources": {
            "result_json": _file_meta(result_path) if result_path.is_file() else None,
            "rpc_json": _file_meta(rpc_path, with_hash=False) if rpc_path.is_file() else None,
            "job_json": _file_meta(job_path, with_hash=False) if job_path.is_file() else None,
            "wave_npz": _file_meta(wave_path) if wave_path.is_file() else None,
            "harmonics_json": harmonics_meta,
        },
        "errors": {"result_json": res_err, "rpc_json": rpc_err},
    }
    assessment_brief = None
    if assessment is not None:
        assessment_brief = {
            "status": assessment.get("status"),
            "task_20plus20_status": assessment.get("task_20plus20_status"),
            "available_complete_cycles": assessment.get("available_complete_cycles"),
            "cycles_used": assessment.get("cycles_used"),
            "max_half_window_drift_pct": assessment.get("max_half_window_drift_pct"),
            "frequency_hz": assessment.get("frequency_hz"),
            "old_startup_window_rejected": assessment.get("old_startup_window_rejected"),
            "kcl_fraction": (assessment.get("kcl") or {}).get("fraction") if isinstance(assessment.get("kcl"), Mapping) else None,
            "half_window_check": assessment.get("half_window_check"),
        }
    return hot_start, {"raw": raw_info, "independent_assessment": assessment_brief, "edges_available": len(edges)}


def _catalog_old_startup(root: Path, sources: dict[str, Path], missing: list[str]) -> dict[str, Any]:
    live_dir = sources["plecs_live_dir"]
    summary_path = live_dir / "llc_sim_local_summary_v017.json"
    csv_path = live_dir / "llc16k_waveforms_local_v017.csv"
    summary, sum_err = _read_json_safe(summary_path)
    if not isinstance(summary, Mapping):
        missing.append(_rel_to_root(summary_path, root))
        summary = {}
    out: dict[str, Any] = {
        "status": "MISSING",
        "source": "V0.1.7 bounded partial window 0.2 ms (cold-start pre-drive region)",
        "summary_path": _rel_to_root(summary_path, root),
        "csv_path": _rel_to_root(csv_path, root),
        "summary": {
            "status": summary.get("status"),
            "verification_status": summary.get("verification_status"),
            "window_classification": summary.get("window_classification"),
            "partial_window": summary.get("partial_window"),
            "time_first_s": _as_float((summary.get("startup_transient") or {}).get("time_first_s"))
            if isinstance(summary.get("startup_transient"), Mapping)
            else None,
            "time_last_s": _as_float((summary.get("startup_transient") or {}).get("time_last_s"))
            if isinstance(summary.get("startup_transient"), Mapping)
            else None,
        },
        "waveform": {
            "available": False,
            "rows": None,
            "columns": None,
            "gh_edges": None,
            "rising_edges": None,
            "complete_cycles": None,
            "zero_power": None,
            "pin_w": None,
            "pout_w": None,
            "nonzero_columns": None,
            "constant_zero_columns": None,
        },
        "rejected": True,
        "rejection_reasons": [
            "no_switching_edges_gh_0",
            "zero_power_startup_window",
            "before_cold_start_gate_drive_enable (0.2 ms < Pdel 3.222857 ms; Bus_Td 8.523 ms)",
            "partial_window_summary_unverified",
        ],
        "reason": (
            "0-0.2 ms 位于冷启动预驱动/母线斜坡前区域：GH 上升沿 0、关键映射信号与 Pin/Pload 全 0；"
            "只看漂移会得到 0% 的假稳态，必须拒收。"
        ),
        "hardware": HARDWARE,
        "error": sum_err,
    }
    if csv_path.is_file():
        try:
            with open(csv_path, "r", encoding="utf-8-sig", newline="") as handle:
                rows = list(csv.reader(handle))
            header = [c.strip() for c in rows[0]] if rows else []
            data = rows[1:]
            n_cols = len(header)
            if not data or n_cols < 2:
                raise ValueError("empty or header-only CSV")
            t_col = [_as_float(r[0]) for r in data]
            if any(v is None for v in t_col):
                raise ValueError("non-numeric time column")
            cols: list[list[float]] = [[] for _ in range(n_cols - 1)]
            for row in data:
                if len(row) != n_cols:
                    raise ValueError("ragged CSV row")
                for j in range(1, n_cols):
                    val = _as_float(row[j])
                    if val is None:
                        raise ValueError("non-numeric value cell")
                    cols[j - 1].append(val)
            np = _np
            if np is not None and "signal_13" in header:
                gate = np.asarray(cols[header.index("signal_13") - 1], dtype=float)
                t_arr = np.asarray(t_col, dtype=float)
                det = _detect_edges(t_arr, gate)
                edges = det["edges_s"]
                def _col(name: str):
                    return np.asarray(cols[header.index(name) - 1], dtype=float) if name in header else None
                iin = _col("signal_9")
                vload = _col("signal_52")
                iload = _col("signal_53")
                pin = float(np.mean(48.0 * iin)) if iin is not None else None
                pout = float(np.mean(vload * iload)) if (vload is not None and iload is not None) else None
                nonzero = []
                const_zero = []
                for idx, col in enumerate(cols, start=1):
                    arr = np.asarray(col, dtype=float)
                    if np.any(np.abs(arr) > 1e-15):
                        nonzero.append(f"signal_{idx}")
                    else:
                        const_zero.append(f"signal_{idx}")
                out["waveform"] = {
                    "available": True,
                    "rows": len(data),
                    "columns": n_cols,
                    "header_first": header[0],
                    "header_last": header[-1],
                    "gh_edges": len(edges),
                    "rising_edges": len(edges),
                    "complete_cycles": max(0, len(edges) - 1),
                    "zero_power": bool((pin is not None and abs(pin) <= 1e-12) or (pout is not None and abs(pout) <= 1e-12)),
                    "pin_w": pin,
                    "pout_w": pout,
                    "nonzero_columns": nonzero,
                    "constant_zero_columns": len(const_zero),
                    "t_first_s": float(t_arr[0]),
                    "t_last_s": float(t_arr[-1]),
                }
                out["status"] = "REJECTED_UNVERIFIED"
                out["rejected"] = True
                if len(edges) == 0:
                    out["rejection_reasons"] = [
                        "no_switching_edges_gh_0",
                        "zero_or_inactive_key_signals",
                        "before_cold_start_gate_drive_enable (0.2 ms < Pdel 3.222857 ms; Bus_Td 8.523 ms)",
                        "old_0p2ms_startup_partial_window",
                    ]
                    if out["waveform"]["zero_power"]:
                        out["rejection_reasons"].insert(1, "zero_power_startup_window")
            else:
                out["waveform"]["available"] = True
                out["waveform"]["rows"] = len(data)
                out["waveform"]["columns"] = n_cols
                out["waveform"]["note"] = "numpy unavailable or signal_13 missing; CSV parsed only"
        except Exception as exc:
            out["error"] = _short_error(exc)
            out["waveform"]["error"] = out["error"]
    else:
        missing.append(_rel_to_root(csv_path, root))
    return out


def _catalog_cold_start(root: Path, sources: dict[str, Path], missing: list[str]) -> dict[str, Any]:
    live_dir = sources["plecs_live_dir"]
    attempts: list[dict[str, Any]] = []
    for name, label in (
        ("llc_sim_run_v015.json", "v015 full-window 75 s timeout"),
        ("llc_sim_run_partial_v015.json", "v015 partial 45 s (no TimeSpan sent -> 0.475 s header)"),
        ("llc_sim_run_long_v016.json", "v016 600 s timeout"),
    ):
        p = live_dir / name
        data, err = _read_json_safe(p)
        entry: dict[str, Any] = {"file": _rel_to_root(p, root), "label": label, "exists": p.is_file()}
        if isinstance(data, Mapping):
            entry.update(
                {
                    "status": data.get("status"),
                    "block_code": data.get("block_code"),
                    "simulation_result_received": data.get("simulation_result_received"),
                    "fault_code": ((data.get("simulation") or {}).get("fault_code") if isinstance(data.get("simulation"), Mapping) else None)
                    or data.get("fault_code"),
                    "plecs_timeout_s": ((data.get("execution") or {}).get("plecs_timeout_s") if isinstance(data.get("execution"), Mapping) else None),
                }
            )
        elif err:
            entry["error"] = err
        if not p.is_file():
            missing.append(_rel_to_root(p, root))
        attempts.append(entry)
    return {
        "status": "UNVERIFIED",
        "verified": False,
        "cold_start_verified": False,
        "labHot": 0,
        "reason": (
            "不存在成功的冷启动 (labHot=0) 或全 0-0.475 s PLECS 波形；现有全窗/长时尝试均以 fault -34000 超时结束，"
            "0.2 ms 返回窗仅覆盖预驱动段并被拒收。冷启动建立/长期热稳态保持 UNVERIFIED。"
        ),
        "gate_timing_s": {
            "Pdel": GATE_DRIVE_EARLIEST_S,
            "Bus_Td": 0.008522857142857143,
            "Bus_Tr": 0.09984,
            "model_header_time_span": 0.475,
        },
        "failed_attempts": attempts,
    }


def catalog_plecs_evidence(
    root: str | os.PathLike[str] | None = None,
    *,
    analysis_dir: str | os.PathLike[str] | None = None,
    run_dir: str | os.PathLike[str] | None = None,
    plecs_live_dir: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """Read-only summary of existing real PLECS evidence; missing files degrade gracefully."""
    root_path = Path(root).resolve() if root is not None else PROJECT_ROOT
    sources = _catalog_sources(root_path)
    if analysis_dir is not None:
        sources["analysis_dir"] = Path(analysis_dir)
    if run_dir is not None:
        sources["run_dir"] = Path(run_dir)
    if plecs_live_dir is not None:
        sources["plecs_live_dir"] = Path(plecs_live_dir)
    missing: list[str] = []

    hot_start, hot_extra = _catalog_hot_start(root_path, sources, missing)
    old_startup = _catalog_old_startup(root_path, sources, missing)
    cold_start = _catalog_cold_start(root_path, sources, missing)

    campaign, camp_err = _read_json_safe(sources["campaign"])
    temperature_c = None
    if isinstance(campaign, Mapping):
        material = campaign.get("material") if isinstance(campaign.get("material"), Mapping) else {}
        temperature_c = _as_float(material.get("temperature_c"))
    else:
        missing.append(_rel_to_root(sources["campaign"], root_path))

    if hot_start["status"] in ("AVAILABLE", "AVAILABLE_WITH_TASK_20PLUS20_UNVERIFIED") and old_startup["status"] != "MISSING":
        overall = "COMPLETE"
    elif missing and len(missing) >= 5 and hot_start["status"] == "MISSING":
        overall = "MISSING"
    else:
        overall = "PARTIAL"
    ok = True
    hot_start["temperature_c"] = temperature_c
    hot_start["raw_waveform"] = hot_extra["raw"]
    hot_start["independent_assessment"] = hot_extra["independent_assessment"]

    gaps = [
        {
            "id": "GAP-20PLUS20",
            "status": "UNVERIFIED",
            "severity": "HIGH",
            "summary": "任务书 20+20 判据需连续两个各 20 完整周期（共 40 周期 ≈ 322.79 us）；现有热启动原始返回窗仅 240 us，只有 29 个完整周期（30 个 GH 上升沿），缺 11 周期（约 88.8 us）。",
            "impact": "现有 16 周期 8+8 半窗检查（最大漂移 0.0499%）不能替代 20+20；判据不可评估、未满足。",
            "next": "主控/用户授权后使用 plan_steady_window_run 的 0.8-1.2 ms（20001 点@20 ns，约 49 完整周期）热启动方案重跑；不改原模型。",
        },
        {
            "id": "GAP-COLD-START",
            "status": "UNVERIFIED",
            "severity": "HIGH",
            "summary": "冷启动（labHot=0，Pdel≈3.223 ms 才使能驱动，Bus_Td≈8.523 ms 母线斜坡，模型头 TimeSpan=0.475 s）无成功波形；此前全窗/长时尝试均超时失败。",
            "impact": "不能声称自动运行到冷启动稳态、长期热稳态或全窗收敛。",
            "next": "需要模型级降本/分阶段预算与主控单独授权；不得盲目增大超时。",
        },
        {
            "id": "GAP-UNALLOCATED-LOSS",
            "status": "UNVERIFIED",
            "severity": "MEDIUM",
            "summary": "未分配残差 1.2158 W（Pin 的 1.17%）是仿真代数残差，不是实测损耗；开关/SR/缓冲/辅助/磁芯/交流绕组损耗未分解；L4 实测为 0。",
            "impact": "只能称部分损耗预算账面平衡；不能称逐器件损耗闭合或实测效率。",
            "next": "Maxwell↔PLECS 参数交换须遵守 duplicate_risk 规则（override 或 loss post-process 替换，不得双计）。",
        },
        {
            "id": "GAP-MAPPING-HARMONICS",
            "status": "UNVERIFIED",
            "severity": "MEDIUM",
            "summary": "53 列信号中仅 8 列为原始通道（7 个独立序列）；15 次以上谐波残差在 Vp 可达 RMS 的 18.21%；256 点/周期重采样峰值最多低估 8.07%。",
            "impact": "谐波交换仅限 1-15 次复相量（带限）；峰值与高频分量不可当高精度计量。",
            "next": "如需更高带宽，使用原始 20 ns 网格或更密输出，并保持信号映射未完全确认的边界声明。",
        },
    ]

    result = {
        "schema_version": CATALOG_SCHEMA,
        "generated_at": _utc_now_iso(),
        "ok": ok,
        "status": overall,
        "hardware": HARDWARE,
        "read_only": True,
        "rpc_called": False,
        "live_simulation_executed": False,
        "source_type": "existing real PLECS 4.7.5 hot-start simulation post-processing (not measured, not cold start, not hardware release)",
        "root": str(root_path),
        "missing": missing,
        "hot_start": hot_start,
        "old_startup_window": old_startup,
        "old_startup_window_rejected": bool(old_startup.get("rejected")) if old_startup.get("status") != "MISSING" else None,
        "cold_start": cold_start,
        "gaps": gaps,
        "task_20plus20": hot_start["task_20plus20"],
        "task_20plus20_status": hot_start["task_20plus20"]["status"],
        "temperature_c": temperature_c,
        "limitations": [
            "所有数值来自现有 PLECS 热启动 48 V eqA48_5 仿真后处理；硬件 NOT_RELEASED。",
            "热启动 16 周期窗口不是任务书 20+20（40 周期）判据，也不是冷启动或长期热稳态。",
            "未分配 1.2158 W 是代数残差，不是实测损耗。",
            "旧 V0.1.7 0.2 ms 返回窗被拒收，仅作为历史启动局部记录保留。",
        ],
        "campaign_error": camp_err,
    }
    return _json_clean(result)


# ---------------------------------------------------------------------------
# Independent waveform assessment
# ---------------------------------------------------------------------------


def _resolve_params(params: Mapping[str, Any] | None, signals: Mapping[str, Any]) -> dict[str, Any]:
    p = dict(params) if isinstance(params, Mapping) else {}
    out: dict[str, Any] = {}
    v_dc = _first_float(p, ("V_DC", "v_dc", "vdc", "v_dc_v"))
    assumed_vdc = False
    if v_dc is None and "Iin_A" in signals:
        v_dc = 48.0
        assumed_vdc = True
    out["v_dc"] = v_dc
    out["assumed_vdc"] = assumed_vdc
    out["na3"] = _first_float(p, ("na3", "turns_ratio_a", "ratio_a"))
    out["nb3"] = _first_float(p, ("nb3", "turns_ratio_b", "ratio_b"))
    out["Pdel"] = _first_float(p, ("Pdel", "pdel"))
    out["labHot"] = _as_int(p.get("labHot"))
    out["R_wp"] = _first_float(p, ("R_wp",))
    out["R_ws"] = _first_float(p, ("R_ws",))
    return out


def _detect_edges(t, gate, *, min_separation_s: float = 0.0) -> dict[str, Any]:
    """Independent hysteretic rising-edge detector (binary gate or zero-crossing)."""
    np = _require_numpy()
    t_arr = np.asarray(t, dtype=float).reshape(-1)
    g = np.asarray(gate, dtype=float).reshape(-1)
    if t_arr.size != g.size or t_arr.size < 2:
        raise ValueError("gate length must match time length (>=2)")
    mn = float(np.min(g))
    mx = float(np.max(g))
    base: dict[str, Any] = {
        "edges_s": [],
        "edge_indices": [],
        "mode": "no_transitions",
        "thresholds": None,
        "gate_min": mn,
        "gate_max": mx,
        "sample_count": int(g.size),
        "min_separation_s": float(min_separation_s),
    }
    if mx - mn <= 1e-15:
        return base
    if mn >= -0.05 and mx <= 1.05 and (mx - mn) > 0.5:
        low, high, level = 0.4, 0.6, 0.5
        mode = "binary_hysteresis_0.4_0.6"
    else:
        center = 0.5 * (mx + mn)
        h = max(0.02 * (mx - mn), 1e-12)
        low, high, level = center - h, center + h, center
        mode = "zero_crossing_hysteresis_2pct_span"
    base["mode"] = mode
    base["thresholds"] = {"low": low, "high": high, "level": level}
    edges: list[float] = []
    indices: list[int] = []
    armed = bool(float(g[0]) <= low)
    for i in range(1, int(g.size)):
        cur = float(g[i])
        prev = float(g[i - 1])
        if not armed:
            if cur <= low:
                armed = True
            continue
        if cur >= high:
            if cur != prev:
                frac = (level - prev) / (cur - prev)
                frac = 0.0 if frac < 0.0 else (1.0 if frac > 1.0 else frac)
                te = float(t_arr[i - 1] + frac * (t_arr[i] - t_arr[i - 1]))
            else:
                te = float(t_arr[i])
            if not edges or min_separation_s <= 0.0 or (te - edges[-1]) >= min_separation_s:
                edges.append(te)
                indices.append(i)
            armed = False
    base["edges_s"] = edges
    base["edge_indices"] = indices
    return base


def _find_auto_gate(t, work: Mapping[str, Any], gate_name=None, gate_index=None) -> tuple[Any, str | None, str]:
    np = _require_numpy()
    if gate_name is not None:
        if gate_name not in work:
            raise ValueError(f"gate_name {gate_name!r} not found in signals {sorted(work)}")
        return work[gate_name], str(gate_name), "explicit_gate_name"
    if gate_index is not None:
        keys = list(work)
        idx = _as_int(gate_index)
        if idx is None or not (0 <= idx < len(keys)):
            raise ValueError(f"gate_index out of range: {gate_index!r}")
        return work[keys[idx]], keys[idx], "explicit_gate_index"
    for candidate in ("GH", "gate", "gate_drive", "G_H", "sw"):
        if candidate in work:
            return work[candidate], candidate, "named_gate"
    for name, arr in work.items():
        vals = np.asarray(arr, dtype=float)
        mn = float(vals.min())
        mx = float(vals.max())
        if mn >= -0.05 and mx <= 1.05 and (mx - mn) > 0.5:
            near = (np.abs(vals) < 0.1) | (np.abs(vals - 1.0) < 0.1)
            if float(np.mean(near)) >= 0.9 and bool(np.any(np.diff((vals >= 0.5).astype(int)) > 0)):
                return vals, str(name), "auto_binary_gate"
    best_ac = 0.0
    best_name = None
    best_arr = None
    for name, arr in work.items():
        vals = np.asarray(arr, dtype=float)
        ac = float(np.sqrt(np.mean((vals - float(np.mean(vals))) ** 2)))
        if ac > best_ac:
            best_ac = ac
            best_name = str(name)
            best_arr = vals
    if best_arr is not None and best_ac > 1e-12:
        return best_arr, best_name, "auto_zero_crossing_on_largest_ac_signal"
    return None, None, "no_periodic_signal"


def _prepare_wave_arrays(
    t,
    values,
    *,
    signal_names: Sequence[str] | None = None,
    signals: Mapping[str, Any] | None = None,
) -> tuple[Any, dict[str, Any]]:
    np = _require_numpy()
    t_arr = np.asarray(t, dtype=float)
    if t_arr.ndim != 1:
        raise ValueError("time must be a 1-D sequence")
    n = int(t_arr.size)
    if n < 2:
        raise ValueError("time array must contain at least 2 samples")
    if not bool(np.all(np.isfinite(t_arr))):
        raise ValueError("time contains non-finite values")
    if bool(np.any(np.diff(t_arr) <= 0)):
        raise ValueError("time must be strictly increasing")
    work: dict[str, Any] = {}
    columns: Any = None
    if isinstance(values, Mapping):
        for name, col in values.items():
            arr = np.asarray(col, dtype=float)
            if arr.ndim != 1 or int(arr.size) != n:
                raise ValueError(f"signal {name!r} must be a 1-D sequence of length {n}")
            if not bool(np.all(np.isfinite(arr))):
                raise ValueError(f"signal {name!r} contains non-finite values")
            work[str(name)] = arr
    else:
        arr = np.asarray(values, dtype=float)
        if arr.ndim == 1:
            if int(arr.size) != n:
                raise ValueError(f"values length {arr.size} does not match time length {n}")
            columns = arr.reshape(n, 1)
        elif arr.ndim == 2:
            if arr.shape[0] == n:
                columns = arr
            elif arr.shape[1] == n:
                columns = arr.T
            else:
                raise ValueError(f"values shape {arr.shape} cannot align with time length {n}")
        else:
            raise ValueError("values must be 1-D or 2-D")
        if int(columns.shape[1]) < 1 or int(columns.shape[1]) > 128:
            raise ValueError(f"unsupported signal column count: {columns.shape[1]}")
        if not bool(np.all(np.isfinite(columns))):
            raise ValueError("values contain non-finite values")
        ncols = int(columns.shape[1])
        if signal_names is not None:
            names = [str(x) for x in signal_names]
            if len(names) != ncols:
                raise ValueError(f"signal_names length {len(names)} does not match column count {ncols}")
            if len(set(names)) != len(names):
                raise ValueError("signal_names contains duplicates")
            for i, name in enumerate(names):
                work[name] = columns[:, i]
        elif ncols == 53:
            for name, idx in DEFAULT_53_MAP.items():
                work[name] = columns[:, idx]
        else:
            for i in range(ncols):
                work[f"signal_{i + 1}"] = columns[:, i]
    if not work:
        raise ValueError("no signals supplied")
    if signals is not None:
        if not isinstance(signals, Mapping) or not signals:
            raise ValueError("signals must be a non-empty mapping")
        resolved: dict[str, Any] = {}
        base_list = list(work.values())
        for name, ref in signals.items():
            if isinstance(ref, str):
                if ref not in work:
                    raise ValueError(f"signal ref {ref!r} not found")
                resolved[str(name)] = work[ref]
            elif isinstance(ref, (int, np.integer)) and not isinstance(ref, bool):
                idx = int(ref)
                if columns is not None and signal_names is None:
                    if not (0 <= idx < int(columns.shape[1])):
                        raise ValueError(f"signal index out of range: {idx}")
                    resolved[str(name)] = columns[:, idx]
                elif 0 <= idx < len(base_list):
                    resolved[str(name)] = base_list[idx]
                else:
                    raise ValueError(f"signal index out of range: {idx}")
            else:
                arr = np.asarray(ref, dtype=float)
                if arr.ndim != 1 or int(arr.size) != n:
                    raise ValueError(f"explicit signal {name!r} must have length {n}")
                if not bool(np.all(np.isfinite(arr))):
                    raise ValueError(f"explicit signal {name!r} contains non-finite values")
                resolved[str(name)] = arr
        if not resolved:
            raise ValueError("resolved signals mapping is empty")
        work = resolved
    return t_arr, work


def _derive_signals(base: Mapping[str, Any], params: Mapping[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Add LLC algebraic derived signals where base signals and ratios permit."""
    out: dict[str, Any] = {name: arr for name, arr in base.items()}
    notes: list[str] = []
    if "Ir_A" in base and "Im_A" in base and "Ip_A" not in out:
        out["Ip_A"] = base["Ir_A"] - base["Im_A"]
    if "Vp_V" in base and params.get("na3") is not None and "Va_V" not in out:
        out["Va_V"] = base["Vp_V"] / float(params["na3"])
    if "Vp_V" in base and params.get("nb3") is not None and "Vb_V" not in out:
        out["Vb_V"] = -base["Vp_V"] / float(params["nb3"])
    if "Iin_A" in base and params.get("v_dc") is not None and "Pin_W" not in out:
        out["Pin_W"] = float(params["v_dc"]) * base["Iin_A"]
    if "Vload_V" in base and "Iload_A" in base and "Pload_W" not in out:
        out["Pload_W"] = base["Vload_V"] * base["Iload_A"]
    if "Ip_A" in out and "Vp_V" in base and "T1_in_W" not in out:
        out["T1_in_W"] = out["Ip_A"] * base["Vp_V"]
    if all(k in out for k in ("Ia_A", "Ib_A", "Va_V", "Vb_V")) and "T1_out_W" not in out:
        out["T1_out_W"] = out["Ia_A"] * out["Va_V"] + out["Ib_A"] * out["Vb_V"]
    if params.get("assumed_vdc"):
        notes.append("V_DC not supplied in params; assumed 48.0 V for the LLC R1.6K Iin_A -> Pin_W mapping (pass params to override).")
    return out, notes


def _resample_cycle_window(
    t,
    signals: Mapping[str, Any],
    edge_start: float,
    edge_end: float,
    n_cycles: int,
    samples_per_cycle: int,
) -> tuple[Any, dict[str, Any]]:
    np = _require_numpy()
    size = int(n_cycles) * int(samples_per_cycle)
    grid = np.linspace(edge_start, edge_end, size + 1)
    resampled: dict[str, Any] = {}
    for name, arr in signals.items():
        raw = np.interp(grid, t, arr)
        resampled[name] = raw[:-1]
    info = {
        "t_start_s": float(edge_start),
        "t_end_s": float(edge_end),
        "duration_s": float(edge_end - edge_start),
        "cycles": int(n_cycles),
        "samples_per_cycle": int(samples_per_cycle),
        "samples": size,
        "dt_s": float((edge_end - edge_start) / float(size)),
        "endpoint_excluded": True,
    }
    return grid, {"info": info, "signals": resampled, "grid": grid}


def _fft_harmonics(sig, f0: float, max_harmonic: int, t_start: float, cycles_in_window: int) -> dict[str, Any]:
    np = _require_numpy()
    y = np.asarray(sig, dtype=float)
    n = int(y.size)
    cycles_n = int(cycles_in_window)
    if n < 8 or cycles_n < 1:
        return {"available": False, "reason": "too_few_samples"}
    dc = float(np.mean(y))
    rms = float(np.sqrt(np.mean(y * y)))
    fft = np.fft.rfft(y)
    k_nyq = n // 2
    # FFT bin of harmonic order k is k * cycles_in_window for an integer-cycle window.
    k_max = min(int(max_harmonic), max(0, (k_nyq - 1) // cycles_n))
    coeff = fft / float(n)
    # Parseval: |c0|^2 + 2*sum_{1..k_nyq-1}|ck|^2 + (nyq term) = mean(y^2)
    if n % 2 == 0:
        parseval_sum = float(abs(coeff[0]) ** 2 + 2.0 * np.sum(np.abs(coeff[1:-1]) ** 2) + abs(coeff[-1]) ** 2)
        total_rms_check = float(np.sqrt(max(0.0, parseval_sum)))
        fft_rms_full = float(
            np.sqrt(
                max(
                    0.0,
                    abs(coeff[0]) ** 2
                    + 2.0 * float(np.sum(np.abs(coeff[1:-1]) ** 2))
                    + abs(coeff[-1]) ** 2,
                )
            )
        )
    else:
        total_rms_check = float(np.sqrt(max(0.0, float(abs(coeff[0]) ** 2 + 2.0 * np.sum(np.abs(coeff[1:]) ** 2)))))
        fft_rms_full = total_rms_check
    del total_rms_check
    orders: list[dict[str, Any]] = []
    fundamental_amp = 0.0
    for k in range(1, k_max + 1):
        c_peak = 2.0 * complex(coeff[k * cycles_n])
        amp_peak = abs(c_peak)
        amp_rms = amp_peak / math.sqrt(2.0)
        phase = math.atan2(c_peak.imag, c_peak.real) if amp_peak > 0 else 0.0
        if k == 1:
            fundamental_amp = amp_rms
        c_rms = c_peak / math.sqrt(2.0)
        orders.append(
            {
                "order": k,
                "frequency_hz": float(k * f0),
                "rms_a": float(amp_rms),
                "amplitude_peak": float(amp_peak),
                "complex_rms": {"re": float(c_rms.real), "im": float(c_rms.imag)},
                "phase_rad": float(phase),
                "relative_to_fundamental": (float(amp_rms / fundamental_amp) if (k >= 1 and fundamental_amp > 0) else None),
            }
        )
    # fill relative_to_fundamental now that fundamental known
    for item in orders:
        if item["order"] >= 2 and fundamental_amp > 0:
            item["relative_to_fundamental"] = float(item["rms_a"] / fundamental_amp)
    harmonic_orders = [o for o in orders if o["order"] >= 2]
    thd = None
    thd_note = None
    if fundamental_amp > 1e-15:
        hsum = math.sqrt(sum(o["rms_a"] ** 2 for o in harmonic_orders))
        thd = float(hsum / fundamental_amp)
        thd_note = f"THD over orders 2..{k_max} band-limited; >{k_max} residual not included"
    else:
        thd_note = "fundamental amplitude ~0; THD undefined"
    fundamental = orders[0] if orders else None
    return {
        "available": bool(fundamental is not None),
        "fundamental": fundamental,
        "orders": harmonic_orders,
        "orders_evaluated_max": k_max,
        "thd_2_to_k": thd,
        "thd_note": thd_note,
        "dc": dc,
        "rms": rms,
        "fft_rms_full": fft_rms_full,
        "parseval_rel_error": abs(fft_rms_full - rms) / max(rms, 1e-15),
        "phase_reference_s": float(t_start),
        "phase_convention": (
            "x(t) ~ dc + sqrt(2) Re[ sum_k X_rms[k] * exp(j*2*pi*k*f0*(t - t_start)) ]; "
            "complex_rms is the RMS phasor X_rms[k]; cos(2*pi*k*f0*tau + phase_rad) peak convention"
        ),
    }


def _empty_assessment(
    *,
    cycles_requested: int,
    samples_per_cycle: int,
    source_kind: str,
    window_info: Mapping[str, Any],
    rejection_reasons: list[str],
    available: int,
    frequency_hz: float | None,
    switching_span_hz: list[float] | None,
    edge_times_s: list[float],
    signals: Mapping[str, Any],
    power: Mapping[str, Any],
    kcl: Mapping[str, Any],
    warnings: list[str],
    gate_info: Mapping[str, Any],
    target_per_window: int,
) -> dict[str, Any]:
    required = 2 * int(target_per_window)
    task = {
        "criterion": (
            "two consecutive non-overlapping 20-cycle windows; relative change of means "
            "(DC/power relative; AC offset normalized by RMS) and winding-current RMS < 1%"
        ),
        "cycles_per_window": int(target_per_window),
        "required_cycles": required,
        "available_complete_cycles": int(available),
        "deficit_cycles": max(0, required - int(available)),
        "evaluable": False,
        "satisfied": False,
        "unsatisfiable": True,
        "status": "UNVERIFIED",
        "limit_pct": 1.0,
        "max_mean_change_pct": None,
        "max_winding_rms_change_pct": None,
        "max_change_pct": None,
        "failed_signals": [],
        "windows": None,
        "per_signal": None,
        "reason": (
            "window rejected before cycle evaluation: " + ", ".join(rejection_reasons)
            if rejection_reasons
            else f"only {available} complete cycles available; {required} required (2 x {target_per_window})"
        ),
    }
    return {
        "schema_version": ASSESS_SCHEMA,
        "generated_at": _utc_now_iso(),
        "hardware": HARDWARE,
        "source_kind": source_kind,
        "status": "REJECTED" if rejection_reasons else "UNVERIFIED",
        "usable_for_steady_analysis": not bool(rejection_reasons),
        "old_startup_window_rejected": bool(rejection_reasons),
        "rejection_reasons": list(rejection_reasons),
        "available_complete_cycles": int(available),
        "cycles_requested": int(cycles_requested),
        "cycles_used": 0,
        "samples_per_cycle": int(samples_per_cycle),
        "max_half_window_drift_pct": None,
        "max_rms_drift_pct": None,
        "max_mean_drift_pct": None,
        "half_window_check": None,
        "frequency_hz": frequency_hz,
        "frequency_khz": frequency_hz / 1e3 if frequency_hz is not None else None,
        "switching_span_hz": switching_span_hz,
        "edge_times_s": edge_times_s,
        "gate_detection": dict(gate_info),
        "window": dict(window_info),
        "signals": dict(signals),
        "power": dict(power),
        "kcl": dict(kcl),
        "harmonics": {"available": False, "reason": "window rejected or no complete cycles"},
        "task_20plus20": task,
        "task_20plus20_status": "UNVERIFIED",
        "warnings": warnings,
    }


def validate_waveform_arrays(
    t,
    values,
    *,
    signal_names: Sequence[str] | None = None,
    signals: Mapping[str, Any] | None = None,
    params: Mapping[str, Any] | None = None,
    cycles: int = 16,
    samples_per_cycle: int = 256,
    max_harmonic: int = 15,
    drift_limit_pct: float = 1.0,
    gate_name: str | None = None,
    gate_index: int | str | None = None,
    harmonic_signals: Sequence[str] | None = None,
    target_cycles_per_window: int = TASK_CYCLES_PER_WINDOW,
    min_edge_separation_s: float = 0.0,
    cold_start: bool = False,
) -> dict[str, Any]:
    """Independent assessment of time/multi-column PLECS waveform arrays (offline)."""
    np = _require_numpy()
    cycles_int = _as_int(cycles)
    if cycles_int is None or not (1 <= cycles_int <= 10000):
        raise ValueError(f"cycles must be an integer in 1..10000 (got {cycles!r})")
    spc_int = _as_int(samples_per_cycle)
    if spc_int is None or not (8 <= spc_int <= 4096):
        raise ValueError(f"samples_per_cycle must be an integer in 8..4096 (got {samples_per_cycle!r})")
    max_h = _as_int(max_harmonic)
    if max_h is None or not (1 <= max_h <= 100):
        raise ValueError(f"max_harmonic must be an integer in 1..100 (got {max_harmonic!r})")
    limit = _as_float(drift_limit_pct)
    if limit is None or limit <= 0:
        raise ValueError(f"drift_limit_pct must be finite and > 0 (got {drift_limit_pct!r})")
    per_window = _as_int(target_cycles_per_window)
    if per_window is None or not (1 <= per_window <= 1000):
        raise ValueError(f"target_cycles_per_window must be an integer in 1..1000 (got {target_cycles_per_window!r})")
    min_sep = _as_float(min_edge_separation_s)
    if min_sep is None or min_sep < 0:
        raise ValueError(f"min_edge_separation_s must be finite and >= 0 (got {min_edge_separation_s!r})")

    t_arr, base = _prepare_wave_arrays(t, values, signal_names=signal_names, signals=signals)
    params_resolved = _resolve_params(params, base)
    warnings: list[str] = []
    n = int(t_arr.size)
    duration = float(t_arr[-1] - t_arr[0])
    dt_vals = np.diff(t_arr)
    dt_mean = float(np.mean(dt_vals))
    uniform = bool(np.max(np.abs(dt_vals - dt_mean)) <= 1e-3 * dt_mean)
    window_info = {
        "t_start_s": float(t_arr[0]),
        "t_end_s": float(t_arr[-1]),
        "duration_s": duration,
        "dt_mean_s": dt_mean,
        "uniform_native": uniform,
        "samples_native": n,
        "signal_count_base": len(base),
    }

    # raw (native) power/activity pre-check for startup rejection
    pin_raw = None
    pout_raw = None
    if params_resolved["v_dc"] is not None and "Iin_A" in base:
        pin_sig = float(params_resolved["v_dc"]) * base["Iin_A"]
        pin_raw = float(np.sum(0.5 * (pin_sig[:-1] + pin_sig[1:]) * dt_vals) / duration)
    if "Vload_V" in base and "Iload_A" in base:
        p_sig = base["Vload_V"] * base["Iload_A"]
        pout_raw = float(np.sum(0.5 * (p_sig[:-1] + p_sig[1:]) * dt_vals) / duration)

    gate_arr, gate_source, gate_mode = _find_auto_gate(t_arr, base, gate_name=gate_name, gate_index=gate_index)
    edge_info: dict[str, Any]
    edges: list[float]
    if gate_arr is None:
        edge_info = {
            "mode": "no_periodic_signal",
            "thresholds": None,
            "sample_count": n,
            "source": None,
            "selection": gate_mode,
        }
        edges = []
    else:
        edge_info = _detect_edges(t_arr, gate_arr, min_separation_s=min_sep)
        edges = list(edge_info["edges_s"])
        edge_info["source"] = gate_source
        edge_info["selection"] = gate_mode
    available = max(0, len(edges) - 1)

    rejection_reasons: list[str] = []
    if available == 0:
        rejection_reasons.append("no_complete_switching_cycles")
    if pin_raw is not None and pin_raw <= 1e-9:
        rejection_reasons.append("zero_or_negative_pin")
    if pout_raw is not None and pout_raw <= 1e-9:
        rejection_reasons.append("zero_or_negative_pout")
    if pin_raw is not None and pout_raw is not None and pin_raw > 0 and pout_raw > 0:
        active_names = [nm for nm in ("Ir_A", "Im_A", "Ia_A", "Ib_A") if nm in base]
        if active_names and all(float(np.sqrt(np.mean(base[nm] ** 2))) < 1e-12 for nm in active_names):
            rejection_reasons.append("inactive_branches_zero")
    raw_ptp = max((float(np.max(arr) - np.min(arr)) for arr in base.values()), default=0.0)
    if raw_ptp <= 1e-12:
        rejection_reasons.append("no_switching_activity")
    pdel = params_resolved.get("Pdel")
    gate_enable = None
    if pdel is not None and pdel > 0:
        gate_enable = float(pdel)
    elif cold_start or params_resolved.get("labHot") == 0:
        gate_enable = GATE_DRIVE_EARLIEST_S
    if gate_enable is not None and float(t_arr[-1]) < gate_enable:
        rejection_reasons.append("window_before_gate_drive_enable")
    if (
        available == 0
        and float(t_arr[0]) >= -1e-12
        and float(t_arr[-1]) <= OLD_STARTUP_WINDOW_END_S + 1e-12
    ):
        rejection_reasons.append("old_0p2ms_startup_partial_window")

    switching_span = None
    frequency_hz = None
    if available >= 1:
        periods = np.diff(np.asarray(edges, dtype=float))
        switching_span = [float(1.0 / float(np.max(periods))), float(1.0 / float(np.min(periods)))]
        frequency_hz = float(available / (edges[-1] - edges[0]))

    if rejection_reasons:
        if pin_raw is not None or pout_raw is not None:
            warnings.append("rejected startup/inactive window: power/edge gating failed; no steady/harmonic claim allowed")
        signals_raw = {}
        for name, arr in base.items():
            signals_raw[name] = {
                "mean": float(np.mean(arr)),
                "rms": float(np.sqrt(np.mean(arr * arr))),
                "min": float(np.min(arr)),
                "max": float(np.max(arr)),
                "measure_note": "raw native samples; window rejected",
            }
        power = {
            "pin_w": pin_raw,
            "pout_w": pout_raw,
            "delta_w": (pin_raw - pout_raw) if (pin_raw is not None and pout_raw is not None) else None,
            "efficiency_pct": (pout_raw / pin_raw * 100.0) if (pin_raw and pout_raw is not None and pin_raw > 0) else None,
            "t1_in_w": None,
            "t1_out_w": None,
            "t1_balance_fraction": None,
            "loss_budget_note": "no loss budget computed for a rejected window",
        }
        kcl = {"available": False, "reason": "window rejected", "fraction": None}
        out = _empty_assessment(
            cycles_requested=cycles_int,
            samples_per_cycle=spc_int,
            source_kind="arrays",
            window_info=window_info,
            rejection_reasons=rejection_reasons,
            available=available,
            frequency_hz=frequency_hz,
            switching_span_hz=switching_span,
            edge_times_s=[float(x) for x in edges],
            signals=signals_raw,
            power=power,
            kcl=kcl,
            warnings=warnings + (["assumed_vdc=48"] if params_resolved.get("assumed_vdc") else []),
            gate_info=edge_info,
            target_per_window=per_window,
        )
        out["power"]["raw_power_audit"] = {"pin_w": pin_raw, "pout_w": pout_raw}
        return _json_clean(out)

    # Derive algebraic signals AFTER resampling (same order as llc_window.py: resample raw
    # columns first, then form Ip/Va/Vb/Pin/Pload/T1 products on the resampled grid).
    # A binary switching-gate column is used only for edge detection, never as a steady statistic
    # (llc_window.py likewise excludes GH/GL/SR columns from its 15-signal statistics).
    gate_source_name = edge_info.get("source") if edge_info.get("mode") == "binary_hysteresis_0.4_0.6" else None
    stat_base = {name: arr for name, arr in base.items() if name != gate_source_name}
    if not stat_base:
        stat_base = dict(base)
    _probe_derived, derive_notes = _derive_signals(stat_base, params_resolved)
    warnings.extend(derive_notes)
    cycles_used = min(cycles_int, available)
    selected_edges = edges[-(cycles_used + 1):]
    t0, t1 = float(selected_edges[0]), float(selected_edges[-1])
    _grid, res_base = _resample_cycle_window(t_arr, stat_base, t0, t1, cycles_used, spc_int)
    rinfo = res_base["info"]
    rsig, _ = _derive_signals(res_base["signals"], params_resolved)
    size = rinfo["samples"]
    f0 = float(cycles_used / (t1 - t0))
    half_cycles_first = cycles_used // 2
    half_cycles_second = cycles_used - half_cycles_first
    split_idx = half_cycles_first * spc_int

    signals_out: dict[str, Any] = {}
    max_drift = 0.0
    max_rms_drift = 0.0
    max_mean_drift_norm = 0.0
    max_mean_drift_raw = 0.0
    signal_names_out: list[str] = []
    for name, sig in rsig.items():
        sig = np.asarray(sig, dtype=float)
        mean_full = float(np.mean(sig))
        rms_full = float(np.sqrt(np.mean(sig * sig)))
        min_v = float(np.min(sig))
        max_v = float(np.max(sig))
        if half_cycles_first >= 1 and half_cycles_second >= 1:
            first = sig[:split_idx]
            second = sig[split_idx:]
            m1 = float(np.mean(first)) if name.endswith("_W") else float(np.sqrt(np.mean(first * first)))
            m2 = float(np.mean(second)) if name.endswith("_W") else float(np.sqrt(np.mean(second * second)))
            rms1 = float(np.sqrt(np.mean(first * first)))
            rms2 = float(np.sqrt(np.mean(second * second)))
            mean1 = float(np.mean(first))
            mean2 = float(np.mean(second))
        else:
            m1 = m2 = mean_full if name.endswith("_W") else rms_full
            rms1 = rms2 = rms_full
            mean1 = mean2 = mean_full
            warnings.append(f"signal {name}: fewer than 2 cycles; half-window split degenerates to full window")
        full_measure = mean_full if name.endswith("_W") else rms_full
        drift = abs(m2 - m1) / max(abs(full_measure), 1e-12)
        rms_drift = abs(rms2 - rms1) / max(abs((rms1 + rms2) / 2.0), 1e-12)
        mean_drift_raw = abs(mean2 - mean1) / max(abs(full_measure), 1e-12)
        mean_drift_norm = abs(mean2 - mean1) / max(rms_full, 1e-12)
        max_drift = max(max_drift, drift)
        max_rms_drift = max(max_rms_drift, rms_drift)
        max_mean_drift_norm = max(max_mean_drift_norm, mean_drift_norm)
        max_mean_drift_raw = max(max_mean_drift_raw, mean_drift_raw)
        signal_names_out.append(name)
        signals_out[name] = {
            "mean": mean_full,
            "rms": rms_full,
            "min": min_v,
            "max": max_v,
            "peak_to_peak": max_v - min_v,
            "measure": "mean" if name.endswith("_W") else "rms",
            "value": full_measure,
            "first_half": m1,
            "second_half": m2,
            "drift": drift,
            "drift_pct": drift * 100.0,
            "rms_first_half": rms1,
            "rms_second_half": rms2,
            "rms_drift_pct": rms_drift * 100.0,
            "mean_first_half": mean1,
            "mean_second_half": mean2,
            "mean_drift_pct_raw": mean_drift_raw * 100.0,
            "mean_drift_pct_normalized_by_rms": mean_drift_norm * 100.0,
        }
    max_drift_pct = max_drift * 100.0
    half_check = "PASS" if max_drift_pct <= limit else "FAIL"
    if half_check == "FAIL":
        warnings.append(f"half-window drift {max_drift_pct:.6g}% exceeds limit {limit}%")

    # power block
    def _mean(name: str) -> float | None:
        return float(np.mean(rsig[name])) if name in rsig else None

    pin = _mean("Pin_W")
    pout = _mean("Pload_W")
    t1_in = _mean("T1_in_W")
    t1_out = _mean("T1_out_W")
    t1_balance = (
        abs(t1_in - t1_out) / max(abs(t1_in), 1e-12)
        if (t1_in is not None and t1_out is not None)
        else None
    )
    power = {
        "pin_w": pin,
        "pout_w": pout,
        "delta_w": (pin - pout) if (pin is not None and pout is not None) else None,
        "efficiency_pct": (pout / pin * 100.0) if (pin is not None and pout is not None and pin > 0) else None,
        "t1_in_w": t1_in,
        "t1_out_w": t1_out,
        "t1_balance_fraction": t1_balance,
        "v_dc_v": params_resolved["v_dc"],
        "v_dc_assumed": bool(params_resolved.get("assumed_vdc")),
        "loss_budget_note": (
            "Pin/Pout/T1 are waveform power means only; switch/SR/snubber/core/AC-winding losses and "
            "unallocated residual require model R/energy terms (see catalog/analysis result.json) and are NOT a full loss closure."
        ),
    }

    # KCL block (LLC: Ip - Ia/na3 + Ib/nb3 = 0)
    kcl: dict[str, Any] = {
        "available": False,
        "definition": "rms(Ip_A - Ia_A/na3 + Ib_A/nb3) / max(rms(Ip_A), 1e-12)",
        "fraction": None,
        "residual_rms_a": None,
        "reason": None,
    }
    na3, nb3 = params_resolved.get("na3"), params_resolved.get("nb3")
    if all(k in rsig for k in ("Ip_A", "Ia_A", "Ib_A")) and na3 and nb3:
        ip = rsig["Ip_A"]
        residual = ip - rsig["Ia_A"] / float(na3) + rsig["Ib_A"] / float(nb3)
        res_rms = float(np.sqrt(np.mean(residual * residual)))
        ip_rms = float(np.sqrt(np.mean(ip * ip)))
        if ip_rms > 1e-15:
            kcl.update(
                {
                    "available": True,
                    "fraction": float(res_rms / ip_rms),
                    "residual_rms_a": res_rms,
                    "reason": None,
                    "note": "for LLC16K this is an ideal-transformer/KCL identity, not an independent measurement",
                }
            )
        else:
            kcl["reason"] = "rms(Ip_A) ~ 0"
    else:
        missing_parts = [k for k in ("Ip_A", "Ia_A", "Ib_A") if k not in rsig]
        if na3 is None:
            missing_parts.append("na3")
        if nb3 is None:
            missing_parts.append("nb3")
        kcl["reason"] = "missing: " + ", ".join(missing_parts)

    # harmonics block
    if harmonic_signals is not None:
        harm_names = [str(nm) for nm in harmonic_signals if str(nm) in rsig]
    elif any(nm in rsig for nm in HARMONIC_DEFAULT_LLC):
        harm_names = [nm for nm in HARMONIC_DEFAULT_LLC if nm in rsig]
    else:
        harm_names = list(rsig.keys())
    harm_out: dict[str, Any] = {}
    for nm in harm_names:
        harm_out[nm] = _fft_harmonics(rsig[nm], f0, max_h, t0, cycles_used)
    harmonics = {
        "available": bool(harm_out),
        "fundamental_hz": f0,
        "max_harmonic": max_h,
        "signals": harm_out,
        "note": "resampled uniform grid FFT over integer cycles; complex phasors relative to window start",
    }

    # task 20+20 two consecutive 20-cycle windows
    required = 2 * per_window
    task: dict[str, Any]
    if available < required:
        task = {
            "criterion": (
                "two consecutive non-overlapping 20-cycle windows; relative change of means "
                "(DC/power relative; AC offset normalized by RMS) and winding-current RMS < 1%"
            ),
            "cycles_per_window": per_window,
            "required_cycles": required,
            "available_complete_cycles": available,
            "deficit_cycles": required - available,
            "evaluable": False,
            "satisfied": False,
            "unsatisfiable": True,
            "status": "UNVERIFIED",
            "limit_pct": limit,
            "max_mean_change_pct": None,
            "max_winding_rms_change_pct": None,
            "max_change_pct": None,
            "failed_signals": [],
            "windows": None,
            "per_signal": None,
            "reason": (
                f"only {available} complete cycles available; task-book 20+20 requires {required} "
                f"(2 x {per_window}) -> not evaluable and not satisfiable with this window"
            ),
        }
    else:
        edges40 = edges[-(required + 1):]
        e_a0, e_a1 = float(edges40[0]), float(edges40[per_window])
        e_b0, e_b1 = float(edges40[per_window]), float(edges40[-1])
        base_a = _resample_cycle_window(t_arr, stat_base, e_a0, e_a1, per_window, spc_int)[1]["signals"]
        base_b = _resample_cycle_window(t_arr, stat_base, e_b0, e_b1, per_window, spc_int)[1]["signals"]
        res_a, _ = _derive_signals(base_a, params_resolved)
        res_b, _ = _derive_signals(base_b, params_resolved)
        winding_set = [nm for nm in WINDING_CURRENT_NAMES if nm in res_a]
        if not winding_set:
            winding_set = list(res_a.keys())
        per_signal: dict[str, Any] = {}
        max_mean_change = 0.0
        max_winding_rms_change = 0.0
        max_rms_all = 0.0
        failed: list[str] = []
        for name in res_a:
            a = np.asarray(res_a[name], dtype=float)
            b = np.asarray(res_b[name], dtype=float)
            ma, mb = float(np.mean(a)), float(np.mean(b))
            ra, rb = float(np.sqrt(np.mean(a * a))), float(np.sqrt(np.mean(b * b)))
            mean_avg = 0.5 * (ma + mb)
            rms_avg = 0.5 * (ra + rb)
            rms_change = abs(rb - ra) / max(abs(rms_avg), 1e-12) * 100.0
            mean_change_raw = abs(mb - ma) / max(abs(mean_avg), 1e-12) * 100.0
            if abs(mean_avg) >= 0.1 * max(rms_avg, 1e-12):
                mean_change = mean_change_raw
                mean_measure = "relative_to_mean"
            else:
                mean_change = abs(mb - ma) / max(rms_avg, 1e-12) * 100.0
                mean_measure = "ac_offset_normalized_by_rms"
            in_winding = name in winding_set
            is_failed = mean_change >= limit or (in_winding and rms_change >= limit)
            if is_failed:
                failed.append(name)
            max_mean_change = max(max_mean_change, mean_change)
            max_rms_all = max(max_rms_all, rms_change)
            if in_winding:
                max_winding_rms_change = max(max_winding_rms_change, rms_change)
            per_signal[name] = {
                "mean_a": ma,
                "mean_b": mb,
                "rms_a": ra,
                "rms_b": rb,
                "mean_change_pct": mean_change,
                "mean_change_measure": mean_measure,
                "mean_change_pct_raw": mean_change_raw,
                "rms_change_pct": rms_change,
                "is_winding_current": in_winding,
                "failed": is_failed,
            }
        overall_change = max(max_mean_change, max_winding_rms_change)
        satisfied = overall_change < limit
        task = {
            "criterion": (
                "two consecutive non-overlapping 20-cycle windows; relative change of means "
                "(DC/power relative; AC offset normalized by RMS) and winding-current RMS < 1%"
            ),
            "cycles_per_window": per_window,
            "required_cycles": required,
            "available_complete_cycles": available,
            "deficit_cycles": 0,
            "evaluable": True,
            "satisfied": bool(satisfied),
            "unsatisfiable": False,
            "status": "PASS" if satisfied else "FAIL",
            "limit_pct": limit,
            "max_mean_change_pct": max_mean_change,
            "max_winding_rms_change_pct": max_winding_rms_change,
            "max_rms_change_all_signals_pct": max_rms_all,
            "max_change_pct": overall_change,
            "winding_current_signals": winding_set,
            "failed_signals": failed,
            "windows": {
                "a": {"cycles": per_window, "t_start_s": e_a0, "t_end_s": e_a1},
                "b": {"cycles": per_window, "t_start_s": e_b0, "t_end_s": e_b1},
                "consecutive_non_overlapping": True,
            },
            "per_signal": per_signal,
            "reason": None if satisfied else "max relative change >= limit",
        }

    # overall status
    if available < required:
        status = "UNVERIFIED"
    elif task["status"] == "PASS" and half_check == "PASS":
        status = "PASS"
    else:
        status = "FAIL"

    out = {
        "schema_version": ASSESS_SCHEMA,
        "generated_at": _utc_now_iso(),
        "hardware": HARDWARE,
        "source_kind": "arrays",
        "status": status,
        "usable_for_steady_analysis": True,
        "old_startup_window_rejected": False,
        "rejection_reasons": [],
        "available_complete_cycles": int(available),
        "cycles_requested": int(cycles_int),
        "cycles_used": int(cycles_used),
        "samples_per_cycle": int(spc_int),
        "max_half_window_drift_pct": max_drift_pct,
        "max_rms_drift_pct": max_rms_drift * 100.0,
        "max_mean_drift_pct": max_mean_drift_norm * 100.0,
        "max_mean_drift_pct_raw": max_mean_drift_raw * 100.0,
        "half_window_check": half_check,
        "half_window_definition": (
            "cycle-aligned halves of the cycles_used window; per-signal measure = mean for *_W, RMS otherwise; "
            "drift = |second - first| / max(|full|, 1e-12); max_mean_drift_pct is normalized by RMS for AC robustness"
        ),
        "drift_limit_pct": limit,
        "frequency_hz": f0,
        "frequency_khz": f0 / 1e3,
        "switching_span_hz": switching_span,
        "edge_times_s": [float(x) for x in edges],
        "selected_edge_times_s": [float(x) for x in selected_edges],
        "gate_detection": edge_info,
        "window": window_info,
        "resampled_window": rinfo,
        "signals": signals_out,
        "power": power,
        "kcl": kcl,
        "harmonics": harmonics,
        "task_20plus20": task,
        "task_20plus20_status": task["status"],
        "warnings": warnings,
        "limitations": [
            "离线数值后处理：不验证求解器收敛、容差、步长充分性或模型准确性。",
            "THD/谐波带限于 max_harmonic（默认 15 次）重采样网格；15 次以上残差未计入。",
            "未分配损耗/逐器件损耗闭合不在此函数范围内；1.2158 W 残差不是实测损耗。",
            "硬件 NOT_RELEASED。",
        ],
    }
    return _json_clean(out)


def _assess_analysis_summary(
    summary: Mapping[str, Any],
    *,
    cycles: int,
    samples_per_cycle: int,
    drift_limit_pct: float,
    extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Assess an existing analysis result.json summary (no raw arrays required)."""
    edges = [float(x) for x in summary.get("edge_times_s") or [] if _as_float(x) is not None]
    cycles_summary = _as_int(summary.get("cycles"))
    available = max(0, len(edges) - 1) if edges else (cycles_summary or 0)
    signals_in = summary.get("signals") if isinstance(summary.get("signals"), Mapping) else {}
    signals_out: dict[str, Any] = {}
    drifts: list[float] = []
    for name, stat in signals_in.items():
        if not isinstance(stat, Mapping):
            continue
        drift = _as_float(stat.get("drift"))
        if drift is not None:
            drifts.append(drift)
        signals_out[name] = {
            "value": _as_float(stat.get("value")),
            "first_half": _as_float(stat.get("first_half")),
            "second_half": _as_float(stat.get("second_half")),
            "drift": drift,
            "drift_pct": drift * 100.0 if drift is not None else None,
            "measure": "mean" if name.endswith("_W") else "rms",
            "source": "analysis_summary",
        }
    max_drift_pct = max(drifts) * 100.0 if drifts else None
    half_check = None
    if max_drift_pct is not None:
        half_check = "PASS" if max_drift_pct <= drift_limit_pct else "FAIL"
    pin = _as_float(summary.get("pin_w"))
    pout = _as_float(summary.get("pout_w"))
    checks = summary.get("checks") if isinstance(summary.get("checks"), Mapping) else {}
    rejection: list[str] = []
    if available < 1:
        rejection.append("no_complete_switching_cycles")
    if pin is not None and pin <= 1e-9:
        rejection.append("zero_or_negative_pin")
    if pout is not None and pout <= 1e-9:
        rejection.append("zero_or_negative_pout")
    if pin is None and pout is None and not signals_out:
        rejection.append("no_signal_statistics")
    hz = _as_float(summary.get("hz"))
    ratios = summary.get("ratios") if isinstance(summary.get("ratios"), list) else None
    kcl = {
        "available": _as_float(checks.get("kcl_fraction")) is not None,
        "fraction": _as_float(checks.get("kcl_fraction")),
        "definition": "summary checks.kcl_fraction (llc_window.py)",
        "source": "analysis_summary",
        "reason": None,
    }
    power = {
        "pin_w": pin,
        "pout_w": pout,
        "delta_w": (pin - pout) if (pin is not None and pout is not None) else None,
        "efficiency_pct": (pout / pin * 100.0) if (pin is not None and pout is not None and pin > 0) else None,
        "t1_in_w": (_as_float((signals_in.get("T1_in_W") or {}).get("value")) if isinstance(signals_in.get("T1_in_W"), Mapping) else None),
        "t1_out_w": (_as_float((signals_in.get("T1_out_W") or {}).get("value")) if isinstance(signals_in.get("T1_out_W"), Mapping) else None),
        "t1_balance_fraction": None,
        "unallocated_w": _as_float(summary.get("unallocated_w")),
        "unallocated_is_measured": False,
        "loss_budget_note": "values from existing analysis summary; unallocated residual is a simulation algebraic residual, not measured loss",
    }
    window_info = {
        "t_start_s": edges[0] if edges else None,
        "t_end_s": edges[-1] if edges else None,
        "duration_s": (edges[-1] - edges[0]) if len(edges) >= 2 else _as_float(summary.get("duration_s")),
        "cycles": cycles_summary,
        "samples": _as_int(summary.get("samples")),
        "source": "analysis_summary",
    }
    gate_info = {"mode": "summary_edges_only", "source": "edge_times_s", "selection": "existing_analysis"}
    out = _empty_assessment(
        cycles_requested=cycles,
        samples_per_cycle=samples_per_cycle,
        source_kind="analysis_summary",
        window_info=window_info,
        rejection_reasons=rejection,
        available=available,
        frequency_hz=hz,
        switching_span_hz=summary.get("switching_span_hz") if isinstance(summary.get("switching_span_hz"), list) else None,
        edge_times_s=edges,
        signals=signals_out,
        power=power,
        kcl=kcl,
        warnings=[
            "analysis_summary: values are read from existing result.json fields; arrays were not re-integrated in this call "
            "(pass raw wave.npz/arrays for independent recomputation)."
        ],
        gate_info=gate_info,
        target_per_window=TASK_CYCLES_PER_WINDOW,
    )
    out["usable_for_steady_analysis"] = not rejection
    if not rejection:
        out["status"] = "UNVERIFIED"
        out["half_window_check"] = half_check
        out["max_half_window_drift_pct"] = max_drift_pct
        out["max_rms_drift_pct"] = max_drift_pct
        out["max_mean_drift_pct"] = None
        out["cycles_used"] = min(_as_int(cycles) or cycles, available) if available else 0
        out["drift_limit_pct"] = drift_limit_pct
        out["frequency_hz"] = hz
        out["frequency_khz"] = hz / 1e3 if hz is not None else None
        out["edge_times_s"] = edges
        out["gate_detection"] = gate_info
        out["resampled_window"] = None
        out["half_window_definition"] = "existing analysis summary drift values (value/first_half/second_half per llc_window.py)"
        out["source_summary"] = {
            "state": summary.get("state"),
            "failed": summary.get("failed"),
            "checks": _json_clean(checks),
            "ratios": ratios,
            "scope": summary.get("scope"),
            "seed": summary.get("seed"),
            "source": summary.get("source"),
        }
    out["half_window_check"] = half_check
    out["max_half_window_drift_pct"] = max_drift_pct
    out["max_rms_drift_pct"] = max_drift_pct
    if extra:
        out.update(_json_clean(dict(extra)))
    return _json_clean(out)


def _looks_like_summary(data: Mapping[str, Any]) -> bool:
    return (
        isinstance(data.get("signals"), Mapping)
        and ("edge_times_s" in data or "cycles" in data)
        and not any(k in data for k in ("Time", "Values", "t", "time", "values"))
    )


def _read_csv_waveform(path: Path) -> tuple[Any, dict[str, Any], list[str]]:
    text = path.read_text(encoding="utf-8-sig")
    rows = list(csv.reader(io.StringIO(text)))
    rows = [r for r in rows if any(cell.strip() for cell in r)]
    if len(rows) < 3:
        raise ValueError("CSV waveform needs a header and at least 2 data rows")
    header = [c.strip() for c in rows[0]]
    if len(header) < 2:
        raise ValueError("CSV waveform needs time + at least one signal column")
    ncols = len(header)
    t_vals: list[float] = []
    cols: list[list[float]] = [[] for _ in range(ncols - 1)]
    for line_no, row in enumerate(rows[1:], start=2):
        if len(row) != ncols:
            raise ValueError(f"CSV row {line_no} has {len(row)} columns, expected {ncols}")
        try:
            nums = [float(cell.strip()) for cell in row]
        except ValueError as exc:
            raise ValueError(f"CSV row {line_no} has a non-numeric cell") from exc
        if not all(math.isfinite(v) for v in nums):
            raise ValueError(f"CSV row {line_no} has a non-finite value")
        t_vals.append(nums[0])
        for j in range(ncols - 1):
            cols[j].append(nums[j + 1])
    signals = {header[j + 1] or f"signal_{j + 1}": cols[j] for j in range(ncols - 1)}
    return t_vals, signals, header


def _linked_wave_from_summary(summary: Mapping[str, Any], base_path: Path | None, root: Path) -> tuple[Path | None, dict[str, Any]]:
    candidates: list[Path] = []
    source_rel = summary.get("source")
    if isinstance(source_rel, str) and source_rel.strip():
        if base_path is not None:
            # .../analysis/<attempt>/result.json -> experiment root is parents[2]
            try:
                candidates.append(base_path.parents[2] / source_rel / "wave.npz")
            except IndexError:
                pass
            candidates.append(base_path.parent / source_rel / "wave.npz")
        candidates.append(root / source_rel / "wave.npz")
        candidates.append(root / "artifacts" / "experiments" / EXPERIMENT_ID / source_rel / "wave.npz")
    for cand in candidates:
        try:
            if cand.is_file():
                params: dict[str, Any] = {"V_DC": 48.0}
                ratios = summary.get("ratios") if isinstance(summary.get("ratios"), list) else None
                if ratios and len(ratios) >= 2:
                    params["na3"] = ratios[0]
                    params["nb3"] = ratios[1]
                rpc_path = cand.parent / "rpc.json"
                rpc, _ = _read_json_safe(rpc_path)
                if isinstance(rpc, Mapping) and isinstance(rpc.get("params"), Mapping):
                    if rpc["params"].get("Pdel") is not None:
                        params["Pdel"] = rpc["params"]["Pdel"]
                    if rpc["params"].get("labHot") is not None:
                        params["labHot"] = rpc["params"]["labHot"]
                return cand, params
        except OSError:
            continue
    return None, {}


def _load_window_path(
    path: str | os.PathLike[str],
    *,
    root: Path,
    cycles: int,
    samples_per_cycle: int,
    validate_kwargs: dict[str, Any],
) -> dict[str, Any]:
    np = _require_numpy()
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"window path does not exist: {p}")
    if p.is_dir():
        for name in ("wave.npz", "result.json", "waveform.json", "cycles.csv"):
            cand = p / name
            if cand.is_file():
                return _load_window_path(cand, root=root, cycles=cycles, samples_per_cycle=samples_per_cycle, validate_kwargs=validate_kwargs)
        raise ValueError(f"directory contains no recognised window files: {p}")
    suffix = p.suffix.lower()
    if suffix == ".npz":
        with np.load(p, allow_pickle=False) as data:
            keys = set(data.files)
            t_key = next((k for k in ("t", "time") if k in keys), None)
            v_key = next((k for k in ("values", "signals", "waveform") if k in keys), None)
            if t_key is None or v_key is None:
                raise ValueError(f"npz window must contain t/time and values; found keys={sorted(keys)}")
            t = np.asarray(data[t_key], dtype=float)
            values = np.asarray(data[v_key], dtype=float)
        out = validate_waveform_arrays(
            t,
            values,
            cycles=cycles,
            samples_per_cycle=samples_per_cycle,
            **validate_kwargs,
        )
        out["source_path"] = str(p)
        return out
    if suffix == ".json":
        data = json.loads(p.read_text(encoding="utf-8-sig"))
        if isinstance(data, Mapping):
            if "Time" in data and "Values" in data:
                out = validate_waveform_arrays(
                    data["Time"], data["Values"], cycles=cycles, samples_per_cycle=samples_per_cycle, **validate_kwargs
                )
                out["source_path"] = str(p)
                return out
            if any(k in data for k in ("t", "time")) and any(k in data for k in ("values", "signals", "waveform")):
                t = data.get("t", data.get("time"))
                wf = data.get("values", data.get("signals", data.get("waveform")))
                out = validate_waveform_arrays(
                    t, wf, cycles=cycles, samples_per_cycle=samples_per_cycle, **validate_kwargs
                )
                out["source_path"] = str(p)
                return out
            if _looks_like_summary(data):
                limits = {
                    "drift_limit_pct": validate_kwargs.get("drift_limit_pct", 1.0),
                }
                linked, linked_params = _linked_wave_from_summary(data, p, root)
                if linked is not None:
                    vk = dict(validate_kwargs)
                    merged_params = dict(linked_params)
                    if isinstance(validate_kwargs.get("params"), Mapping):
                        merged_params.update(validate_kwargs["params"])
                    vk["params"] = merged_params
                    out = _load_window_path(
                        linked,
                        root=root,
                        cycles=cycles,
                        samples_per_cycle=samples_per_cycle,
                        validate_kwargs=vk,
                    )
                    out["source_kind"] = "analysis_summary_with_linked_waveform"
                    out["linked_summary"] = {"path": str(p), "wave": str(linked)}
                    out["source_path"] = str(p)
                    return out
                out = _assess_analysis_summary(
                    data,
                    cycles=cycles,
                    samples_per_cycle=samples_per_cycle,
                    drift_limit_pct=limits["drift_limit_pct"],
                    extra={"source_path": str(p), "linked_wave": None},
                )
                return out
        raise ValueError(f"unsupported JSON window format in {p}")
    if suffix == ".csv":
        t_vals, signal_map, header = _read_csv_waveform(p)
        if header[0] != "time_s":
            raise ValueError(f"CSV first column must be time_s (got {header[0]!r})")
        vk = dict(validate_kwargs)
        out = validate_waveform_arrays(
            t_vals,
            signal_map,
            cycles=cycles,
            samples_per_cycle=samples_per_cycle,
            **vk,
        )
        out["source_path"] = str(p)
        return out
    raise ValueError(f"unsupported window file type: {p.suffix!r}")


def assess_steady_window(
    window: Mapping[str, Any] | str | os.PathLike[str],
    cycles: int = 16,
    samples_per_cycle: int = 256,
    *,
    root: str | os.PathLike[str] | None = None,
    **kwargs: Any,
) -> dict[str, Any]:
    """Assess a waveform dict, raw PLECS result dict, analysis summary or file path."""
    root_path = Path(root).resolve() if root is not None else PROJECT_ROOT
    if isinstance(window, (str, os.PathLike)):
        return _load_window_path(
            window,
            root=root_path,
            cycles=cycles,
            samples_per_cycle=samples_per_cycle,
            validate_kwargs=dict(kwargs),
        )
    if not isinstance(window, Mapping):
        raise ValueError(f"window must be a mapping or path (got {type(window).__name__})")
    if "Time" in window and "Values" in window:
        return validate_waveform_arrays(window["Time"], window["Values"], cycles=cycles, samples_per_cycle=samples_per_cycle, **kwargs)
    if any(k in window for k in ("t", "time")) and any(k in window for k in ("values", "signals", "waveform")):
        t = window.get("t", window.get("time"))
        wf = window.get("values", window.get("signals", window.get("waveform")))
        vk = dict(kwargs)
        if "signal_names" not in vk and isinstance(window.get("signal_names"), (list, tuple)):
            vk["signal_names"] = window["signal_names"]
        return validate_waveform_arrays(t, wf, cycles=cycles, samples_per_cycle=samples_per_cycle, **vk)
    if _looks_like_summary(window):
        return _assess_analysis_summary(
            window,
            cycles=cycles,
            samples_per_cycle=samples_per_cycle,
            drift_limit_pct=_as_float(kwargs.get("drift_limit_pct")) or 1.0,
            extra={"source_kind": "analysis_summary", "linked_wave": None},
        )
    raise ValueError("unrecognised window mapping: expected raw arrays ('t'/'time' + 'values'/'signals'), raw PLECS 'Time'/'Values', or analysis summary")


# ---------------------------------------------------------------------------
# Maxwell <-> PLECS co-simulation exchange
# ---------------------------------------------------------------------------


def _unit_convert(value: Any, unit: Any, kind: str) -> tuple[float | None, str | None]:
    """Convert numeric value + unit string into base SI unit (H, ohm, Hz, -)."""
    number = _as_float(value)
    if number is None:
        return None, f"non-numeric value {value!r}"
    unit_key = str(unit).strip().lower() if unit is not None else ""
    table = _UNIT_SCALES[kind]
    if unit_key == "":
        return number, None
    if unit_key not in table:
        return None, f"unsupported {kind} unit {unit!r}"
    return number * table[unit_key], None


def _quantity(
    container: Mapping[str, Any] | None,
    keys: Sequence[str],
    kind: str,
    *,
    source_label: str,
    default_unit: str,
) -> dict[str, Any]:
    base_unit = {"H": "H", "ohm": "ohm", "Hz": "Hz", "-": "-"}[kind]
    missing = {"value": None, "unit": base_unit, "status": "MISSING", "source": source_label, "source_key": None}
    if not isinstance(container, Mapping):
        return missing
    for key in keys:
        if key not in container:
            continue
        raw = container[key]
        if isinstance(raw, Mapping):
            if "value" in raw:
                unit = raw.get("unit", raw.get("units", default_unit))
                value, err = _unit_convert(raw.get("value"), unit, kind)
                if err:
                    return {"value": None, "unit": base_unit, "status": "INVALID", "error": err, "source": source_label, "source_key": key, "raw_unit": unit}
                return {"value": value, "unit": base_unit, "status": "AVAILABLE", "source": source_label, "source_key": key, "raw_unit": unit}
            # convenience keys such as {"value_h": ...} / {"value_ohm": ...}
            for sub_key in (f"value_{base_unit.lower()}", "value_si", "si", "value"):
                if sub_key in raw:
                    value, err = _unit_convert(raw.get(sub_key), base_unit, kind)
                    if not err:
                        return {"value": value, "unit": base_unit, "status": "AVAILABLE", "source": source_label, "source_key": f"{key}.{sub_key}"}
        else:
            value = _as_float(raw)
            if value is not None:
                return {"value": value, "unit": base_unit, "status": "AVAILABLE", "source": source_label, "source_key": key}
    return missing


def _canonical_winding_name(name: str) -> str | None:
    key = re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")
    if key in ("primary", "pri", "p", "winding_1", "w1", "pri_winding", "primary_winding"):
        return "primary"
    if key in ("secondary_a", "sec_a", "secondarya", "sa", "winding_a", "secondary_1", "sec1", "secondary1", "sb_a", "sec_a_winding"):
        return "secondary_a"
    if key in ("secondary_b", "sec_b", "secondaryb", "sb", "winding_b", "secondary_2", "sec2", "secondary2", "sb_b"):
        return "secondary_b"
    if key in ("secondary", "sec", "s", "secondary_winding"):
        return "secondary"
    match = re.match(r"^(primary|pri|secondary|sec)(?:_|$)([ab12])$", key)
    if match:
        root = match.group(1)
        idx = match.group(2)
        if root in ("primary", "pri"):
            return "primary"
        return "secondary_a" if idx in ("a", "1") else "secondary_b"
    return None


_MAXWELL_FIELD_ALIASES = {
    "R_dc": ("R_dc_ohm", "R_dc", "r_dc_ohm", "r_dc", "rdc_ohm", "rdc", "Rdc_ohm", "R_dc_mohm"),
    "R_ac": ("R_ac_ohm", "R_ac", "r_ac_ohm", "r_ac", "rac_ohm", "rac", "Rac_ohm", "R_ac_mohm"),
    "F_R": ("F_R", "f_r", "fr", "F_R_ratio", "rac_over_rdc", "R_ac_over_R_dc"),
    "frequency_hz": ("frequency_hz", "frequency", "freq_hz", "f_hz"),
}


def _extract_winding_fields(entry: Mapping[str, Any], source_label: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for field, aliases in _MAXWELL_FIELD_ALIASES.items():
        if field == "F_R":
            q = _quantity(entry, aliases, "-", source_label=source_label, default_unit="-")
        elif field == "frequency_hz":
            q = _quantity(entry, aliases, "Hz", source_label=source_label, default_unit="Hz")
        else:
            q = _quantity(entry, aliases, "ohm", source_label=source_label, default_unit="ohm")
        # Heuristic: keys ending _mohm are milli-ohm even if numeric.
        raw_key = q.get("source_key")
        if q["status"] == "AVAILABLE" and isinstance(raw_key, str) and raw_key.lower().endswith("_mohm"):
            q["value"] = q["value"] * 1e-3
            q["raw_unit"] = "mohm (inferred from key suffix)"
        out[field] = q
    return out


def _extract_maxwell_backfill(maxwell_result: Any, root: Path) -> dict[str, Any]:
    source_info: dict[str, Any] = {"input_type": type(maxwell_result).__name__, "path": None, "source": None}
    data: Mapping[str, Any] | None = None
    if maxwell_result is None:
        return _json_clean(
            {
                "status": "UNVERIFIED",
                "available": False,
                "reason": (
                    "maxwell_result not provided; no transformer-level Maxwell extraction (Lm, leakage, winding R_dc/R_ac/F_R, ports) "
                    "is available. Existing Maxwell evidence is a via/foil coupon and is NOT an LLC transformer winding extraction."
                ),
                "parameters": {
                    "Lm": {"value": None, "unit": "H", "status": "MISSING", "source": "maxwell_result"},
                    "leakage_inductance": {"value": None, "unit": "H", "status": "MISSING", "source": "maxwell_result"},
                    "windings": {},
                    "ports": {"value": None, "status": "MISSING", "source": "maxwell_result"},
                },
                "source": source_info,
                "units": "SI (H, ohm, Hz, dimensionless F_R)",
            }
        )
    if isinstance(maxwell_result, (str, os.PathLike)):
        p = Path(maxwell_result)
        source_info["path"] = str(p)
        content, err = _read_json_safe(p)
        if not isinstance(content, Mapping):
            return _json_clean(
                {
                    "status": "UNVERIFIED",
                    "available": False,
                    "reason": f"maxwell_result path unreadable or not a JSON object: {err or 'not_a_mapping'}",
                    "parameters": {},
                    "source": source_info,
                    "units": "SI",
                }
            )
        data = content
    elif isinstance(maxwell_result, Mapping):
        data = maxwell_result
        if data.get("source"):
            source_info["source"] = data.get("source")
    else:
        return _json_clean(
            {
                "status": "UNVERIFIED",
                "available": False,
                "reason": f"maxwell_result must be a mapping or JSON path (got {type(maxwell_result).__name__})",
                "parameters": {},
                "source": source_info,
                "units": "SI",
            }
        )
    src_label = str(source_info.get("source") or source_info.get("path") or "maxwell_result")
    container: Mapping[str, Any] = data
    if isinstance(data.get("parameters"), Mapping):
        merged = dict(data)
        for k, v in data["parameters"].items():
            merged.setdefault(k, v)
        container = merged
    lm = _quantity(container, ("Lm_h", "Lm", "magnetizing_inductance_h", "L_m_h", "Lm_uH", "magnetizing_inductance"), "H", source_label=src_label, default_unit="H")
    leakage = _quantity(
        container,
        ("leakage_inductance_h", "leakage_h", "Ll_h", "Llk_h", "L_leak_h", "leakage_inductance", "leakage_inductance_uH"),
        "H",
        source_label=src_label,
        default_unit="H",
    )
    # explicit unit-suffixed convenience keys (mH/uH/mohm)
    if lm["status"] == "MISSING":
        for key, scale in (("Lm_mH", 1e-3), ("Lm_uH", 1e-6), ("Lm_nH", 1e-9), ("magnetizing_inductance_uH", 1e-6)):
            val = _as_float(container.get(key))
            if val is not None:
                lm = {"value": val * scale, "unit": "H", "status": "AVAILABLE", "source": src_label, "source_key": key, "raw_unit": key.split("_")[-1]}
                break
    if leakage["status"] == "MISSING":
        for key, scale in (("leakage_inductance_uH", 1e-6), ("Ll_uH", 1e-6), ("Llk_uH", 1e-6), ("leakage_mH", 1e-3)):
            val = _as_float(container.get(key))
            if val is not None:
                leakage = {"value": val * scale, "unit": "H", "status": "AVAILABLE", "source": src_label, "source_key": key, "raw_unit": key.split("_")[-1]}
                break

    windings_src = container.get("windings") or container.get("winding") or container.get("coils")
    windings: dict[str, Any] = {}
    if isinstance(windings_src, Mapping):
        for raw_name, entry in windings_src.items():
            canon = _canonical_winding_name(raw_name)
            if canon is None or not isinstance(entry, Mapping):
                continue
            windings[canon] = {"source_winding_key": str(raw_name), **_extract_winding_fields(entry, f"{src_label}.windings.{raw_name}")}
    # flat fallback keys
    flat_candidates = {
        "primary": {"R_dc": ("R_dc_primary_ohm", "Rdc_primary_ohm", "primary_R_dc_ohm"), "R_ac": ("R_ac_primary_ohm", "Rac_primary_ohm", "primary_R_ac_ohm"), "F_R": ("F_R_primary", "primary_F_R")},
        "secondary_a": {"R_dc": ("R_dc_secondary_a_ohm", "R_dc_secondary_ohm", "secondary_R_dc_ohm"), "R_ac": ("R_ac_secondary_a_ohm", "R_ac_secondary_ohm", "secondary_R_ac_ohm"), "F_R": ("F_R_secondary_a", "F_R_secondary")},
    }
    for canon, fields in flat_candidates.items():
        if canon in windings:
            continue
        probe = {alias: container[alias] for aliases in fields.values() for alias in aliases if alias in container}
        if probe:
            extracted = {}
            for field, aliases in fields.items():
                kind = "-" if field == "F_R" else ("Hz" if field == "frequency_hz" else "ohm")
                extracted[field] = _quantity(probe, aliases, kind, source_label=src_label, default_unit="-" if kind == "-" else kind)
            extracted.setdefault("frequency_hz", {"value": None, "unit": "Hz", "status": "MISSING", "source": src_label, "source_key": None})
            windings[canon] = extracted

    ports_raw = container.get("ports", container.get("port_definitions"))
    ports: dict[str, Any]
    if isinstance(ports_raw, (list, tuple)) and ports_raw:
        ports = {"value": [str(x) if not isinstance(x, Mapping) else _json_clean(dict(x)) for x in ports_raw], "status": "AVAILABLE", "source": src_label}
    elif isinstance(ports_raw, Mapping) and ports_raw:
        ports = {"value": _json_clean(dict(ports_raw)), "status": "AVAILABLE", "source": src_label}
    else:
        ports = {"value": None, "status": "MISSING", "source": src_label}

    # winding completeness summary
    winding_summary: dict[str, Any] = {}
    any_r = False
    for canon, entry in windings.items():
        has_dc = entry["R_dc"]["status"] == "AVAILABLE"
        has_ac = entry["R_ac"]["status"] == "AVAILABLE"
        has_fr = entry["F_R"]["status"] == "AVAILABLE"
        any_r = any_r or has_dc or has_ac or has_fr
        winding_summary[canon] = {"has_R_dc": has_dc, "has_R_ac": has_ac, "has_F_R": has_fr}

    missing_items = []
    if lm["status"] != "AVAILABLE":
        missing_items.append("Lm")
    if leakage["status"] != "AVAILABLE":
        missing_items.append("leakage_inductance")
    if not windings:
        missing_items.append("windings(R_dc/R_ac/F_R)")
    if ports["status"] != "AVAILABLE":
        missing_items.append("ports")

    if lm["status"] == "AVAILABLE" and any_r:
        status = "AVAILABLE" if not missing_items else "PARTIAL"
    elif lm["status"] == "AVAILABLE" or any_r or leakage["status"] == "AVAILABLE":
        status = "PARTIAL"
    else:
        status = "UNVERIFIED"

    verification = {
        "status": data.get("status", data.get("verification_status")),
        "is_solved": data.get("is_solved"),
        "is_certified_rdc": data.get("is_certified_rdc"),
        "temperature_c": _as_float(data.get("temperature_c")),
        "frequency_hz": _first_float(container, ("frequency_hz", "frequency", "freq_hz")),
        "note": "verification fields are echoed from the supplied Maxwell result; build_cosim_exchange does not re-validate Maxwell solves",
    }
    return _json_clean(
        {
            "status": status,
            "available": status in ("AVAILABLE", "PARTIAL"),
            "complete": status == "AVAILABLE",
            "missing": missing_items,
            "parameters": {
                "Lm": lm,
                "leakage_inductance": leakage,
                "windings": windings,
                "ports": ports,
            },
            "winding_summary": winding_summary,
            "source": {**source_info, "source": src_label, "verification": verification},
            "units": "SI (H, ohm, Hz, dimensionless F_R); unit-suffixed inputs converted (mH/uH/nH, mohm/kohm, kHz/MHz)",
            "plecs_modelvar_mapping": {
                "Lm": {"candidate_modelvar": "Lmag3", "mode": "override_modelvar_or_crosscheck_only", "note": "PLECS already contains Lmag3; do not add a second magnetizing inductance."},
                "leakage_inductance": {"candidate_modelvars": ["L_ext", "Lp3", "L_stray"], "mode": "override_existing_series_path_or_crosscheck_only", "note": "PLECS series inductance L_ext+Lp3+L_stray (~3.4439 uH) is already in the resonant path; do not add leakage in series on top."},
                "R_dc_R_ac_primary": {"candidate_modelvar": "R_wp", "mode": "override_modelvar_or_loss_postprocess_replace", "note": "PLECS winding loss already includes R_wp*rms(Ir)^2; do not add Maxwell primary copper loss on top."},
                "R_dc_R_ac_secondary": {"candidate_modelvar": "R_ws", "mode": "override_modelvar_or_loss_postprocess_replace", "note": "PLECS winding loss already includes R_ws*(rms(Ia)^2+rms(Ib)^2); a single R_ws covers both secondary windings; per-winding Maxwell values need a documented model edit or a post-process loss replacement."},
            },
        }
    )


def _builtin_plecs_parameters(root: Path) -> dict[str, Any]:
    model_path, _ = _resolve_model_and_seed()
    info = _inspect_model_source(model_path, EXPECTED_MODEL_SHA256)
    parsed: dict[str, float] = {}
    if info.get("readable"):
        try:
            parsed = _parse_model_params_from_text(Path(info["path"]).read_text(encoding="utf-8", errors="replace"))
        except Exception:
            parsed = {}
    def pick(names: Sequence[str], fallback: float | None) -> tuple[float | None, str]:
        for name in names:
            if name in parsed:
                return parsed[name], "parsed_from_source_model"
        return fallback, "recorded_hot_start_model_literal_fallback"

    lmag3, lmag3_src = pick(("Lmag3",), RECORDED_PLECS_BUILTINS["Lmag3_h"])
    l_m, l_m_src = pick(("L_m",), RECORDED_PLECS_BUILTINS["L_m_h"])
    l_ext, l_ext_src = pick(("L_ext",), RECORDED_PLECS_BUILTINS["L_ext_h"])
    lp3, lp3_src = pick(("Lp3",), RECORDED_PLECS_BUILTINS["Lp3_h"])
    lstray, lstray_src = pick(("L_stray",), RECORDED_PLECS_BUILTINS["L_stray_h"])
    r_wp, r_wp_src = pick(("R_wp",), RECORDED_PLECS_BUILTINS["R_wp_ohm"])
    r_ws, r_ws_src = pick(("R_ws",), RECORDED_PLECS_BUILTINS["R_ws_ohm"])
    na3, _ = pick(("na3",), RECORDED_PLECS_BUILTINS["na3"])
    nb3, _ = pick(("nb3",), RECORDED_PLECS_BUILTINS["nb3"])
    series = None
    if l_ext is not None and lp3 is not None and lstray is not None:
        series = l_ext + lp3 + lstray

    # recorded hot-start analysis winding loss split (read-only, optional)
    loss = dict(RECORDED_WINDING_LOSS_W)
    loss_source = "recorded hot-start 16-cycle result.json (fallback constants)"
    result_path = root / ANALYSIS_REL / "result.json"
    result, _ = _read_json_safe(result_path)
    if isinstance(result, Mapping) and isinstance(result.get("losses_w"), Mapping):
        w = _as_float(result["losses_w"].get("winding"))
        if w is not None:
            loss["total_w"] = w
            loss_source = _rel_to_root(result_path, root)
    return {
        "source_model": {
            "path": info.get("path"),
            "exists": info.get("exists"),
            "readable": info.get("readable"),
            "sha256_actual": info.get("sha256"),
            "sha256_expected": EXPECTED_MODEL_SHA256,
            "matches_expected": info.get("matches_expected"),
        },
        "Lmag3": {"value": lmag3, "unit": "H", "source": lmag3_src, "note": "magnetizing inductance branch in LLC16K.plecs"},
        "L_m": {"value": l_m, "unit": "H", "source": l_m_src},
        "series_inductance": {
            "value": series,
            "unit": "H",
            "formula": "L_ext + Lp3 + L_stray",
            "L_ext": {"value": l_ext, "unit": "H", "source": l_ext_src},
            "Lp3": {"value": lp3, "unit": "H", "source": lp3_src},
            "L_stray": {"value": lstray, "unit": "H", "source": lstray_src},
            "note": "resonant/series leakage path already present in PLECS",
        },
        "R_wp": {
            "value": r_wp,
            "unit": "ohm",
            "source": r_wp_src,
            "loss_term": "R_wp * rms(Ir_A)^2",
            "recorded_loss_w": loss.get("primary_w"),
            "covers": "primary winding copper resistance (Rpri in T12 nomenclature)",
        },
        "R_ws": {
            "value": r_ws,
            "unit": "ohm",
            "source": r_ws_src,
            "loss_term": "R_ws * (rms(Ia_A)^2 + rms(Ib_A)^2)",
            "recorded_loss_w": loss.get("secondary_w"),
            "covers": "secondary winding A and B copper resistance (RwA/RwB share R_ws)",
        },
        "ratios": {"na3": na3, "nb3": nb3, "unit": "-"},
        "winding_loss_recorded": {"total_w": loss.get("total_w"), "primary_w": loss.get("primary_w"), "secondary_w": loss.get("secondary_w"), "source": loss_source},
    }


def _build_duplicate_audit(maxwell_block: Mapping[str, Any], builtin: Mapping[str, Any]) -> dict[str, Any]:
    params = maxwell_block.get("parameters") if isinstance(maxwell_block.get("parameters"), Mapping) else {}
    lm_q = params.get("Lm") if isinstance(params.get("Lm"), Mapping) else {}
    leak_q = params.get("leakage_inductance") if isinstance(params.get("leakage_inductance"), Mapping) else {}
    windings = params.get("windings") if isinstance(params.get("windings"), Mapping) else {}
    checked: list[dict[str, Any]] = []
    overlaps: list[str] = []

    def _add(parameter: str, maxwell_info: dict[str, Any], builtin_info: dict[str, Any], consequence: str, recommendation: str) -> None:
        overlaps.append(parameter)
        checked.append(
            {
                "parameter": parameter,
                "maxwell": maxwell_info,
                "plecs_builtin": builtin_info,
                "already_in_plecs_model": True,
                "naive_add_double_counts": True,
                "recommended_mode": recommendation,
                "consequence_if_added": consequence,
            }
        )

    if lm_q.get("status") == "AVAILABLE":
        _add(
            "Lm",
            {"value": lm_q.get("value"), "unit": "H", "source": maxwell_block.get("source", {}).get("source")},
            {"variable": "Lmag3", **builtin.get("Lmag3", {})},
            "PLECS 已含磁化电感 Lmag3；若把 Maxwell 提取的 Lm 作为额外磁化/并联电感再叠加，会重复计入励磁电流/磁化能量。",
            "override_modelvar_or_crosscheck_only",
        )
    if leak_q.get("status") == "AVAILABLE":
        _add(
            "leakage_inductance",
            {"value": leak_q.get("value"), "unit": "H", "source": maxwell_block.get("source", {}).get("source")},
            {"variables": ["L_ext", "Lp3", "L_stray"], **builtin.get("series_inductance", {})},
            "PLECS 谐振/串联路径已含 L_ext+Lp3+L_stray（约 3.4439 uH）；再串联/叠加 Maxwell 漏感会重复计入谐振电感与阻抗。",
            "override_existing_series_path_or_crosscheck_only",
        )
    primary_R_present = False
    secondary_R_present = False
    first_primary = None
    first_secondary = None
    for canon, entry in windings.items():
        if not isinstance(entry, Mapping):
            continue
        has_r = any((entry.get(k) or {}).get("status") == "AVAILABLE" for k in ("R_dc", "R_ac", "F_R"))
        if not has_r:
            continue
        field_info = {k: (entry.get(k) or {}).get("value") for k in ("R_dc", "R_ac", "F_R", "frequency_hz")}
        if canon in ("primary",) and not primary_R_present:
            primary_R_present = True
            first_primary = {"winding": canon, **field_info, "source": maxwell_block.get("source", {}).get("source")}
        elif canon in ("secondary", "secondary_a", "secondary_b"):
            if first_secondary is None:
                first_secondary = {"winding": canon, **field_info, "source": maxwell_block.get("source", {}).get("source")}
            secondary_R_present = True
    if primary_R_present:
        _add(
            "primary_winding_resistance",
            first_primary or {},
            {"variable": "R_wp", **builtin.get("R_wp", {})},
            "PLECS 绕组损耗项已包含 R_wp*rms(Ir)^2（热启动 16 周期约 0.3449 W）；若再把 Maxwell R_ac/R_dc 铜损加到 PLECS 损耗预算，会重复计入原边铜损。",
            "override_modelvar_or_loss_postprocess_replace",
        )
    if secondary_R_present:
        _add(
            "secondary_winding_resistance",
            first_secondary or {},
            {"variable": "R_ws", **builtin.get("R_ws", {})},
            "PLECS 绕组损耗项已包含 R_ws*(rms(Ia)^2+rms(Ib)^2)（约 0.3777 W）；若再把 Maxwell 副边 R_ac/R_dc 铜损加到 PLECS 预算，会重复计入副边铜损。",
            "override_modelvar_or_loss_postprocess_replace",
        )

    loss = builtin.get("winding_loss_recorded", {})
    total = _as_float(loss.get("total_w"))
    primary_loss = _as_float(loss.get("primary_w"))
    secondary_loss = _as_float(loss.get("secondary_w"))
    counterexample = {
        "plecs_winding_loss_already_in_model_w": {
            "total": total,
            "primary": primary_loss,
            "secondary": secondary_loss,
        },
        "if_maxwell_copper_loss_is_added_on_top_w": {
            "double_counted_primary_w": primary_loss,
            "double_counted_secondary_w": secondary_loss,
            "double_counted_total_w": (primary_loss + secondary_loss) if (primary_loss is not None and secondary_loss is not None) else None,
            "overcount_fraction_of_winding_loss": 1.0,
            "example_total_w": (total + primary_loss + secondary_loss) if (total is not None and primary_loss is not None and secondary_loss is not None) else None,
        },
        "note": "反例仅说明重复计入量级：Maxwell 铜损不得与 PLECS 内建 R_wp/R_ws 损耗相加，应二选一（覆盖模型变量并用 PLECS 结果，或后处理中用 Maxwell 损耗替换原边/副边项）。",
    }

    present = bool(overlaps)
    return _json_clean(
        {
            "present": present,
            "level": "HIGH" if present else "UNVERIFIED",
            "policy": "override_or_loss_post_process_never_add",
            "summary": (
                "PLECS 模型已包含 Lmag3、串联电感 L_ext+Lp3+L_stray、R_wp 与 R_ws：Maxwell 提取的 Lm/漏感/绕组电阻若直接在 PLECS 上再次叠加即构成重复计入。"
                if present
                else "未提供 Maxwell 提取参数，无法评估具体重叠；PLECS 模型内建参数仍列于 plecs_model_already_contains，后续回填必须遵守 override 或 loss post-process 规则。"
            ),
            "plecs_model_already_contains": dict(builtin),
            "checked_parameters": checked,
            "double_count_counterexample": counterexample,
            "recommended_modes": {
                "override_modelvar": {
                    "when": "改变 PLECS 电路参数本身进行联合仿真时",
                    "how": "通过 ModelVars 或已记录单变量差异的临时副本覆盖 Lmag3 / L_ext / R_wp / R_ws；记录新 SHA 与差异；PLECS 输出损耗即已包含新参数，不得再加 Maxwell 损耗。",
                    "modelvars": {"Lm": "Lmag3", "leakage_inductance": "L_ext (+Lp3+L_stray path as a set)", "primary_R": "R_wp", "secondary_R": "R_ws (single value for A/B)"},
                },
                "loss_postprocess": {
                    "when": "保留 PLECS 原模型进行损耗后处理时",
                    "how": "用 PLECS 导出的绕组电流 RMS 计算 Maxwell 铜损（R_ac*I_rms^2 或 F_R*R_dc*I_rms^2），并替换 PLECS 损耗预算中对应 R_wp/R_ws 项；禁止把 Maxwell 损耗加到原 winding 项上。",
                    "replace_terms": ["R_wp*rms(Ir_A)^2", "R_ws*(rms(Ia_A)^2 + rms(Ib_A)^2)"],
                    "requires": "明确标注被替换项与残余未分配损耗，不得双计或把未分配残差标为实测损耗。",
                },
            },
            "forbidden": "不得在保留 PLECS 内建 Lmag3/串联电感/R_wp/R_ws 的同时，直接叠加 Maxwell 提取的 Lm/漏感/绕组电阻或铜损；不得同时用 override 与 loss post-process 计两次。",
        }
    )


def _normalize_complex(value: Any) -> dict[str, float] | None:
    if value is None:
        return None
    if isinstance(value, Mapping):
        if "re" in value and "im" in value:
            re_v, im_v = _as_float(value.get("re")), _as_float(value.get("im"))
            if re_v is not None and im_v is not None:
                return {"re": re_v, "im": im_v}
        return None
    if isinstance(value, (list, tuple)) and len(value) == 2:
        re_v, im_v = _as_float(value[0]), _as_float(value[1])
        if re_v is not None and im_v is not None:
            return {"re": re_v, "im": im_v}
    return None


def _phasor_from_mag_phase(rms_value: Any, phase_rad: Any) -> tuple[float | None, dict[str, float] | None, float | None]:
    rms = _as_float(rms_value)
    phase = _as_float(phase_rad)
    if rms is None:
        return None, None, phase
    if phase is None:
        return rms, None, None
    return rms, {"re": rms * math.cos(phase), "im": rms * math.sin(phase)}, phase


def _parse_excitation_signal(
    entry: Mapping[str, Any],
    *,
    default_freq: float | None,
    phase_is_cos_phasor: bool = True,
) -> dict[str, Any]:
    rms = _first_float(entry, ("rms_a", "rms_A", "rms", "irms_a", "IRMS_A"))
    dc = _first_float(entry, ("dc_a", "dc_A", "mean_a", "dc"))
    thd = _first_float(entry, ("thd_2_15", "thd_2_to_k", "thd"))
    fft_rms = _first_float(entry, ("fft_rms", "fft_rms_a", "fft_rms_A"))
    fundamental_in = entry.get("fundamental") if isinstance(entry.get("fundamental"), Mapping) else None
    raw_harmonics = entry.get("harmonics") if isinstance(entry.get("harmonics"), (list, tuple, Mapping)) else []
    if isinstance(raw_harmonics, Mapping):
        items = []
        for order_key, val in raw_harmonics.items():
            item = dict(val) if isinstance(val, Mapping) else {"amplitude_rms": val}
            item.setdefault("order", _as_int(order_key))
            items.append(item)
    else:
        items = [dict(x) for x in raw_harmonics if isinstance(x, Mapping)]
    orders_all: list[dict[str, Any]] = []
    fundamental: dict[str, Any] | None = None
    for item in items:
        order = _as_int(item.get("order"))
        if order is None or order < 1:
            continue
        f_hz = _first_float(item, ("frequency_hz", "frequency"))
        c_rms = _normalize_complex(item.get("complex_rms"))
        if c_rms is None and isinstance(item.get("complex_peak"), Mapping):
            cp = _normalize_complex(item.get("complex_peak"))
            if cp is not None:
                c_rms = {"re": cp["re"] / math.sqrt(2.0), "im": cp["im"] / math.sqrt(2.0)}
        amp_rms = _first_float(item, ("rms_a", "amplitude_rms", "rms_A"))
        if amp_rms is None:
            amp_peak = _first_float(item, ("amplitude_peak", "amplitude"))
            if amp_peak is not None:
                amp_rms = amp_peak / math.sqrt(2.0)
        phase_raw = _first_float(item, ("phase_rad", "phase"))
        phase = phase_raw
        if c_rms is None and amp_rms is not None and phase_raw is not None:
            ph = phase_raw if phase_is_cos_phasor else -phase_raw
            c_rms = {"re": amp_rms * math.cos(ph), "im": amp_rms * math.sin(ph)}
            phase = ph
        elif c_rms is not None:
            amp_rms = math.hypot(c_rms["re"], c_rms["im"])
            phase = math.atan2(c_rms["im"], c_rms["re"])
        record = {
            "order": order,
            "frequency_hz": f_hz if f_hz is not None else ((order * default_freq) if default_freq is not None else None),
            "rms_a": amp_rms,
            "complex_rms": c_rms,
            "phase_rad": phase,
        }
        if order == 1:
            fundamental = record
        else:
            orders_all.append(record)
    if fundamental_in is not None:
        parsed = _parse_excitation_signal(
            {"harmonics": [dict(fundamental_in, order=fundamental_in.get("order", 1))]},
            default_freq=default_freq,
            phase_is_cos_phasor=phase_is_cos_phasor,
        )
        if parsed["fundamental"] is not None:
            fundamental = parsed["fundamental"]
    if fundamental is not None:
        if fundamental.get("rms_a") is None and rms is not None:
            fundamental["rms_a"] = rms
        if fundamental.get("complex_rms") is None and rms is not None and fundamental.get("phase_rad") is not None:
            _, c_rms, _ = _phasor_from_mag_phase(rms, fundamental["phase_rad"])
            fundamental["complex_rms"] = c_rms
    if fundamental is None and entry.get("fundamental_rms") is not None:
        frms = _as_float(entry.get("fundamental_rms"))
        f_phase = _as_float(entry.get("fundamental_phase_rad"))
        c_rms = None
        if frms is not None and f_phase is not None:
            ph = f_phase if phase_is_cos_phasor else -f_phase
            c_rms = {"re": frms * math.cos(ph), "im": frms * math.sin(ph)}
        fundamental = {
            "order": 1,
            "frequency_hz": default_freq,
            "rms_a": frms,
            "complex_rms": c_rms,
            "phase_rad": f_phase if f_phase is not None else None,
        }
    orders_all.sort(key=lambda o: o["order"])
    if rms is None:
        orders_map = {o["order"]: o for o in orders_all}
        if 1 in orders_map:
            rms = orders_map[1]["rms_a"]
        elif fundamental is not None:
            rms = fundamental.get("rms_a")
    return {
        "rms_a": rms,
        "dc_a": dc,
        "thd_2_15": thd,
        "fft_rms_a": fft_rms,
        "fundamental": fundamental,
        "harmonics": orders_all,
    }


def _excitation_from_assessment(assessment: Mapping[str, Any], source: str) -> dict[str, Any]:
    harm = assessment.get("harmonics") if isinstance(assessment.get("harmonics"), Mapping) else {}
    hsig = harm.get("signals") if isinstance(harm.get("signals"), Mapping) else {}
    f0 = _as_float(harm.get("fundamental_hz")) or _as_float(assessment.get("frequency_hz"))
    currents: dict[str, Any] = {}
    for name, entry in hsig.items():
        if not isinstance(entry, Mapping):
            continue
        sig_stats = (assessment.get("signals") or {}).get(name) if isinstance(assessment.get("signals"), Mapping) else {}
        sig_stats = sig_stats if isinstance(sig_stats, Mapping) else {}
        fund = entry.get("fundamental")
        orders = entry.get("orders") if isinstance(entry.get("orders"), list) else []
        currents[name] = {
            "rms_a": _as_float(sig_stats.get("rms")),
            "dc_a": _as_float(entry.get("dc")),
            "thd_2_15": _as_float(entry.get("thd_2_to_k")),
            "fft_rms_a": _as_float(entry.get("fft_rms_full")),
            "fundamental": dict(fund) if isinstance(fund, Mapping) else None,
            "harmonics": [dict(o) for o in orders if isinstance(o, Mapping)],
        }
    return {
        "currents": currents,
        "frequency_hz": f0,
        "source": source,
        "phase_convention": harm.get("phase_convention") if isinstance(harm.get("phase_convention"), str) else None,
    }


def _excitation_from_legacy_harmonics(harm: Mapping[str, Any], frequency_hz: float | None, source: str) -> dict[str, Any]:
    currents: dict[str, Any] = {}
    inferred_f = frequency_hz
    for name, entry in harm.items():
        if not isinstance(entry, Mapping) or not isinstance(entry.get("harmonics"), list):
            continue
        orders = []
        for h in entry["harmonics"]:
            if not isinstance(h, Mapping):
                continue
            order = _as_int(h.get("order"))
            if order is None:
                continue
            amp_rms = _as_float(h.get("amplitude_rms"))
            if amp_rms is None:
                amp_peak = _as_float(h.get("amplitude"))
                amp_rms = amp_peak / math.sqrt(2.0) if amp_peak is not None else None
            phase_wa = _as_float(h.get("phase_rad"))
            if inferred_f is None:
                f_hz = _as_float(h.get("frequency_hz"))
                if f_hz is not None and order > 0:
                    inferred_f = f_hz / order
            c_rms, phasor_phase = None, None
            if amp_rms is not None and phase_wa is not None:
                # waveform_analysis: y_k = A cos(2 pi k f0 t - phase_rad) -> X_rms = (A/sqrt2) e^{-j phase}
                phasor_phase = -phase_wa
                c_rms = {"re": amp_rms * math.cos(phasor_phase), "im": amp_rms * math.sin(phasor_phase)}
            orders.append(
                {
                    "order": order,
                    "frequency_hz": _as_float(h.get("frequency_hz")),
                    "rms_a": amp_rms,
                    "complex_rms": c_rms,
                    "phase_rad": phasor_phase,
                    "legacy_waveform_analysis_phase_rad": phase_wa,
                }
            )
        fund_rms = _as_float(entry.get("fundamental_rms"))
        fundamental = {
            "order": 1,
            "frequency_hz": inferred_f,
            "rms_a": fund_rms,
            "complex_rms": None,
            "phase_rad": None,
            "note": "legacy harmonics.json stores fundamental_rms but no fundamental phase; complex fundamental phasor unavailable (use raw wave.npz)",
        }
        # include fundamental if the legacy list contains order 1 explicitly
        explicit_fund = next((o for o in orders if o["order"] == 1), None)
        if explicit_fund is not None:
            fundamental = explicit_fund
            orders = [o for o in orders if o["order"] != 1]
        currents[str(name)] = {
            "rms_a": _as_float(entry.get("fft_rms")),
            "dc_a": None,
            "thd_2_15": _as_float(entry.get("thd_2_15")),
            "fft_rms_a": _as_float(entry.get("fft_rms")),
            "fundamental": fundamental,
            "harmonics": orders,
        }
    return {
        "currents": currents,
        "frequency_hz": inferred_f,
        "source": source,
        "phase_convention": (
            "legacy waveform_analysis: y_k ~ A_k cos(2*pi*k*f0*(t-t_start) - phase_rad); "
            "converted to X_rms = amplitude_rms * exp(-j*phase_rad), x ~ sqrt(2) Re[X_rms exp(j*2*pi*k*f0*(t-t_start))]"
        ),
    }


def _load_plecs_result_for_cosim(
    plecs_result: Any,
    *,
    root: Path,
    cycles: int,
    samples_per_cycle: int,
) -> dict[str, Any]:
    """Return normalized excitation source material from dict/path/default evidence."""
    if plecs_result is None:
        # default existing real hot-start evidence
        wave_path = root / RUN_REL / "wave.npz"
        result_path = root / ANALYSIS_REL / "result.json"
        harm_path = root / ANALYSIS_REL / "harmonics.json"
        result, _ = _read_json_safe(result_path)
        if wave_path.is_file() and _np is not None:
            params: dict[str, Any] = {"V_DC": 48.0}
            if isinstance(result, Mapping) and isinstance(result.get("ratios"), list) and len(result["ratios"]) >= 2:
                params["na3"] = result["ratios"][0]
                params["nb3"] = result["ratios"][1]
            rpc, _ = _read_json_safe(root / RUN_REL / "rpc.json")
            if isinstance(rpc, Mapping) and isinstance(rpc.get("params"), Mapping):
                if rpc["params"].get("Pdel") is not None:
                    params["Pdel"] = rpc["params"]["Pdel"]
                if rpc["params"].get("labHot") is not None:
                    params["labHot"] = rpc["params"]["labHot"]
            try:
                with _np.load(wave_path, allow_pickle=False) as wf:
                    t = _np.asarray(wf["t"], dtype=float)
                    values = _np.asarray(wf["values"], dtype=float)
                assessment = validate_waveform_arrays(t, values, params=params, cycles=cycles, samples_per_cycle=samples_per_cycle)
                exc = _excitation_from_assessment(assessment, source=str(wave_path))
                exc["source_kind"] = "existing_hot_start_waveform_assessment"
                exc["assessment_brief"] = {
                    "status": assessment.get("status"),
                    "available_complete_cycles": assessment.get("available_complete_cycles"),
                    "cycles_used": assessment.get("cycles_used"),
                    "frequency_hz": assessment.get("frequency_hz"),
                    "task_20plus20_status": assessment.get("task_20plus20_status"),
                }
                return exc
            except Exception as exc_err:
                return {"currents": {}, "frequency_hz": None, "source": str(wave_path), "error": _short_error(exc_err)}
        if harm_path.is_file():
            harm, err = _read_json_safe(harm_path)
            if isinstance(harm, Mapping):
                f_hz = _as_float(result.get("hz")) if isinstance(result, Mapping) else None
                exc = _excitation_from_legacy_harmonics(harm, f_hz, str(harm_path))
                exc["source_kind"] = "legacy_harmonics_json_fallback"
                return exc
            return {"currents": {}, "frequency_hz": None, "source": str(harm_path), "error": err}
        return {"currents": {}, "frequency_hz": None, "source": f"{wave_path} / {harm_path}", "error": "existing evidence files missing"}

    if isinstance(plecs_result, (str, os.PathLike)):
        p = Path(plecs_result)
        if not p.exists():
            return {"currents": {}, "frequency_hz": None, "source": str(p), "error": "path_not_found"}
        try:
            if p.is_dir():
                for name in ("wave.npz", "result.json", "harmonics.json"):
                    cand = p / name
                    if cand.is_file():
                        return _load_plecs_result_for_cosim(cand, root=root, cycles=cycles, samples_per_cycle=samples_per_cycle)
                return {"currents": {}, "frequency_hz": None, "source": str(p), "error": "directory_has_no_recognised_plecs_files"}
            suffix = p.suffix.lower()
            if suffix == ".npz":
                with _np.load(p, allow_pickle=False) as wf:
                    t = _np.asarray(wf["t"], dtype=float)
                    values = _np.asarray(wf["values"], dtype=float)
                assessment = validate_waveform_arrays(t, values, cycles=cycles, samples_per_cycle=samples_per_cycle)
                exc = _excitation_from_assessment(assessment, source=str(p))
                exc["source_kind"] = "npz_waveform_assessment"
                return exc
            if suffix == ".csv":
                t_vals, sig_map, header = _read_csv_waveform(p)
                filter_names = [n for n in header[1:]]
                kwargs: dict[str, Any] = {}
                if all(n.startswith("signal_") for n in filter_names):
                    kwargs["params"] = {"V_DC": 48.0}
                assessment = validate_waveform_arrays(t_vals, sig_map, cycles=cycles, samples_per_cycle=samples_per_cycle, **kwargs)
                exc = _excitation_from_assessment(assessment, source=str(p))
                exc["source_kind"] = "csv_waveform_assessment"
                return exc
            if suffix == ".json":
                data = json.loads(p.read_text(encoding="utf-8-sig"))
            else:
                return {"currents": {}, "frequency_hz": None, "source": str(p), "error": f"unsupported_file_type {p.suffix}"}
        except Exception as exc_err:
            return {"currents": {}, "frequency_hz": None, "source": str(p), "error": _short_error(exc_err)}
        if isinstance(data, Mapping):
            if "Time" in data and "Values" in data:
                assessment = validate_waveform_arrays(data["Time"], data["Values"], cycles=cycles, samples_per_cycle=samples_per_cycle)
                exc = _excitation_from_assessment(assessment, source=str(p))
                exc["source_kind"] = "raw_rpc_json_waveform_assessment"
                return exc
            if _looks_like_summary(data):
                linked, linked_params = _linked_wave_from_summary(data, p, root)
                hz = _as_float(data.get("hz"))
                if linked is not None:
                    try:
                        with _np.load(linked, allow_pickle=False) as wf:
                            t = _np.asarray(wf["t"], dtype=float)
                            values = _np.asarray(wf["values"], dtype=float)
                        assessment = validate_waveform_arrays(t, values, params=linked_params, cycles=cycles, samples_per_cycle=samples_per_cycle)
                        exc = _excitation_from_assessment(assessment, source=str(linked))
                        exc["source_kind"] = "summary_linked_waveform_assessment"
                        return exc
                    except Exception as exc_err:
                        return {"currents": {}, "frequency_hz": hz, "source": str(linked), "error": _short_error(exc_err)}
                harm_path = p.parent / "harmonics.json"
                harm, _ = _read_json_safe(harm_path)
                if isinstance(harm, Mapping):
                    exc = _excitation_from_legacy_harmonics(harm, hz, str(harm_path))
                    exc["source_kind"] = "summary_sibling_legacy_harmonics_fallback"
                    return exc
                return {"currents": {}, "frequency_hz": hz, "source": str(p), "error": "summary_has_no_linked_wave_or_sibling_harmonics"}
            # legacy harmonics.json dict?
            if any(isinstance(v, Mapping) and isinstance(v.get("harmonics"), list) for v in data.values()):
                exc = _excitation_from_legacy_harmonics(data, None, str(p))
                exc["source_kind"] = "legacy_harmonics_json"
                return exc
            return {"currents": {}, "frequency_hz": None, "source": str(p), "error": "unrecognised_json_content"}
        return {"currents": {}, "frequency_hz": None, "source": str(p), "error": "json_not_a_mapping"}

    if isinstance(plecs_result, Mapping):
        d = plecs_result
        if "Time" in d and "Values" in d:
            assessment = validate_waveform_arrays(d["Time"], d["Values"], cycles=cycles, samples_per_cycle=samples_per_cycle)
            exc = _excitation_from_assessment(assessment, source="caller_supplied_raw_plecs_result")
            exc["source_kind"] = "raw_rpc_dict_waveform_assessment"
            return exc
        if any(k in d for k in ("t", "time")) and any(k in d for k in ("values", "signals", "waveform")):
            assessment = assess_steady_window(d, cycles=cycles, samples_per_cycle=samples_per_cycle)
            exc = _excitation_from_assessment(assessment, source="caller_supplied_waveform_dict")
            exc["source_kind"] = "waveform_dict_assessment"
            return exc
        if isinstance(d.get("harmonics"), Mapping) and isinstance(d["harmonics"].get("signals"), Mapping):
            exc = _excitation_from_assessment(d, source="caller_supplied_assessment")
            exc["source_kind"] = "assessment_dict"
            return exc
        # legacy harmonics.json-shaped dict
        if any(isinstance(v, Mapping) and isinstance(v.get("harmonics"), list) for v in d.values()):
            f_hz = _first_float(d, ("frequency_hz", "hz", "frequency", "fundamental_hz"))
            exc = _excitation_from_legacy_harmonics(d, f_hz, "caller_supplied_legacy_harmonics")
            exc["source_kind"] = "legacy_harmonics_dict"
            return exc
        # explicit structured dict {"currents"/"signals": {...}} with optional frequency_hz
        src_map = d.get("currents") if isinstance(d.get("currents"), Mapping) else (d.get("signals") if isinstance(d.get("signals"), Mapping) else None)
        f_hz = _first_float(d, ("frequency_hz", "hz", "frequency", "fundamental_hz"))
        if src_map is not None:
            currents: dict[str, Any] = {}
            for name, entry in src_map.items():
                if isinstance(entry, Mapping):
                    currents[str(name)] = _parse_excitation_signal(entry, default_freq=f_hz)
            if not currents:
                # maybe {"signals": {..stats..}} not harmonic entries
                return {"currents": {}, "frequency_hz": f_hz, "source": "caller_supplied_dict", "error": "signals mapping has no harmonic entries"}
            return {
                "currents": currents,
                "frequency_hz": f_hz,
                "source": "caller_supplied_explicit_dict",
                "source_kind": "explicit_dict",
                "phase_convention": "caller-supplied complex_rms phasors interpreted as x ~ sqrt(2) Re[X_rms exp(j*2*pi*k*f0*tau)]",
            }
        # flat dict of signal names -> harmonic entries
        flat = {k: v for k, v in d.items() if isinstance(v, Mapping) and ("harmonics" in v or "fundamental" in v or "rms_a" in v or "fundamental_rms" in v)}
        if flat:
            currents = {str(name): _parse_excitation_signal(entry, default_freq=f_hz) for name, entry in flat.items()}
            return {"currents": currents, "frequency_hz": f_hz, "source": "caller_supplied_flat_dict", "source_kind": "flat_dict"}
        return {"currents": {}, "frequency_hz": f_hz, "source": "caller_supplied_dict", "error": "no recognised excitation data in dict"}
    return {"currents": {}, "frequency_hz": None, "source": type(plecs_result).__name__, "error": "unsupported_plecs_result_type"}


def build_cosim_exchange(
    project: Mapping[str, Any],
    maxwell_result: Any = None,
    plecs_result: Any = None,
    *,
    root: str | os.PathLike[str] | None = None,
    cycles: int = 16,
    samples_per_cycle: int = 256,
) -> dict[str, Any]:
    """Build the bidirectional Maxwell<->PLECS interface document (offline)."""
    if not isinstance(project, Mapping):
        raise ValueError(f"project must be a mapping/dict (got {type(project).__name__})")
    root_path = Path(root).resolve() if root is not None else PROJECT_ROOT
    warnings: list[str] = []

    # project operating condition / temperature
    operating = project.get("operating_point") if isinstance(project.get("operating_point"), Mapping) else {}
    if not operating and isinstance(project.get("operating"), Mapping):
        operating = project["operating"]
    material = project.get("material") if isinstance(project.get("material"), Mapping) else {}
    plecs_proj = project.get("plecs") if isinstance(project.get("plecs"), Mapping) else {}
    v_dc_proj = _first_float(operating, ("v_dc_v", "V_DC", "vdc", "v_dc")) if operating else None
    if v_dc_proj is None:
        v_dc_proj = _first_float(project, ("v_dc_v", "V_DC", "vdc"))
    temp_proj = _first_float(operating, ("temperature_c", "temp_c", "T_c")) if operating else None
    if temp_proj is None:
        temp_proj = _first_float(material, ("temperature_c", "temp_c", "T_c"))
    if temp_proj is None:
        temp_proj = _first_float(project, ("temperature_c", "temp_c"))
    drive_hz_proj = _first_float(plecs_proj, ("drive_hz", "frequency_hz")) if plecs_proj else None
    if drive_hz_proj is None:
        drive_hz_proj = _first_float(operating, ("drive_hz", "frequency_hz", "f_sw_hz"))
    load_ohm_proj = _first_float(operating, ("load_ohm", "R_o", "r_load_ohm", "load_resistance_ohm"))
    if load_ohm_proj is None:
        load_ohm_proj = _first_float(project, ("load_ohm", "R_o"))

    # ---- PLECS -> Maxwell excitation ----
    exc_raw = _load_plecs_result_for_cosim(plecs_result, root=root_path, cycles=cycles, samples_per_cycle=samples_per_cycle)
    currents_raw: Mapping[str, Any] = exc_raw.get("currents") if isinstance(exc_raw.get("currents"), Mapping) else {}
    frequency_hz = _as_float(exc_raw.get("frequency_hz"))
    if frequency_hz is None:
        for nm in REQUIRED_EXCITATION_CURRENTS:
            entry = currents_raw.get(nm)
            if isinstance(entry, Mapping) and isinstance(entry.get("fundamental"), Mapping):
                frequency_hz = _as_float(entry["fundamental"].get("frequency_hz"))
                if frequency_hz is not None:
                    break

    excitation_currents: dict[str, Any] = {}
    for name, entry in currents_raw.items():
        if not isinstance(entry, Mapping):
            continue
        fundamental = entry.get("fundamental")
        orders = entry.get("harmonics") if isinstance(entry.get("harmonics"), list) else []
        excitation_currents[str(name)] = _json_clean(
            {
                "rms_a": _as_float(entry.get("rms_a")),
                "dc_a": _as_float(entry.get("dc_a")),
                "fundamental": fundamental,
                "harmonics_2_to_15": [o for o in orders if isinstance(o, Mapping) and 2 <= (_as_int(o.get("order")) or 0) <= 15],
                "harmonics_other_orders": [o for o in orders if isinstance(o, Mapping) and not (2 <= (_as_int(o.get("order")) or 0) <= 15)],
                "thd_2_15": _as_float(entry.get("thd_2_15")),
                "fft_rms_a": _as_float(entry.get("fft_rms_a")),
                "units": {"rms_a": "A", "dc_a": "A", "frequency_hz": "Hz", "phase_rad": "rad", "complex_rms": "A_rms"},
            }
        )

    missing_exc: list[str] = []
    for nm in REQUIRED_EXCITATION_CURRENTS:
        item = excitation_currents.get(nm)
        if not isinstance(item, Mapping):
            missing_exc.append(f"{nm}: missing")
            continue
        if _as_float(item.get("rms_a")) is None:
            missing_exc.append(f"{nm}: rms_a missing")
        fund = item.get("fundamental") if isinstance(item.get("fundamental"), Mapping) else None
        if fund is None or _normalize_complex(fund.get("complex_rms")) is None:
            missing_exc.append(f"{nm}: fundamental complex_rms missing")
        orders_present = {_as_int(o.get("order")) for o in item.get("harmonics_2_to_15", []) if isinstance(o, Mapping) and _normalize_complex(o.get("complex_rms")) is not None}
        missing_orders = [k for k in range(2, 16) if k not in orders_present]
        if missing_orders:
            missing_exc.append(f"{nm}: harmonics complex_rms missing for orders {missing_orders}")
    if frequency_hz is None:
        missing_exc.append("frequency_hz missing")

    exc_error = exc_raw.get("error")
    if exc_error:
        missing_exc.append(f"source error: {exc_error}")
    exc_status = "AVAILABLE" if not missing_exc else "UNVERIFIED"
    if missing_exc and excitation_currents:
        warnings.append("PLECS excitation is incomplete: " + "; ".join(missing_exc[:6]))

    temperature_c = temp_proj if temp_proj is not None else _first_float(exc_raw, ("temperature_c",))
    temperature_assumed = False
    if temperature_c is None:
        temperature_c = 20.0
        temperature_assumed = True
        warnings.append("temperature_c not provided by project/PLECS result; default 20.0 degC assumed (not measured).")
    operating_condition = {
        "project_id": project.get("id", project.get("name")),
        "case": operating.get("case") if operating else None,
        "v_dc_v": v_dc_proj if v_dc_proj is not None else (48.0 if excitation_currents else None),
        "temperature_c": temperature_c,
        "temperature_assumed_default_20c": temperature_assumed,
        "drive_frequency_hz": frequency_hz if frequency_hz is not None else drive_hz_proj,
        "nominal_drive_hz": drive_hz_proj,
        "load_ohm": load_ohm_proj,
        "condition_text": (
            f"48 V eqA48_5 hot-start near-steady window; T={temperature_c} degC"
            + (" (assumed 20 degC)" if temperature_assumed else "")
            + "; simulation post-processing, not measured"
            if excitation_currents
            else "operating condition incomplete"
        ),
    }
    if not excitation_currents and v_dc_proj is not None:
        operating_condition["v_dc_v"] = v_dc_proj

    plecs_to_maxwell = {
        "status": exc_status,
        "complete": exc_status == "AVAILABLE",
        "missing": missing_exc,
        "source": exc_raw.get("source"),
        "source_kind": exc_raw.get("source_kind"),
        "frequency_hz": frequency_hz,
        "temperature_c": temperature_c,
        "operating_condition": operating_condition,
        "excitation_currents": excitation_currents,
        "required_currents": list(REQUIRED_EXCITATION_CURRENTS),
        "harmonics_orders": "fundamental + 2..15 (complex RMS phasors)",
        "complex_phasor_convention": exc_raw.get("phase_convention")
        or "x(t) ~ dc + sqrt(2) Re[ sum_k X_rms[k] * exp(j*2*pi*k*f0*(t - t_start)) ]; phase_rad = angle(X_rms[k])",
        "units": "SI (A RMS, Hz, rad, degC)",
        "assessment_brief": exc_raw.get("assessment_brief"),
        "limitations": [
            "激励来自现有 PLECS 48 V eqA48_5 热启动 16 周期窗口（或调用方提供结果）的后处理，不是实测。",
            "谐波复相量带限于 1..15 次、256 点/周期重采样网格；15 次以上残差（Vp 可达 RMS 18.21%）未包含。",
            "相位参考为分析窗口起点 t_start；跨源使用前须对齐时间/相位参考。",
            "信号映射（53 列中 7 个独立原始序列）仅部分由数值印证；物理验证 UNVERIFIED。",
        ],
    }

    # ---- Maxwell -> PLECS back-fill ----
    maxwell_to_plecs = _extract_maxwell_backfill(maxwell_result, root_path)
    if maxwell_to_plecs.get("status") == "UNVERIFIED" and maxwell_to_plecs.get("reason"):
        warnings.append(str(maxwell_to_plecs.get("reason")))

    # ---- duplicate accounting ----
    builtin = _builtin_plecs_parameters(root_path)
    duplicate_risk = _build_duplicate_audit(maxwell_to_plecs, builtin)
    if duplicate_risk.get("level") == "HIGH":
        warnings.append(
            "重复计入风险 HIGH：PLECS 已含 Lmag3 / L_ext+Lp3+L_stray / R_wp / R_ws；"
            "Maxwell 提取的 Lm/漏感/绕组电阻必须采用 override 或 loss post-process 替换，禁止直接相加。"
        )

    # ---- joint validation checklist ----
    maxwell_freq = None
    windings = (maxwell_to_plecs.get("parameters") or {}).get("windings") if isinstance(maxwell_to_plecs.get("parameters"), Mapping) else {}
    if isinstance(windings, Mapping):
        for entry in windings.values():
            if isinstance(entry, Mapping) and isinstance(entry.get("frequency_hz"), Mapping):
                f_val = _as_float(entry["frequency_hz"].get("value"))
                if f_val is not None:
                    maxwell_freq = f_val
                    break
    freq_consistent = None
    if frequency_hz is not None and maxwell_freq is not None:
        freq_consistent = abs(maxwell_freq - frequency_hz) / max(abs(frequency_hz), 1e-12) <= 0.05
    temp_maxwell = (maxwell_to_plecs.get("source") or {}).get("verification", {}).get("temperature_c") if isinstance(maxwell_to_plecs.get("source"), Mapping) else None
    temp_consistent = None
    if temp_maxwell is not None and temperature_c is not None:
        temp_consistent = abs(float(temp_maxwell) - float(temperature_c)) <= 1.0
    duplicate_policy_declared = duplicate_risk.get("policy") == "override_or_loss_post_process_never_add"

    jv_checks = [
        {"name": "plecs_excitation_available", "status": "PASS" if exc_status == "AVAILABLE" else "UNVERIFIED",
         "detail": "Ir/Ia/Ib RMS + fundamental + 2..15 complex phasors + frequency" if exc_status == "AVAILABLE" else "; ".join(missing_exc[:4])},
        {"name": "maxwell_backfill_available", "status": "PASS" if maxwell_to_plecs.get("status") == "AVAILABLE" else "UNVERIFIED",
         "detail": f"status={maxwell_to_plecs.get('status')}; missing={maxwell_to_plecs.get('missing')}"},
        {"name": "duplicate_policy_declared", "status": "PASS" if duplicate_policy_declared else "FAIL",
         "detail": "override_or_loss_post_process_never_add"},
        {"name": "frequency_consistency", "status": ("PASS" if freq_consistent else "FAIL") if freq_consistent is not None else "UNVERIFIED",
         "detail": f"PLECS f0={frequency_hz}, Maxwell frequency={maxwell_freq} (5% band)" if freq_consistent is not None else "one side missing frequency"},
        {"name": "temperature_consistency", "status": ("PASS" if temp_consistent else "FAIL") if temp_consistent is not None else "UNVERIFIED",
         "detail": f"PLECS/project T={temperature_c}, Maxwell T={temp_maxwell}" if temp_consistent is not None else "Maxwell temperature missing"},
    ]
    all_core = (
        exc_status == "AVAILABLE"
        and maxwell_to_plecs.get("status") == "AVAILABLE"
        and duplicate_policy_declared
        and freq_consistent is not False
        and temp_consistent is not False
    )
    joint_status = "CONSISTENT_FOR_REVIEW" if all_core else "UNVERIFIED"
    overall_status = "READY_FOR_JOINT_REVIEW" if (exc_status == "AVAILABLE" and maxwell_to_plecs.get("status") == "AVAILABLE") else "UNVERIFIED"

    result = {
        "schema_version": COSIM_SCHEMA,
        "generated_at": _utc_now_iso(),
        "ok": True,
        "status": overall_status,
        "hardware": HARDWARE,
        "read_only": True,
        "live_simulation_executed": False,
        "project": {
            "id": project.get("id", project.get("name")),
            "operating_condition": operating_condition,
            "material": _json_clean(material),
        },
        "plecs_to_maxwell": plecs_to_maxwell,
        "maxwell_to_plecs": maxwell_to_plecs,
        "duplicate_risk": duplicate_risk,
        "joint_validation": {
            "status": joint_status,
            "checks": jv_checks,
            "note": (
                "联合验证仅检查接口完整性、频率/温度一致性与重复计入政策；不验证 Maxwell 求解收敛或 PLECS 收敛/准确性。"
                "任何物理/硬件结论保持 UNVERIFIED / NOT_RELEASED。"
            ),
        },
        "warnings": warnings,
        "limitations": [
            "接口文档与重复计入审计为离线规划/复核用，不是仿真或实测结果。",
            "现有 Maxwell 证据为 via/foil coupon，不是 LLC 变压器 Lm/漏感/绕组 R_ac 提取；缺数据保持 UNVERIFIED。",
            "硬件 NOT_RELEASED。",
        ],
    }
    return _json_clean(result)


# ---------------------------------------------------------------------------
# Steady-window run planning (PLANNED only)
# ---------------------------------------------------------------------------


def _alloc_time_points(start_s: float, end_s: float, n_points: int) -> list[float]:
    if n_points < 2:
        raise ValueError("output_times_count must be >= 2")
    if not (math.isfinite(start_s) and math.isfinite(end_s)) or start_s >= end_s:
        raise ValueError("window start_s must be < end_s")
    step = (end_s - start_s) / float(n_points - 1)
    pts = [start_s + i * step for i in range(n_points - 1)]
    pts.append(end_s)
    return pts


def plan_steady_window_run(
    project: Mapping[str, Any] | None = None,
    target_cycles: int = TASK_TOTAL_CYCLES,
    *,
    cycles_per_window: int = TASK_CYCLES_PER_WINDOW,
    window_start_s: float = 0.0008,
    window_end_s: float = 0.0012,
    dt_s: float = 2.0e-8,
    duration_s: float = HOT_DURATION_S,
    nominal_frequency_hz: float = HOT_NOMINAL_FREQUENCY_HZ,
    solver_timeout_s: float | None = None,
    rpc_timeout_s: float | None = None,
    root: str | os.PathLike[str] | None = None,
    model_path: str | os.PathLike[str] | None = None,
    seed_path: str | os.PathLike[str] | None = None,
    temp_root: str | os.PathLike[str] | None = None,
    case: str = "eqA48_5",
    expected_model_sha256: str | None = None,
    expected_seed_sha256: str | None = None,
) -> dict[str, Any]:
    """Generate a PLANNED hot-start 20+20 steady-window run specification (executed=False)."""
    if project is not None and not isinstance(project, Mapping):
        raise ValueError(f"project must be a mapping/dict or None (got {type(project).__name__})")
    tc = _as_int(target_cycles)
    if tc is None or tc < 2 or tc > 1000:
        raise ValueError(f"target_cycles must be an integer in 2..1000 (got {target_cycles!r})")
    if tc % 2 != 0:
        raise ValueError(f"target_cycles must be even (two equal windows; got {tc})")
    cpw = _as_int(cycles_per_window)
    if cpw is None or cpw * 2 != tc:
        cpw = tc // 2
    # validate numbers
    start_s = _as_float(window_start_s)
    end_s = _as_float(window_end_s)
    dt_val = _as_float(dt_s)
    dur_val = _as_float(duration_s)
    f_nom = _as_float(nominal_frequency_hz)
    if start_s is None or end_s is None or dt_val is None or dur_val is None or f_nom is None:
        raise ValueError("window_start_s, window_end_s, dt_s, duration_s, nominal_frequency_hz must be finite")
    if dt_val <= 0 or f_nom <= 0 or dur_val <= 0:
        raise ValueError("dt_s, duration_s and nominal_frequency_hz must be > 0")
    if not (0.0 <= start_s < end_s <= dur_val + 1e-15):
        raise ValueError(f"window [{start_s}, {end_s}] must satisfy 0 <= start < end <= duration_s ({dur_val})")
    if end_s > dur_val:
        end_s = dur_val
    ratio = (end_s - start_s) / dt_val
    n_points = int(round(ratio)) + 1
    if n_points < 2 or abs(ratio - round(ratio)) > 1e-6 * max(1.0, abs(ratio)):
        raise ValueError(
            f"window duration {(end_s - start_s)!r} s is not an integer multiple of dt_s={dt_val!r} s"
        )
    span = end_s - start_s
    period = 1.0 / f_nom
    expected_cycles = span / period
    expected_complete = int(math.floor(expected_cycles + 1e-9))
    min_guaranteed = int(math.floor(expected_cycles - 1.0 + 1e-9))
    required_span = (tc + 1) * period  # guarantees >= tc complete cycles regardless of phase
    if min_guaranteed < tc:
        raise ValueError(
            f"window span {span * 1e6:.2f} us yields only >= {max(0, min_guaranteed)} complete cycles at {f_nom:.1f} Hz; "
            f"target_cycles={tc} needs span >= {required_span * 1e6:.2f} us (worst-case phase) "
            f"(expected ~{expected_complete})"
        )

    root_path = Path(root).resolve() if root is not None else PROJECT_ROOT
    # project/campaign defaults
    campaign: Mapping[str, Any] = {}
    campaign_path = root_path / CAMPAIGN_REL
    if isinstance(project, Mapping) and project:
        campaign = project
    else:
        loaded, _err = _read_json_safe(campaign_path)
        if isinstance(loaded, Mapping):
            campaign = loaded
    plecs_proj = campaign.get("plecs") if isinstance(campaign.get("plecs"), Mapping) else {}
    proj_timeout = _first_float(plecs_proj, ("timeout_s", "simulate_timeout_s"))
    proj_drive_hz = _first_float(plecs_proj, ("drive_hz",))
    default_solver_timeout = 180.0
    resolved_solver_timeout = _as_float(solver_timeout_s)
    if resolved_solver_timeout is None:
        resolved_solver_timeout = proj_timeout if proj_timeout is not None else default_solver_timeout
    if resolved_solver_timeout <= 0:
        raise ValueError(f"solver_timeout_s must be > 0 (got {resolved_solver_timeout!r})")
    resolved_rpc_timeout = _as_float(rpc_timeout_s)
    if resolved_rpc_timeout is None:
        resolved_rpc_timeout = max(project_rpc_default := 195.0, resolved_solver_timeout + 15.0)
    if resolved_rpc_timeout <= 0:
        raise ValueError(f"rpc_timeout_s must be > 0 (got {resolved_rpc_timeout!r})")
    load_close_timeout = 5.0

    exp_model = expected_model_sha256 or EXPECTED_MODEL_SHA256
    exp_seed = expected_seed_sha256 or EXPECTED_SEED_SHA256
    model, seed = _resolve_model_and_seed(
        model_path if model_path is not None else None,
        seed_path if seed_path is not None else None,
    )
    model_info = _inspect_model_source(model, exp_model)
    seed_info = _inspect_seed_source(seed, exp_seed, case=case)
    temp_root_path = _resolve_temp_root(temp_root)

    blocking: list[str] = []
    if not model_info["exists"]:
        blocking.append(f"source_model_missing: {model_info.get('path')} ({model_info.get('error')})")
    elif not model_info["matches_expected"]:
        blocking.append(
            f"source_model_sha256_mismatch: actual={model_info.get('sha256')} expected={exp_model}"
        )
    if not seed_info["exists"]:
        blocking.append(f"seed_missing: {seed_info.get('path')} ({seed_info.get('error')})")
    elif not seed_info["matches_expected"]:
        blocking.append(
            f"seed_sha256_mismatch: actual={seed_info.get('sha256')} expected={exp_seed}"
        )
    if seed_info["exists"] and seed_info["readable"]:
        if not seed_info["case_found"]:
            blocking.append(f"seed_case_not_found: {case}")
        else:
            params = seed_info.get("case_params") if isinstance(seed_info.get("case_params"), Mapping) else {}
            if seed_info.get("case_duration_ms") != 1.2:
                blocking.append(f"seed_case_duration_mismatch: {seed_info.get('case_duration_ms')} (expected 1.2 ms)")
            if params.get("V_DC") != 48 or params.get("labHot") != 1 or params.get("Ctl") != 0:
                blocking.append(
                    f"seed_case_condition_mismatch: V_DC={params.get('V_DC')}, labHot={params.get('labHot')}, Ctl={params.get('Ctl')} "
                    "(expected 48, 1, 0)"
                )
            if seed_info.get("seed_model_sha256") != model_info.get("sha256") and model_info.get("sha256"):
                blocking.append(
                    f"seed_model_sha_mismatch: seed.model={seed_info.get('seed_model_sha256')} source={model_info.get('sha256')}"
                )

    # alternatives
    def _window_alt(label: str, start: float, end: float) -> dict[str, Any]:
        r = (end - start) / dt_val
        n = int(round(r)) + 1 if abs(r - round(r)) <= 1e-6 else None
        exp_c = (end - start) / period
        return {
            "label": label,
            "start_s": start,
            "end_s": end,
            "span_us": (end - start) * 1e6,
            "output_times_count": n,
            "expected_complete_cycles_nominal": int(math.floor(exp_c + 1e-9)),
            "min_guaranteed_complete_cycles": max(0, int(math.floor(exp_c - 1.0 + 1e-9))),
        }

    alternatives = [
        _window_alt("default_0p8_to_1p2ms", 0.0008, 0.0012),
        _window_alt("wider_0p76_to_1p2ms", 0.00076, 0.0012),
        _window_alt("compact_41_periods_1p2ms", 0.0012 - required_span, 0.0012),
    ]

    baseline_points = HOT_BASELINE_OUTPUT_POINTS
    point_ratio = n_points / float(baseline_points)
    extra_rows = n_points - baseline_points
    # Planning bracket only: same 1.2 ms simulated duration; baseline simulate 29.884 s;
    # larger output payload adds serialization/save overhead, not simulated-time cost.
    sim_low = HOT_BASELINE_SIMULATE_S
    sim_high = HOT_BASELINE_SIMULATE_S * 1.5
    wall_low = sim_low + 1.2
    wall_high = sim_high + 2.5
    estimated_cost = {
        "basis": "recorded 48 V eqA48_5 hot-start: 1.2 ms simulation, 12001 OutputTimes 0.00096-0.0012 s, simulate 29.884 s, load+close 1.2 s",
        "baseline_simulate_s": HOT_BASELINE_SIMULATE_S,
        "baseline_output_points": baseline_points,
        "planned_output_points": n_points,
        "output_point_ratio": point_ratio,
        "extra_output_rows": extra_rows,
        "simulate_s_estimate_range": [sim_low, sim_high],
        "wall_s_estimate_range": [wall_low, wall_high],
        "estimate_note": (
            "规模估算区间（非承诺）：仿真物理时长仍为 1.2 ms，预计 simulate 与基线 29.884 s 同量级，"
            "输出行数增加约 67% 主要用于 XML-RPC 序列化/保存；上界按 +50% 规划。"
        ),
        "timeout_solver_s": resolved_solver_timeout,
        "timeout_rpc_socket_s": resolved_rpc_timeout,
        "timeout_note": "SolverOpts.Timeout 为 PLECS 侧上限，RPC socket 超时 = solver + 15 s 余量；单次尝试，不自动重试/不升级超时。",
        "estimated_rpc_response_points_values": n_points * 53,
        "rpc_response_size_note": "Plain XML-RPC 返回约 106 万数值；适配器/local client 响应上限 64 MB，实际序列化大小未测，运行时需核对。",
    }

    seed_params = dict(seed_info["case_params"]) if isinstance(seed_info.get("case_params"), Mapping) else {}
    v_dc = _as_float(seed_params.get("V_DC")) if seed_params else 48.0
    if v_dc is None:
        v_dc = 48.0

    output_times_hash = _sha256_bytes(
        json.dumps({"start_s": start_s, "end_s": end_s, "count": n_points, "dt_s": dt_val}, sort_keys=True).encode()
    )
    plan: dict[str, Any] = {
        "schema_version": PLAN_SCHEMA,
        "generated_at": _utc_now_iso(),
        "hardware": HARDWARE,
        "status": "PLANNED" if not blocking else "PLANNED_BLOCKED",
        "executed": False,
        "rpc_called": False,
        "live_simulation_executed": False,
        "model_modified": False,
        "requires_parent_authorization_for_live": True,
        "objective": (
            f"48 V eqA48_5 hot-start 1.2 ms single simulation with OutputTimes covering {start_s * 1e3:g}-{end_s * 1e3:g} ms "
            f"({n_points} points at {dt_val * 1e9:g} ns), about {expected_complete} complete cycles, to evaluate the task-book "
            f"{cpw}+{cpw} (two consecutive {cpw}-cycle windows, {tc} cycles total) steady-state criterion"
        ),
        "target_cycles": tc,
        "cycles_per_window": cpw,
        "task_20plus20": {
            "required_cycles": tc,
            "cycles_per_window": cpw,
            "required_cycle_span_us": tc * period * 1e6,
            "required_span_worst_case_phase_us": required_span * 1e6,
            "planned_span_us": span * 1e6,
            "expected_complete_cycles_nominal": expected_complete,
            "min_guaranteed_complete_cycles": min_guaranteed,
            "margin_cycles_over_target": min_guaranteed - tc,
            "nominal_frequency_hz": f_nom,
            "nominal_period_us": period * 1e6,
            "criterion": "two consecutive non-overlapping 20-cycle windows; means and winding-current RMS relative change <1%",
            "satisfied_now": False,
            "current_status": "UNVERIFIED",
        },
        "case": case,
        "operating": {
            "case": case,
            "v_dc_v": v_dc,
            "lab_hot": 1,
            "ctl": 0,
            "pdel_s": _as_float(seed_params.get("Pdel")) if seed_params else None,
            "bus_td": _as_float(seed_params.get("Bus_Td")) if seed_params else None,
            "duration_ms": 1.2,
            "duration_s": dur_val,
            "temperature_c": _first_float((campaign.get("material") or {}) if isinstance(campaign.get("material"), Mapping) else {}, ("temperature_c",)),
            "drive_hz_nominal": proj_drive_hz if proj_drive_hz is not None else 125000.0,
            "measurement_frequency_hz_reference": f_nom,
            "condition_note": "热启动近稳态工况（labHot=1, Pdel=0, Bus_Td=-1, Ctl=0）；不是冷启动、不是实测。",
        },
        "source_model": {
            "path": model_info.get("path"),
            "exists": model_info.get("exists"),
            "readable": model_info.get("readable"),
            "size_bytes": model_info.get("size_bytes"),
            "sha256": model_info.get("sha256"),
            "sha256_expected": exp_model,
            "matches_expected": model_info.get("matches_expected"),
            "header_name": model_info.get("header_name"),
            "header_time_span_s": model_info.get("header_time_span_s"),
            "read_only": True,
            "never_modified": True,
        },
        "seed": {
            "path": seed_info.get("path"),
            "exists": seed_info.get("exists"),
            "sha256": seed_info.get("sha256"),
            "sha256_expected": exp_seed,
            "matches_expected": seed_info.get("matches_expected"),
            "case": case,
            "duration_ms": seed_info.get("case_duration_ms"),
            "model_sha256": seed_info.get("seed_model_sha256"),
            "params": seed_params,
        },
        "window": {
            "start_s": start_s,
            "end_s": end_s,
            "duration_s": span,
            "dt_s": dt_val,
            "output_times_count": n_points,
            "output_times_option": "specified",
            "output_format": "Plain",
            "time_span_s": dur_val,
            "output_times_spec": f"linspace({start_s}, {end_s}, {n_points}) inclusive endpoints; step {dt_val} s",
            "output_times_selection_sha256": output_times_hash,
            "previous_hot_window": [HOT_DURATION_S - HOT_LAST_WINDOW_S, HOT_DURATION_S, HOT_BASELINE_OUTPUT_POINTS],
            "expected_complete_cycles_nominal": expected_complete,
            "min_guaranteed_complete_cycles": min_guaranteed,
            "native_dt_allows_256_per_cycle": (period / dt_val) >= 256.0,
            "native_samples_per_cycle_nominal": period / dt_val,
            "alternatives": alternatives,
        },
        "simulate": {
            "plecs_timeout_s": resolved_solver_timeout,
            "rpc_timeout_s": resolved_rpc_timeout,
            "load_close_timeout_s": load_close_timeout,
            "output_format": "Plain",
            "time_span_s": dur_val,
            "model_vars": seed_params,
            "solver_opts": {
                "Timeout": resolved_solver_timeout,
                "TimeSpan": dur_val,
                "OutputTimesOption": "specified",
                "OutputTimes_count": n_points,
                "OutputTimes_range_s": [start_s, end_s],
            },
            "simulate_calls_planned": 1,
            "retry_policy": "no automatic retry on timeout/fault; any retry requires a new authorization and a new plan",
            "host": DEFAULT_HOST,
            "port": DEFAULT_PORT,
        },
        "waveform": {"signal_count": 53, "time_count": n_points, "shape": [n_points, 53], "values_orientation_expected": "rows_time_by_signal"},
        "estimated_cost": estimated_cost,
        "temp_copy": {
            "mode": "unique_renamed_copy",
            "name_pattern": "PM020_STEADY_<12hex>",
            "only_top_level_Name_header_changed": True,
            "source_never_modified": True,
            "temp_root": str(temp_root_path),
            "verify_restored_sha256_equals_source": True,
            "cleanup": "always delete temp directory after run; cleanup_manifest.json records relative path, size_bytes, sha256 of each deleted file",
        },
        "failure_retention": {
            "keep_out_dir_records": True,
            "records": ["result.json", "rpc.json", "run.log", "wave.npz (only if a valid waveform was returned)", "cleanup_manifest.json"],
            "on_failure": "保留真实错误/故障码/耗时与清理清单；不伪造波形、不自动重试、不升级超时。",
        },
        "acceptance_gates": {
            "rpc_calls": ["plecs.load", "plecs.simulate", "plecs.close"],
            "rpc_call_order_strict": True,
            "rpc_status_required": "VERIFIED_LIVE",
            "simulate_calls_max": 1,
            "original_model_sha_unchanged_before_after": True,
            "temp_copy_only_name_changed": True,
            "waveform_shape": [n_points, 53],
            "waveform_all_finite": True,
            "time_first_s": start_s,
            "time_last_s": end_s,
            "time_uniform_dt_s": dt_val,
            "time_tolerance_s": 1e-12,
            "min_available_complete_cycles": tc,
            "task_20plus20_status_must_be": "PASS",
            "max_mean_change_pct_lt": 1.0,
            "max_winding_rms_change_pct_lt": 1.0,
            "max_half_window_drift_pct_lt": 1.0,
            "kcl_fraction_max": _as_float((campaign.get("limits") or {}).get("kcl_fraction")) if isinstance(campaign.get("limits"), Mapping) else 0.02,
            "temp_cleanup_manifest_complete": True,
            "on_pass_status": "PASS_20PLUS20_HOT_START_NUMERICS_ONLY",
            "on_pass_claims": [
                "48 V eqA48_5 hot-start window numerically satisfies two consecutive 20-cycle windows with mean/winding-RMS change <1%",
            ],
            "on_pass_non_claims": [
                "cold start (labHot=0) remains UNVERIFIED",
                "long-term thermal steady state / full 0-0.475 s window / solver tolerance convergence remain UNVERIFIED",
                "partial loss budget only; 1.2158 W residual is not measured loss",
                "hardware NOT_RELEASED",
            ],
            "on_fail_status": "FAILED_ACCEPTANCE_OR_WAVEFORM",
        },
        "safety": {
            "default_allow_live": False,
            "requires_parent_or_user_authorization": True,
            "never_start_stop_kill_plecs": True,
            "never_write_registry_or_preferences": True,
            "never_modify_original_model": True,
            "single_continuous_simulate_only": True,
            "rpc_loopback_only": True,
            "temp_copy_unique_name": True,
            "cleanup_temp_always": True,
            "subagent_prohibited_from_live_run": True,
        },
        "blocking_issues": blocking,
    }
    core = {k: v for k, v in plan.items() if k not in ("generated_at", "plan_hash")}
    plan["plan_hash"] = _sha256_bytes(json.dumps(_json_clean(core), sort_keys=True, ensure_ascii=False, allow_nan=False).encode("utf-8"))
    return _json_clean(plan)


# ---------------------------------------------------------------------------
# Hot-start window runner (dry-run default; live only with allow_live=True)
# ---------------------------------------------------------------------------


def _validate_run_spec(spec: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(spec, Mapping):
        raise ValueError("spec must be a mapping/dict")
    errors: list[str] = []
    source = spec.get("source_model") if isinstance(spec.get("source_model"), Mapping) else {}
    seed = spec.get("seed") if isinstance(spec.get("seed"), Mapping) else {}
    window = spec.get("window") if isinstance(spec.get("window"), Mapping) else {}
    simulate = spec.get("simulate") if isinstance(spec.get("simulate"), Mapping) else {}
    operating = spec.get("operating") if isinstance(spec.get("operating"), Mapping) else {}
    waveform = spec.get("waveform") if isinstance(spec.get("waveform"), Mapping) else {}
    if not source.get("path"):
        errors.append("source_model.path missing")
    exp_sha = source.get("sha256_expected") or source.get("sha256")
    if not isinstance(exp_sha, str) or len(exp_sha) != 64:
        errors.append("source_model.sha256_expected missing/invalid")
    if not seed.get("path"):
        errors.append("seed.path missing")
    seed_sha = seed.get("sha256_expected") or seed.get("sha256")
    if not isinstance(seed_sha, str) or len(seed_sha) != 64:
        errors.append("seed.sha256_expected missing/invalid")
    start_s = _as_float(window.get("start_s"))
    end_s = _as_float(window.get("end_s"))
    dt_val = _as_float(window.get("dt_s"))
    n_points = _as_int(window.get("output_times_count"))
    if start_s is None or end_s is None or dt_val is None or n_points is None:
        errors.append("window start_s/end_s/dt_s/output_times_count missing")
    else:
        if not (0 <= start_s < end_s):
            errors.append("window start_s must be < end_s and >= 0")
        if dt_val <= 0 or n_points < 2:
            errors.append("window dt_s must be > 0 and output_times_count >= 2")
        elif abs((end_s - start_s) / dt_val - (n_points - 1)) > 1e-4:
            errors.append("window output_times_count inconsistent with (end_s-start_s)/dt_s")
    timeout = _as_float(simulate.get("plecs_timeout_s"))
    rpc_timeout = _as_float(simulate.get("rpc_timeout_s"))
    if timeout is None or timeout <= 0:
        errors.append("simulate.plecs_timeout_s must be > 0")
    if rpc_timeout is None or rpc_timeout <= 0:
        errors.append("simulate.rpc_timeout_s must be > 0")
    duration_s = _as_float(simulate.get("time_span_s")) or _as_float(operating.get("duration_s")) or HOT_DURATION_S
    if duration_s <= 0 or (end_s is not None and end_s > duration_s + 1e-15):
        errors.append("simulate.time_span_s must be > 0 and cover window end_s")
    if not isinstance(simulate.get("model_vars", seed.get("params")), Mapping):
        errors.append("simulate.model_vars / seed.params must be a mapping")
    params = simulate.get("model_vars") if isinstance(simulate.get("model_vars"), Mapping) else seed.get("params")
    if not isinstance(params, Mapping) or not params:
        errors.append("seed params / model_vars are empty")
    signal_count = _as_int(waveform.get("signal_count")) or 53
    if signal_count < 1:
        errors.append("waveform.signal_count invalid")
    case = operating.get("case") or seed.get("case") or "eqA48_5"
    v_dc = _as_float(operating.get("v_dc_v")) or _as_float(params.get("V_DC") if isinstance(params, Mapping) else None)
    if v_dc != 48:
        errors.append(f"operating v_dc_v must be 48 for eqA48_5 (got {v_dc})")
    if isinstance(params, Mapping):
        if params.get("labHot") != 1 or params.get("Ctl") != 0:
            errors.append(f"seed params must have labHot=1, Ctl=0 (got {params.get('labHot')}, {params.get('Ctl')})")
    if errors:
        raise ValueError("invalid run spec: " + "; ".join(errors))
    return {
        "source_path": str(source["path"]),
        "source_sha": exp_sha,
        "seed_path": str(seed["path"]),
        "seed_sha": seed_sha,
        "start_s": float(start_s),  # type: ignore[arg-type]
        "end_s": float(end_s),  # type: ignore[arg-type]
        "dt_s": float(dt_val),  # type: ignore[arg-type]
        "n_points": int(n_points),  # type: ignore[arg-type]
        "timeout_s": float(timeout),  # type: ignore[arg-type]
        "rpc_timeout_s": float(rpc_timeout),  # type: ignore[arg-type]
        "duration_s": float(duration_s),
        "params": dict(params),
        "signal_count": int(signal_count),
        "case": str(case),
        "v_dc": float(v_dc),
        "target_cycles": _as_int(spec.get("target_cycles")) or TASK_TOTAL_CYCLES,
        "cycles_per_window": _as_int(spec.get("cycles_per_window")) or TASK_CYCLES_PER_WINDOW,
        "temp_root": str((spec.get("temp_copy") or {}).get("temp_root")) if isinstance(spec.get("temp_copy"), Mapping) else None,
        "plan_hash": spec.get("plan_hash"),
    }


def _rename_model_top_level(source_bytes: bytes, new_name: str) -> tuple[bytes, dict[str, Any]]:
    """Rewrite only the top-level ``Name "..."`` line inside the Plecs { ... } header."""
    if not isinstance(new_name, str) or not new_name.strip() or any(ch in new_name for ch in '"\r\n'):
        raise ValueError(f"invalid temp model name: {new_name!r}")
    text = source_bytes.decode("utf-8")
    lines = text.splitlines(keepends=True)
    in_header = False
    for idx, raw in enumerate(lines):
        body = raw.rstrip("\r\n")
        ending = raw[len(body):]
        candidate = body.lstrip("\ufeff")
        stripped = candidate.strip()
        if not in_header:
            if re.match(r"^Plecs\s*\{", stripped):
                in_header = True
            continue
        match = re.match(r'^(\s*)Name(\s+)"([^"]*)"(\s*)$', candidate)
        if match:
            old_name = match.group(3)
            lines[idx] = f'{match.group(1)}Name{match.group(2)}"{new_name}"{match.group(4)}{ending}'
            return "".join(lines).encode("utf-8"), {
                "replaced_line": idx + 1,
                "source_model_name": old_name,
                "temp_model_name": new_name,
                "only_name_header_changed": True,
            }
        if stripped == "}":
            break
    raise ValueError("top-level Name field not found inside Plecs { ... } header")


def _temp_cleanup(temp_dir: Path | None, copy_info: Mapping[str, Any] | None,
                  preserve_reason: str | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {
        "temp_dir": str(temp_dir) if temp_dir is not None else None,
        "existed": False,
        "removed": False,
        "files": [],
        "total_bytes": 0,
        "note": "Only the verified renamed model is eligible for removal after the session has closed.",
    }
    if temp_dir is None or not temp_dir.exists():
        return out
    out["existed"] = True
    try:
        if not copy_info or temp_dir.is_symlink() or temp_dir.resolve() != temp_dir:
            return dict(out, retained_reason="Temporary model ownership unresolved")
        model = Path(copy_info["target_copy"])
        if (model.parent != temp_dir or model.is_symlink() or model.resolve() != model
                or not model.is_file() or model.name != copy_info["temp_model_name"] + ".plecs"):
            return dict(out, retained_reason="Temporary model path changed")
        actual = _sha256_file(model)
        out["total_bytes"] = model.stat().st_size
        out["files"].append({"relative_path": model.name, "size_bytes": out["total_bytes"], "sha256": actual})
        if preserve_reason:
            return dict(out, retained_reason=preserve_reason)
        if actual != copy_info["copy_sha256"] or any(entry != model for entry in temp_dir.iterdir()):
            return dict(out, retained_reason="Model bytes or directory contents changed")
        model.unlink()
        temp_dir.rmdir()
        out["removed"] = not temp_dir.exists()
    except Exception as exc:
        out["error"] = _short_error(exc)
        out["removed"] = not temp_dir.exists()
    return out


def _default_rpc_call(method: str, params: Sequence[Any], **kwargs: Any) -> dict[str, Any]:
    return plecs_adapter.call_plecs_rpc(method, params, **kwargs)


def _default_sim_rpc_call(method: str, params: Sequence[Any], **kwargs: Any) -> dict[str, Any]:
    """Bounded simulate call: reuse run_plecs_llc_sim._local_bounded_rpc_call when available."""
    script_path = PROJECT_ROOT / "scripts" / "run_plecs_llc_sim.py"
    local_call = None
    if script_path.is_file():
        try:
            spec = importlib.util.spec_from_file_location("_pmdos_run_plecs_llc_sim", script_path)
            if spec is not None and spec.loader is not None:
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                local_call = getattr(module, "_local_bounded_rpc_call", None)
        except Exception:
            pass
    # Once dispatch starts, a timeout leaves the solver's state uncertain.
    # Retrying the same request in the fallback adapter would submit it twice.
    if callable(local_call):
        return local_call(method, params, **kwargs)
    # fallback: adapter clamps timeout to 5 s (documented boundary)
    kwargs_fallback = {k: v for k, v in kwargs.items() if k != "max_timeout_s"}
    return plecs_adapter.call_plecs_rpc(method, params, **kwargs_fallback)


def _safe_result_brief(raw: Any, limit: int = 1200) -> Any:
    if not isinstance(raw, Mapping):
        return None
    brief = {k: v for k, v in raw.items() if k in ("Time", "Values")}
    if brief:
        out: dict[str, Any] = {}
        for key in ("Time", "Values"):
            val = raw.get(key)
            try:
                if isinstance(val, (list, tuple)):
                    out[key] = {"type": type(val).__name__, "len": len(val), "nested_len": len(val[0]) if val and isinstance(val[0], (list, tuple)) else None}
                else:
                    out[key] = f"<{type(val).__name__}>"
            except Exception:
                out[key] = "<uninspectable>"
        return out
    text = json.dumps(_json_clean(raw), ensure_ascii=False)
    return json.loads(text) if len(text) <= limit else {"truncated": True, "chars": len(text), "preview": text[:limit]}


def _run_log_append(path: Path, line: str) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8", newline="\n") as handle:
            handle.write(line.rstrip("\n") + "\n")
    except Exception:
        pass


class _LiveExit(Exception):
    """Internal control-flow signal: leave the live try-block so finally finalizes records."""


def run_hot_start_window(
    spec: Mapping[str, Any],
    out_dir: str | os.PathLike[str],
    allow_live: bool = False,
    *,
    rpc_call: Callable[..., dict[str, Any]] | None = None,
    sim_rpc_call: Callable[..., dict[str, Any]] | None = None,
    port_checker: Callable[[], Mapping[str, Any]] | None = None,
    temp_root: str | os.PathLike[str] | None = None,
    model_path: str | os.PathLike[str] | None = None,
    seed_path: str | os.PathLike[str] | None = None,
    run_id: str | None = None,
) -> dict[str, Any]:
    """Dry-run by default; only allow_live=True (parent-authorized) touches the RPC adapter."""
    if not isinstance(allow_live, bool):
        raise ValueError(f"allow_live must be a bool (got {type(allow_live).__name__})")
    if out_dir is None or (isinstance(out_dir, str) and not out_dir.strip()):
        raise ValueError("out_dir must be a non-empty path")
    out_path = Path(out_dir)
    validated = _validate_run_spec(spec)
    rid = run_id or f"{_compact_utc()}_{uuid.uuid4().hex[:8]}"
    if not isinstance(rid, str) or not re.fullmatch(r"[\w .-]{1,96}", rid):
        raise ValueError("run_id must be a single valid file name component of at most 96 characters")
    plan_hash = validated.get("plan_hash") or _sha256_bytes(
        json.dumps(_json_clean(dict(spec)), sort_keys=True, ensure_ascii=False, allow_nan=False).encode("utf-8")
    )
    started = _utc_now_iso()
    base: dict[str, Any] = {
        "schema_version": RUN_SCHEMA,
        "run_id": rid,
        "generated_at": started,
        "hardware": HARDWARE,
        "status": None,
        "executed": False,
        "rpc_called": False,
        "live_simulation_executed": False,
        "allow_live": bool(allow_live),
        "plan_hash": plan_hash,
        "out_dir": str(out_path),
        "spec_summary": {
            "case": validated["case"],
            "v_dc_v": validated["v_dc"],
            "duration_s": validated["duration_s"],
            "window_start_s": validated["start_s"],
            "window_end_s": validated["end_s"],
            "dt_s": validated["dt_s"],
            "output_times_count": validated["n_points"],
            "target_cycles": validated["target_cycles"],
            "cycles_per_window": validated["cycles_per_window"],
            "plecs_timeout_s": validated["timeout_s"],
            "rpc_timeout_s": validated["rpc_timeout_s"],
            "signal_count": validated["signal_count"],
        },
        "timestamps_utc": {"started": started, "finished": None, "elapsed_s": None},
        "source_model": {
            "path": validated["source_path"],
            "sha256_expected": validated["source_sha"],
            "sha256_before": None,
            "sha256_after": None,
            "original_unchanged": None,
        },
        "seed": {"path": validated["seed_path"], "sha256_expected": validated["seed_sha"], "sha256_actual": None},
        "temp_copy": None,
        "calls": [],
        "waveform": None,
        "assessment": None,
        "acceptance": None,
        "cleanup": None,
        "blocked_reason": None,
        "failure_code": None,
        "errors": [],
        "output_files": [],
        "safety": {
            "dry_run_default": True,
            "single_simulate_call_max": 1,
            "no_process_start_stop_kill": True,
            "no_registry_preferences_write": True,
            "original_model_never_written": True,
            "note": "子代理禁止执行 allow_live=True；真实运行必须由主控/用户授权后调用。",
        },
    }

    if not allow_live:
        base["status"] = "PLANNED_DRY_RUN"
        base["dry_run"] = True
        base["dry_run_note"] = (
            "默认 dry-run：已校验运行规格与 plan_hash；未调用任何 RPC 适配器、未探测端口、未创建 out_dir、未写任何文件、"
            "未触碰 PLECS/模型。传入 allow_live=True（需主控授权）才会执行单次受控运行。"
        )
        base["would_call"] = [
            {"order": 1, "method": "plecs.load", "target": "unique renamed temp copy"},
            {"order": 2, "method": "plecs.simulate", "model": "unique temp name", "output_times_count": validated["n_points"]},
            {"order": 3, "method": "plecs.close", "model": "unique temp name"},
        ]
        base["would_write"] = ["result.json", "rpc.json", "run.log", "PM020_STEADY_*.plecs",
                               "wave.npz (if valid waveform)", "cleanup_manifest.json"]
        base["timestamps_utc"]["finished"] = _utc_now_iso()
        base["timestamps_utc"]["elapsed_s"] = 0.0
        _dry_result = _json_clean(base)
        return _dry_result  # DRY_RUN_RETURN

    # ---------------- live path (parent-authorized only) ----------------
    start_perf = time.monotonic()
    rpc_log: dict[str, Any] = {
        "schema_version": "studio_plecs_hot_window_rpc_v1",
        "run_id": rid,
        "plan_hash": plan_hash,
        "calls": [],
        "options_summary": None,
        "created_at": started,
    }
    temp_dir: Path | None = None
    model_name: str | None = None
    load_ok = False
    close_ok = False
    pending_path: Path | None = None
    claim_bytes = b""
    native_rpc = rpc_call is None or sim_rpc_call is None
    source_bytes: bytes | None = None

    def _finish(status: str, failure_code: str | None = None, blocked_reason: str | None = None) -> None:
        base["status"] = status
        base["failure_code"] = failure_code
        base["blocked_reason"] = blocked_reason
        base["timestamps_utc"]["finished"] = _utc_now_iso()
        base["timestamps_utc"]["elapsed_s"] = round(max(0.0, time.monotonic() - start_perf), 4)

    def _persist() -> None:
        _write_text_atomic(out_path / "rpc.json", _json_dumps(rpc_log, indent=2) + "\n")
        _write_text_atomic(out_path / "cleanup_manifest.json", _json_dumps(base.get("cleanup") or {}, indent=2) + "\n")
        _write_text_atomic(out_path / "result.json", _json_dumps(base, indent=2) + "\n")

    # Claim the directory before entering the persistence block. A rejected
    # retry must never replace the first writer's result or its RPC evidence.
    log_path = out_path / "run.log"
    evidence = ("result.json", "rpc.json", "wave.npz", "assessment.json", "cleanup_manifest.json", "pending.json")
    try:
        out_path.mkdir(parents=True, exist_ok=True)
        if any((out_path / name).exists() for name in evidence):
            raise FileExistsError(str(out_path))
        log_path.touch(exist_ok=False)
    except FileExistsError:
        _finish("BLOCKED", "BLOCKED_OUT_DIR_NOT_FRESH", f"Existing run files in {out_path}; choose a fresh out_dir")
        return _json_clean(base)
    except OSError as exc:
        _finish("BLOCKED", "BLOCKED_OUTPUT_DIRECTORY", _short_error(exc))
        return _json_clean(base)

    try:
        _run_log_append(log_path, f"[{_utc_now_iso()}] run {rid} allow_live=True plan_hash={plan_hash}")

        # gate 1: model source
        src_path = Path(model_path) if model_path is not None else Path(validated["source_path"])
        if not src_path.is_file():
            _finish("BLOCKED", "BLOCKED_MODEL_NOT_FOUND", f"source model not found: {src_path}")
            base["errors"].append({"stage": "gate_model", "type": "FileNotFoundError", "message": str(src_path)})
            raise _LiveExit()
        source_bytes = src_path.read_bytes()
        src_sha = _sha256_bytes(source_bytes)
        base["source_model"]["sha256_before"] = src_sha
        if src_sha != validated["source_sha"]:
            _finish(
                "BLOCKED",
                "BLOCKED_MODEL_SHA_MISMATCH",
                f"source model SHA-256 mismatch: actual={src_sha} expected={validated['source_sha']}",
            )
            base["errors"].append({"stage": "gate_model", "type": "SHA256Mismatch", "message": base["blocked_reason"]})
            raise _LiveExit()

        # gate 2: seed
        seed_file = Path(seed_path) if seed_path is not None else Path(validated["seed_path"])
        seed_data, seed_err = _read_json_safe(seed_file)
        if not isinstance(seed_data, Mapping):
            _finish("BLOCKED", "BLOCKED_SEED_NOT_FOUND", f"seed file missing/unreadable: {seed_file} ({seed_err})")
            base["errors"].append({"stage": "gate_seed", "type": "SeedUnreadable", "message": base["blocked_reason"]})
            raise _LiveExit()
        seed_sha = _sha256_file(seed_file)
        base["seed"]["sha256_actual"] = seed_sha
        if seed_sha != validated["seed_sha"]:
            _finish("BLOCKED", "BLOCKED_SEED_SHA_MISMATCH", f"seed SHA-256 mismatch: actual={seed_sha} expected={validated['seed_sha']}")
            raise _LiveExit()
        if seed_data.get("model") != src_sha:
            _finish("BLOCKED", "BLOCKED_SEED_MODEL_MISMATCH", f"seed.model={seed_data.get('model')} != source sha {src_sha}")
            base["errors"].append({"stage": "gate_seed", "type": "SeedModelMismatch", "message": base["blocked_reason"]})
            raise _LiveExit()
        seed_params = None
        for row in seed_data.get("jobs") or []:
            if isinstance(row, (list, tuple)) and len(row) >= 3 and row[0] == validated["case"]:
                seed_params = row[2]
                break
        if not isinstance(seed_params, Mapping):
            _finish("BLOCKED", "BLOCKED_SEED_CASE_MISSING", f"case {validated['case']} missing in seed jobs")
            raise _LiveExit()
        if seed_params.get("V_DC") != 48 or seed_params.get("labHot") != 1 or seed_params.get("Ctl") != 0:
            _finish("BLOCKED", "BLOCKED_SEED_CONDITION_MISMATCH", "seed params do not match V_DC=48, labHot=1, Ctl=0")
            base["errors"].append({"stage": "gate_seed", "type": "ConditionMismatch", "message": base["blocked_reason"]})
            raise _LiveExit()

        # Enforce the same resource and pending-run gates on a direct call as
        # on a CLI launch. Fully injected offline tests never probe live state.
        if native_rpc:
            readiness = preflight_plecs(
                model_path=src_path,
                seed_path=seed_path or validated["seed_path"],
                temp_root=temp_root or validated["temp_root"],
                expected_model_sha256=validated["source_sha"],
                expected_seed_sha256=validated["seed_sha"],
            )
            base["preflight"] = {k: readiness[k] for k in ("status", "generated_at", "checks")}
            if not readiness["ok"]:
                failures = [c for c in readiness["checks"] if c["required"] and c["status"] == "FAIL"]
                code = "BLOCKED_PORT_NOT_LISTENING" if any(c["name"] == "port_1080_listening" for c in failures) else "BLOCKED_PREFLIGHT"
                _finish("BLOCKED", code, " | ".join(c["detail"] for c in failures))
                raise _LiveExit()
            port_info = {"listening": True}
        elif port_checker is not None:
            try:
                port_info = dict(port_checker())
            except Exception as exc:
                port_info = {"listening": False, "error": _short_error(exc)}
        else:
            port_info = _probe_tcp_port(DEFAULT_HOST, DEFAULT_PORT, DEFAULT_PORT_PROBE_TIMEOUT_S)
        if not port_info.get("listening"):
            _finish(
                "BLOCKED",
                "BLOCKED_PORT_NOT_LISTENING",
                f"127.0.0.1:1080 not listening (state={port_info.get('state')}, error={port_info.get('error')}); no RPC sent",
            )
            base["errors"].append({"stage": "gate_port", "type": "PortNotListening", "message": base["blocked_reason"]})
            raise _LiveExit()

        # temp copy with unique top-level Name
        tr = Path(temp_root) if temp_root is not None else Path(validated["temp_root"] or _resolve_temp_root())
        token = uuid.uuid4().hex[:12]
        model_name = f"PM020_STEADY_{token}"
        candidate_dir = tr.resolve() / f"plecs_hot_window_{rid}_{token}"
        try:
            candidate_dir.mkdir(parents=True, exist_ok=False)
            temp_dir = candidate_dir
        except Exception as exc:
            _finish("BLOCKED", "BLOCKED_TEMP_DIR", f"cannot create temp dir {temp_dir}: {_short_error(exc)}")
            base["errors"].append({"stage": "temp_dir", "type": type(exc).__name__, "message": base["blocked_reason"]})
            raise _LiveExit()
        renamed_bytes, rename_info = _rename_model_top_level(source_bytes, model_name)
        target_copy = temp_dir / f"{model_name}.plecs"
        with target_copy.open("xb") as handle:
            handle.write(renamed_bytes)
        copy_sha = _sha256_bytes(renamed_bytes)
        restored = renamed_bytes.replace(f'"{model_name}"'.encode("utf-8"), f'"{rename_info["source_model_name"]}"'.encode("utf-8"))
        restored_sha = _sha256_bytes(restored)
        base["temp_copy"] = {
            "temp_dir": str(temp_dir),
            "temp_model_name": model_name,
            "target_copy": str(target_copy),
            "source_model_name": rename_info.get("source_model_name"),
            "only_name_header_changed": bool(restored_sha == src_sha and len(renamed_bytes) != 0),
            "copy_sha256": copy_sha,
            "restored_source_sha256": restored_sha,
            "restored_sha256_equals_source": bool(restored_sha == src_sha),
            "replaced_line": rename_info.get("replaced_line"),
        }
        _run_log_append(log_path, f"[{_utc_now_iso()}] temp copy {target_copy} sha256={copy_sha} only_name_changed={base['temp_copy']['only_name_header_changed']}")
        if restored_sha != src_sha or _sha256_file(target_copy) != copy_sha:
            _finish("FAILED", "FAILED_TEMP_COPY_RENAME", "temp copy rename verification failed: restored sha != source sha")
            raise _LiveExit()
        if native_rpc:
            retained = out_path / target_copy.name
            with retained.open("xb") as handle:
                handle.write(renamed_bytes)
            if _sha256_file(retained) != copy_sha:
                _finish("FAILED", "FAILED_SOLVER_INPUT_SAVE", "Saved model hash mismatch")
                raise _LiveExit()
            base["temp_copy"]["saved_input"] = retained.name
            base["output_files"].append(retained.name)

        # build options (documented PLECS 4.7 RPC optStruct, same shape as scripts/run_plecs_llc_sim.build_simulate_options)
        times = _alloc_time_points(validated["start_s"], validated["end_s"], validated["n_points"])
        options = {
            "OutputFormat": "Plain",
            "ModelVars": dict(validated["params"]),
            "SolverOpts": {
                "Timeout": validated["timeout_s"],
                "TimeSpan": validated["duration_s"],
                "OutputTimes": times,
                "OutputTimesOption": "specified",
            },
        }
        rpc_log["options_summary"] = {
            "OutputFormat": "Plain",
            "SolverOpts": {
                "Timeout": validated["timeout_s"],
                "TimeSpan": validated["duration_s"],
                "OutputTimesOption": "specified",
                "OutputTimes_count": len(times),
                "OutputTimes_first_s": times[0],
                "OutputTimes_last_s": times[-1],
                "OutputTimes_sha256": _sha256_bytes(json.dumps(times).encode()),
            },
            "ModelVars_keys": sorted(str(k) for k in dict(validated["params"]).keys()),
            "ModelVars": _json_clean(dict(validated["params"])),
        }

        load_call = rpc_call or _default_rpc_call
        sim_call = sim_rpc_call or _default_sim_rpc_call
        load_close_timeout = 5.0

        def _record_and_call(method: str, params: list[Any], *, is_sim: bool, timeout_s: float) -> dict[str, Any]:
            call_started = time.monotonic()
            raw: Any
            try:
                if is_sim:
                    raw = sim_call(
                        method,
                        params,
                        allow_network_call=True,
                        host=DEFAULT_HOST,
                        port=DEFAULT_PORT,
                        timeout_s=timeout_s,
                        max_timeout_s=timeout_s,
                    )
                else:
                    raw = load_call(
                        method,
                        params,
                        allow_network_call=True,
                        host=DEFAULT_HOST,
                        port=DEFAULT_PORT,
                        timeout_s=timeout_s,
                    )
            except Exception as exc:
                raw = {
                    "status": "UNVERIFIED",
                    "verified_live": False,
                    "called": False,
                    "error_type": type(exc).__name__,
                    "error": _short_error(exc),
                    "result": None,
                }
            elapsed = round(time.monotonic() - call_started, 3)
            if not isinstance(raw, Mapping):
                raw = {"status": "UNVERIFIED", "called": False, "error_type": "TypeError", "error": f"unexpected rpc return type {type(raw).__name__}"}
            record = {
                "method": method,
                "elapsed_s": elapsed,
                "timeout_s_requested": timeout_s,
                "status": raw.get("status"),
                "verified_live": raw.get("verified_live"),
                "called": raw.get("called"),
                "network_call_attempted": raw.get("network_call_attempted"),
                "connected": raw.get("connected"),
                "response_received": raw.get("response_received"),
                "http_status": raw.get("http_status"),
                "fault_code": raw.get("fault_code"),
                "fault_string": raw.get("fault_string"),
                "error_type": raw.get("error_type"),
                "error": raw.get("error"),
                "params_summary": (
                    {"model": model_name, "output_times_count": len(params[1].get("SolverOpts", {}).get("OutputTimes", []))}
                    if (is_sim and len(params) > 1 and isinstance(params[1], Mapping))
                    else ([str(params[0])] if params else [])
                ),
            }
            raw_result = raw.get("result")
            if method == "plecs.simulate":
                record["result_received"] = raw_result is not None
                record["result_brief"] = _safe_result_brief(raw_result)
            else:
                record["result_brief"] = _safe_result_brief(raw_result)
            base["calls"].append(record)
            rpc_log["calls"].append(record)
            _run_log_append(log_path, f"[{_utc_now_iso()}] {method} status={record['status']} elapsed_s={elapsed} error={record['error']} fault={record['fault_string']}")
            try:
                _write_text_atomic(out_path / "rpc.json", _json_dumps(rpc_log, indent=2) + "\n")
            except Exception:
                pass
            return {"raw": raw, "record": record}

        # 1) load
        # Distinct result directories share one PLECS endpoint. The preflight
        # sees a previous interrupted call, while exclusive creation wins any race.
        claim_dir = PROJECT_ROOT / STUDIO_RUN_ROOT_REL / "xmlrpc" if native_rpc else out_path
        claim_dir.mkdir(parents=True, exist_ok=True)
        claim = claim_dir / "pending.json"
        claim_bytes = _json_dumps({"run_id": rid, "out_dir": str(out_path.resolve()), "started": started,
                                   "temp_copy": base["temp_copy"]}, indent=2).encode("utf8")
        try:
            with claim.open("xb") as fp:
                fp.write(claim_bytes)
            pending_path = claim
        except FileExistsError:
            _finish("BLOCKED", "BLOCKED_PENDING_RPC", f"Unresolved PLECS call: {claim}")
            raise _LiveExit()
        r = _record_and_call("plecs.load", [str(target_copy.resolve())], is_sim=False, timeout_s=load_close_timeout)
        raw = r["raw"]
        base["rpc_called"] = True
        if raw.get("status") != "VERIFIED_LIVE" or raw.get("called") is not True:
            code = "FAILED_RPC_LOAD_TIMEOUT" if raw.get("error_type") in ("TimeoutError", "socket.timeout") else "FAILED_RPC_LOAD"
            _finish("FAILED", code, None)
            base["errors"].append({"stage": "plecs.load", "type": raw.get("error_type"), "message": raw.get("error") or raw.get("fault_string") or "load failed"})
            raise _LiveExit()
        load_ok = True

        # 2) single simulate
        r = _record_and_call("plecs.simulate", [model_name, options], is_sim=True, timeout_s=validated["rpc_timeout_s"])
        raw = r["raw"]
        base["executed"] = True
        if raw.get("status") != "VERIFIED_LIVE" or raw.get("called") is not True:
            code = "FAILED_RPC_SIMULATE_TIMEOUT" if raw.get("error_type") in ("TimeoutError", "socket.timeout") else "FAILED_RPC_SIMULATE"
            _finish("FAILED", code, None)
            base["errors"].append(
                {
                    "stage": "plecs.simulate",
                    "type": raw.get("error_type"),
                    "fault_code": raw.get("fault_code"),
                    "message": raw.get("error") or raw.get("fault_string") or "simulate failed",
                }
            )
            raise _LiveExit()
        # The RPC simulate call returned VERIFIED_LIVE: a live simulation actually executed.
        # Keep this machine-readable field consistent with executed/rpc_called/waveform.
        base["live_simulation_executed"] = True
        result_obj = raw.get("result")
        if not isinstance(result_obj, Mapping) or "Time" not in result_obj or "Values" not in result_obj:
            _finish("FAILED", "FAILED_SIMULATE_UNEXPECTED_RESULT", None)
            base["errors"].append({"stage": "parse", "type": "UnexpectedResult", "message": "simulate result missing Time/Values mapping"})
            raise _LiveExit()
        try:
            np = _require_numpy()
            t_arr = np.asarray(result_obj["Time"], dtype=float).reshape(-1)
            vals = np.asarray(result_obj["Values"], dtype=float)
            orientation = "rows_time_by_signal"
            if vals.ndim == 2 and vals.shape == (validated["signal_count"], t_arr.size):
                vals = vals.T
                orientation = "columns_time_transposed"
            expected_shape = (validated["n_points"], validated["signal_count"])
            if vals.ndim != 2 or tuple(vals.shape) != expected_shape:
                raise ValueError(f"unexpected waveform shape {tuple(vals.shape)}; expected {expected_shape}")
            if t_arr.size != validated["n_points"]:
                raise ValueError(f"unexpected time length {t_arr.size}; expected {validated['n_points']}")
            if not bool(np.all(np.isfinite(t_arr))) or not bool(np.all(np.isfinite(vals))):
                raise ValueError("waveform contains non-finite values")
            expected_t = np.linspace(validated["start_s"], validated["end_s"], validated["n_points"])
            if not bool(np.allclose(t_arr, expected_t, rtol=0.0, atol=1e-12)):
                raise ValueError(
                    f"time grid mismatch: first={t_arr[0]}, last={t_arr[-1]} vs expected [{validated['start_s']}, {validated['end_s']}]"
                )
            if bool(np.any(np.diff(t_arr) <= 0)):
                raise ValueError("time is not strictly increasing")
        except Exception as exc:
            _finish("FAILED", "FAILED_WAVEFORM_SHAPE", None)
            base["errors"].append({"stage": "parse", "type": type(exc).__name__, "message": _short_error(exc)})
            raise _LiveExit()

        # save raw waveform atomically (wave.npz)
        try:
            wave_path = out_path / "wave.npz"
            tmp_npz = out_path / f"wave.{uuid.uuid4().hex[:8]}.tmp.npz"
            np.savez_compressed(tmp_npz, t=t_arr, values=vals)
            os.replace(tmp_npz, wave_path)
            base["waveform"] = {
                "saved": True,
                "path": str(wave_path),
                "shape": [int(vals.shape[0]), int(vals.shape[1])],
                "values_orientation_normalized": orientation,
                "time_first_s": float(t_arr[0]),
                "time_last_s": float(t_arr[-1]),
                "dt_s": float(np.median(np.diff(t_arr))),
                "all_finite": True,
                "sha256": _sha256_file(wave_path),
                "size_bytes": wave_path.stat().st_size,
            }
            base["output_files"].append("wave.npz")
            _run_log_append(log_path, f"[{_utc_now_iso()}] wave saved {wave_path} shape={vals.shape}")
        except Exception as exc:
            _finish("FAILED", "FAILED_WAVE_SAVE", None)
            base["errors"].append({"stage": "save_wave", "type": type(exc).__name__, "message": _short_error(exc)})
            raise _LiveExit()

        # 3) assessment (independent offline post-processing)
        try:
            model_params: dict[str, Any] = {}
            if source_bytes is not None:
                try:
                    parsed_src = _parse_model_params_from_text(source_bytes.decode("utf-8", errors="replace"))
                    if "na3" in parsed_src:
                        model_params["na3"] = parsed_src["na3"]
                    if "nb3" in parsed_src:
                        model_params["nb3"] = parsed_src["nb3"]
                except Exception:
                    pass
            a_params = {"V_DC": validated["v_dc"], **model_params}
            if validated["params"].get("Pdel") is not None:
                a_params["Pdel"] = validated["params"]["Pdel"]
            if validated["params"].get("labHot") is not None:
                a_params["labHot"] = validated["params"]["labHot"]
            assessment = validate_waveform_arrays(
                t_arr,
                vals,
                params=a_params,
                cycles=16,
                samples_per_cycle=256,
                target_cycles_per_window=validated["cycles_per_window"],
            )
            base["assessment"] = {
                "status": assessment.get("status"),
                "task_20plus20_status": assessment.get("task_20plus20_status"),
                "available_complete_cycles": assessment.get("available_complete_cycles"),
                "cycles_used": assessment.get("cycles_used"),
                "max_half_window_drift_pct": assessment.get("max_half_window_drift_pct"),
                "half_window_check": assessment.get("half_window_check"),
                "frequency_hz": assessment.get("frequency_hz"),
                "old_startup_window_rejected": assessment.get("old_startup_window_rejected"),
                "rejection_reasons": assessment.get("rejection_reasons"),
                "power": assessment.get("power"),
                "kcl": assessment.get("kcl"),
                "task_20plus20": assessment.get("task_20plus20"),
            }
            try:
                _write_text_atomic(out_path / "assessment.json", _json_dumps(assessment, indent=2) + "\n")
                base["output_files"].append("assessment.json")
            except Exception:
                pass
        except Exception as exc:
            base["errors"].append({"stage": "assessment", "type": type(exc).__name__, "message": _short_error(exc)})
            base["assessment"] = {"status": "UNVERIFIED", "error": _short_error(exc)}

        # post checks + acceptance
        close_ok = False
        try:
            # close is handled in finally-like block below before acceptance; see after-try finalization
            pass
        except Exception:
            pass
        base["_pending_close"] = True  # internal marker removed before return
    except _LiveExit:
        pass
    except Exception as exc:
        _finish("FAILED", "FAILED_INTERNAL_ERROR", None)
        base["errors"].append({"stage": "internal", "type": type(exc).__name__, "message": _short_error(exc)})
    finally:
        # 3) close only if load succeeded and model_name known
        log_path = out_path / "run.log"
        if load_ok and model_name is not None:
            try:
                close_callable = rpc_call or _default_rpc_call
                try:
                    raw_close = close_callable(
                        "plecs.close",
                        [model_name],
                        allow_network_call=True,
                        host=DEFAULT_HOST,
                        port=DEFAULT_PORT,
                        timeout_s=5.0,
                    )
                except Exception as exc:
                    raw_close = {"status": "UNVERIFIED", "called": False, "error_type": type(exc).__name__, "error": _short_error(exc)}
                if not isinstance(raw_close, Mapping):
                    raw_close = {"status": "UNVERIFIED", "called": False, "error": f"unexpected close return {type(raw_close).__name__}"}
                rec = {
                    "method": "plecs.close",
                    "elapsed_s": None,
                    "timeout_s_requested": 5.0,
                    "status": raw_close.get("status"),
                    "verified_live": raw_close.get("verified_live"),
                    "called": raw_close.get("called"),
                    "error_type": raw_close.get("error_type"),
                    "error": raw_close.get("error"),
                    "fault_code": raw_close.get("fault_code"),
                    "fault_string": raw_close.get("fault_string"),
                    "params_summary": [model_name],
                    "result_brief": _safe_result_brief(raw_close.get("result")),
                }
                base["calls"].append(rec)
                rpc_log["calls"].append(rec)
                close_ok = raw_close.get("status") == "VERIFIED_LIVE" and raw_close.get("called") is True
                _run_log_append(log_path, f"[{_utc_now_iso()}] plecs.close status={rec['status']} error={rec['error']}")
            except Exception as exc:
                base["errors"].append({"stage": "plecs.close", "type": type(exc).__name__, "message": _short_error(exc)})
        # after checks (source unchanged + cleanup always)
        try:
            if source_bytes is not None and "source_model" in base:
                try:
                    after_sha = _sha256_file(Path(model_path) if model_path is not None else Path(validated["source_path"]))
                except Exception:
                    after_sha = None
                base["source_model"]["sha256_after"] = after_sha
                base["source_model"]["original_unchanged"] = bool(after_sha == validated["source_sha"])
        except Exception:
            pass
        base.pop("_pending_close", None)
        preserve_reason = None
        if load_ok and not close_ok:
            preserve_reason = "Temporary model close was not confirmed"
        elif not load_ok and base["calls"]:
            load_record = base["calls"][0]
            if (base["failure_code"] == "FAILED_RPC_LOAD_TIMEOUT" or load_record.get("called")
                    or (load_record.get("connected") and not load_record.get("response_received"))):
                preserve_reason = "Load may have reached PLECS"
        if pending_path and preserve_reason:
            base["pending_marker"] = str(pending_path)
        try:
            base["cleanup"] = _temp_cleanup(temp_dir, base["temp_copy"], preserve_reason)
        except Exception as exc:
            base["cleanup"] = {"removed": False, "error": _short_error(exc), "temp_dir": str(temp_dir) if temp_dir else None}
        # acceptance evaluation
        try:
            if base.get("status") == "WAVEFORM_RETURNED_PENDING" or (base.get("status") is None and base.get("waveform")):
                pass
            if base.get("waveform") and base.get("assessment") is not None:
                a = base["assessment"]
                task = a.get("task_20plus20") if isinstance(a.get("task_20plus20"), Mapping) else {}
                avail = _as_int(a.get("available_complete_cycles")) or 0
                kcl = a.get("kcl") if isinstance(a.get("kcl"), Mapping) else {}
                kcl_val = _as_float(kcl.get("fraction"))
                checks = {
                    "original_model_unchanged": bool(base["source_model"].get("original_unchanged")),
                    "temp_copy_only_name_changed": bool((base.get("temp_copy") or {}).get("only_name_header_changed")),
                    "rpc_load_simulate_close_verified": bool(
                        len(base["calls"]) >= 2
                        and base["calls"][0].get("method") == "plecs.load"
                        and base["calls"][0].get("status") == "VERIFIED_LIVE"
                        and base["calls"][1].get("method") == "plecs.simulate"
                        and base["calls"][1].get("status") == "VERIFIED_LIVE"
                        and close_ok
                    ),
                    "min_complete_cycles_met": bool(avail >= validated["target_cycles"]),
                    "task_20plus20_pass": task.get("status") == "PASS",
                    "half_window_drift_lt_1pct": a.get("half_window_check") == "PASS",
                    "kcl_fraction": "PASS" if (kcl_val is not None and kcl_val <= 0.02) else ("UNVERIFIED" if kcl_val is None else "FAIL"),
                    "temp_removed": bool((base.get("cleanup") or {}).get("removed")),
                }
                core_ok = all(
                    checks[k] is True
                    for k in (
                        "original_model_unchanged",
                        "temp_copy_only_name_changed",
                        "rpc_load_simulate_close_verified",
                        "min_complete_cycles_met",
                        "task_20plus20_pass",
                        "half_window_drift_lt_1pct",
                        "temp_removed",
                    )
                ) and checks["kcl_fraction"] != "FAIL"
                if core_ok and checks["kcl_fraction"] == "PASS":
                    acc_status = "PASS_20PLUS20_HOT_START_NUMERICS_ONLY"
                elif core_ok:
                    acc_status = "PASS_20PLUS20_NUMERICS_KCL_UNVERIFIED"
                else:
                    acc_status = "FAILED_ACCEPTANCE"
                base["acceptance"] = {
                    "status": acc_status,
                    "checks": checks,
                    "scope": "48 V eqA48_5 hot-start 20+20 numerical steady window only",
                    "non_claims": [
                        "cold start (labHot=0) remains UNVERIFIED",
                        "long-term thermal steady state / solver tolerance convergence remain UNVERIFIED",
                        "1.2158 W unallocated residual is not measured loss",
                        "hardware NOT_RELEASED",
                    ],
                }
                _finish("WAVEFORM_RETURNED", None, None)
            elif base.get("status") in (None,):
                _finish("FAILED", "FAILED_INTERNAL_ERROR", None)
                base["errors"].append({"stage": "finalize", "type": "MissingStatus", "message": "no status assigned"})
        except Exception as exc:
            _finish("FAILED", "FAILED_INTERNAL_ERROR", None)
            base["errors"].append({"stage": "acceptance", "type": type(exc).__name__, "message": _short_error(exc)})
        # persist final records
        try:
            out_path.mkdir(parents=True, exist_ok=True)
            base["output_files"] = sorted(set(base.get("output_files") or []) | {"result.json", "rpc.json", "cleanup_manifest.json", "run.log"})
            _persist()
            if pending_path and not preserve_reason and pending_path.read_bytes() == claim_bytes:
                pending_path.unlink()
        except Exception as exc:
            base["errors"].append({"stage": "persist", "type": type(exc).__name__, "message": _short_error(exc)})
            _finish("FAILED", "FAILED_PERSISTENCE", _short_error(exc))
            _run_log_append(log_path, f"[{_utc_now_iso()}] {base['failure_code']} {base['blocked_reason']}")
    return _json_clean(base)


# ---------------------------------------------------------------------------
# CLI (read-only; no live entry point)
# ---------------------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PM-DOS Studio V1 PLECS steady-window automation (read-only CLI; live run requires explicit authorized API call)")
    parser.add_argument("command", choices=["preflight", "catalog", "plan"], help="read-only action")
    parser.add_argument("--root", type=Path, default=None, help="project root override")
    parser.add_argument("--output", type=Path, default=None, help="optional JSON output path (not written unless provided)")
    parser.add_argument("--target-cycles", type=int, default=TASK_TOTAL_CYCLES)
    args = parser.parse_args(argv)
    if args.command == "preflight":
        result = preflight_plecs(root=args.root)
    elif args.command == "catalog":
        result = catalog_plecs_evidence(root=args.root)
    else:
        result = plan_steady_window_run(project=None, target_cycles=args.target_cycles, root=args.root)
    text = _json_dumps(result, indent=2) + "\n"
    if args.output is not None:
        _write_text_atomic(Path(args.output), text)
    sys.stdout.write(text)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
