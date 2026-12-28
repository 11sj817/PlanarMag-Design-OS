"""Ansys Maxwell / PyAEDT adapter: interface probe, API check and UNVERIFIED model contract.

Status vocabulary (kept deliberately strict so an interface check is never mistaken for
a simulation result):

* ``INTERFACE_AVAILABLE`` – ``ansys.aedt.core`` is importable, ``ansysedt.exe`` exists and
  the installed PyAEDT API exposes the signatures required to build a minimal Maxwell 3D
  ``EddyCurrent`` model.  No AEDT session or solve was started by the probe.
* ``UNVERIFIED_LIVE`` – some live action was observed (for example a non-graphical AEDT
  session opened/closed, or a model was built) but **no** verified Maxwell solve exists.
  No field result, loss, convergence or accuracy may be claimed from this status.
* ``VERIFIED_LIVE`` – reserved for a real Maxwell 3D eddy-current solve that produced
  saved logs/settings/raw results AND passed recorded post-checks.  Nothing in this
  module performs or returns such a result in V0.1/V0.12.
* ``BLOCKED`` – PyAEDT, ``ansysedt.exe`` or a required API signature is unavailable.
* ``FAILED`` – an explicit live model-build attempt raised or returned a failure.

API baseline verified locally on 2026-12-28 against the installed monolithic package
``ansys.aedt.core`` 1.9.0 (distribution ``pyaedt`` 1.9.0; distribution
``ansys-aedt-core`` is not installed).  Signatures are checked dynamically with
``importlib``/``inspect`` at call time; if the names or signatures differ on another
machine, ``maxwell_eddy_current_available()`` returns ``False`` instead of assuming.
The minimal model is a single solid copper box coupon, NOT a PCB winding model, and is
NOT released for hardware (hardware remains ``NOT_RELEASED``).
"""

from __future__ import annotations

import ctypes
import importlib
import importlib.metadata
import importlib.util
import inspect
import json
import math
import os
import re
import sys
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_ANSYS_ROOTS = (
    r"D:\Ansys\ANSYS Inc",
    r"C:\Program Files\AnsysEM",
    r"C:\Program Files\Ansys Inc",
)

STATUS_INTERFACE_AVAILABLE = "INTERFACE_AVAILABLE"
STATUS_UNVERIFIED_LIVE = "UNVERIFIED_LIVE"
STATUS_VERIFIED_LIVE = "VERIFIED_LIVE"
STATUS_BLOCKED = "BLOCKED"
STATUS_FAILED = "FAILED"
PROBE_SCHEMA_VERSION = "maxwell_probe_v012"

API_BASELINE = (
    "PyAEDT 1.9.0 (pyaedt distribution 1.9.0; module ansys.aedt.core 1.9.0, "
    "monolithic layout on Windows/Python 3.13)"
)
HARDWARE_RELEASE_STATUS = "NOT_RELEASED"

EXISTING_LOCAL_EVIDENCE = (
    "Sibling project 100W LLC review contains a Maxwell 2026 R1 archive and a reopened-model "
    "report (磁件设计与验收.md, 参数交叉校验.json). That is prior project evidence, not a new "
    "PM-DOS live run and not reused as a PM-DOS simulation result."
)

# Signature requirements checked dynamically against the installed ansys.aedt.core.
_CORE_CLASSES = ("Maxwell3d", "Desktop", "Maxwell2d")
_SIGNATURE_CHECKS = (
    ("Maxwell3d", "__init__", ("project", "design", "solution_type", "version", "non_graphical", "new_desktop", "close_on_exit")),
    ("Desktop", "__init__", ("version", "non_graphical", "new_desktop", "close_on_exit")),
    ("Maxwell3d", "create_setup", ("name", "setup_type")),
    ("Maxwell3d", "assign_winding", ("assignment", "winding_type", "is_solid", "current", "name")),
    ("Maxwell3d", "assign_current_density_terminal", ("assignment", "current_density_name")),
    ("Maxwell3d", "assign_material", ("assignment", "material")),
    ("Maxwell3d", "analyze", ("setup", "blocking")),
    ("Maxwell3d", "save_project", ("file_name", "overwrite")),
    ("Maxwell3d", "release_desktop", ("close_projects", "close_desktop")),
)
_SUPPORT_CLASS_CHECKS = (
    ("Modeler3D", ("create_box", "create_region")),
    ("SetupMaxwell", ("add_eddy_current_sweep",)),
)
_SUPPORT_SIGNATURE_CHECKS = (
    ("Modeler3D", "create_box", ("origin", "sizes", "name", "material")),
    ("Modeler3D", "create_region", ("pad_value", "pad_type", "name")),
)
_SWEEP_SIGNATURE_CHECK = (
    "SetupMaxwell",
    "add_eddy_current_sweep",
    ("sweep_type", "start_frequency", "stop_frequency", "step_size", "units", "clear", "save_all_fields"),
)
_REQUIRED_EDDY_TEMPLATE_KEYS = ("Enabled", "MaximumPasses", "MinimumPasses", "PercentError", "Frequency")


# ---------------------------------------------------------------------------
# Environment helpers
# ---------------------------------------------------------------------------
def _norm_root(path: str) -> str:
    return os.path.normcase(os.path.normpath(path))


def _iter_ansys_roots() -> list[str]:
    roots: list[str] = list(DEFAULT_ANSYS_ROOTS)
    for key in sorted(os.environ):
        if key.startswith("ANSYSEM_ROOT") or key.startswith("AWP_ROOT") or key.startswith("ANSYSEMSV_ROOT"):
            value = os.environ.get(key)
            if value:
                roots.append(value)
    seen: set[str] = set()
    out: list[str] = []
    for root in roots:
        norm = _norm_root(root)
        if norm not in seen and os.path.isdir(root):
            seen.add(norm)
            out.append(root)
    return out


def _find_ansysedt() -> list[str]:
    """Return existing ``ansysedt.exe`` paths found under known roots (read-only, no launch)."""
    hits: dict[str, str] = {}
    for root in _iter_ansys_roots():
        direct = os.path.join(root, "ansysedt.exe")
        if os.path.isfile(direct):
            hits.setdefault(_norm_root(direct), direct)
        for dirpath, dirnames, filenames in os.walk(root):
            lower = {f.lower(): f for f in filenames}
            if "ansysedt.exe" in lower:
                candidate = os.path.join(dirpath, lower["ansysedt.exe"])
                hits.setdefault(_norm_root(candidate), candidate)
            # keep the walk shallow enough for routine probing
            if dirpath.count(os.sep) - root.count(os.sep) >= 4:
                dirnames[:] = []
    return sorted(hits.values(), key=_norm_root)


