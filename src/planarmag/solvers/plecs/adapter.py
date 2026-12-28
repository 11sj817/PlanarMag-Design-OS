"""PLECS system-simulation adapter: read-only probe, header parser and opt-in localhost RPC client.

Scope and honesty rules
-----------------------
* Nothing in this module starts PLECS, writes PLECS preferences or modifies models.
  Installation, ``.plecs`` headers and RPC preference switches are inspected read-only.
* Network access is off by default.  :func:`call_plecs_rpc` only opens a short-timeout
  TCP connection to ``127.0.0.1`` when ``allow_network_call=True`` is passed explicitly.
* A call result is labelled ``VERIFIED_LIVE`` only after a real request completed and
  its XML-RPC result was parsed; every other outcome is ``UNVERIFIED``.  A successful
  RPC round-trip is not a simulation: no function here calls ``plecs.simulate`` /
  ``plecs.load`` / ``plecs.analyze``.
* Official PLECS Standalone RPC commands (PLECS 4.7 manual, ch. 10 "RPC Interface in
  PLECS Standalone"): ``plecs.load``, ``plecs.close``, ``plecs.get``, ``plecs.set``,
  ``plecs.scope``, ``plecs.simulate``, ``plecs.analyze``.  The server speaks XML-RPC
  over HTTP on localhost, e.g. ``http://127.0.0.1:1080/RPC2`` (default port 1080).
"""

from __future__ import annotations

import configparser
import hashlib
import http.client
import json
import math
import os
import re
import xmlrpc.client
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Sequence

CAPABILITY = "M09_PLECS"
PROBE_SCHEMA_VERSION = "plecs_probe_v012"

DEFAULT_INSTALL_ROOTS = (
    r"D:\PLECS",
    r"C:\Program Files\PLECS",
    r"C:\Program Files\Plexim",
)
EXECUTABLE_NAMES = ("PLECS.exe", "PLECS_server.exe")
HEADER_KEYS = (
    "Name",
    "Version",
    "CircuitModel",
    "StartTime",
    "TimeSpan",
    "Timeout",
    "Solver",
    "MaxStep",
    "InitStep",
    "FixedStep",
)

DEFAULT_RPC_HOST = "127.0.0.1"
DEFAULT_RPC_PORT = 1080
DEFAULT_RPC_PATH = "/RPC2"
DEFAULT_RPC_TIMEOUT_S = 2.0
MAX_RPC_TIMEOUT_S = 5.0
MAX_RPC_RESPONSE_BYTES = 64 * 1024 * 1024

#: Side-effect-free call used when a live transport check is explicitly requested.
#: ``plecs.get`` on a non-existent component path is expected to return an XML-RPC
#: fault; that only proves the server is reachable, never that a simulation ran.
RPC_PROBE_METHOD = "plecs.get"
RPC_PROBE_PARAMS = ("__pm_dos_probe__",)

DOCUMENTED_RPC_COMMANDS = (
    "plecs.load",
    "plecs.close",
    "plecs.get",
    "plecs.set",
    "plecs.scope",
    "plecs.simulate",
    "plecs.analyze",
)

DOCUMENTED_IN_PM_DOS = (
    "No verified non-interactive PLECS batch invocation is established in V0.1. "
    "The native sibling LLC16K.plecs project exists, but launching it is outside V0.1 automation."
)

PLECS_CONTRACT = {
    "inputs": ["OperatingPoint", "Lm", "Lr", "Cr", "turns_ratio", "parasitic_R_ac"],
    "outputs": ["phase_current_waveforms", "i_rms_by_winding", "harmonics", "P_loss", "ZVS_margin"],
    "gate": "A PLECS waveform may be used by the data factory only after a run manifest "
    "(model hash, solver settings, stop time, version, log hash) is stored.",
}

_MISSING = object()
_KEY_VALUE_RE = re.compile(r'^\s*([A-Za-z_][A-Za-z0-9_]*)\s+"([^"]*)"\s*$')


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _short_version(version: str | None) -> str | None:
    """Normalise a four-part Windows version such as ``4.7.5.0`` to ``4.7.5``."""
    if not version:
        return None
    parts = str(version).split(".")
    while len(parts) > 3 and parts[-1] == "0":
        parts.pop()
    return ".".join(parts)


def _parse_bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value != 0
    if isinstance(value, str):
        norm = value.strip().lower()
        if norm in ("true", "1", "yes", "on"):
            return True
        if norm in ("false", "0", "no", "off"):
            return False
    return None


