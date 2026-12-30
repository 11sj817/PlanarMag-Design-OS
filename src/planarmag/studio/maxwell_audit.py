"""Maxwell 3-D evidence audit and protected DC Conduction entry (Studio V1).

Public API
----------
``preflight_maxwell(require_gib=5.0) -> dict``
    Read-only resource/process/tool pre-flight.  Never imports ``ansys.aedt.core``
    and never launches/stops AEDT.  The memory gate has a hard floor of 5.0 GiB
    that a caller cannot lower; a pre-existing AEDT-related process or low /
    unknown available physical memory returns ``status == "BLOCKED"``.
``catalog_maxwell_evidence(root=None) -> dict``
    Read-only catalog of existing real Maxwell results (PM020 terminal coupon,
    PM020 SPPS, V0.1.6 2via benchmark, V0.1.7 quasi-DC, V0.1.8 blocked DC
    Conduction and the legacy 9 solved cases without terminal evidence).
    Unreadable/moved files are marked missing and a compact embedded summary
    from baseline ``main@7ae4939`` is retained and explicitly labelled.
``audit_terminal_records(records_or_csv=None, source_path=None, *, ...) -> dict``
    Independent terminal V / I / P closure audit.  Voltage is never derived
    from ``P/I``; each record needs its own terminal voltage, terminal current
    and independent loss power.  DC uses ``R_V = V/I`` and ``R_P = P/I^2`` from
    independent sources.  AC records whose voltage is only ``Z * I`` (or whose
    voltage and loss come from the same impedance/loss chain) are downgraded to
    ``SOLVED_UNVERIFIED`` with ``INDEPENDENT_POWER_CLOSURE_UNVERIFIED``.
    Supports real ``terminals.csv`` rows, CSV text and synthetic dicts.
``plan_dc_case(case: dict) -> dict``
    Validate/normalise one DC Conduction case (geometry, material, excitation,
    terminals, mesh/setup, budget, required independent-V/I/P outputs), run the
    read-only preflight and hash the canonical input.  Never executes a solve.
``run_dc_case(spec, out_dir, allow_live=False) -> dict``
    Dry-run by default (no writes, no launch).  Only with ``allow_live=True``
    AND a passing 5 GiB / single-AEDT preflight AND an adapter-compatible spec
    AND a non-existing ``out_dir`` may it call the existing
    ``scripts/run_maxwell_via_dc_v018.py`` adapter.  Existing directories are
    never overwritten; failures and partial artifacts are preserved with a
    receipt including memory / timeout / return-code information.
``compare_ac_dc_anchors(root=None) -> dict``
    Read-only comparison of the 100 Hz / 1 kHz quasi-DC anchor against existing
    DC / 100 kHz / 400 kHz evidence, frequency trend, mesh differences and the
    legacy 9-case missing-terminal limitation.

All public functions return JSON-serialisable dicts (no NaN/Inf).  Hardware is
always ``NOT_RELEASED``; this module never certifies a transformer, insulation,
thermal or manufacturing release.  No network/RPC call is made anywhere.
"""

from __future__ import annotations

import csv
import ctypes
import hashlib
import importlib.metadata
import io
import json
import math
import os
import platform
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

__all__ = [
    "preflight_maxwell",
    "catalog_maxwell_evidence",
    "audit_terminal_records",
    "plan_dc_case",
    "run_dc_case",
    "compare_ac_dc_anchors",
    "MEMORY_GATE_FLOOR_GIB",
    "HARDWARE_STATUS",
]

SCHEMA_VERSION = "1.0.0"
HARDWARE_STATUS = "NOT_RELEASED"
GIB = 1024 ** 3
MEMORY_GATE_FLOOR_GIB = 5.0
PYAEDT_REQUIRED_PREFIX = "1.9"
AEDT_REQUIRED_VERSION = "2026.1"
DC_TOTAL_BUDGET_CAP_S = 700.0
DC_CASE_TIMEBOX_CAP_S = 600.0
PROCESS_NAMES = ("ansysedt.exe", "MAXWELLCOMENGINE.exe", "3dedy.exe", "3dedy")
ROOT = Path(__file__).resolve().parents[3]
ADAPTER_RELPATH = "scripts/run_maxwell_via_dc_v018.py"
ADAPTER_SCRIPT = ROOT / ADAPTER_RELPATH
DEFAULT_TERMINALS_RELPATH = "artifacts/experiments/PM020-20261229-01a2c024/report/terminals.csv"
DEFAULT_REPORT_SUMMARY_RELPATH = "artifacts/experiments/PM020-20261229-01a2c024/report/summary.json"
V014_RELPATH = "artifacts/maxwell_via3d/via3d_live_summary.json"
V015_RELPATH = "artifacts/maxwell_via3d_validation/via3d_validation_summary.json"
V016_PARTIAL_RELPATH = "artifacts/maxwell_via3d_validation_v016/via3d_validation_summary.json"
V016_RELPATH = "artifacts/maxwell_via3d_validation_v016_complete/via3d_validation_summary.json"
V017_RELPATH = "artifacts/maxwell_via3d_lowfreq_v017/via3d_lowfreq_summary.json"
V018_RELPATH = "artifacts/maxwell_via3d_dc_v018/via3d_dc_summary.json"
TERMINAL_BALANCE_RELPATH = "artifacts/validation/maxwell_terminal_balance_v018.json"
TEMP_ROOT = Path(r"D:\Temp\19863\opencode")

STATUS_VERIFIED = "VERIFIED"
STATUS_SOLVED_UNVERIFIED = "SOLVED_UNVERIFIED"
STATUS_INSUFFICIENT = "INSUFFICIENT_TERMINAL_EVIDENCE"
STATUS_FAILED = "FAILED"

_IDENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")


# ---------------------------------------------------------------------------
# Small utilities (pure stdlib, JSON-safe)
# ---------------------------------------------------------------------------
def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _short_error(exc: BaseException, limit: int = 240) -> str:
    text = f"{type(exc).__name__}: {exc}".replace("\r", " ").replace("\n", " ")
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _safe_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        return number if math.isfinite(number) else None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            number = float(text)
        except ValueError:
            return None
        return number if math.isfinite(number) else None
    return None


def _as_number_with_state(value: Any) -> tuple[float | None, str]:
    """Return (finite float or None, state in {'missing','ok','nonfinite','invalid'})."""
    if value is None:
        return None, "missing"
    if isinstance(value, str) and not value.strip():
        return None, "missing"
    if isinstance(value, bool):
        return None, "invalid"
    if isinstance(value, (int, float)):
        number = float(value)
        return (number, "ok") if math.isfinite(number) else (None, "nonfinite")
    if isinstance(value, str):
        try:
            number = float(value.strip())
        except ValueError:
            return None, "invalid"
        return (number, "ok") if math.isfinite(number) else (None, "nonfinite")
    return None, "invalid"


def _json_safe(value: Any) -> Any:
    """Recursively make a value JSON-safe (non-finite floats -> None, complex -> dict)."""
    if isinstance(value, Mapping):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(v) for v in value]
    if isinstance(value, complex):
        re = float(value.real) if math.isfinite(value.real) else None
        im = float(value.imag) if math.isfinite(value.imag) else None
        return {"re": re, "im": im}
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, Path):
        return str(value)
    return str(value)