def _file_version_info(path: str) -> dict[str, str]:
    """Read PE file/product version strings with the Win32 version API (no subprocess, no launch)."""
    if os.name != "nt" or not os.path.isfile(path):
        return {}
    try:
        from ctypes import wintypes

        version_dll = ctypes.WinDLL("version", use_last_error=True)
        size = version_dll.GetFileVersionInfoSizeW
        size.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)]
        size.restype = wintypes.DWORD
        get_info = version_dll.GetFileVersionInfoW
        get_info.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
        get_info.restype = wintypes.BOOL
        query = version_dll.VerQueryValueW
        query.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.UINT)]
        query.restype = wintypes.BOOL

        length = size(str(path), None)
        if not length:
            return {}
        buffer = ctypes.create_string_buffer(length)
        if not get_info(str(path), 0, length, buffer):
            return {}
        pointer = ctypes.c_void_p()
        value_len = wintypes.UINT()
        if not query(buffer, "\\", ctypes.byref(pointer), ctypes.byref(value_len)):
            return {}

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

        info = ctypes.cast(pointer, ctypes.POINTER(_VS_FIXEDFILEINFO)).contents
        file_version = (
            f"{info.dwFileVersionMS >> 16}.{info.dwFileVersionMS & 0xFFFF}."
            f"{info.dwFileVersionLS >> 16}.{info.dwFileVersionLS & 0xFFFF}"
        )
        product_version = (
            f"{info.dwProductVersionMS >> 16}.{info.dwProductVersionMS & 0xFFFF}."
            f"{info.dwProductVersionLS >> 16}.{info.dwProductVersionLS & 0xFFFF}"
        )
        return {"file_version": file_version, "product_version": product_version}
    except Exception:
        return {}


def _distribution_version(name: str) -> str | None:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None
    except Exception:
        return None


def _import_aedt_core() -> dict[str, Any]:
    """Import ``ansys.aedt.core`` locally (no AEDT process is started) and report versions."""
    info: dict[str, Any] = {
        "importable": False,
        "module": None,
        "version": None,
        "module_file": None,
        "error": None,
        "pyaedt_distribution_version": _distribution_version("pyaedt"),
        "ansys_aedt_core_distribution_version": _distribution_version("ansys-aedt-core"),
        "pyaedt_module_importable": False,
    }
    try:
        info["pyaedt_module_importable"] = importlib.util.find_spec("pyaedt") is not None
    except (ImportError, ValueError, ModuleNotFoundError):
        info["pyaedt_module_importable"] = False
    try:
        import ansys.aedt.core as aedt  # type: ignore

        info["importable"] = True
        info["module"] = aedt
        info["version"] = getattr(aedt, "__version__", None)
        info["module_file"] = getattr(aedt, "__file__", None)
    except Exception as exc:  # pragma: no cover - depends on host environment
        info["error"] = repr(exc)
    return info


def _detected_aedt_versions() -> dict[str, Any]:
    """Ask PyAEDT which AEDT versions it sees via env/install inspection (no process launch)."""
    out: dict[str, Any] = {"installed_versions": {}, "latest_version": None, "error": None}
    try:
        from ansys.aedt.core.internal.aedt_versions import AedtVersions  # type: ignore

        versions = AedtVersions()
        installed = dict(versions.installed_versions)
        out["installed_versions"] = {str(k): str(v) for k, v in installed.items()}
        out["latest_version"] = versions.latest_version
    except Exception as exc:
        out["error"] = repr(exc)
    return out


# ---------------------------------------------------------------------------
# Dynamic API check
# ---------------------------------------------------------------------------
def _signature_parameters(obj: Any) -> tuple[set[str] | None, str | None]:
    try:
        return set(inspect.signature(obj).parameters.keys()), None
    except (TypeError, ValueError) as exc:
        return None, repr(exc)


def _empty_api_result(reason: str, core_version: str | None = None) -> dict[str, Any]:
    return {
        "available": False,
        "sweep_api_available": False,
        "core_version": core_version,
        "api_baseline": API_BASELINE,
        "api_checked_dynamically": True,
        "classes": {},
        "support_classes": {},
        "signatures": {},
        "support_signatures": {},
        "setup_template": {"ok": False, "missing_keys": list(_REQUIRED_EDDY_TEMPLATE_KEYS)},
        "sweep_signature": {"ok": False},
        "missing": [reason],
        "reason": reason,
        "solve_executed": False,
    }