def _parse_port(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        if isinstance(value, float):
            if not value.is_integer():
                return None
            port = int(value)
        elif isinstance(value, int):
            port = value
        elif isinstance(value, str) and value.strip():
            port = int(value.strip())
        else:
            return None
    except (TypeError, ValueError):
        return None
    if 1 <= port <= 65535:
        return port
    return None


def _default_sibling_model_path() -> Path:
    project_root = Path(__file__).resolve().parents[4]
    return (
        project_root.parent.parent
        / "100W半桥同步整流LLC"
        / "V1.6_样机验证"
        / "R1.6K_四层同板评审"
        / "04_PLECS"
        / "LLC16K.plecs"
    )


# ---------------------------------------------------------------------------
# Windows read-only inspection helpers (registry and file version resource)
# ---------------------------------------------------------------------------


def _read_windows_file_version(path: str | Path) -> dict[str, Any] | None:
    """Read a PE file's fixed version resource via version.dll (read-only, no launch)."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class _VS_FIXEDFILEINFO(ctypes.Structure):
            _fields_ = [
                ("dwSignature", wintypes.DWORD),
                ("dwStrucVersion", wintypes.DWORD),
                ("dwFileVersionMS", wintypes.DWORD),
                ("dwFileVersionLS", wintypes.DWORD),
                ("dwProductVersionMS", wintypes.DWORD),
                ("dwProductVersionLS", wintypes.DWORD),
                ("dwFileFlagsMask", wintypes.DWORD),
                ("dwFileFlags", wintypes.DWORD),
                ("dwFileOS", wintypes.DWORD),
                ("dwFileType", wintypes.DWORD),
                ("dwFileSubtype", wintypes.DWORD),
                ("dwFileDateMS", wintypes.DWORD),
                ("dwFileDateLS", wintypes.DWORD),
            ]

        ver = ctypes.WinDLL("version", use_last_error=True)
        ver.GetFileVersionInfoSizeW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)]
        ver.GetFileVersionInfoSizeW.restype = wintypes.DWORD
        ver.GetFileVersionInfoW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.c_void_p,
        ]
        ver.GetFileVersionInfoW.restype = wintypes.BOOL
        ver.VerQueryValueW.argtypes = [
            ctypes.c_void_p,
            wintypes.LPCWSTR,
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(wintypes.UINT),
        ]
        ver.VerQueryValueW.restype = wintypes.BOOL

        file_path = str(Path(path))
        dummy = wintypes.DWORD(0)
        size = ver.GetFileVersionInfoSizeW(file_path, ctypes.byref(dummy))
        if not size:
            return {
                "available": False,
                "source": "windows_version_dll",
                "error": "no_version_resource",
                "win32_error": int(ctypes.get_last_error()),
            }
        buf = ctypes.create_string_buffer(size)
        if not ver.GetFileVersionInfoW(file_path, 0, size, buf):
            return {
                "available": False,
                "source": "windows_version_dll",
                "error": "GetFileVersionInfoW_failed",
                "win32_error": int(ctypes.get_last_error()),
            }
        lp = ctypes.c_void_p()
        ulen = wintypes.UINT(0)
        if not ver.VerQueryValueW(buf, "\\", ctypes.byref(lp), ctypes.byref(ulen)):
            return {
                "available": False,
                "source": "windows_version_dll",
                "error": "VerQueryValueW_failed",
                "win32_error": int(ctypes.get_last_error()),
            }
        info = ctypes.cast(lp, ctypes.POINTER(_VS_FIXEDFILEINFO)).contents
        if info.dwSignature != 0xFEEF04BD:
            return {
                "available": False,
                "source": "windows_version_dll",
                "error": "unexpected_version_signature",
            }
        file_version = (
            f"{(info.dwFileVersionMS >> 16) & 0xFFFF}.{info.dwFileVersionMS & 0xFFFF}."
            f"{(info.dwFileVersionLS >> 16) & 0xFFFF}.{info.dwFileVersionLS & 0xFFFF}"
        )
        product_version = (
            f"{(info.dwProductVersionMS >> 16) & 0xFFFF}.{info.dwProductVersionMS & 0xFFFF}."
            f"{(info.dwProductVersionLS >> 16) & 0xFFFF}.{info.dwProductVersionLS & 0xFFFF}"
        )
        return {
            "available": True,
            "source": "windows_version_dll",
            "file_version": file_version,
            "product_version": product_version,
            "file_version_short": _short_version(file_version),
            "product_version_short": _short_version(product_version),
        }
    except Exception as exc:  # pragma: no cover - platform dependent
        return {
            "available": False,
            "source": "windows_version_dll",
            "error": f"{type(exc).__name__}: {exc}",
        }


def _read_registry_install_dirs() -> list[str]:
    """Read PLECS ``InstallDir`` values from HKCU (read-only)."""
    if os.name != "nt":
        return []
    try:
        import winreg

        found: list[str] = []
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Plexim", 0, winreg.KEY_READ) as root:
            index = 0
            while True:
                try:
                    sub = winreg.EnumKey(root, index)
                except OSError:
                    break
                index += 1
                try:
                    with winreg.OpenKey(root, sub, 0, winreg.KEY_READ) as key:
                        value, _kind = winreg.QueryValueEx(key, "InstallDir")
                        if isinstance(value, str) and value.strip():
                            found.append(value.strip())
                except OSError:
                    continue
        return found
    except Exception:
        return []


def _read_windows_rpc_registry() -> list[dict[str, Any]]:
    """Read-only scan of HKCU\\Software\\Plexim for XmlRpcEnabled / XmlRpcPort.

    Only these two named values are queried; nothing is written and unrelated
    preference values (e.g. proxy credentials) are never read.
    """
    if os.name != "nt":
        return []
    candidates: list[dict[str, Any]] = []
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Plexim", 0, winreg.KEY_READ) as root:
            index = 0
            while True:
                try:
                    sub = winreg.EnumKey(root, index)
                except OSError:
                    break
                index += 1
                if not sub.upper().startswith("PLECS"):
                    continue
                values: dict[str, Any] = {}
                try:
                    with winreg.OpenKey(root, sub, 0, winreg.KEY_READ) as key:
                        for value_name in ("XmlRpcEnabled", "XmlRpcPort"):
                            try:
                                value, _kind = winreg.QueryValueEx(key, value_name)
                                values[value_name] = value
                            except FileNotFoundError:
                                pass
                            except OSError:
                                pass
                except OSError:
                    continue
                if values:
                    candidates.append(
                        {
                            "key": f"HKCU\\Software\\Plexim\\{sub}",
                            "subkey": sub,
                            "values": values,
                        }
                    )
    except Exception:
        return []
    return candidates


# ---------------------------------------------------------------------------
# RPC preference discovery (read-only)
# ---------------------------------------------------------------------------


def _version_from_subkey(subkey: str) -> tuple[int, int]:
    m = re.search(r"(\d+)\.(\d+)", subkey or "")
    if not m:
        return (0, 0)
    return (int(m.group(1)), int(m.group(2)))


def _select_rpc_candidate(candidates: list[dict[str, Any]], version: str | None) -> dict[str, Any] | None:
    if not candidates:
        return None

    preferred: tuple[int, int] | None = None
    if version:
        m = re.match(r"(\d+)\.(\d+)", str(version))
        if m:
            preferred = (int(m.group(1)), int(m.group(2)))

    def priority(item: dict[str, Any]) -> tuple[int, tuple[int, int], int]:
        subkey = str(item.get("subkey") or "")
        parsed = _version_from_subkey(subkey)
        version_score = 1 if (preferred is not None and parsed == preferred) else 0
        return (version_score, parsed, len(item.get("values") or {}))

    return max(candidates, key=priority)


def _find_rpc_values_in_mapping(node: Any, found: dict[str, Any] | None = None) -> dict[str, Any]:
    if found is None:
        found = {}
    if isinstance(node, dict):
        for key, value in node.items():
            lower = str(key).lower()
            if lower == "xmlrpcenabled" and "XmlRpcEnabled" not in found and not isinstance(value, (dict, list)):
                found["XmlRpcEnabled"] = value
            elif lower == "xmlrpcport" and "XmlRpcPort" not in found and not isinstance(value, (dict, list)):
                found["XmlRpcPort"] = value
            else:
                _find_rpc_values_in_mapping(value, found)
    elif isinstance(node, list):
        for item in node:
            _find_rpc_values_in_mapping(item, found)
    return found


def _read_rpc_settings_file(path: Path) -> tuple[dict[str, Any], str | None]:
    """Read RPC keys from a JSON or INI settings file without modifying it."""
    if not path.exists():
        return {}, "file_not_found"
    if not path.is_file():
        return {}, "not_a_file"
    try:
        raw_text = path.read_text(encoding="utf-8-sig", errors="replace")
    except Exception as exc:
        return {}, f"{type(exc).__name__}: {exc}"

    stripped = raw_text.lstrip()
    if path.suffix.lower() == ".json" or stripped.startswith("{"):
        try:
            data = json.loads(raw_text)
        except Exception as exc:
            return {}, f"json_parse_error: {type(exc).__name__}: {exc}"
        return _find_rpc_values_in_mapping(data), None

    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read_string(raw_text)
    except Exception as exc:
        return {}, f"ini_parse_error: {type(exc).__name__}: {exc}"
    found: dict[str, Any] = {}
    for section in parser.sections():
        for option, value in parser.items(section):
            lower = option.lower()
            if lower == "xmlrpcenabled" and "XmlRpcEnabled" not in found:
                found["XmlRpcEnabled"] = value
            elif lower == "xmlrpcport" and "XmlRpcPort" not in found:
                found["XmlRpcPort"] = value
    return found, None


def _evaluate_rpc_config(
    *,
    source: str,
    values: dict[str, Any],
    registry_key: str | None = None,
    settings_path: str | None = None,
) -> dict[str, Any]:
    host = DEFAULT_RPC_HOST
    raw_enabled = values.get("XmlRpcEnabled", _MISSING)
    raw_port = values.get("XmlRpcPort", _MISSING)
    enabled_bool = _parse_bool(raw_enabled) if raw_enabled is not _MISSING else None
    port_int = _parse_port(raw_port) if raw_port is not _MISSING else None

    out: dict[str, Any] = {
        "source": source,
        "state": "unknown",
        "enabled": False,
        "port": None,
        "endpoint": None,
        "host": host,
        "path": DEFAULT_RPC_PATH,
        "registry_key": registry_key,
        "settings_path": settings_path,
        "raw": {
            "XmlRpcEnabled": None if raw_enabled is _MISSING else raw_enabled,
            "XmlRpcPort": None if raw_port is _MISSING else raw_port,
        },
        "read_only": True,
        "config_modified": False,
        "notes": [
            "Preferences are read only; this probe never writes PLECS settings.",
            "Per the PLECS tutorial, PLECS must be restarted after changing the XML-RPC preference.",
            "RPC connections are only accepted from clients on the same machine (localhost).",
        ],
    }

    if enabled_bool is False:
        out["state"] = "disabled"
        out["enabled"] = False
        out["port"] = port_int
        out["notes"].append("XmlRpcEnabled is explicitly false.")
    elif enabled_bool is True:
        out["enabled"] = True
        if port_int is not None:
            out["state"] = "enabled"
            out["port"] = port_int
            out["endpoint"] = f"http://{host}:{port_int}{DEFAULT_RPC_PATH}"
        else:
            out["state"] = "unknown"
            out["port"] = None
            out["notes"].append("XmlRpcEnabled is true but XmlRpcPort is missing or invalid.")
    elif raw_enabled is _MISSING and raw_port is _MISSING:
        out["notes"].append("Neither XmlRpcEnabled nor XmlRpcPort was found; state is unknown.")
    else:
        out["notes"].append("XmlRpcEnabled is missing or not a recognised boolean; state is unknown.")
    return out


def probe_plecs_rpc_config(
    version: str | None = None,
    *,
    settings_file: str | Path | None = None,
    registry_reader: Callable[[], list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Discover the PLECS XML-RPC preference switch/port read-only.

    * On Windows with default arguments, ``HKCU\\Software\\Plexim`` subkeys are scanned
      for ``XmlRpcEnabled`` and ``XmlRpcPort`` only.
    * ``settings_file`` optionally points to a JSON/INI settings file instead.
    * ``registry_reader`` allows offline tests to inject candidate records.
    * When no preference is found the result is ``state="unknown"``, ``enabled=False``,
      ``port=None``.  Nothing is written or modified.
    """
    candidates_checked: list[dict[str, Any]] = []

    if settings_file is not None:
        p = Path(settings_file)
        values, error = _read_rpc_settings_file(p)
        candidates_checked.append(
            {
                "source": "settings_file",
                "path": str(p),
                "found": bool(values),
                "XmlRpcEnabled": values.get("XmlRpcEnabled"),
                "XmlRpcPort": values.get("XmlRpcPort"),
                **({"error": error} if error else {}),
            }
        )
        result = _evaluate_rpc_config(
            source="settings_file",
            values=values,
            settings_path=str(p),
        )
        if error:
            result["notes"].append(f"settings file read issue: {error}")
        result["candidates_checked"] = candidates_checked
        return result

    if registry_reader is None:
        raw_candidates = _read_windows_rpc_registry() if os.name == "nt" else []
        source = "windows_registry"
    else:
        try:
            raw_candidates = list(registry_reader())
        except Exception as exc:
            raw_candidates = []
            candidates_checked.append({"source": "windows_registry", "found": False, "error": repr(exc)})
        source = "windows_registry"

    normalized: list[dict[str, Any]] = []
    for raw in raw_candidates:
        if not isinstance(raw, dict):
            continue
        values = raw.get("values")
        if not isinstance(values, dict):
            values = {
                k: raw[k]
                for k in ("XmlRpcEnabled", "XmlRpcPort")
                if k in raw
            }
        entry = {
            "key": raw.get("key"),
            "subkey": raw.get("subkey") or "",
            "values": dict(values),
        }
        normalized.append(entry)
        candidates_checked.append(
            {
                "source": source,
                "key": entry["key"] or entry["subkey"],
                "found": True,
                "XmlRpcEnabled": entry["values"].get("XmlRpcEnabled"),
                "XmlRpcPort": entry["values"].get("XmlRpcPort"),
            }
        )

    selected = _select_rpc_candidate(normalized, version)
    if selected is None:
        result = _evaluate_rpc_config(source="not_found", values={})
        result["notes"].append("No PLECS RPC preference (XmlRpcEnabled/XmlRpcPort) was found.")
        result["candidates_checked"] = candidates_checked
        return result

    result = _evaluate_rpc_config(
        source=source,
        values=selected["values"],
        registry_key=selected.get("key"),
    )
    result["candidates_checked"] = candidates_checked
    if len(normalized) > 1:
        result["notes"].append(
            f"{len(normalized)} PLECS preference keys expose RPC values; selected {selected.get('key')}."
        )
    return result


# ---------------------------------------------------------------------------
# Native .plecs header parsing (read-only)
# ---------------------------------------------------------------------------


def _count_braces_outside_quotes(line: str) -> tuple[int, int]:
    opens = 0
    closes = 0
    in_quotes = False
    escaped = False
    for ch in line:
        if in_quotes:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_quotes = False
            continue
        if ch == '"':
            in_quotes = True
        elif ch == "{":
            opens += 1
        elif ch == "}":
            closes += 1
    return opens, closes


def parse_plecs_header_text(text: str) -> dict[str, Any]:
    """Parse top-level ``Key "value"`` pairs of a native ``Plecs { ... }`` header block.

    Pure text parsing only.  Nested blocks (e.g. ``Terminal { ... }``) are skipped and
    multi-line string continuations are ignored; no model code is evaluated.
    """
    header_fields: dict[str, str] = {}
    started = False
    closed = False
    depth = 0
    for raw_line in text.splitlines():
        stripped = raw_line.strip().lstrip("\ufeff")
        if not started:
            if re.match(r"^Plecs\s*\{", stripped):
                started = True
                depth = 1
            continue
        if depth == 1:
            m = _KEY_VALUE_RE.match(raw_line)
            if m and m.group(1) not in header_fields:
                header_fields[m.group(1)] = m.group(2)
        opens, closes = _count_braces_outside_quotes(raw_line)
        depth += opens - closes
        if depth <= 0:
            closed = True
            break
    return {
        "is_native_plecs_text": bool(started and closed),
        "header_fields": header_fields,
        "header_keys": list(header_fields.keys()),
        "missing_legacy_keys": [key for key in HEADER_KEYS if key not in header_fields],
    }


def inspect_plecs_header(path: str | Path) -> dict[str, Any]:
    """Read the top-level header of a native .plecs text model (no execution, no writes)."""
    p = Path(path)
    base: dict[str, Any] = {
        "path": str(p),
        "exists": p.exists(),
        "executed": False,
        "read_only": True,
        "file_modified": False,
    }
    if not p.exists():
        base.update(
            {
                "size_bytes": None,
                "parsed": False,
                "is_native_plecs_text": False,
                "error": "file_not_found",
                "header_fields": {},
                "header_keys": [],
            }
        )
        return base
    if not p.is_file():
        base.update(
            {
                "size_bytes": None,
                "parsed": False,
                "is_native_plecs_text": False,
                "error": "not_a_file",
                "header_fields": {},
                "header_keys": [],
            }
        )
        return base
    try:
        raw = p.read_bytes()
        text = raw.decode("utf-8", errors="replace")
        parsed = parse_plecs_header_text(text)
        info: dict[str, Any] = {
            "path": str(p),
            "exists": True,
            "size_bytes": len(raw),
        }
        for key in HEADER_KEYS:
            if key in parsed["header_fields"]:
                info[key] = parsed["header_fields"][key]
        info["model_hash_sha256"] = hashlib.sha256(raw).hexdigest()
        info["executed"] = False
        info["read_only"] = True
        info["file_modified"] = False
        info["parsed"] = bool(parsed["header_fields"])
        info["is_native_plecs_text"] = parsed["is_native_plecs_text"]
        info["header_fields"] = parsed["header_fields"]
        info["header_keys"] = parsed["header_keys"]
        info["missing_legacy_keys"] = parsed["missing_legacy_keys"]
        if not parsed["is_native_plecs_text"]:
            info["parse_note"] = (
                "file does not contain a complete top-level 'Plecs { ... }' header block; "
                "parsed fields may be incomplete"
            )
        return info
    except Exception as exc:
        base.update(
            {
                "size_bytes": None,
                "parsed": False,
                "is_native_plecs_text": False,
                "error": repr(exc),
                "header_fields": {},
                "header_keys": [],
            }
        )
        return base


# ---------------------------------------------------------------------------
# Opt-in localhost XML-RPC client
# ---------------------------------------------------------------------------


def _rpc_result_skeleton(method: Any, host: Any, port: Any) -> dict[str, Any]:
    return {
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


def _rpc_not_attempted(method: str, reason: str) -> dict[str, Any]:
    out = _rpc_result_skeleton(method, DEFAULT_RPC_HOST, None)
    out["error"] = reason
    out["error_type"] = "NetworkCallNotAllowed"
    out["reason"] = reason
    return out


def call_plecs_rpc(
    method: str,
    params: Sequence[Any] = (),
    *,
    allow_network_call: bool = False,
    host: str = DEFAULT_RPC_HOST,
    port: int | None = None,
    timeout_s: float = DEFAULT_RPC_TIMEOUT_S,
    path: str = DEFAULT_RPC_PATH,
) -> dict[str, Any]:
    """Call a PLECS Standalone XML-RPC method, but only when explicitly allowed.

    Safety contract
    ---------------
    * Default ``allow_network_call=False``: no socket is created; returns ``UNVERIFIED``.
    * Only ``host == "127.0.0.1"`` is accepted; any other host is refused before I/O.
    * ``timeout_s`` is clamped to ``[0.05, MAX_RPC_TIMEOUT_S]`` (short timeout).
    * This function never raises network/XML-RPC exceptions; failures are returned as
      ``status="UNVERIFIED"`` with ``error`` / ``error_type``.
    * ``status="VERIFIED_LIVE"`` is returned only when an HTTP 200 XML-RPC response was
      received and a non-fault result was parsed.  That proves the RPC round-trip only;
      ``live_simulation_executed`` always stays ``False`` here.
    """
    out = _rpc_result_skeleton(method, host, port)

    if not isinstance(method, str) or not method.strip():
        out["error"] = "invalid method name (must be a non-empty string)"
        out["error_type"] = "ValueError"
        return out

    if allow_network_call is not True:
        reason = "blocked: allow_network_call is not True (network access is disabled by default)"
        out["error"] = reason
        out["error_type"] = "NetworkCallNotAllowed"
        out["reason"] = reason
        return out
    out["allow_network_call"] = True

    if host != DEFAULT_RPC_HOST:
        out["error"] = f"blocked: only loopback host {DEFAULT_RPC_HOST} is allowed (got {host!r})"
        out["error_type"] = "ValueError"
        return out

    port_int = _parse_port(port)
    if port_int is None:
        out["error"] = f"invalid port: {port!r} (expected integer 1..65535)"
        out["error_type"] = "ValueError"
        return out
    out["port"] = port_int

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
    if timeout_val < 0.05:
        timeout_val = 0.05
        out["timeout_clamped"] = True
    elif timeout_val > MAX_RPC_TIMEOUT_S:
        timeout_val = MAX_RPC_TIMEOUT_S
        out["timeout_clamped"] = True
    out["timeout_s"] = timeout_val

    out["endpoint"] = f"http://{host}:{port_int}{path}"

    try:
        request_body = xmlrpc.client.dumps(
            tuple(params), methodname=method, allow_none=True, encoding="utf-8"
        ).encode("utf-8")
    except Exception as exc:
        out["error"] = f"failed to encode XML-RPC request: {type(exc).__name__}: {exc}"
        out["error_type"] = type(exc).__name__
        return out

    headers = {
        "Content-Type": "text/xml; charset=utf-8",
        "Content-Length": str(len(request_body)),
        "Accept-Encoding": "identity",
        "Connection": "close",
        "User-Agent": "PM-DOS-PLECS-Adapter/v012",
    }

    conn: http.client.HTTPConnection | None = None
    out["network_call_attempted"] = True
    try:
        conn = http.client.HTTPConnection(host, port_int, timeout=timeout_val)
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
    except ConnectionRefusedError as exc:
        out["error_type"] = "ConnectionRefusedError"
        out["error"] = f"connection refused: {exc}"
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


# ---------------------------------------------------------------------------
# Environment probe
# ---------------------------------------------------------------------------


def _resolve_install_roots(roots: Sequence[str | Path] | None) -> list[str]:
    if roots is not None:
        raw_roots = [str(Path(r)) for r in roots]
    else:
        raw_roots = []
        env_home = os.environ.get("PLECS_HOME")
        if env_home:
            raw_roots.append(env_home)
        raw_roots.extend(DEFAULT_INSTALL_ROOTS)
        raw_roots.extend(_read_registry_install_dirs())
    deduped: list[str] = []
    seen: set[str] = set()
    for root in raw_roots:
        key = os.path.normcase(os.path.abspath(root))
        if key in seen:
            continue
        seen.add(key)
        deduped.append(root)
    return deduped


def _discover_installation(roots: Sequence[str | Path] | None) -> dict[str, Any]:
    roots_checked = _resolve_install_roots(roots)
    exe_entries: list[dict[str, Any]] = []
    roots_report: list[dict[str, Any]] = []
    examples_dir: str | None = None
    for root_str in roots_checked:
        root = Path(root_str)
        root_exists = root.is_dir()
        found_here: list[str] = []
        if root_exists:
            for name in EXECUTABLE_NAMES:
                cand = root / name
                if not cand.is_file():
                    continue
                version_info = _read_windows_file_version(cand)
                version = None
                if version_info and version_info.get("available"):
                    version = _short_version(
                        version_info.get("product_version") or version_info.get("file_version")
                    )
                try:
                    size_bytes = cand.stat().st_size
                except OSError:
                    size_bytes = None
                entry = {
                    "path": str(cand),
                    "name": name,
                    "exists": True,
                    "size_bytes": size_bytes,
                    "version": version,
                    "version_info": version_info,
                }
                exe_entries.append(entry)
                found_here.append(name)
            ex = root / "examples"
            if examples_dir is None and ex.is_dir():
                examples_dir = str(ex)
        roots_report.append({"path": str(root), "exists": root_exists, "executables_found": found_here})

    primary = next((e for e in exe_entries if e["name"].lower() == "plecs.exe"), None)
    if primary is None and exe_entries:
        primary = exe_entries[0]
    server = next((e for e in exe_entries if e["name"].lower() == "plecs_server.exe"), None)

    version = primary.get("version") if primary else None
    version_source = None
    if primary and primary.get("version_info") and primary["version_info"].get("available"):
        version_source = "windows_file_versioninfo"

    return {
        "found": bool(exe_entries),
        "roots_checked": roots_checked,
        "roots": roots_report,
        "executables": exe_entries,
        "executable_paths": [e["path"] for e in exe_entries],
        "primary_executable": primary["path"] if primary else None,
        "server_executable": server["path"] if server else None,
        "version": version,
        "version_source": version_source,
        "examples_dir_exists": examples_dir is not None,
        "examples_dir": examples_dir,
        "launch_attempted": False,
    }


def probe_plecs(
    *,
    roots: Sequence[str | Path] | None = None,
    rpc_config: dict[str, Any] | None = None,
    model_paths: Sequence[str | Path] | None = None,
    include_default_sibling: bool = True,
    allow_network_call: bool = False,
    rpc_timeout_s: float = DEFAULT_RPC_TIMEOUT_S,
) -> dict[str, Any]:
    """Read-only PLECS environment probe.

    Returns installation state, executable/version facts, model-header parsing
    capability, RPC preference state and automation state.  It never launches PLECS,
    never writes preferences/models and performs no network I/O unless
    ``allow_network_call=True`` is passed explicitly (then only a short-timeout
    XML-RPC probe to 127.0.0.1 on the configured port).
    """
    installation = _discover_installation(roots)
    executables = installation["executable_paths"]
    version = installation["version"]

    if rpc_config is None:
        resolved_rpc = probe_plecs_rpc_config(version=version)
    elif isinstance(rpc_config, dict):
        resolved_rpc = dict(rpc_config)
    else:
        resolved_rpc = _evaluate_rpc_config(source="not_found", values={})
        resolved_rpc["notes"].append("injected rpc_config was not a dict; treated as unknown")

    # --- model header parser capability (self-test uses an in-memory sample) ---
    self_test_text = (
        "Plecs {\n"
        '  Name "PM_DOS_PARSER_SELF_TEST"\n'
        '  Version "4.7"\n'
        '  CircuitModel "ContStateSpace"\n'
        '  Solver "radau"\n'
        "}\n"
    )
    self_test = parse_plecs_header_text(self_test_text)
    self_test_passed = (
        self_test["is_native_plecs_text"] is True
        and self_test["header_fields"].get("Name") == "PM_DOS_PARSER_SELF_TEST"
        and self_test["header_fields"].get("Version") == "4.7"
        and self_test["header_fields"].get("Solver") == "radau"
    )

    if model_paths is None:
        paths_to_inspect = [_default_sibling_model_path()] if include_default_sibling else []
    else:
        paths_to_inspect = [Path(p) for p in model_paths]
    inspected: list[dict[str, Any]] = []
    for p in paths_to_inspect:
        try:
            inspected.append(inspect_plecs_header(p))
        except Exception as exc:
            inspected.append(
                {
                    "path": str(p),
                    "exists": p.exists(),
                    "executed": False,
                    "read_only": True,
                    "file_modified": False,
                    "parsed": False,
                    "error": repr(exc),
                }
            )

    model_header_parsing = {
        "supported": bool(self_test_passed),
        "engine": "built-in native .plecs text header parser (regex, depth-aware; read-only)",
        "read_only": True,
        "file_writes": False,
        "model_execution": False,
        "supported_keys": list(HEADER_KEYS),
        "self_test_passed": bool(self_test_passed),
        "models_inspected": inspected,
        "existing_default_sibling_found": bool(
            inspected and inspected[0].get("exists") and inspected[0].get("parsed")
        ),
        "notes": [
            "Only the top-level 'Plecs { ... }' header block is parsed; model equations are never evaluated.",
            "Parsing a header never marks a model as executed or verified.",
        ],
    }

    # --- automation / opt-in RPC transport check ---
    network_allowed = allow_network_call is True
    if not network_allowed:
        live_probe = _rpc_not_attempted(
            RPC_PROBE_METHOD,
            "not attempted: allow_network_call=False (offline probe; no network access)",
        )
    else:
        rpc_port = _parse_port(resolved_rpc.get("port"))
        if resolved_rpc.get("state") != "enabled" or rpc_port is None:
            live_probe = _rpc_not_attempted(
                RPC_PROBE_METHOD,
                "not attempted: PLECS RPC preference is not enabled or port is unknown",
            )
        else:
            live_probe = call_plecs_rpc(
                RPC_PROBE_METHOD,
                RPC_PROBE_PARAMS,
                allow_network_call=True,
                host=DEFAULT_RPC_HOST,
                port=rpc_port,
                timeout_s=rpc_timeout_s,
            )

    verified_live = live_probe.get("status") == "VERIFIED_LIVE"
    rpc_transport_reachable = bool(live_probe.get("response_received"))
    automation_notes = [
        "No PLECS process was launched by this probe.",
        "live_simulation_executed=False: no plecs.load/plecs.simulate/plecs.analyze call is made here.",
        "Official automation path is PLECS Standalone's XML-RPC server over localhost; "
        "the RPC preference is disabled by default in PLECS and must be enabled by the user in "
        "PLECS Preferences (General tab) with PLECS restarted afterwards.",
    ]
    if resolved_rpc.get("state") == "enabled":
        automation_notes.append(
            "Readable preferences report XML-RPC enabled on port "
            f"{resolved_rpc.get('port')}; a live connection still requires a running PLECS "
            "instance with the server started and explicit allow_network_call=True."
        )
    elif resolved_rpc.get("state") == "disabled":
        automation_notes.append("Readable preferences report XML-RPC explicitly disabled.")
    else:
        automation_notes.append("RPC preference state is unknown (not found or not readable); enabled=False.")
    if network_allowed and live_probe.get("error"):
        automation_notes.append(f"Live RPC probe: {live_probe.get('error')}")

    automation = {
        "engine": "PLECS Standalone XML-RPC over localhost (http://127.0.0.1:<port>/RPC2)",
        "status": "VERIFIED_LIVE" if verified_live else "UNVERIFIED",
        "verified_live": bool(verified_live),
        "live_simulation_executed": False,
        "launch_attempted": False,
        "network_call_permitted_in_this_probe": network_allowed,
        "rpc_config_state": resolved_rpc.get("state", "unknown"),
        "rpc_config_enabled": bool(resolved_rpc.get("enabled", False)),
        "rpc_port": resolved_rpc.get("port"),
        "rpc_endpoint": resolved_rpc.get("endpoint"),
        "rpc_transport_reachable": rpc_transport_reachable,
        "live_rpc_probe": live_probe,
        "documented_commands": list(DOCUMENTED_RPC_COMMANDS),
        "notes": automation_notes,
    }

    status = "INSTALLED_UNVERIFIED_AUTOMATION" if installation["found"] else "NOT_FOUND"
    return {
        "capability": CAPABILITY,
        "schema_version": PROBE_SCHEMA_VERSION,
        "generated_at": _utc_now_iso(),
        # Legacy keys (kept for scripts/run_capability_checks.py and old reports)
        "status": status,
        "live_simulation_executed": False,
        "executables": executables,
        "examples_dir_exists": bool(installation["examples_dir_exists"]),
        "documented_in_pm_dos": DOCUMENTED_IN_PM_DOS,
        "contract": dict(PLECS_CONTRACT),
        # V0.1.2 additions
        "version": version,
        "installation": installation,
        "model_header_parsing": model_header_parsing,
        "rpc": resolved_rpc,
        "automation": automation,
        "probe_limits": [
            "read-only probe; PLECS is not started",
            "no model is modified or executed",
            "network access is off unless allow_network_call=True",
            "installed != automation verified; VERIFIED_LIVE requires a real successful RPC result",
        ],
    }


def probe_plecs_environment() -> dict[str, Any]:
    """Legacy entry point: read-only PLECS environment probe (no network, no launch)."""
    return probe_plecs(allow_network_call=False)