def _canonical_json(value: Any) -> str:
    return json.dumps(_json_safe(value), sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _canonical_sha256(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _relpath(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except Exception:
        return path.as_posix()


def _write_json_atomic(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    tmp.write_text(json.dumps(_json_safe(payload), ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _run_subprocess(cmd: Sequence[str], *, timeout: float = 10.0, env: Mapping[str, str] | None = None, cwd: str | None = None) -> subprocess.CompletedProcess[str]:
    """Thin read-only subprocess wrapper (tasklist/ps).  Tests may patch this."""
    return subprocess.run(
        list(cmd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=float(timeout),
        env=dict(env) if env is not None else None,
        cwd=cwd,
        check=False,
    )


# ---------------------------------------------------------------------------
# Pre-flight (read-only)
# ---------------------------------------------------------------------------
def _query_memory() -> dict[str, Any]:
    """Cross-platform physical memory probe (read-only)."""
    info: dict[str, Any] = {"free_bytes": None, "total_bytes": None, "source": None, "error": None}
    if os.name == "nt":
        try:
            class _MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            status = _MEMORYSTATUSEX()
            status.dwLength = ctypes.sizeof(status)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                raise OSError("GlobalMemoryStatusEx returned 0")
            info.update(
                free_bytes=int(status.ullAvailPhys),
                total_bytes=int(status.ullTotalPhys),
                source="GlobalMemoryStatusEx",
            )
            return info
        except Exception as exc:  # fall through to /proc/meminfo if present
            info["error"] = _short_error(exc)
    try:
        page_size = int(os.sysconf("SC_PAGE_SIZE"))
        avail_pages = int(os.sysconf("SC_AVPHYS_PAGES"))
        total_pages = int(os.sysconf("SC_PHYS_PAGES"))
        if page_size > 0 and avail_pages > 0 and total_pages > 0:
            info.update(
                free_bytes=page_size * avail_pages,
                total_bytes=page_size * total_pages,
                source="os.sysconf",
                error=None,
            )
            return info
        raise OSError("sysconf returned non-positive values")
    except Exception as exc:
        if not info.get("error"):
            info["error"] = _short_error(exc)
    try:
        proc_meminfo = Path("/proc/meminfo")
        if proc_meminfo.is_file():
            values: dict[str, int] = {}
            for line in proc_meminfo.read_text(encoding="utf-8", errors="replace").splitlines():
                parts = line.split()
                if len(parts) >= 2 and parts[0] in ("MemAvailable:", "MemTotal:"):
                    try:
                        values[parts[0].rstrip(":")] = int(parts[1]) * 1024
                    except ValueError:
                        pass
            if "MemAvailable" in values and "MemTotal" in values:
                info.update(
                    free_bytes=values["MemAvailable"],
                    total_bytes=values["MemTotal"],
                    source="/proc/meminfo",
                    error=None,
                )
                return info
    except Exception as exc:
        info["error"] = _short_error(exc)
    return info


def _memory_free_gib(memory: Mapping[str, Any] | None) -> float | None:
    if not isinstance(memory, Mapping):
        return None
    free_bytes = memory.get("free_bytes")
    if isinstance(free_bytes, bool) or not isinstance(free_bytes, (int, float)):
        return None
    if not math.isfinite(float(free_bytes)) or float(free_bytes) < 0:
        return None
    return round(float(free_bytes) / GIB, 3)


def _scan_processes() -> tuple[dict[str, list[int]], dict[str, Any]]:
    """Read-only scan for AEDT/Maxwell-related processes.  Never starts/stops any."""
    processes: dict[str, list[int]] = {name: [] for name in PROCESS_NAMES}
    probe: dict[str, Any] = {"available": False, "method": None, "error": None}
    try:
        wanted = {name.lower(): name for name in PROCESS_NAMES}
        if os.name == "nt":
            probe["method"] = "tasklist"
            completed = _run_subprocess(["tasklist", "/FO", "CSV", "/NH"], timeout=10.0)
            if int(completed.returncode) != 0:
                raise RuntimeError(f"tasklist rc={completed.returncode}: {(completed.stderr or '').strip()[:160]}")
            for row in csv.reader(io.StringIO(completed.stdout or "")):
                if len(row) < 2:
                    continue
                name = (row[0] or "").strip()
                canonical = wanted.get(name.lower())
                if canonical is None:
                    continue
                try:
                    pid = int((row[1] or "").strip())
                except ValueError:
                    continue
                processes[canonical].append(pid)
        else:
            probe["method"] = "ps"
            completed = _run_subprocess(["ps", "-eo", "pid=,comm="], timeout=10.0)
            if int(completed.returncode) != 0:
                raise RuntimeError(f"ps rc={completed.returncode}: {(completed.stderr or '').strip()[:160]}")
            posix_map = {
                "ansysedt": "ansysedt.exe",
                "ansysedt.exe": "ansysedt.exe",
                "maxwellcomengine": "MAXWELLCOMENGINE.exe",
                "maxwellcomengine.exe": "MAXWELLCOMENGINE.exe",
                "3dedy": "3dedy",
                "3dedy.exe": "3dedy.exe",
            }
            for line in (completed.stdout or "").splitlines():
                parts = line.strip().split(None, 1)
                if len(parts) != 2:
                    continue
                try:
                    pid = int(parts[0])
                except ValueError:
                    continue
                canonical = posix_map.get(parts[1].strip().lower())
                if canonical:
                    processes[canonical].append(pid)
        for name in processes:
            processes[name] = sorted(set(processes[name]))
        probe["available"] = True
    except Exception as exc:
        probe["error"] = _short_error(exc)
    return processes, probe


def _pyaedt_info() -> dict[str, Any]:
    info: dict[str, Any] = {
        "pyaedt_version": None,
        "ansys_aedt_core_version": None,
        "pyaedt_ok": False,
        "error": None,
    }
    try:
        info["pyaedt_version"] = str(importlib.metadata.version("pyaedt"))
    except Exception:
        info["pyaedt_version"] = None
    try:
        info["ansys_aedt_core_version"] = str(importlib.metadata.version("ansys-aedt-core"))
    except Exception:
        info["ansys_aedt_core_version"] = None
    version = info.get("pyaedt_version")
    info["pyaedt_ok"] = bool(isinstance(version, str) and version.startswith(PYAEDT_REQUIRED_PREFIX))
    if not info["pyaedt_ok"]:
        info["error"] = "pyaedt distribution 1.9.x not found"
    return info


def _detect_ansysedt() -> dict[str, Any]:
    """Locate ansysedt.exe read-only via the existing Studio environment helpers."""
    out: dict[str, Any] = {
        "found": False,
        "paths": [],
        "path": None,
        "file_version": None,
        "product_version": None,
        "version_2026_1": False,
        "error": None,
    }
    try:
        from planarmag.studio import environment as studio_environment

        paths = list(studio_environment._find_ansysedt() or [])
        out["paths"] = paths[:12]
        out["found"] = bool(paths)
        if not paths:
            return out
        chosen = None
        chosen_info: dict[str, Any] = {}
        for candidate in paths[:12]:
            pe = studio_environment._pe_version_strings(candidate) or {}
            pv = str(pe.get("product_version") or "")
            fv = str(pe.get("file_version") or "")
            is_target = pv.startswith(AEDT_REQUIRED_VERSION) or fv.startswith(AEDT_REQUIRED_VERSION) or "v261" in os.path.normcase(candidate)
            if is_target:
                chosen = candidate
                chosen_info = pe
                break
        if chosen is None:
            chosen = paths[0]
            chosen_info = studio_environment._pe_version_strings(chosen) or {}
        pv = str(chosen_info.get("product_version") or "")
        fv = str(chosen_info.get("file_version") or "")
        out.update(
            path=chosen,
            file_version=fv or None,
            product_version=pv or None,
            version_2026_1=bool(
                pv.startswith(AEDT_REQUIRED_VERSION)
                or fv.startswith(AEDT_REQUIRED_VERSION)
                or "v261" in os.path.normcase(chosen)
            ),
        )
    except Exception as exc:
        out["error"] = _short_error(exc)
    return out


def _disk_info() -> dict[str, Any]:
    info: dict[str, Any] = {
        "status": "UNVERIFIED",
        "free_gib": None,
        "temp_root_exists": False,
        "note": "Read-only advisory free-space probe; disk space is not a launch gate in preflight (adapter enforces its own drive gate).",
    }
    try:
        if TEMP_ROOT.exists():
            info["temp_root_exists"] = True
            usage = shutil.disk_usage(str(TEMP_ROOT))
            info["free_gib"] = round(float(usage.free) / GIB, 3)
    except Exception as exc:
        info["error"] = _short_error(exc)
    return info


def preflight_maxwell(require_gib: float = 5.0) -> dict[str, Any]:
    """Read-only Maxwell/AEDT pre-flight with a non-lowerable 5.0 GiB memory gate."""
    warnings: list[str] = []
    try:
        requested = float(require_gib)
    except (TypeError, ValueError):
        requested = MEMORY_GATE_FLOOR_GIB
        warnings.append(f"invalid require_gib={require_gib!r}; using {MEMORY_GATE_FLOOR_GIB} GiB floor")
    if not math.isfinite(requested) or requested <= 0:
        warnings.append(f"non-positive/non-finite require_gib={require_gib!r}; using {MEMORY_GATE_FLOOR_GIB} GiB floor")
        requested = MEMORY_GATE_FLOOR_GIB
    gate_gib = max(MEMORY_GATE_FLOOR_GIB, requested)
    if requested < MEMORY_GATE_FLOOR_GIB:
        warnings.append(
            f"requested memory gate {requested:g} GiB is below the {MEMORY_GATE_FLOOR_GIB:.1f} GiB floor; gate not lowered"
        )

    memory = _query_memory()
    free_gib = _memory_free_gib(memory)
    processes, process_probe = _scan_processes()
    pyaedt = _pyaedt_info()
    ansysedt = _detect_ansysedt()
    disk = _disk_info()
    license_info = {
        "status": "UNVERIFIED",
        "checked": False,
        "note": "License availability is not queried directly (no license utility / RPC call); must be confirmed by the human operator before a live solve.",
    }

    reasons: list[str] = []
    checks: dict[str, Any] = {}
    if pyaedt.get("pyaedt_ok"):
        checks["pyaedt"] = {"status": "PASS", "version": pyaedt.get("pyaedt_version")}
    else:
        checks["pyaedt"] = {"status": "FAIL", "version": pyaedt.get("pyaedt_version")}
        reasons.append(
            f"PyAEDT {PYAEDT_REQUIRED_PREFIX}.x distribution not available (found {pyaedt.get('pyaedt_version')!r})"
        )

    if ansysedt.get("found") and ansysedt.get("version_2026_1"):
        checks["ansysedt"] = {
            "status": "PASS",
            "path": ansysedt.get("path"),
            "product_version": ansysedt.get("product_version"),
            "file_version": ansysedt.get("file_version"),
        }
    else:
        checks["ansysedt"] = {
            "status": "FAIL",
            "found": bool(ansysedt.get("found")),
            "product_version": ansysedt.get("product_version"),
            "file_version": ansysedt.get("file_version"),
        }
        if not ansysedt.get("found"):
            reasons.append(f"ansysedt.exe {AEDT_REQUIRED_VERSION} not found")
        else:
            reasons.append(
                f"ansysedt.exe {AEDT_REQUIRED_VERSION} not available (found version "
                f"{ansysedt.get('product_version') or ansysedt.get('file_version')!r})"
            )

    if free_gib is None:
        checks["memory"] = {"status": "UNVERIFIED", "free_gib": None, "gate_gib": gate_gib}
        reasons.append(
            f"available physical memory could not be determined (UNVERIFIED): {memory.get('error') or 'probe failed'}"
        )
    elif free_gib + 1e-9 < gate_gib:
        checks["memory"] = {"status": "FAIL", "free_gib": free_gib, "gate_gib": gate_gib}
        reasons.append(f"available physical memory {free_gib} GiB < gate {gate_gib:g} GiB")
    else:
        checks["memory"] = {"status": "PASS", "free_gib": free_gib, "gate_gib": gate_gib}

    existing_procs = {name: pids for name, pids in processes.items() if pids}
    if not process_probe.get("available"):
        checks["processes"] = {"status": "UNVERIFIED", "error": process_probe.get("error")}
        reasons.append(f"process list probe unavailable: {process_probe.get('error')}")
    elif existing_procs:
        checks["processes"] = {"status": "FAIL", "existing": existing_procs}
        summary = ", ".join(f"{name}={pids}" for name, pids in sorted(existing_procs.items()))
        reasons.append(f"pre-existing AEDT-related process(es) found: {summary}")
    else:
        checks["processes"] = {"status": "PASS", "existing": {}}

    checks["disk"] = {"status": "UNVERIFIED", "free_gib": disk.get("free_gib")}
    checks["license"] = {"status": "UNVERIFIED"}

    ok = not reasons
    status = "OK" if ok else "BLOCKED"
    versions = {
        "pyaedt": pyaedt.get("pyaedt_version"),
        "ansys_aedt_core": pyaedt.get("ansys_aedt_core_version"),
        "ansysedt_path": ansysedt.get("path"),
        "ansysedt_file_version": ansysedt.get("file_version"),
        "ansysedt_product_version": ansysedt.get("product_version"),
        "python": platform.python_version(),
        "platform": platform.platform(),
    }
    return {
        "schema_version": "studio_maxwell_preflight_v1",
        "kind": "maxwell_preflight",
        "checked_at_utc": _utc_now(),
        "read_only": True,
        "launch_attempted": False,
        "hardware": HARDWARE_STATUS,
        "ok": bool(ok),
        "status": status,
        "reasons": reasons,
        "warnings": warnings,
        "free_gib": free_gib,
        "memory": {
            "free_gib": free_gib,
            "free_bytes": memory.get("free_bytes"),
            "total_bytes": memory.get("total_bytes"),
            "total_gib": round(float(memory["total_bytes"]) / GIB, 3)
            if isinstance(memory.get("total_bytes"), (int, float)) and math.isfinite(float(memory["total_bytes"]))
            else None,
            "source": memory.get("source"),
            "error": memory.get("error"),
            "gate_gib": gate_gib,
            "gate_floor_gib": MEMORY_GATE_FLOOR_GIB,
            "requested_gate_gib": requested,
        },
        "processes": processes,
        "existing_processes": existing_procs,
        "process_probe": process_probe,
        "versions": versions,
        "checks": checks,
        "disk": disk,
        "license": license_info,
        "disk_status": disk.get("status", "UNVERIFIED"),
        "license_status": license_info.get("status", "UNVERIFIED"),
        "gate_gib": gate_gib,
        "require_gib_requested": require_gib,
        "rules": [
            "read-only preflight; no AEDT/Maxwell process is started or stopped",
            f"available physical memory must be >= {MEMORY_GATE_FLOOR_GIB:g} GiB (floor cannot be lowered)",
            "no pre-existing ansysedt.exe / MAXWELLCOMENGINE.exe / 3dedy.exe / 3dedy process",
            "PyAEDT 1.9.x distribution and ansysedt.exe 2026.1 must be present",
            "disk and license are UNVERIFIED unless separately confirmed by the operator",
        ],
    }


# ---------------------------------------------------------------------------
# Compact baseline summaries (fallback when artifacts are moved/unreadable)
# ---------------------------------------------------------------------------
_COMPACT_PM020_TERMINAL: dict[str, Any] = {
    "status": "VERIFIED",
    "records": 48,
    "solver_reported_verified": 48,
    "dc_rows": 12,
    "dc_coarse_rows": 8,
    "dc_fine_rows": 4,
    "ac_rows": 36,
    "frequencies_hz": [0, 100, 100000, 400000],
    "fine_r_ranges_mohm_by_hz": {
        "0": [2.446524093283813, 2.5331453864844646],
        "100": [2.4660091060000005, 2.547650522],
        "100000": [2.4838564140000003, 2.5620484000000006],
        "400000": [2.6112495600000005, 2.673082432],
    },
    "dc_fine_r_mohm": {
        "bare_axial": 2.4946581350353647,
        "bare_transverse": 2.5331453864844646,
        "landed_axial": 2.446524093283813,
        "landed_transverse": 2.488638905406599,
    },
    "kcl_max_fraction": 0.00046278347285521573,
    "kcl_max_percent": 0.046278347285521576,
    "power_deviation_max_fraction": 0.0006126602411862979,
    "power_deviation_max_percent": 0.061266024118629796,
    "ac_independent_power_closure": "UNVERIFIED",
    "fine_duplicates": 0,
    "fine_unique_case_ids": 16,
    "l4_count": 0,
}

_COMPACT_PM020_SPPS: dict[str, Any] = {
    "status": "VERIFIED",
    "runs": 2,
    "frequency_hz": 100000.0,
    "coarse": {
        "loss_w": 0.01846170261,
        "lm_2m_h": 9.576843527317623e-07,
        "lsc_h": 1.9783315255114165e-08,
        "lp_open_h": 9.663586684387529e-07,
        "k": 0.9898426229175649,
        "tetrahedra": 80437,
        "passes": 3,
    },
    "fine": {
        "loss_w": 0.01843024585,
        "lm_2m_h": 9.56057864652806e-07,
        "lsc_h": 1.9657690979545366e-08,
        "lp_open_h": 9.646947514143647e-07,
        "k": 0.9898903411115373,
        "tetrahedra": 118026,
        "passes": 2,
    },
    "mesh_sensitivity_fractions": {
        "lm_2m_h": 0.0017012443902095775,
        "lsc_h": 0.006390591636602494,
        "loss_w": 0.0017068008889311592,
        "post_mean_bz_rms_t": 0.0036519569308408606,
    },
}

_COMPACT_V016: dict[str, Any] = {
    "status": "VERIFIED_LIVE_BENCHMARK",
    "r_ac_100k_coarse_mohm": 2.416328138,
    "r_ac_100k_fine_mohm": 2.415683894,
    "r_ac_400k_coarse_mohm": 2.561313438,
    "r_ac_400k_fine_mohm": 2.561306864,
    "mesh_change_100k_pct": -0.026662107263846203,
    "mesh_change_400k_pct": -0.000256665189906853,
    "frequency_change_100k_to_400k_coarse_pct": 6.000232241636039,
    "frequency_change_100k_to_400k_fine_pct": 6.0282295362275695,
    "mesh_elements_100k_coarse": 179101,
    "mesh_elements_100k_fine": 303938,
    "mesh_elements_400k_coarse": 179100,
    "mesh_elements_400k_fine": 303941,
    "mesh_max_length_coarse_mm": 0.2,
    "mesh_max_length_fine_mm": 0.15,
    "solved_cases": 3,
    "cases_planned": 4,
    "optional_repro_skipped": True,
}

_COMPACT_V017: dict[str, Any] = {
    "status": "UNVERIFIED_LIVE",
    "r_ac_100hz_mohm": 2.386988992,
    "raw_solid_loss_100hz_w": 0.001193494496,
    "r_ac_1khz_mohm": 2.386992622,
    "raw_solid_loss_1khz_w": 0.001193496311,
    "is_certified_rdc": False,
    "is_dc_conduction_result": False,
    "kind": "QUASI_DC_LOWFREQUENCY_EDDYCURRENT_ANCHOR",
    "amplitude_a": 1.0,
    "amplitude_convention": "peak_phasor_AEDT_assign_current_numeric",
    "loss_convention": "R_ac = 2*P_solid_w/I_peak^2 (time-average loss, peak phasor)",
    "cases_solved": 2,
}

_COMPACT_V018: dict[str, Any] = {
    "status": "BLOCKED",
    "run_id": "v018_blocked_memory_gate",
    "status_reason": "Pre-flight BLOCKED before launching AEDT: available physical memory 4.177 GB < gate 5 GB",
    "r_dc_mohm": None,
    "raw_ohmic_loss_w": None,
    "real_dc_conduction_solved": False,
    "verified_live": False,
    "is_certified_rdc": False,
    "memory_available_gb": 4.177,
    "memory_gate_gb": 5.0,
    "attempted": False,
    "case_status": "BLOCKED_PREFLIGHT",
    "temp_bytes_deleted": 0,
    "solution_type_requested": "DC Conduction",
}

_COMPACT_OLD9: dict[str, Any] = {
    "status": "INSUFFICIENT_TERMINAL_EVIDENCE",
    "verdict": "UNVERIFIED",
    "cases_total": 15,
    "cases_solved": 9,
    "cases_failed": 4,
    "cases_skipped_or_not_run": 2,
    "solved_with_terminal_currents": 0,
    "solved_with_terminal_voltages": 0,
    "solved_with_terminal_complex_power": 0,
    "dc_conduction_cases": 0,
    "solved_cases_missing_terminal_evidence": [
        "v014_100k_live:100k_live",
        "v015_validation:100k_coarse_repro",
        "v016_partial_attempt:400k_coarse",
        "v016_partial_attempt:100k_fine",
        "v016_complete:400k_coarse",
        "v016_complete:100k_fine",
        "v016_complete:400k_fine",
        "v017_lowfreq:100hz_coarse",
        "v017_lowfreq:1khz_coarse_optional",
    ],
    "legacy_sources": [
        {"source_id": "v014_100k_live", "version": "V0.1.4", "declared_status": "UNVERIFIED_LIVE", "n_cases": 1, "n_solved": 1},
        {"source_id": "v015_validation", "version": "V0.1.5", "declared_status": "FAILED", "n_cases": 4, "n_solved": 1},
        {"source_id": "v016_partial_attempt", "version": "V0.1.6-partial", "declared_status": "UNVERIFIED_LIVE", "n_cases": 4, "n_solved": 2},
        {"source_id": "v016_complete", "version": "V0.1.6", "declared_status": "VERIFIED_LIVE_BENCHMARK", "n_cases": 4, "n_solved": 3},
        {"source_id": "v017_lowfreq", "version": "V0.1.7", "declared_status": "UNVERIFIED_LIVE", "n_cases": 2, "n_solved": 2},
    ],
}


# ---------------------------------------------------------------------------
# Catalog
# ---------------------------------------------------------------------------
def _load_json_file(path: Path) -> tuple[Any | None, dict[str, Any]]:
    meta: dict[str, Any] = {"status": "MISSING", "sha256": None, "size_bytes": None, "error": None}
    if not path.is_file():
        meta["error"] = "file not found"
        return None, meta
    try:
        raw = path.read_bytes()
        meta["sha256"] = _sha256_bytes(raw)
        meta["size_bytes"] = len(raw)
        data = json.loads(raw.decode("utf-8-sig"))
        meta["status"] = "OK"
        return data, meta
    except Exception as exc:
        meta["status"] = "READ_ERROR"
        meta["error"] = _short_error(exc)
        return None, meta


def _parse_terminals_csv(path: Path) -> tuple[list[dict[str, str]] | None, dict[str, Any]]:
    meta: dict[str, Any] = {"status": "MISSING", "sha256": None, "size_bytes": None, "error": None}
    if not path.is_file():
        meta["error"] = "file not found"
        return None, meta
    try:
        raw = path.read_bytes()
        meta["sha256"] = _sha256_bytes(raw)
        meta["size_bytes"] = len(raw)
        text = raw.decode("utf-8-sig")
        rows = [dict(row) for row in csv.DictReader(io.StringIO(text))]
        meta["status"] = "OK"
        return rows, meta
    except Exception as exc:
        meta["status"] = "READ_ERROR"
        meta["error"] = _short_error(exc)
        return None, meta


def _terminal_rows_summary(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    states = [str(r.get("state", "")) for r in rows]
    verified_states = sum(1 for s in states if s.upper() == "VERIFIED")
    hz_values: set[float] = set()
    dc_rows = dc_coarse = dc_fine = 0
    ac_rows = 0
    fine_ids: list[str] = []
    fine_physical: list[tuple[str, str, str, str]] = []
    kcl_max: float | None = None
    pdev_max: float | None = None
    fine_ranges: dict[str, list[float]] = {}
    dc_fine_map: dict[str, float] = {}
    for row in rows:
        hz = _safe_float(row.get("hz"))
        if hz is not None:
            hz_values.add(hz)
        mesh = str(row.get("mesh", ""))
        is_dc = hz is not None and abs(hz) < 1e-12
        if is_dc:
            dc_rows += 1
            if mesh == "coarse":
                dc_coarse += 1
            elif mesh == "fine":
                dc_fine += 1
        else:
            ac_rows += 1
        kcl = _safe_float(row.get("kcl_fraction"))
        if kcl is not None:
            kcl_max = kcl if kcl_max is None else max(kcl_max, kcl)
        pfrac = _safe_float(row.get("power_fraction"))
        if pfrac is not None:
            pdev_max = pfrac if pdev_max is None else max(pdev_max, pfrac)
        r_ohm = _safe_float(row.get("R_ohm"))
        if mesh == "fine" and r_ohm is not None and hz is not None:
            hz_key = str(int(round(hz)))
            lo_hi = fine_ranges.setdefault(hz_key, [r_ohm * 1e3, r_ohm * 1e3])
            lo_hi[0] = min(lo_hi[0], r_ohm * 1e3)
            lo_hi[1] = max(lo_hi[1], r_ohm * 1e3)
            if abs(hz) < 1e-12:
                variant = "landed" if str(row.get("landed", "")).lower() == "true" else "bare"
                layout = str(row.get("layout", ""))
                if variant and layout:
                    dc_fine_map[f"{variant}_{layout}"] = r_ohm * 1e3
            if row.get("case_id"):
                fine_ids.append(str(row.get("case_id")))
            fine_physical.append((str(row.get("landed")), str(row.get("layout")), str(row.get("hz")), mesh))
    duplicate_ids = len(fine_ids) - len(set(fine_ids))
    duplicate_physical = len(fine_physical) - len(set(fine_physical))
    fine_duplicates = max(duplicate_ids, duplicate_physical) if fine_ids else 0
    return {
        "status": "VERIFIED" if (rows and verified_states == len(rows)) else ("PARTIAL" if rows else "NO_ROWS"),
        "records": len(rows),
        "solver_reported_verified": verified_states,
        "dc_rows": dc_rows,
        "dc_coarse_rows": dc_coarse,
        "dc_fine_rows": dc_fine,
        "ac_rows": ac_rows,
        "frequencies_hz": sorted(hz_values),
        "fine_r_ranges_mohm_by_hz": fine_ranges,
        "dc_fine_r_mohm": dc_fine_map,
        "kcl_max_fraction": kcl_max,
        "kcl_max_percent": round(kcl_max * 100.0, 12) if kcl_max is not None else None,
        "power_deviation_max_fraction": pdev_max,
        "power_deviation_max_percent": round(pdev_max * 100.0, 12) if pdev_max is not None else None,
        "ac_independent_power_closure": "UNVERIFIED" if ac_rows else "NOT_APPLICABLE",
        "fine_duplicates": fine_duplicates,
        "fine_unique_case_ids": len(set(fine_ids)),
    }


def _extract_spps(summary: Mapping[str, Any]) -> dict[str, Any] | None:
    spps = summary.get("spps")
    if not isinstance(spps, Mapping):
        return None
    runs = spps.get("runs") if isinstance(spps.get("runs"), list) else []
    out: dict[str, Any] = {
        "status": spps.get("state"),
        "runs": len(runs),
        "checks": _json_safe(spps.get("checks") or {}),
        "attempts": _json_safe(spps.get("attempts") or []),
    }
    for run in runs:
        if not isinstance(run, Mapping):
            continue
        case = run.get("case") if isinstance(run.get("case"), Mapping) else {}
        mesh = str(case.get("mesh") or "")
        if mesh in ("coarse", "fine"):
            out[mesh] = {
                "loss_w": _safe_float(run.get("loss_w")),
                "lm_2m_h": _safe_float(run.get("lm_2m_h")),
                "lsc_h": _safe_float(run.get("lsc_h")),
                "lp_open_h": _safe_float(run.get("lp_open_h")),
                "k": _safe_float(run.get("k")),
                "matrix_power_w": _safe_float(run.get("matrix_power_w")),
                "tetrahedra": run.get("tetrahedra"),
                "passes": run.get("passes"),
                "state": run.get("state"),
            }
            out["frequency_hz"] = _safe_float(case.get("hz"))
    return out


def _extract_v016(data: Mapping[str, Any]) -> dict[str, Any]:
    mesh = data.get("mesh_convergence") if isinstance(data.get("mesh_convergence"), Mapping) else {}
    per_freq = mesh.get("per_frequency") if isinstance(mesh.get("per_frequency"), Mapping) else {}
    trend = data.get("frequency_trend") if isinstance(data.get("frequency_trend"), Mapping) else {}
    values: dict[str, Any] = {"status": str(data.get("status") or "")}
    cases = data.get("cases") if isinstance(data.get("cases"), list) else []
    values["cases_planned"] = len(cases)
    values["solved_cases"] = sum(1 for c in cases if isinstance(c, Mapping) and c.get("solved"))
    values["optional_repro_skipped"] = any(
        isinstance(c, Mapping) and c.get("case_id") == "100k_coarse_repro" and c.get("case_status") == "SKIPPED_BUDGET"
        for c in cases
    )
    for label, key_prefix in (("100k", "100k"), ("400k", "400k")):
        entry = per_freq.get(label) if isinstance(per_freq.get(label), Mapping) else {}
        coarse = entry.get("coarse") if isinstance(entry.get("coarse"), Mapping) else {}
        fine = entry.get("fine") if isinstance(entry.get("fine"), Mapping) else {}
        values[f"r_ac_{key_prefix}_coarse_mohm"] = _safe_float(coarse.get("r_ac_mohm"))
        values[f"r_ac_{key_prefix}_fine_mohm"] = _safe_float(fine.get("r_ac_mohm"))
        values[f"mesh_change_{label}_pct"] = _safe_float(entry.get("signed_relative_change_pct"))
        values[f"mesh_elements_{key_prefix}_coarse"] = coarse.get("total_mesh_elements")
        values[f"mesh_elements_{key_prefix}_fine"] = fine.get("total_mesh_elements")
        values[f"mesh_max_length_{key_prefix}_coarse_mm"] = _safe_float(coarse.get("mesh_max_length_mm"))
        values[f"mesh_max_length_{key_prefix}_fine_mm"] = _safe_float(fine.get("mesh_max_length_mm"))
    coarse_trend = trend.get("coarse") if isinstance(trend.get("coarse"), Mapping) else {}
    fine_trend = trend.get("fine") if isinstance(trend.get("fine"), Mapping) else {}
    values["frequency_change_100k_to_400k_coarse_pct"] = _safe_float(coarse_trend.get("relative_change_400k_vs_100k_pct"))
    values["frequency_change_100k_to_400k_fine_pct"] = _safe_float(fine_trend.get("relative_change_400k_vs_100k_pct"))
    values["mesh_max_length_coarse_mm"] = _safe_float(mesh.get("mesh_max_length_coarse_mm")) or values.get("mesh_max_length_100k_coarse_mm")
    values["mesh_max_length_fine_mm"] = _safe_float(mesh.get("mesh_max_length_fine_mm")) or values.get("mesh_max_length_100k_fine_mm")
    return values


def _extract_v017(data: Mapping[str, Any]) -> dict[str, Any]:
    anchor = data.get("lowfreq_anchor") if isinstance(data.get("lowfreq_anchor"), Mapping) else {}
    r100 = _safe_float(anchor.get("r_ac_mohm"))
    loss100 = _safe_float(anchor.get("raw_solid_loss_w"))
    r1k = None
    loss1k = None
    cases = data.get("cases") if isinstance(data.get("cases"), list) else []
    solved = 0
    for case in cases:
        if not isinstance(case, Mapping):
            continue
        if case.get("solved"):
            solved += 1
        for result in case.get("results") or []:
            if not isinstance(result, Mapping):
                continue
            hz = _safe_float(result.get("frequency_hz"))
            if hz is not None and abs(hz - 1000.0) < 1e-6:
                r1k = _safe_float(result.get("r_ac_mohm"))
                loss1k = _safe_float(result.get("raw_solid_loss_w"))
    return {
        "status": str(data.get("status") or ""),
        "r_ac_100hz_mohm": r100,
        "raw_solid_loss_100hz_w": loss100,
        "r_ac_1khz_mohm": r1k,
        "raw_solid_loss_1khz_w": loss1k,
        "is_certified_rdc": bool(anchor.get("is_certified_rdc")),
        "is_dc_conduction_result": bool(anchor.get("is_dc_conduction_result")),
        "kind": anchor.get("kind"),
        "amplitude_a": _safe_float(anchor.get("amplitude_a")),
        "amplitude_convention": anchor.get("amplitude_convention"),
        "loss_convention": anchor.get("loss_convention"),
        "cases_solved": solved,
    }


def _extract_v018(data: Mapping[str, Any]) -> dict[str, Any]:
    anchor = data.get("dc_anchor") if isinstance(data.get("dc_anchor"), Mapping) else {}
    pre = data.get("preflight") if isinstance(data.get("preflight"), Mapping) else {}
    cases = data.get("cases") if isinstance(data.get("cases"), list) else []
    first_case = cases[0] if cases and isinstance(cases[0], Mapping) else {}
    cleanup = data.get("raw_cleanup_totals") if isinstance(data.get("raw_cleanup_totals"), Mapping) else {}
    return {
        "status": str(data.get("status") or ""),
        "run_id": data.get("run_id"),
        "status_reason": data.get("status_reason"),
        "r_dc_mohm": _safe_float(anchor.get("r_dc_mohm")),
        "raw_ohmic_loss_w": _safe_float(anchor.get("raw_ohmic_loss_w")),
        "real_dc_conduction_solved": bool(data.get("real_dc_conduction_solved")),
        "verified_live": bool(data.get("verified_live")),
        "is_certified_rdc": bool(data.get("is_certified_rdc")),
        "memory_available_gb": _safe_float(pre.get("memory_available_gb")),
        "memory_gate_gb": _safe_float(pre.get("memory_gate_gb")),
        "attempted": bool(first_case.get("attempted")),
        "case_status": first_case.get("case_status"),
        "temp_bytes_deleted": cleanup.get("total_bytes_deleted"),
        "solution_type_requested": (data.get("harness") or {}).get("solution_type_requested")
        if isinstance(data.get("harness"), Mapping)
        else None,
    }


def _extract_old9(data: Mapping[str, Any]) -> dict[str, Any]:
    summary = data.get("summary") if isinstance(data.get("summary"), Mapping) else {}
    inputs = data.get("inputs") if isinstance(data.get("inputs"), list) else []
    legacy_sources = []
    for item in inputs:
        if isinstance(item, Mapping):
            legacy_sources.append(
                {
                    "source_id": item.get("source_id"),
                    "version": item.get("version"),
                    "declared_status": item.get("declared_status"),
                    "n_cases": item.get("n_cases"),
                    "n_solved": item.get("n_solved"),
                    "sha256": item.get("sha256"),
                }
            )
    return {
        "status": str(data.get("overall_status") or ""),
        "verdict": data.get("overall_verdict"),
        "cases_total": summary.get("cases_total"),
        "cases_solved": summary.get("cases_solved"),
        "cases_failed": summary.get("cases_failed"),
        "cases_skipped_or_not_run": summary.get("cases_skipped_or_not_run"),
        "solved_with_terminal_currents": summary.get("solved_cases_with_terminal_currents"),
        "solved_with_terminal_voltages": summary.get("solved_cases_with_terminal_voltages_or_drop"),
        "solved_with_terminal_complex_power": summary.get("solved_cases_with_terminal_complex_power"),
        "dc_conduction_cases": summary.get("dc_conduction_cases"),
        "solved_cases_missing_terminal_evidence": _json_safe(summary.get("solved_terminal_balance_insufficient") or []),
        "legacy_sources": legacy_sources,
    }


def catalog_maxwell_evidence(root: str | Path | None = None) -> dict[str, Any]:
    """Read-only catalog of existing Maxwell evidence with compact fallback on missing files."""
    root_path = Path(root).resolve() if root is not None else ROOT
    missing: list[str] = []
    warnings: list[str] = []

    def _cat(
        *,
        relpath: str,
        meta: Mapping[str, Any],
        compact: Mapping[str, Any],
        values: Mapping[str, Any] | None,
        units: Mapping[str, str],
        boundary: str,
        cat_warnings: list[str],
        available: bool,
        status: str,
    ) -> dict[str, Any]:
        is_missing = not available
        cat_warnings_out = list(cat_warnings)
        if is_missing:
            missing.append(relpath)
            msg = f"{relpath}: missing/unreadable ({meta.get('error')}); using embedded compact summary (baseline main@7ae4939), not a fresh read"
            warnings.append(msg)
            cat_warnings_out.append(msg)
        return {
            "category": relpath,
            "path": relpath,
            "relpath": relpath,
            "available": bool(available),
            "status": status if available else "MISSING",
            "last_known_status": compact.get("status"),
            "source_status": meta.get("status"),
            "source_error": meta.get("error"),
            "sha256": meta.get("sha256"),
            "size_bytes": meta.get("size_bytes"),
            "values": _json_safe(values if values is not None else compact),
            "units": dict(units),
            "boundary": boundary,
            "warnings": cat_warnings_out,
            "compact_summary": _json_safe(compact),
            "from_compact_summary": bool(is_missing),
        }

    # --- PM020 main terminal campaign (terminals.csv + summary.json) --------
    terminals_path = root_path / DEFAULT_TERMINALS_RELPATH
    rows, term_meta = _parse_terminals_csv(terminals_path)
    summary_path = root_path / DEFAULT_REPORT_SUMMARY_RELPATH
    report_summary, summary_meta = _load_json_file(summary_path)

    term_warnings: list[str] = []
    if rows is not None:
        term_values = _terminal_rows_summary(rows)
        audit = audit_terminal_records(source_path=terminals_path)
        term_values["terminal_audit"] = {
            "overall_status": audit.get("status"),
            "audit_verified_count": audit.get("audit_verified_count"),
            "solved_unverified_count": audit.get("counts", {}).get(STATUS_SOLVED_UNVERIFIED, 0),
            "ac_independent_power_closure": audit.get("ac_independent_power_closure"),
            "fine_duplicates": audit.get("fine_duplicates"),
            "verification_denominator": audit.get("verification_denominator"),
        }
        if term_values.get("ac_independent_power_closure") == "UNVERIFIED":
            term_warnings.append("36 AC rows retain terminal fields and pass external P/KCL consistency but V is Z*I_applied and loss is SolidLoss from the same solver chain: INDEPENDENT_POWER_CLOSURE_UNVERIFIED.")
        term_available = True
        term_status = str(term_values.get("status") or "PARTIAL")
    else:
        term_values = dict(_COMPACT_PM020_TERMINAL)
        term_available = False
        term_status = "MISSING"

    pm020_terminal = _cat(
        relpath=DEFAULT_TERMINALS_RELPATH,
        meta=term_meta,
        compact=_COMPACT_PM020_TERMINAL,
        values=term_values,
        units={
            "R_ohm": "ohm",
            "R_mohm_presented": "mOhm",
            "kcl_fraction": "1 (relative)",
            "kcl_max_percent": "%",
            "power_fraction": "1 (relative)",
            "power_deviation_max_percent": "%",
            "frequencies_hz": "Hz",
        },
        boundary=(
            "PM020 terminal coupon, simplified 2via double-layer copper (12x3x0.035 mm strips, 0.30 mm drill / 25 um plating / 1.6 mm barrel), "
            "bare and landed (pad+antipad) variants, axial/transverse layouts, 0/100/100k/400k Hz, coarse 0.20 mm + fine 0.15 mm mesh. "
            "NOT a transformer, NO core/dielectric/thermal/insulation qualification; L4 count = 0; hardware NOT_RELEASED."
        ),
        cat_warnings=term_warnings,
        available=term_available,
        status=term_status,
    )

    # --- PM020 SPPS (isolated two-port benchmark) ----------------------------
    spps_warnings: list[str] = []
    if isinstance(report_summary, Mapping) and _extract_spps(report_summary) is not None:
        spps_values = _extract_spps(report_summary) or {}
        spps_meta = summary_meta
        spps_available = True
        spps_status = str(spps_values.get("status") or "VERIFIED")
        spps_values["plecs_excluded_from_maxwell_count"] = True
        spps_values["plecs_windows"] = len(report_summary.get("windows") or []) if isinstance(report_summary.get("windows"), list) else None
    else:
        spps_values = dict(_COMPACT_PM020_SPPS)
        spps_meta = {"status": "MISSING" if report_summary is None else summary_meta.get("status"), "sha256": None, "size_bytes": None, "error": summary_meta.get("error") or "spps block missing"}
        spps_available = False
        spps_status = "MISSING"
        spps_values["plecs_excluded_from_maxwell_count"] = True
    spps_warnings.append("PLECS window(s) (circuit simulation) are explicitly excluded from Maxwell 3-D counts.")
    spps_warnings.append("SPPS uses an isolated low-current two-port with linear lossless core / dielectric assumptions (EE-SPPS-1); not a commercial core or product transformer.")
    pm020_spps = _cat(
        relpath=DEFAULT_REPORT_SUMMARY_RELPATH + "#spps",
        meta=dict(spps_meta, status="OK" if spps_available else spps_meta.get("status")),
        compact=_COMPACT_PM020_SPPS,
        values=spps_values,
        units={
            "frequency_hz": "Hz",
            "loss_w": "W",
            "lm_2m_h": "H",
            "lsc_h": "H",
            "lp_open_h": "H",
            "k": "1 (dimensionless)",
            "mesh_sensitivity_fractions": "1 (relative)",
        },
        boundary=(
            "PM020 SPPS isolated two-port (two series primary turns, two parallel secondary foils) at 100 kHz, coarse/fine mesh; "
            "linear mu_r=1300 lossless core and dielectric are modelling assumptions; not a product transformer; hardware NOT_RELEASED."
        ),
        cat_warnings=spps_warnings,
        available=spps_available,
        status=spps_status,
    )

    # --- V0.1.6 2via benchmark ------------------------------------------------
    v016_path = root_path / V016_RELPATH
    v016_data, v016_meta = _load_json_file(v016_path)
    v016_available = isinstance(v016_data, Mapping) and v016_meta.get("status") == "OK"
    if v016_available:
        v016_values = _extract_v016(v016_data)  # type: ignore[arg-type]
    else:
        v016_values = dict(_COMPACT_V016)
    v016 = _cat(
        relpath=V016_RELPATH,
        meta=v016_meta,
        compact=_COMPACT_V016,
        values=v016_values,
        units={
            "r_ac_*_mohm": "mOhm",
            "mesh_change_*_pct": "%",
            "frequency_change_*_pct": "%",
            "mesh_elements_*": "elements",
            "mesh_max_length_*_mm": "mm",
        },
        boundary=(
            "V0.1.6 2via double-layer copper coupon (same 12x3x0.035 mm strips + 2 plated via barrels, no pads/antipad/core/dielectric); "
            "100 kHz coarse/fine and 400 kHz coarse/fine, 3 real solved cases (optional 100k repro skipped). "
            "VERIFIED_LIVE_BENCHMARK applies to this simplified coupon benchmark only - NOT a transformer / manufacturing release."
        ),
        cat_warnings=[],
        available=v016_available,
        status=str(v016_values.get("status") or ("MISSING" if not v016_available else "")),
    )

    # --- V0.1.7 low-frequency quasi-DC ---------------------------------------
    v017_path = root_path / V017_RELPATH
    v017_data, v017_meta = _load_json_file(v017_path)
    v017_available = isinstance(v017_data, Mapping) and v017_meta.get("status") == "OK"
    v017_values = _extract_v017(v017_data) if v017_available else dict(_COMPACT_V017)  # type: ignore[arg-type]
    v017 = _cat(
        relpath=V017_RELPATH,
        meta=v017_meta,
        compact=_COMPACT_V017,
        values=v017_values,
        units={
            "r_ac_100hz_mohm": "mOhm",
            "r_ac_1khz_mohm": "mOhm",
            "raw_solid_loss_*_w": "W",
            "amplitude_a": "A (peak phasor numeric)",
        },
        boundary=(
            "V0.1.7 100 Hz / optional 1 kHz low-frequency EddyCurrent solve on the same 2via coupon, single coarse mesh. "
            "Peak-phasor convention R_ac = 2*P_solid/I_peak^2; quasi-DC anchor only, NOT a DC Conduction solve, NOT a certified R_dc, "
            "no terminal KCL/complex-power extraction; hardware NOT_RELEASED."
        ),
        cat_warnings=[
            "Peak-phasor amplitude convention (1 A peak, R_ac = 2*P/I_peak^2); not an RMS-terminal-power closure evidence record."
        ],
        available=v017_available,
        status=str(v017_values.get("status") or ("MISSING" if not v017_available else "")),
    )

    # --- V0.1.8 DC Conduction (BLOCKED) --------------------------------------
    v018_path = root_path / V018_RELPATH
    v018_data, v018_meta = _load_json_file(v018_path)
    v018_available = isinstance(v018_data, Mapping) and v018_meta.get("status") == "OK"
    v018_values = _extract_v018(v018_data) if v018_available else dict(_COMPACT_V018)  # type: ignore[arg-type]
    v018 = _cat(
        relpath=V018_RELPATH,
        meta=v018_meta,
        compact=_COMPACT_V018,
        values=v018_values,
        units={
            "r_dc_mohm": "mOhm",
            "raw_ohmic_loss_w": "W",
            "memory_available_gb": "GiB (as recorded by the V0.1.8 script)",
            "memory_gate_gb": "GiB",
            "temp_bytes_deleted": "bytes",
        },
        boundary=(
            "V0.1.8 single real DC Conduction 1 A attempt on the 2via coupon is BLOCKED at preflight (available physical memory below 5 GiB); "
            "no AEDT launch, no R_dc, 0 B temp files. DC anchor remains UNRESOLVED."
        ),
        cat_warnings=[
            "No certified R_dc exists for the V0.1.8 coupon; the recorded preflight memory gate was 5.0 GiB."
        ],
        available=v018_available,
        status=str(v018_values.get("status") or ("MISSING" if not v018_available else "")),
    )

    # --- Legacy 9 solved cases without terminal evidence ---------------------
    tb_path = root_path / TERMINAL_BALANCE_RELPATH
    tb_data, tb_meta = _load_json_file(tb_path)
    tb_available = isinstance(tb_data, Mapping) and tb_meta.get("status") == "OK"
    tb_values = _extract_old9(tb_data) if tb_available else dict(_COMPACT_OLD9)  # type: ignore[arg-type]
    old9 = _cat(
        relpath=TERMINAL_BALANCE_RELPATH,
        meta=tb_meta,
        compact=_COMPACT_OLD9,
        values=tb_values,
        units={"cases": "count", "n_solved": "count"},
        boundary=(
            "Read-only audit of V0.1.4-V0.1.7 legacy summaries: 9 solved 2via coupon cases retain only SolidLoss->R_ac arithmetic and excitation metadata; "
            "0/9 have per-terminal currents, terminal voltage/drop, complex power or phase; terminal KCL / power balance is INSUFFICIENT_TERMINAL_EVIDENCE (UNVERIFIED); no DC Conduction case exists in those sources."
        ),
        cat_warnings=[
            "Legacy 9 solved cases cannot support terminal power closure; they are kept read-only and must not be merged into newer statuses."
        ],
        available=tb_available,
        status=str(tb_values.get("status") or ("MISSING" if not tb_available else "")),
    )

    categories = {
        "pm020_terminal": pm020_terminal,
        "pm020_spps": pm020_spps,
        "pm020_plecs_excluded": {
            "category": "pm020_plecs_excluded",
            "path": DEFAULT_REPORT_SUMMARY_RELPATH + "#windows/plecs",
            "relpath": DEFAULT_REPORT_SUMMARY_RELPATH + "#windows/plecs",
            "available": bool(isinstance(report_summary, Mapping)),
            "status": "EXCLUDED_FROM_MAXWELL_COUNT",
            "values": {
                "excluded": True,
                "reason": "PLECS is a circuit/waveform simulation backend, not Maxwell 3-D; not counted in Maxwell evidence totals.",
                "plecs_windows": len(report_summary.get("windows") or []) if isinstance(report_summary, Mapping) and isinstance(report_summary.get("windows"), list) else None,
                "plecs_state": (report_summary.get("states") or {}).get("plecs") if isinstance(report_summary, Mapping) and isinstance(report_summary.get("states"), Mapping) else None,
            },
            "units": {},
            "boundary": "PLECS windows are excluded from the Maxwell 3-D catalog; see separate PLECS evidence modules.",
            "warnings": ["Not counted as Maxwell 3-D evidence."],
            "last_known_status": "EXCLUDED_FROM_MAXWELL_COUNT",
            "source_status": summary_meta.get("status"),
            "compact_summary": {"excluded": True, "reason": "PLECS circuit/waveform simulation is not Maxwell 3-D", "plecs_windows": 1},
            "from_compact_summary": not isinstance(report_summary, Mapping),
        },
        "v016_2via_benchmark": v016,
        "v017_lowfreq_quasi_dc": v017,
        "v018_dc_conduction_blocked": v018,
        "old_9_missing_terminal": old9,
    }

    all_values = {
        "pm020_terminal": pm020_terminal["values"],
        "pm020_spps": pm020_spps["values"],
        "v016_2via_benchmark": v016["values"],
        "v017_lowfreq_quasi_dc": v017["values"],
        "v018_dc_conduction_blocked": v018["values"],
        "old_9_missing_terminal": old9["values"],
    }
    global_warnings = [
        "All Maxwell evidence is on simplified 2via copper coupons or an isolated SPPS two-port; NOT a full transformer, insulation, thermal or manufacturing release; hardware NOT_RELEASED.",
        "PLECS windows are excluded from Maxwell counts.",
        "No certified DC Conduction R_dc exists for the V0.1.8 coupon (BLOCKED).",
        "Legacy V0.1.4-V0.1.7 solved cases lack per-terminal V/I/complex-power evidence (9/9 insufficient).",
    ]
    for category in categories.values():
        for w in category.get("warnings") or []:
            if w not in warnings:
                warnings.append(w)
    sources = []
    for sid, rel, meta in (
        ("pm020_terminals", DEFAULT_TERMINALS_RELPATH, term_meta),
        ("pm020_summary", DEFAULT_REPORT_SUMMARY_RELPATH, summary_meta),
        ("v016_complete", V016_RELPATH, v016_meta),
        ("v017_lowfreq", V017_RELPATH, v017_meta),
        ("v018_dc", V018_RELPATH, v018_meta),
        ("terminal_balance_v018", TERMINAL_BALANCE_RELPATH, tb_meta),
    ):
        sources.append(
            {
                "id": sid,
                "relpath": rel,
                "available": meta.get("status") == "OK",
                "source_status": meta.get("status"),
                "sha256": meta.get("sha256"),
                "size_bytes": meta.get("size_bytes"),
                "error": meta.get("error"),
            }
        )
    summary = {
        "categories_total": len(categories),
        "categories_available": sum(1 for c in categories.values() if c.get("available")),
        "missing_count": len(missing),
        "maxwell_terminal_rows": pm020_terminal["values"].get("records"),
        "maxwell_dc_rows": pm020_terminal["values"].get("dc_rows"),
        "maxwell_dc_coarse_rows": pm020_terminal["values"].get("dc_coarse_rows"),
        "maxwell_dc_fine_rows": pm020_terminal["values"].get("dc_fine_rows"),
        "pm020_spps_runs": pm020_spps["values"].get("runs"),
        "plecs_counted_as_maxwell": False,
        "v016_status": v016["values"].get("status"),
        "v017_status": v017["values"].get("status"),
        "v018_dc_status": v018["values"].get("status"),
        "old9_solved_cases_missing_terminal": old9["values"].get("cases_solved"),
    }
    return _json_safe(
        {
            "schema_version": "studio_maxwell_catalog_v1",
            "kind": "maxwell_evidence_catalog",
            "generated_at_utc": _utc_now(),
            "read_only": True,
            "hardware": HARDWARE_STATUS,
            "status": "OK" if not missing else "PARTIAL_MISSING_SOURCES",
            "summary": summary,
            "categories": categories,
            "values": all_values,
            "sources": sources,
            "missing": sorted(set(missing)),
            "warnings": warnings,
            "boundaries": global_warnings,
            "rules": [
                "read-only catalog; no AEDT/Maxwell solver or RPC/network is invoked",
                "missing/unreadable files are marked MISSING and fall back to the embedded compact baseline summary (main@7ae4939), never fabricated",
            ],
        }
    )


# ---------------------------------------------------------------------------
# Independent terminal record audit
# ---------------------------------------------------------------------------
_DERIVED_VOLTAGE_TOKENS = (
    "z*",
    "z *",
    "z_matrix",
    "z matrix",
    "z·",
    "impedance",
    "p/i",
    "p / i",
    "loss/i",
    "from_power",
    "derived",
    "self",
    "same_source",
    "same source",
)


def _source_is_derived(value: Any) -> bool:
    text = str(value or "").strip().lower()
    if not text:
        return False
    return any(token in text for token in _DERIVED_VOLTAGE_TOKENS)


def _pick_first(record: Mapping[str, Any], aliases: Sequence[str]) -> tuple[Any, str | None]:
    for key in aliases:
        if key in record and record[key] is not None and record[key] != "":
            return record[key], key
    return None, None


def _complex_from_keys(
    record: Mapping[str, Any],
    re_keys: Sequence[str],
    im_keys: Sequence[str],
    scalar_keys: Sequence[str],
) -> tuple[complex | None, bool, str, list[str]]:
    """Return (complex or None, present, state, nonfinite_fields)."""
    nonfinite: list[str] = []
    re_value, re_key = _pick_first(record, re_keys)
    im_value, im_key = _pick_first(record, im_keys)
    if re_key is not None or im_key is not None:
        re_num, re_state = _as_number_with_state(re_value if re_key is not None else 0.0)
        im_num, im_state = _as_number_with_state(im_value if im_key is not None else 0.0)
        if re_key is not None and re_state == "nonfinite":
            nonfinite.append(re_key)
        if im_key is not None and im_state == "nonfinite":
            nonfinite.append(im_key)
        if re_key is not None and re_state == "invalid" or im_key is not None and im_state == "invalid":
            return None, True, "invalid", nonfinite
        if nonfinite:
            return None, True, "nonfinite", nonfinite
        return complex(re_num or 0.0, im_num or 0.0), True, "ok", []
    scalar, scalar_key = _pick_first(record, scalar_keys)
    if scalar_key is None:
        return None, False, "missing", []
    if isinstance(scalar, complex):
        if not (math.isfinite(scalar.real) and math.isfinite(scalar.imag)):
            return None, True, "nonfinite", [scalar_key]
        return complex(scalar.real, scalar.imag), True, "ok", []
    if isinstance(scalar, (list, tuple)) and len(scalar) == 2:
        re_num, re_state = _as_number_with_state(scalar[0])
        im_num, im_state = _as_number_with_state(scalar[1])
        if re_state == "nonfinite" or im_state == "nonfinite":
            return None, True, "nonfinite", [scalar_key]
        if re_state != "ok" or im_state != "ok":
            return None, True, "invalid", []
        return complex(re_num or 0.0, im_num or 0.0), True, "ok", []
    num, state = _as_number_with_state(scalar)
    if state == "nonfinite":
        return None, True, "nonfinite", [scalar_key]
    if state != "ok":
        return None, True, "invalid", []
    return complex(num or 0.0, 0.0), True, "ok", []


def _convention_tag(record: Mapping[str, Any]) -> tuple[str, str]:
    raw, key = _pick_first(record, ("convention", "phasor_convention", "phasor", "current_convention", "amplitude_convention"))
    text = str(raw or "").strip().lower()
    if not text:
        return "unspecified", ""
    has_rms = "rms" in text
    has_peak = "peak" in text
    if has_rms and has_peak:
        return "mixed", f"{key}={raw!r}"
    if has_rms:
        return "rms", f"{key}={raw!r}"
    if has_peak:
        return "peak", f"{key}={raw!r}"
    if re.search(r"\bdc\b", text):
        return "dc", f"{key}={raw!r}"
    return "other", f"{key}={raw!r}"


def _audit_one_record(record: Mapping[str, Any], index: int, *, resistance_tol: float, power_tol: float, kcl_tol: float) -> dict[str, Any]:
    reasons: list[str] = []
    nonfinite_fields: list[str] = []

    # ---- mode -------------------------------------------------------------
    mode_raw, _ = _pick_first(record, ("mode", "current_type", "solution_type", "analysis_type", "analysis", "type"))
    mode_text = str(mode_raw or "").strip().lower()
    hz_value, hz_nonfinite, hz_key = None, False, None
    for key in ("hz", "frequency_hz", "freq_hz"):
        if key in record and record[key] not in (None, ""):
            hz_key = key
            raw_num, state = _as_number_with_state(record[key])
            if state == "nonfinite":
                hz_nonfinite = True
                nonfinite_fields.append(key)
            elif state == "ok":
                hz_value = raw_num
            break
    if "dc" in mode_text:
        mode = "dc"
    elif any(tok in mode_text for tok in ("eddy", "ac magnetic", "ac_magnetic")) or mode_text == "ac":
        mode = "ac"
    elif hz_nonfinite:
        mode = "ac"
    elif hz_value is not None:
        mode = "dc" if abs(hz_value) < 1e-12 else "ac"
    else:
        convention_probe, _ = _convention_tag(record)
        mode = "dc" if convention_probe == "dc" else "ac"

    convention, convention_text = _convention_tag(record)
    is_csv_schema = all(key in record for key in ("loop_voltage_v_re", "i_top_a_re", "loss_w")) and ("phasor" in record or "Z_ohm_re" in record)

    # ---- V / I / P ---------------------------------------------------------
    v, v_present, v_state, v_nonfinite = _complex_from_keys(
        record,
        (
            "loop_voltage_v_re", "voltage_v_re", "voltage_re", "v_re", "terminal_voltage_v_re",
            "voltage_v_real", "voltage_real", "loop_voltage_v_imag", "voltage_v_im", "voltage_imag", "v_im",
        ),
        (
            "loop_voltage_v_im", "voltage_v_im", "voltage_im", "v_im", "terminal_voltage_v_im",
            "voltage_v_imag", "voltage_imag", "V_im",
        ),
        ("loop_voltage_v", "voltage_v", "terminal_voltage_v", "v_terminal_v", "v_dc_v", "v_ac_v", "voltage", "v", "V"),
    )
    nonfinite_fields.extend(v_nonfinite)
    i, i_present, i_state, i_nonfinite = _complex_from_keys(
        record,
        (
            "i_top_a_re", "i_in_a_re", "current_a_re", "i_re", "terminal_current_a_re", "current_re",
            "i_in_a_real", "current_real",
        ),
        (
            "i_top_a_im", "i_in_a_im", "current_a_im", "i_im", "terminal_current_a_im", "current_im",
            "i_in_a_imag", "current_imag", "I_im",
        ),
        (
            "current_a", "terminal_current_a", "i_terminal_a", "i_top_a", "i_in_a", "current_in_a",
            "i_a", "current_rms_a", "current", "i", "I",
        ),
    )
    nonfinite_fields.extend(i_nonfinite)
    i_out, i_out_present, i_out_state, i_out_nonfinite = _complex_from_keys(
        record,
        ("i_bottom_a_re", "i_out_a_re", "current_out_a_re", "i_bottom_re", "i_out_real"),
        ("i_bottom_a_im", "i_out_a_im", "current_out_a_im", "i_bottom_im", "i_out_imag"),
        ("i_bottom_a", "i_out_a", "current_out_a", "current_out", "i_out", "i_bottom_a_complex"),
    )
    nonfinite_fields.extend(i_out_nonfinite)
    p_loss_val, p_key = _pick_first(record, ("loss_w", "power_w", "p_w", "ohmic_loss_w", "solid_loss_w", "raw_solid_loss_w", "power", "p", "P", "p_loss"))
    p_loss, p_state = _as_number_with_state(p_loss_val)
    if p_state == "nonfinite":
        nonfinite_fields.append(p_key or "loss_w")
    s_complex, s_present, s_state, s_nonfinite = _complex_from_keys(
        record,
        ("complex_power_va_re", "s_re", "power_va_re"),
        ("complex_power_va_im", "s_im", "power_va_im"),
        ("complex_power_va", "power_va", "s_complex"),
    )
    nonfinite_fields.extend(s_nonfinite)
    drive_rms, _ = _pick_first(record, ("drive_rms_a", "applied_rms_a", "excitation_rms_a"))
    drive_rms_num, drive_rms_state = _as_number_with_state(drive_rms)
    drive_peak, _ = _pick_first(record, ("drive_peak_a", "applied_peak_a", "excitation_peak_a"))
    drive_peak_num, drive_peak_state = _as_number_with_state(drive_peak)
    current_peak, _ = _pick_first(record, ("current_peak_a", "terminal_current_peak_a"))
    current_peak_num, current_peak_state = _as_number_with_state(current_peak)
    current_rms_field, _ = _pick_first(record, ("current_rms_a",))
    current_rms_field_num, current_rms_field_state = _as_number_with_state(current_rms_field)
    for name, state in (
        ("drive_rms_a", drive_rms_state),
        ("drive_peak_a", drive_peak_state),
        ("current_peak_a", current_peak_state),
        ("current_rms_a", current_rms_field_state),
    ):
        if state == "nonfinite":
            nonfinite_fields.append(name)
    z_complex, z_present, z_state, z_nonfinite = _complex_from_keys(
        record,
        ("Z_ohm_re", "z_ohm_re", "impedance_re", "z_re"),
        ("Z_ohm_im", "z_ohm_im", "impedance_im", "z_im"),
        ("Z_ohm", "z_ohm", "impedance_ohm"),
    )
    nonfinite_fields.extend(z_nonfinite)

    # ---- sources / provenance ----------------------------------------------
    v_source_raw, _ = _pick_first(record, ("voltage_source", "v_source", "terminal_voltage_source"))
    i_source_raw, _ = _pick_first(record, ("current_source", "i_source", "terminal_current_source"))
    p_source_raw, _ = _pick_first(record, ("loss_source", "power_source", "p_source"))
    provenance_assumed = False
    z_derived_detected = False
    if is_csv_schema:
        if mode == "dc":
            v_source = "csv:loop_voltage_vin_minus_vout_field_integral"
            i_source = "csv:i_top_terminal_cut_J_area_quadrature"
            p_source = "csv:ohmic_loss_volume_integral"
            z_derived_detected = False
        else:
            v_source = "csv:z_matrix_times_applied_current"
            i_source = "csv:i_top_terminal_cut_H_circulation"
            p_source = "csv:solid_loss_report"
            z_derived_detected = True
            provenance_assumed = True
    else:
        v_source = str(v_source_raw) if v_source_raw not in (None, "") else None
        i_source = str(i_source_raw) if i_source_raw not in (None, "") else None
        p_source = str(p_source_raw) if p_source_raw not in (None, "") else None
        if mode == "dc":
            if v_source is None:
                v_source = "provided_terminal_voltage"
                provenance_assumed = True
            if i_source is None:
                i_source = "provided_terminal_current"
                provenance_assumed = True
            if p_source is None:
                p_source = "provided_loss_power"
                provenance_assumed = True
        else:
            if v_source is not None and _source_is_derived(v_source):
                z_derived_detected = True
            if v_source is not None and p_source is not None and v_source.strip().lower() == p_source.strip().lower():
                z_derived_detected = True
            if v_source is None and z_present and z_complex is not None and v is not None:
                refs = [x for x in (drive_rms_num, current_peak_num) if x is not None]
                if i is not None:
                    refs.append(abs(i))
                for ref in refs:
                    if ref and ref > 0 and abs(v - z_complex * ref) <= 1e-6 * max(abs(v), 1e-30):
                        z_derived_detected = True
                        break
            if v_source is None and z_derived_detected:
                v_source = "derived_z_matrix_times_current"
            if v_source is None and not z_derived_detected:
                v_source = "provided_terminal_voltage"
                provenance_assumed = True
            if i_source is None:
                i_source = "provided_terminal_current"
                provenance_assumed = True
            if p_source is None:
                p_source = "provided_loss_power"
                provenance_assumed = True

    # ---- base result scaffolding -------------------------------------------
    result: dict[str, Any] = {
        "index": index,
        "case_id": record.get("case_id") or record.get("id") or record.get("attempt"),
        "attempt": record.get("attempt"),
        "mesh": record.get("mesh"),
        "layout": record.get("layout"),
        "landed": record.get("landed"),
        "hz": hz_value if hz_value is not None else record.get("hz"),
        "mode": mode,
        "solver_reported_state": record.get("state") or record.get("status") or record.get("case_status"),
        "audit_status": STATUS_FAILED,
        "status": STATUS_FAILED,
        "reasons": reasons,
        "independent_power_closure": "UNVERIFIED",
        "checks": {},
    }

    if hz_nonfinite:
        reasons.append("NONFINITE_VALUE: hz/frequency is non-finite")
        result["reasons"] = reasons
        result["audit_status"] = STATUS_FAILED
        return result

    # ---- missing / nonfinite required fields --------------------------------
    missing: list[str] = []
    if not v_present:
        missing.append("terminal_voltage_v")
    if not i_present:
        missing.append("terminal_current_a")
    if p_key is None:
        missing.append("loss_power_w")
    if nonfinite_fields:
        reasons.append("NONFINITE_VALUE: " + ", ".join(sorted(set(nonfinite_fields))))
        result["audit_status"] = STATUS_FAILED
        result["reasons"] = reasons
        result["checks"]["missing_fields"] = missing
        return result
    invalid_fields = []
    if v_present and v_state == "invalid":
        invalid_fields.append("terminal_voltage_v")
    if i_present and i_state == "invalid":
        invalid_fields.append("terminal_current_a")
    if p_key is not None and p_state in ("invalid",):
        invalid_fields.append("loss_power_w")
    if i_out_present and i_out_state == "invalid":
        invalid_fields.append("terminal_current_out_a")
    if invalid_fields:
        reasons.append("INVALID_VALUE: " + ", ".join(invalid_fields))
        result["audit_status"] = STATUS_FAILED
        result["reasons"] = reasons
        return result
    if missing:
        reasons.append("MISSING_TERMINAL_EVIDENCE: " + ", ".join(missing))
        result["audit_status"] = STATUS_INSUFFICIENT
        result["reasons"] = reasons
        result["checks"]["missing_fields"] = missing
        return result
    assert v is not None and i is not None and p_loss is not None

    checks: dict[str, Any] = {
        "finite": True,
        "voltage_v_re": v.real,
        "voltage_v_im": v.imag,
        "current_a_re": i.real,
        "current_a_im": i.imag,
        "loss_w": p_loss,
        "voltage_source": v_source,
        "current_source": i_source,
        "loss_source": p_source,
        "provenance_assumed": provenance_assumed,
        "convention": convention,
        "convention_raw": convention_text,
        "peak_rms_mixed": False,
        "kcl_fraction": None,
        "kcl_passed": None,
        "resistance_rel_diff": None,
        "power_rel_diff": None,
        "resistance_closure_passed": None,
        "power_closure_passed": None,
        "resistance_vs_loss_r_v_ohm": None,
        "resistance_vs_loss_r_p_ohm": None,
        "complex_power_from_vi_re_w": None,
        "complex_power_provided_re_w": None,
        "z_voltage_derivation_detected": bool(z_derived_detected),
    }

    # ---- peak/RMS convention checks -----------------------------------------
    if convention == "mixed":
        reasons.append(f"PEAK_RMS_CONVENTION_MIXED: {convention_text}")
        checks["peak_rms_mixed"] = True
    if mode == "dc" and convention in ("rms", "peak"):
        reasons.append(f"PEAK_RMS_CONVENTION_MIXED: DC record carries {convention} convention ({convention_text})")
        checks["peak_rms_mixed"] = True
    if mode == "ac" and convention == "dc":
        reasons.append(f"CONVENTION_MISMATCH: AC record carries DC convention ({convention_text})")
    if mode == "ac" and convention == "peak":
        reasons.append(f"PEAK_RMS_CONVENTION_MIXED: AC record uses peak convention without RMS normalisation ({convention_text})")
        checks["peak_rms_mixed"] = True
    if current_peak_num is not None and current_rms_field_num is not None:
        if current_peak_num > 0 and current_rms_field_num > 0:
            if not math.isclose(current_peak_num, math.sqrt(2.0) * current_rms_field_num, rel_tol=0.02):
                reasons.append("PEAK_RMS_CONVENTION_MIXED: current_peak_a != sqrt(2)*current_rms_a")
                checks["peak_rms_mixed"] = True
    if drive_peak_num is not None and drive_rms_num is not None:
        if drive_peak_num > 0 and drive_rms_num > 0:
            if not math.isclose(drive_peak_num, math.sqrt(2.0) * drive_rms_num, rel_tol=0.02):
                reasons.append("PEAK_RMS_CONVENTION_MIXED: drive_peak_a != sqrt(2)*drive_rms_a")
                checks["peak_rms_mixed"] = True
    if mode == "ac":
        i_abs = abs(i)
        if drive_rms_num is not None and drive_rms_num > 0 and i_abs > 0:
            ratio = i_abs / drive_rms_num
            if abs(ratio - 1.0) > 0.05 and (
                math.isclose(ratio, math.sqrt(2.0), rel_tol=0.05) or math.isclose(ratio, 1.0 / math.sqrt(2.0), rel_tol=0.05)
            ):
                reasons.append(
                    f"PEAK_RMS_CONVENTION_MIXED: |I|/drive_rms_a={ratio:.6g} differs by a sqrt(2) factor"
                )
                checks["peak_rms_mixed"] = True
        if drive_peak_num is not None and drive_rms_num is None and drive_peak_num > 0 and i_abs > 0:
            if math.isclose(i_abs, drive_peak_num, rel_tol=0.02) and convention == "rms":
                reasons.append("PEAK_RMS_CONVENTION_MIXED: RMS phasor current equals drive_peak_a")

    # ---- zero denominators / zero power -------------------------------------
    i_abs = abs(i)
    if i_abs <= 1e-15:
        reasons.append("ZERO_DENOMINATOR: terminal current magnitude is zero")
    if p_loss <= 0.0:
        reasons.append("ZERO_OR_NONPOSITIVE_POWER: loss power must be finite and > 0")
    if mode == "dc":
        v_scale = max(1.0, abs(v.real))
        if abs(v.imag) > 1e-9 * v_scale or abs(i.imag) > 1e-9 * max(1.0, abs(i.real)):
            reasons.append("DC_NONZERO_IMAGINARY: DC record has non-zero imaginary V/I component")
    if reasons:
        result["audit_status"] = STATUS_FAILED
        result["reasons"] = reasons
        result["checks"] = checks
        return result

    # ---- KCL check ----------------------------------------------------------
    if i_out_present and i_out is not None:
        ref = drive_rms_num if (drive_rms_num is not None and drive_rms_num > 0) else i_abs
        kcl = abs(i + i_out) / ref if ref > 0 else float("inf")
        checks["kcl_fraction"] = kcl
        checks["kcl_passed"] = bool(math.isfinite(kcl) and kcl <= kcl_tol + 1e-15)
        checks["current_out_a_re"] = i_out.real
        checks["current_out_a_im"] = i_out.imag
        if not checks["kcl_passed"]:
            reasons.append(f"KCL_IMBALANCE: |I_in + I_out|/I_ref = {kcl:.6g} > {kcl_tol:g}")

    # ---- power / resistance closure ----------------------------------------
    if mode == "dc":
        r_v = v.real / i.real if i.real != 0 else None
        r_p = p_loss / (i_abs ** 2)
        checks["resistance_vs_loss_r_v_ohm"] = r_v
        checks["resistance_vs_loss_r_p_ohm"] = r_p
        p_vi = (v * i.conjugate()).real
        checks["complex_power_from_vi_re_w"] = p_vi
        if r_v is None or r_v <= 0 or r_p <= 0 or not math.isfinite(r_v) or not math.isfinite(r_p):
            reasons.append("NONPOSITIVE_OR_NONFINITE_RESISTANCE")
        else:
            r_diff = abs(r_v - r_p) / abs(r_p)
            p_diff = abs(p_vi - p_loss) / abs(p_loss)
            checks["resistance_rel_diff"] = r_diff
            checks["power_rel_diff"] = p_diff
            checks["resistance_closure_passed"] = bool(r_diff <= resistance_tol + 1e-15)
            checks["power_closure_passed"] = bool(p_diff <= power_tol + 1e-15)
            if not checks["power_closure_passed"]:
                reasons.append(f"POWER_CLOSURE_MISMATCH: |V*I - P|/P = {p_diff:.6g} > {power_tol:g}")
            if not checks["resistance_closure_passed"]:
                reasons.append(f"RESISTANCE_CLOSURE_MISMATCH: |R_V - R_P|/R_P = {r_diff:.6g} > {resistance_tol:g}")
    else:
        if convention == "unspecified":
            checks["convention_default"] = "rms"
        s_vi = v * i.conjugate()
        p_vi = s_vi.real
        r_v = p_vi / (i_abs ** 2)
        r_p = p_loss / (i_abs ** 2)
        p_diff = abs(p_vi - p_loss) / abs(p_loss)
        r_diff = abs(r_v - r_p) / abs(r_p) if r_p > 0 else float("inf")
        checks["complex_power_from_vi_re_w"] = p_vi
        checks["complex_power_from_vi_im_va"] = s_vi.imag
        checks["resistance_vs_loss_r_v_ohm"] = r_v
        checks["resistance_vs_loss_r_p_ohm"] = r_p
        checks["power_rel_diff"] = p_diff
        checks["resistance_rel_diff"] = r_diff
        checks["power_closure_passed"] = bool(p_diff <= power_tol + 1e-15)
        checks["resistance_closure_passed"] = bool(r_diff <= resistance_tol + 1e-15)
        if not checks["power_closure_passed"]:
            reasons.append(f"POWER_CLOSURE_MISMATCH: |Re(V*conj(I)) - P|/P = {p_diff:.6g} > {power_tol:g}")
        if not checks["resistance_closure_passed"]:
            reasons.append(f"RESISTANCE_CLOSURE_MISMATCH: |R_V - R_P|/R_P = {r_diff:.6g} > {resistance_tol:g}")
        if s_present and s_complex is not None:
            checks["complex_power_provided_re_w"] = s_complex.real
            checks["complex_power_provided_im_va"] = s_complex.imag
            p_s_diff = abs(s_complex.real - p_loss) / abs(p_loss)
            s_diff = abs(s_complex - s_vi) / max(abs(s_complex), 1e-30)
            checks["provided_complex_power_vs_loss_rel_diff"] = p_s_diff
            checks["provided_power_va_vs_vi_rel_diff"] = s_diff
            if p_s_diff > power_tol + 1e-15:
                reasons.append(f"POWER_CLOSURE_MISMATCH: |Re(S_provided) - P|/P = {p_s_diff:.6g} > {power_tol:g}")
            if s_diff > power_tol + 1e-15:
                reasons.append(f"POWER_CLOSURE_MISMATCH: |S_provided - V*conj(I)|/|S| = {s_diff:.6g} > {power_tol:g}")

    # ---- independence judgement ---------------------------------------------
    independent = not z_derived_detected
    if independent and mode == "dc":
        if _source_is_derived(v_source) or (p_source and v_source and str(p_source).strip().lower() == str(v_source).strip().lower()):
            independent = False
    if independent and mode == "ac":
        if _source_is_derived(v_source) or (p_source and v_source and str(p_source).strip().lower() == str(v_source).strip().lower()):
            independent = False
        if p_source and _source_is_derived(p_source):
            independent = False

    if reasons:
        # Failed closure/KCL/convention checks dominate independence.
        result["audit_status"] = STATUS_FAILED
        result["checks"] = checks
        result["reasons"] = reasons
        result["independent_power_closure"] = "VERIFIED" if independent else "UNVERIFIED"
        return result
    if not independent:
        reasons.append("INDEPENDENT_POWER_CLOSURE_UNVERIFIED")
        result["audit_status"] = STATUS_SOLVED_UNVERIFIED
        result["checks"] = checks
        result["reasons"] = reasons
        result["independent_power_closure"] = "UNVERIFIED"
        return result
    result["audit_status"] = STATUS_VERIFIED
    result["independent_power_closure"] = "VERIFIED"
    result["checks"] = checks
    result["reasons"] = []
    return result


def _summarize_audit(
    results: Sequence[Mapping[str, Any]],
    *,
    available: bool,
    source_path: str | None,
    source_sha256: str | None,
    warnings: Sequence[str],
    thresholds: Mapping[str, float],
    status_label: str | None = None,
) -> dict[str, Any]:
    counts = {
        STATUS_VERIFIED: 0,
        STATUS_SOLVED_UNVERIFIED: 0,
        STATUS_INSUFFICIENT: 0,
        STATUS_FAILED: 0,
    }
    dc_rows = dc_coarse = dc_fine = ac_rows = 0
    solver_verified = 0
    kcl_values: list[float] = []
    pdev_values: list[float] = []
    rdev_values: list[float] = []
    ac_verified = 0
    ac_unverified = 0
    fine_ids: list[str] = []
    fine_physical: list[tuple[Any, ...]] = []
    for res in results:
        status = str(res.get("audit_status") or STATUS_FAILED)
        counts[status] = counts.get(status, 0) + 1
        if str(res.get("solver_reported_state") or "").upper() == "VERIFIED":
            solver_verified += 1
        if res.get("mode") == "dc":
            dc_rows += 1
            if res.get("mesh") == "coarse":
                dc_coarse += 1
            elif res.get("mesh") == "fine":
                dc_fine += 1
        else:
            ac_rows += 1
            if res.get("independent_power_closure") == "VERIFIED":
                ac_verified += 1
            else:
                ac_unverified += 1
        checks = res.get("checks") if isinstance(res.get("checks"), Mapping) else {}
        kcl = _safe_float(checks.get("kcl_fraction"))
        if kcl is not None:
            kcl_values.append(kcl)
        pdev = _safe_float(checks.get("power_rel_diff"))
        if pdev is not None:
            pdev_values.append(pdev)
        rdev = _safe_float(checks.get("resistance_rel_diff"))
        if rdev is not None:
            rdev_values.append(rdev)
        if res.get("mesh") == "fine":
            if res.get("case_id"):
                fine_ids.append(str(res.get("case_id")))
            fine_physical.append((res.get("landed"), res.get("layout"), res.get("hz"), res.get("mesh")))
    fine_duplicate_ids = len(fine_ids) - len(set(fine_ids))
    fine_duplicate_physical = len(fine_physical) - len(set(fine_physical))
    fine_duplicates = max(fine_duplicate_ids, fine_duplicate_physical) if fine_ids else 0
    if fine_ids or fine_physical:
        fine_check = "PASS_NO_DUPLICATES" if fine_duplicates == 0 else "DUPLICATES_FOUND"
    else:
        fine_check = "NOT_APPLICABLE"
    if not available:
        ac_closure = "UNVERIFIED"
    elif ac_rows == 0:
        ac_closure = "NOT_APPLICABLE"
    elif ac_unverified == 0 and ac_verified > 0:
        ac_closure = "VERIFIED"
    else:
        ac_closure = "UNVERIFIED"
    if not available:
        overall = status_label or "SOURCE_UNAVAILABLE"
    elif not results:
        overall = "NO_RECORDS"
    elif counts[STATUS_FAILED] > 0:
        overall = "FAILED"
    elif counts[STATUS_SOLVED_UNVERIFIED] > 0 and counts[STATUS_VERIFIED] > 0:
        overall = "PARTIAL_VERIFIED_INDEPENDENT_CLOSURE_UNVERIFIED"
    elif counts[STATUS_SOLVED_UNVERIFIED] > 0:
        overall = "SOLVED_UNVERIFIED"
    elif counts[STATUS_INSUFFICIENT] > 0 and counts[STATUS_VERIFIED] > 0:
        overall = "PARTIAL_INSUFFICIENT_TERMINAL_EVIDENCE"
    elif counts[STATUS_INSUFFICIENT] > 0:
        overall = STATUS_INSUFFICIENT
    else:
        overall = STATUS_VERIFIED
    kcl_max = max(kcl_values) if kcl_values else None
    pdev_max = max(pdev_values) if pdev_values else None
    rdev_max = max(rdev_values) if rdev_values else None
    summary = {
        "available": bool(available),
        "status": overall,
        "records": len(results),
        "solver_reported_verified": solver_verified,
        "audit_verified_count": counts[STATUS_VERIFIED],
        "solved_unverified_count": counts[STATUS_SOLVED_UNVERIFIED],
        "insufficient_count": counts[STATUS_INSUFFICIENT],
        "failed_count": counts[STATUS_FAILED],
        "counts": dict(counts),
        "dc_rows": dc_rows,
        "dc_coarse_rows": dc_coarse,
        "dc_fine_rows": dc_fine,
        "ac_rows": ac_rows,
        "kcl_max_fraction": kcl_max,
        "kcl_max_percent": round(kcl_max * 100.0, 12) if kcl_max is not None else None,
        "power_deviation_max_fraction": pdev_max,
        "power_deviation_max_percent": round(pdev_max * 100.0, 12) if pdev_max is not None else None,
        "resistance_vs_loss_max_fraction": rdev_max,
        "ac_independent_power_closure": ac_closure,
        "fine_duplicates": fine_duplicates,
        "fine_unique_case_ids": len(set(fine_ids)),
        "fine_check": fine_check,
        "verification_denominator": "RMS",
        "complete_verified": bool(available and results and counts[STATUS_VERIFIED] == len(results)),
    }
    denominators = {
        "verification_denominator": "RMS",
        "ac": "phasor currents/voltages normalised to RMS; S = V_rms * conj(I_rms); P = Re(S); R = P/|I_rms|^2. Peak-phasor records (e.g. R=2P/I_peak^2) must be converted or are rejected as PEAK_RMS_CONVENTION_MIXED.",
        "dc": "steady DC, no peak/RMS factor; R_V = V/I, R_P = P/I^2 with independent terminal voltage, terminal current and OhmicLoss power.",
        "real_csv_ac_note": "PM020 AC rows use drive_rms_a = 1/sqrt(2) A (1 A peak), loop_voltage = Z * drive_rms_a (derived from the impedance matrix) and SolidLoss from the same solver chain; independent closure is therefore UNVERIFIED even though external P/KCL consistency passes.",
    }
    thresholds_out = dict(thresholds)
    out = {
        "schema_version": "studio_maxwell_terminal_audit_v1",
        "kind": "terminal_record_audit",
        "generated_at_utc": _utc_now(),
        "hardware": HARDWARE_STATUS,
        "read_only": True,
        "available": bool(available),
        "status": overall,
        "overall_status": overall,
        "source_path": source_path,
        "source_sha256": source_sha256,
        "records_total": len(results),
        "solver_reported_verified": solver_verified,
        "audit_verified_count": counts[STATUS_VERIFIED],
        "solved_unverified_count": counts[STATUS_SOLVED_UNVERIFIED],
        "dc_rows": dc_rows,
        "dc_coarse_rows": dc_coarse,
        "dc_fine_rows": dc_fine,
        "ac_rows": ac_rows,
        "kcl_max_fraction": kcl_max,
        "kcl_max_percent": summary["kcl_max_percent"],
        "power_deviation_max_fraction": pdev_max,
        "power_deviation_max_percent": summary["power_deviation_max_percent"],
        "resistance_vs_loss_max_fraction": rdev_max,
        "ac_independent_power_closure": ac_closure,
        "fine_duplicates": fine_duplicates,
        "fine_unique_case_ids": len(set(fine_ids)),
        "fine_check": fine_check,
        "verification_denominator": "RMS",
        "denominators": denominators,
        "thresholds": thresholds_out,
        "counts": dict(counts),
        "summary": summary,
        "results": _json_safe(list(results)),
        "warnings": list(warnings),
        "boundaries": [
            "Independent audit only: terminal voltage is never derived from P/I; missing V/I/P is INSUFFICIENT_TERMINAL_EVIDENCE.",
            "AC records whose V is only Z*I and whose loss is from the same solver chain are SOLVED_UNVERIFIED (INDEPENDENT_POWER_CLOSURE_UNVERIFIED), not VERIFIED.",
            "Simplified 2via copper coupon records only; NOT a transformer, thermal, insulation or manufacturing release; hardware NOT_RELEASED.",
        ],
    }
    return _json_safe(out)


def audit_terminal_records(
    records_or_csv: Any = None,
    source_path: str | Path | None = None,
    *,
    resistance_tol: float = 0.01,
    power_tol: float = 0.02,
    kcl_tol: float = 0.02,
) -> dict[str, Any]:
    """Audit terminal V/I/P closure independently for CSV rows or synthetic records."""
    thresholds = {
        "resistance_vs_loss_rel_tol": float(resistance_tol),
        "power_closure_rel_tol": float(power_tol),
        "kcl_rel_tol": float(kcl_tol),
    }
    rows: list[dict[str, Any]] | None = None
    source_label: str | None = None
    source_sha: str | None = None
    available = False
    warnings: list[str] = []
    status_label: str | None = None

    if records_or_csv is None:
        path = Path(source_path) if source_path is not None else ROOT / DEFAULT_TERMINALS_RELPATH
        if path.is_file():
            parsed, meta = _parse_terminals_csv(path)
            if parsed is not None:
                rows = parsed
                available = True
                source_label = _relpath(path, ROOT) if str(path.resolve()).startswith(str(ROOT.resolve())) else str(path)
                source_sha = meta.get("sha256")
            else:
                warnings.append(f"source unreadable: {path.name}: {meta.get('error')}")
                source_label = str(path)
                status_label = "SOURCE_UNAVAILABLE"
        else:
            warnings.append(f"source unavailable: {path}")
            source_label = _relpath(path, ROOT) if str(path.resolve()).startswith(str(ROOT.resolve())) else str(path)
            status_label = "SOURCE_UNAVAILABLE"
    elif isinstance(records_or_csv, (str, Path)):
        text_or_path = str(records_or_csv)
        if isinstance(records_or_csv, Path) or ("\n" not in text_or_path and not text_or_path.lstrip().startswith(("state,", "case_id,", "hz,")) and Path(text_or_path).is_file()):
            path = Path(text_or_path)
            if path.is_file():
                parsed, meta = _parse_terminals_csv(path)
                if parsed is not None:
                    rows = parsed
                    available = True
                    source_label = str(path)
                    source_sha = meta.get("sha256")
                else:
                    warnings.append(f"source unreadable: {path.name}: {meta.get('error')}")
                    status_label = "SOURCE_UNAVAILABLE"
            else:
                warnings.append(f"source unavailable: {path}")
                source_label = str(path)
                status_label = "SOURCE_UNAVAILABLE"
        else:
            try:
                parsed_rows = [dict(row) for row in csv.DictReader(io.StringIO(text_or_path))]
                rows = parsed_rows
                available = True
                source_label = source_path if isinstance(source_path, str) else "<csv_text>"
                source_sha = _sha256_bytes(text_or_path.encode("utf-8"))
            except Exception as exc:
                warnings.append(f"CSV text parse error: {_short_error(exc)}")
                status_label = "SOURCE_UNAVAILABLE"
    elif isinstance(records_or_csv, Mapping):
        maybe_records = records_or_csv.get("records") if isinstance(records_or_csv.get("records"), list) else None
        if maybe_records is not None:
            rows = [dict(r) for r in maybe_records if isinstance(r, Mapping)]
            available = True
            source_label = "inline_records"
        else:
            rows = [dict(records_or_csv)]
            available = True
            source_label = "inline_records"
    elif isinstance(records_or_csv, Sequence):
        rows = [dict(r) for r in records_or_csv if isinstance(r, Mapping)]
        available = True
        source_label = str(source_path) if source_path is not None else "inline_records"

    if not available or rows is None:
        if not warnings:
            warnings.append("no terminal records provided")
        return _summarize_audit(
            [],
            available=False,
            source_path=source_label or (str(source_path) if source_path is not None else None),
            source_sha256=None,
            warnings=warnings,
            thresholds=thresholds,
            status_label=status_label or "SOURCE_UNAVAILABLE",
        )

    results = [
        _audit_one_record(row, idx, resistance_tol=float(resistance_tol), power_tol=float(power_tol), kcl_tol=float(kcl_tol))
        for idx, row in enumerate(rows)
    ]
    for entry in results:
        entry["status"] = entry.get("audit_status")
    if source_label is None:
        source_label = str(source_path) if source_path is not None else "inline_records"
    summary_out = _summarize_audit(
        results,
        available=True,
        source_path=source_label,
        source_sha256=source_sha,
        warnings=warnings,
        thresholds=thresholds,
    )
    return summary_out


# ---------------------------------------------------------------------------
# AC vs DC anchor comparison (read-only existing evidence)
# ---------------------------------------------------------------------------
def compare_ac_dc_anchors(root: str | Path | None = None) -> dict[str, Any]:
    """Compare 100 Hz / 1 kHz quasi-DC anchor with existing DC / 100k / 400k evidence."""
    root_path = Path(root).resolve() if root is not None else ROOT
    warnings: list[str] = []
    sources: list[dict[str, Any]] = []
    available: dict[str, bool] = {}

    v016_data, v016_meta = _load_json_file(root_path / V016_RELPATH)
    available["v016_benchmark"] = isinstance(v016_data, Mapping) and v016_meta.get("status") == "OK"
    sources.append({"id": "v016_benchmark", "relpath": V016_RELPATH, "available": available["v016_benchmark"], "sha256": v016_meta.get("sha256"), "error": v016_meta.get("error")})
    v016_vals = _extract_v016(v016_data) if available["v016_benchmark"] else dict(_COMPACT_V016)  # type: ignore[arg-type]
    if not available["v016_benchmark"]:
        warnings.append(f"{V016_RELPATH} unavailable; using compact V0.1.6 summary (baseline main@7ae4939)")

    v017_data, v017_meta = _load_json_file(root_path / V017_RELPATH)
    available["v017_lowfreq"] = isinstance(v017_data, Mapping) and v017_meta.get("status") == "OK"
    sources.append({"id": "v017_lowfreq", "relpath": V017_RELPATH, "available": available["v017_lowfreq"], "sha256": v017_meta.get("sha256"), "error": v017_meta.get("error")})
    v017_vals = _extract_v017(v017_data) if available["v017_lowfreq"] else dict(_COMPACT_V017)  # type: ignore[arg-type]
    if not available["v017_lowfreq"]:
        warnings.append(f"{V017_RELPATH} unavailable; using compact V0.1.7 summary (baseline main@7ae4939)")

    v018_data, v018_meta = _load_json_file(root_path / V018_RELPATH)
    available["v018_dc_conduction"] = isinstance(v018_data, Mapping) and v018_meta.get("status") == "OK"
    sources.append({"id": "v018_dc_conduction", "relpath": V018_RELPATH, "available": available["v018_dc_conduction"], "sha256": v018_meta.get("sha256"), "error": v018_meta.get("error")})
    v018_vals = _extract_v018(v018_data) if available["v018_dc_conduction"] else dict(_COMPACT_V018)  # type: ignore[arg-type]
    if not available["v018_dc_conduction"]:
        warnings.append(f"{V018_RELPATH} unavailable; using compact V0.1.8 summary (baseline main@7ae4939)")

    tb_data, tb_meta = _load_json_file(root_path / TERMINAL_BALANCE_RELPATH)
    available["old_terminal_balance"] = isinstance(tb_data, Mapping) and tb_meta.get("status") == "OK"
    sources.append({"id": "old_terminal_balance", "relpath": TERMINAL_BALANCE_RELPATH, "available": available["old_terminal_balance"], "sha256": tb_meta.get("sha256"), "error": tb_meta.get("error")})
    old9_vals = _extract_old9(tb_data) if available["old_terminal_balance"] else dict(_COMPACT_OLD9)  # type: ignore[arg-type]
    if not available["old_terminal_balance"]:
        warnings.append(f"{TERMINAL_BALANCE_RELPATH} unavailable; using compact legacy-9 summary (baseline main@7ae4939)")

    rows, term_meta = _parse_terminals_csv(root_path / DEFAULT_TERMINALS_RELPATH)
    available["pm020_terminal"] = rows is not None
    sources.append({"id": "pm020_terminal", "relpath": DEFAULT_TERMINALS_RELPATH, "available": rows is not None, "sha256": term_meta.get("sha256"), "error": term_meta.get("error")})
    pm020_dc_fine: dict[str, float] = dict(_COMPACT_PM020_TERMINAL["dc_fine_r_mohm"])
    pm020_dc_coarse: dict[str, float] = {}
    pm020_ac_fine: dict[str, dict[str, float]] = {}
    pm020_freq_trend: dict[str, float] = {}
    if rows is not None:
        pm020_dc_fine = {}
        pm020_dc_coarse = {}
        by_key: dict[tuple[str, str, str], float] = {}
        for row in rows:
            r_ohm = _safe_float(row.get("R_ohm"))
            hz = _safe_float(row.get("hz"))
            if r_ohm is None or hz is None:
                continue
            variant = "landed" if str(row.get("landed", "")).lower() == "true" else "bare"
            layout = str(row.get("layout", ""))
            mesh = str(row.get("mesh", ""))
            key = f"{variant}_{layout}"
            if abs(hz) < 1e-12:
                if mesh == "fine":
                    pm020_dc_fine[key] = r_ohm * 1e3
                elif mesh == "coarse":
                    pm020_dc_coarse[key] = r_ohm * 1e3
            if mesh == "fine" and hz > 0:
                by_key[(variant, layout, str(int(round(hz))))] = r_ohm * 1e3
        for variant in ("bare", "landed"):
            for layout in ("axial", "transverse"):
                r100k = by_key.get((variant, layout, "100000"))
                r400k = by_key.get((variant, layout, "400000"))
                key = f"{variant}_{layout}"
                if r100k is not None:
                    pm020_ac_fine.setdefault(key, {})["100000_hz_mohm"] = r100k
                    pm020_ac_fine[key]["400000_hz_mohm"] = r400k
                if r100k and r400k:
                    pm020_freq_trend[key] = (r400k / r100k - 1.0) * 100.0
        if not pm020_dc_fine:
            pm020_dc_fine = dict(_COMPACT_PM020_TERMINAL["dc_fine_r_mohm"])
    else:
        warnings.append(f"{DEFAULT_TERMINALS_RELPATH} unavailable; using compact PM020 DC fine summary for comparison")

    # PM020 mesh fraction from report summary if readable
    report_data, report_meta = _load_json_file(root_path / DEFAULT_REPORT_SUMMARY_RELPATH)
    pm020_mesh_frac: float | None = None
    pm020_repeat_frac: float | None = None
    if isinstance(report_data, Mapping) and isinstance(report_data.get("groups"), list):
        mesh_vals = []
        rep_vals = []
        for group in report_data["groups"]:
            if isinstance(group, Mapping) and isinstance(group.get("checks"), Mapping):
                m = _safe_float(group["checks"].get("mesh_fraction"))
                if m is not None:
                    mesh_vals.append(m)
                r = _safe_float(group["checks"].get("coarse_repeat_fraction"))
                if r is not None:
                    rep_vals.append(r)
        pm020_mesh_frac = max(mesh_vals) if mesh_vals else None
        pm020_repeat_frac = max(rep_vals) if rep_vals else None
    if pm020_mesh_frac is None:
        pm020_mesh_frac = 0.0015032264037391219  # compact baseline (report independent.json checks.terminal.mesh_fraction)
    if pm020_repeat_frac is None:
        pm020_repeat_frac = 0.0

    # ---- anchors ------------------------------------------------------------
    anchors = {
        "quasi_dc_100hz_mohm": v017_vals.get("r_ac_100hz_mohm"),
        "quasi_dc_1khz_mohm": v017_vals.get("r_ac_1khz_mohm"),
        "quasi_dc_raw_solid_loss_100hz_w": v017_vals.get("raw_solid_loss_100hz_w"),
        "quasi_dc_raw_solid_loss_1khz_w": v017_vals.get("raw_solid_loss_1khz_w"),
        "v016_100k_coarse_mohm": v016_vals.get("r_ac_100k_coarse_mohm"),
        "v016_100k_fine_mohm": v016_vals.get("r_ac_100k_fine_mohm"),
        "v016_400k_coarse_mohm": v016_vals.get("r_ac_400k_coarse_mohm"),
        "v016_400k_fine_mohm": v016_vals.get("r_ac_400k_fine_mohm"),
        "pm020_dc_fine_mohm": pm020_dc_fine,
        "pm020_dc_coarse_mohm": pm020_dc_coarse,
        "pm020_ac_fine_mohm": pm020_ac_fine,
        "v018_dc_conduction_r_dc_mohm": v018_vals.get("r_dc_mohm"),
    }
    anchor_units = {
        "quasi_dc_*_mohm": "mOhm",
        "quasi_dc_raw_solid_loss_*_w": "W",
        "v016_*_mohm": "mOhm",
        "pm020_dc_*_mohm": "mOhm",
        "pm020_ac_*_mohm": "mOhm",
        "v018_dc_conduction_r_dc_mohm": "mOhm",
    }

    def _rel_pct(a: float | None, b: float | None) -> float | None:
        if a is None or b is None or b == 0:
            return None
        return (a / b - 1.0) * 100.0

    q100 = _safe_float(v017_vals.get("r_ac_100hz_mohm"))
    q1k = _safe_float(v017_vals.get("r_ac_1khz_mohm"))
    r100c = _safe_float(v016_vals.get("r_ac_100k_coarse_mohm"))
    r100f = _safe_float(v016_vals.get("r_ac_100k_fine_mohm"))
    r400c = _safe_float(v016_vals.get("r_ac_400k_coarse_mohm"))
    r400f = _safe_float(v016_vals.get("r_ac_400k_fine_mohm"))

    frequency_trend = {
        "quasi_dc_1khz_vs_100hz": {
            "r_100hz_mohm": q100,
            "r_1khz_mohm": q1k,
            "relative_change_pct": _rel_pct(q1k, q100),
            "interpretation": "essentially flat (quasi-DC) across 100 Hz -> 1 kHz; not a certified R_dc",
        },
        "v016_100k_to_400k_coarse": {
            "r_100k_mohm": r100c,
            "r_400k_mohm": r400c,
            "relative_change_pct": _safe_float(v016_vals.get("frequency_change_100k_to_400k_coarse_pct")),
        },
        "v016_100k_to_400k_fine": {
            "r_100k_mohm": r100f,
            "r_400k_mohm": r400f,
            "relative_change_pct": _safe_float(v016_vals.get("frequency_change_100k_to_400k_fine_pct")),
        },
        "pm020_fine_100k_to_400k_by_variant_layout": pm020_freq_trend,
        "direction": "increasing R with frequency (AC skin/proximity); DC/quasi-DC lowest",
    }
    mesh_differences = {
        "v016_100k_fine_vs_coarse_pct": _safe_float(v016_vals.get("mesh_change_100k_pct")),
        "v016_400k_fine_vs_coarse_pct": _safe_float(v016_vals.get("mesh_change_400k_pct")),
        "v016_mesh_max_length_mm": {
            "coarse": _safe_float(v016_vals.get("mesh_max_length_coarse_mm")) or 0.2,
            "fine": _safe_float(v016_vals.get("mesh_max_length_fine_mm")) or 0.15,
        },
        "pm020_mesh_fraction_max": pm020_mesh_frac,
        "pm020_mesh_fraction_max_pct": round(pm020_mesh_frac * 100.0, 9) if pm020_mesh_frac is not None else None,
        "pm020_coarse_repeat_fraction_max": pm020_repeat_frac,
        "tolerance_relative": 0.05,
    }
    quasi_vs_v016 = {
        "100hz_vs_100k_coarse": {"reference": "V0.1.4/V0.1.6 100 kHz coarse (2via coupon)", "r_100hz_mohm": q100, "r_ref_mohm": r100c, "relative_difference_pct": _rel_pct(q100, r100c)},
        "100hz_vs_100k_fine": {"reference": "V0.1.6 100 kHz fine (2via coupon)", "r_100hz_mohm": q100, "r_ref_mohm": r100f, "relative_difference_pct": _rel_pct(q100, r100f)},
        "1khz_vs_100k_coarse": {"reference": "V0.1.4/V0.1.6 100 kHz coarse (2via coupon)", "r_1khz_mohm": q1k, "r_ref_mohm": r100c, "relative_difference_pct": _rel_pct(q1k, r100c)},
        "1khz_vs_100k_fine": {"reference": "V0.1.6 100 kHz fine (2via coupon)", "r_1khz_mohm": q1k, "r_ref_mohm": r100f, "relative_difference_pct": _rel_pct(q1k, r100f)},
        "100hz_vs_pm020_dc_fine": {
            key: {"r_100hz_mohm": q100, "r_dc_fine_mohm": val, "relative_difference_pct": _rel_pct(q100, val)}
            for key, val in sorted(pm020_dc_fine.items())
        },
        "scope_note": (
            "V0.1.7 quasi-DC is the simplified 2via coupon with no pads (same nominal 12x3x0.035 mm strips, 0.30 mm drill / 25 um plating / 1.6 mm barrel); "
            "PM020 fine DC rows are real DC Conduction terminal-coupon results (bare and landed pad/antipad variants, axial/transverse). Cross-case values are read-only context, not an equality test."
        ),
    }
    old9 = {
        "status": old9_vals.get("status"),
        "verdict": old9_vals.get("verdict"),
        "cases_total": old9_vals.get("cases_total"),
        "cases_solved": old9_vals.get("cases_solved"),
        "solved_with_terminal_currents": old9_vals.get("solved_with_terminal_currents"),
        "solved_with_terminal_voltages": old9_vals.get("solved_with_terminal_voltages"),
        "solved_with_terminal_complex_power": old9_vals.get("solved_with_terminal_complex_power"),
        "dc_conduction_cases": old9_vals.get("dc_conduction_cases"),
        "solved_cases_missing_terminal_evidence": old9_vals.get("solved_cases_missing_terminal_evidence"),
        "legacy_sources": old9_vals.get("legacy_sources"),
        "limitation": "The 9 legacy solved cases have no per-terminal V/I/complex-power data; only SolidLoss->R_ac arithmetic and excitation metadata exist. Terminal balance is INSUFFICIENT_TERMINAL_EVIDENCE and remains read-only.",
    }
    ac_dc_comparison = {
        "quasi_dc_100hz_vs_pm020_dc_fine_relative_pct": {
            key: _rel_pct(q100, val) for key, val in sorted(pm020_dc_fine.items())
        },
        "interpretation": (
            "The 100 Hz quasi-DC anchor (2.387 mOhm) is below PM020 DC fine values (2.447-2.533 mOhm) by roughly -2.4% to -5.8%; "
            "differences reflect EddyCurrent quasi-DC vs DC Conduction model/terminal treatment and layout/pad variants. Not a closure proof and not a certified R_dc."
        ),
    }
    dc_status = {
        "v018_dc_conduction_status": v018_vals.get("status"),
        "v018_r_dc_mohm": v018_vals.get("r_dc_mohm"),
        "v018_status_reason": v018_vals.get("status_reason"),
        "v018_memory_available_gb": v018_vals.get("memory_available_gb"),
        "v018_memory_gate_gb": v018_vals.get("memory_gate_gb"),
        "pm020_real_dc_conduction_rows": _COMPACT_PM020_TERMINAL["dc_rows"] if rows is None else sum(1 for r in rows if (_safe_float(r.get("hz")) == 0.0)),
        "pm020_dc_audit": "12 DC rows are real DC Conduction terminal records with independent V/I/P closure VERIFIED; V0.1.8 single-case DC Conduction remains BLOCKED with no R_dc.",
    }
    if v018_vals.get("status") != "BLOCKED":
        warnings.append(f"V0.1.8 DC Conduction status is {v018_vals.get('status')!r} (expected BLOCKED baseline)")
    warnings.extend(
        [
            "Quasi-DC 100 Hz/1 kHz is low-frequency EddyCurrent with peak-phasor convention, not a DC Conduction solve and not a certified R_dc.",
            "V0.1.8 DC Conduction remains BLOCKED (no R_dc); no certified DC anchor exists for that single-case benchmark.",
            "Legacy 9 solved cases lack terminal evidence; cross-case comparisons are read-only and do not certify a transformer.",
        ]
    )
    return _json_safe(
        {
            "schema_version": "studio_maxwell_ac_dc_compare_v1",
            "kind": "ac_dc_anchor_comparison",
            "generated_at_utc": _utc_now(),
            "read_only": True,
            "hardware": HARDWARE_STATUS,
            "available": available,
            "status": "OK" if all(available.values()) else "PARTIAL_MISSING_SOURCES",
            "anchors": anchors,
            "units": anchor_units,
            "frequency_trend": frequency_trend,
            "mesh_differences": mesh_differences,
            "quasi_dc_vs_v016_100k": quasi_vs_v016,
            "quasi_dc_vs_pm020_dc": ac_dc_comparison,
            "dc_conduction_status": dc_status,
            "old_9_missing_terminal": old9,
            "sources": sources,
            "warnings": warnings,
            "boundaries": [
                "Read-only comparison of existing evidence; no solver/AEDT/network call is made.",
                "All compared geometries are simplified 2via copper coupons; PM020 SPPS is separate and PLECS is excluded; none is a full transformer or manufacturing release; hardware NOT_RELEASED.",
            ],
        }
    )


# ---------------------------------------------------------------------------
# DC Conduction case planning and protected execution
# ---------------------------------------------------------------------------
_DEFAULT_GEOMETRY: dict[str, Any] = {
    "top_copper_length_m": 0.012,
    "top_copper_width_m": 0.003,
    "top_copper_thickness_m": 35.0e-6,
    "bottom_copper_length_m": 0.012,
    "bottom_copper_width_m": 0.003,
    "bottom_copper_thickness_m": 35.0e-6,
    "via_finished_diameter_m": 0.3e-3,
    "via_plating_thickness_m": 25.0e-6,
    "via_barrel_length_m": 1.6e-3,
    "via_layout": "2via",
    "via_pitch_m": 1.0e-3,
    "via_pitch_y_m": None,
    "via_centers_m": [[0.0055, 0.0], [0.0065, 0.0]],
}
_DEFAULT_MATERIAL: dict[str, Any] = {
    "name": "copper_via3d",
    "conductivity_s_per_m": 58.0e6,
    "temperature_c": 20.0,
    "permeability": 1.0,
}
_DEFAULT_EXCITATION: dict[str, Any] = {
    "type": "dc_current_injection_plus_sink",
    "current_a": 1.0,
    "convention": "dc_static_no_peak_rms",
}
_DEFAULT_MESH: dict[str, Any] = {"level": "coarse", "max_length_mm": 0.2, "max_elements": 150000}
_DEFAULT_SETUP: dict[str, Any] = {
    "name": "Setup_DC_via3d",
    "maximum_passes": 12,
    "minimum_passes": 1,
    "minimum_converged_passes": 1,
    "percent_error": 1.0,
    "percent_refinement": 30.0,
    "cores": 2,
}
_DEFAULT_BUDGET: dict[str, Any] = {
    "total_budget_s": 700.0,
    "case_timebox_s": 600.0,
    "min_free_gib": 5.0,
    "cleanup_reserve_s": 15.0,
}
_DEFAULT_OUTPUT_FIELDS = [
    "terminal_voltage_v",
    "terminal_current_in_a",
    "terminal_current_out_a",
    "ohmic_loss_w",
    "r_v_from_voltage_ohm",
    "r_p_from_loss_ohm",
    "kcl_fraction",
    "power_fraction",
]
_INDEPENDENT_SOURCE_CONTRACT = {
    "terminal_voltage_v": "Fields Calculator Voltage integral (not derived from P/I and not Z*I)",
    "terminal_current_in_a": "independent terminal-face current quadrature (do not reuse applied amplitude as proof)",
    "terminal_current_out_a": "independent return-terminal current quadrature for KCL",
    "ohmic_loss_w": "Ohmic_Loss volume integral from the DC Conduction solver",
}


def _require_mapping(value: Any, name: str) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} must be a mapping/dict")
    return dict(value)


def _positive_float(value: Any, name: str, *, allow_zero: bool = False) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a finite number, got bool")
    number = _safe_float(value)
    if number is None:
        raise ValueError(f"{name} must be finite, got {value!r}")
    if allow_zero:
        if number < 0:
            raise ValueError(f"{name} must be >= 0, got {value!r}")
    elif number <= 0:
        raise ValueError(f"{name} must be > 0, got {value!r}")
    return float(number)


def _positive_int(value: Any, name: str, *, minimum: int = 1) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be an integer >= {minimum}, got {value!r}")
    if isinstance(value, float) and not (math.isfinite(value) and value.is_integer()):
        raise ValueError(f"{name} must be an integer >= {minimum}, got {value!r}")
    number = int(value)
    if number < minimum:
        raise ValueError(f"{name} must be an integer >= {minimum}, got {value!r}")
    return number


def _merge_alias(target: dict[str, Any], key: str, value: Any, name: str) -> None:
    if key in target:
        try:
            a = float(target[key])
            b = float(value)
            if math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-15):
                return
        except Exception:
            pass
        raise ValueError(f"conflicting values for {name}: {target[key]!r} vs {value!r}")
    target[key] = value


def _normalize_dc_spec(case: Mapping[str, Any]) -> tuple[dict[str, Any], list[str]]:
    if not isinstance(case, Mapping):
        raise ValueError("case must be a mapping/dict")
    warnings: list[str] = []
    known_top = {
        "case_id", "geometry", "material", "excitation", "terminals", "mesh", "setup", "budget", "outputs",
        "solver", "current_a", "sigma_s_m", "conductivity_s_per_m", "temperature_c", "frequency_hz",
    }
    extra = {k: v for k, v in case.items() if k not in known_top}
    if extra:
        try:
            json.dumps(extra, allow_nan=False)
        except Exception as exc:
            raise ValueError(f"extra case fields must be JSON-serialisable: {_short_error(exc)}") from exc

    case_id = case.get("case_id", "dc_2via_coupon_1a_coarse")
    if not isinstance(case_id, str) or not _IDENT_RE.match(case_id):
        raise ValueError(f"case_id must match {_IDENT_RE.pattern}, got {case_id!r}")

    # ---- geometry ----------------------------------------------------------
    geometry_in = _require_mapping(case.get("geometry"), "geometry")
    geometry = dict(_DEFAULT_GEOMETRY)
    geometry["via_centers_m"] = [list(p) for p in _DEFAULT_GEOMETRY["via_centers_m"]]
    alias_map = {
        "length_m": ("top_copper_length_m", "bottom_copper_length_m"),
        "width_m": ("top_copper_width_m", "bottom_copper_width_m"),
        "foil_m": ("top_copper_thickness_m", "bottom_copper_thickness_m"),
        "drill_m": ("via_finished_diameter_m",),
        "plating_m": ("via_plating_thickness_m",),
        "height_m": ("via_barrel_length_m",),
    }
    for alias, targets in alias_map.items():
        if alias in geometry_in:
            for target in targets:
                if target in geometry_in:
                    explicit_a = _safe_float(geometry_in[target])
                    explicit_b = _safe_float(geometry_in[alias])
                    if explicit_a is None or explicit_b is None or not math.isclose(explicit_a, explicit_b, rel_tol=1e-9, abs_tol=1e-15):
                        raise ValueError(f"conflicting values for {target}: {geometry_in[target]!r} vs {geometry_in[alias]!r}")
                geometry[target] = geometry_in[alias]
    allowed_geo = set(_DEFAULT_GEOMETRY.keys())
    for key, value in geometry_in.items():
        if key in alias_map:
            continue
        if key not in allowed_geo:
            raise ValueError(f"unknown geometry field: {key}")
        if key == "via_centers_m":
            if not isinstance(value, (list, tuple)) or len(value) != 2:
                raise ValueError("geometry.via_centers_m must be a list of 2 [x_m, y_m] pairs")
            centers = []
            for idx, point in enumerate(value):
                if not isinstance(point, (list, tuple)) or len(point) != 2:
                    raise ValueError(f"geometry.via_centers_m[{idx}] must be [x_m, y_m]")
                centers.append([_positive_float(point[0], f"via_centers_m[{idx}].x", allow_zero=True), _positive_float(point[1], f"via_centers_m[{idx}].y", allow_zero=True)])
            geometry[key] = centers
        elif key == "via_layout":
            if value != "2via":
                raise ValueError(f"via_layout must be '2via' for the protected DC coupon adapter, got {value!r}")
            geometry[key] = value
        elif key == "via_pitch_y_m":
            geometry[key] = None if value is None else _positive_float(value, key)
        else:
            geometry[key] = _positive_float(value, f"geometry.{key}")
    # Re-validate defaults that were not explicitly overridden (aliases may have set numeric strings).
    for key in (
        "top_copper_length_m", "top_copper_width_m", "top_copper_thickness_m",
        "bottom_copper_length_m", "bottom_copper_width_m", "bottom_copper_thickness_m",
        "via_finished_diameter_m", "via_plating_thickness_m", "via_barrel_length_m",
        "via_pitch_m",
    ):
        geometry[key] = _positive_float(geometry[key], f"geometry.{key}")
    if geometry["via_barrel_length_m"] <= 2.0 * geometry["top_copper_thickness_m"]:
        raise ValueError("via_barrel_length_m must exceed 2 * copper thickness")
    outer_d = geometry["via_finished_diameter_m"] + 2.0 * geometry["via_plating_thickness_m"]
    for side in ("top", "bottom"):
        if outer_d >= geometry[f"{side}_copper_width_m"] or outer_d >= geometry[f"{side}_copper_length_m"]:
            raise ValueError(f"via outer diameter {outer_d:g} m must be smaller than {side} copper width/length")
    for idx, (cx, cy) in enumerate(geometry["via_centers_m"]):
        if not (geometry["via_finished_diameter_m"] / 2.0 <= cx <= geometry["top_copper_length_m"] - geometry["via_finished_diameter_m"] / 2.0):
            raise ValueError(f"via_centers_m[{idx}].x outside top strip length")
        if abs(cy) > geometry["top_copper_width_m"] / 2.0:
            raise ValueError(f"via_centers_m[{idx}].y outside top strip width")
    if geometry["top_copper_length_m"] != geometry["bottom_copper_length_m"] or geometry["top_copper_width_m"] != geometry["bottom_copper_width_m"]:
        warnings.append("top and bottom strips differ; the protected V0.1.8 adapter only supports identical top/bottom strip dimensions")

    # ---- material ----------------------------------------------------------
    material_in = _require_mapping(case.get("material"), "material")
    material = dict(_DEFAULT_MATERIAL)
    sigma_alias = None
    for key in ("conductivity_s_per_m", "sigma_s_m", "sigma"):
        if key in material_in:
            if sigma_alias is not None:
                _merge_alias({"conductivity_s_per_m": sigma_alias}, "conductivity_s_per_m", material_in[key], "material.conductivity_s_per_m")
            else:
                sigma_alias = material_in[key]
    if sigma_alias is not None:
        material["conductivity_s_per_m"] = sigma_alias
    for key in ("sigma_s_m", "conductivity_s_per_m"):
        if key in case:
            if "conductivity_s_per_m" in material_in or sigma_alias is not None:
                _merge_alias({"conductivity_s_per_m": material["conductivity_s_per_m"]}, "conductivity_s_per_m", case[key], "conductivity_s_per_m")
            else:
                material["conductivity_s_per_m"] = case[key]
    if "sigma" in case:
        material["conductivity_s_per_m"] = case["sigma"]
    if "temperature_c" in case:
        if "temperature_c" in material_in:
            _merge_alias({"temperature_c": material_in["temperature_c"]}, "temperature_c", case["temperature_c"], "temperature_c")
        material["temperature_c"] = case["temperature_c"]
    for key in material_in:
        if key in ("conductivity_s_per_m", "sigma_s_m", "sigma"):
            continue
        if key == "temperature_c":
            if "temperature_c" in case:
                continue
            material[key] = material_in[key]
        elif key == "permeability":
            material[key] = material_in[key]
        elif key == "name":
            material[key] = material_in[key]
        else:
            raise ValueError(f"unknown material field: {key}")
    material["conductivity_s_per_m"] = _positive_float(material["conductivity_s_per_m"], "material.conductivity_s_per_m")
    temp = material["temperature_c"]
    if isinstance(temp, bool) or _safe_float(temp) is None:
        raise ValueError(f"material.temperature_c must be finite, got {temp!r}")
    temp_f = float(temp)
    if temp_f <= -273.15 or temp_f > 1000.0:
        raise ValueError(f"material.temperature_c out of plausible range (-273.15, 1000] C, got {temp!r}")
    material["temperature_c"] = temp_f
    material["permeability"] = _positive_float(material["permeability"], "material.permeability")
    if not isinstance(material["name"], str) or not material["name"].strip():
        raise ValueError("material.name must be a non-empty string")
    if str(material["name"]).casefold() in ("vacuum", "air", "copper"):
        raise ValueError("material.name must be a custom project material name (not reserved 'copper'/'air'/'vacuum')")

    # ---- excitation --------------------------------------------------------
    excitation_in = _require_mapping(case.get("excitation"), "excitation")
    excitation = dict(_DEFAULT_EXCITATION)
    for key, value in excitation_in.items():
        if key == "frequency_hz":
            hz = _safe_float(value)
            if hz is None or abs(hz) > 1e-12:
                raise ValueError("DC Conduction excitation does not accept a non-zero frequency_hz")
            continue
        if key not in excitation:
            raise ValueError(f"unknown excitation field: {key}")
        excitation[key] = value
    if "current_a" in case:
        if "current_a" in excitation_in:
            _merge_alias({"current_a": excitation_in["current_a"]}, "current_a", case["current_a"], "current_a")
        excitation["current_a"] = case["current_a"]
    if "frequency_hz" in case:
        hz = _safe_float(case["frequency_hz"])
        if hz is None or abs(hz) > 1e-12:
            raise ValueError("case.frequency_hz must be 0 for DC Conduction")
    if excitation.get("type") != "dc_current_injection_plus_sink":
        raise ValueError("excitation.type must be 'dc_current_injection_plus_sink' for DC Conduction")
    excitation["current_a"] = _positive_float(excitation["current_a"], "excitation.current_a")
    excitation["convention"] = "dc_static_no_peak_rms"

    # ---- solver / terminals ------------------------------------------------
    solver_in = _require_mapping(case.get("solver"), "solver")
    solver = {
        "solution_type": "DC Conduction",
        "aedt_version": solver_in.get("aedt_version", AEDT_REQUIRED_VERSION),
        "pyaedt_expected": PYAEDT_REQUIRED_PREFIX + ".0",
        "non_graphical": True,
    }
    if solver_in.get("solution_type", "DC Conduction") != "DC Conduction":
        raise ValueError("solver.solution_type must be 'DC Conduction'")
    if not isinstance(solver["aedt_version"], str) or not re.fullmatch(r"\d{4}\.\d", solver["aedt_version"]):
        raise ValueError("solver.aedt_version must look like '2026.1'")
    if solver_in.get("non_graphical", True) is not True:
        raise ValueError("solver.non_graphical must be True")

    top_center = [0.0, 0.0, round((geometry["via_barrel_length_m"] - geometry["top_copper_thickness_m"] / 2.0) * 1e3, 9)]
    bottom_center = [0.0, 0.0, round(geometry["bottom_copper_thickness_m"] / 2.0 * 1e3, 9)]
    default_terminals = {
        "in": {
            "name": "I_in",
            "boundary": "Current",
            "object": "Top",
            "expected_face_center_mm": top_center,
            "role": "inject DC current into the top strip x-min face",
        },
        "out": {
            "name": "Sink_out",
            "boundary": "Sink",
            "object": "Top",
            "expected_face_center_mm": bottom_center,
            "role": "0 V electric-potential reference on the bottom strip x-min face",
        },
    }
    raw_terminals = case.get("terminals")
    terminals = {k: dict(v) for k, v in default_terminals.items()}
    if isinstance(raw_terminals, (list, tuple)):
        if len(raw_terminals) != 2 or not all(isinstance(item, Mapping) for item in raw_terminals):
            raise ValueError("terminals list form must contain exactly two mapping entries [in_terminal, out_terminal]")
        terminals_in = {"in": dict(raw_terminals[0]), "out": dict(raw_terminals[1])}
    else:
        terminals_in = _require_mapping(raw_terminals, "terminals")
    if terminals_in:
        for key, value in terminals_in.items():
            if key not in ("in", "out"):
                raise ValueError(f"terminals only supports 'in' and 'out', got {key!r}")
            if not isinstance(value, Mapping):
                raise ValueError(f"terminals.{key} must be a mapping")
            for field_name, field_value in value.items():
                if field_name not in terminals[key]:
                    raise ValueError(f"unknown terminals.{key} field: {field_name}")
                terminals[key][field_name] = field_value
    if terminals["in"]["name"] == terminals["out"]["name"]:
        raise ValueError("terminal names must be distinct")
    for key in ("in", "out"):
        name = terminals[key]["name"]
        if not isinstance(name, str) or not _IDENT_RE.match(name):
            raise ValueError(f"terminals.{key}.name must be a legal identifier, got {name!r}")
        if not isinstance(terminals[key]["object"], str) or not terminals[key]["object"]:
            raise ValueError(f"terminals.{key}.object must be a non-empty string")
        centers = terminals[key].get("expected_face_center_mm")
        if not isinstance(centers, (list, tuple)) or len(centers) != 3 or any(_safe_float(v) is None for v in centers):
            raise ValueError(f"terminals.{key}.expected_face_center_mm must be 3 finite numbers")
        terminals[key]["expected_face_center_mm"] = [float(v) for v in centers]
    if str(terminals["in"]["boundary"]).lower() != "current":
        raise ValueError("terminals.in.boundary must be 'Current'")
    if str(terminals["out"]["boundary"]).lower() != "sink":
        raise ValueError("terminals.out.boundary must be 'Sink' (0 V reference required for DC Conduction current injection)")

    # ---- mesh / setup ------------------------------------------------------
    mesh_in = _require_mapping(case.get("mesh"), "mesh")
    mesh = dict(_DEFAULT_MESH)
    if "mesh_max_length_mm" in case and "mesh_max_length_mm" not in mesh_in and "max_length_mm" not in mesh_in:
        mesh_in["max_length_mm"] = case["mesh_max_length_mm"]
    if "mesh_max_elements" in case and "max_elements" not in mesh_in:
        mesh_in["max_elements"] = case["mesh_max_elements"]
    for key, value in mesh_in.items():
        if key not in mesh:
            raise ValueError(f"unknown mesh field: {key}")
        mesh[key] = value
    if not isinstance(mesh["level"], str) or not mesh["level"].strip():
        raise ValueError("mesh.level must be a non-empty string")
    mesh["max_length_mm"] = _positive_float(mesh["max_length_mm"], "mesh.max_length_mm")
    mesh["max_elements"] = _positive_int(mesh["max_elements"], "mesh.max_elements")

    setup_in = _require_mapping(case.get("setup"), "setup")
    setup = dict(_DEFAULT_SETUP)
    top_level_setup = {
        "name": "setup_name",
        "maximum_passes": "max_passes",
        "minimum_passes": "min_passes",
        "minimum_converged_passes": "min_converged_passes",
        "percent_error": "percent_error",
        "percent_refinement": "percent_refinement",
        "cores": "cores",
    }
    for setup_key, top_key in (("maximum_passes", "max_passes"), ("minimum_passes", "min_passes"), ("minimum_converged_passes", "min_converged_passes")):
        if top_key in case and setup_key not in setup_in:
            setup_in[setup_key] = case[top_key]
    for key, value in setup_in.items():
        if key not in setup:
            raise ValueError(f"unknown setup field: {key}")
        setup[key] = value
    if not isinstance(setup["name"], str) or not _IDENT_RE.match(setup["name"]):
        raise ValueError(f"setup.name must be a legal identifier, got {setup['name']!r}")
    for key in ("maximum_passes", "minimum_passes", "minimum_converged_passes"):
        setup[key] = _positive_int(setup[key], f"setup.{key}")
    if setup["minimum_passes"] > setup["maximum_passes"]:
        raise ValueError("setup.minimum_passes must be <= setup.maximum_passes")
    if setup["minimum_converged_passes"] > setup["maximum_passes"]:
        raise ValueError("setup.minimum_converged_passes must be <= setup.maximum_passes")
    pct_err = _positive_float(setup["percent_error"], "setup.percent_error")
    if pct_err > 50.0:
        raise ValueError("setup.percent_error must be in (0, 50]")
    pct_ref = _positive_float(setup["percent_refinement"], "setup.percent_refinement")
    if pct_ref > 100.0:
        raise ValueError("setup.percent_refinement must be in (0, 100]")
    setup["percent_error"] = pct_err
    setup["percent_refinement"] = pct_ref
    setup["cores"] = _positive_int(setup["cores"], "setup.cores")

    # ---- budget ------------------------------------------------------------
    budget_in = _require_mapping(case.get("budget"), "budget")
    budget = dict(_DEFAULT_BUDGET)
    prior_requested = budget_in.get("min_free_gib_requested") if "min_free_gib_requested" in budget_in else None
    for key, value in budget_in.items():
        if key == "min_free_gib_requested":
            continue
        if key not in budget:
            raise ValueError(f"unknown budget field: {key}")
        budget[key] = value
    total_budget = _positive_float(budget["total_budget_s"], "budget.total_budget_s")
    if total_budget > DC_TOTAL_BUDGET_CAP_S + 1e-9:
        raise ValueError(f"budget.total_budget_s must be <= {DC_TOTAL_BUDGET_CAP_S:g} s (V0.1.8 hard budget cap)")
    case_timebox = _positive_float(budget["case_timebox_s"], "budget.case_timebox_s")
    if case_timebox > total_budget + 1e-9:
        raise ValueError("budget.case_timebox_s must be <= budget.total_budget_s")
    cleanup_reserve = _positive_float(budget["cleanup_reserve_s"], "budget.cleanup_reserve_s", allow_zero=True)
    if cleanup_reserve >= case_timebox:
        raise ValueError("budget.cleanup_reserve_s must be < budget.case_timebox_s")
    requested_min_free = _positive_float(budget["min_free_gib"], "budget.min_free_gib")
    effective_min_free = max(MEMORY_GATE_FLOOR_GIB, requested_min_free)
    if requested_min_free < MEMORY_GATE_FLOOR_GIB:
        warnings.append(
            f"budget.min_free_gib={requested_min_free:g} GiB is below the {MEMORY_GATE_FLOOR_GIB:.1f} GiB floor; using {effective_min_free:.1f} GiB (not lowered)"
        )
    recorded_requested = requested_min_free
    if prior_requested is not None:
        prior_num = _positive_float(prior_requested, "budget.min_free_gib_requested")
        if prior_num < requested_min_free:
            recorded_requested = prior_num
    budget.update(
        total_budget_s=total_budget,
        case_timebox_s=case_timebox,
        min_free_gib=effective_min_free,
        min_free_gib_requested=recorded_requested,
        cleanup_reserve_s=cleanup_reserve,
    )

    # ---- outputs -----------------------------------------------------------
    outputs_in = _require_mapping(case.get("outputs"), "outputs")
    for flag_key in ("confirm_independent_v_i_p", "independent_v_i_p", "confirm_v_i_p_independent"):
        if flag_key in outputs_in and outputs_in[flag_key] is not True:
            raise ValueError(f"outputs.{flag_key} must be True; independent terminal V/I/P outputs must be confirmed")
        if flag_key in case and case[flag_key] is not True:
            raise ValueError(f"{flag_key} must be True; independent terminal V/I/P outputs must be confirmed")
    required = list(_DEFAULT_OUTPUT_FIELDS)
    if "required_outputs" in outputs_in:
        if not isinstance(outputs_in["required_outputs"], (list, tuple)) or not all(isinstance(x, str) for x in outputs_in["required_outputs"]):
            raise ValueError("outputs.required_outputs must be a list of field names")
        for field_name in _DEFAULT_OUTPUT_FIELDS:
            if field_name not in outputs_in["required_outputs"]:
                raise ValueError(f"outputs.required_outputs must include {field_name}")
        required = list(dict.fromkeys(list(outputs_in["required_outputs"])))
    outputs = {
        "confirm_independent_v_i_p": True,
        "required_outputs": required,
        "independent_sources": dict(_INDEPENDENT_SOURCE_CONTRACT),
        "rules": [
            "terminal voltage must be an independent field/electrode quantity; never derived as P/I or Z*I",
            "terminal currents must come from independent terminal-face quadrature for KCL",
            "ohmic loss must come from the solver Ohmic_Loss volume integral",
            "R_V = V/I and R_P = P/I^2 must close within tolerance before any VERIFIED status",
        ],
    }

    spec: dict[str, Any] = {
        "case_id": case_id,
        "solver": solver,
        "geometry": geometry,
        "material": material,
        "excitation": excitation,
        "terminals": terminals,
        "mesh": mesh,
        "setup": setup,
        "budget": budget,
        "outputs": outputs,
    }
    if extra:
        spec["extras"] = extra
    return spec, warnings


def _adapter_compatibility(spec: Mapping[str, Any]) -> tuple[bool, list[str]]:
    differences: list[str] = []
    geo = spec.get("geometry") or {}
    for key, expected in _DEFAULT_GEOMETRY.items():
        actual = geo.get(key)
        if key == "via_centers_m":
            try:
                if len(actual) != len(expected):
                    differences.append(f"geometry.{key} differs from canonical 2via coupon")
                    continue
                for (ax, ay), (ex, ey) in zip(actual, expected):
                    if not (math.isclose(float(ax), float(ex), rel_tol=1e-9, abs_tol=1e-15) and math.isclose(float(ay), float(ey), rel_tol=1e-9, abs_tol=1e-15)):
                        differences.append(f"geometry.{key} differs from canonical 2via coupon")
                        break
            except Exception:
                differences.append(f"geometry.{key} differs from canonical 2via coupon")
        elif key == "via_layout":
            if actual != expected:
                differences.append(f"geometry.{key}={actual!r} != {expected!r}")
        elif key == "via_pitch_y_m":
            if actual is not None:
                differences.append(f"geometry.{key} must be None for canonical 2via coupon")
        elif key == "via_pitch_m":
            # Adapter fixes pitch at 1.0 mm through default centers; permit explicit canonical only.
            if _safe_float(actual) is None or not math.isclose(float(actual), float(expected), rel_tol=1e-9, abs_tol=1e-15):
                differences.append(f"geometry.{key}={actual!r} != {expected!r}")
        else:
            if _safe_float(actual) is None or not math.isclose(float(actual), float(expected), rel_tol=1e-9, abs_tol=1e-15):
                differences.append(f"geometry.{key}={actual!r} != {expected!r}")
    mat = spec.get("material") or {}
    if not math.isclose(float(mat.get("conductivity_s_per_m") or 0.0), float(_DEFAULT_MATERIAL["conductivity_s_per_m"]), rel_tol=1e-9):
        differences.append("material.conductivity_s_per_m differs from 58 MS/m")
    if mat.get("name") != _DEFAULT_MATERIAL["name"]:
        differences.append("material.name differs from copper_via3d")
    if _safe_float(mat.get("temperature_c")) is None or not math.isclose(float(mat["temperature_c"]), 20.0, rel_tol=1e-9, abs_tol=1e-12):
        differences.append("material.temperature_c differs from 20 C (adapter does not parameterise temperature)")
    exc = spec.get("excitation") or {}
    if exc.get("type") != _DEFAULT_EXCITATION["type"]:
        differences.append("excitation.type differs from dc_current_injection_plus_sink")
    terms = spec.get("terminals") or {}
    if (terms.get("in") or {}).get("name") != "I_in" or (terms.get("out") or {}).get("name") != "Sink_out":
        differences.append("terminal names differ from I_in / Sink_out")
    if str((terms.get("in") or {}).get("boundary")).lower() != "current" or str((terms.get("out") or {}).get("boundary")).lower() != "sink":
        differences.append("terminal boundaries differ from Current / Sink")
    solver = spec.get("solver") or {}
    if solver.get("solution_type") != "DC Conduction":
        differences.append("solver.solution_type differs from DC Conduction")
    if solver.get("aedt_version") != AEDT_REQUIRED_VERSION:
        differences.append(f"solver.aedt_version={solver.get('aedt_version')!r} != {AEDT_REQUIRED_VERSION!r}")
    if solver.get("non_graphical") is not True:
        differences.append("solver.non_graphical must be True")
    return (not differences), differences


def plan_dc_case(case: dict[str, Any]) -> dict[str, Any]:
    """Validate/normalise a single DC Conduction case plan (never runs a solve)."""
    if not isinstance(case, Mapping):
        raise ValueError("case must be a mapping/dict")
    spec, warnings = _normalize_dc_spec(case)
    compatible, differences = _adapter_compatibility(spec)
    if not compatible:
        warnings.append("spec is not directly compatible with scripts/run_maxwell_via_dc_v018.py; live run_dc_case will return BLOCKED until a compatible adapter exists: " + "; ".join(differences[:6]))
    try:
        preflight = preflight_maxwell(require_gib=spec["budget"]["min_free_gib"])
    except Exception as exc:
        preflight = {
            "ok": False,
            "status": "BLOCKED",
            "reasons": [f"preflight raised: {_short_error(exc)}"],
            "warnings": [],
            "free_gib": None,
            "processes": {name: [] for name in PROCESS_NAMES},
            "versions": {},
            "hardware": HARDWARE_STATUS,
            "launch_attempted": False,
        }
    input_sha256 = _canonical_sha256(spec)
    ok = True
    status = "PLANNED_READY" if (preflight.get("ok") and compatible) else "PLANNED_BLOCKED_PREFLIGHT"
    if preflight.get("ok") and not compatible:
        status = "PLANNED_ADAPTER_INCOMPATIBLE"
    plan = {
        "schema_version": "studio_maxwell_dc_plan_v1",
        "kind": "dc_conduction_case_plan",
        "generated_at_utc": _utc_now(),
        "ok": True,
        "status": status,
        "executed": False,
        "launch_attempted": False,
        "solve_executed": False,
        "verified_live": False,
        "hardware": HARDWARE_STATUS,
        "input_sha256": input_sha256,
        "case_id": spec["case_id"],
        "spec": spec,
        # top-level mirrors for convenient display
        "geometry": spec["geometry"],
        "material": spec["material"],
        "excitation": spec["excitation"],
        "terminals": spec["terminals"],
        "mesh": spec["mesh"],
        "setup": spec["setup"],
        "budget": spec["budget"],
        "outputs": spec["outputs"],
        "independent_v_i_p": {
            "confirmed": True,
            "required_outputs": list(spec["outputs"]["required_outputs"]),
            "independent_sources": dict(spec["outputs"]["independent_sources"]),
            "rule": "independent terminal V, terminal I and OhmicLoss P must close (R_V=V/I vs R_P=P/I^2); never derive V from P/I or Z*I",
        },
        "adapter": {
            "script": ADAPTER_RELPATH,
            "compatible": bool(compatible),
            "differences": differences,
            "mode": "existing scripts/run_maxwell_via_dc_v018.py --execute wrapper; never bypasses 5 GiB / single-AEDT preflight",
        },
        "preflight": preflight,
        "preflight_ok": bool(preflight.get("ok")),
        "executable_now": bool(preflight.get("ok") and compatible),
        "warnings": warnings,
        "boundaries": [
            "Plan only: no AEDT/Maxwell session is opened and no solver is called.",
            "The protected adapter wrapper only supports the canonical 2via coupon geometry/material (12x3x0.035 mm strips, 0.30 mm drill / 25 um plating / 1.6 mm barrel, 58 MS/m copper, 20 C); other specs are planned but blocked from live execution.",
            "Simplified coupon only; NOT a transformer, thermal, insulation or manufacturing release; hardware NOT_RELEASED.",
        ],
    }
    return _json_safe(plan)


def _write_dc_receipt(out_dir: Path, payload: Mapping[str, Any]) -> tuple[str | None, str | None]:
    path = out_dir / "studio_dc_case_receipt.json"
    try:
        _write_json_atomic(path, payload)
        return path.name, None
    except Exception as exc:
        return None, _short_error(exc)


def _build_adapter_command(spec: Mapping[str, Any], out_dir: Path) -> list[str]:
    budget = spec["budget"]
    setup = spec["setup"]
    mesh = spec["mesh"]
    excitation = spec["excitation"]
    return [
        sys.executable,
        "-B",
        "-X",
        "utf8",
        str(ADAPTER_SCRIPT),
        "--execute",
        "--outdir",
        str(out_dir),
        "--run-id",
        str(spec["case_id"]),
        "--total-budget-s",
        f"{float(budget['total_budget_s']):.12g}",
        "--case-timebox-s",
        f"{float(budget['case_timebox_s']):.12g}",
        "--memory-gate-gb",
        f"{float(budget['min_free_gib']):.12g}",
        "--max-passes",
        str(int(setup["maximum_passes"])),
        "--min-passes",
        str(int(setup["minimum_passes"])),
        "--min-converged-passes",
        str(int(setup["minimum_converged_passes"])),
        "--percent-error",
        f"{float(setup['percent_error']):.12g}",
        "--percent-refinement",
        f"{float(setup['percent_refinement']):.12g}",
        "--mesh-max-length-mm",
        f"{float(mesh['max_length_mm']):.12g}",
        "--mesh-max-elements",
        str(int(mesh["max_elements"])),
        "--cores",
        str(int(setup["cores"])),
        "--current-a",
        f"{float(excitation['current_a']):.12g}",
        "--aedt-version",
        str(spec["solver"]["aedt_version"]),
    ]


def _coerce_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


def _invoke_adapter(cmd: Sequence[str], timeout_s: float) -> dict[str, Any]:
    """Invoke the existing DC adapter as a bounded child process (no AEDT import here)."""
    started = time.monotonic()
    result: dict[str, Any] = {
        "returncode": None,
        "stdout": "",
        "stderr": "",
        "timed_out": False,
        "error": None,
        "elapsed_s": None,
    }
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    existing_path = env.get("PYTHONPATH")
    src_path = str(ROOT / "src")
    env["PYTHONPATH"] = src_path + ((os.pathsep + existing_path) if existing_path else "")
    try:
        completed = subprocess.run(
            list(cmd),
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=float(timeout_s),
            check=False,
        )
        result["returncode"] = int(completed.returncode)
        result["stdout"] = str(completed.stdout or "")
        result["stderr"] = str(completed.stderr or "")
    except subprocess.TimeoutExpired as exc:
        result["timed_out"] = True
        result["error"] = f"TimeoutExpired: adapter exceeded {float(timeout_s):.1f} s"
        result["stdout"] = _coerce_text(exc.stdout)
        result["stderr"] = _coerce_text(exc.stderr)
    except Exception as exc:
        result["error"] = _short_error(exc)
    result["elapsed_s"] = round(time.monotonic() - started, 3)
    return result


def _safe_after_memory() -> dict[str, Any]:
    try:
        mem = _query_memory()
        return {
            "free_gib": _memory_free_gib(mem),
            "free_bytes": mem.get("free_bytes"),
            "total_bytes": mem.get("total_bytes"),
            "source": mem.get("source"),
            "error": mem.get("error"),
        }
    except Exception as exc:
        return {"free_gib": None, "free_bytes": None, "total_bytes": None, "source": None, "error": _short_error(exc)}


def _resolve_spec_and_hash(spec: Any) -> tuple[dict[str, Any], str]:
    if isinstance(spec, Mapping) and "spec" in spec and isinstance(spec.get("spec"), Mapping):
        normalized = _json_safe(dict(spec["spec"]))
        expected_hash = _canonical_sha256(normalized)
        provided = spec.get("input_sha256")
        if provided is not None and str(provided) != expected_hash:
            raise ValueError(f"plan input_sha256 mismatch: {provided!r} != {expected_hash}")
        return normalized, expected_hash
    normalized, _warnings = _normalize_dc_spec(spec if isinstance(spec, Mapping) else {})
    return normalized, _canonical_sha256(normalized)


def run_dc_case(spec: Any, out_dir: str | Path, allow_live: bool = False) -> dict[str, Any]:
    """Dry-run by default; live execution only after a passing 5 GiB preflight."""
    normalized_spec, spec_sha = _resolve_spec_and_hash(spec)
    out_path = Path(out_dir)
    warnings: list[str] = []
    out_dir_exists = out_path.exists()
    compatible, differences = _adapter_compatibility(normalized_spec)
    if not compatible:
        warnings.append("adapter incompatible: " + "; ".join(differences[:8]))

    # Always perform the read-only preflight before any possible live launch.
    try:
        preflight = preflight_maxwell(require_gib=normalized_spec["budget"]["min_free_gib"])
    except Exception as exc:
        preflight = {
            "ok": False,
            "status": "BLOCKED",
            "reasons": [f"preflight raised: {_short_error(exc)}"],
            "warnings": [],
            "free_gib": None,
            "processes": {name: [] for name in PROCESS_NAMES},
            "versions": {},
            "hardware": HARDWARE_STATUS,
            "launch_attempted": False,
        }
    preflight_memory = {
        "free_gib_before": preflight.get("free_gib"),
        "gate_gib": preflight.get("gate_gib"),
        "memory_before": preflight.get("memory"),
    }
    planned_command = _build_adapter_command(normalized_spec, out_path)
    base = {
        "schema_version": "studio_maxwell_dc_run_v1",
        "kind": "dc_conduction_case_run",
        "generated_at_utc": _utc_now(),
        "hardware": HARDWARE_STATUS,
        "case_id": normalized_spec["case_id"],
        "input_sha256": spec_sha,
        "out_dir": str(out_path),
        "out_dir_existed_before": bool(out_dir_exists),
        "allow_live": bool(allow_live),
        "preflight": preflight,
        "memory": preflight_memory,
        "adapter": {"script": ADAPTER_RELPATH, "compatible": bool(compatible), "differences": differences},
        "planned_command": planned_command,
        "boundaries": [
            "Simplified 2via copper coupon DC Conduction only; NOT a transformer/thermal/insulation/manufacturing release; hardware NOT_RELEASED.",
            "Live execution is permitted only with allow_live=True, a passing preflight (>=5 GiB available physical memory and no pre-existing AEDT-related process), an adapter-compatible spec and a non-existing out_dir.",
            "Existing out_dir is never overwritten; failed/timed-out runs keep their partial artifacts and receipt.",
        ],
    }

    if not allow_live:
        warnings.append("dry-run only: no adapter invoked, no file written, no directory created")
        if out_dir_exists:
            warnings.append("out_dir already exists; a live run would refuse to overwrite it")
        if not preflight.get("ok"):
            warnings.append("preflight is currently BLOCKED: " + "; ".join(str(r) for r in (preflight.get("reasons") or [])))
        if not compatible:
            warnings.append("spec is not adapter-compatible; live run would be BLOCKED")
        return _json_safe(
            {
                **base,
                "ok": True,
                "status": "UNVERIFIED_DRY_RUN_NOT_EXECUTED",
                "executed": False,
                "launch_attempted": False,
                "solver_invoked": False,
                "verified_live": False,
                "executable_now": bool(preflight.get("ok") and compatible and not out_dir_exists),
                "warnings": warnings,
            }
        )

    # ---- live path ---------------------------------------------------------
    if not preflight.get("ok"):
        reasons = [str(r) for r in (preflight.get("reasons") or ["preflight blocked"])]
        return _json_safe(
            {
                **base,
                "ok": False,
                "status": "BLOCKED",
                "executed": False,
                "launch_attempted": False,
                "solver_invoked": False,
                "verified_live": False,
                "reasons": reasons,
                "warnings": warnings + ["preflight blocked; AEDT/Maxwell adapter was not invoked"],
                "processes": preflight.get("processes"),
            }
        )
    if not compatible:
        return _json_safe(
            {
                **base,
                "ok": False,
                "status": "BLOCKED",
                "executed": False,
                "launch_attempted": False,
                "solver_invoked": False,
                "verified_live": False,
                "reasons": ["adapter_incompatible: " + "; ".join(differences)],
                "warnings": warnings + ["spec is outside the supported V0.1.8 coupon adapter scope; nothing launched"],
            }
        )
    if out_dir_exists:
        return _json_safe(
            {
                **base,
                "ok": False,
                "status": "BLOCKED",
                "executed": False,
                "launch_attempted": False,
                "solver_invoked": False,
                "verified_live": False,
                "reasons": [f"out_dir already exists and will not be overwritten: {out_path}"],
                "warnings": warnings + ["existing out_dir preserved; adapter was not invoked"],
            }
        )
    try:
        out_path.mkdir(parents=True, exist_ok=False)
    except Exception as exc:
        return _json_safe(
            {
                **base,
                "ok": False,
                "status": "BLOCKED",
                "executed": False,
                "launch_attempted": False,
                "solver_invoked": False,
                "verified_live": False,
                "reasons": [f"cannot create out_dir: {_short_error(exc)}"],
                "warnings": warnings,
            }
        )

    timeout_s = float(normalized_spec["budget"]["total_budget_s"]) + 60.0
    invoke = _invoke_adapter(planned_command, timeout_s)
    memory_after = _safe_after_memory()
    processes_after: dict[str, list[int]] | None = None
    try:
        processes_after, _probe = _scan_processes()
    except Exception:
        processes_after = None

    summary_path = out_path / "via3d_dc_summary.json"
    adapter_summary: dict[str, Any] | None = None
    summary_error: str | None = None
    if summary_path.is_file():
        try:
            loaded = json.loads(summary_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                adapter_summary = loaded
            else:
                summary_error = "summary JSON root is not an object"
        except Exception as exc:
            summary_error = _short_error(exc)

    reasons: list[str] = []
    if invoke.get("timed_out"):
        status = "TIMEOUT"
        reasons.append(str(invoke.get("error") or "adapter timed out"))
    elif invoke.get("error") and invoke.get("returncode") is None:
        status = "FAILED"
        reasons.append(str(invoke.get("error")))
    elif adapter_summary is not None and isinstance(adapter_summary.get("status"), str):
        status = str(adapter_summary["status"])
    elif int(invoke.get("returncode") if invoke.get("returncode") is not None else -1) == 0:
        status = "FAILED"
        reasons.append("adapter returned 0 but via3d_dc_summary.json is missing or invalid")
        if summary_error:
            reasons.append(f"summary parse error: {summary_error}")
    else:
        status = "FAILED"
        reasons.append(f"adapter exited with returncode={invoke.get('returncode')}")

    verified_live = status == "VERIFIED_LIVE_DC"
    summary_info: dict[str, Any] | None = None
    if adapter_summary is not None:
        dc_anchor = adapter_summary.get("dc_anchor") if isinstance(adapter_summary.get("dc_anchor"), Mapping) else {}
        cases = adapter_summary.get("cases") if isinstance(adapter_summary.get("cases"), list) else []
        first_case = cases[0] if cases and isinstance(cases[0], Mapping) else {}
        summary_info = {
            "status": adapter_summary.get("status"),
            "status_reason": adapter_summary.get("status_reason"),
            "run_id": adapter_summary.get("run_id"),
            "case_status": first_case.get("case_status"),
            "solved": first_case.get("solved"),
            "r_dc_mohm": _safe_float(dc_anchor.get("r_dc_mohm")),
            "raw_ohmic_loss_w": _safe_float(dc_anchor.get("raw_ohmic_loss_w")),
            "terminal_voltage_v": _safe_float(dc_anchor.get("terminal_voltage_v")),
            "path": str(summary_path),
        }
    receipt = {
        **base,
        "finished_at_utc": _utc_now(),
        "ok": bool(verified_live),
        "status": status,
        "executed": True,
        "launch_attempted": True,
        "solver_invoked": True,
        "verified_live": bool(verified_live),
        "reasons": reasons,
        "warnings": warnings,
        "timeout_s": timeout_s,
        "returncode": invoke.get("returncode"),
        "timed_out": bool(invoke.get("timed_out")),
        "elapsed_s": invoke.get("elapsed_s"),
        "invoke_error": invoke.get("error"),
        "stdout_tail": _coerce_text(invoke.get("stdout"))[-4000:],
        "stderr_tail": _coerce_text(invoke.get("stderr"))[-4000:],
        "memory": {**preflight_memory, "free_gib_after": memory_after.get("free_gib"), "memory_after": memory_after},
        "processes_after": processes_after,
        "adapter_summary": summary_info,
        "adapter_summary_path": str(summary_path) if summary_path.is_file() else None,
        "adapter_summary_error": summary_error,
        "failed": not verified_live,
        "artifacts_preserved": True,
    }
    receipt_name, receipt_error = _write_dc_receipt(out_path, receipt)
    receipt["receipt_file"] = receipt_name
    if receipt_error:
        receipt["warnings"] = list(receipt.get("warnings") or []) + [f"receipt write error: {receipt_error}"]
    return _json_safe(receipt)