def _evaluate_eddy_current_api(aedt_module: Any, core_version: str | None = None) -> dict[str, Any]:
    """Inspect an already imported ``ansys.aedt.core``-like module for the required API surface."""
    missing: list[str] = []
    classes: dict[str, bool] = {}
    for name in _CORE_CLASSES:
        present = callable(getattr(aedt_module, name, None))
        classes[name] = present
        if not present and name != "Maxwell2d":
            missing.append(f"class {name} missing")

    signatures: dict[str, dict[str, Any]] = {}
    for cls_name, method_name, required in _SIGNATURE_CHECKS:
        key = f"{cls_name}.{method_name}"
        cls = getattr(aedt_module, cls_name, None)
        if not callable(cls):
            signatures[key] = {"ok": False, "error": f"class {cls_name} missing"}
            if cls_name != "Maxwell2d":
                missing.append(key)
            continue
        target = getattr(cls, method_name, None)
        if not callable(target):
            signatures[key] = {"ok": False, "error": f"method {method_name} missing"}
            missing.append(key)
            continue
        params, err = _signature_parameters(target)
        if params is None:
            signatures[key] = {"ok": False, "error": err}
            missing.append(key)
            continue
        missing_params = [p for p in required if p not in params]
        signatures[key] = {
            "ok": not missing_params,
            "required_parameters": list(required),
            "missing_parameters": missing_params,
        }
        if missing_params:
            missing.append(f"{key} missing parameters {missing_params}")

    support_classes: dict[str, bool] = {}
    support_signatures: dict[str, dict[str, Any]] = {}
    sweep_signature: dict[str, Any] = {"ok": False, "error": "not checked"}
    template_check: dict[str, Any] = {"ok": False, "missing_keys": list(_REQUIRED_EDDY_TEMPLATE_KEYS)}

    # These support classes live in submodules of ansys.aedt.core.  They are imported
    # independently because a fake/incomplete module passed in unit tests need not expose them.
    support_objects: dict[str, Any] = {}
    for mod_name, cls_name in (
        ("ansys.aedt.core.modeler.modeler_3d", "Modeler3D"),
        ("ansys.aedt.core.modules.solve_setup", "SetupMaxwell"),
    ):
        try:
            module = importlib.import_module(mod_name)
            obj = getattr(module, cls_name, None)
        except Exception as exc:
            obj = None
            support_classes[cls_name] = False
            missing.append(f"{cls_name} import failed: {exc!r}")
            continue
        support_objects[cls_name] = obj
        support_classes[cls_name] = callable(obj)
        if not callable(obj):
            missing.append(f"support class {cls_name} missing")

    for cls_name, methods in _SUPPORT_CLASS_CHECKS:
        obj = support_objects.get(cls_name)
        for method_name in methods:
            key = f"{cls_name}.{method_name}"
            if not callable(obj) or not callable(getattr(obj, method_name, None)):
                if cls_name != "SetupMaxwell":  # sweep is optional for minimal model build
                    missing.append(key)
                continue

    for cls_name, method_name, required in _SUPPORT_SIGNATURE_CHECKS:
        key = f"{cls_name}.{method_name}"
        obj = support_objects.get(cls_name)
        target = getattr(obj, method_name, None) if callable(obj) else None
        if not callable(target):
            support_signatures[key] = {"ok": False, "error": "missing"}
            missing.append(key)
            continue
        params, err = _signature_parameters(target)
        if params is None:
            support_signatures[key] = {"ok": False, "error": err}
            missing.append(key)
            continue
        missing_params = [p for p in required if p not in params]
        support_signatures[key] = {
            "ok": not missing_params,
            "required_parameters": list(required),
            "missing_parameters": missing_params,
        }
        if missing_params:
            missing.append(f"{key} missing parameters {missing_params}")

    s_cls_name, s_method_name, s_required = _SWEEP_SIGNATURE_CHECK
    s_obj = support_objects.get(s_cls_name)
    s_target = getattr(s_obj, s_method_name, None) if callable(s_obj) else None
    if callable(s_target):
        s_params, s_err = _signature_parameters(s_target)
        if s_params is None:
            sweep_signature = {"ok": False, "error": s_err}
        else:
            s_missing = [p for p in s_required if p not in s_params]
            sweep_signature = {
                "ok": not s_missing,
                "required_parameters": list(s_required),
                "missing_parameters": s_missing,
            }
    else:
        sweep_signature = {"ok": False, "error": f"{s_cls_name}.{s_method_name} missing"}

    try:
        templates = importlib.import_module("ansys.aedt.core.modules.setup_templates")
        eddy_template = getattr(templates, "EddyCurrent", None)
        if isinstance(eddy_template, dict):
            missing_keys = [k for k in _REQUIRED_EDDY_TEMPLATE_KEYS if k not in eddy_template]
            template_check = {
                "ok": not missing_keys,
                "required_keys": list(_REQUIRED_EDDY_TEMPLATE_KEYS),
                "missing_keys": missing_keys,
            }
            if missing_keys:
                missing.append(f"EddyCurrent setup template missing keys {missing_keys}")
        else:
            template_check = {"ok": False, "error": "EddyCurrent template not found"}
            missing.append("EddyCurrent setup template not found")
    except Exception as exc:
        template_check = {"ok": False, "error": repr(exc)}
        missing.append(f"EddyCurrent setup template import failed: {exc!r}")

    available = not missing and all(v for k, v in classes.items() if k != "Maxwell2d")
    return {
        "available": bool(available),
        "sweep_api_available": bool(sweep_signature.get("ok")),
        "core_version": core_version,
        "api_baseline": API_BASELINE,
        "api_checked_dynamically": True,
        "classes": classes,
        "support_classes": support_classes,
        "signatures": signatures,
        "support_signatures": support_signatures,
        "setup_template": template_check,
        "sweep_signature": sweep_signature,
        "missing": missing,
        "reason": "ok" if available else "; ".join(missing),
        "solve_executed": False,
    }


def check_eddy_current_api(aedt_module: Any | None = None) -> dict[str, Any]:
    """Return a structured dynamic check of the installed Maxwell 3D EddyCurrent API.

    ``aedt_module`` is only for offline tests; in normal use the installed
    ``ansys.aedt.core`` module is imported locally without launching AEDT.
    """
    if aedt_module is None:
        info = _import_aedt_core()
        if not info.get("importable"):
            return _empty_api_result(
                f"ansys.aedt.core not importable: {info.get('error')}",
                core_version=None,
            )
        return _evaluate_eddy_current_api(info["module"], core_version=info.get("version"))
    return _evaluate_eddy_current_api(aedt_module, core_version=getattr(aedt_module, "__version__", None))


def maxwell_eddy_current_available() -> bool:
    """True only when the local PyAEDT exposes the checked Maxwell 3D eddy-current API."""
    return bool(check_eddy_current_api().get("available"))


# ---------------------------------------------------------------------------
# Live session (deep) probe — never calls analyze()
# ---------------------------------------------------------------------------
def _run_live_desktop_probe(version: str | None = None) -> dict[str, Any]:
    """Open and close a minimal non-graphical AEDT Desktop session (no project, no solve).

    This is the only function in the probe path that starts ``ansysedt.exe``.  It is
    called only when ``probe_maxwell(deep=True)`` and the local interface checks pass.
    Unit tests always mock this function; never call it from tests.
    """
    out: dict[str, Any] = {
        "attempted": True,
        "non_graphical": True,
        "session_opened": False,
        "closed_cleanly": False,
        "aedt_version_id": None,
        "aedt_process_id": None,
        "aedt_install_dir": None,
        "close_on_exit": True,
        "started_at_utc": datetime.now(timezone.utc).isoformat(),
        "elapsed_s": None,
        "error": None,
        "close_error": None,
    }
    t0 = time.monotonic()
    desktop = None
    try:
        from ansys.aedt.core import Desktop  # type: ignore

        desktop = Desktop(
            version=version,
            non_graphical=True,
            new_desktop=True,
            close_on_exit=True,
        )
        out["session_opened"] = True
        out["aedt_version_id"] = str(getattr(desktop, "aedt_version_id", None))
        out["aedt_process_id"] = getattr(desktop, "aedt_process_id", None)
        install_dir = getattr(desktop, "aedt_install_dir", None)
        out["aedt_install_dir"] = str(install_dir) if install_dir is not None else None
    except Exception as exc:
        out["error"] = repr(exc)
    finally:
        if desktop is not None:
            try:
                out["closed_cleanly"] = bool(desktop.close_desktop())
            except Exception as exc:  # pragma: no cover - depends on live AEDT
                out["close_error"] = repr(exc)
        out["elapsed_s"] = round(time.monotonic() - t0, 3)
    return out


# ---------------------------------------------------------------------------
# Status classification
# ---------------------------------------------------------------------------
def classify_maxwell_status(
    *,
    interface_available: bool,
    live_session_opened: bool = False,
    live_solve_completed: bool = False,
    postchecks_passed: bool = False,
    evidence_saved: bool = False,
) -> str:
    """Pure status rule table.  VERIFIED_LIVE requires every live + evidence condition."""
    if interface_available and live_solve_completed and postchecks_passed and evidence_saved:
        return STATUS_VERIFIED_LIVE
    if live_session_opened or live_solve_completed:
        return STATUS_UNVERIFIED_LIVE
    if interface_available:
        return STATUS_INTERFACE_AVAILABLE
    return STATUS_BLOCKED


