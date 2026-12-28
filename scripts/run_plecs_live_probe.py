#!/usr/bin/env python
"""Read-only PLECS live-transport probe with strict opt-in RPC.

Default behaviour (no flags)
----------------------------
* Read-only inspection only: PLECS installation/version, RPC preference state
  (read only), TCP reachability of ``127.0.0.1:<rpc port>`` plus the OS TCP
  listener table (``netstat -ano -p TCP``), read-only process enumeration and a
  read-only look for local headless/batch documentation.
* Never launches ``PLECS.exe``/``PLECS_server.exe``, never writes PLECS
  preferences/registry/models and never touches existing PLECS processes.
* No RPC request is sent by default.  The summary is written to
  ``artifacts/plecs_live/probe_summary.json`` (override with ``--output``).

``--allow-rpc``
---------------
* A single side-effect-free ``plecs.get`` probe (via ``adapter.call_plecs_rpc``)
  is sent **only if** the configured RPC port is already listening **and** the
  read-only preference state says RPC is enabled with a valid port.
* If the port is closed, no RPC call is attempted and the summary records
  ``status="UNVERIFIED"`` with ``block_code="BLOCKED_PORT_NOT_LISTENING"``.
* ``plecs.load`` / ``plecs.simulate`` / ``plecs.analyze`` / ``plecs.set`` are
  never called here, so ``live_simulation_executed`` is always ``false``.

Exit codes: ``0`` when a summary was produced (including blocked states),
``1`` when the summary file could not be written, ``2`` for bad CLI arguments.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.solvers.plecs import adapter

SCHEMA_VERSION = "plecs_live_probe_v1"
DEFAULT_OUTPUT = ROOT / "artifacts" / "plecs_live" / "probe_summary.json"
DEFAULT_PORT_PROBE_TIMEOUT_S = 1.0
DEFAULT_RPC_TIMEOUT_S = 1.5
DEFAULT_PROCESS_QUERY_TIMEOUT_S = 5.0

EXIT_OK = 0
EXIT_ERROR = 1

#: Port is closed (or timed out): no RPC request was attempted.
BLOCKED_PORT_NOT_LISTENING = "BLOCKED_PORT_NOT_LISTENING"
#: Port is listening but ``--allow-rpc`` was not passed.
BLOCKED_RPC_NOT_AUTHORIZED = "BLOCKED_RPC_NOT_AUTHORIZED"
#: ``--allow-rpc`` was passed but the read-only preference state is not enabled.
BLOCKED_RPC_CONFIG_NOT_ENABLED = "BLOCKED_RPC_CONFIG_NOT_ENABLED"
#: An RPC request was attempted but the adapter could not verify a live round-trip.
RPC_PROBE_UNVERIFIED = "RPC_PROBE_UNVERIFIED"

SIMULATION_RPC_COMMANDS = ("plecs.load", "plecs.close", "plecs.set", "plecs.scope", "plecs.simulate", "plecs.analyze")

PROCESS_IMAGES = ("PLECS.exe", "PLECS_server.exe")

LIMITS = [
    "read-only local probe; PLECS.exe and PLECS_server.exe were not launched",
    "no PLECS preference, registry value or model file was written; no existing PLECS process was started, stopped, signalled or restarted",
    "this script never calls plecs.load/plecs.close/plecs.set/plecs.scope/plecs.simulate/plecs.analyze; live_simulation_executed is always false",
    "a listening port alone does not prove that PLECS RPC is enabled or that a simulation can run",
    "a TCP connect timeout is reported as not listening (listening=false, state=TIMEOUT); the read-only OS TCP table (netstat -ano -p TCP) is recorded alongside it as corroborating evidence",
    "port and process observations are point-in-time; process and netstat enumeration are read-only and may be unavailable on non-Windows hosts",
    "headless/no-GUI batch invocation of PLECS 4.7.5 is not established; findings are documentation-based and UNVERIFIED on this machine",
    "with --allow-rpc only a single side-effect-free plecs.get probe is sent; an XML-RPC fault or transport error is recorded as UNVERIFIED and never proves simulation capability",
]

NEXT_STEPS_COMMON = [
    "User action: open PLECS Preferences (General tab), confirm the RPC/XML-RPC interface is enabled with TCP port 1080, then fully close and manually restart PLECS so a fresh instance starts listening.",
    "User action: confirm the restarted PLECS instance and explicitly authorize a live transport probe; then run: python scripts/run_plecs_live_probe.py --allow-rpc (side-effect-free plecs.get only).",
    "After a VERIFIED_LIVE RPC round-trip and with separate explicit authorization, run only a PM-DOS-owned copy of a small model (never the user's LLC16K.plecs original) via plecs.load + plecs.simulate with a full run manifest; hardware remains NOT_RELEASED.",
]


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# TCP port reachability (connect + immediate close, no bytes sent)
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
# Read-only process / listener enumeration (tasklist, netstat; never signals)
# ---------------------------------------------------------------------------


def _default_command_runner(command: list[str], timeout_s: float) -> tuple[int, str, str]:
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.run(
        command,
        capture_output=True,
        text=True,
        errors="replace",
        timeout=timeout_s,
        creationflags=creationflags,
        check=False,
    )
    return int(proc.returncode), proc.stdout or "", proc.stderr or ""


def probe_os_listener_table(
    *,
    port: int = adapter.DEFAULT_RPC_PORT,
    runner: Callable[[list[str], float], tuple[int, str, str]] | None = None,
    timeout_s: float = DEFAULT_PROCESS_QUERY_TIMEOUT_S,
) -> dict[str, Any]:
    """Read-only OS TCP listener table check for ``port`` (``netstat -ano -p TCP``)."""
    run = runner or _default_command_runner
    out: dict[str, Any] = {
        "method": "netstat_read_only",
        "command": "netstat -ano -p TCP",
        "available": False,
        "port": port,
        "port_has_listening_socket": None,
        "listening_entries": [],
        "error": None,
        "checked_at": _utc_now_iso(),
    }
    try:
        rc, stdout, stderr = run(["netstat", "-ano", "-p", "TCP"], timeout_s)
        if rc != 0:
            out["error"] = f"netstat failed: rc={rc} stderr={stderr.strip()[:300]}"
            return out
        entries: list[dict[str, Any]] = []
        for line in (stdout or "").splitlines():
            parts = line.split()
            if len(parts) < 5 or parts[0].upper() != "TCP":
                continue
            local, state = parts[1], parts[3].upper()
            if state != "LISTENING":
                continue
            _host, sep, port_text = local.rpartition(":")
            if not sep or port_text != str(port):
                continue
            try:
                pid: int | None = int(parts[4])
            except ValueError:
                pid = None
            entries.append({"local_address": local, "pid": pid})
        out["available"] = True
        out["port_has_listening_socket"] = bool(entries)
        out["listening_entries"] = entries
    except Exception as exc:
        out["error"] = f"{type(exc).__name__}: {exc}"
    return out


def _parse_tasklist_csv(text: str, image: str) -> list[int]:
    pids: list[int] = []
    for row in csv.reader(io.StringIO(text or "")):
        if len(row) < 2:
            continue
        if row[0].strip().lower() != image.lower():
            continue
        try:
            pid = int(row[1].strip())
        except ValueError:
            continue
        if pid > 0:
            pids.append(pid)
    return pids


def probe_plecs_processes(
    *,
    runner: Callable[[list[str], float], tuple[int, str, str]] | None = None,
    timeout_s: float = DEFAULT_PROCESS_QUERY_TIMEOUT_S,
) -> dict[str, Any]:
    """Enumerate existing PLECS processes read-only via ``tasklist`` (no signals)."""
    run = runner or _default_command_runner
    out: dict[str, Any] = {
        "method": "tasklist_read_only",
        "available": False,
        "images_queried": list(PROCESS_IMAGES),
        "processes": [],
        "count": None,
        "pids": [],
        "plecs_exe_count": None,
        "server_exe_count": None,
        "error": None,
        "checked_at": _utc_now_iso(),
        "note": (
            "Read-only process enumeration. Existing PLECS processes belong to the user; "
            "they were not started, stopped, signalled, restarted or modified by this probe."
        ),
    }
    try:
        found: list[dict[str, Any]] = []
        for image in PROCESS_IMAGES:
            command = ["tasklist", "/FI", f"IMAGENAME eq {image}", "/FO", "CSV", "/NH"]
            rc, stdout, stderr = run(command, timeout_s)
            if rc != 0:
                out["error"] = f"tasklist failed for {image}: rc={rc} stderr={stderr.strip()[:300]}"
                return out
            for pid in _parse_tasklist_csv(stdout, image):
                found.append({"image": image, "pid": pid})
        found.sort(key=lambda item: (item["image"].lower(), item["pid"]))
        out["available"] = True
        out["processes"] = found
        out["count"] = len(found)
        out["pids"] = [item["pid"] for item in found]
        out["plecs_exe_count"] = sum(1 for item in found if item["image"].lower() == "plecs.exe")
        out["server_exe_count"] = sum(1 for item in found if item["image"].lower() == "plecs_server.exe")
    except Exception as exc:
        out["error"] = f"{type(exc).__name__}: {exc}"
    return out


# ---------------------------------------------------------------------------
# Headless / batch option investigation (read-only local inspection + docs)
# ---------------------------------------------------------------------------

DOC_LIKE_SUFFIXES = (".txt", ".md", ".pdf", ".rst", ".html", ".htm")

HEADLESS_DOCUMENTED_FACTS = [
    (
        "Official PLECS 5.0 docs, 'Simulation Scripts' (https://docs.plexim.com/plecs/5.0/scripting, read 2026-12-28): "
        "PLECS Standalone scripting is either Octave simulation scripts run inside PLECS, or the RPC interface where "
        "PLECS acts as a localhost HTTP server while running. The RPC interface is disabled by default and must be "
        "enabled in the PLECS preferences; the 'Command Line Interface' section on that page applies to PLECS Blockset "
        "in MATLAB/Simulink, not to PLECS Standalone batch mode."
    ),
    (
        "Official PLECS demo docs, 'Buck Converter with Parameter Sweep' "
        "(https://docs.plexim.com/plecs-demos/power-supplies/buck-converter-with-parameter-sweep, read 2026-12-28): "
        "running an external Python RPC script requires the RPC interface enabled under PLECS Preferences + General "
        "with port 1080, and 'PLECS must be first started manually'."
    ),
    (
        "Internal research note docs/research/github_maxwell_plecs_sources.md (2026-12-28) records the same official "
        "facts and a third-party note (TomBernoulli/PLECS-MCP, MIT) that PLECS exposes no headless switch that enables RPC."
    ),
    (
        "These facts come from external documentation read for this probe; PLECS 4.7.5 on this machine was not executed, "
        "so any no-GUI/batch invocation for the local install remains UNVERIFIED."
    ),
]

HEADLESS_NOT_ATTEMPTED = [
    "Running PLECS.exe or PLECS_server.exe with --help, -nogui, -batch or any other flag (would spawn a process/GUI; forbidden in this round)",
    "Parsing the compressed Qt help collections (onlinehelp/*.qch) or changing PLECS preferences/registry",
    "Any network request from this script to fetch documentation (facts above were read separately and are recorded statically)",
]


def probe_headless_batch_options(install_dir: str | Path | None = None) -> dict[str, Any]:
    """Read-only local install inspection for documented no-GUI/batch options."""
    local: dict[str, Any] = {
        "install_dir": None,
        "inspected": False,
        "plecs_exe_present": None,
        "plecs_server_exe_present": None,
        "onlinehelp_dir_present": None,
        "compact_help_files": [],
        "plain_text_doc_files": [],
        "command_line_reference_found_in_plain_text_docs": False,
        "executables_run": False,
        "error": None,
    }
    if install_dir is not None:
        root = Path(install_dir)
        local["install_dir"] = str(root)
        if root.is_dir():
            try:
                entries = sorted(root.iterdir(), key=lambda p: p.name.lower())
                names = {p.name for p in entries}
                local["inspected"] = True
                local["plecs_exe_present"] = "PLECS.exe" in names
                local["plecs_server_exe_present"] = "PLECS_server.exe" in names
                help_dir = root / "onlinehelp"
                local["onlinehelp_dir_present"] = help_dir.is_dir()
                if help_dir.is_dir():
                    try:
                        local["compact_help_files"] = sorted(
                            p.name
                            for p in help_dir.iterdir()
                            if p.is_file() and p.suffix.lower() in (".qch", ".qhc")
                        )
                    except OSError as exc:
                        local["error"] = f"onlinehelp listing failed: {type(exc).__name__}: {exc}"
                doc_files: list[str] = []
                for p in entries:
                    if not p.is_file():
                        continue
                    lower = p.name.lower()
                    if lower.startswith("readme") or p.suffix.lower() in DOC_LIKE_SUFFIXES:
                        doc_files.append(p.name)
                local["plain_text_doc_files"] = sorted(doc_files)
            except OSError as exc:
                local["error"] = f"{type(exc).__name__}: {exc}"
        else:
            local["error"] = "install_dir_not_found"

    return {
        "verified_no_gui_batch_available": False,
        "status": "UNVERIFIED",
        "local_readonly_inspection": local,
        "documented_facts": list(HEADLESS_DOCUMENTED_FACTS),
        "not_attempted": list(HEADLESS_NOT_ATTEMPTED),
        "conclusion": (
            "No verified no-GUI/batch invocation of PLECS 4.7.5 was established. The documented automation path "
            "remains XML-RPC/JSON-RPC over localhost against a PLECS instance that the user has started manually "
            "with the RPC interface enabled in Preferences. The presence of PLECS_server.exe in the install "
            "directory is not evidence of a supported batch interface. Status: UNVERIFIED."
        ),
    }


# ---------------------------------------------------------------------------
# Summary construction
# ---------------------------------------------------------------------------


def _extract_installation_summary(environment: dict[str, Any]) -> dict[str, Any]:
    installation = environment.get("installation") if isinstance(environment.get("installation"), dict) else {}
    executables = installation.get("executable_paths")
    if not isinstance(executables, list):
        executables = []
    return {
        "found": bool(installation.get("found")),
        "version": environment.get("version") if environment.get("version") is not None else installation.get("version"),
        "version_source": installation.get("version_source"),
        "primary_executable": installation.get("primary_executable"),
        "server_executable": installation.get("server_executable"),
        "executables": list(executables),
        "examples_dir_exists": bool(installation.get("examples_dir_exists")),
        "launch_attempted": bool(installation.get("launch_attempted")),
    }


def _valid_port(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if 1 <= value <= 65535 else None


def _extract_rpc_config_summary(environment: dict[str, Any], host: str) -> dict[str, Any]:
    rpc = environment.get("rpc") if isinstance(environment.get("rpc"), dict) else {}
    port = _valid_port(rpc.get("port"))
    return {
        "source": rpc.get("source"),
        "state": rpc.get("state", "unknown"),
        "enabled": bool(rpc.get("enabled", False)),
        "port": port,
        "endpoint": rpc.get("endpoint"),
        "host": rpc.get("host", host),
        "path": rpc.get("path", adapter.DEFAULT_RPC_PATH),
        "registry_key": rpc.get("registry_key"),
        "settings_path": rpc.get("settings_path"),
        "raw": rpc.get("raw") if isinstance(rpc.get("raw"), dict) else None,
        "read_only": True,
        "config_modified": False,
        "notes": list(rpc.get("notes") or []),
    }


def _next_steps_for(status: str, block_code: str | None, host: str, port: int) -> list[str]:
    steps: list[str] = []
    if block_code == BLOCKED_PORT_NOT_LISTENING:
        steps.append(
            f"Observed: nothing is listening on {host}:{port}. Existing PLECS processes were left untouched; "
            "a PLECS restart by the user is required for a changed RPC preference to take effect."
        )
    elif block_code == BLOCKED_RPC_NOT_AUTHORIZED:
        steps.append(
            f"Observed: {host}:{port} is listening, but the side-effect-free RPC probe was not authorized in this run. "
            "Rerun with --allow-rpc to send only plecs.get (no model load, no simulation)."
        )
    elif block_code == BLOCKED_RPC_CONFIG_NOT_ENABLED:
        steps.append(
            "Observed: --allow-rpc was passed but the read-only preference state does not confirm RPC enabled with a valid port; "
            "no RPC call was attempted."
        )
    elif block_code == RPC_PROBE_UNVERIFIED:
        steps.append(
            "Observed: an RPC probe was attempted but did not produce a parsed XML-RPC result; see rpc_probe.result for the real error."
        )
    elif status == "VERIFIED_LIVE":
        steps.append(
            "Observed: the side-effect-free plecs.get probe verified the RPC transport only; no simulation was run. "
            "Proceed only with separate explicit authorization for a PM-DOS-owned model copy and full run manifest."
        )
    steps.extend(NEXT_STEPS_COMMON)
    return steps


def run_live_probe(
    *,
    allow_rpc: bool = False,
    port_probe_timeout_s: float = DEFAULT_PORT_PROBE_TIMEOUT_S,
    rpc_timeout_s: float = DEFAULT_RPC_TIMEOUT_S,
    environment_probe: Callable[[], dict[str, Any]] | None = None,
    port_probe: Callable[..., dict[str, Any]] | None = None,
    listener_table_probe: Callable[..., dict[str, Any]] | None = None,
    rpc_probe: Callable[..., dict[str, Any]] | None = None,
    process_probe: Callable[[], dict[str, Any]] | None = None,
    headless_probe: Callable[[str | None], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build the compact probe summary.  Makes no RPC call unless all gates pass."""
    env_fn = environment_probe or (lambda: adapter.probe_plecs(include_default_sibling=False, allow_network_call=False))
    environment = env_fn() or {}
    installation = _extract_installation_summary(environment)
    host = adapter.DEFAULT_RPC_HOST
    rpc_config = _extract_rpc_config_summary(environment, host)
    configured_port = rpc_config["port"]
    port = configured_port if isinstance(configured_port, int) else adapter.DEFAULT_RPC_PORT

    port_fn = port_probe or probe_tcp_port
    port_check = dict(port_fn(host=host, port=port, timeout_s=port_probe_timeout_s))
    listener_fn = listener_table_probe or probe_os_listener_table
    port_check["os_listener_table"] = listener_fn(port=port)

    proc_fn = process_probe or probe_plecs_processes
    processes = proc_fn()

    headless_fn = headless_probe or probe_headless_batch_options
    primary_exe = installation.get("primary_executable")
    install_dir = str(Path(primary_exe).parent) if primary_exe else None
    headless = headless_fn(install_dir)

    rpc_info: dict[str, Any] = {
        "attempted": False,
        "method": adapter.RPC_PROBE_METHOD,
        "params": list(adapter.RPC_PROBE_PARAMS),
        "allow_rpc_flag": bool(allow_rpc),
        "result": None,
        "reason": None,
    }
    status = "UNVERIFIED"
    block_code: str | None = None

    listening = bool(port_check.get("listening"))
    if not listening:
        block_code = BLOCKED_PORT_NOT_LISTENING
        os_listener = port_check.get("os_listener_table") or {}
        rpc_info["reason"] = (
            f"port {host}:{port} is not listening (tcp_state={port_check.get('state')}, "
            f"os_listening_socket={os_listener.get('port_has_listening_socket')}); "
            "no RPC call attempted and PLECS was not launched"
        )
    elif not allow_rpc:
        block_code = BLOCKED_RPC_NOT_AUTHORIZED
        rpc_info["reason"] = (
            f"port {host}:{port} is listening, but --allow-rpc was not passed; no RPC call attempted"
        )
    elif rpc_config["state"] != "enabled" or not isinstance(configured_port, int):
        block_code = BLOCKED_RPC_CONFIG_NOT_ENABLED
        rpc_info["reason"] = (
            "PLECS RPC preference is not confirmed enabled with a valid port; no RPC call attempted"
        )
    else:
        caller = rpc_probe or adapter.call_plecs_rpc
        result = caller(
            adapter.RPC_PROBE_METHOD,
            adapter.RPC_PROBE_PARAMS,
            allow_network_call=True,
            host=host,
            port=configured_port,
            timeout_s=rpc_timeout_s,
        )
        if not isinstance(result, dict):
            result = {
                "status": "UNVERIFIED",
                "verified_live": False,
                "network_call_attempted": False,
                "live_simulation_executed": False,
                "error": f"unexpected rpc probe result type: {type(result).__name__}",
                "error_type": "TypeError",
            }
        rpc_info["attempted"] = bool(result.get("network_call_attempted"))
        rpc_info["result"] = result
        if result.get("status") == "VERIFIED_LIVE" and result.get("verified_live") is True:
            status = "VERIFIED_LIVE"
            block_code = None
            rpc_info["reason"] = (
                "side-effect-free plecs.get probe returned a parsed XML-RPC result; "
                "RPC transport verified only, no simulation executed"
            )
        else:
            status = "UNVERIFIED"
            block_code = RPC_PROBE_UNVERIFIED
            rpc_info["reason"] = f"RPC probe did not verify a live round-trip: {result.get('error')}"

    summary: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "capability": adapter.CAPABILITY,
        "generated_at": _utc_now_iso(),
        "mode": "allow_rpc" if allow_rpc else "read_only",
        "status": status,
        "verified_live": status == "VERIFIED_LIVE",
        "block_code": block_code,
        "blocked": bool(block_code),
        "rpc_call_attempted": bool(rpc_info["attempted"]),
        "live_simulation_executed": False,
        "installation": installation,
        "port_check": port_check,
        "rpc_config": rpc_config,
        "rpc_probe": rpc_info,
        "processes": processes,
        "headless_batch_investigation": headless,
        "limits": list(LIMITS),
        "next_steps": _next_steps_for(status, block_code, host, port),
    }
    return summary


