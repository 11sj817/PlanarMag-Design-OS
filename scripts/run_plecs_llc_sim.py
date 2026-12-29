#!/usr/bin/env python
"""Defensive, dry-run-by-default preparation for a real LLC16K PLECS simulation (V0.1.5).

Default behaviour (no flags)
----------------------------
* Read-only TCP reachability probe of ``127.0.0.1:1080`` (connect + immediate close,
  no payload sent) plus read-only inspection of the PLECS installation/RPC preference
  and of the source model ``LLC16K.plecs`` (resolved through
  ``adapter._default_sibling_model_path()`` or ``--model``).
* No model is copied, no temporary directory is created, no XML-RPC request is sent
  and the source model is never written.  ``live_simulation_executed`` is ``false``.
* The plan/result JSON is written to ``artifacts/plecs_live/llc_sim_plan_v015.json``
  (override with ``--output``).  The existing ``probe_summary.json`` is never touched.

Execution gates
---------------
RPC is attempted only when ALL of the following hold:

1. ``127.0.0.1:1080`` is already listening (checked by this process, read-only TCP
   connect).  If it is not listening the script records
   ``block_code="BLOCKED_PORT_NOT_LISTENING"``, exits 0 and attempts no RPC.
2. ``--execute`` was passed (``--allow-rpc`` alone stays a dry run: no copy, no RPC).
3. ``--allow-rpc`` was passed (otherwise ``BLOCKED_RPC_NOT_AUTHORIZED``).

When all gates pass the script:

* copies the source model (never modified) to a fresh
  ``<temp-root>/plecs_llc_sim_tmp_*`` directory (default temp root
  ``D:\\Temp\\19863\\opencode``) and verifies the copy's SHA-256 against the source;
* calls ``plecs.load(<absolute temp copy>)``, ``plecs.simulate(<model name>, optStruct)``
  and - only after a parsed non-fault load result - ``plecs.close(<model name>)``
  through :func:`planarmag.solvers.plecs.adapter.call_plecs_rpc` (loopback only,
  timeout clamped by the adapter to <= 5.0 s, 64 MB response cap);
* uses the documented PLECS RPC options ``OutputFormat="Plain"`` and
  ``SolverOpts={"Timeout": ..., "OutputTimes": [...], "OutputTimesOption": "specified"}``
  so both the PLECS-side run and the returned waveform size are bounded;
* if ``plecs.simulate`` returns a parsed result containing ``Time`` and ``Values``,
  writes a compact JSON summary + CSV waveform into ``--result-dir`` (default
  ``artifacts/plecs_live``), records SHA-256/size of the raw result, and deletes the
  whole temporary directory (model copy + raw result) with a cleanup manifest;
* whenever the model copy was opened in PLECS, ``plecs.close`` is sent only for the
  model loaded from the temporary copy.  Note ``plecs.close`` is unconditional and
  never saves, and the model name (``LLC16K``) is shared with the user's original:
  the user should close any open LLC16K model in PLECS before running ``--execute``.

Never does this script start, restart, stop or signal ``PLECS.exe`` /
``PLECS_server.exe``, write PLECS preferences/registry, or launch the GUI.  A returned
simulation result only proves that an XML-RPC response with ``Time``/``Values`` was
parsed; convergence, accuracy and hardware suitability remain ``UNVERIFIED``
(hardware stays ``NOT_RELEASED``).

Exit codes: ``0`` when the plan/result JSON was written (including blocked and failed
states - inspect ``status`` / ``block_code``), ``1`` when the JSON could not be
written, ``2`` for bad CLI arguments.
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import math
import os
import re
import shutil
import socket
import stat
import sys
import tempfile
import time
import xmlrpc.client
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.solvers.plecs import adapter

SCHEMA_VERSION = "plecs_llc_sim_plan_v015"
RESULT_SCHEMA_VERSION = "plecs_llc_sim_result_v015"
CAPABILITY = adapter.CAPABILITY

DEFAULT_OUTPUT = ROOT / "artifacts" / "plecs_live" / "llc_sim_plan_v015.json"
DEFAULT_RESULT_DIR = ROOT / "artifacts" / "plecs_live"
DEFAULT_TEMP_ROOT = Path(r"D:\Temp\19863\opencode")
TEMP_PREFIX = "plecs_llc_sim_tmp_"

DEFAULT_PORT_PROBE_TIMEOUT_S = 1.0
DEFAULT_RPC_TIMEOUT_S = 2.0  # plecs.load / plecs.close (adapter clamps to <= 5.0 s)
DEFAULT_SIM_RPC_TIMEOUT_S = 5.0  # plecs.simulate socket read timeout (adapter clamps to <= 5.0 s)
DEFAULT_PLECS_SOLVER_TIMEOUT_S = 4.0  # SolverOpts.Timeout, PLECS-side wall-clock limit
DEFAULT_OUTPUT_SAMPLES = 1001
MIN_OUTPUT_SAMPLES = 2
MAX_OUTPUT_SAMPLES = 5000
MAX_COMPACT_CSV_ROWS = 2000
#: Default upper bound for the script-local bounded XML-RPC client (used for a
#: long plecs.simulate wait; adapter.call_plecs_rpc clamps to <= 5.0 s).
MAX_SCRIPT_RPC_TIMEOUT_S = 120.0
#: Opt-in upper bound for an explicitly authorized longer run
#: (``--allow-extended-sim-timeout``; default stays MAX_SCRIPT_RPC_TIMEOUT_S).
MAX_EXTENDED_SCRIPT_RPC_TIMEOUT_S = 620.0
MAX_RPC_RESPONSE_BYTES = 64 * 1024 * 1024
#: User-Agent of the script-local bounded XML-RPC client.
LOCAL_RPC_USER_AGENT = "PM-DOS-PLECS-LLC-Sim/v015"

#: Optional compact long-run summary outputs (V0.1.6, opt-in via CLI flags).
LONG_SUMMARY_SCHEMA_VERSION = "plecs_llc_long_summary_v016"
LONG_SUMMARY_STATUS = "UNVERIFIED_LIVE_WAVEFORM_RETURNED"
DEFAULT_LONG_WAVEFORM_MAX_BYTES = 150_000
MAX_LONG_SUMMARY_SIGNALS = 64
#: V0.1.7 partial-window labels.  Only applied when window_info explicitly says the
#: window is shorter than the model header TimeSpan; full-window behaviour/labels
#: stay byte-for-byte compatible with V0.1.6.
PARTIAL_WINDOW_CLASSIFICATION = "PARTIAL_WINDOW_SIMULATION_UNVERIFIED"
PARTIAL_WAVEFORM_STATUS = "UNVERIFIED_LIVE_PARTIAL_WAVEFORM"
FULL_WINDOW_CLASSIFICATION = "FULL_WINDOW_SIMULATION_UNVERIFIED"

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_BAD_ARGS = 2

#: Terminal codes.  Only the four BLOCKED_* codes are non-attempt states.
BLOCKED_PORT_NOT_LISTENING = "BLOCKED_PORT_NOT_LISTENING"
BLOCKED_DRY_RUN = "BLOCKED_DRY_RUN"
BLOCKED_RPC_NOT_AUTHORIZED = "BLOCKED_RPC_NOT_AUTHORIZED"
BLOCKED_MODEL_NOT_FOUND = "BLOCKED_MODEL_NOT_FOUND"
BLOCKED_MODEL_HEADER_INVALID = "BLOCKED_MODEL_HEADER_INVALID"

FAILED_TEMP_COPY_HASH_MISMATCH = "FAILED_TEMP_COPY_HASH_MISMATCH"
FAILED_TEMP_COPY_RENAME = "FAILED_TEMP_COPY_RENAME"
FAILED_RPC_LOAD = "FAILED_RPC_LOAD"
FAILED_RPC_LOAD_TIMEOUT = "FAILED_RPC_LOAD_TIMEOUT"
FAILED_RPC_SIMULATE = "FAILED_RPC_SIMULATE"
FAILED_RPC_SIMULATE_TIMEOUT = "FAILED_RPC_SIMULATE_TIMEOUT"
FAILED_SIMULATE_UNEXPECTED_RESULT = "FAILED_SIMULATE_UNEXPECTED_RESULT"
FAILED_RESULT_COMPACTION = "FAILED_RESULT_COMPACTION"
FAILED_INTERNAL_ERROR = "FAILED_INTERNAL_ERROR"

STATUS_BLOCKED = "BLOCKED"
STATUS_FAILED = "FAILED"
STATUS_UNVERIFIED = "UNVERIFIED"

HEADER_KEYS_OF_INTEREST = ("Name", "Version", "CircuitModel", "StartTime", "TimeSpan", "Solver", "MaxStep", "InitStep", "FixedStep")

LIMITS = [
    "default/dry-run mode performs only a read-only TCP connect probe of 127.0.0.1:1080 and read-only local inspection; no model is copied, no temporary directory is created, no RPC is sent and live_simulation_executed stays false",
    "RPC is attempted only when 127.0.0.1:1080 is already listening AND --allow-rpc AND --execute are both passed; a closed/non-listening port records BLOCKED_PORT_NOT_LISTENING (exit 0) and no RPC is attempted even with both flags",
    "this script never starts, restarts, stops or signals PLECS.exe / PLECS_server.exe, never launches the GUI and never writes PLECS preferences, registry values or the source model",
    "the source model is opened read-only; execution writes a temporary copy into a fresh plecs_llc_sim_tmp_* directory under the temp root whose top-level Name header and file name are changed to a unique <MODEL>_PMDOS_<run_id> name (so load/simulate/close can never target a user-open model), verifies both the source SHA-256 and the expected SHA-256 of the renamed copy, and deletes the temporary directory after success or failure unless --keep-temp is given (cleanup manifest records relative path, size and SHA-256)",
    "XML-RPC calls are loopback-only (127.0.0.1); plecs.load/plecs.close go through planarmag.solvers.plecs.adapter.call_plecs_rpc (socket timeout clamped to <= 5.0 s); plecs.simulate uses the adapter when --sim-rpc-timeout <= 5.0 s and otherwise the equivalent script-local bounded XML-RPC client (<= 120 s by default, <= 620 s only with explicit --allow-extended-sim-timeout, 64 MB response cap); SolverOpts.Timeout adds a PLECS-side wall-clock limit",
    "plecs.simulate uses OutputFormat=Plain with SolverOpts.OutputTimes and OutputTimesOption=specified (documented for PLECS 4.7+) so the returned waveform is bounded; optional --long-summary-output/--long-waveform-output write a compact V0.1.6 summary and, only when smaller than --long-waveform-max-bytes, a compact CSV; MatFile binary output is not implemented",
    "official PLECS 5.0 documentation is the reference for plecs.load / plecs.simulate / plecs.close and scripted options; live behaviour on the installed PLECS 4.7.5 with the untested LLC16K model is UNVERIFIED until a real run is observed",
    "a returned simulation result only proves that an XML-RPC response containing Time and Values was parsed; it does NOT prove convergence, accuracy, model validity or hardware readiness (hardware remains NOT_RELEASED)",
    "the adapter/local client always reports live_simulation_executed=false as a transport client; this script sets live_simulation_executed=true only when plecs.simulate returned a parsed non-fault result containing Time and Values",
    "plecs.close is unconditional and never saves; it is sent only after plecs.load returned a parsed non-fault result and only with the unique temporary model name (<MODEL>_PMDOS_<run_id>), never with the user's original model name",
    "compact waveform CSV is rounded to 9 significant digits and capped at 2000 rows by uniform decimation; the raw RPC result is kept only temporarily (hash + size recorded) and deleted with the temp directory",
]

NEXT_STEPS = [
    "User action (manual, outside this repo): enable the PLECS RPC/XML-RPC interface in PLECS Preferences (General) on TCP port 1080, then fully close and manually restart PLECS.",
    "User action: confirm transport with the side-effect-free probe: python scripts/run_plecs_live_probe.py --allow-rpc (expect status VERIFIED_LIVE for the plecs.get probe only).",
    "Run the dry run: python scripts/run_plecs_llc_sim.py  (expect port_check.listening=true and block_code=BLOCKED_DRY_RUN; nothing is copied or sent).",
    "Explicitly authorize the bounded execution (the temp copy uses a unique model name, so no open user model is touched): python scripts/run_plecs_llc_sim.py --allow-rpc --execute --plecs-timeout 75 --sim-rpc-timeout 95 --output artifacts/plecs_live/llc_sim_run_v015.json",
    "Inspect status, block_code, simulation_result_received, execution.rpc_calls, execution.result_files and the cleanup manifest; a returned waveform is UNVERIFIED (no convergence/accuracy claim, hardware NOT_RELEASED).",
]


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _new_run_id() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "_" + os.urandom(3).hex()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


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


def write_json_atomic(path: str | Path, data: dict[str, Any]) -> Path:
    return _write_text_atomic(Path(path), json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def _rmtree_force(path: Path) -> None:
    """Remove a temporary directory tree, clearing read-only file attributes first."""

    def _clear_readonly(directory: str) -> None:
        for root, _dirs, files in os.walk(directory):
            for name in files:
                file_path = os.path.join(root, name)
                try:
                    os.chmod(file_path, os.stat(file_path).st_mode | stat.S_IWRITE)
                except OSError:
                    pass

    if path.exists():
        _clear_readonly(str(path))
        shutil.rmtree(path)


def _safe_json_value(value: Any, *, limit: int = 4000) -> Any:
    """Return a compact, JSON-serialisable, size-limited view of an arbitrary value."""
    try:
        text = json.dumps(value, ensure_ascii=False, default=str)
    except Exception as exc:  # pragma: no cover - defensive
        return f"<unserialisable {type(exc).__name__}: {exc}>"
    if len(text) > limit:
        return {"__truncated__": True, "chars": len(text), "preview": text[:limit]}
    return json.loads(text)


def _parse_float(value: Any, default: float | None = None) -> float | None:
    if value is None:
        return default
    try:
        result = float(str(value).strip())
    except (TypeError, ValueError):
        return default
    if not math.isfinite(result):
        return default
    return result


# ---------------------------------------------------------------------------
# Read-only TCP port probe (connect + immediate close, no bytes sent)
# ---------------------------------------------------------------------------


def probe_tcp_port(
    *,
    host: str = adapter.DEFAULT_RPC_HOST,
    port: int = adapter.DEFAULT_RPC_PORT,
    timeout_s: float = DEFAULT_PORT_PROBE_TIMEOUT_S,
    socket_factory: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Check whether ``host:port`` accepts a TCP connection (no payload sent)."""
    factory = socket_factory or socket.socket
    out: dict[str, Any] = {
        "host": host,
        "port": port,
        "timeout_s": timeout_s,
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
        sock.settimeout(timeout_s)
        sock.connect((host, port))
        out["listening"] = True
        out["state"] = "LISTENING"
    except ConnectionRefusedError as exc:
        out["state"] = "CLOSED"
        out["error_type"] = type(exc).__name__
        out["error"] = f"{type(exc).__name__}: {exc}"
    except (socket.timeout, TimeoutError) as exc:
        out["state"] = "TIMEOUT"
        out["error_type"] = type(exc).__name__
        out["error"] = f"{type(exc).__name__}: {exc}"
    except OSError as exc:
        out["state"] = "ERROR"
        out["error_type"] = type(exc).__name__
        out["error"] = f"{type(exc).__name__}: {exc}"
    except Exception as exc:  # pragma: no cover - defensive for mocked factories
        out["state"] = "ERROR"
        out["error_type"] = type(exc).__name__
        out["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass
    return out


# ---------------------------------------------------------------------------
# Model resolution / read-only inspection
# ---------------------------------------------------------------------------


def default_model_path() -> Path:
    """Default LLC16K.plecs location via the adapter's locator function."""
    resolver = getattr(adapter, "_default_sibling_model_path", None)
    if callable(resolver):
        return Path(resolver())
    raise RuntimeError("adapter._default_sibling_model_path() is unavailable; pass --model explicitly")


def inspect_model(path: Path) -> dict[str, Any]:
    """Read-only inspection of the source model (size, SHA-256, header subset)."""
    info: dict[str, Any] = {
        "source_path": str(path),
        "exists": False,
        "is_file": False,
        "size_bytes": None,
        "sha256": None,
        "header": {},
        "model_name": None,
        "start_time_s": None,
        "time_span_s": None,
        "header_parsed": False,
        "error": None,
    }
    try:
        if not path.exists():
            info["error"] = "file_not_found"
            return info
        if not path.is_file():
            info["error"] = "not_a_file"
            return info
        info["exists"] = True
        info["is_file"] = True
        info["size_bytes"] = path.stat().st_size
        info["sha256"] = _sha256_file(path)
    except OSError as exc:
        info["error"] = f"{type(exc).__name__}: {exc}"
        return info

    try:
        header_info = adapter.inspect_plecs_header(path)
    except Exception as exc:  # pragma: no cover - adapter should not raise
        info["error"] = f"header_inspection_failed: {type(exc).__name__}: {exc}"
        return info

    fields = header_info.get("header_fields") or {}
    info["header"] = {key: fields[key] for key in HEADER_KEYS_OF_INTEREST if key in fields}
    info["header_parsed"] = bool(header_info.get("parsed"))
    name = fields.get("Name")
    info["model_name"] = name if isinstance(name, str) and name.strip() else path.stem
    info["start_time_s"] = _parse_float(fields.get("StartTime"), 0.0)
    info["time_span_s"] = _parse_float(fields.get("TimeSpan"), None)
    info["size_after"] = path.stat().st_size
    info["sha256_after"] = _sha256_file(path)
    info["read_only"] = True
    return info


# ---------------------------------------------------------------------------
# Planned RPC calls / simulate options
# ---------------------------------------------------------------------------


def build_output_times(start_time_s: float, time_span_s: float, samples: int) -> list[float]:
    """Uniform OutputTimes from start to start+span (inclusive) with ``samples`` points."""
    if samples < 2:
        raise ValueError("samples must be >= 2")
    if not (math.isfinite(start_time_s) and math.isfinite(time_span_s)) or time_span_s <= 0:
        raise ValueError("time_span_s must be finite and > 0")
    stop = start_time_s + time_span_s
    step = (stop - start_time_s) / float(samples - 1)
    values = [start_time_s + i * step for i in range(samples - 1)]
    values.append(stop)
    return values


def build_simulate_options(
    plecs_timeout_s: float,
    output_times: Sequence[float],
    *,
    time_span_s: float | None = None,
) -> dict[str, Any]:
    """optStruct passed to ``plecs.simulate`` (documented keys only).

    ``time_span_s`` is only emitted when an explicit bounded window override is
    requested; the default full-window call leaves the model header TimeSpan
    untouched and keeps the V0.1.5 option shape byte-for-byte compatible.
    """
    solver_opts: dict[str, Any] = {
        "Timeout": float(plecs_timeout_s),
        "OutputTimes": [float(t) for t in output_times],
        "OutputTimesOption": "specified",
    }
    if time_span_s is not None:
        solver_opts["TimeSpan"] = float(time_span_s)
    return {"OutputFormat": "Plain", "SolverOpts": solver_opts}


def build_renamed_model_bytes(source_bytes: bytes, new_name: str) -> tuple[bytes, dict[str, Any]]:
    """Return a copy of the model bytes whose top-level ``Name`` header is ``new_name``.

    Only the single top-level ``Name "..."`` line inside the ``Plecs { ... }`` header is
    rewritten (indentation and line ending preserved).  The source bytes are never
    modified; the unique name keeps load/simulate/close away from user-open models.
    """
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


def build_planned_calls(
    *,
    temp_copy_plan: str,
    model_name: str,
    simulate_options: dict[str, Any],
    rpc_timeout_s: float,
    sim_rpc_timeout_s: float,
) -> list[dict[str, Any]]:
    return [
        {
            "order": 1,
            "method": "plecs.load",
            "params": [temp_copy_plan],
            "params_note": "absolute path of the temporary copy whose Name header/file name is the unique <MODEL>_PMDOS_<run_id> name (never the source model)",
            "timeout_s": float(rpc_timeout_s),
            "precondition": "port 127.0.0.1:1080 listening AND --allow-rpc AND --execute",
        },
        {
            "order": 2,
            "method": "plecs.simulate",
            "params": [model_name, simulate_options],
            "params_note": "unique temporary model name (<MODEL>_PMDOS_<run_id>); optStruct is copied verbatim into the XML-RPC call",
            "timeout_s": float(sim_rpc_timeout_s),
            "timeout_note": "XML-RPC socket timeout: adapter.call_plecs_rpc (<= 5.0 s) for --sim-rpc-timeout <= 5.0, else script-local bounded XML-RPC client (<= 120 s by default, <= 620 s only with --allow-extended-sim-timeout); SolverOpts.Timeout bounds the PLECS-side run",
            "precondition": "plecs.load returned a parsed non-fault XML-RPC result",
        },
        {
            "order": 3,
            "method": "plecs.close",
            "params": [model_name],
            "params_note": "unconditional, never saves; sent only with the unique temporary model name, only after plecs.load returned a parsed non-fault result, so user-open models are never targeted",
            "timeout_s": float(rpc_timeout_s),
            "precondition": "plecs.load returned a parsed non-fault XML-RPC result (best-effort cleanup, also on simulate failure)",
        },
    ]


# ---------------------------------------------------------------------------
# Environment (read-only)
# ---------------------------------------------------------------------------


def _extract_environment(environment: dict[str, Any]) -> dict[str, Any]:
    installation = environment.get("installation") if isinstance(environment.get("installation"), dict) else {}
    executables = installation.get("executable_paths")
    rpc = environment.get("rpc") if isinstance(environment.get("rpc"), dict) else {}
    return {
        "installation": {
            "found": bool(installation.get("found")),
            "version": environment.get("version") if environment.get("version") is not None else installation.get("version"),
            "primary_executable": installation.get("primary_executable"),
            "server_executable": installation.get("server_executable"),
            "executables": list(executables) if isinstance(executables, list) else [],
            "launch_attempted": bool(installation.get("launch_attempted")),
        },
        "rpc_config": {
            "source": rpc.get("source"),
            "state": rpc.get("state", "unknown"),
            "enabled": bool(rpc.get("enabled", False)),
            "port": rpc.get("port") if isinstance(rpc.get("port"), int) and not isinstance(rpc.get("port"), bool) else None,
            "registry_key": rpc.get("registry_key"),
            "read_only": True,
            "config_modified": False,
        },
    }


def _default_environment_probe() -> dict[str, Any]:
    return adapter.probe_plecs(include_default_sibling=False, allow_network_call=False)


# ---------------------------------------------------------------------------
# RPC invocation wrapper (bounded, never raises)
# ---------------------------------------------------------------------------


def _invoke_rpc(
    rpc_call: Callable[..., dict[str, Any]],
    method: str,
    params: Sequence[Any],
    *,
    timeout_s: float,
    host: str,
    port: int,
    extra_kwargs: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], float]:
    started = time.monotonic()
    try:
        call_kwargs: dict[str, Any] = {
            "allow_network_call": True,
            "host": host,
            "port": port,
            "timeout_s": timeout_s,
        }
        if extra_kwargs:
            call_kwargs.update(extra_kwargs)
        raw = rpc_call(method, list(params), **call_kwargs)
    except Exception as exc:  # adapter never raises; protects against custom callables
        raw = {
            "status": "UNVERIFIED",
            "verified_live": False,
            "called": False,
            "network_call_attempted": False,
            "method": method,
            "error_type": type(exc).__name__,
            "error": f"{type(exc).__name__}: {exc}",
            "result": None,
        }
    elapsed = round(time.monotonic() - started, 3)
    if not isinstance(raw, dict):
        raw = {
            "status": "UNVERIFIED",
            "verified_live": False,
            "called": False,
            "network_call_attempted": False,
            "method": method,
            "error_type": "TypeError",
            "error": f"unexpected rpc result type: {type(raw).__name__}",
            "result": None,
        }
    return raw, elapsed


def _local_bounded_rpc_call(
    method: str,
    params: Sequence[Any] = (),
    *,
    allow_network_call: bool = False,
    host: str = adapter.DEFAULT_RPC_HOST,
    port: int | None = None,
    timeout_s: float = DEFAULT_RPC_TIMEOUT_S,
    max_timeout_s: float = MAX_SCRIPT_RPC_TIMEOUT_S,
    path: str = adapter.DEFAULT_RPC_PATH,
    connection_factory: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Bounded loopback XML-RPC client used only when a simulate wait exceeds 5 s.

    Mirrors ``adapter.call_plecs_rpc`` (loopback only, one request, response size
    cap, never raises) but allows a timeout up to ``max_timeout_s`` (default
    ``MAX_SCRIPT_RPC_TIMEOUT_S`` = 120 s; explicitly raised to 620 s by the CLI
    flag ``--allow-extended-sim-timeout``) so a long ``plecs.simulate`` can be
    awaited while ``SolverOpts.Timeout`` bounds the PLECS side.  Network access
    stays off unless ``allow_network_call=True``.
    """
    out: dict[str, Any] = {
        "status": "UNVERIFIED",
        "verified_live": False,
        "called": False,
        "network_call_attempted": False,
        "connected": False,
        "response_received": False,
        "method": method,
        "host": host,
        "port": port if isinstance(port, int) and not isinstance(port, bool) else None,
        "endpoint": None,
        "timeout_s": None,
        "timeout_clamped": False,
        "allow_network_call": False,
        "http_status": None,
        "result": None,
        "fault_code": None,
        "fault_string": None,
        "error": None,
        "error_type": None,
        "live_simulation_executed": False,
    }
    if not isinstance(method, str) or not method.strip():
        out["error"] = "invalid method name (must be a non-empty string)"
        out["error_type"] = "ValueError"
        return out
    if allow_network_call is not True:
        out["error"] = "blocked: allow_network_call is not True (network access is disabled by default)"
        out["error_type"] = "NetworkCallNotAllowed"
        return out
    out["allow_network_call"] = True
    if host != adapter.DEFAULT_RPC_HOST:
        out["error"] = f"blocked: only loopback host {adapter.DEFAULT_RPC_HOST} is allowed (got {host!r})"
        out["error_type"] = "ValueError"
        return out
    if isinstance(port, bool) or not isinstance(port, int) or not (1 <= port <= 65535):
        out["error"] = f"invalid port: {port!r} (expected integer 1..65535)"
        out["error_type"] = "ValueError"
        return out
    out["port"] = port
    if not isinstance(path, str) or not path.startswith("/") or "://" in path or any(c.isspace() for c in path):
        out["error"] = f"invalid RPC path: {path!r}"
        out["error_type"] = "ValueError"
        return out
    try:
        timeout_val = float(timeout_s)
    except (TypeError, ValueError):
        out["error"] = f"invalid timeout_s: {timeout_s!r}"
        out["error_type"] = "ValueError"
        return out
    if not math.isfinite(timeout_val) or timeout_val <= 0:
        out["error"] = f"invalid timeout_s: {timeout_s!r} (must be finite and > 0)"
        out["error_type"] = "ValueError"
        return out
    try:
        timeout_cap = float(max_timeout_s)
    except (TypeError, ValueError):
        out["error"] = f"invalid max_timeout_s: {max_timeout_s!r}"
        out["error_type"] = "ValueError"
        return out
    if not math.isfinite(timeout_cap) or timeout_cap < 0.05:
        out["error"] = f"invalid max_timeout_s: {max_timeout_s!r} (must be finite and >= 0.05)"
        out["error_type"] = "ValueError"
        return out
    if timeout_val < 0.05:
        timeout_val = 0.05
        out["timeout_clamped"] = True
    elif timeout_val > timeout_cap:
        timeout_val = timeout_cap
        out["timeout_clamped"] = True
    out["timeout_s"] = timeout_val
    out["max_timeout_s"] = timeout_cap
    out["endpoint"] = f"http://{host}:{port}{path}"
    try:
        request_body = xmlrpc.client.dumps(tuple(params), methodname=method, allow_none=True, encoding="utf-8").encode("utf-8")
    except Exception as exc:
        out["error"] = f"failed to encode XML-RPC request: {type(exc).__name__}: {exc}"
        out["error_type"] = type(exc).__name__
        return out
    headers = {
        "Content-Type": "text/xml; charset=utf-8",
        "Content-Length": str(len(request_body)),
        "Accept-Encoding": "identity",
        "Connection": "close",
        "User-Agent": LOCAL_RPC_USER_AGENT,
    }
    conn: Any = None
    out["network_call_attempted"] = True
    factory = connection_factory or http.client.HTTPConnection
    try:
        conn = factory(host, port, timeout=timeout_val)
        conn.request("POST", path, body=request_body, headers=headers)
        response = conn.getresponse()
        out["connected"] = True
        out["http_status"] = int(response.status)
        raw = response.read(MAX_RPC_RESPONSE_BYTES + 1)
        if len(raw) > MAX_RPC_RESPONSE_BYTES:
            out["error"] = f"response exceeded {MAX_RPC_RESPONSE_BYTES} bytes; not parsed"
            out["error_type"] = "ResponseTooLarge"
            return out
        out["response_received"] = True
        if response.status != 200:
            out["error"] = f"HTTP status {response.status} {getattr(response, 'reason', '')}".strip()
            out["error_type"] = "HTTPStatusError"
            return out
        try:
            values, _response_method = xmlrpc.client.loads(raw)
        except xmlrpc.client.Fault as exc:
            out["fault_code"] = exc.faultCode
            out["fault_string"] = exc.faultString
            out["error"] = f"XML-RPC fault {exc.faultCode}: {exc.faultString}"
            out["error_type"] = "xmlrpc.client.Fault"
            return out
        except Exception as exc:
            out["error"] = f"failed to parse XML-RPC response: {type(exc).__name__}: {exc}"
            out["error_type"] = type(exc).__name__
            return out
        out["result"] = values[0] if len(values) == 1 else list(values)
        out["called"] = True
        out["status"] = "VERIFIED_LIVE"
        out["verified_live"] = True
        return out
    except TimeoutError as exc:
        out["error_type"] = "TimeoutError"
        out["error"] = f"timeout after {timeout_val}s: {exc}"
        return out
    except xmlrpc.client.ProtocolError as exc:
        out["error_type"] = "xmlrpc.client.ProtocolError"
        if isinstance(getattr(exc, "errcode", None), int):
            out["http_status"] = exc.errcode
        out["error"] = f"XML-RPC protocol error: {exc}"
        return out
    except Exception as exc:
        out["error_type"] = type(exc).__name__
        out["error"] = f"{type(exc).__name__}: {exc}"
        return out
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


_CALL_RECORD_KEYS = (
    "status",
    "verified_live",
    "called",
    "network_call_attempted",
    "connected",
    "response_received",
    "http_status",
    "host",
    "port",
    "endpoint",
    "timeout_s",
    "timeout_clamped",
    "fault_code",
    "fault_string",
    "error_type",
    "error",
)


def _rpc_record(
    *,
    method: str,
    params_summary: Any,
    timeout_requested_s: float,
    raw: dict[str, Any],
    elapsed_s: float,
) -> dict[str, Any]:
    record: dict[str, Any] = {
        "method": method,
        "params_summary": _safe_json_value(params_summary, limit=1500),
        "timeout_s_requested": float(timeout_requested_s),
        "elapsed_s": elapsed_s,
    }
    for key in _CALL_RECORD_KEYS:
        record[key] = raw.get(key)
    if method in ("plecs.load", "plecs.close"):
        record["result"] = _safe_json_value(raw.get("result"), limit=1000)
    return record


def _rpc_parsed_ok(raw: dict[str, Any]) -> bool:
    return raw.get("status") == "VERIFIED_LIVE" and raw.get("verified_live") is True and raw.get("called") is True


# ---------------------------------------------------------------------------
# Result compaction (compact JSON summary + CSV waveform)
# ---------------------------------------------------------------------------


def _fmt_num(value: Any) -> str:
    if value is None:
        return ""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value).replace(",", "_").replace("\n", " ").strip()
    if math.isnan(number):
        return "nan"
    if math.isinf(number):
        return "inf" if number > 0 else "-inf"
    return format(number, ".9g")


def _normalize_values(values: Any, n_time: int | None) -> tuple[list[list[float]] | None, str]:
    """Normalise a PLECS Plain ``Values`` payload into rows of signal values.

    Documented shape is m x n (m timestamps, n outputs), but XML-RPC marshalling can
    deliver either row-major or column-major lists; both are accepted defensively.
    """
    if not isinstance(values, (list, tuple)) or len(values) == 0:
        return None, "not_a_matrix"
    if all(isinstance(row, (list, tuple)) for row in values):
        widths = {len(row) for row in values}
        if len(widths) != 1:
            return None, "ragged_matrix"
        n_rows = len(values)
        n_cols = len(values[0])
        if n_cols == 0:
            return None, "empty_matrix"
        if n_time is not None and n_rows == n_time:
            orientation = "rows_time_by_signal"
        elif n_time is not None and n_cols == n_time and n_rows != n_time:
            orientation = "columns_time_transposed"
        else:
            orientation = "rows_time_by_signal"
        try:
            rows = [[float(v) for v in row] for row in values]
        except (TypeError, ValueError):
            return None, "non_numeric_matrix"
        if orientation == "columns_time_transposed":
            rows = [list(col) for col in zip(*rows)]
        return rows, orientation
    # flat vector: one scalar per timestamp -> single signal
    if all(not isinstance(v, (list, tuple, dict)) for v in values):
        try:
            flat = [float(v) for v in values]
        except (TypeError, ValueError):
            return None, "non_numeric_vector"
        if n_time is not None and len(flat) != n_time and len(flat) != 1:
            return None, "vector_length_mismatch"
        if len(flat) == 1:
            return [[flat[0]]], "scalar"
        return [[v] for v in flat], "single_signal_vector"
    return None, "unsupported_values_shape"


def compact_simulate_result(
    raw_result: dict[str, Any],
    *,
    result_dir: Path,
    run_id: str,
    model_name: str,
    source_sha256: str | None,
    rpc_record: dict[str, Any] | None = None,
    raw_result_info: dict[str, Any] | None = None,
    window_info: dict[str, Any] | None = None,
    max_csv_rows: int = MAX_COMPACT_CSV_ROWS,
) -> dict[str, Any]:
    """Write compact result JSON (+ CSV waveform when parseable) and return file metadata."""
    result_dir = Path(result_dir)
    result_dir.mkdir(parents=True, exist_ok=True)

    raw_time = raw_result.get("Time")
    raw_values = raw_result.get("Values")
    times: list[float] | None = None
    if isinstance(raw_time, (list, tuple)):
        try:
            times = [float(t) for t in raw_time]
        except (TypeError, ValueError):
            times = None
    n_time = len(times) if times is not None else None
    rows, orientation = _normalize_values(raw_values, n_time)

    csv_info: dict[str, Any] | None = None
    per_signal_stats: list[dict[str, Any]] | None = None
    signal_count: int | None = len(rows[0]) if rows else None
    csv_rows = 0
    decimation_stride = 1

    if rows:
        total_rows = len(rows)
        use_times = times if (times is not None and len(times) == total_rows) else None
        keep_idx = list(range(total_rows))
        if total_rows > max_csv_rows:
            decimation_stride = int(math.ceil(total_rows / float(max_csv_rows)))
            keep_idx = list(range(0, total_rows, decimation_stride))
        if keep_idx and keep_idx[-1] != total_rows - 1:
            keep_idx.append(total_rows - 1)
        n_cols = len(rows[0])
        lines = ["time_s" + "".join(f",signal_{i + 1}" for i in range(n_cols))]
        for idx in keep_idx:
            row = rows[idx]
            time_text = _fmt_num(use_times[idx]) if use_times is not None else str(idx)
            lines.append(time_text + "," + ",".join(_fmt_num(v) for v in row))
        csv_rows = len(keep_idx)
        csv_path = result_dir / f"llc16k_sim_waveform_v015_{run_id}.csv"
        _write_text_atomic(csv_path, "\n".join(lines) + "\n")
        csv_info = {
            "role": "waveform_csv",
            "path": str(csv_path),
            "size_bytes": csv_path.stat().st_size,
            "sha256": _sha256_file(csv_path),
            "rows": csv_rows,
            "columns": n_cols + 1,
            "decimation_stride": decimation_stride,
            "numeric_format": ".9g",
            "note": "row 0..N decimated uniformly from the returned Values matrix; CSV formatting loses precision beyond 9 significant digits",
        }
        if n_cols <= 128:
            per_signal_stats = []
            for col in range(n_cols):
                column = [r[col] for r in rows if math.isfinite(r[col])]
                if column:
                    per_signal_stats.append(
                        {
                            "signal": f"signal_{col + 1}",
                            "min": min(column),
                            "max": max(column),
                            "mean": sum(column) / len(column),
                            "last": column[-1],
                        }
                    )
                else:
                    per_signal_stats.append({"signal": f"signal_{col + 1}", "min": None, "max": None, "mean": None, "last": None})

    summary: dict[str, Any] = {
        "schema_version": RESULT_SCHEMA_VERSION,
        "generated_at": _utc_now_iso(),
        "run_id": run_id,
        "model_name": model_name,
        "source_model_sha256": source_sha256,
        "simulation_window": window_info,
        "verification_status": "UNVERIFIED",
        "verification_note": (
            "The XML-RPC plecs.simulate call returned a parsed result containing Time and Values. "
            "No convergence, tolerance, energy-balance or accuracy check was performed; this is not a "
            "verified simulation result and hardware remains NOT_RELEASED."
        ),
        "result_shape": {
            "time_key_present": "Time" in raw_result,
            "values_key_present": "Values" in raw_result,
            "time_count": n_time,
            "signal_count": signal_count,
            "values_orientation": orientation,
            "csv_rows": csv_rows,
            "decimation_stride": decimation_stride,
            "time_first_s": times[0] if times else None,
            "time_last_s": times[-1] if times else None,
        },
        "per_signal_stats": per_signal_stats,
        "raw_result": raw_result_info,
        "simulate_rpc": rpc_record,
        "waveform_csv": csv_info,
        "other_result_keys": sorted(str(k) for k in raw_result.keys() if k not in ("Time", "Values"))[:20],
    }
    json_path = result_dir / f"llc16k_sim_result_v015_{run_id}.json"
    _write_text_atomic(json_path, json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
    files: list[dict[str, Any]] = []
    if csv_info is not None:
        files.append({k: csv_info[k] for k in ("role", "path", "size_bytes", "sha256", "rows", "columns", "decimation_stride")})
    files.append(
        {
            "role": "result_json",
            "path": str(json_path),
            "size_bytes": json_path.stat().st_size,
            "sha256": _sha256_file(json_path),
        }
    )
    return {"files": files, "summary": summary, "parse_ok": rows is not None}


def _json_safe_number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _rms_or_none(values: Sequence[float]) -> float | None:
    finite = [v for v in values if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v))]
    if not finite:
        return None
    return math.sqrt(math.fsum(float(v) * float(v) for v in finite) / float(len(finite)))


def _long_signal_stats(
    column: Sequence[float],
    times: Sequence[float] | None,
    *,
    local_fraction: float = 0.10,
) -> dict[str, Any]:
    """Descriptive statistics for one returned signal column (no validation claim)."""
    n_total = len(column)
    finite_pairs = [(idx, float(value)) for idx, value in enumerate(column) if math.isfinite(float(value))]
    out: dict[str, Any] = {
        "sample_count": n_total,
        "finite_count": len(finite_pairs),
        "start": None,
        "end": None,
        "min": None,
        "max": None,
        "peak_abs": None,
        "peak_signed": None,
        "peak_index": None,
        "peak_time_s": None,
        "mean": None,
        "rms": None,
        "head_window_samples": 0,
        "head_rms_10pct": None,
        "tail_window_samples": 0,
        "tail_rms_10pct": None,
    }
    if not finite_pairs:
        return out
    values = [value for _idx, value in finite_pairs]
    peak_abs, peak_idx = max(((abs(value), idx) for idx, value in finite_pairs), key=lambda item: (item[0], -item[1]))
    peak_time = None
    if times is not None and peak_idx < len(times) and math.isfinite(float(times[peak_idx])):
        peak_time = float(times[peak_idx])
    local_k = max(1, int(math.ceil(n_total * local_fraction)))
    head = [float(v) for v in column[:local_k] if math.isfinite(float(v))]
    tail = [float(v) for v in column[-local_k:] if math.isfinite(float(v))]
    out.update(
        {
            "start": _json_safe_number(column[0]),
            "end": _json_safe_number(column[-1]),
            "min": min(values),
            "max": max(values),
            "peak_abs": peak_abs,
            "peak_signed": _json_safe_number(column[peak_idx]),
            "peak_index": int(peak_idx),
            "peak_time_s": peak_time,
            "mean": math.fsum(values) / float(len(values)),
            "rms": math.sqrt(math.fsum(value * value for value in values) / float(len(values))),
            "head_window_samples": local_k,
            "head_rms_10pct": _rms_or_none(head),
            "tail_window_samples": local_k,
            "tail_rms_10pct": _rms_or_none(tail),
        }
    )
    return out


def _format_compact_csv_rows(
    times: Sequence[float] | None,
    rows: Sequence[Sequence[float]],
    *,
    max_csv_rows: int,
) -> tuple[str, int, int, int]:
    total_rows = len(rows)
    keep_idx = list(range(total_rows))
    decimation_stride = 1
    if total_rows > max_csv_rows:
        decimation_stride = int(math.ceil(total_rows / float(max_csv_rows)))
        keep_idx = list(range(0, total_rows, decimation_stride))
    if keep_idx and keep_idx[-1] != total_rows - 1:
        keep_idx.append(total_rows - 1)
    n_cols = len(rows[0])
    use_times = times if (times is not None and len(times) == total_rows) else None
    lines = ["time_s" + "".join(f",signal_{i + 1}" for i in range(n_cols))]
    for idx in keep_idx:
        row = rows[idx]
        time_text = _fmt_num(use_times[idx]) if use_times is not None else str(idx)
        lines.append(time_text + "," + ",".join(_fmt_num(v) for v in row))
    return "\n".join(lines) + "\n", len(keep_idx), decimation_stride, n_cols


def compact_long_simulate_result(
    raw_result: dict[str, Any],
    *,
    summary_output: str | Path,
    waveform_output: str | Path | None = None,
    waveform_max_bytes: int = DEFAULT_LONG_WAVEFORM_MAX_BYTES,
    run_id: str,
    model_name: str,
    source_sha256: str | None,
    source_model_path: str | None = None,
    temp_copy_sha256: str | None = None,
    temp_copy_expected_sha256: str | None = None,
    rpc_calls: Sequence[dict[str, Any]] | None = None,
    raw_result_info: dict[str, Any] | None = None,
    window_info: dict[str, Any] | None = None,
    max_csv_rows: int = MAX_COMPACT_CSV_ROWS,
) -> dict[str, Any]:
    """Write the compact V0.1.6 live-waveform summary (+ optional small CSV).

    This is an opt-in long-run output mode.  The summary is purely descriptive:
    a parsed XML-RPC ``Time``/``Values`` payload proves only that a live waveform
    response was returned.  Convergence, energy balance, tolerance, accuracy and
    sign/name interpretation are NOT checked; status stays
    ``UNVERIFIED_LIVE_WAVEFORM_RETURNED`` and hardware stays ``NOT_RELEASED``.
    """
    summary_path = Path(summary_output)
    waveform_path = Path(waveform_output) if waveform_output is not None else None
    if waveform_path is not None and waveform_path.resolve() == summary_path.resolve():
        raise ValueError("summary_output and waveform_output must be different paths")
    try:
        max_waveform_bytes = int(waveform_max_bytes)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"invalid waveform_max_bytes: {waveform_max_bytes!r}") from exc
    if max_waveform_bytes <= 0:
        raise ValueError("waveform_max_bytes must be > 0")

    raw_time = raw_result.get("Time")
    raw_values = raw_result.get("Values")
    times: list[float] | None = None
    if isinstance(raw_time, (list, tuple)):
        try:
            times = [float(t) for t in raw_time]
        except (TypeError, ValueError):
            times = None
    n_time = len(times) if times is not None else None
    rows, orientation = _normalize_values(raw_values, n_time)
    parse_ok = rows is not None
    sample_count = len(rows) if rows is not None else None
    signal_count = len(rows[0]) if rows is not None and rows else None
    valid_times = times if (times is not None and rows is not None and len(times) == len(rows)) else None

    time_finite_count = None
    time_monotonic_non_decreasing = None
    time_step_min_s = None
    time_step_max_s = None
    if times is not None:
        finite_times = [t for t in times if math.isfinite(t)]
        time_finite_count = len(finite_times)
        if len(finite_times) >= 2:
            diffs = [b - a for a, b in zip(finite_times, finite_times[1:])]
            time_monotonic_non_decreasing = all(d >= 0.0 for d in diffs)
            time_step_min_s = min(diffs)
            time_step_max_s = max(diffs)

    per_signal_stats: list[dict[str, Any]] = []
    if rows is not None and rows:
        for col in range(min(len(rows[0]), MAX_LONG_SUMMARY_SIGNALS)):
            column = [row[col] for row in rows]
            stats = _long_signal_stats(column, valid_times)
            per_signal_stats.append({"signal": f"signal_{col + 1}", **stats})

    waveform_meta: dict[str, Any] = {
        "requested": waveform_path is not None,
        "written": False,
        "max_size_bytes": max_waveform_bytes,
        "max_size_strictly_less_than": max_waveform_bytes,
        "numeric_format": ".9g",
    }
    waveform_sample_rows: list[dict[str, Any]] | None = None
    result_files: list[dict[str, Any]] = []
    if rows is not None and rows:
        csv_text, csv_rows, decimation_stride, n_cols = _format_compact_csv_rows(
            times, rows, max_csv_rows=max_csv_rows
        )
        csv_bytes = csv_text.encode("utf-8")
        waveform_meta.update(
            {
                "rows": csv_rows,
                "columns": n_cols + 1,
                "decimation_stride": decimation_stride,
                "would_be_size_bytes": len(csv_bytes),
            }
        )
        if waveform_path is not None and len(csv_bytes) < max_waveform_bytes:
            _write_text_atomic(waveform_path, csv_text)
            waveform_meta.update(
                {
                    "written": True,
                    "path": str(waveform_path),
                    "size_bytes": waveform_path.stat().st_size,
                    "sha256": _sha256_file(waveform_path),
                    "note": (
                        "compact CSV formatted with .9g and uniformly decimated only if rows exceed "
                        f"{max_csv_rows}; row 0..N is from the real returned Values matrix"
                    ),
                }
            )
            result_files.append(
                {
                    "role": "waveform_csv",
                    "path": str(waveform_path),
                    "size_bytes": waveform_path.stat().st_size,
                    "sha256": waveform_meta["sha256"],
                    "rows": csv_rows,
                    "columns": n_cols + 1,
                    "decimation_stride": decimation_stride,
                }
            )
        elif waveform_path is None:
            waveform_meta["reason"] = "no_waveform_output_path_requested"
            waveform_meta["note"] = "no CSV path was requested; descriptive statistics are retained in this summary"
        else:
            waveform_meta["reason"] = "compact_csv_not_below_max_bytes"
            waveform_meta["note"] = (
                "compact CSV was NOT written to the artifact path because its UTF-8 size is not strictly "
                "less than max_size_bytes; per-signal statistics and a small sampled-row preview are retained"
            )
            total_rows = len(rows)
            sample_idx = sorted({0, total_rows // 4, total_rows // 2, (3 * total_rows) // 4, total_rows - 1})
            waveform_sample_rows = []
            for idx in sample_idx:
                row = rows[idx]
                waveform_sample_rows.append(
                    {
                        "index": idx,
                        "time_s": _json_safe_number(valid_times[idx]) if valid_times is not None else None,
                        "values": [_json_safe_number(v) for v in row],
                    }
                )

    rpc_call_summaries: list[dict[str, Any]] = []
    rpc_elapsed: dict[str, Any] = {"load": None, "simulate": None, "close": None, "total_all_recorded_calls": 0.0}
    for record in rpc_calls or []:
        if not isinstance(record, dict):
            continue
        method = record.get("method")
        elapsed = record.get("elapsed_s")
        item: dict[str, Any] = {
            "method": method,
            "params_summary": _safe_json_value(record.get("params_summary"), limit=1500),
            "timeout_s_requested": record.get("timeout_s_requested"),
            "timeout_s": record.get("timeout_s"),
            "timeout_clamped": record.get("timeout_clamped"),
            "elapsed_s": elapsed,
            "status": record.get("status"),
            "called": record.get("called"),
            "verified_live": record.get("verified_live"),
            "network_call_attempted": record.get("network_call_attempted"),
            "connected": record.get("connected"),
            "response_received": record.get("response_received"),
            "fault_code": record.get("fault_code"),
            "fault_string": record.get("fault_string"),
            "error_type": record.get("error_type"),
            "error": record.get("error"),
        }
        if "result" in record:
            item["result"] = _safe_json_value(record.get("result"), limit=200)
        if "result_received" in record:
            item["result_received"] = record.get("result_received")
        rpc_call_summaries.append(item)
        if isinstance(elapsed, (int, float)) and not isinstance(elapsed, bool) and math.isfinite(float(elapsed)):
            rpc_elapsed["total_all_recorded_calls"] = float(rpc_elapsed["total_all_recorded_calls"]) + float(elapsed)
            if method == "plecs.load":
                rpc_elapsed["load"] = float(elapsed)
            elif method == "plecs.simulate":
                rpc_elapsed["simulate"] = float(elapsed)
            elif method == "plecs.close":
                rpc_elapsed["close"] = float(elapsed)

    partial_window = bool(
        isinstance(window_info, dict) and window_info.get("covers_full_model_header_window") is False
    )
    summary_status = PARTIAL_WAVEFORM_STATUS if partial_window else LONG_SUMMARY_STATUS
    first_time = _json_safe_number(times[0]) if times else None
    last_time = _json_safe_number(times[-1]) if times else None
    model_start_time = _json_safe_number(window_info.get("start_time_s")) if isinstance(window_info, dict) else None
    begins_at_model_start = bool(
        first_time is not None and model_start_time is not None and abs(first_time - model_start_time) <= 1e-12
    )
    startup_transient = {
        "time_first_s": first_time,
        "time_last_s": last_time,
        "window_duration_s": (last_time - first_time) if (first_time is not None and last_time is not None) else None,
        "model_start_time_s": model_start_time,
        "includes_model_start": begins_at_model_start,
        "startup_transient_complete": "UNVERIFIED",
        "note": (
            "Descriptive only: whether the returned samples begin at the model StartTime is derived from the "
            "returned Time vector; whether a startup transient is present/decayed, whether steady state was "
            "reached and whether the samples are numerically converged are NOT verified by any settling, "
            "tolerance or energy-balance check."
        ),
    }
    if partial_window:
        verification_note = (
            "The live XML-RPC plecs.simulate call returned a parsed result containing Time and Values for an "
            "explicitly bounded PARTIAL WINDOW only (shorter than the model header TimeSpan). No convergence, "
            "steady-state, tolerance, energy-balance, accuracy or physical-validity check was performed; the "
            "returned samples may be dominated by the startup transient, are not a full-run/steady-state "
            "result, and hardware remains NOT_RELEASED."
        )
    else:
        verification_note = (
            "The live XML-RPC plecs.simulate call returned a parsed result containing Time and Values. "
            "No convergence, tolerance, energy-balance, accuracy or physical-validity check was performed; "
            "this is only a returned live waveform summary, not a verified physical simulation result, "
            "and hardware remains NOT_RELEASED."
        )
    limitations = [
        "Returned Time/Values prove only that a live XML-RPC simulation response was parsed; convergence, tolerance, energy balance, model validity and physical accuracy were NOT checked.",
        "Statistics are descriptive summaries of the raw returned samples; signals are labelled positionally as signal_1..signal_N and absolute sample peaks are not interpreted as physical ratings.",
        "The compact CSV (when written) uses .9g formatting and is not the raw response; the raw response was hashed and removed with the temporary directory.",
    ]
    if partial_window:
        limitations.extend(
            [
                "PARTIAL WINDOW: SolverOpts.TimeSpan was shorter than the model header TimeSpan; returned samples cover only this bounded local window and are NOT a full-run or steady-state result.",
                "Whether the samples are dominated by the startup transient, have reached periodic steady state, or are numerically converged is UNVERIFIED.",
                "1001 specified OutputTimes may alias switching ripple; all physical and numerical validation remains UNVERIFIED and hardware remains NOT_RELEASED.",
            ]
        )
    else:
        limitations.append(
            "1001 specified OutputTimes may alias switching ripple; all physical and numerical validation remains UNVERIFIED and hardware remains NOT_RELEASED."
        )

    summary: dict[str, Any] = {
        "schema_version": LONG_SUMMARY_SCHEMA_VERSION,
        "generated_at": _utc_now_iso(),
        "status": summary_status,
        "verification_status": "UNVERIFIED",
        "window_classification": PARTIAL_WINDOW_CLASSIFICATION if partial_window else FULL_WINDOW_CLASSIFICATION,
        "partial_window": partial_window,
        "physical_verification": "UNVERIFIED",
        "hardware_release": "NOT_RELEASED",
        "validation_flags": {
            "convergence_checked": False,
            "steady_state_checked": False,
            "energy_balance_checked": False,
            "accuracy_checked": False,
            "startup_transient_complete_checked": False,
        },
        "verification_note": verification_note,
        "startup_transient": startup_transient,
        "run_id": run_id,
        "source_model": {
            "source_path": source_model_path,
            "sha256": source_sha256,
        },
        "temp_model": {
            "model_name": model_name,
            "temp_copy_sha256_before": temp_copy_sha256,
            "temp_copy_expected_sha256": temp_copy_expected_sha256,
        },
        "simulation_window": window_info,
        "rpc": {
            "methods": [item.get("method") for item in rpc_call_summaries],
            "calls": rpc_call_summaries,
            "elapsed_s": rpc_elapsed,
        },
        "output": {
            "parse_ok": parse_ok,
            "time_count": n_time,
            "output_points": n_time if n_time is not None else sample_count,
            "sample_count": sample_count,
            "signal_count": signal_count,
            "values_orientation": orientation,
            "time_first_s": _json_safe_number(times[0]) if times else None,
            "time_last_s": _json_safe_number(times[-1]) if times else None,
            "time_finite_count": time_finite_count,
            "time_monotonic_non_decreasing": time_monotonic_non_decreasing,
            "time_step_min_s": time_step_min_s,
            "time_step_max_s": time_step_max_s,
        },
        "statistics": {
            "definitions": {
                "signal_labels": "signal_1..signal_N are positional columns of Values (Plain payload carries no signal names)",
                "start": "first returned sample of the column",
                "end": "last returned sample of the column",
                "peak_signed": "signed sample value at the first maximum-absolute-value index",
                "peak_abs": "maximum absolute sample value",
                "rms": "root mean square over all finite samples",
                "head_rms_10pct": "RMS over the first max(1, ceil(0.10 * sample_count)) samples",
                "tail_rms_10pct": "RMS over the last max(1, ceil(0.10 * sample_count)) samples (local RMS)",
                "local_fraction_each_end": 0.10,
            },
            "per_signal": per_signal_stats,
            "signals_total": signal_count,
            "signals_truncated": bool(signal_count is not None and signal_count > MAX_LONG_SUMMARY_SIGNALS),
        },
        "waveform_csv": waveform_meta,
        "raw_result": {
            **(raw_result_info or {}),
            "disposition": (
                "The raw RPC response was stored only in the temporary directory for SHA-256/size recording and is "
                "removed with the temporary directory after compaction (unless --keep-temp); see the run JSON "
                "execution.cleanup for actual deletion/kept state and the full cleanup manifest."
            ),
        },
        "other_result_keys": sorted(str(k) for k in raw_result.keys() if k not in ("Time", "Values"))[:20],
        "limitations": limitations,
    }
    if waveform_sample_rows is not None:
        summary["waveform_csv"]["sample_rows"] = waveform_sample_rows

    _write_text_atomic(summary_path, json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
    summary_size = summary_path.stat().st_size
    summary_sha = _sha256_file(summary_path)
    result_files.append(
        {
            "role": "result_json",
            "path": str(summary_path),
            "size_bytes": summary_size,
            "sha256": summary_sha,
        }
    )
    return {"files": result_files, "summary": summary, "parse_ok": parse_ok}


# ---------------------------------------------------------------------------
# Core flow
# ---------------------------------------------------------------------------


def _next_steps_for(status: str, block_code: str | None) -> list[str]:
    steps: list[str] = []
    if block_code == BLOCKED_PORT_NOT_LISTENING:
        steps.append(
            f"Observed: nothing is listening on {adapter.DEFAULT_RPC_HOST}:{adapter.DEFAULT_RPC_PORT}; "
            "no model was copied and no RPC was attempted. Existing PLECS processes were not touched."
        )
    elif block_code == BLOCKED_DRY_RUN:
        steps.append(
            "Observed: the RPC port is listening and this was a dry run; nothing was copied or sent. "
            "Re-run with --allow-rpc --execute to attempt the bounded simulation (the temp copy uses a unique model name, "
            "so open user models are not touched)."
        )
    elif block_code == BLOCKED_RPC_NOT_AUTHORIZED:
        steps.append(
            "Observed: the RPC port is listening and --execute was passed without --allow-rpc; "
            "nothing was copied or sent. Re-run with --allow-rpc --execute to authorize."
        )
    elif block_code in (BLOCKED_MODEL_NOT_FOUND, BLOCKED_MODEL_HEADER_INVALID):
        steps.append("Observed: the source model is missing/unreadable or lacks a usable TimeSpan header; pass --model or check the file; nothing was copied or sent.")
    elif status == STATUS_UNVERIFIED:
        steps.append(
            "Observed: plecs.simulate returned a parsed result with Time/Values, which was compacted to JSON/CSV; "
            "this is UNVERIFIED (no convergence/accuracy check) and hardware remains NOT_RELEASED."
        )
    elif status == STATUS_FAILED:
        steps.append("Observed: an execution attempt failed; see execution.rpc_calls / execution.error for the real error. The temporary directory was cleaned up.")
    steps.extend(NEXT_STEPS)
    return steps


def run_llc_sim(
    *,
    allow_rpc: bool = False,
    execute: bool = False,
    model_path: str | Path | None = None,
    model_name: str | None = None,
    temp_model_name: str | None = None,
    temp_root: str | Path = DEFAULT_TEMP_ROOT,
    result_dir: str | Path = DEFAULT_RESULT_DIR,
    port_probe_timeout_s: float = DEFAULT_PORT_PROBE_TIMEOUT_S,
    rpc_timeout_s: float = DEFAULT_RPC_TIMEOUT_S,
    sim_rpc_timeout_s: float = DEFAULT_SIM_RPC_TIMEOUT_S,
    sim_rpc_timeout_cap_s: float = MAX_SCRIPT_RPC_TIMEOUT_S,
    plecs_timeout_s: float = DEFAULT_PLECS_SOLVER_TIMEOUT_S,
    output_samples: int = DEFAULT_OUTPUT_SAMPLES,
    time_span_override_s: float | None = None,
    long_summary_output: str | Path | None = None,
    long_waveform_output: str | Path | None = None,
    long_waveform_max_bytes: int = DEFAULT_LONG_WAVEFORM_MAX_BYTES,
    keep_temp: bool = False,
    port_probe: Callable[..., dict[str, Any]] | None = None,
    environment_probe: Callable[[], dict[str, Any]] | None = None,
    rpc_call: Callable[..., dict[str, Any]] | None = None,
    write_copy: Callable[[Path, bytes], Any] | None = None,
) -> dict[str, Any]:
    """Build the plan and, only when every gate passes, execute the bounded simulation."""
    host = adapter.DEFAULT_RPC_HOST
    port = adapter.DEFAULT_RPC_PORT
    generated_at = _utc_now_iso()
    run_id = _new_run_id()
    run_started_monotonic = time.monotonic()
    temp_root_path = Path(temp_root)
    result_dir_path = Path(result_dir)
    try:
        sim_rpc_timeout_cap = float(sim_rpc_timeout_cap_s)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"sim_rpc_timeout_cap_s must be a finite number >= 0.05: {sim_rpc_timeout_cap_s!r}") from exc
    if not math.isfinite(sim_rpc_timeout_cap) or sim_rpc_timeout_cap < 0.05:
        raise ValueError(f"sim_rpc_timeout_cap_s must be a finite number >= 0.05: {sim_rpc_timeout_cap_s!r}")

    port_fn = port_probe or probe_tcp_port
    env_fn = environment_probe or _default_environment_probe
    rpc_fn = rpc_call or adapter.call_plecs_rpc
    write_fn = write_copy or (lambda dst, data: Path(dst).write_bytes(data))

    env_error: str | None = None
    try:
        environment = _extract_environment(env_fn() or {})
    except Exception as exc:
        environment = _extract_environment({})
        env_error = f"{type(exc).__name__}: {exc}"

    port_check = dict(port_fn(host=host, port=port, timeout_s=port_probe_timeout_s) or {})
    port_check.setdefault("host", host)
    port_check.setdefault("port", port)
    listening = bool(port_check.get("listening"))

    resolved_model = Path(model_path) if model_path is not None else default_model_path()
    model = inspect_model(resolved_model)
    effective_model_name = model_name or model.get("model_name") or resolved_model.stem
    safe_base = re.sub(r"[^A-Za-z0-9_]", "_", str(model.get("model_name") or effective_model_name)) or "MODEL"
    # Unique temp model name so load/simulate/close can never target a user-open model.
    temp_model = temp_model_name or f"{safe_base}_PMDOS_{run_id}"

    start_time_s = model.get("start_time_s")
    header_time_span_s = model.get("time_span_s")
    using_override = time_span_override_s is not None
    effective_time_span_s = float(time_span_override_s) if using_override else header_time_span_s
    output_times: list[float] | None = None
    if (
        start_time_s is not None
        and effective_time_span_s is not None
        and math.isfinite(float(effective_time_span_s))
        and float(effective_time_span_s) > 0
    ):
        output_times = build_output_times(float(start_time_s), float(effective_time_span_s), int(output_samples))
    simulate_options = (
        build_simulate_options(
            plecs_timeout_s,
            output_times,
            time_span_s=float(effective_time_span_s) if using_override and effective_time_span_s is not None else None,
        )
        if output_times is not None
        else None
    )
    window_info: dict[str, Any] | None = None
    if output_times is not None and simulate_options is not None:
        full_window = bool(
            header_time_span_s is not None and abs(float(effective_time_span_s) - float(header_time_span_s)) <= 1e-12
        )
        window_info = {
            "start_time_s": float(start_time_s),
            "time_span_s": float(effective_time_span_s),
            "stop_time_s": float(start_time_s) + float(effective_time_span_s),
            "source": "cli_override" if using_override else "model_header",
            "solver_opts_timespan_field_sent": bool(using_override),
            "solver_opts_timespan_s": float(effective_time_span_s) if using_override else None,
            "model_header_time_span_s": header_time_span_s,
            "covers_full_model_header_window": full_window,
            "output_times_points": len(output_times),
            "note": (
                "SolverOpts.TimeSpan equals the model header TimeSpan (full model window requested)"
                if full_window
                else "BOUNDED PARTIAL WINDOW: shorter than the model header TimeSpan; returned data covers only this window and is not a full-run/steady-state result"
            ),
        }

    temp_dir_template = str(temp_root_path / f"{TEMP_PREFIX}<run_id>")
    if temp_model_name:
        temp_copy_template = str(Path(temp_dir_template) / f"{temp_model_name}.plecs")
    else:
        temp_copy_template = str(Path(temp_dir_template) / f"{safe_base}_PMDOS_<run_id>.plecs")
    planned_calls: list[dict[str, Any]] = []
    if simulate_options is not None:
        planned_calls = build_planned_calls(
            temp_copy_plan=temp_copy_template,
            model_name=temp_model,
            simulate_options=simulate_options,
            rpc_timeout_s=rpc_timeout_s,
            sim_rpc_timeout_s=sim_rpc_timeout_s,
        )

    execution: dict[str, Any] = {
        "attempted": False,
        "run_id": run_id,
        "temp_root": str(temp_root_path),
        "temp_dir_template": temp_dir_template,
        "temp_copy_template": temp_copy_template,
        "temp_dir": None,
        "temp_copy": None,
        "temp_model_name": None,
        "planned_temp_model_name": temp_model,
        "model_rename": None,
        "temp_copy_expected_sha256": None,
        "temp_copy_sha256_before": None,
        "temp_copy_sha256_after": None,
        "source_sha256_after": None,
        "simulate_client": None,
        "result_mode": "long_v016" if long_summary_output is not None else "default_v015",
        "raw_result_file": None,
        "rpc_calls": [],
        "result_files": [],
        "result_summary": None,
        "cleanup": None,
        "error": None,
        "wall_elapsed_s": None,
    }

    status = STATUS_BLOCKED
    block_code: str | None = None
    simulation_result_received = False
    live_simulation_executed = False
    rpc_call_attempted = False

    warnings: list[str] = []
    if env_error:
        warnings.append(f"read-only environment probe failed: {env_error}")
    if model.get("exists") and model.get("sha256") != model.get("sha256_after"):
        warnings.append("source model SHA-256 changed during read-only inspection; it may be modified concurrently")

    # ---- gates -----------------------------------------------------------
    if not listening:
        status = STATUS_BLOCKED
        block_code = BLOCKED_PORT_NOT_LISTENING
    elif not execute:
        status = STATUS_BLOCKED
        block_code = BLOCKED_DRY_RUN
    elif not allow_rpc:
        status = STATUS_BLOCKED
        block_code = BLOCKED_RPC_NOT_AUTHORIZED
    elif not model.get("is_file") or not model.get("sha256"):
        status = STATUS_BLOCKED
        block_code = BLOCKED_MODEL_NOT_FOUND
    elif output_times is None or simulate_options is None:
        status = STATUS_BLOCKED
        block_code = BLOCKED_MODEL_HEADER_INVALID
    else:
        # ---- execution (all gates passed) --------------------------------
        execution["attempted"] = True
        temp_dir: Path | None = None
        temp_copy: Path | None = None
        raw_sim_result: dict[str, Any] | None = None
        simulate_record: dict[str, Any] | None = None
        load_ok = False
        try:
            temp_root_path.mkdir(parents=True, exist_ok=True)
            if not temp_root_path.is_dir():
                raise NotADirectoryError(f"temp root is not a directory: {temp_root_path}")
            temp_dir = Path(tempfile.mkdtemp(prefix=TEMP_PREFIX, dir=str(temp_root_path)))
            temp_copy = temp_dir / f"{temp_model}.plecs"
            execution["temp_dir"] = str(temp_dir)
            execution["temp_copy"] = str(temp_copy)
            execution["temp_model_name"] = temp_model

            copy_ready = False
            source_bytes = resolved_model.read_bytes()
            source_sha_read = hashlib.sha256(source_bytes).hexdigest()
            if source_sha_read != model["sha256"]:
                status = STATUS_FAILED
                block_code = FAILED_TEMP_COPY_HASH_MISMATCH
                execution["error"] = "source model SHA-256 changed between inspection and copy; no RPC was attempted"
            else:
                try:
                    temp_bytes, rename_info = build_renamed_model_bytes(source_bytes, temp_model)
                except Exception as exc:
                    status = STATUS_FAILED
                    block_code = FAILED_TEMP_COPY_RENAME
                    execution["error"] = f"could not create the uniquely named temp copy: {type(exc).__name__}: {exc}"
                else:
                    temp_expected_sha = hashlib.sha256(temp_bytes).hexdigest()
                    execution["model_rename"] = rename_info
                    execution["temp_copy_expected_sha256"] = temp_expected_sha
                    write_fn(temp_copy, temp_bytes)
                    copy_sha = _sha256_file(temp_copy)
                    source_sha_after_copy = _sha256_file(resolved_model)
                    execution["temp_copy_sha256_before"] = copy_sha
                    execution["source_sha256_after"] = source_sha_after_copy
                    if copy_sha != temp_expected_sha or source_sha_after_copy != model["sha256"]:
                        status = STATUS_FAILED
                        block_code = FAILED_TEMP_COPY_HASH_MISMATCH
                        execution["error"] = (
                            "SHA-256 verification failed for the temporary copy or source model; no RPC was attempted"
                        )
                    else:
                        copy_ready = True

            if copy_ready:
                # 1) plecs.load on the verified, uniquely named temp copy
                load_raw, load_elapsed = _invoke_rpc(
                    rpc_fn, "plecs.load", [str(temp_copy)], timeout_s=float(rpc_timeout_s), host=host, port=port
                )
                load_record = _rpc_record(
                    method="plecs.load",
                    params_summary={"path": str(temp_copy)},
                    timeout_requested_s=rpc_timeout_s,
                    raw=load_raw,
                    elapsed_s=load_elapsed,
                )
                if load_raw.get("network_call_attempted"):
                    rpc_call_attempted = True
                execution["rpc_calls"].append(load_record)

                if not _rpc_parsed_ok(load_raw):
                    status = STATUS_FAILED
                    block_code = FAILED_RPC_LOAD_TIMEOUT if load_raw.get("error_type") == "TimeoutError" else FAILED_RPC_LOAD
                    execution["error"] = f"plecs.load failed: {load_raw.get('error') or load_raw.get('fault_string') or load_raw.get('status')}"
                else:
                    load_ok = True
                    sim_extra_kwargs: dict[str, Any] | None = None
                    if float(sim_rpc_timeout_s) > float(adapter.MAX_RPC_TIMEOUT_S) + 1e-9:
                        sim_invoker: Callable[..., dict[str, Any]] = _local_bounded_rpc_call
                        execution["simulate_client"] = "script_local_bounded_xmlrpc"
                        sim_extra_kwargs = {"max_timeout_s": sim_rpc_timeout_cap}
                    else:
                        sim_invoker = rpc_fn
                        execution["simulate_client"] = "adapter.call_plecs_rpc"
                    try:
                        # 2) plecs.simulate (unique temp model name only)
                        sim_raw, sim_elapsed = _invoke_rpc(
                            sim_invoker,
                            "plecs.simulate",
                            [temp_model, simulate_options],
                            timeout_s=float(sim_rpc_timeout_s),
                            host=host,
                            port=port,
                            extra_kwargs=sim_extra_kwargs,
                        )
                        if sim_raw.get("network_call_attempted"):
                            rpc_call_attempted = True
                        solver_opts_summary: dict[str, Any] = {
                            "Timeout": simulate_options["SolverOpts"]["Timeout"],
                        }
                        if "TimeSpan" in simulate_options["SolverOpts"]:
                            solver_opts_summary["TimeSpan"] = simulate_options["SolverOpts"]["TimeSpan"]
                        solver_opts_summary["OutputTimes"] = f"<{len(output_times)} linspace points {output_times[0]}..{output_times[-1]} s>"
                        solver_opts_summary["OutputTimesOption"] = simulate_options["SolverOpts"]["OutputTimesOption"]
                        sim_params_summary = [
                            temp_model,
                            {
                                "OutputFormat": simulate_options["OutputFormat"],
                                "SolverOpts": solver_opts_summary,
                            },
                        ]
                        simulate_record = _rpc_record(
                            method="plecs.simulate",
                            params_summary=sim_params_summary,
                            timeout_requested_s=sim_rpc_timeout_s,
                            raw=sim_raw,
                            elapsed_s=sim_elapsed,
                        )
                        sim_result = sim_raw.get("result")
                        simulate_record["result_received"] = None
                        if _rpc_parsed_ok(sim_raw):
                            if isinstance(sim_result, dict) and "Time" in sim_result and "Values" in sim_result:
                                raw_sim_result = sim_result
                                simulation_result_received = True
                                live_simulation_executed = True
                                status = STATUS_UNVERIFIED
                                block_code = None
                                simulate_record["result_received"] = True
                                simulate_record["result_top_level_keys"] = sorted(str(k) for k in sim_result.keys())[:20]
                            else:
                                status = STATUS_FAILED
                                block_code = FAILED_SIMULATE_UNEXPECTED_RESULT
                                simulate_record["result_received"] = False
                                simulate_record["unexpected_result"] = _safe_json_value(sim_result, limit=1000)
                                execution["error"] = (
                                    "plecs.simulate returned a parsed result without a Time/Values mapping; "
                                    "not treated as a simulation result"
                                )
                        elif sim_raw.get("error_type") == "TimeoutError":
                            status = STATUS_FAILED
                            block_code = FAILED_RPC_SIMULATE_TIMEOUT
                            simulate_record["result_received"] = False
                            execution["error"] = f"plecs.simulate timed out: {sim_raw.get('error')}"
                        else:
                            status = STATUS_FAILED
                            block_code = FAILED_RPC_SIMULATE
                            simulate_record["result_received"] = False
                            execution["error"] = (
                                f"plecs.simulate failed: {sim_raw.get('error') or sim_raw.get('fault_string') or sim_raw.get('status')}"
                            )
                        execution["rpc_calls"].append(simulate_record)
                    finally:
                        # 3) plecs.close - only with the unique temp model name loaded from the temp copy
                        close_raw, close_elapsed = _invoke_rpc(
                            rpc_fn, "plecs.close", [temp_model], timeout_s=float(rpc_timeout_s), host=host, port=port
                        )
                        if close_raw.get("network_call_attempted"):
                            rpc_call_attempted = True
                        close_record = _rpc_record(
                            method="plecs.close",
                            params_summary=[temp_model],
                            timeout_requested_s=rpc_timeout_s,
                            raw=close_raw,
                            elapsed_s=close_elapsed,
                        )
                        execution["rpc_calls"].append(close_record)
        except Exception as exc:
            status = STATUS_FAILED
            block_code = FAILED_INTERNAL_ERROR
            execution["error"] = f"{type(exc).__name__}: {exc}"
        finally:
            # Raw simulate result -> temp dir (hash/size recorded), then compact outputs.
            if raw_sim_result is not None and temp_dir is not None and temp_dir.exists():
                try:
                    raw_path = temp_dir / "raw_plecs_simulate_result.json"
                    raw_text = json.dumps(
                        {"captured_at": _utc_now_iso(), "run_id": run_id, "result": raw_sim_result},
                        ensure_ascii=False,
                        default=str,
                    )
                    _write_text_atomic(raw_path, raw_text)
                    raw_info = {
                        "size_bytes": raw_path.stat().st_size,
                        "sha256": _sha256_file(raw_path),
                        "note": "temporary raw RPC result; deleted with the temp directory after compaction",
                    }
                    execution["raw_result_file"] = raw_info
                    if long_summary_output is not None:
                        compacted = compact_long_simulate_result(
                            raw_sim_result,
                            summary_output=long_summary_output,
                            waveform_output=long_waveform_output,
                            waveform_max_bytes=long_waveform_max_bytes,
                            run_id=run_id,
                            model_name=temp_model,
                            source_sha256=model.get("sha256"),
                            source_model_path=model.get("source_path"),
                            temp_copy_sha256=execution.get("temp_copy_sha256_before"),
                            temp_copy_expected_sha256=execution.get("temp_copy_expected_sha256"),
                            rpc_calls=execution.get("rpc_calls"),
                            raw_result_info=raw_info,
                            window_info=window_info,
                        )
                    else:
                        compacted = compact_simulate_result(
                            raw_sim_result,
                            result_dir=result_dir_path,
                            run_id=run_id,
                            model_name=temp_model,
                            source_sha256=model.get("sha256"),
                            rpc_record={k: v for k, v in (simulate_record or {}).items() if k != "params_summary"},
                            raw_result_info=raw_info,
                            window_info=window_info,
                        )
                    execution["result_files"] = compacted["files"]
                    execution["result_summary"] = compacted["summary"]
                except Exception as exc:
                    status = STATUS_FAILED
                    block_code = FAILED_RESULT_COMPACTION
                    execution["error"] = f"result compaction failed: {type(exc).__name__}: {exc}"

            # Temp copy hash after the run + cleanup manifest + deletion.
            if temp_dir is not None and temp_dir.exists():
                try:
                    if temp_copy is not None and temp_copy.exists():
                        execution["temp_copy_sha256_after"] = _sha256_file(temp_copy)
                except OSError as exc:
                    execution["temp_copy_sha256_after_error"] = f"{type(exc).__name__}: {exc}"
                manifest: list[dict[str, Any]] = []
                try:
                    for file_path in sorted(p for p in temp_dir.rglob("*") if p.is_file()):
                        manifest.append(
                            {
                                "path": file_path.relative_to(temp_dir).as_posix(),
                                "size_bytes": file_path.stat().st_size,
                                "sha256": _sha256_file(file_path),
                            }
                        )
                except OSError as exc:
                    manifest_error = f"{type(exc).__name__}: {exc}"
                else:
                    manifest_error = None
                cleanup: dict[str, Any] = {
                    "temp_dir": str(temp_dir),
                    "kept": False,
                    "deleted": False,
                    "manifest": manifest,
                    "manifest_files": len(manifest),
                    "manifest_total_bytes": sum(int(item.get("size_bytes", 0)) for item in manifest),
                    "manifest_error": manifest_error,
                    "error": None,
                }
                if keep_temp:
                    cleanup["kept"] = True
                    cleanup["note"] = "--keep-temp was passed; the temporary directory was not deleted"
                else:
                    try:
                        _rmtree_force(temp_dir)
                        cleanup["deleted"] = not temp_dir.exists()
                        if not cleanup["deleted"]:
                            cleanup["error"] = "temporary directory still exists after rmtree"
                    except Exception as exc:
                        cleanup["error"] = f"{type(exc).__name__}: {exc}"
                        cleanup["kept"] = temp_dir.exists()
                execution["cleanup"] = cleanup

            try:
                source_sha_final = _sha256_file(resolved_model) if resolved_model.is_file() else None
            except OSError:
                source_sha_final = None
            execution["source_sha256_after"] = source_sha_final

    execution["wall_elapsed_s"] = round(time.monotonic() - run_started_monotonic, 3)

    source_unchanged: bool | None = None
    if model.get("sha256"):
        final_sha = execution.get("source_sha256_after") if execution.get("attempted") else model.get("sha256_after")
        source_unchanged = final_sha == model.get("sha256")

    plan: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "capability": CAPABILITY,
        "generated_at": generated_at,
        "mode": "execute" if execution["attempted"] else "dry_run",
        "flags": {
            "allow_rpc": bool(allow_rpc),
            "execute": bool(execute),
            "keep_temp": bool(keep_temp),
            "allow_extended_sim_timeout": bool(sim_rpc_timeout_cap > MAX_SCRIPT_RPC_TIMEOUT_S + 1e-9),
            "long_outputs_requested": bool(long_summary_output is not None),
        },
        "status": status,
        "block_code": block_code,
        "blocked": block_code is not None and block_code.startswith("BLOCKED_"),
        "live_simulation_executed": bool(live_simulation_executed),
        "simulation_result_received": bool(simulation_result_received),
        "physical_verification": "UNVERIFIED",
        "rpc_call_attempted": bool(rpc_call_attempted),
        "port_check": port_check,
        "environment": environment,
        "model": {
            "source_path": model.get("source_path"),
            "exists": bool(model.get("exists")),
            "is_file": bool(model.get("is_file")),
            "size_bytes": model.get("size_bytes"),
            "sha256": model.get("sha256"),
            "read_only": True,
            "source_unchanged": source_unchanged,
            "header": model.get("header") or {},
            "model_name": effective_model_name,
            "start_time_s": start_time_s,
            "time_span_s": header_time_span_s,
            "error": model.get("error"),
        },
        "simulation_window": window_info,
        "limits": list(LIMITS),
        "planned_calls": planned_calls,
        "execution": execution,
        "warnings": warnings,
        "next_steps": _next_steps_for(status, block_code),
    }
    return plan


def compact_console_view(plan: dict[str, Any]) -> dict[str, Any]:
    port_check = plan.get("port_check") or {}
    model = plan.get("model") or {}
    execution = plan.get("execution") or {}
    return {
        "schema_version": plan.get("schema_version"),
        "generated_at": plan.get("generated_at"),
        "mode": plan.get("mode"),
        "status": plan.get("status"),
        "block_code": plan.get("block_code"),
        "port": port_check.get("port"),
        "port_listening": port_check.get("listening"),
        "port_state": port_check.get("state"),
        "model_exists": model.get("exists"),
        "model_name": model.get("model_name"),
        "model_sha256": model.get("sha256"),
        "model_source_unchanged": model.get("source_unchanged"),
        "rpc_call_attempted": plan.get("rpc_call_attempted"),
        "live_simulation_executed": plan.get("live_simulation_executed"),
        "result_files": [item.get("path") for item in (execution.get("result_files") or [])],
        "temp_cleanup": (execution.get("cleanup") or {}).get("deleted") if execution.get("cleanup") else None,
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Defensive PLECS LLC16K simulation preparation (dry-run by default; never launches or modifies PLECS).",
    )
    parser.add_argument(
        "--allow-rpc",
        action="store_true",
        help="Authorize XML-RPC calls (only effective together with --execute and a listening 127.0.0.1:1080).",
    )
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Actually copy the model to the temp root and call plecs.load/plecs.simulate/plecs.close (requires --allow-rpc and a listening port).",
    )
    parser.add_argument("--model", type=Path, default=None, help="Source .plecs model (default: adapter._default_sibling_model_path()).")
    parser.add_argument("--model-name", default=None, help="Source model name used as the base for the unique temp model name (default: header Name or file stem).")
    parser.add_argument("--temp-model-name", default=None, help="Explicit unique model name for the temp copy (default: <MODEL>_PMDOS_<run_id>).")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help=f"Plan/result JSON path (default: {DEFAULT_OUTPUT})")
    parser.add_argument("--temp-root", type=Path, default=DEFAULT_TEMP_ROOT, help=f"Temp root for plecs_llc_sim_tmp_* copies (default: {DEFAULT_TEMP_ROOT})")
    parser.add_argument("--result-dir", type=Path, default=DEFAULT_RESULT_DIR, help=f"Directory for compact result JSON/CSV after an executed simulation (default: {DEFAULT_RESULT_DIR})")
    parser.add_argument("--port-probe-timeout", type=float, default=DEFAULT_PORT_PROBE_TIMEOUT_S, help="TCP connect timeout in seconds (default: 1.0)")
    parser.add_argument("--rpc-timeout", type=float, default=DEFAULT_RPC_TIMEOUT_S, help="Timeout in seconds for plecs.load/plecs.close; adapter clamps to <= 5.0 (default: 2.0)")
    parser.add_argument("--sim-rpc-timeout", type=float, default=DEFAULT_SIM_RPC_TIMEOUT_S, help=f"XML-RPC socket timeout in seconds for plecs.simulate; <= 5.0 uses adapter.call_plecs_rpc, > 5.0 uses the script-local bounded client (max {MAX_SCRIPT_RPC_TIMEOUT_S:.0f} by default, up to {MAX_EXTENDED_SCRIPT_RPC_TIMEOUT_S:.0f} with --allow-extended-sim-timeout; default: 5.0)")
    parser.add_argument("--allow-extended-sim-timeout", action="store_true", help=f"Opt in to --sim-rpc-timeout above {MAX_SCRIPT_RPC_TIMEOUT_S:.0f} s up to {MAX_EXTENDED_SCRIPT_RPC_TIMEOUT_S:.0f} s (default max stays {MAX_SCRIPT_RPC_TIMEOUT_S:.0f} s).")
    parser.add_argument("--plecs-timeout", type=float, default=DEFAULT_PLECS_SOLVER_TIMEOUT_S, help="SolverOpts.Timeout in seconds (PLECS-side wall-clock limit, must be > 0; default: 4.0)")
    parser.add_argument("--output-samples", type=int, default=DEFAULT_OUTPUT_SAMPLES, help=f"Number of uniform OutputTimes points ({MIN_OUTPUT_SAMPLES}..{MAX_OUTPUT_SAMPLES}; default: {DEFAULT_OUTPUT_SAMPLES})")
    parser.add_argument("--time-span", type=float, default=None, help="Optional bounded SolverOpts.TimeSpan override in seconds (default: use the model header TimeSpan). Shorter values are partial windows and are recorded as such.")
    parser.add_argument("--long-summary-output", type=Path, default=None, help="Opt-in V0.1.6 mode: on a returned waveform, write the compact long-run summary JSON to this path instead of default randomized result files.")
    parser.add_argument("--long-waveform-output", type=Path, default=None, help="With --long-summary-output: write the compact CSV here only if its UTF-8 size is strictly less than --long-waveform-max-bytes.")
    parser.add_argument("--long-waveform-max-bytes", type=int, default=DEFAULT_LONG_WAVEFORM_MAX_BYTES, help=f"Byte threshold for --long-waveform-output (default: {DEFAULT_LONG_WAVEFORM_MAX_BYTES}; larger compact CSV is replaced by summary/sample rows).")
    parser.add_argument("--keep-temp", action="store_true", help="Do not delete the temp directory after an executed run (debugging only).")
    parser.add_argument("--quiet", action="store_true", help="Do not print the compact console summary")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not (args.port_probe_timeout > 0 and math.isfinite(args.port_probe_timeout)):
        parser.error("--port-probe-timeout must be > 0")
    if not (args.rpc_timeout > 0 and math.isfinite(args.rpc_timeout)):
        parser.error("--rpc-timeout must be > 0")
    if not (args.sim_rpc_timeout > 0 and math.isfinite(args.sim_rpc_timeout)):
        parser.error("--sim-rpc-timeout must be > 0")
    max_sim_rpc_timeout_s = (
        MAX_EXTENDED_SCRIPT_RPC_TIMEOUT_S if args.allow_extended_sim_timeout else MAX_SCRIPT_RPC_TIMEOUT_S
    )
    if args.sim_rpc_timeout > max_sim_rpc_timeout_s:
        suffix = "" if args.allow_extended_sim_timeout else " (pass --allow-extended-sim-timeout to opt in above 120 s)"
        parser.error(f"--sim-rpc-timeout must be <= {max_sim_rpc_timeout_s:.0f}{suffix}")
    if args.temp_model_name is not None and (
        not args.temp_model_name.strip() or any(ch in args.temp_model_name for ch in '"\r\n')
    ):
        parser.error("--temp-model-name must be a non-empty single-line name without quotes")
    if not (args.plecs_timeout > 0 and math.isfinite(args.plecs_timeout)):
        parser.error("--plecs-timeout must be > 0")
    if not (MIN_OUTPUT_SAMPLES <= args.output_samples <= MAX_OUTPUT_SAMPLES):
        parser.error(f"--output-samples must be in {MIN_OUTPUT_SAMPLES}..{MAX_OUTPUT_SAMPLES}")
    if args.time_span is not None and not (args.time_span > 0 and math.isfinite(args.time_span)):
        parser.error("--time-span must be > 0")
    if args.long_waveform_output is not None and args.long_summary_output is None:
        parser.error("--long-waveform-output requires --long-summary-output")
    if args.long_waveform_max_bytes <= 0:
        parser.error("--long-waveform-max-bytes must be > 0")

    plan = run_llc_sim(
        allow_rpc=bool(args.allow_rpc),
        execute=bool(args.execute),
        model_path=args.model,
        model_name=args.model_name,
        temp_model_name=args.temp_model_name,
        temp_root=args.temp_root,
        result_dir=args.result_dir,
        port_probe_timeout_s=float(args.port_probe_timeout),
        rpc_timeout_s=float(args.rpc_timeout),
        sim_rpc_timeout_s=float(args.sim_rpc_timeout),
        sim_rpc_timeout_cap_s=float(max_sim_rpc_timeout_s),
        plecs_timeout_s=float(args.plecs_timeout),
        output_samples=int(args.output_samples),
        time_span_override_s=args.time_span,
        long_summary_output=args.long_summary_output,
        long_waveform_output=args.long_waveform_output,
        long_waveform_max_bytes=int(args.long_waveform_max_bytes),
        keep_temp=bool(args.keep_temp),
    )
    try:
        written = write_json_atomic(args.output, plan)
    except Exception as exc:
        print(f"ERROR: failed to write plan to {args.output}: {type(exc).__name__}: {exc}", file=sys.stderr)
        return EXIT_ERROR
    if not args.quiet:
        view = compact_console_view(plan)
        view["plan_path"] = str(written)
        print(json.dumps(view, ensure_ascii=False))
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