def _legacy_status(status: str) -> str:
    if status == STATUS_INTERFACE_AVAILABLE:
        return "INTERFACE_AVAILABLE_NOT_EXECUTED"
    if status == STATUS_UNVERIFIED_LIVE:
        return "UNVERIFIED_LIVE_SESSION_ONLY"
    if status == STATUS_VERIFIED_LIVE:
        return "VERIFIED_LIVE"
    return "BLOCKED"


# ---------------------------------------------------------------------------
# Probe
# ---------------------------------------------------------------------------
def probe_maxwell(deep: bool = False) -> dict[str, Any]:
    """Probe local PyAEDT / ansysedt.exe and (optionally) a bounded non-graphical session.

    ``deep=False`` (default) is local-only: it imports ``ansys.aedt.core`` (no AEDT
    process), scans install roots, reads the ``ansysedt.exe`` PE version and dynamically
    checks the API signatures.  ``deep=True`` additionally opens and immediately closes
    a non-graphical ``Desktop`` session when the interface check passes; it creates no
    project, builds no model and **never** calls ``analyze``.  This function never returns
    ``VERIFIED_LIVE``.
    """
    exe_paths = _find_ansysedt()
    exe_info: dict[str, Any] | None = None
    if exe_paths:
        exe = exe_paths[0]
        version_info = _file_version_info(exe)
        product_version = version_info.get("product_version")
        major_minor = ".".join(product_version.split(".")[:2]) if product_version else None
        exe_info = {
            "path": exe,
            "exists": os.path.isfile(exe),
            "file_version": version_info.get("file_version"),
            "product_version": product_version,
            "aedt_version_major_minor": major_minor,
        }

    core_info = _import_aedt_core()
    if core_info.get("importable"):
        api = _evaluate_eddy_current_api(core_info["module"], core_version=core_info.get("version"))
    else:
        api = _empty_api_result(
            f"ansys.aedt.core not importable: {core_info.get('error')}",
            core_version=None,
        )

    interface_available = bool(exe_paths and core_info.get("importable") and api.get("available"))
    module = core_info.get("module") if core_info.get("importable") else None
    maxwell2d_present = bool(callable(getattr(module, "Maxwell2d", None))) if module is not None else False

    live_session: dict[str, Any] | None = None
    live_session_attempted = False
    session_opened = False
    if deep and interface_available:
        live_session_attempted = True
        preferred_version = exe_info.get("aedt_version_major_minor") if exe_info else None
        live_session = _run_live_desktop_probe(version=preferred_version)
        session_opened = bool(live_session.get("session_opened"))

    status = classify_maxwell_status(
        interface_available=interface_available,
        live_session_opened=session_opened,
        live_solve_completed=False,
        postchecks_passed=False,
        evidence_saved=False,
    )
    if not deep or not interface_available:
        live_status = "NOT_EXECUTED"
    elif session_opened:
        live_status = "SESSION_PROBE_ONLY_NO_SOLVE"
    else:
        live_status = "SESSION_PROBE_FAILED"

    if status == STATUS_UNVERIFIED_LIVE:
        summary = (
            "Interface check passed and a minimal non-graphical AEDT session "
            f"({(live_session or {}).get('aedt_version_id') or 'unknown version'}) was opened; "
            "no project was created, no model was built and NO Maxwell solve was executed. "
            "Status is UNVERIFIED_LIVE (session-level evidence only); no Maxwell result is claimed."
        )
    elif status == STATUS_INTERFACE_AVAILABLE:
        extra = ""
        if deep and live_session_attempted and live_session and live_session.get("error"):
            extra = f" Deep session probe failed: {live_session['error']}."
        summary = (
            f"PyAEDT {core_info.get('version')} is importable, ansysedt.exe exists and the "
            "Maxwell3d EddyCurrent API checks passed. No live AEDT session or solve was "
            f"executed in this probe; no Maxwell result is claimed.{extra}"
        )
    else:
        reasons: list[str] = []
        if not exe_paths:
            reasons.append("ansysedt.exe not found")
        if not core_info.get("importable"):
            reasons.append(f"ansys.aedt.core not importable: {core_info.get('error')}")
        elif not api.get("available"):
            reasons.append(f"eddy-current API check failed: {api.get('reason')}")
        summary = "PyAEDT import, ansysedt.exe or required Maxwell3d EddyCurrent API unavailable; Maxwell automation blocked: " + "; ".join(reasons)

    probe: dict[str, Any] = {
        "schema_version": PROBE_SCHEMA_VERSION,
        "probe_timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "capability": "M08_Maxwell3D",
        "status": status,
        "status_legacy": _legacy_status(status),
        "interface_status": STATUS_INTERFACE_AVAILABLE if interface_available else STATUS_BLOCKED,
        "live_status": live_status,
        "deep": bool(deep),
        "live_solve_executed": False,
        "verified_live": False,
        "live_session_attempted": live_session_attempted,
        "live_session": live_session,
        "live_solve_note": (
            "No Maxwell solve (analyze) was executed by this probe. A session/open check is not a "
            "solver result; VERIFIED_LIVE requires a completed solve with saved logs, settings, "
            "raw results and passing post-checks."
        ),
        "hardware_release_status": HARDWARE_RELEASE_STATUS,
        "automation_mode": "PyAEDT (ansys.aedt.core) interface probe only",
        "python": {
            "executable": sys.executable,
            "version": sys.version,
            "version_info": list(sys.version_info[:3]),
        },
        "ansysedt_paths": exe_paths,
        "ansysedt": exe_info,
        "ansys_aedt_core_importable": bool(core_info.get("importable")),
        "ansys_aedt_core_version": core_info.get("version"),
        "ansys_aedt_core_file": core_info.get("module_file"),
        "ansys_aedt_core_import_error": core_info.get("error"),
        "pyaedt_distribution_version": core_info.get("pyaedt_distribution_version"),
        "ansys_aedt_core_distribution_version": core_info.get("ansys_aedt_core_distribution_version"),
        "pyaedt_module_importable": bool(core_info.get("pyaedt_module_importable")),
        "has_Desktop": bool(callable(getattr(module, "Desktop", None))) if module is not None else False,
        "has_Maxwell3d": bool(callable(getattr(module, "Maxwell3d", None))) if module is not None else False,
        "has_Maxwell2d": maxwell2d_present,
        "maxwell_eddy_current_available": bool(interface_available),
        "eddy_current_api": api,
        "eddy_current_api_baseline": API_BASELINE,
        "pyaedt_detected_aedt_versions": _detected_aedt_versions() if core_info.get("importable") else None,
        "summary": summary,
        "existing_local_evidence": EXISTING_LOCAL_EVIDENCE,
    }
    # Ensure the probe payload itself is JSON-serializable (no module objects).
    json.dumps(probe)
    return probe