def compact_console_view(summary: dict[str, Any]) -> dict[str, Any]:
    """Small console-facing projection of the written summary."""
    port_check = summary.get("port_check") or {}
    installation = summary.get("installation") or {}
    return {
        "schema_version": summary.get("schema_version"),
        "generated_at": summary.get("generated_at"),
        "status": summary.get("status"),
        "block_code": summary.get("block_code"),
        "rpc_call_attempted": summary.get("rpc_call_attempted"),
        "live_simulation_executed": summary.get("live_simulation_executed"),
        "plecs_found": installation.get("found"),
        "plecs_version": installation.get("version"),
        "port": port_check.get("port"),
        "port_listening": port_check.get("listening"),
        "port_state": port_check.get("state"),
        "os_listening_socket": (port_check.get("os_listener_table") or {}).get("port_has_listening_socket"),
        "rpc_config_state": (summary.get("rpc_config") or {}).get("state"),
        "processes_count": (summary.get("processes") or {}).get("count"),
    }


# ---------------------------------------------------------------------------
# Atomic JSON output and CLI
# ---------------------------------------------------------------------------


def write_json_atomic(path: str | Path, data: dict[str, Any]) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=target.name + ".", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(payload)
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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Read-only PLECS live-transport probe (no GUI launch, no config writes, no simulation).",
    )
    parser.add_argument(
        "--allow-rpc",
        action="store_true",
        help="If (and only if) the configured RPC port is already listening and preferences say RPC is enabled, "
        "send one side-effect-free plecs.get probe via adapter.call_plecs_rpc. Never loads or simulates a model.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help=f"Summary JSON path (default: {DEFAULT_OUTPUT})",
    )
    parser.add_argument(
        "--port-probe-timeout",
        type=float,
        default=DEFAULT_PORT_PROBE_TIMEOUT_S,
        help="TCP connect timeout in seconds for the port check (default: 0.5)",
    )
    parser.add_argument(
        "--rpc-timeout",
        type=float,
        default=DEFAULT_RPC_TIMEOUT_S,
        help="RPC timeout in seconds passed to the adapter; it clamps to <= 5.0 (default: 1.5)",
    )
    parser.add_argument("--quiet", action="store_true", help="Do not print the compact console summary")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not (args.port_probe_timeout > 0):
        parser.error("--port-probe-timeout must be > 0")
    if not (args.rpc_timeout > 0):
        parser.error("--rpc-timeout must be > 0")

    summary = run_live_probe(
        allow_rpc=bool(args.allow_rpc),
        port_probe_timeout_s=float(args.port_probe_timeout),
        rpc_timeout_s=float(args.rpc_timeout),
    )
    try:
        written = write_json_atomic(args.output, summary)
    except Exception as exc:
        print(f"ERROR: failed to write summary to {args.output}: {type(exc).__name__}: {exc}", file=sys.stderr)
        return EXIT_ERROR
    if not args.quiet:
        view = compact_console_view(summary)
        view["summary_path"] = str(written)
        print(json.dumps(view, ensure_ascii=False))
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