def probe_maxwell_environment() -> dict[str, Any]:
    """Backward-compatible V0.1 wrapper around :func:`probe_maxwell` (deep=False).

    Keeps the legacy keys/status strings consumed by ``scripts/run_capability_checks.py``
    and ``scripts/build_report.py`` (``INTERFACE_AVAILABLE_NOT_EXECUTED`` / ``BLOCKED``).
    """
    probe = probe_maxwell(deep=False)
    legacy: dict[str, Any] = {
        "capability": "M08_Maxwell3D",
        "status": probe["status_legacy"],
        "live_solve_executed": False,
        "automation_mode": "PyAEDT (ansys.aedt.core) interface probe only",
        "ansysedt_paths": probe["ansysedt_paths"],
        "ansysedt": probe["ansysedt"],
        "ansys_aedt_core_importable": probe["ansys_aedt_core_importable"],
        "ansys_aedt_core_version": probe["ansys_aedt_core_version"],
        "has_Desktop": probe["has_Desktop"],
        "has_Maxwell3d": probe["has_Maxwell3d"],
        "has_Maxwell2d": probe["has_Maxwell2d"],
        "pyaedt_distribution_version": probe["pyaedt_distribution_version"],
        "summary": probe["summary"],
        "existing_local_evidence": probe["existing_local_evidence"],
        # Additive fields (compatible extension of the V0.1 report structure)
        "canonical_status": probe["status"],
        "interface_status": probe["interface_status"],
        "live_status": probe["live_status"],
        "verified_live": False,
        "maxwell_eddy_current_available": probe["maxwell_eddy_current_available"],
        "eddy_current_api": probe["eddy_current_api"],
        "schema_version": probe["schema_version"],
        "probe_timestamp_utc": probe["probe_timestamp_utc"],
    }
    if probe["status"] != STATUS_INTERFACE_AVAILABLE:
        legacy["import_error"] = probe.get("ansys_aedt_core_import_error")
        if not probe["ansysedt_paths"]:
            legacy["status"] = "BLOCKED"
    return legacy


# ---------------------------------------------------------------------------
# Minimal 3D eddy-current model configuration (contract only; never auto-solved)
# ---------------------------------------------------------------------------
_VERSION_RE = re.compile(r"^\d{4}\.\d$")


def _require_nonempty_str(name: str, value: Any) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string, got {value!r}")


def _require_real(name: str, value: Any, *, allow_zero: bool = True) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite real number, got {value!r}")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{name} must be finite, got {value!r}")
    if not allow_zero and number == 0.0:
        raise ValueError(f"{name} must be non-zero")
    return number


def _require_int(name: str, value: Any, *, minimum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer, got {value!r}")
    if value < minimum:
        raise ValueError(f"{name} must be >= {minimum}, got {value}")
    return value


def _require_vec3(name: str, value: Any, *, positive: bool) -> tuple[float, float, float]:
    if not isinstance(value, (tuple, list)) or len(value) != 3:
        raise ValueError(f"{name} must be a 3-element sequence, got {value!r}")
    out = []
    for i, item in enumerate(value):
        number = _require_real(f"{name}[{i}]", item, allow_zero=not positive)
        if positive and number <= 0.0:
            raise ValueError(f"{name}[{i}] must be > 0, got {number}")
        out.append(number)
    return (out[0], out[1], out[2])


def _hz_to_aedt_string(freq_hz: float) -> str:
    """Format a positive frequency in Hz as an AEDT unit string (e.g. 100kHz)."""
    for scale, unit in ((1e9, "GHz"), (1e6, "MHz"), (1e3, "kHz"), (1.0, "Hz")):
        if freq_hz >= scale:
            return f"{freq_hz / scale:.12g}{unit}"
    return f"{freq_hz:.12g}Hz"  # pragma: no cover - validation forbids <= 0


@dataclass(frozen=True)
class EddyCurrentModelConfig:
    """Parameters for a minimal single-box Maxwell 3D EddyCurrent coupon model.

    All dimensions are SI metres, current in amperes, frequency in hertz.  Validation is
    intentionally strict; this is a coupon scaffold, not a PCB transformer model.
    """

    project_name: str = "pmdos_maxwell_via_scaffold"
    design_name: str = "via_coupon_AC"
    solution_type: str = "EddyCurrent"
    aedt_version: str | None = None
    conductor_name: str = "copper_coupon"
    conductor_material: str = "copper"
    conductor_origin_m: tuple[float, float, float] = (0.0, 0.0, 0.0)
    conductor_size_m: tuple[float, float, float] = (6.0e-3, 3.0e-3, 35.0e-6)
    region_padding_percent: float = 50.0
    winding_name: str = "Winding1"
    winding_type: str = "Current"
    current_a: float = 1.0
    frequency_hz: float = 100.0e3
    setup_name: str = "Setup_EddyCurrent"
    maximum_passes: int = 12
    minimum_passes: int = 1
    percent_error: float = 1.0
    sweep_enabled: bool = False
    sweep_start_hz: float | None = None
    sweep_stop_hz: float | None = None
    sweep_step_hz: float | None = None
    non_graphical: bool = True
    model_scope: str = "minimal_single_copper_box_coupon_NOT_A_PCB_MODEL"

    def __post_init__(self) -> None:
        _require_nonempty_str("project_name", self.project_name)
        _require_nonempty_str("design_name", self.design_name)
        if self.solution_type != "EddyCurrent":
            raise ValueError(f"solution_type must be 'EddyCurrent' for this scaffold, got {self.solution_type!r}")
        if self.aedt_version is not None:
            if not isinstance(self.aedt_version, str) or not _VERSION_RE.match(self.aedt_version):
                raise ValueError(f"aedt_version must look like '2026.1' or be None, got {self.aedt_version!r}")
        _require_nonempty_str("conductor_name", self.conductor_name)
        _require_nonempty_str("conductor_material", self.conductor_material)
        _require_nonempty_str("winding_name", self.winding_name)
        _require_nonempty_str("setup_name", self.setup_name)
        if self.conductor_name == "Region":
            raise ValueError("conductor_name must not collide with the air region name 'Region'")
        if self.winding_type != "Current":
            raise ValueError(f"winding_type must be 'Current' for the minimal scaffold, got {self.winding_type!r}")

        origin = _require_vec3("conductor_origin_m", self.conductor_origin_m, positive=False)
        size = _require_vec3("conductor_size_m", self.conductor_size_m, positive=True)
        object.__setattr__(self, "conductor_origin_m", origin)
        object.__setattr__(self, "conductor_size_m", size)

        padding = _require_real("region_padding_percent", self.region_padding_percent, allow_zero=False)
        if padding <= 0.0 or padding > 1000.0:
            raise ValueError(f"region_padding_percent must be in (0, 1000], got {padding}")

        current = _require_real("current_a", self.current_a, allow_zero=False)
        object.__setattr__(self, "current_a", current)

        frequency = _require_real("frequency_hz", self.frequency_hz, allow_zero=False)
        if frequency <= 0.0:
            raise ValueError(f"frequency_hz must be > 0, got {frequency}")
        object.__setattr__(self, "frequency_hz", frequency)

        max_passes = _require_int("maximum_passes", self.maximum_passes, minimum=1)
        min_passes = _require_int("minimum_passes", self.minimum_passes, minimum=1)
        if min_passes > max_passes:
            raise ValueError(f"minimum_passes ({min_passes}) must be <= maximum_passes ({max_passes})")

        pct = _require_real("percent_error", self.percent_error, allow_zero=False)
        if pct <= 0.0 or pct > 50.0:
            raise ValueError(f"percent_error must be in (0, 50], got {pct}")
        object.__setattr__(self, "percent_error", pct)

        if not isinstance(self.sweep_enabled, bool):
            raise ValueError(f"sweep_enabled must be a bool, got {self.sweep_enabled!r}")
        if not isinstance(self.non_graphical, bool) or self.non_graphical is not True:
            raise ValueError("non_graphical must be True; interactive/GUI AEDT runs are not supported")
        if not isinstance(self.model_scope, str) or not self.model_scope.strip():
            raise ValueError("model_scope must be a non-empty string")

        if self.sweep_enabled:
            if self.sweep_start_hz is None or self.sweep_stop_hz is None or self.sweep_step_hz is None:
                raise ValueError("sweep_start_hz, sweep_stop_hz and sweep_step_hz are required when sweep_enabled=True")
            start = _require_real("sweep_start_hz", self.sweep_start_hz, allow_zero=False)
            stop = _require_real("sweep_stop_hz", self.sweep_stop_hz, allow_zero=False)
            step = _require_real("sweep_step_hz", self.sweep_step_hz, allow_zero=False)
            if start <= 0.0 or stop <= 0.0 or step <= 0.0:
                raise ValueError("sweep_start_hz, sweep_stop_hz and sweep_step_hz must all be > 0")
            if not start < stop:
                raise ValueError(f"sweep_start_hz ({start}) must be < sweep_stop_hz ({stop})")
            if step > (stop - start):
                raise ValueError(f"sweep_step_hz ({step}) must be <= sweep_stop_hz - sweep_start_hz ({stop - start})")
            object.__setattr__(self, "sweep_start_hz", start)
            object.__setattr__(self, "sweep_stop_hz", stop)
            object.__setattr__(self, "sweep_step_hz", step)
        else:
            for field_name in ("sweep_start_hz", "sweep_stop_hz", "sweep_step_hz"):
                value = getattr(self, field_name)
                if value is not None:
                    _require_real(field_name, value, allow_zero=False)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["conductor_origin_m"] = list(self.conductor_origin_m)
        data["conductor_size_m"] = list(self.conductor_size_m)
        return data


def minimal_eddy_current_config(**overrides: Any) -> EddyCurrentModelConfig:
    """Build a validated minimal 3D eddy-current config; unknown keys raise ``TypeError``."""
    return EddyCurrentModelConfig(**overrides)


def eddy_current_api_plan(
    config: EddyCurrentModelConfig | None = None,
    *,
    project_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Return the config-only PyAEDT call plan for the minimal 3D EddyCurrent model.

    The returned dictionary is never a solver result: ``executed`` is always ``False``,
    ``analyze`` is listed only under ``solve_call`` with ``executed: False``, and the
    call names/kwargs follow the dynamically checked PyAEDT 1.9.0 signatures.
    """
    cfg = config if config is not None else minimal_eddy_current_config()
    if not isinstance(cfg, EddyCurrentModelConfig):
        raise TypeError("config must be an EddyCurrentModelConfig instance or None")
    if project_dir is None:
        project_file = f"<project_dir>/{cfg.project_name}.aedt"
    else:
        project_file = str(Path(project_dir) / f"{cfg.project_name}.aedt")

    build_calls: list[dict[str, Any]] = [
        {
            "order": 1,
            "target": "ansys.aedt.core.Maxwell3d",
            "kwargs": {
                "project": cfg.project_name,
                "design": cfg.design_name,
                "solution_type": cfg.solution_type,
                "version": cfg.aedt_version,
                "non_graphical": True,
                "new_desktop": True,
                "close_on_exit": True,
            },
        },
        {
            "order": 2,
            "target": "m3d.modeler.create_box",
            "kwargs": {
                "origin": list(cfg.conductor_origin_m),
                "sizes": list(cfg.conductor_size_m),
                "name": cfg.conductor_name,
                "material": cfg.conductor_material,
            },
        },
        {
            "order": 3,
            "target": "m3d.modeler.create_region",
            "kwargs": {"pad_value": cfg.region_padding_percent, "pad_type": "Percentage Offset", "name": "Region"},
        },
        {
            "order": 4,
            "target": "m3d.assign_winding",
            "kwargs": {
                "assignment": [cfg.conductor_name],
                "winding_type": cfg.winding_type,
                "is_solid": True,
                "current": cfg.current_a,
                "name": cfg.winding_name,
            },
        },
        {
            "order": 5,
            "target": "m3d.create_setup",
            "kwargs": {
                "name": cfg.setup_name,
                "setup_type": "EddyCurrent",
                "MaximumPasses": cfg.maximum_passes,
                "MinimumPasses": cfg.minimum_passes,
                "PercentError": cfg.percent_error,
                "Frequency": _hz_to_aedt_string(cfg.frequency_hz),
            },
        },
    ]

    sweep_call: dict[str, Any] | None = None
    if cfg.sweep_enabled:
        sweep_call = {
            "target": "setup.add_eddy_current_sweep",
            "kwargs": {
                "sweep_type": "LinearStep",
                "start_frequency": cfg.sweep_start_hz,
                "stop_frequency": cfg.sweep_stop_hz,
                "step_size": cfg.sweep_step_hz,
                "units": "Hz",
                "clear": True,
                "save_all_fields": True,
            },
            "executed": False,
        }

    build_calls.extend(
        [
            {
                "order": 6,
                "target": "m3d.save_project",
                "kwargs": {"file_name": project_file, "overwrite": True},
            },
            {
                "order": 7,
                "target": "m3d.release_desktop",
                "kwargs": {"close_projects": True, "close_desktop": True},
                "always_in_finally": True,
            },
        ]
    )

    return {
        "schema_version": PROBE_SCHEMA_VERSION,
        "unverified_scaffold": True,
        "executed": False,
        "is_solver_result": False,
        "hardware_release_status": HARDWARE_RELEASE_STATUS,
        "solver": "Ansys Maxwell 3D EddyCurrent",
        "api_baseline": API_BASELINE,
        "api_checked_dynamically": True,
        "config": cfg.to_dict(),
        "project_file": project_file,
        "model_build_calls": build_calls,
        "sweep_call": sweep_call,
        "solve_call": {
            "target": "m3d.analyze",
            "kwargs": {"setup": cfg.setup_name, "blocking": True},
            "executed": False,
            "requires_explicit_live_opt_in": True,
            "note": (
                "NOT called by eddy_current_api_plan or build_eddy_current_model. A real solve needs a "
                "separate validated runbook, saved logs/settings/raw results and passing post-checks; "
                "only then could status become VERIFIED_LIVE."
            ),
        },
        "post_checks_required_for_verified_live": [
            "solver exit status and convergence log saved",
            "mesh convergence across at least two refinement levels",
            "terminal current / power balance post-check",
            "saved project, settings snapshot, raw field/result export with hashes and timestamps",
            "geometry/material/operating-point versions recorded",
        ],
        "limitations": [
            "Minimal single solid copper box coupon only: NOT a PCB stackup, via barrel, winding or transformer model.",
            "Excitation/model validity has NOT been validated by a real solve; API signatures only.",
            "Any built model is UNVERIFIED_LIVE at most; hardware remains NOT_RELEASED.",
        ],
    }


def build_eddy_current_model(
    config: EddyCurrentModelConfig | None,
    project_dir: str | Path,
    *,
    aedt_module: Any | None = None,
) -> dict[str, Any]:
    """Explicitly build and save the minimal model in a non-graphical AEDT session.

    This function **never calls** ``analyze``.  It is not invoked by ``probe_maxwell`` or
    by importing the scaffold; unit tests drive it only with a fake module.  On success
    it returns ``status='UNVERIFIED_LIVE'`` (model built, no solve, no result).
    """
    cfg = config if config is not None else minimal_eddy_current_config()
    if not isinstance(cfg, EddyCurrentModelConfig):
        raise TypeError("config must be an EddyCurrentModelConfig instance")

    base: dict[str, Any] = {
        "status": STATUS_BLOCKED,
        "built": False,
        "project_saved": False,
        "solve_executed": False,
        "verified_live": False,
        "hardware_release_status": HARDWARE_RELEASE_STATUS,
        "project_file": None,
        "settings": cfg.to_dict(),
        "calls": [],
        "error": None,
        "note": "Model construction only. analyze() is NOT called; no Maxwell result exists.",
    }
    if aedt_module is None:
        info = _import_aedt_core()
        if not info.get("importable"):
            base["error"] = f"ansys.aedt.core not importable: {info.get('error')}"
            return base
        aedt_module = info["module"]

    project_path = Path(project_dir)
    project_file = str(project_path / f"{cfg.project_name}.aedt")
    base["project_file"] = project_file
    calls: list[dict[str, Any]] = []
    m3d: Any = None
    error: str | None = None
    project_saved = False
    try:
        project_path.mkdir(parents=True, exist_ok=True)
        init_kwargs = {
            "project": cfg.project_name,
            "design": cfg.design_name,
            "solution_type": cfg.solution_type,
            "version": cfg.aedt_version,
            "non_graphical": True,
            "new_desktop": True,
            "close_on_exit": True,
        }
        m3d = aedt_module.Maxwell3d(**init_kwargs)
        calls.append({"target": "ansys.aedt.core.Maxwell3d", "kwargs": init_kwargs})

        box_kwargs = {
            "origin": list(cfg.conductor_origin_m),
            "sizes": list(cfg.conductor_size_m),
            "name": cfg.conductor_name,
            "material": cfg.conductor_material,
        }
        box = m3d.modeler.create_box(**box_kwargs)
        calls.append({"target": "m3d.modeler.create_box", "kwargs": box_kwargs})
        if not box:
            raise RuntimeError("modeler.create_box returned a falsy result")

        region_kwargs = {"pad_value": cfg.region_padding_percent, "pad_type": "Percentage Offset", "name": "Region"}
        region = m3d.modeler.create_region(**region_kwargs)
        calls.append({"target": "m3d.modeler.create_region", "kwargs": region_kwargs})
        if not region:
            raise RuntimeError("modeler.create_region returned a falsy result")

        winding_kwargs = {
            "assignment": [cfg.conductor_name],
            "winding_type": cfg.winding_type,
            "is_solid": True,
            "current": cfg.current_a,
            "name": cfg.winding_name,
        }
        winding = m3d.assign_winding(**winding_kwargs)
        calls.append({"target": "m3d.assign_winding", "kwargs": winding_kwargs})
        if not winding:
            raise RuntimeError("assign_winding returned a falsy result")

        setup_kwargs = {
            "name": cfg.setup_name,
            "setup_type": "EddyCurrent",
            "MaximumPasses": cfg.maximum_passes,
            "MinimumPasses": cfg.minimum_passes,
            "PercentError": cfg.percent_error,
            "Frequency": _hz_to_aedt_string(cfg.frequency_hz),
        }
        setup = m3d.create_setup(**setup_kwargs)
        calls.append({"target": "m3d.create_setup", "kwargs": setup_kwargs})
        if not setup:
            raise RuntimeError("create_setup returned a falsy result")

        if cfg.sweep_enabled:
            sweep_kwargs = {
                "sweep_type": "LinearStep",
                "start_frequency": cfg.sweep_start_hz,
                "stop_frequency": cfg.sweep_stop_hz,
                "step_size": cfg.sweep_step_hz,
                "units": "Hz",
                "clear": True,
                "save_all_fields": True,
            }
            sweep_result = setup.add_eddy_current_sweep(**sweep_kwargs)
            calls.append({"target": "setup.add_eddy_current_sweep", "kwargs": sweep_kwargs})
            if sweep_result is False:
                raise RuntimeError("add_eddy_current_sweep returned False")

        save_kwargs = {"file_name": project_file, "overwrite": True}
        saved = m3d.save_project(**save_kwargs)
        calls.append({"target": "m3d.save_project", "kwargs": save_kwargs})
        project_saved = bool(saved)
        if not saved:
            raise RuntimeError("save_project returned a falsy result")
    except Exception as exc:
        error = repr(exc)
    finally:
        if m3d is not None:
            release_kwargs = {"close_projects": True, "close_desktop": True}
            try:
                m3d.release_desktop(**release_kwargs)
                calls.append({"target": "m3d.release_desktop", "kwargs": release_kwargs})
            except Exception as exc:  # pragma: no cover - depends on live AEDT
                calls.append({"target": "m3d.release_desktop", "kwargs": release_kwargs, "error": repr(exc)})

    built = error is None and project_saved
    base.update(
        {
            "status": STATUS_UNVERIFIED_LIVE if built else STATUS_FAILED,
            "built": bool(built),
            "project_saved": bool(project_saved),
            "calls": calls,
            "error": error,
        }
    )
    return base


# ---------------------------------------------------------------------------
# Backward-compatible UNVERIFIED scaffold generator
# ---------------------------------------------------------------------------
_SCAFFOLD_TEMPLATE = '''"""UNVERIFIED PyAEDT scaffold generated by PlanarMag Design OS (M08 Maxwell 3D).

UNVERIFIED / NOT_RELEASED - this is NOT an executed or validated solver adapter and
NOT a solver result.  Hardware designs remain NOT_RELEASED.

The scaffold describes a minimal single-conductor Maxwell 3D EddyCurrent coupon model.
It NEVER calls ``analyze`` and never produces a solve result.  With no arguments it
prints this UNVERIFIED banner, the real local interface probe result and the run
prerequisites, then exits WITHOUT starting Ansys Electronics Desktop.  A model is built
only when ``--build-model`` is passed explicitly.

Run prerequisites (all must hold before an explicit ``--build-model`` run):
  1. Licensed Ansys Electronics Desktop 2026 R1 (ansysedt.exe) is installed.
  2. PyAEDT 1.9.0 (``pyaedt`` 1.9.0 distribution, ``ansys.aedt.core`` module) is
     importable by the Python interpreter running this file.
  3. ``maxwell_eddy_current_available()`` is True on the target machine and
     ``probe_maxwell(deep=False)`` reports INTERFACE_AVAILABLE.
  4. Run only in an isolated project directory (``--project-dir``); record solver
     settings, mesh/convergence and raw outputs before using any output.

A built model alone is UNVERIFIED_LIVE at most; VERIFIED_LIVE requires a real completed
solve plus post-checks (current/power balance, mesh convergence) with saved logs.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_DIR = Path(__PROJECT_DIR_REPR__)
PROJECT_NAME = "pmdos_maxwell_via_scaffold"
UNVERIFIED_LABEL = "UNVERIFIED / NOT_RELEASED"
PREREQUISITES = (
    "Licensed Ansys Electronics Desktop 2026 R1 (ansysedt.exe) installed",
    "PyAEDT 1.9.0 (pyaedt 1.9.0; ansys.aedt.core 1.9.0) importable by this interpreter",
    "maxwell_eddy_current_available() is True and probe_maxwell(deep=False) reports INTERFACE_AVAILABLE",
    "Explicit --build-model run in an isolated project directory; this scaffold NEVER solves",
)

for _candidate in (Path(__file__).resolve().parents[2] / "src", Path(__SRC_DIR_REPR__)):
    if (_candidate / "planarmag").is_dir() and str(_candidate) not in sys.path:
        sys.path.insert(0, str(_candidate))


def _load_adapter():
    from planarmag.solvers.maxwell import adapter

    return adapter


def _print_banner() -> None:
    print("=" * 72)
    print("PlanarMag Design OS - Maxwell 3D EddyCurrent scaffold")
    print(f"STATUS: {UNVERIFIED_LABEL}")
    print("This scaffold builds a model only. It NEVER calls analyze and claims NO solve result.")
    print("Hardware: NOT_RELEASED")
    print("Prerequisites for an explicit --build-model run:")
    for index, item in enumerate(PREREQUISITES, 1):
        print(f"  {index}. {item}")
    print("=" * 72)


def build_model(project_dir: Path | None = None) -> int:
    """Explicit model build only (no solve).  Called ONLY from --build-model."""
    adapter = _load_adapter()
    _print_banner()
    probe = adapter.probe_maxwell(deep=False)
    if probe["status"] == adapter.STATUS_BLOCKED:
        print("BLOCKED: Maxwell/PyAEDT interface is not available on this machine.")
        print(f"Reason: {probe.get('summary')}")
        return 2
    config = adapter.minimal_eddy_current_config(project_name=PROJECT_NAME)
    result = adapter.build_eddy_current_model(config, project_dir or PROJECT_DIR)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    print("Model construction only: NO solve was executed; status is UNVERIFIED_LIVE at most.")
    return 0 if result.get("built") else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="UNVERIFIED Maxwell 3D EddyCurrent scaffold (default: print only, no AEDT launch)"
    )
    parser.add_argument("--plan", action="store_true", help="print the config-only API plan as JSON; never starts AEDT")
    parser.add_argument(
        "--build-model",
        action="store_true",
        help="explicitly start non-graphical AEDT to build the minimal model (NO solve)",
    )
    parser.add_argument("--project-dir", default=str(PROJECT_DIR), help="isolated output directory for the .aedt project")
    args = parser.parse_args(argv)

    _print_banner()
    if args.build_model:
        return build_model(Path(args.project_dir))

    adapter = _load_adapter()
    if args.plan:
        config = adapter.minimal_eddy_current_config(project_name=PROJECT_NAME)
        plan = adapter.eddy_current_api_plan(config, project_dir=args.project_dir)
        print(json.dumps(plan, ensure_ascii=False, indent=2))
        print("Plan only: no AEDT session was started, no model was built, no solve was executed.")
        return 0

    probe = adapter.probe_maxwell(deep=False)
    print(f"Interface probe status: {probe['status']} (live solve executed: {probe['live_solve_executed']})")
    print(f"maxwell_eddy_current_available: {probe['maxwell_eddy_current_available']}")
    print("Default mode: no AEDT session was started, no model was built, no solve was executed.")
    print("Use --plan to print the UNVERIFIED API plan or --build-model for explicit model construction only.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''


def write_unverified_maxwell_script(path: str | Path, output_dir: str | Path) -> Path:
    """Write the self-contained UNVERIFIED scaffold (default: print only, never solves).

    This file is intentionally labelled UNVERIFIED and is not called by any pipeline
    stage.  It imports the adapter helpers at runtime so its API plan stays consistent
    with the checked PyAEDT 1.9.0 signatures; it must not be cited as a completed
    simulation.
    """
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    src_dir = Path(__file__).resolve().parents[3]
    script = _SCAFFOLD_TEMPLATE.replace("__PROJECT_DIR_REPR__", repr(str(Path(output_dir)))).replace(
        "__SRC_DIR_REPR__", repr(str(src_dir))
    )
    p.write_text(script, encoding="utf-8")
    return p


def raw_vs_unverified_contract() -> dict[str, Any]:
    return {
        "module": "M08",
        "implementation_status": "CONTRACT_ONLY_AND_ENVIRONMENT_PROBE",
        "live_execution_supported_in_v01": False,
        "required_inputs": ["GeometrySpec", "MaterialSpec", "OperatingPoint", "SimulationSpec"],
        "tiers": ["A_ideal_winding", "B_copper_stackup", "C_exit_and_vias", "D_full_termination", "E_electro_thermal"],
        "mandatory_records": [
            "solver_settings",
            "mesh",
            "materials",
            "excitation",
            "frequency",
            "convergence",
            "geometry_version",
            "material_version",
            "operating_point_version",
        ],
    }
