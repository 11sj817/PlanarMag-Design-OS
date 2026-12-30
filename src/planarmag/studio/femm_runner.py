"""FEMM 2-D automation entry for PM-DOS Studio V1 (strict scope separation).

Public API
----------
``preflight_femm(root=None, temp_root=None) -> dict``
    Read-only pre-flight before any real FEMM run: pyfemm/femm module
    importability, FEMM executable, shared lock path writability/state,
    ASCII staging directory, memory, disk, running femm.exe processes and
    recent result evidence.  Never imports/starts FEMM, never writes a file
    and never kills a process.  Returns ``{ok, status, checks, diagnostics,
    ...}``; missing prerequisites produce ``status="BLOCKED"`` (never raise).
``list_femm_cases(project, options=None) -> list[dict]``
    Deterministic case specifications derived from a project/options:
    2D DC current-flow via coupon (fixed-0 V), 2D DC coupled via-wall model,
    and 2D AC eddy-current/foil-stack research probes (single foil or stack,
    optional core/gap metadata).  Every case carries explicit ``model_scope``,
    ``tier`` and mixing flags; AC vs L2 DC vs coupled rows can never be mixed.
``run_femm_case(case, out_dir=None, allow_live=False, ...) -> dict``
    Default **dry-run**: validates the case spec and returns a ``DRY_RUN``
    record without calling any solver, writing any file or creating ``out_dir``.
    Only ``allow_live=True`` opens an existing ``FemmSession`` (shared
    cross-process lock + ASCII staging), calls the existing adapter/probe and
    writes a compact result JSON.  Raw solver files are staged under
    ``<temp_root>/<run_id>_tmp/`` (default ``D:\\Temp\\19863\\opencode``),
    hashed into a cleanup manifest and deleted.  Failures/timeouts are kept as
    records (``FAILED``/``BLOCKED``/``SOLVED_UNVERIFIED``); nothing is fabricated
    and user programs (including a pre-existing FEMM) are never closed/killed.
``run_femm_sweep(cases, out_dir, allow_live=False, ...) -> dict``
    Batch queue + summary.  Never overwrites an existing out_dir (a fresh run
    sub-directory is allocated instead).
``catalog_existing_evidence(root=None) -> dict``
    Read-only compact catalog of already recorded real FEMM evidence (L2 58 DC,
    N=20 coupled 12, AC research probes, mesh studies), with tiers and scope
    caveats; raw data is never copied.
``main(argv=None) -> int``
    ``python -m planarmag.studio.femm_runner --project ... --dry-run``.

Status vocabulary
-----------------
``DRY_RUN`` (spec validated, solver not called), ``BLOCKED`` (environment or
capability prevents a real run; no numbers claimed), ``FAILED`` (real solver
attempt raised or a gating post-check contradicted expectations),
``SOLVED_UNVERIFIED`` (real solver returned partial/unverifiable readout),
``VERIFIED_LIVE_DC`` (live 0 Hz FEMM current-flow DC solve passed all gating
checks; fixed-0 V or coupled via-wall), ``VERIFIED_LIVE_AC`` (live f>0 FEMM
planar magnetics solve passed all gating checks for this probe model).
Hardware is always ``NOT_RELEASED``: these are research/design-aid records,
never manufacturing or safety release evidence.

Scope notes
-----------
* 2D DC current-flow (fixed-0 V): FEMM ``csolv`` at 0 Hz, one copper sheet,
  via walls as individual 0 V electrodes, barrel R added analytically.  This is
  the L2 fixed-0 V surrogate target family (research only).
* Coupled via-wall DC: same 0 Hz 2-D sheet; multi-port conductance extraction
  (N+1 solves) plus a lumped series barrel resistor per via.  Must NEVER be
  mixed with the fixed-0 V L2 target or AC data.
* 2D AC eddy-current: FEMM planar time-harmonic magnetics (f>0) of isolated
  foil/stack coupons in an air box (A=0), no core/vias/3D/thermal.  Research
  probe only; never mixed into L2 DC training/target data.
* Resolved PM-V1-R2 designs and ac_mode='winding' use the PCB cross section
  (paired outgoing/return bars per turn, signed layer RMS, two meshes).
  These cases retain their native files at raw_dir for audit/replay.
* Legacy multilayer probe (``scripts/run_femm_ac_multilayer.py``) only
  supports 4 equal-thickness/equal-width/equal-current layers at 20 degC with
  ``block`` or ``interleaved`` signs; other stacks are generated as dry-run
  specs with ``live_supported=False`` (use ``ac_mode='per_layer'`` for
  isolated single-foil live probes).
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
import re
import shutil
import sqlite3
import sys
import time
import uuid
from dataclasses import fields as dataclass_fields
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

from planarmag.analytical.conductor import copper_resistivity
from planarmag.core.constants import COPPER_RHO_20_OHM_M
from planarmag.solvers.femm import ac_probe as femm_ac_probe
from planarmag.solvers.femm import adapter as femm_adapter
from planarmag.solvers.femm import coupled as femm_coupled
from planarmag.studio import environment as _studio_environment

__all__ = [
    "HARDWARE",
    "CASE_SCHEMA",
    "RESULT_SCHEMA",
    "PREFLIGHT_SCHEMA",
    "CATALOG_SCHEMA",
    "SWEEP_SCHEMA",
    "CASE_TYPES",
    "MODEL_SCOPES",
    "ALLOWED_STATUSES",
    "preflight_femm",
    "list_femm_cases",
    "run_femm_case",
    "run_femm_sweep",
    "catalog_existing_evidence",
    "validate_case",
    "case_input_hash",
    "main",
]

# ---------------------------------------------------------------------------
# Constants and scope tables
# ---------------------------------------------------------------------------
HARDWARE = "NOT_RELEASED"
CASE_SCHEMA = "studio_femm_case_v1"
RESULT_SCHEMA = "studio_femm_result_v1"
PREFLIGHT_SCHEMA = "studio_femm_preflight_v1"
CATALOG_SCHEMA = "studio_femm_evidence_catalog_v1"
SWEEP_SCHEMA = "studio_femm_sweep_v1"

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_TEMP_ROOT = Path(r"D:\Temp\19863\opencode")
TEMP_ROOT_ENV = "PMDOS_FEMM_TEMP_ROOT"
DEFAULT_RUN_ROOT = PROJECT_ROOT / "artifacts" / "v1_studio" / "femm_runs"
DEFAULT_AC_FREQUENCIES_HZ = (100.0e3, 400.0e3)

MIN_AVAILABLE_MEMORY_GIB = 0.5
MIN_FREE_DISK_GIB = 1.0
GIB = 1024 ** 3
LOCK_POLL_S = 1.0
DEFAULT_TIMEOUT_S = {
    "dc_current_flow": 300.0,
    "coupled_via_wall": 900.0,
    "ac_eddy_current": 300.0,
    "ac_eddy_current_multilayer": 900.0,
}
DEFAULT_LOCK_WAIT_S = 10.0

CASE_TYPE_DC = "dc_current_flow"
CASE_TYPE_COUPLED = "coupled_via_wall"
CASE_TYPE_AC = "ac_eddy_current"
CASE_TYPES = (CASE_TYPE_DC, CASE_TYPE_COUPLED, CASE_TYPE_AC)
_MODEL_SCOPE_BY_TYPE = {
    CASE_TYPE_DC: "2D_DC_CURRENT_FLOW",
    CASE_TYPE_COUPLED: "2D_DC_COUPLED_VIA_WALL",
    CASE_TYPE_AC: "2D_AC_EDDY_CURRENT",
}
_SCOPE_LABEL_BY_TYPE = {
    CASE_TYPE_DC: "2D DC 电流场（0 Hz，固定 0 V 孔壁，L2 固定 0 V 研究口径）",
    CASE_TYPE_COUPLED: "2D DC 耦合孔壁（0 Hz 多端口电导 + 集总孔壁电阻；不得与 L2 固定 0 V 或 AC 混用）",
    CASE_TYPE_AC: "2D AC 磁学/涡流探针（f>0 时谐平面，空气盒铜箔；AC 研究探针，不得混入 L2 DC 训练/目标）",
}
_TIER_BY_TYPE = {
    CASE_TYPE_DC: "L2_FEMM_2D_DC_FIXED0V",
    CASE_TYPE_COUPLED: "L2_FEMM_2D_DC_COUPLED",
    CASE_TYPE_AC: "L2_FEMM_2D_AC_RESEARCH_PROBE",
}
_CASE_TYPE_ALIASES = {
    "dc": CASE_TYPE_DC,
    "dc_current_flow": CASE_TYPE_DC,
    "dc_fixed0v": CASE_TYPE_DC,
    "2d_dc_current_flow": CASE_TYPE_DC,
    "coupled": CASE_TYPE_COUPLED,
    "coupled_via_wall": CASE_TYPE_COUPLED,
    "coupled_via_wall_dc": CASE_TYPE_COUPLED,
    "2d_dc_coupled_via_wall": CASE_TYPE_COUPLED,
    "ac": CASE_TYPE_AC,
    "ac_eddy_current": CASE_TYPE_AC,
    "ac_eddy_current_probe": CASE_TYPE_AC,
    "2d_ac_eddy_current": CASE_TYPE_AC,
}
MODEL_SCOPES = {
    CASE_TYPE_DC: _MODEL_SCOPE_BY_TYPE[CASE_TYPE_DC],
    CASE_TYPE_COUPLED: _MODEL_SCOPE_BY_TYPE[CASE_TYPE_COUPLED],
    CASE_TYPE_AC: _MODEL_SCOPE_BY_TYPE[CASE_TYPE_AC],
}
ALLOWED_STATUSES = (
    "DRY_RUN",
    "BLOCKED",
    "FAILED",
    "SOLVED_UNVERIFIED",
    "VERIFIED_LIVE_DC",
    "VERIFIED_LIVE_AC",
)
_MIXING_POLICY = {
    CASE_TYPE_DC: {
        "is_l2_dc_target": True,
        "is_ac_research_probe": False,
        "may_enter_l2_dc_training": True,
        "may_mix_with_other_scopes": False,
        "statement": "L2 fixed-0 V DC current-flow target family (research only; never mix with coupled or AC research rows in one dataset/model target).",
    },
    CASE_TYPE_COUPLED: {
        "is_l2_dc_target": False,
        "is_ac_research_probe": False,
        "may_enter_l2_dc_training": False,
        "may_mix_with_other_scopes": False,
        "statement": "Coupled via-wall DC research model; K_geom/S/barrel loss must NEVER be mixed with the fixed-0 V L2 DC surrogate target or AC data.",
    },
    CASE_TYPE_AC: {
        "is_l2_dc_target": False,
        "is_ac_research_probe": True,
        "may_enter_l2_dc_training": False,
        "may_mix_with_other_scopes": False,
        "statement": "2D AC eddy-current research probe only; never mix rows with L2 fixed-0 V DC training/target data or coupled DC data.",
    },
}

_FEMM_DEFAULT_ROOTS = (
    r"D:\Tools\femm42\bin",
    r"C:\Program Files\FEMM 4.2",
    r"C:\Program Files (x86)\FEMM 4.2",
    r"C:\femm42\bin",
    r"D:\femm42\bin",
)

_DC_ARTIFACT_DIRS = (
    "femm_initial",
    "femm_active",
    "femm_verify",
    "femm_domain_expansion",
    "femm_verify2",
    "femm_layout_n20",
)
_DC_MESH_DIRS = ("femm_mesh_convergence", "femm_mesh_convergence_refined")
_COUPLED_DIR = "artifacts/data_factory/femm_coupled_probe"
_AC_DIR = "artifacts/data_factory/femm_ac_probe"
_RESEARCH_MANIFEST = "artifacts/data_factory/ac_coupled_research_v018/manifest.json"
_BENCHMARK_COUPLED_LOSS = "artifacts/benchmark-001/n20_coupled_loss_summary.json"
_N20_LAYOUT_SCAN = "artifacts/data_factory/femm_layout_n20/n20_layout_scan_summary.json"
_DB_REL = "databases/simulation_factory.sqlite"

# ---------------------------------------------------------------------------
# Small generic helpers
# ---------------------------------------------------------------------------


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _compact_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _short_error(exc: BaseException, limit: int = 240) -> str:
    text = f"{type(exc).__name__}: {exc}".replace("\r", " ").replace("\n", " ")
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _check(name: str, status: str, detail: str, required: bool) -> dict[str, Any]:
    return {"name": name, "status": status, "detail": detail, "required": bool(required)}


def _safe_slug(text: Any, max_len: int = 48) -> str:
    slug = re.sub(r"[^A-Za-z0-9_.-]+", "-", str(text)).strip("-._")
    if not slug:
        slug = "case"
    return slug[:max_len].strip("-._") or "case"


def _clean_json(value: Any) -> Any:
    """Recursively make a value strict-JSON-safe (non-finite floats -> None)."""
    if value is None or isinstance(value, (str, bool)):
        return value
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        return float(value) if math.isfinite(value) else None
    if isinstance(value, complex):
        return {"re": _clean_json(value.real), "im": _clean_json(value.imag)}
    if isinstance(value, Mapping):
        return {str(k): _clean_json(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_clean_json(v) for v in value]
    if isinstance(value, Path):
        return str(value)
    item = getattr(value, "item", None)  # numpy scalar
    if callable(item):
        try:
            return _clean_json(item())
        except Exception:
            pass
    return str(value)


def _json_dumps(value: Any, *, indent: int | None = None) -> str:
    payload = _clean_json(value)
    if indent is None:
        return json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return json.dumps(payload, ensure_ascii=False, allow_nan=False, indent=indent)


def _write_json_atomic(path: Path, obj: Any) -> dict[str, Any]:
    """Write strict compact JSON atomically; return bytes/sha256 metadata."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = _json_dumps(obj) + "\n"
    data = text.encode("utf-8")
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
    return {"json": str(path), "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _as_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def _as_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _finite_le(value: Any, limit: float) -> bool:
    v = _as_float(value)
    return v is not None and v <= float(limit)


def _finite_lt(value: Any, limit: float) -> bool:
    v = _as_float(value)
    return v is not None and v < float(limit)


def _finite_ge(value: Any, limit: float) -> bool:
    v = _as_float(value)
    return v is not None and v >= float(limit)


def _safe_rel_diff(a: Any, b: Any) -> float | None:
    fa, fb = _as_float(a), _as_float(b)
    if fa is None or fb is None:
        return None
    denom = max(abs(fb), 1e-300)
    return abs(fa - fb) / denom


def _solver_version_string() -> str:
    try:
        ver = str(importlib.metadata.version("pyfemm"))
    except Exception:
        ver = None
    return f"FEMM 4.2 / pyfemm {ver}" if ver else "FEMM 4.2 / pyfemm (version metadata unavailable)"


def _pid_alive(pid: int) -> bool:
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
        return False
    if pid == os.getpid():
        return True
    if os.name == "nt":
        try:
            import ctypes

            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(0x1000, False, int(pid))
            if not handle:
                return False
            try:
                code = ctypes.c_ulong()
                if kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                    return code.value == 259  # STILL_ACTIVE
                return False
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _resolve_temp_root(temp_root: str | os.PathLike[str] | None = None) -> Path:
    if temp_root is not None:
        return Path(os.fspath(temp_root))
    env_value = os.environ.get(TEMP_ROOT_ENV)
    if env_value:
        return Path(env_value)
    return DEFAULT_TEMP_ROOT


def _adapter_lock_path() -> Path:
    lock_cls = getattr(femm_adapter, "_FemmFileLock", None)
    path = getattr(lock_cls, "path", None) or getattr(femm_adapter, "FEMM_LOCK_PATH", None)
    return Path(path) if path is not None else DEFAULT_TEMP_ROOT / "femm.lock"


def _nearest_existing_writable(path: Path) -> tuple[bool, Path | None]:
    """Read-only ancestor writability probe; never creates directories/files."""
    try:
        probe = Path(path)
        while True:
            if probe.exists():
                return bool(os.access(probe, os.W_OK)), probe
            parent = probe.parent
            if parent == probe:
                return False, None
            probe = parent
    except Exception:
        return False, None


# ---------------------------------------------------------------------------
# Read-only probes (preflight)
# ---------------------------------------------------------------------------
def _probe_pyfemm() -> dict[str, Any]:
    info: dict[str, Any] = {
        "distribution": "pyfemm",
        "import_name": "femm",
        "importable": False,
        "module_origin": None,
        "version": None,
        "find_spec_error": None,
        "win32com_importable": False,
        "method": "importlib.util.find_spec + importlib.metadata (module NOT imported)",
    }
    try:
        spec = importlib.util.find_spec("femm")
        if spec is not None:
            info["importable"] = True
            info["module_origin"] = getattr(spec, "origin", None)
    except Exception as exc:
        info["find_spec_error"] = _short_error(exc)
    for dist_name in ("pyfemm", "femm"):
        try:
            info["version"] = str(importlib.metadata.version(dist_name))
            break
        except Exception:
            continue
    try:
        info["win32com_importable"] = importlib.util.find_spec("win32com.client") is not None
    except Exception:
        info["win32com_importable"] = False
    return info


def _find_femm_executable() -> dict[str, Any]:
    hits: dict[str, str] = {}

    def add(candidate: str | None) -> None:
        if not candidate:
            return
        try:
            if os.path.isfile(candidate):
                absolute = os.path.abspath(candidate)
                hits.setdefault(os.path.normcase(absolute), absolute)
        except Exception:
            pass

    for key in ("PMDOS_FEMM_EXE", "FEMM_EXE"):
        add(os.environ.get(key))
    for name in ("femm", "femm.exe"):
        add(shutil.which(name))
    for root in _FEMM_DEFAULT_ROOTS:
        add(os.path.join(root, "femm.exe"))
        add(os.path.join(root, "femm.EXE"))
    paths = sorted(hits.values(), key=lambda s: s.lower())
    return {"found": bool(paths), "paths": paths, "path": paths[0] if paths else None}


def _lock_state(lock_path: Path) -> dict[str, Any]:
    info: dict[str, Any] = {
        "path": str(lock_path),
        "parent": str(lock_path.parent),
        "parent_exists": False,
        "parent_writable": False,
        "writable_probe": None,
        "exists": False,
        "holder_pid": None,
        "holder_alive": None,
        "holder_text": None,
        "age_s": None,
        "stale": False,
        "error": None,
    }
    try:
        parent = lock_path.parent
        info["parent_exists"] = bool(parent.exists())
        writable, probe = _nearest_existing_writable(parent)
        info["parent_writable"] = writable
        info["writable_probe"] = str(probe) if probe is not None else None
        if lock_path.exists():
            info["exists"] = True
            st = lock_path.stat()
            info["age_s"] = round(max(0.0, time.time() - st.st_mtime), 3)
            try:
                text = lock_path.read_text(encoding="ascii", errors="replace")[:400]
                info["holder_text"] = text.strip()
                match = re.search(r"pid=(\d+)", text)
                if match:
                    pid = int(match.group(1))
                    info["holder_pid"] = pid
                    alive = _pid_alive(pid)
                    info["holder_alive"] = alive
                    info["stale"] = alive is False
            except Exception as exc:
                info["error"] = _short_error(exc)
    except Exception as exc:
        info["error"] = _short_error(exc)
    return info


def _recent_results_brief(root: Path) -> dict[str, Any]:
    try:
        cat = catalog_existing_evidence(root=root)
        return {
            "ok": bool(cat.get("ok")),
            "status": cat.get("status"),
            "summary": cat.get("summary"),
            "source_count": len(cat.get("sources", [])),
            "warnings": list(cat.get("warnings", []))[:5],
        }
    except Exception as exc:
        return {"ok": False, "status": "UNKNOWN", "error": _short_error(exc)}


def preflight_femm(
    root: str | os.PathLike[str] | None = None,
    temp_root: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """Read-only pre-flight for real FEMM 2-D runs; never starts FEMM or writes files."""
    root_path = Path(root).resolve() if root is not None else PROJECT_ROOT
    staging_root = _resolve_temp_root(temp_root)
    checks: list[dict[str, Any]] = []
    diagnostics: list[str] = []

    # 1) pyfemm / femm importability
    pf = _probe_pyfemm()
    if pf["importable"]:
        detail = (
            f"femm 模块可导入（{pf['module_origin'] or 'origin 未知'}），pyfemm 发行版版本 "
            f"{pf['version'] or '未知'}（仅 find_spec/metadata 探测，未导入模块、未启动 FEMM）。"
        )
        checks.append(_check("pyfemm_importable", "PASS", detail, True))
    else:
        reason = f"；find_spec 错误: {pf['find_spec_error']}" if pf.get("find_spec_error") else ""
        detail = (
            f"femm 模块不可导入（pyfemm 发行版 {pf['version'] or '未检测到'}）；"
            f"注意 pyfemm 的 Python 导入名为 'femm' 而不是 'pyfemm'{reason}。"
        )
        checks.append(_check("pyfemm_importable", "FAIL", detail, True))
        diagnostics.append(
            "pyfemm 不可导入：真实 FEMM 运行将返回 BLOCKED。请先安装/修复 `python -m pip install pyfemm`，"
            "确认当前 Python 与 `import femm` 可用（以及 pywin32/win32com）；本预检未导入模块、未启动 FEMM。"
        )
    if pf["importable"] and not pf["win32com_importable"]:
        checks.append(
            _check(
                "win32com_available",
                "FAIL",
                "femm 模块存在但 win32com.client 不可导入；pyfemm 的 Windows COM 通道不可用。",
                True,
            )
        )
        diagnostics.append("win32com.client 不可导入：请安装 pywin32（`python -m pip install pywin32`），否则 pyfemm 无法驱动 FEMM。")
    elif pf["win32com_importable"]:
        checks.append(_check("win32com_available", "PASS", "win32com.client 可导入（pyfemm Windows COM 所需）。", True))
    else:
        checks.append(_check("win32com_available", "WARN", "win32com.client 不可导入（pyfemm 已缺失，阻塞结论由 pyfemm_importable 给出）。", False))

    # 2) FEMM executable
    exe = _find_femm_executable()
    exe_version = None
    if exe["found"]:
        pe_info = _studio_environment._pe_version_strings(exe["path"])  # read-only PE version API
        exe_version = pe_info.get("product_version") or pe_info.get("file_version")
        checks.append(
            _check(
                "femm_executable",
                "PASS",
                f"femm 可执行文件存在: {exe['path']}（PE 版本 {exe_version or '未知'}；只读检查，未启动）。",
                True,
            )
        )
    else:
        checks.append(
            _check(
                "femm_executable",
                "FAIL",
                "未找到 femm.exe（已检查 PMDOS_FEMM_EXE/FEMM_EXE、PATH 与常见 FEMM 4.2 安装目录）。",
                True,
            )
        )
        diagnostics.append(
            "未找到 FEMM 可执行文件 femm.exe：请安装 FEMM 4.2（例如 D:\\Tools\\femm42\\bin）或设置 PMDOS_FEMM_EXE；"
            "本预检未启动 FEMM。"
        )

    # 3) shared lock path
    lock_path = _adapter_lock_path()
    lock = _lock_state(lock_path)
    if lock["parent_writable"]:
        checks.append(
            _check(
                "lock_path_writable",
                "PASS",
                f"FEMM 共享锁路径可写探测通过: {lock_path}（探测点 {lock['writable_probe']}；只读 os.access，未创建/删除锁文件）。",
                True,
            )
        )
    else:
        checks.append(
            _check(
                "lock_path_writable",
                "FAIL",
                f"FEMM 共享锁路径不可写: {lock_path}（父目录 {lock['parent']} 或最近存在祖先不可写）。",
                True,
            )
        )
        diagnostics.append(
            f"FEMM 共享锁父目录不可写（{lock['parent']}）：请检查目录权限或设置可写临时盘；否则真实运行会 BLOCKED。"
        )
    if not lock["exists"]:
        checks.append(_check("femm_lock_state", "PASS", f"当前没有 FEMM 锁文件 {lock_path}。", False))
    elif lock["stale"]:
        checks.append(
            _check(
                "femm_lock_state",
                "FAIL",
                f"发现残留 FEMM 锁文件 {lock_path}（holder pid={lock['holder_pid']} 已不存活，age={lock['age_s']}s）；"
                "获取锁会等待至超时，实时运行将返回 BLOCKED。",
                True,
            )
        )
        diagnostics.append(
            f"检测到残留锁文件 {lock_path}（pid={lock['holder_pid']} 不存在）：预检不会自动删除锁；"
            "请确认没有 FEMM 正在运行后手动移除该锁文件再重试。"
        )
    elif lock["holder_alive"] is True:
        checks.append(
            _check(
                "femm_lock_state",
                "WARN",
                f"FEMM 锁当前被进程 pid={lock['holder_pid']} 持有（age={lock['age_s']}s）；实时运行需等待锁释放，超时则 BLOCKED。",
                False,
            )
        )
        diagnostics.append(
            f"FEMM 共享锁正被 pid={lock['holder_pid']} 持有：不要并行启动第二个 FEMM 求解；实时运行会有限等待后返回 BLOCKED。"
        )
    else:
        checks.append(
            _check(
                "femm_lock_state",
                "WARN",
                f"FEMM 锁文件存在但无法解析持有者 pid（{lock_path}，holder_text={lock['holder_text']!r}）；实时运行可能等待超时。",
                False,
            )
        )

    # 4) ASCII staging root writability
    ascii_ok = str(staging_root).isascii()
    stage_writable, stage_probe = _nearest_existing_writable(staging_root)
    if not ascii_ok:
        checks.append(
            _check(
                "staging_root_ascii_writable",
                "FAIL",
                f"FEMM 暂存根目录不是 ASCII 路径: {staging_root}（FEMM 原生写入器不可靠）。",
                True,
            )
        )
        diagnostics.append("FEMM 暂存根目录必须是 ASCII 可写路径（默认 D:\\Temp\\19863\\opencode 或设置 PMDOS_FEMM_TEMP_ROOT）。")
    elif not stage_writable:
        checks.append(
            _check(
                "staging_root_ascii_writable",
                "FAIL",
                f"FEMM 暂存根目录不可写: {staging_root}（最近存在祖先 {stage_probe} 不可写）。",
                True,
            )
        )
        diagnostics.append(f"FEMM 暂存根目录不可写（{staging_root}）：请检查权限或在评测环境设置可写 ASCII 暂存目录。")
    else:
        note = "目录已存在" if staging_root.exists() else f"目录尚未创建，首次运行将创建（最近存在可写祖先 {stage_probe}）"
        checks.append(
            _check(
                "staging_root_ascii_writable",
                "PASS",
                f"FEMM 暂存根目录为 ASCII 且可写探测通过: {staging_root}（{note}；预检未创建目录/文件）。",
                True,
            )
        )

    # 5) memory
    memory = _studio_environment._memory_info()
    avail_gb = _as_float(memory.get("available_gb"))
    mem_ok = bool(memory.get("ok")) and avail_gb is not None
    if mem_ok:
        if avail_gb >= MIN_AVAILABLE_MEMORY_GIB:
            checks.append(
                _check(
                    "memory_available",
                    "PASS",
                    f"可用物理内存 {avail_gb} GiB / 共 {memory.get('total_gb')} GiB（来源 {memory.get('source')}；"
                    f"FEMM 2-D 保护门槛 >= {MIN_AVAILABLE_MEMORY_GIB} GiB）。",
                    True,
                )
            )
        else:
            checks.append(
                _check(
                    "memory_available",
                    "FAIL",
                    f"可用物理内存仅 {avail_gb} GiB（门槛 {MIN_AVAILABLE_MEMORY_GIB} GiB）；真实 FEMM 运行将被保护性 BLOCKED。",
                    True,
                )
            )
            diagnostics.append(
                f"可用物理内存仅 {avail_gb} GiB，低于 FEMM 2-D 运行保护门槛 {MIN_AVAILABLE_MEMORY_GIB} GiB；"
                "请释放内存后重试（不要终止他人的求解进程）。"
            )
    else:
        checks.append(
            _check(
                "memory_available",
                "WARN",
                f"可用物理内存未知（{memory.get('error') or 'probe failed'}）；不单独据此阻塞，但真实运行前请确认资源。",
                False,
            )
        )
        diagnostics.append("无法读取物理内存信息：请确认 psutil/系统接口可用；未知内存时预检不阻塞，但建议先确认空闲内存。")

    # 6) disk free (staging/temp disk and project/output disk)
    disk_stage = _studio_environment._disk_info(str(stage_probe or staging_root))
    disk_root = _studio_environment._disk_info(str(root_path))
    disk_ok_all = True
    for label, check_name, disk in (
        ("FEMM 暂存盘", "disk_temp_free", disk_stage),
        ("项目/输出盘", "disk_project_free", disk_root),
    ):
        free_gb = _as_float(disk.get("free_gb"))
        if disk.get("ok") and free_gb is not None:
            if free_gb >= MIN_FREE_DISK_GIB:
                disk_ok_all = disk_ok_all and True
                checks.append(
                    _check(
                        check_name,
                        "PASS",
                        f"{label} {disk.get('mount')} 可用 {free_gb} GiB / 共 {disk.get('total_gb')} GiB"
                        f"（路径 {disk.get('path')}；保护门槛 >= {MIN_FREE_DISK_GIB} GiB）。",
                        True,
                    )
                )
            else:
                disk_ok_all = False
                checks.append(
                    _check(
                        check_name,
                        "FAIL",
                        f"{label} {disk.get('mount')} 可用空间仅 {free_gb} GiB，低于保护门槛 {MIN_FREE_DISK_GIB} GiB。",
                        True,
                    )
                )
                diagnostics.append(
                    f"{label}（{disk.get('mount')}）可用空间仅 {free_gb} GiB：低于 FEMM 原始临时文件与结果保护门槛 "
                    f"{MIN_FREE_DISK_GIB} GiB；请清理磁盘后重试。"
                )
        else:
            checks.append(
                _check(check_name, "WARN", f"{label}磁盘空间探测失败：{disk.get('error') or '未知原因'}。", False)
            )
            diagnostics.append(f"{label}磁盘空间未知：无法确认原始临时文件可用空间，真实运行前请确认磁盘余量。")

    # 7) running FEMM processes (read-only; never killed/closed)
    process_probe = _studio_environment._list_processes()
    processes_available = bool(process_probe.get("available"))
    femm_procs: list[dict[str, Any]] = []
    if processes_available:
        table = process_probe.get("processes") or {}
        femm_procs = [dict(p) for p in table.get("femm.exe", [])]
        if femm_procs:
            detail = (
                "检测到 femm.exe 正在运行：PID "
                + ", ".join(str(p.get("pid")) for p in femm_procs)
                + "（只读进程列表查询；本工具不会关闭/结束任何用户 FEMM 进程，实时会话仅在共享锁协调下调用 pyfemm）。"
            )
            checks.append(_check("femm_processes", "WARN", detail, False))
            diagnostics.append(
                "检测到已有 femm.exe 进程：不会结束或重启它；实时运行经共享锁与 pyfemm 会话进行，完成后只释放本会话的 pyfemm 句柄。"
            )
        else:
            checks.append(_check("femm_processes", "PASS", "当前未检测到 femm.exe 进程（只读进程列表探测）。", False))
    else:
        checks.append(
            _check("femm_processes", "WARN", f"进程列表探测不可用：{process_probe.get('error') or '未知原因'}。", False)
        )
        diagnostics.append("无法读取进程列表：已有 FEMM 进程状态未知；预检不会启动或结束任何进程。")

    # 8) recent existing results (read-only catalog summary)
    recent = _recent_results_brief(root_path)
    if recent.get("ok"):
        checks.append(
            _check(
                "recent_results",
                "PASS",
                f"已有 FEMM 证据目录可读（只读 catalog：{recent.get('status')}，{recent.get('source_count', 0)} 个来源）；"
                "详见 catalog_existing_evidence()。",
                False,
            )
        )
    else:
        checks.append(
            _check(
                "recent_results",
                "WARN",
                f"已有 FEMM 证据目录不完整或不可读（{recent.get('status')}）；不影响新求解，但 GUI 证据视图可能缺少历史摘要。",
                False,
            )
        )

    failed_required = [c for c in checks if c["status"] == "FAIL" and c["required"]]
    ok = not failed_required
    status = "OK" if ok else "BLOCKED"
    if ok and not diagnostics:
        diagnostics.append(
            "FEMM 2-D 启动前检查通过：仅表示环境满足尝试真实运行的前提，不代表任何求解结果已验证，硬件保持 NOT_RELEASED。"
        )
    elif not ok:
        diagnostics.insert(
            0,
            "FEMM 预检未通过（"
            + ", ".join(c["name"] for c in failed_required)
            + "）：allow_live=True 时 run_femm_case 将返回 BLOCKED，不会启动 FEMM 或伪造结果。",
        )
    counts = {state: sum(1 for c in checks if c["status"] == state) for state in ("PASS", "WARN", "FAIL")}
    counts["total"] = len(checks)
    return _clean_json(
        {
            "schema_version": PREFLIGHT_SCHEMA,
            "hardware": HARDWARE,
            "checked_at_utc": _utcnow(),
            "root": str(root_path),
            "temp_root": str(staging_root),
            "ok": bool(ok),
            "status": status,
            "live_ready": bool(ok),
            "checks": checks,
            "check_counts": counts,
            "diagnostics": diagnostics,
            "environment": {
                "pyfemm": pf,
                "femm_executable": {
                    "found": bool(exe["found"]),
                    "path": exe["path"],
                    "paths": exe["paths"],
                    "version": exe_version,
                },
                "lock": lock,
                "staging": {
                    "root": str(staging_root),
                    "ascii": bool(ascii_ok),
                    "writable": bool(stage_writable),
                    "probe_path": str(stage_probe) if stage_probe is not None else None,
                },
                "memory": {
                    "ok": mem_ok,
                    "available_gb": avail_gb,
                    "total_gb": _as_float(memory.get("total_gb")),
                    "source": memory.get("source"),
                    "min_required_gb": MIN_AVAILABLE_MEMORY_GIB,
                    "error": memory.get("error"),
                },
                "disk": {
                    "temp": disk_stage,
                    "project": disk_root,
                    "min_required_gb": MIN_FREE_DISK_GIB,
                    "all_ok": bool(disk_ok_all),
                },
                "processes": {
                    "available": processes_available,
                    "femm_running": bool(femm_procs),
                    "femm_processes": femm_procs,
                    "note": "read-only tasklist/ps query; never starts/stops any process",
                },
                "recent_results": recent,
            },
        }
    )


# ---------------------------------------------------------------------------
# Existing-evidence catalog (read-only)
# ---------------------------------------------------------------------------
def _read_json_file(path: Path) -> tuple[Any | None, str | None]:
    try:
        if not path.is_file():
            return None, "file not found"
        return json.loads(path.read_text(encoding="utf-8")), None
    except Exception as exc:
        return None, _short_error(exc)


def _file_meta(root_path: Path, rel: str, *, with_hash: bool = True) -> dict[str, Any]:
    full = root_path / rel
    meta: dict[str, Any] = {"path": rel, "exists": False, "bytes": None, "sha256": None}
    try:
        if full.is_file():
            meta["exists"] = True
            meta["bytes"] = int(full.stat().st_size)
            if with_hash:
                meta["sha256"] = _sha256_file(full)
        else:
            meta["error"] = "file not found"
    except Exception as exc:
        meta["error"] = _short_error(exc)
    return meta


def _extract_timestamp(data: Mapping[str, Any]) -> str | None:
    for key in ("timestamps_utc", "timestamp_utc"):
        val = data.get(key)
        if isinstance(val, Mapping):
            for sub in ("finished", "started"):
                if val.get(sub):
                    return str(val[sub])
        elif isinstance(val, str) and val:
            return val
    meta = data.get("metadata")
    if isinstance(meta, Mapping):
        ts = meta.get("timestamps_utc")
        if isinstance(ts, Mapping) and ts.get("finished"):
            return str(ts["finished"])
        if meta.get("timestamp_utc"):
            return str(meta["timestamp_utc"])
    for key in ("generated_at", "timestamp_utc"):
        if data.get(key):
            return str(data[key])
    return None


def _count_dc_coupon_jsons(directory: Path) -> dict[str, Any]:
    out = {"json_files": 0, "coupon_results": 0, "passed": 0, "other_json": 0, "errors": 0}
    if not directory.is_dir():
        return out
    for path in sorted(directory.rglob("*.json")):
        out["json_files"] += 1
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            out["errors"] += 1
            continue
        if isinstance(data, dict) and data.get("tier") == "L2_FEMM_2D" and "coupon" in data and "metrics" in data:
            out["coupon_results"] += 1
            if data.get("status") == "PASSED" and data.get("converged") is True:
                out["passed"] += 1
        else:
            out["other_json"] += 1
    return out


def _read_db_l2_counts(db_path: Path) -> dict[str, Any]:
    info: dict[str, Any] = {
        "available": False,
        "read_only_uri": "mode=ro",
        "runs_l2_dc": 0,
        "passed": 0,
        "status_counts": {},
        "splits": {},
        "timestamp_range_utc": [None, None],
        "error": None,
    }
    if not db_path.is_file():
        info["error"] = "database not found"
        return info
    con = None
    try:
        uri = f"file:{db_path.as_posix()}?mode=ro"
        con = sqlite3.connect(uri, uri=True, timeout=3.0)
        cur = con.cursor()
        rows = cur.execute(
            "SELECT status, COUNT(*) FROM runs WHERE tier='L2_FEMM_2D' AND solver='FEMM_CURRENT_FLOW' GROUP BY status"
        ).fetchall()
        info["status_counts"] = {str(r[0]): int(r[1]) for r in rows}
        info["runs_l2_dc"] = int(sum(info["status_counts"].values()))
        info["passed"] = int(info["status_counts"].get("PASSED", 0))
        split_rows = cur.execute("SELECT split, COUNT(*) FROM samples WHERE tier='L2_FEMM_2D' GROUP BY split").fetchall()
        info["splits"] = {str(r[0]): int(r[1]) for r in split_rows}
        rng = cur.execute(
            "SELECT MIN(created_at), MAX(created_at) FROM runs WHERE tier='L2_FEMM_2D' AND solver='FEMM_CURRENT_FLOW'"
        ).fetchone()
        info["timestamp_range_utc"] = [rng[0], rng[1]] if rng else [None, None]
        info["available"] = True
    except Exception as exc:
        info["error"] = _short_error(exc)
    finally:
        if con is not None:
            try:
                con.close()
            except Exception:
                pass
    return info


def catalog_existing_evidence(root: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    """Read-only compact catalog of existing real FEMM evidence; never copies raw files."""
    root_path = Path(root).resolve() if root is not None else PROJECT_ROOT
    warnings: list[str] = []
    sources: list[dict[str, Any]] = []
    missing_core: list[str] = []

    # --- L2 DC fixed-0 V data factory ---
    db_rel = _DB_REL
    db_path = root_path / db_rel
    db = _read_db_l2_counts(db_path)
    if not db["available"]:
        warnings.append(f"simulation_factory DB 只读查询不可用: {db.get('error')}")
    per_dir: dict[str, Any] = {}
    art_coupon_total = 0
    art_passed_total = 0
    for name in _DC_ARTIFACT_DIRS:
        counts = _count_dc_coupon_jsons(root_path / "artifacts" / "data_factory" / name)
        per_dir[name] = counts
        art_coupon_total += counts["coupon_results"]
        art_passed_total += counts["passed"]
    l2_ok = bool(db["available"] and db["runs_l2_dc"] > 0 and db["passed"] == db["runs_l2_dc"])
    if not db["available"] or db["runs_l2_dc"] == 0:
        missing_core.append("l2_dc_fixed0v")
    l2_status = "VERIFIED" if l2_ok else ("PARTIAL" if db["runs_l2_dc"] > 0 else "MISSING")
    sources.append(
        {
            "id": "l2_dc_fixed0v",
            "group": "l2_dc_fixed0v",
            "label": "L2 FEMM 2-D DC 电流场固定 0 V 过孔 coupon（数据工厂）",
            "tier": "L2_FEMM_2D",
            "physics_scope": "2D planar DC conduction (csolv, 0 Hz); via walls fixed 0 V; barrel R added analytically; no AC/3D/thermal",
            "status": l2_status,
            "counts": {
                "db_runs_l2_dc": db["runs_l2_dc"],
                "db_passed": db["passed"],
                "splits": db["splits"],
                "artifact_coupon_json": art_coupon_total,
                "artifact_passed": art_passed_total,
                "artifact_dirs": per_dir,
            },
            "timestamp_range_utc": db["timestamp_range_utc"],
            "files": [_file_meta(root_path, db_rel)],
            "paths": [db_rel] + [f"artifacts/data_factory/{n}" for n in _DC_ARTIFACT_DIRS],
            "usable_for": ["L2 fixed-0 V DC surrogate research target", "via current-sharing DC trend (fixed-0 V conservative bound)"],
            "not_for": ["AC skin/proximity/eddy loss", "coupled K_geom/S mixing", "3-D barrel/core/thermal", "hardware release"],
            "caveats": [
                "0 Hz 2-D planar sheet only; via barrel resistance added analytically; no AC/3-D/thermal validation.",
                "Fixed-0 V via electrodes are a conservative upper bound; never merge with coupled or AC research rows.",
                "Hardware NOT_RELEASED; teaching/benchmark coupons are not qualified designs.",
            ],
        }
    )

    # n20 layout scan (fixed-0 V reference scan, part of L2 DC family)
    scan_data, scan_err = _read_json_file(root_path / _N20_LAYOUT_SCAN)
    if isinstance(scan_data, dict):
        sources.append(
            {
                "id": "n20_layout_scan_fixed0v",
                "group": "l2_dc_fixed0v",
                "label": "N=20 固定 0 V 过孔布局扫描（FEMM 2-D DC）",
                "tier": "L2_FEMM_2D",
                "physics_scope": "2D planar DC current-flow layout scan; LAYOUT_SCAN samples are engineering studies only",
                "status": "PASSED" if scan_data.get("n_passed") == scan_data.get("n_candidates") else "PARTIAL",
                "counts": {"n_candidates": scan_data.get("n_candidates"), "n_passed": scan_data.get("n_passed")},
                "files": [_file_meta(root_path, _N20_LAYOUT_SCAN)],
                "usable_for": ["layout comparison within the teaching coupon", "fixed-0 V reference for coupled comparison"],
                "not_for": ["surrogate training/evaluation splits", "coupled K_geom mixing", "hardware release"],
                "caveats": ["LAYOUT_SCAN rows must never enter training/evaluation splits; pad_width fixed 6.5 mm teaching coupon."],
            }
        )
    else:
        warnings.append(f"n20_layout_scan_summary 不可读: {scan_err}")

    # --- coupled via-wall DC ---
    n20_rel = f"{_COUPLED_DIR}/n20_full/n20_coupled_full_summary.json"
    n20_data, n20_err = _read_json_file(root_path / n20_rel)
    coupled_counts = {"layouts_total": None, "layouts_verified": None}
    if isinstance(n20_data, dict):
        summary = n20_data.get("summary") if isinstance(n20_data.get("summary"), Mapping) else {}
        coupled_counts = {
            "layouts_total": _as_int(summary.get("n_layouts_total")),
            "layouts_verified": _as_int(summary.get("n_verified")),
            "layouts_failed": _as_int(summary.get("n_failed")),
            "coupled_sharing_factor_range": [
                _as_float((summary.get("coupled_sharing_factor") or {}).get("min")),
                _as_float((summary.get("coupled_sharing_factor") or {}).get("max")),
            ],
            "coupled_geometry_factor_total_range": [
                _as_float((summary.get("coupled_geometry_factor_total") or {}).get("min")),
                _as_float((summary.get("coupled_geometry_factor_total") or {}).get("max")),
            ],
        }
        sources.append(
            {
                "id": "n20_coupled_full",
                "group": "dc_coupled",
                "label": "N=20 全 12 布局耦合孔壁电阻 DC 模型（FEMM 2-D 多端口）",
                "tier": "L2_FEMM_2D",
                "physics_scope": "0 Hz 2-D planar current-flow sheet + multi-port conductance extraction + lumped series barrel R per via; isothermal; no AC/3D/thermal",
                "status": n20_data.get("status"),
                "verified": bool(n20_data.get("verified")),
                "complete": bool(n20_data.get("complete")),
                "timestamp_utc": n20_data.get("timestamp_utc"),
                "counts": coupled_counts,
                "files": [_file_meta(root_path, n20_rel)],
                "usable_for": ["coupled DC research comparison for the 12 N=20 teaching layouts", "research-only external check"],
                "not_for": ["mixing with fixed-0 V L2 DC surrogate target", "surrogate training without separate tier feature", "AC/3D/thermal", "hardware release"],
                "caveats": [
                    "0 Hz 2-D planar sheet + lumped constant R_b at 20 degC; no skin/proximity/eddy AC loss, no 3-D barrel, no thermal feedback.",
                    "Coupled K_geom/S must never be mixed with the fixed-0 V L2 DC surrogate target; LAYOUT_SCAN samples are engineering studies only.",
                ],
            }
        )
    else:
        missing_core.append("dc_coupled_n20")
        warnings.append(f"n20_coupled_full_summary 不可读: {n20_err}")

    for rel, sid, label, extra in (
        (
            f"{_COUPLED_DIR}/n20_mesh_sensitivity.json",
            "n20_mesh_sensitivity",
            "N=20 coupled 网格敏感性（2 档网格，最优布局）",
            {"levels_requested": None, "levels_verified": None},
        ),
        (
            f"{_COUPLED_DIR}/n20_coupled_probe.json",
            "n20_coupled_probe",
            "N=20 coupled 探针（最优/最差固定 0 V 两布局）",
            {},
        ),
        (
            f"{_COUPLED_DIR}/3x3-r3c3-rect-p1.2x1.0_coupled_probe.json",
            "coupled_teaching_3x3",
            "3x3 教学 coupon coupled 探针（电导矩阵 + 直接 FEMM 复核）",
            {},
        ),
        (
            _BENCHMARK_COUPLED_LOSS,
            "n20_coupled_loss_summary",
            "N=20 coupled 损耗预算后处理摘要（非独立求解）",
            {},
        ),
    ):
        data, err = _read_json_file(root_path / rel)
        if not isinstance(data, dict):
            warnings.append(f"{rel} 不可读: {err}")
            continue
        counts: dict[str, Any] = {}
        if "levels" in data:
            counts["levels_requested"] = _as_int(data.get("levels_requested"))
            counts["levels_verified"] = _as_int(data.get("levels_verified"))
        if "layouts" in data and isinstance(data["layouts"], list):
            counts["layouts"] = len(data["layouts"])
        sources.append(
            {
                "id": sid,
                "group": "dc_coupled",
                "label": label,
                "tier": data.get("tier") or "L2_FEMM_2D",
                "physics_scope": "0 Hz 2-D DC coupled via-wall research model (no AC/3D/thermal)",
                "status": data.get("status"),
                "verified": data.get("verified"),
                "timestamp_utc": data.get("timestamp_utc"),
                "counts": counts,
                "files": [_file_meta(root_path, rel)],
                "usable_for": ["research-only coupled DC cross-check"],
                "not_for": ["mixing with fixed-0 V L2 DC target", "AC/3D/thermal", "hardware release"],
                "caveats": ["See source record limitations; never mix coupled rows with fixed-0 V L2 target data."],
            }
        )

    # --- DC mesh convergence studies ---
    mesh_summary: dict[str, Any] = {}
    for name in _DC_MESH_DIRS:
        rel = f"artifacts/data_factory/{name}/mesh_convergence_summary.json"
        data, err = _read_json_file(root_path / rel)
        if not isinstance(data, dict):
            warnings.append(f"{rel} 不可读: {err}")
            continue
        coupons = _count_dc_coupon_jsons(root_path / "artifacts" / "data_factory" / name)
        mesh_summary[name] = {"status": data.get("status"), "mesh_converged": data.get("mesh_converged"), "coupons": coupons.get("coupon_results")}
        sources.append(
            {
                "id": name,
                "group": "dc_mesh_convergence",
                "label": f"固定 0 V DC coupon 网格/弧段收敛研究（{name}）",
                "tier": "L2_FEMM_2D",
                "physics_scope": "2D planar DC current-flow fixed-0 V coupon mesh sensitivity; not AC/3D validation",
                "status": data.get("status"),
                "counts": {
                    "mesh_converged": bool(data.get("mesh_converged")),
                    "mesh_refinement_effective": bool(data.get("mesh_refinement_effective")),
                    "coupon_results": coupons.get("coupon_results"),
                    "passed": coupons.get("passed"),
                },
                "files": [_file_meta(root_path, rel)],
                "usable_for": ["DC coupon mesh-sensitivity evidence"],
                "not_for": ["AC/3D accuracy proof", "hardware release"],
                "caveats": ["Mesh convergence does not validate AC/3D physics or design release."],
            }
        )

    # --- AC research probes ---
    ac_dir = root_path / _AC_DIR
    ac_sources: list[dict[str, Any]] = []
    ac_research_cases = 0
    ac_research_studies = 0
    ac_base_cases = 0
    ac_status_counts: dict[str, int] = {}
    if ac_dir.is_dir():
        for path in sorted(ac_dir.glob("*.json")):
            rel = path.relative_to(root_path).as_posix()
            data, err = _read_json_file(path)
            if not isinstance(data, dict):
                warnings.append(f"{rel} 不可读: {err}")
                continue
            case_count = None
            if isinstance(data.get("cases"), list):
                case_count = len(data["cases"])
            elif isinstance(data.get("runs"), list):
                case_count = len(data["runs"])
            is_base = path.name == "ac_magnetics_probe.json"
            status = data.get("status")
            if status:
                ac_status_counts[str(status)] = ac_status_counts.get(str(status), 0) + 1
            if is_base:
                ac_base_cases += int(case_count or 0)
            else:
                ac_research_studies += 1
                ac_research_cases += int(case_count or 0)
            entry = {
                "id": path.stem,
                "group": "ac_base_probe" if is_base else "ac_research",
                "label": "FEMM 2-D AC 磁学基础可行性探针（V0.1.3）" if is_base else f"FEMM 2-D AC 研究探针: {path.stem}",
                "tier": "L2_FEMM_2D_AC_RESEARCH_PROBE",
                "physics_scope": "2D planar time-harmonic magnetics (f>0) in air box, isolated foil/stack coupon; no core/vias/3D/thermal",
                "status": status,
                "study_id": data.get("study_id") or data.get("scan_id") or data.get("probe_id") or data.get("record_id") or path.stem,
                "case_count": case_count,
                "timestamp_utc": _extract_timestamp(data),
                "files": [_file_meta(root_path, rel)],
                "usable_for": ["research-only 2-D AC eddy/proximity observations and Dowell 1-D cross-checks"],
                "not_for": ["L2 DC training/target mixing", "coupled DC mixing", "core/3D/thermal/insulation qualification", "hardware release"],
                "caveats": ["Isolated air-box 2-D foil coupon; no magnetic core, vias, terminations or 3-D end effects; NOT a production AC adapter."],
            }
            ac_sources.append(entry)
    if ac_research_studies == 0:
        missing_core.append("ac_research")
    if not ac_sources:
        warnings.append("未找到任何 FEMM AC 探针 JSON（artifacts/data_factory/femm_ac_probe）")

    # --- v0.1.8 research export manifest (non-mixing declaration + counts) ---
    manifest_data, manifest_err = _read_json_file(root_path / _RESEARCH_MANIFEST)
    export_summary: dict[str, Any] | None = None
    non_mixing_rules: list[str] = []
    if isinstance(manifest_data, dict):
        m_summary = manifest_data.get("summary") if isinstance(manifest_data.get("summary"), Mapping) else {}
        m_totals = m_summary.get("total_records") if isinstance(m_summary.get("total_records"), Mapping) else {}
        m_ac = m_summary.get("ac") if isinstance(m_summary.get("ac"), Mapping) else {}
        nm = manifest_data.get("non_mixing_declaration") if isinstance(manifest_data.get("non_mixing_declaration"), Mapping) else {}
        if nm.get("statement"):
            non_mixing_rules.append(str(nm["statement"]))
        for item in nm.get("forbidden_uses") or []:
            non_mixing_rules.append(str(item))
        manifest_sources = manifest_data.get("sources") if isinstance(manifest_data.get("sources"), list) else []
        ac_source_record_sum = sum(
            int(_as_int(s.get("records_contributed")) or 0)
            for s in manifest_sources
            if isinstance(s, Mapping) and s.get("role") == "ac_case_source"
        )
        manifest_ac_records = _as_int(m_totals.get("ac_foil_research"))
        export_summary = {
            "total_records": m_totals,
            "manifest_ac_research_records": manifest_ac_records,
            "manifest_ac_source_record_sum": ac_source_record_sum,
            "raw_ac_case_entries": ac_research_cases,
            "ac_case_status_counts": m_ac.get("case_status_counts"),
            "ac_family_counts": m_ac.get("family_counts"),
            "source_count": len(manifest_sources),
        }
        if manifest_ac_records is not None and manifest_ac_records != ac_source_record_sum:
            warnings.append(
                f"AC manifest 记录数自洽核对不一致：summary={manifest_ac_records} sources_sum={ac_source_record_sum}"
            )
        if _as_int(m_totals.get("coupled_n20_layout_research")) is not None and coupled_counts.get("layouts_verified") is not None and _as_int(m_totals.get("coupled_n20_layout_research")) != coupled_counts.get("layouts_verified"):
            warnings.append(
                f"coupled 研究记录数交叉核对不一致：manifest={m_totals.get('coupled_n20_layout_research')} summary={coupled_counts.get('layouts_verified')}"
            )
        sources.append(
            {
                "id": "ac_coupled_research_v018_manifest",
                "group": "research_export",
                "label": "AC 探针 + coupled N=20 独立研究导出清单（非混合声明）",
                "tier": "L2_RESEARCH_EXPORT",
                "physics_scope": "Separate research export files only; no mixing with fixed-0 V L2 DC target/training data",
                "status": manifest_data.get("status"),
                "hardware": manifest_data.get("hardware_release_status") or HARDWARE,
                "generated_at": manifest_data.get("generated_at"),
                "counts": export_summary,
                "files": [_file_meta(root_path, _RESEARCH_MANIFEST)]
                + [
                    {"path": str(o.get("path")), "exists": (root_path / str(o.get("path"))).is_file() if o.get("path") else False, "bytes": o.get("bytes"), "sha256": o.get("sha256")}
                    for o in (manifest_data.get("output_files") or [])
                    if isinstance(o, Mapping)
                ],
                "usable_for": ["GUI research evidence display", "separate AC-mild / coupled-DC research files"],
                "not_for": ["mixing AC and coupled rows with L2 DC fixed-0 V target/training", "hardware release"],
                "caveats": list(manifest_data.get("limitations") or [])[:6],
            }
        )
    else:
        missing_core.append("research_export_manifest")
        warnings.append(f"research export manifest 不可读: {manifest_err}")

    sources.extend(ac_sources)
    if non_mixing_rules and isinstance(manifest_data, dict):
        # Keep the rules also at top-level for GUI clarity.
        pass
    if not non_mixing_rules:
        non_mixing_rules = [
            "AC research probes, coupled N=20 DC rows and fixed-0 V L2 DC target data must never be merged into one training/evaluation dataset or surrogate target.",
            "LAYOUT_SCAN and sensitivity rows are engineering studies only, never independent training samples.",
        ]

    ac_status = "VERIFIED" if ac_research_studies > 0 and ac_base_cases >= 0 else ("PARTIAL" if ac_sources else "MISSING")
    summary = {
        "l2_dc_fixed0v": {
            "db_runs": db["runs_l2_dc"],
            "db_passed": db["passed"],
            "artifact_coupon_json": art_coupon_total,
            "artifact_passed": art_passed_total,
            "splits": db["splits"],
            "status": l2_status,
        },
        "dc_coupled": {
            "n20_layouts_total": coupled_counts.get("layouts_total"),
            "n20_layouts_verified": coupled_counts.get("layouts_verified"),
            "n20_status": n20_data.get("status") if isinstance(n20_data, dict) else None,
            "other_sources": 4 if isinstance(n20_data, dict) else 0,
        },
        "dc_mesh_convergence": mesh_summary,
        "ac_research": {
            "studies": ac_research_studies,
            "raw_case_entries": ac_research_cases,
            "manifest_research_records": _as_int((export_summary or {}).get("manifest_ac_research_records")),
            "raw_case_entries_note": "len(cases|runs) per study JSON; manifest records expand multi-mesh/airbox run levels (137 research records)",
            "base_probe_cases": ac_base_cases,
            "total_raw_entries_including_base": ac_research_cases + ac_base_cases,
            "case_status_counts": ac_status_counts,
            "status": ac_status,
        },
        "research_export": export_summary,
        "sources_total": len(sources),
        "missing_core_groups": missing_core,
    }
    ok = not missing_core
    status = "OK" if ok and not warnings else ("PARTIAL" if len(missing_core) < 4 else "MISSING")
    if ok and warnings:
        status = "PARTIAL"
    return _clean_json(
        {
            "schema_version": CATALOG_SCHEMA,
            "hardware": HARDWARE,
            "generated_at_utc": _utcnow(),
            "root": str(root_path),
            "read_only": True,
            "ok": bool(ok),
            "status": status,
            "summary": summary,
            "sources": sources,
            "non_mixing_rules": non_mixing_rules,
            "warnings": warnings,
            "limitations": [
                "只读汇总既有 FEMM 证据的紧凑摘要/路径/状态，不复制原始 .fec/.anc/.fem/.ans 或 JSONL 数据；引用前请核对 source 的 SHA-256 与适用范围。",
                "所有 FEMM 结果均为研究/教学 coupon：2D 平面、简化边界；coupled 为 0 Hz 集总孔壁电阻；AC 为空气盒孤立铜箔/4 层探针；均无 3-D、磁芯完整损耗或热验证。",
                "硬件始终 NOT_RELEASED；任何结果不得作为制造、绝缘、热或上电放行依据。",
            ],
        }
    )


# ---------------------------------------------------------------------------
# Case specification helpers + list_femm_cases
# ---------------------------------------------------------------------------
def _coupon_from_spec(spec: Mapping[str, Any]) -> femm_adapter.FemmViaCoupon:
    if not isinstance(spec, Mapping):
        raise ValueError("coupon spec must be a mapping")
    allowed = {f.name for f in dataclass_fields(femm_adapter.FemmViaCoupon)}
    unknown = sorted(set(spec) - allowed)
    if unknown:
        raise ValueError(f"unknown coupon fields: {unknown}")
    data = dict(spec)
    data.setdefault("coupon_id", "coupon")
    return femm_adapter.FemmViaCoupon(**data)


def _ac_spec_from_spec(spec: Mapping[str, Any]) -> femm_ac_probe.FemmAcFoilSpec:
    if not isinstance(spec, Mapping):
        raise ValueError("ac.spec must be a mapping")
    allowed = {f.name for f in dataclass_fields(femm_ac_probe.FemmAcFoilSpec)}
    unknown = sorted(set(spec) - allowed)
    if unknown:
        raise ValueError(f"unknown FemmAcFoilSpec fields: {unknown}")
    return femm_ac_probe.FemmAcFoilSpec(**dict(spec))


def _physical_payload(case: Mapping[str, Any]) -> dict[str, Any]:
    ct = case.get("case_type")
    if ct in (CASE_TYPE_DC, CASE_TYPE_COUPLED):
        return {"case_type": ct, "frequency_hz": 0.0, "coupon": case.get("coupon")}
    ac = case.get("ac") if isinstance(case.get("ac"), Mapping) else {}
    core = case.get("core") if isinstance(case.get("core"), Mapping) else {}
    return {
        "case_type": ct,
        "frequency_hz": case.get("frequency_hz"),
        "ac": {k: v for k, v in ac.items() if k != "bridge"},
        "core": {
            "present": bool(core.get("present")),
            "material": core.get("material"),
            "mu_r": core.get("mu_r"),
            "gap_m": core.get("gap_m"),
        },
    }


def case_input_hash(case: Mapping[str, Any]) -> str:
    """Stable SHA-256 of the physical case inputs (descriptive fields ignored)."""
    blob = json.dumps(_clean_json(_physical_payload(case)), sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _validate_ac_stack_spec(ac: Mapping[str, Any], frequency_hz: float) -> list[dict[str, Any]]:
    stack = ac.get("stack")
    if not isinstance(stack, Mapping):
        raise ValueError("multilayer AC case requires ac.stack mapping")
    layers = stack.get("layers")
    if not isinstance(layers, (list, tuple)) or not layers:
        raise ValueError("ac.stack.layers must be a non-empty list")
    declared = _as_int(stack.get("layer_count"))
    if declared is not None and declared != len(layers):
        raise ValueError(f"ac.stack.layer_count={declared} does not match {len(layers)} layers")
    out: list[dict[str, Any]] = []
    for idx, layer in enumerate(layers):
        if not isinstance(layer, Mapping):
            raise ValueError(f"ac.stack.layers[{idx}] must be a mapping")
        width = _as_float(layer.get("width_m"))
        thick = _as_float(layer.get("thickness_m"))
        gap = _as_float(layer.get("gap_below_m", 0.0 if idx == 0 else None))
        cur = _as_float(layer.get("current_peak_a"))
        if width is None or width <= 0:
            raise ValueError(f"layer {idx} width_m must be positive finite")
        if thick is None or thick <= 0:
            raise ValueError(f"layer {idx} thickness_m must be positive finite")
        if gap is None or gap < 0:
            raise ValueError(f"layer {idx} gap_below_m must be finite >= 0")
        if cur is None or cur == 0.0:
            raise ValueError(f"layer {idx} current_peak_a must be finite non-zero")
        sign = _as_int(layer.get("current_sign"))
        if sign not in (-1, 1):
            sign = 1 if cur > 0 else -1
        out.append(
            {
                "order": idx + 1,
                "name": str(layer.get("name") or f"L{idx + 1}"),
                "side": str(layer.get("side") or "layer"),
                "width_m": width,
                "thickness_m": thick,
                "gap_below_m": gap,
                "current_peak_a": cur,
                "current_magnitude_a": abs(cur),
                "current_sign": sign,
            }
        )
    for key in ("depth_m", "rho_ohm_m", "mu_r"):
        v = _as_float(ac.get(key))
        if v is None or v <= 0:
            raise ValueError(f"ac.{key} must be positive finite")
    temp_c = _as_float(ac.get("temperature_c", 20.0))
    if temp_c is None or temp_c <= -273.15:
        raise ValueError("ac.temperature_c must be finite above absolute zero")
    precision = _as_float(ac.get("precision", 1e-9))
    if precision is None or not (0.0 < precision < 1.0):
        raise ValueError("ac.precision must be in (0, 1)")
    min_angle = _as_float(ac.get("min_angle_deg", 30.0))
    if min_angle is None or not (10.0 <= min_angle <= 34.0):
        raise ValueError("ac.min_angle_deg must be within [10, 34] for FEMM")
    if ac.get("acsolver", 0) not in (0, 1):
        raise ValueError("ac.acsolver must be 0 or 1")
    mesh = ac.get("mesh")
    if not isinstance(mesh, Mapping):
        raise ValueError("ac.mesh mapping is required")
    for key in ("copper_m", "copper_coarse_m", "air_m"):
        v = _as_float(mesh.get(key))
        if v is None or v <= 0:
            raise ValueError(f"ac.mesh.{key} must be positive finite")
    air = ac.get("air_box")
    if not isinstance(air, Mapping):
        raise ValueError("ac.air_box mapping is required")
    for key in ("half_x_m", "half_y_m"):
        v = _as_float(air.get(key))
        if v is None or v <= 0:
            raise ValueError(f"ac.air_box.{key} must be positive finite")
    if frequency_hz <= 0:
        raise ValueError("AC stack requires positive frequency_hz")
    return out


def validate_case(case: Mapping[str, Any]) -> dict[str, Any]:
    """Validate and normalize a case spec; raises ValueError on illegal/mixed input."""
    if not isinstance(case, Mapping):
        raise ValueError("case must be a mapping (dict)")
    raw = copy.deepcopy(dict(case))
    if raw.get("schema_version") not in (None, CASE_SCHEMA):
        raise ValueError(f"unsupported case schema_version: {raw.get('schema_version')!r}")
    ct = raw.get("case_type")
    scope = raw.get("model_scope")
    if ct is None and isinstance(scope, str):
        ct = {v: k for k, v in _MODEL_SCOPE_BY_TYPE.items()}.get(scope)
    if ct in _CASE_TYPE_ALIASES:
        ct = _CASE_TYPE_ALIASES[ct]
    if ct not in CASE_TYPES:
        raise ValueError(f"unknown/undefined case_type {raw.get('case_type')!r}; expected one of {CASE_TYPES}")
    raw["case_type"] = ct
    expected_scope = _MODEL_SCOPE_BY_TYPE[ct]
    if scope is None:
        raw["model_scope"] = expected_scope
    elif scope != expected_scope:
        raise ValueError(
            f"case_type {ct!r} inconsistent with model_scope {scope!r} (expected {expected_scope!r}); model scopes cannot be mixed"
        )
    cid = raw.get("case_id")
    if not isinstance(cid, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", cid):
        raise ValueError(f"invalid case_id {cid!r}: must match [A-Za-z0-9][A-Za-z0-9_.-]{{0,127}}")
    tier = raw.get("tier")
    if tier is not None and tier != _TIER_BY_TYPE[ct]:
        raise ValueError(f"tier {tier!r} inconsistent with case_type {ct!r} (expected {_TIER_BY_TYPE[ct]!r})")
    raw["tier"] = _TIER_BY_TYPE[ct]
    raw["model_scope_label"] = _SCOPE_LABEL_BY_TYPE[ct]
    raw["hardware"] = HARDWARE

    # Scope mixing flags: strictly enforced.
    if ct == CASE_TYPE_AC:
        if raw.get("is_l2_dc_target") is True:
            raise ValueError("AC research probe cannot be marked as L2 DC target (L2 DC vs AC mixing rejected)")
        if raw.get("may_enter_l2_dc_training") is True:
            raise ValueError("AC research probe cannot be marked for L2 DC training (scope mixing rejected)")
        raw["is_l2_dc_target"] = False
        raw["is_ac_research_probe"] = True
    elif ct == CASE_TYPE_COUPLED:
        if raw.get("is_l2_dc_target") is True:
            raise ValueError("coupled via-wall model cannot be marked as L2 DC fixed-0 V target (scope mixing rejected)")
        if raw.get("is_ac_research_probe") is True:
            raise ValueError("coupled DC case cannot be marked as AC research probe (scope mixing rejected)")
        raw["is_l2_dc_target"] = False
        raw["is_ac_research_probe"] = False
    else:
        if raw.get("is_ac_research_probe") is True:
            raise ValueError("DC current-flow case cannot be marked as AC research probe (scope mixing rejected)")
        raw["is_l2_dc_target"] = True
        raw["is_ac_research_probe"] = False
    raw["mixing_policy"] = dict(_MIXING_POLICY[ct])

    freq_raw = raw.get("frequency_hz")
    if ct in (CASE_TYPE_DC, CASE_TYPE_COUPLED):
        if freq_raw is None:
            freq = 0.0
        else:
            freq = _as_float(freq_raw)
            if freq is None:
                raise ValueError(f"invalid frequency_hz {freq_raw!r} for DC/coupled case")
        if freq != 0.0:
            raise ValueError(
                f"2D DC/coupled case requires frequency_hz == 0.0 (got {freq!r}); AC must use ac_eddy_current scope (no mixing)"
            )
        raw["frequency_hz"] = 0.0
        if raw.get("ac") is not None:
            raise ValueError("DC/coupled case must not carry an 'ac' AC-probe spec (scope mixing rejected)")
        coupon_spec = raw.get("coupon")
        if not isinstance(coupon_spec, Mapping):
            raise ValueError("DC/coupled case requires a 'coupon' mapping (FemmViaCoupon fields)")
        try:
            _coupon_from_spec(coupon_spec)
        except Exception as exc:
            raise ValueError(f"invalid coupon spec: {exc}") from exc
        core = raw.get("core")
        if isinstance(core, Mapping) and core.get("present"):
            raise ValueError("magnetic core/gap cannot be modeled by a 2D DC current-flow coupon")
    else:
        freq = _as_float(freq_raw)
        if freq is None or freq <= 0.0:
            raise ValueError(f"AC eddy-current case requires positive finite frequency_hz (got {freq_raw!r}); 0 Hz belongs to DC scope")
        raw["frequency_hz"] = freq
        if raw.get("coupon") is not None:
            raise ValueError("AC case must not carry a 'coupon' DC spec (scope mixing rejected)")
        ac = raw.get("ac")
        if not isinstance(ac, Mapping):
            raise ValueError("AC case requires an 'ac' mapping")
        model = ac.get("model")
        if model == "single_foil_isolated":
            try:
                _ac_spec_from_spec(ac.get("spec"))
            except Exception as exc:
                raise ValueError(f"invalid single-foil AC spec: {exc}") from exc
        elif model == "multilayer_stack":
            _validate_ac_stack_spec(ac, freq)
        elif model == "winding_section":
            from .winding_ac import validate_section

            validate_section(ac, freq)
        else:
            raise ValueError(f"unknown ac.model {model!r}; expected 'single_foil_isolated', 'multilayer_stack' or 'winding_section'")
        core = raw.get("core")
        if core is not None and not isinstance(core, Mapping):
            raise ValueError("core must be a mapping or None")

    raw["schema_version"] = CASE_SCHEMA
    if raw.get("input_hash") is not None:
        expected = case_input_hash(raw)
        if str(raw["input_hash"]) != expected:
            raise ValueError("input_hash mismatch: case spec was modified after generation; drop input_hash or recompute case_input_hash()")
    else:
        raw["input_hash"] = case_input_hash(raw)
    return _clean_json(raw)


def _requirements_value(project: Mapping[str, Any], key: str) -> Any:
    req = project.get("requirements")
    if isinstance(req, Mapping) and key in req:
        item = req[key]
        if isinstance(item, Mapping) and "value" in item:
            return item.get("value")
        return item
    return None


def _to_float_or_none(value: Any) -> float | None:
    return _as_float(value)


def _default_mesh_pair(thickness_m: float, fine_cap_m: float = 0.020e-3, coarse_cap_m: float = 0.035e-3) -> tuple[float, float]:
    """Copper fine/coarse mesh sizes (m): fine < coarse <= thickness."""
    t = float(thickness_m)
    fine = min(float(fine_cap_m), t / 4.0)
    coarse = min(float(coarse_cap_m), t / 2.5)
    if coarse <= fine:
        coarse = min(t * 0.9, fine * 1.6)
    if coarse <= fine:
        fine = t * 0.2
        coarse = t * 0.4
    return float(fine), float(coarse)


def _factor_pair(n: int) -> tuple[int, int]:
    for rows in range(int(math.isqrt(n)), 0, -1):
        if n % rows == 0:
            return rows, n // rows
    return 1, n


def _build_via_coupon_spec(
    project: Mapping[str, Any], options: Mapping[str, Any], project_slug: str
) -> tuple[dict[str, Any], femm_adapter.FemmViaCoupon, list[str]]:
    assumptions: list[str] = []
    vias = project.get("vias") if isinstance(project.get("vias"), Mapping) else {}
    winding = project.get("winding") if isinstance(project.get("winding"), Mapping) else {}
    via_opts = options.get("via_coupon") if isinstance(options.get("via_coupon"), Mapping) else {}
    via_layout = options.get("via_layout") if isinstance(options.get("via_layout"), Mapping) else {}

    def pick(*values: Any) -> Any:
        for v in values:
            if v is not None:
                return v
        return None

    rows = pick(via_opts.get("n_rows"), via_layout.get("rows"), via_layout.get("n_rows"), vias.get("n_rows"), vias.get("rows"))
    cols = pick(via_opts.get("n_cols"), via_layout.get("cols"), via_layout.get("n_cols"), vias.get("n_cols"), vias.get("cols"))
    count = pick(via_opts.get("count"), via_layout.get("count"), vias.get("count"))
    if rows is None or cols is None:
        if count is None:
            raise ValueError("via geometry missing: provide project.vias.count (or rows/cols) or options.via_layout/via_coupon")
        try:
            n = int(count)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"invalid via count {count!r}") from exc
        if n < 1:
            raise ValueError(f"via count must be >= 1, got {n}")
        rows, cols = _factor_pair(n)
        assumptions.append(f"via rows/cols not specified: derived {int(rows)}x{int(cols)} from count={n}")
    try:
        rows_i, cols_i = int(rows), int(cols)
    except (TypeError, ValueError) as exc:
        raise ValueError("via rows/cols must be integers") from exc
    if rows_i < 1 or cols_i < 1:
        raise ValueError("via rows/cols must be >= 1")
    if count is not None and int(count) != rows_i * cols_i:
        raise ValueError(f"via count={count} does not match rows*cols={rows_i * cols_i}")
    pattern_raw = pick(via_opts.get("pattern"), via_layout.get("pattern"), vias.get("pattern"))
    if pattern_raw is None:
        arrangement = str(vias.get("arrangement") or vias.get("type") or "").lower()
        pattern = "staggered" if "stagger" in arrangement else "rect"
    else:
        pattern = str(pattern_raw)
    if pattern not in ("rect", "staggered"):
        raise ValueError(f"via pattern must be 'rect' or 'staggered', got {pattern!r}")

    pitch_x = pick(via_opts.get("pitch_x_m"), via_layout.get("pitch_x_m"), vias.get("pitch_x_m"), vias.get("pitch_m"), via_layout.get("pitch_m"))
    pitch_y = pick(via_opts.get("pitch_y_m"), via_layout.get("pitch_y_m"), vias.get("pitch_y_m"), vias.get("pitch_m"), via_layout.get("pitch_m"))
    if pitch_x is None:
        pitch_x = 1.0e-3
        assumptions.append("via pitch_x_m not specified: default 1.0 mm teaching value")
    if pitch_y is None:
        pitch_y = float(pitch_x)
        assumptions.append("via pitch_y_m not specified: set equal to pitch_x_m")

    diameter = pick(
        via_opts.get("finished_diameter_m"),
        via_layout.get("finished_diameter_m"),
        vias.get("finished_diameter_m"),
        vias.get("diameter_m"),
    )
    if diameter is None:
        raise ValueError("via finished_diameter_m is required (project.vias.finished_diameter_m or options.via_coupon/via_layout)")
    plating = pick(
        via_opts.get("plating_thickness_m"),
        via_layout.get("plating_thickness_m"),
        vias.get("plating_thickness_m"),
        vias.get("plating_m"),
    )
    if plating is None and vias.get("plating_thickness_um") is not None:
        plating = float(vias["plating_thickness_um"]) * 1e-6
    if plating is None:
        raise ValueError("via plating_thickness_m is required (project.vias.plating_m or options.via_coupon/via_layout)")
    barrel = pick(
        via_opts.get("barrel_length_m"),
        via_layout.get("barrel_length_m"),
        vias.get("barrel_length_m"),
        vias.get("length_m"),
        _requirements_value(project, "effective_barrel_length_m"),
    )
    if barrel is None:
        raise ValueError("via barrel_length_m is required (project.vias.length_m or options.via_coupon/via_layout)")

    copper_t = pick(
        via_opts.get("copper_thickness_m"),
        via_layout.get("copper_thickness_m"),
        options.get("copper_thickness_m"),
        winding.get("foil_thickness_m"),
    )
    if copper_t is None:
        copper_t = 35e-6
        assumptions.append("copper_thickness_m not specified: default 35 um teaching foil thickness")
    inlet = pick(via_opts.get("inlet_length_m"), via_layout.get("inlet_length_m"), vias.get("inlet_length_m"))
    if inlet is None:
        inlet = 3.0e-3
        assumptions.append("inlet_length_m not specified: default 3.0 mm coupon inlet")
    edge_margin = pick(via_opts.get("edge_margin_m"), via_layout.get("edge_margin_m"), vias.get("edge_margin_m"))
    if edge_margin is None:
        edge_margin = 1.2e-3
        assumptions.append("edge_margin_m not specified: default 1.2 mm coupon edge margin")

    d_f = _as_float(diameter)
    py_f = _as_float(pitch_y)
    if d_f is None or py_f is None:
        raise ValueError("via finished_diameter_m and pitch_y_m must be numeric")
    expected_pad_min = (rows_i - 1) * py_f + d_f + 0.3e-3
    pad_width = pick(via_opts.get("pad_width_m"), via_layout.get("pad_width_m"), vias.get("pad_width_m"))
    if pad_width is None:
        pad_width = max(4.0e-3, expected_pad_min)
        assumptions.append(f"pad_width_m not specified: auto {pad_width * 1e3:.3f} mm to fit via span plus teaching margin")
    total_current = pick(
        via_opts.get("total_current_a"),
        via_layout.get("total_current_a"),
        options.get("total_current_a"),
        vias.get("total_current_a"),
    )
    if total_current is None:
        total_current = 1.0
        assumptions.append("total_current_a not specified: default 1.0 A reference (linear DC conduction, scaling by I^2)")
    temp_c = pick(
        via_opts.get("temp_c"),
        via_layout.get("temp_c"),
        options.get("temperature_c"),
        vias.get("temperature_c"),
    )
    if temp_c is None:
        temp_c = 20.0
        assumptions.append("copper temperature not specified: default 20 degC")
    rho = pick(via_opts.get("rho_ohm_m"), via_layout.get("rho_ohm_m"), options.get("rho_ohm_m"))
    if rho is None:
        rho = COPPER_RHO_20_OHM_M
    mesh = pick(
        via_opts.get("mesh_size_m"),
        via_layout.get("mesh_size_m"),
        options.get("mesh_size_m"),
    )
    if mesh is None:
        mesh = 0.15e-3
        assumptions.append("mesh_size_m not specified: default 0.15 mm block mesh")
    arc = pick(via_opts.get("arc_max_deg"), via_layout.get("arc_max_deg"), options.get("arc_max_deg"))
    if arc is None:
        arc = 12.0
    precision = pick(options.get("precision"), 1e-9)
    min_angle = pick(options.get("min_angle_deg"), 25.0)
    coupon_id = str(via_opts.get("coupon_id") or f"studio-{project_slug}-r{rows_i}c{cols_i}-{pattern}")

    params: dict[str, Any] = {
        "coupon_id": coupon_id,
        "n_rows": rows_i,
        "n_cols": cols_i,
        "pitch_x_m": pitch_x,
        "pitch_y_m": pitch_y,
        "finished_diameter_m": diameter,
        "plating_thickness_m": plating,
        "barrel_length_m": barrel,
        "inlet_length_m": inlet,
        "pad_width_m": pad_width,
        "edge_margin_m": edge_margin,
        "copper_thickness_m": copper_t,
        "pattern": pattern,
        "total_current_a": total_current,
        "rho_ohm_m": rho,
        "temp_c": temp_c,
        "mesh_size_m": mesh,
        "arc_max_deg": arc,
        "precision": precision,
        "min_angle_deg": min_angle,
    }
    try:
        coupon = _coupon_from_spec(params)
    except Exception as exc:
        raise ValueError(f"invalid via coupon geometry/material derived from project/options: {exc}") from exc
    return params, coupon, assumptions


def _derive_ac_layers(project: Mapping[str, Any], options: Mapping[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    assumptions: list[str] = []
    explicit = options.get("layers")
    if explicit is not None:
        if not isinstance(explicit, (list, tuple)) or not explicit:
            raise ValueError("options.layers must be a non-empty list of layer mappings")
        layers: list[dict[str, Any]] = []
        default_gap = options.get("layer_gap_m")
        if default_gap is None and options.get("layer_gap_mm") is not None:
            default_gap = float(options["layer_gap_mm"]) * 1e-3
        for idx, item in enumerate(explicit):
            if not isinstance(item, Mapping):
                raise ValueError(f"options.layers[{idx}] must be a mapping")
            name = str(item.get("name") or f"L{idx + 1}")
            side = str(item.get("side") or ("primary" if name.upper().startswith("P") else "secondary" if name.upper().startswith("S") else "layer"))
            width = item.get("width_m")
            if width is None and item.get("width_mm") is not None:
                width = float(item["width_mm"]) * 1e-3
            thick = item.get("thickness_m")
            if thick is None and item.get("thickness_mm") is not None:
                thick = float(item["thickness_mm"]) * 1e-3
            if thick is None and item.get("thickness_um") is not None:
                thick = float(item["thickness_um"]) * 1e-6
            gap_below: float | None
            if idx == 0:
                gap_below = 0.0
            else:
                gap_raw = item.get("gap_below_m", item.get("gap_m", default_gap))
                if gap_raw is None:
                    gap_below = 0.2e-3
                    assumptions.append("layer gap not specified: default 0.2 mm layer-to-layer gap")
                else:
                    gap_below = _as_float(gap_raw)
            sign_raw = item.get("current_sign", item.get("sign", item.get("current_direction")))
            sign = None
            if sign_raw is not None:
                try:
                    sign = 1 if float(sign_raw) >= 0 else -1
                except (TypeError, ValueError) as exc:
                    raise ValueError(f"invalid current sign {sign_raw!r} for layer {name}") from exc
            if item.get("current_peak_a") is not None:
                val = _as_float(item["current_peak_a"])
                if val is None or val == 0.0:
                    raise ValueError(f"layer {name} current_peak_a must be non-zero finite")
                magnitude = abs(val)
                sign_from_val = 1 if val > 0 else -1
                if sign is None:
                    sign = sign_from_val if item.get("current_peak_a") is not None else 1
                basis = "options.layers current_peak_a (peak amplitude)"
            elif item.get("current_rms_a") is not None or item.get("current_a") is not None:
                raw_key = "current_rms_a" if item.get("current_rms_a") is not None else "current_a"
                val = _as_float(item[raw_key])
                if val is None or val == 0.0:
                    raise ValueError(f"layer {name} {raw_key} must be non-zero finite")
                magnitude = abs(val) * (math.sqrt(2.0) if raw_key == "current_rms_a" else 1.0)
                if sign is None:
                    sign = 1 if val > 0 else -1
                basis = f"options.layers {raw_key} converted to peak"
            else:
                raise ValueError(f"layer {name} requires current_rms_a or current_peak_a")
            layers.append(
                {
                    "order": idx + 1,
                    "name": name,
                    "side": side,
                    "width_m": _as_float(width),
                    "thickness_m": _as_float(thick),
                    "gap_below_m": gap_below,
                    "current_peak_a": float(sign) * magnitude,
                    "current_magnitude_a": magnitude,
                    "current_sign": int(sign),
                    "current_basis": basis,
                }
            )
        for layer in layers:
            if layer["width_m"] is None or layer["width_m"] <= 0:
                raise ValueError(f"layer {layer['name']} width_m must be positive finite")
            if layer["thickness_m"] is None or layer["thickness_m"] <= 0:
                raise ValueError(f"layer {layer['name']} thickness_m must be positive finite")
            if layer["gap_below_m"] is None or layer["gap_below_m"] < 0:
                raise ValueError(f"layer {layer['name']} gap_below_m must be finite >= 0")
        return layers, assumptions

    winding = project.get("winding") if isinstance(project.get("winding"), Mapping) else {}
    sequence = (
        options.get("layer_sequence")
        or options.get("sequence")
        or winding.get("layer_sequence")
        or winding.get("sequence")
    )
    if sequence is None or str(sequence).strip() == "":
        n_layers = options.get("layer_count") or winding.get("layer_count")
        if n_layers is None and isinstance(winding.get("layers"), int) and not isinstance(winding.get("layers"), bool):
            n_layers = winding.get("layers")
        if n_layers is None:
            raise ValueError("AC case generation requires project.winding.layer_sequence/sequence or options.layers")
        n_i = int(n_layers)
        if n_i < 1 or n_i > 64:
            raise ValueError(f"invalid layer count {n_layers!r}")
        tokens = [f"L{k + 1}" for k in range(n_i)]
        assumptions.append(f"winding sequence missing: generic layer names L1..L{n_i}")
    else:
        seq_text = re.sub(r"[\s,;|/_-]+", "", str(sequence))
        if not seq_text or not re.fullmatch(r"[A-Za-z]+", seq_text):
            raise ValueError(f"invalid winding layer sequence {sequence!r}")
        counts: dict[str, int] = {}
        tokens = []
        for ch in seq_text:
            key = ch.upper()
            counts[key] = counts.get(key, 0) + 1
            tokens.append(f"{key}{counts[key]}")
    width = options.get("foil_width_m")
    if width is None and options.get("foil_width_mm") is not None:
        width = float(options["foil_width_mm"]) * 1e-3
    if width is None:
        width = winding.get("foil_width_m")
    if width is None:
        raise ValueError("foil width missing: provide project.winding.foil_width_m or options.foil_width_m/layers")
    thick = options.get("foil_thickness_m")
    if thick is None and options.get("foil_thickness_um") is not None:
        thick = float(options["foil_thickness_um"]) * 1e-6
    if thick is None:
        thick = winding.get("foil_thickness_m")
    if thick is None:
        raise ValueError("foil thickness missing: provide project.winding.foil_thickness_m or options.foil_thickness_m/layers")
    width_f, thick_f = _as_float(width), _as_float(thick)
    if width_f is None or width_f <= 0:
        raise ValueError(f"invalid foil width {width!r}")
    if thick_f is None or thick_f <= 0:
        raise ValueError(f"invalid foil thickness {thick!r}")
    layer_gap = options.get("layer_gap_m")
    if layer_gap is None and options.get("layer_gap_mm") is not None:
        layer_gap = float(options["layer_gap_mm"]) * 1e-3
    if layer_gap is None:
        layer_gap = 0.2e-3
        if len(tokens) > 1:
            assumptions.append("interlayer gap not specified: default 0.2 mm (air/vacuum gap between foil layers)")
    gap_f = _as_float(layer_gap)
    if gap_f is None or gap_f < 0:
        raise ValueError(f"invalid layer_gap_m {layer_gap!r}")
    currents_map = winding.get("layer_currents_a") if isinstance(winding.get("layer_currents_a"), Mapping) else {}
    direction_map = winding.get("current_direction") if isinstance(winding.get("current_direction"), Mapping) else {}
    global_current_peak = options.get("current_peak_a")
    global_current_rms = options.get("current_rms_a")
    default_sign_assumed = False
    layers = []
    for idx, token in enumerate(tokens):
        side_char = token[0]
        side = "primary" if side_char == "P" else ("secondary" if side_char == "S" else "layer")
        if token in currents_map and currents_map[token] is not None:
            rms = _as_float(currents_map[token])
            if rms is None or rms == 0.0:
                raise ValueError(f"winding.layer_currents_a[{token!r}] must be non-zero finite")
            magnitude = abs(rms) * math.sqrt(2.0)
            basis = "project winding.layer_currents_a treated as RMS * sqrt(2) = peak"
            sign_from_value = 1 if rms > 0 else -1
        elif global_current_peak is not None:
            val = _as_float(global_current_peak)
            if val is None or val == 0.0:
                raise ValueError("options.current_peak_a must be non-zero finite")
            magnitude = abs(val)
            basis = "options.current_peak_a applied to all layers"
            sign_from_value = 1 if val > 0 else -1
        elif global_current_rms is not None:
            val = _as_float(global_current_rms)
            if val is None or val == 0.0:
                raise ValueError("options.current_rms_a must be non-zero finite")
            magnitude = abs(val) * math.sqrt(2.0)
            basis = "options.current_rms_a * sqrt(2) applied to all layers"
            sign_from_value = 1 if val > 0 else -1
        else:
            raise ValueError(f"missing RMS current for layer {token}; resolve design currents before AC analysis")
        if token in direction_map and direction_map[token] is not None:
            try:
                sign = 1 if float(direction_map[token]) >= 0 else -1
            except (TypeError, ValueError) as exc:
                raise ValueError(f"invalid winding.current_direction[{token!r}]={direction_map[token]!r}") from exc
        else:
            sign = sign_from_value
            if not default_sign_assumed:
                assumptions.append("winding.current_direction missing entries: default +1 sign (relative layer polarity unverified)")
                default_sign_assumed = True
        layers.append(
            {
                "order": idx + 1,
                "name": token,
                "side": side,
                "width_m": width_f,
                "thickness_m": thick_f,
                "gap_below_m": 0.0 if idx == 0 else gap_f,
                "current_peak_a": float(sign) * magnitude,
                "current_magnitude_a": magnitude,
                "current_sign": int(sign),
                "current_basis": basis,
            }
        )
    return layers, assumptions


def _ac_frequencies(project: Mapping[str, Any], options: Mapping[str, Any]) -> tuple[list[float], list[str]]:
    assumptions: list[str] = []
    raw: Any = options.get("frequencies_hz")
    if raw is None:
        raw = options.get("frequency_hz")
    if raw is None:
        raw = _requirements_value(project, "frequency_hz")
    if raw is None:
        raw = project.get("frequency_hz")
    if raw is None:
        raw = project.get("switching_frequency_hz")
    if raw is None:
        raw = list(DEFAULT_AC_FREQUENCIES_HZ)
        assumptions.append("AC frequencies not specified: default [100 kHz, 400 kHz] probe frequencies")
    if isinstance(raw, Mapping):
        raw = raw.get("value")
    values = list(raw) if isinstance(raw, (list, tuple)) else [raw]
    freqs: list[float] = []
    for item in values:
        f = _as_float(item)
        if f is None or f <= 0.0:
            raise ValueError(f"AC frequency must be positive finite Hz, got {item!r}")
        if f not in freqs:
            freqs.append(f)
    if not freqs:
        raise ValueError("at least one positive AC frequency is required")
    return sorted(freqs), assumptions


def _resolve_core(project: Mapping[str, Any], options: Mapping[str, Any]) -> tuple[dict[str, Any], list[str]]:
    assumptions: list[str] = []
    include_raw = options.get("include_core", False)
    if not isinstance(include_raw, bool):
        raise ValueError("options.include_core must be a boolean")
    proj_core = project.get("core") if isinstance(project.get("core"), Mapping) else {}
    gap_raw = options.get("core_gap_m", options.get("gap_m"))
    if gap_raw is None and include_raw:
        gap_raw = proj_core.get("gap_m")
    gap = None
    if gap_raw is not None:
        gap = _as_float(gap_raw)
        if gap is None or gap < 0:
            raise ValueError(f"core gap_m must be finite >= 0, got {gap_raw!r}")
    if include_raw:
        material = options.get("core_material") or proj_core.get("material")
        mu_r = proj_core.get("mu_r")
        core = {
            "present": True,
            "modeled": False,
            "material": str(material) if material is not None else None,
            "mu_r": _as_float(mu_r),
            "gap_m": gap if gap is not None else None,
            "note": "core/gap recorded as optional spec metadata only; existing 2D AC foil probes are air-box only (no core material / air-gap model) so live_supported=false",
        }
        assumptions.append("include_core=True: core/gap recorded for spec/traceability only; no existing FEMM live probe models core material or gap")
    else:
        core = {
            "present": False,
            "modeled": False,
            "material": None,
            "mu_r": None,
            "gap_m": None,
            "note": "air-box probe only; magnetic core and air gap not modeled (set include_core=True to record core/gap metadata, live_supported=false)",
        }
    return core, assumptions


def _ac_box_and_mesh(
    layers: list[dict[str, Any]], options: Mapping[str, Any]
) -> tuple[dict[str, float], dict[str, float], list[str]]:
    assumptions: list[str] = []
    n = len(layers)
    total_gap = sum(float(l["gap_below_m"]) for l in layers)
    total_thick = sum(float(l["thickness_m"]) for l in layers)
    stack_height = total_thick + total_gap
    half_y_cursor = -0.5 * stack_height
    for idx, layer in enumerate(layers):
        layer["y_center_m"] = half_y_cursor + 0.5 * float(layer["thickness_m"])
        half_y_cursor += float(layer["thickness_m"])
        if idx + 1 < n:
            half_y_cursor += float(layers[idx + 1]["gap_below_m"])
    max_width = max(float(l["width_m"]) for l in layers)
    half_x = options.get("box_half_x_m")
    if half_x is None:
        half_x = 0.5 * max_width + 10.0e-3
        assumptions.append("AC air box half_x_m not specified: width/2 + 10 mm (probe convention)")
    half_y = options.get("box_half_y_m")
    if half_y is None:
        half_y = max(10.0e-3, 0.5 * stack_height + 5.0e-3)
        assumptions.append("AC air box half_y_m not specified: max(10 mm, stack half-height + 5 mm)")
    hx, hy = _as_float(half_x), _as_float(half_y)
    if hx is None or hx <= 0 or hy is None or hy <= 0:
        raise ValueError("box_half_x_m/box_half_y_m must be positive finite")
    if hx <= 0.5 * max_width or hy <= 0.5 * stack_height:
        raise ValueError("AC air box must enclose all foil layers with positive clearance")
    min_thick = min(float(l["thickness_m"]) for l in layers)
    default_fine, default_coarse = _default_mesh_pair(min_thick)
    mesh_cu = _as_float(options.get("mesh_copper_m"))
    if mesh_cu is None:
        mesh_cu = default_fine
        assumptions.append(f"copper mesh not specified: {mesh_cu * 1e6:.3f} um (<= thickness/4)")
    mesh_cu_coarse = _as_float(options.get("mesh_copper_coarse_m"))
    if mesh_cu_coarse is None:
        mesh_cu_coarse = max(default_coarse, mesh_cu * 1.5)
    mesh_air = _as_float(options.get("mesh_air_m"))
    if mesh_air is None:
        mesh_air = 0.25e-3 if n >= 4 else 0.5e-3
        assumptions.append(f"air mesh not specified: {mesh_air * 1e3:g} mm")
    if mesh_cu <= 0 or mesh_cu_coarse <= mesh_cu or mesh_air <= 0:
        raise ValueError("AC mesh sizes must be positive with mesh_copper_coarse_m > mesh_copper_m")
    return {"half_x_m": hx, "half_y_m": hy}, {"copper_m": mesh_cu, "copper_coarse_m": mesh_cu_coarse, "air_m": mesh_air}, assumptions


def _multilayer_bridge_from_case(case: Mapping[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    """Return bridge config/entry for existing 4-layer probe or (None, reason)."""
    ac = case.get("ac") if isinstance(case.get("ac"), Mapping) else {}
    core = case.get("core") if isinstance(case.get("core"), Mapping) else {}
    if core.get("present"):
        return None, "core/gap requested: existing 2D AC foil probes are air-box only and do not model magnetic core material or air gap; use include_core=False for live air-box probe or Maxwell 3D/future core adapter"
    try:
        layers = _validate_ac_stack_spec(ac, float(case.get("frequency_hz")))
    except Exception as exc:
        return None, f"invalid multilayer stack spec: {exc}"
    n = len(layers)
    if n != 4:
        return None, (
            f"existing live multilayer probe (scripts/run_femm_ac_multilayer.py) supports exactly 4 layers (got {n}); "
            "use ac_mode='per_layer' for isolated single-foil live probes (ac_probe)"
        )
    widths = [l["width_m"] for l in layers]
    thicks = [l["thickness_m"] for l in layers]
    gaps = [layers[k]["gap_below_m"] for k in range(1, 4)]
    mags = [l["current_magnitude_a"] for l in layers]
    signs = tuple(l["current_sign"] for l in layers)
    if max(widths) - min(widths) > 1e-12 * max(widths):
        return None, "existing live multilayer probe requires equal foil width on all 4 layers"
    if max(thicks) - min(thicks) > 1e-12 * max(thicks):
        return None, "existing live multilayer probe requires equal foil thickness on all 4 layers"
    if max(gaps) - min(gaps) > 1e-12 * max(gaps) or min(gaps) <= 0:
        return None, "existing live multilayer probe requires equal positive layer gap on all 4 layers"
    if max(mags) - min(mags) > 1e-12 * max(mags):
        return None, "existing live multilayer probe requires equal |current_peak| on all 4 layers"
    if signs in ((1, 1, -1, -1), (-1, -1, 1, 1)):
        topology = "block"
    elif signs in ((1, -1, 1, -1), (-1, 1, -1, 1)):
        topology = "interleaved"
    else:
        return None, f"existing live multilayer probe supports only block [+,+,-,-] or interleaved [+,-,+,-] signs up to global sign flip; got {signs}"
    if ac.get("acsolver", 0) != 0:
        return None, "existing live multilayer probe config uses acsolver=0 (successive approximation); acsolver=1 not wired"
    temp_c = _as_float(ac.get("temperature_c", 20.0))
    if temp_c != 20.0:
        return None, f"existing live multilayer probe fixes rho at 20 degC (got temperature_c={temp_c!r}); use single-foil ac_probe per layer for other temperatures"
    width_mm = widths[0] * 1e3
    thick_mm = thicks[0] * 1e3
    gap_mm = gaps[0] * 1e3
    depth_m = float(ac["depth_m"])
    air = ac["air_box"]
    mesh = ac["mesh"]
    half_x_mm = float(air["half_x_m"]) * 1e3
    half_y_mm = float(air["half_y_m"]) * 1e3
    mesh_cu_mm = float(mesh["copper_m"]) * 1e3
    mesh_coarse_mm = float(mesh["copper_coarse_m"]) * 1e3
    mesh_air_mm = float(mesh["air_m"]) * 1e3
    stack_half = 0.5 * (4 * thick_mm + 3 * gap_mm)
    if not (mesh_cu_mm <= thick_mm and mesh_coarse_mm <= thick_mm and mesh_coarse_mm > mesh_cu_mm):
        return None, "mesh sizes incompatible with existing multilayer probe (need coarse > fine and both <= thickness)"
    if half_x_mm < 0.5 * width_mm + 1.0:
        return None, "air box half_x_mm leaves less than 1 mm lateral clearance (existing multilayer probe rule)"
    if half_y_mm < stack_half + 1.0:
        return None, "air box half_y_mm leaves less than 1 mm vertical clearance (existing multilayer probe rule)"
    frequency_hz = float(case["frequency_hz"])
    frequency_khz = frequency_hz / 1e3
    config = {
        "width_mm": width_mm,
        "thickness_mm": thick_mm,
        "layer_gap_mm": gap_mm,
        "n_layers": 4,
        "box_half_x_mm": half_x_mm,
        "box_half_y_mm": half_y_mm,
        "depth_m": depth_m,
        "current_per_layer_peak_a": mags[0],
        "rho_ohm_m": float(ac["rho_ohm_m"]),
        "temperature_c": 20.0,
        "mu_r": float(ac.get("mu_r", 1.0)),
        "mesh_copper_mm": mesh_cu_mm,
        "mesh_copper_coarse_mm": mesh_coarse_mm,
        "mesh_air_mm": mesh_air_mm,
        "frequencies_khz": [frequency_khz],
        "primary_frequency_khz": frequency_khz,
        "time_budget_s": None,
        "precision": float(ac.get("precision", 1e-9)),
        "min_angle_deg": float(ac.get("min_angle_deg", 30.0)),
        "acsolver": 0,
    }
    entry = {
        "case_id": str(case.get("case_id")),
        "topology": topology,
        "thickness_mm": thick_mm,
        "frequency_khz": frequency_khz,
        "frequency_hz": frequency_hz,
        "mesh_tag": "fine",
        "mesh_copper_mm": mesh_cu_mm,
        "role": "primary",
        "required": True,
    }
    return {"config": config, "entry": entry, "topology": topology}, None


def _case_live_capability(case: Mapping[str, Any]) -> tuple[bool, str | None]:
    ct = case.get("case_type")
    if ct in (CASE_TYPE_DC, CASE_TYPE_COUPLED):
        return True, None
    ac = case["ac"]
    model = ac.get("model")
    if model == "single_foil_isolated":
        core = case.get("core") if isinstance(case.get("core"), Mapping) else {}
        if core.get("present"):
            return False, "core/gap requested: existing 2D AC foil probe is air-box only (no core/gap model); set include_core=False for live air-box probe"
        try:
            _ac_spec_from_spec(ac.get("spec"))
        except Exception as exc:
            return False, f"invalid single-foil AC spec: {exc}"
        return True, None
    if model == "winding_section":
        if (case.get("core") or {}).get("present"):
            return False, "winding_section is an air-box section without a core/gap model"
        return True, None
    if model == "multilayer_stack":
        bridge, reason = _multilayer_bridge_from_case(case)
        if bridge is None:
            return False, reason
        if not _multilayer_script_path().is_file():
            return False, "scripts/run_femm_ac_multilayer.py not found (multilayer live bridge unavailable)"
        return True, None
    return False, f"unknown ac.model {model!r}"


def _multilayer_script_path() -> Path:
    return PROJECT_ROOT / "scripts" / "run_femm_ac_multilayer.py"


def _load_multilayer_probe_module() -> Any:
    path = _multilayer_script_path()
    if not path.is_file():
        raise FileNotFoundError(f"multilayer probe script not found: {path}")
    name = "planarmag_studio_femm_multilayer_bridge"
    mod = sys.modules.get(name)
    if mod is not None:
        return mod
    spec = importlib.util.spec_from_file_location(name, str(path))
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load multilayer probe module from {path}")
    module = importlib.util.module_from_spec(spec)
    # dataclasses resolve annotations through sys.modules[cls.__module__]; register before exec.
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    return module


def _project_ref(project: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "project_id": str(project.get("id") or project.get("project_id") or "project"),
        "name": project.get("name"),
        "schema_version": project.get("schema_version"),
    }


def _mixing_public(case_type: str) -> dict[str, Any]:
    return dict(_MIXING_POLICY[case_type])


def _make_via_case(
    case_type: str,
    project: Mapping[str, Any],
    project_slug: str,
    params: Mapping[str, Any],
    coupon: femm_adapter.FemmViaCoupon,
    assumptions: list[str],
) -> dict[str, Any]:
    layout = coupon.layout_mm()
    n_vias = coupon.n_rows * coupon.n_cols
    prefix = "dc" if case_type == CASE_TYPE_DC else "coupled"
    case_id = f"{prefix}-{project_slug}-r{coupon.n_rows}c{coupon.n_cols}-{coupon.pattern}"
    rho_eff = coupon.effective_resistivity()
    if case_type == CASE_TYPE_DC:
        tier = _TIER_BY_TYPE[CASE_TYPE_DC]
        solver = "FEMM 4.2 2-D planar current-flow (csolv, 0 Hz), fixed-0 V via walls + analytical barrel R"
        api = "planarmag.solvers.femm.adapter.solve_via_coupon"
        limitations = [
            "2-D planar DC current-flow (0 Hz): no skin/proximity/eddy-current AC copper loss.",
            "Via walls are fixed 0 V electrodes and barrel R is added analytically; no 3-D barrel geometry, antipad capacitance, dielectric or thermal model.",
            "L2 fixed-0 V surrogate target family (research only): never mix rows with coupled or AC research data in one dataset/target.",
            "Hardware NOT_RELEASED; research/teaching coupon only, not manufacturing/insulation/thermal qualification.",
        ]
    else:
        tier = _TIER_BY_TYPE[CASE_TYPE_COUPLED]
        solver = "FEMM 4.2 2-D planar current-flow (csolv, 0 Hz), multi-port conductance matrix + lumped series barrel R per via"
        api = "planarmag.solvers.femm.coupled.extract_port_conductance_matrix + solve_coupled_network + solve_femm_with_via_potentials"
        limitations = [
            "2-D planar DC current-flow (0 Hz) multi-port extraction (N+1 solves) plus constant lumped barrel resistor per via; isothermal.",
            "No AC skin/proximity/eddy loss, no 3-D barrel geometry, no antipad capacitance, no temperature rise or thermal feedback.",
            "Coupled research model only: K_geom/S/barrel loss must NEVER be mixed with the fixed-0 V L2 DC surrogate target or AC probe rows.",
            "Hardware NOT_RELEASED; research/teaching coupon only, not manufacturing/insulation/thermal qualification.",
        ]
    core = {
        "present": False,
        "modeled": False,
        "material": None,
        "mu_r": None,
        "gap_m": None,
        "note": "core/gap not applicable to 2D DC current-flow coupon (conduction model has no magnetic material)",
    }
    geometry = {
        "plane": "2D planar (FEMM current-flow problem)",
        "layer_count": 1,
        "layers": [
            {
                "order": 1,
                "name": "copper_sheet_1",
                "side": "planar",
                "thickness_m": coupon.copper_thickness_m,
                "width_m": coupon.pad_width_m,
                "pad_width_m": coupon.pad_width_m,
            }
        ],
        "via_array": {
            "n_rows": coupon.n_rows,
            "n_cols": coupon.n_cols,
            "n_vias": n_vias,
            "pattern": coupon.pattern,
            "pitch_x_m": coupon.pitch_x_m,
            "pitch_y_m": coupon.pitch_y_m,
            "finished_diameter_m": coupon.finished_diameter_m,
            "plating_thickness_m": coupon.plating_thickness_m,
            "barrel_length_m": coupon.barrel_length_m,
            "pad_width_m": coupon.pad_width_m,
            "inlet_length_m": coupon.inlet_length_m,
            "edge_margin_m": coupon.edge_margin_m,
        },
        "layout_mm": {
            "length_x_mm": layout["length_x_mm"],
            "width_y_mm": layout["width_y_mm"],
            "depth_mm": layout["depth_mm"],
        },
        "bbox_m": layout["bbox_m"],
        "note": "copper_thickness_m is the out-of-plane FEMM planar depth; 2-D sheet model only (no 3-D via barrel)",
    }
    materials = {
        "conductor": {
            "name": "copper",
            "rho_20_ohm_m": coupon.rho_ohm_m,
            "temperature_c": coupon.temp_c,
            "rho_effective_ohm_m": rho_eff,
            "sigma_s_per_m": 1.0 / rho_eff,
            "mu_r": 1.0,
        },
        "core": core,
    }
    layer_stack = [
        {
            "order": 1,
            "name": "copper_sheet_1",
            "side": "planar",
            "thickness_m": coupon.copper_thickness_m,
            "width_m": coupon.pad_width_m,
            "current_total_a": coupon.total_current_a,
        }
    ]
    case = {
        "schema_version": CASE_SCHEMA,
        "case_id": case_id,
        "case_type": case_type,
        "model_scope": _MODEL_SCOPE_BY_TYPE[case_type],
        "model_scope_label": _SCOPE_LABEL_BY_TYPE[case_type],
        "tier": tier,
        "solver": solver,
        "solver_api": api,
        "frequency_hz": 0.0,
        "is_l2_dc_target": case_type == CASE_TYPE_DC,
        "is_ac_research_probe": False,
        "may_enter_l2_dc_training": case_type == CASE_TYPE_DC,
        "mixing_policy": _mixing_public(case_type),
        "live_supported": True,
        "live_supported_reason": None,
        "hardware": HARDWARE,
        "project_ref": _project_ref(project),
        "current": {
            "total_current_a": coupon.total_current_a,
            "basis": "prescribed total current; linear DC conduction so scaling scales loss by I^2",
            "temperature_c": coupon.temp_c,
            "n_vias": n_vias,
        },
        "geometry": geometry,
        "materials": materials,
        "layer_stack": layer_stack,
        "core": core,
        "coupon": dict(params),
        "mesh": {
            "mesh_size_m": coupon.mesh_size_m,
            "arc_max_deg": coupon.arc_max_deg,
            "precision": coupon.precision,
            "min_angle_deg": coupon.min_angle_deg,
        },
        "assumptions": list(assumptions),
        "limitations": limitations,
    }
    return case


def _make_ac_single_case(
    project: Mapping[str, Any],
    project_slug: str,
    layer: Mapping[str, Any],
    frequency_hz: float,
    ac_options: Mapping[str, Any],
    core: Mapping[str, Any],
    layer_index_label: str,
) -> dict[str, Any]:
    width_m = float(layer["width_m"])
    thick_m = float(layer["thickness_m"])
    depth_m = _as_float(ac_options.get("depth_m")) or 1.0
    temp_c = _as_float(ac_options.get("temperature_c", 20.0))
    rho20 = _as_float(ac_options.get("rho_ohm_m")) or COPPER_RHO_20_OHM_M
    if temp_c is None:
        temp_c = 20.0
    rho_eff = copper_resistivity(temp_c, rho20)
    half_x = _as_float(ac_options.get("box_half_x_m")) or (0.5 * width_m + 10.0e-3)
    half_y = _as_float(ac_options.get("box_half_y_m")) or max(10.0e-3, 0.5 * thick_m + 5.0e-3)
    fine, coarse = _default_mesh_pair(thick_m, 0.015e-3, 0.025e-3)
    mesh_cu = _as_float(ac_options.get("mesh_copper_m")) or fine
    mesh_coarse = _as_float(ac_options.get("mesh_copper_coarse_m")) or max(coarse, mesh_cu * 1.4)
    mesh_air = _as_float(ac_options.get("mesh_air_m")) or 0.5e-3
    precision = _as_float(ac_options.get("precision")) or 1e-9
    min_angle = _as_float(ac_options.get("min_angle_deg")) or 30.0
    acsolver = int(ac_options.get("acsolver", 0))
    freq_tag = _safe_slug(f"{frequency_hz / 1e3:g}khz", 16)
    case_id = f"ac-{project_slug}-{layer_index_label}-foil-{freq_tag}"
    spec = {
        "spec_id": case_id,
        "width_m": width_m,
        "thickness_m": thick_m,
        "depth_m": depth_m,
        "box_half_x_m": half_x,
        "box_half_y_m": half_y,
        "mesh_copper_m": mesh_cu,
        "mesh_copper_coarse_m": mesh_coarse,
        "mesh_air_m": mesh_air,
        "rho_ohm_m": rho_eff,
        "mu_r": 1.0,
        "current_peak_a": float(layer["current_magnitude_a"]),
        "ac_frequencies_hz": [float(frequency_hz)],
        "precision": precision,
        "min_angle_deg": min_angle,
        "acsolver": acsolver,
        "circuit_name": "foil",
    }
    femm_ac_probe.FemmAcFoilSpec(**spec)  # validate early
    core_live_blocked = bool(core.get("present"))
    limitations = [
        "2-D planar time-harmonic magnetics (f>0) of one isolated copper foil in an air box (A=0); no magnetic core, vias, terminations or return conductor geometry.",
        "Captures skin effect and 2-D finite-width current crowding only; no 3-D end effects, core loss or thermal/insulation model.",
        "AC research probe only: never mix rows with L2 fixed-0 V DC training/target data or coupled DC rows.",
        "Hardware NOT_RELEASED; research/teaching coupon only.",
    ]
    if core_live_blocked:
        limitations.append("core/gap requested: existing air-box AC probe does not model core material or air gap; live run returns BLOCKED (spec metadata only).")
    assumptions = []
    if "default" in layer.get("current_basis", ""):
        assumptions.append(f"layer {layer['name']}: {layer['current_basis']}")
    case = {
        "schema_version": CASE_SCHEMA,
        "case_id": case_id,
        "case_type": CASE_TYPE_AC,
        "model_scope": _MODEL_SCOPE_BY_TYPE[CASE_TYPE_AC],
        "model_scope_label": _SCOPE_LABEL_BY_TYPE[CASE_TYPE_AC],
        "tier": _TIER_BY_TYPE[CASE_TYPE_AC],
        "solver": "FEMM 4.2 2-D planar time-harmonic magnetics (newdocument(0), mi_*/mo_*), single isolated foil",
        "solver_api": "planarmag.solvers.femm.ac_probe.simulate_ac_foil_case",
        "frequency_hz": float(frequency_hz),
        "is_l2_dc_target": False,
        "is_ac_research_probe": True,
        "may_enter_l2_dc_training": False,
        "mixing_policy": _mixing_public(CASE_TYPE_AC),
        "live_supported": not core_live_blocked,
        "live_supported_reason": (
            "core/gap requested: existing 2D AC foil probe is air-box only (no core/gap model)" if core_live_blocked else None
        ),
        "hardware": HARDWARE,
        "project_ref": _project_ref(project),
        "current": {
            "current_peak_a": float(layer["current_magnitude_a"]),
            "current_sign": int(layer["current_sign"]),
            "basis": layer.get("current_basis"),
            "frequency_hz": float(frequency_hz),
        },
        "geometry": {
            "plane": "2D planar (FEMM magnetics, planar extrusion)",
            "layer_count": 1,
            "stack_order": "single_layer",
            "layers": [
                {
                    "order": 1,
                    "name": str(layer["name"]),
                    "side": str(layer["side"]),
                    "width_m": width_m,
                    "thickness_m": thick_m,
                    "y_center_m": 0.0,
                    "current_peak_a": float(layer["current_peak_a"]),
                    "current_magnitude_a": float(layer["current_magnitude_a"]),
                    "current_sign": int(layer["current_sign"]),
                }
            ],
            "air_box": {"half_x_m": half_x, "half_y_m": half_y, "boundary": "A=0 homogeneous Dirichlet"},
            "depth_m": depth_m,
            "core_present": bool(core.get("present")),
            "gap_m": core.get("gap_m"),
        },
        "materials": {
            "conductor": {
                "name": "copper",
                "rho_20_ohm_m": rho20,
                "temperature_c": temp_c,
                "rho_effective_ohm_m": rho_eff,
                "sigma_s_per_m": 1.0 / rho_eff,
                "mu_r": 1.0,
            },
            "core": dict(core),
        },
        "layer_stack": [
            {
                "order": 1,
                "name": str(layer["name"]),
                "side": str(layer["side"]),
                "width_m": width_m,
                "thickness_m": thick_m,
                "current_peak_a": float(layer["current_peak_a"]),
                "current_sign": int(layer["current_sign"]),
            }
        ],
        "core": dict(core),
        "ac": {
            "model": "single_foil_isolated",
            "probe": "planarmag.solvers.femm.ac_probe.simulate_ac_foil_case",
            "spec": spec,
        },
        "mesh": {
            "copper_m": mesh_cu,
            "copper_coarse_m": mesh_coarse,
            "air_m": mesh_air,
            "precision": precision,
            "min_angle_deg": min_angle,
            "acsolver": acsolver,
        },
        "assumptions": assumptions,
        "limitations": limitations,
    }
    return case


def _make_ac_stack_case(
    project: Mapping[str, Any],
    project_slug: str,
    layers: list[dict[str, Any]],
    frequency_hz: float,
    ac_options: Mapping[str, Any],
    core: Mapping[str, Any],
    assumptions: list[str],
) -> dict[str, Any]:
    layers_copy = copy.deepcopy(layers)
    air_box, mesh, mesh_assumptions = _ac_box_and_mesh(layers_copy, ac_options)
    n_layers = len(layers_copy)
    depth_m = _as_float(ac_options.get("depth_m")) or 1.0
    if depth_m <= 0:
        raise ValueError("ac depth_m must be positive finite")
    temp_c = _as_float(ac_options.get("temperature_c", 20.0))
    if temp_c is None:
        temp_c = 20.0
    rho20 = _as_float(ac_options.get("rho_ohm_m")) or COPPER_RHO_20_OHM_M
    rho_eff = copper_resistivity(temp_c, rho20)
    precision = _as_float(ac_options.get("precision")) or 1e-9
    min_angle = _as_float(ac_options.get("min_angle_deg")) or 30.0
    acsolver = int(ac_options.get("acsolver", 0))
    mu_r = _as_float(ac_options.get("mu_r", 1.0)) or 1.0
    freq_tag = _safe_slug(f"{frequency_hz / 1e3:g}khz", 16)
    seq_tag = "-".join(str(l["name"]) for l in layers_copy)[:40]
    case_id = _safe_slug(f"ac-{project_slug}-n{n_layers}-{seq_tag}-stack-{freq_tag}", 120)
    # uniformity flags
    widths = [float(l["width_m"]) for l in layers_copy]
    thicks = [float(l["thickness_m"]) for l in layers_copy]
    gaps = [float(layers_copy[k]["gap_below_m"]) for k in range(1, n_layers)]
    mags = [float(l["current_magnitude_a"]) for l in layers_copy]
    uniform_width = (max(widths) - min(widths)) <= 1e-12 * max(widths)
    uniform_thick = (max(thicks) - min(thicks)) <= 1e-12 * max(thicks)
    uniform_gap = bool(gaps) and (max(gaps) - min(gaps)) <= 1e-12 * max(gaps)
    uniform_current = (max(mags) - min(mags)) <= 1e-12 * max(mags)
    stack_dict = {
        "layer_count": n_layers,
        "order": "bottom_to_top",
        "layers": [
            {
                "order": k + 1,
                "name": str(l["name"]),
                "side": str(l["side"]),
                "width_m": float(l["width_m"]),
                "thickness_m": float(l["thickness_m"]),
                "gap_below_m": float(l["gap_below_m"]),
                "y_center_m": float(l["y_center_m"]),
                "current_peak_a": float(l["current_peak_a"]),
                "current_magnitude_a": float(l["current_magnitude_a"]),
                "current_sign": int(l["current_sign"]),
            }
            for k, l in enumerate(layers_copy)
        ],
        "uniform_width": bool(uniform_width),
        "uniform_thickness": bool(uniform_thick),
        "uniform_gap": bool(uniform_gap),
        "uniform_current_magnitude": bool(uniform_current),
        "layer_gap_m": gaps[0] if uniform_gap else None,
    }
    ac: dict[str, Any] = {
        "model": "multilayer_stack",
        "probe": "scripts/run_femm_ac_multilayer.py::simulate_multilayer_case (4 equal layers block/interleaved only); other stacks dry-run spec only",
        "stack": stack_dict,
        "air_box": {
            "half_x_m": air_box["half_x_m"],
            "half_y_m": air_box["half_y_m"],
            "boundary": "A=0 homogeneous Dirichlet",
        },
        "depth_m": depth_m,
        "rho_ohm_m": rho_eff,
        "rho_20_ohm_m": rho20,
        "temperature_c": temp_c,
        "mu_r": mu_r,
        "mesh": mesh,
        "precision": precision,
        "min_angle_deg": min_angle,
        "acsolver": acsolver,
    }
    candidate = {
        "schema_version": CASE_SCHEMA,
        "case_id": case_id,
        "case_type": CASE_TYPE_AC,
        "model_scope": _MODEL_SCOPE_BY_TYPE[CASE_TYPE_AC],
        "frequency_hz": float(frequency_hz),
        "ac": ac,
        "core": dict(core),
    }
    bridge, bridge_reason = _multilayer_bridge_from_case(candidate)
    if bridge is not None and not _multilayer_script_path().is_file():
        bridge = None
        bridge_reason = "scripts/run_femm_ac_multilayer.py not found (multilayer live bridge unavailable)"
    ac["bridge"] = bridge
    ac["bridge_reason"] = bridge_reason
    live_supported = bridge is not None
    live_reason = bridge_reason
    if not live_supported:
        live_reason = (
            f"{bridge_reason}; stack spec is dry-run only — use ac_mode='per_layer' for isolated single-foil live probes "
            "or adjust the stack to the existing 4-layer equal-layer block/interleaved adapter"
        )
    limitations = [
        "2-D planar time-harmonic magnetics (f>0) foil-stack coupon in an air box (A=0); no magnetic core, vias, terminations or 3-D end effects.",
        "Existing live multilayer probe supports only 4 equal width/thickness/current layers at 20 degC with block [+,+,-,-] or interleaved [+,-,+,-] signs; other stacks are dry-run spec only (use ac_mode='per_layer' for isolated single-foil live probes).",
        "Captures skin/proximity eddy effects in 2-D stack only; no core loss, temperature/thermal or insulation model.",
        "AC research probe only: never mix rows with L2 fixed-0 V DC training/target data or coupled DC rows.",
        "Hardware NOT_RELEASED; research/teaching coupon only.",
    ]
    if core.get("present"):
        limitations.append("core/gap requested: existing air-box AC probe does not model core material or air gap; live run returns BLOCKED (spec metadata only).")
    if not live_supported and bridge_reason:
        limitations.append(f"live_supported=false reason: {bridge_reason}")
    all_assumptions = list(assumptions) + list(mesh_assumptions)
    if temp_c != 20.0 and n_layers == 4:
        all_assumptions.append("temperature_c != 20 degC: existing 4-layer live bridge fixed at 20 degC; use per-layer single-foil probes for other temperatures")
    case = {
        **candidate,
        "model_scope_label": _SCOPE_LABEL_BY_TYPE[CASE_TYPE_AC],
        "tier": _TIER_BY_TYPE[CASE_TYPE_AC],
        "solver": "FEMM 4.2 2-D planar time-harmonic magnetics (newdocument(0), mi_*/mo_*), multilayer foil stack",
        "solver_api": (
            "scripts/run_femm_ac_multilayer.py::simulate_multilayer_case"
            if live_supported
            else "dry-run spec only (no existing live probe for this stack/current/temperature combination)"
        ),
        "is_l2_dc_target": False,
        "is_ac_research_probe": True,
        "may_enter_l2_dc_training": False,
        "mixing_policy": _mixing_public(CASE_TYPE_AC),
        "live_supported": bool(live_supported),
        "live_supported_reason": live_reason,
        "hardware": HARDWARE,
        "project_ref": _project_ref(project),
        "current": {
            "current_basis": layers_copy[0].get("current_basis"),
            "layers": [
                {
                    "order": k + 1,
                    "name": str(l["name"]),
                    "current_peak_a": float(l["current_peak_a"]),
                    "current_magnitude_a": float(l["current_magnitude_a"]),
                    "current_sign": int(l["current_sign"]),
                }
                for k, l in enumerate(layers_copy)
            ],
            "frequency_hz": float(frequency_hz),
        },
        "geometry": {
            "plane": "2D planar (FEMM magnetics, planar extrusion)",
            "layer_count": n_layers,
            "stack_order": "bottom_to_top",
            "layers": [
                {
                    "order": k + 1,
                    "name": str(l["name"]),
                    "side": str(l["side"]),
                    "width_m": float(l["width_m"]),
                    "thickness_m": float(l["thickness_m"]),
                    "gap_below_m": float(l["gap_below_m"]),
                    "y_center_m": float(l["y_center_m"]),
                    "current_peak_a": float(l["current_peak_a"]),
                    "current_magnitude_a": float(l["current_magnitude_a"]),
                    "current_sign": int(l["current_sign"]),
                }
                for k, l in enumerate(layers_copy)
            ],
            "air_box": {
                "half_x_m": air_box["half_x_m"],
                "half_y_m": air_box["half_y_m"],
                "boundary": "A=0 homogeneous Dirichlet",
            },
            "depth_m": depth_m,
            "core_present": bool(core.get("present")),
            "gap_m": core.get("gap_m"),
            "research_topology": bridge.get("topology") if bridge else None,
        },
        "materials": {
            "conductor": {
                "name": "copper",
                "rho_20_ohm_m": rho20,
                "temperature_c": temp_c,
                "rho_effective_ohm_m": rho_eff,
                "sigma_s_per_m": 1.0 / rho_eff,
                "mu_r": 1.0,
            },
            "core": dict(core),
        },
        "layer_stack": [
            {
                "order": k + 1,
                "name": str(l["name"]),
                "side": str(l["side"]),
                "width_m": float(l["width_m"]),
                "thickness_m": float(l["thickness_m"]),
                "gap_below_m": float(l["gap_below_m"]),
                "y_center_m": float(l["y_center_m"]),
                "current_peak_a": float(l["current_peak_a"]),
                "current_sign": int(l["current_sign"]),
            }
            for k, l in enumerate(layers_copy)
        ],
        "core": dict(core),
        "mesh": {
            "copper_m": mesh["copper_m"],
            "copper_coarse_m": mesh["copper_coarse_m"],
            "air_m": mesh["air_m"],
            "precision": precision,
            "min_angle_deg": min_angle,
            "acsolver": acsolver,
        },
        "assumptions": all_assumptions,
        "limitations": limitations,
    }
    return case


def _normalize_kinds(raw: Any) -> list[str]:
    if isinstance(raw, str):
        items = [raw]
    elif isinstance(raw, (list, tuple)):
        items = list(raw)
    else:
        raise ValueError("options.kinds must be a string or list of strings")
    if not items:
        raise ValueError("options.kinds must not be empty")
    out: list[str] = []
    for item in items:
        key = str(item).strip().lower()
        if key not in _CASE_TYPE_ALIASES:
            raise ValueError(f"unknown FEMM case kind {item!r}; expected dc_current_flow / coupled_via_wall / ac_eddy_current")
        ct = _CASE_TYPE_ALIASES[key]
        if ct not in out:
            out.append(ct)
    return out


def list_femm_cases(project: Mapping[str, Any], options: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
    """Generate deterministic FEMM 2-D case specs from project/options."""
    if not isinstance(project, Mapping):
        raise ValueError("project must be a mapping (dict)")
    if options is None:
        options = {}
    if not isinstance(options, Mapping):
        raise ValueError("options must be a mapping or None")
    project_id = str(project.get("id") or project.get("project_id") or "project")
    slug = _safe_slug(project_id, 28)

    has_via_inputs = (
        isinstance(project.get("vias"), Mapping)
        or isinstance(options.get("via_coupon"), Mapping)
        or isinstance(options.get("via_layout"), Mapping)
    )
    has_ac_inputs = (
        isinstance(project.get("winding"), Mapping)
        or options.get("layers") is not None
        or options.get("layer_sequence") is not None
        or options.get("sequence") is not None
        or options.get("foil_width_m") is not None
        or options.get("foil_width_mm") is not None
    )
    if options.get("kinds") is None:
        kinds: list[str] = []
        if has_via_inputs:
            kinds.extend([CASE_TYPE_DC, CASE_TYPE_COUPLED])
        if has_ac_inputs:
            kinds.append(CASE_TYPE_AC)
        if not kinds:
            raise ValueError(
                "project/options provide no FEMM inputs: need project.vias or project.winding, or options.layers/via_coupon/via_layout"
            )
    else:
        kinds = _normalize_kinds(options.get("kinds"))
        if (CASE_TYPE_DC in kinds or CASE_TYPE_COUPLED in kinds) and not has_via_inputs:
            raise ValueError("DC/coupled case requested but no via data available (project.vias or options.via_coupon/via_layout)")
        if CASE_TYPE_AC in kinds and not has_ac_inputs:
            raise ValueError("AC case requested but no winding/layer data available (project.winding or options.layers)")

    default_mode = "winding" if project.get("design_schema") == "PM-V1-R2" else "stack"
    ac_mode = options.get("ac_mode", default_mode)
    if ac_mode not in ("stack", "per_layer", "both", "winding"):
        raise ValueError(f"invalid options.ac_mode {ac_mode!r}")

    cases: list[dict[str, Any]] = []
    if CASE_TYPE_DC in kinds or CASE_TYPE_COUPLED in kinds:
        params, coupon, via_assumptions = _build_via_coupon_spec(project, options, slug)
        for ct in kinds:
            if ct in (CASE_TYPE_DC, CASE_TYPE_COUPLED):
                cases.append(_make_via_case(ct, project, slug, params, coupon, via_assumptions))

    if CASE_TYPE_AC in kinds and ac_mode == "winding":
        from .design_state import resolve_design
        from .winding_ac import build_winding_case

        if options.get("include_core") or options.get("layers") is not None:
            raise ValueError("winding mode requires generated PCB layers in an air box")
        design = resolve_design(dict(project))
        for freq in _ac_frequencies(design["project"], options)[0]:
            cases.append(build_winding_case(design, frequency_hz=freq))
    elif CASE_TYPE_AC in kinds:
        layers, layer_assumptions = _derive_ac_layers(project, options)
        freqs, freq_assumptions = _ac_frequencies(project, options)
        core, core_assumptions = _resolve_core(project, options)
        ac_options = {
            "depth_m": options.get("depth_m"),
            "temperature_c": options.get("temperature_c", _as_float((project.get("winding") or {}).get("temperature_c") if isinstance(project.get("winding"), Mapping) else None) or 20.0),
            "rho_ohm_m": options.get("rho_ohm_m"),
            "box_half_x_m": options.get("box_half_x_m"),
            "box_half_y_m": options.get("box_half_y_m"),
            "mesh_copper_m": options.get("mesh_copper_m"),
            "mesh_copper_coarse_m": options.get("mesh_copper_coarse_m"),
            "mesh_air_m": options.get("mesh_air_m"),
            "precision": options.get("precision"),
            "min_angle_deg": options.get("min_angle_deg"),
            "acsolver": options.get("acsolver", 0),
            "mu_r": options.get("mu_r", 1.0),
        }
        if ac_options["acsolver"] not in (0, 1):
            raise ValueError("options.acsolver must be 0 or 1")
        if ac_options["precision"] is not None and not (0 < float(ac_options["precision"]) < 1):
            raise ValueError("options.precision must be in (0, 1)")
        if ac_options["min_angle_deg"] is not None and not (10.0 <= float(ac_options["min_angle_deg"]) <= 34.0):
            raise ValueError("options.min_angle_deg must be within [10, 34]")
        all_assumptions = list(layer_assumptions) + list(freq_assumptions) + list(core_assumptions)
        n_layers = len(layers)
        for freq in freqs:
            if ac_mode in ("stack", "both"):
                if n_layers == 1:
                    # A single-layer stack is exactly the existing isolated single-foil probe model.
                    layer = layers[0]
                    cases.append(
                        _make_ac_single_case(
                            project, slug, layer, freq, ac_options, core, f"L1-{_safe_slug(layer['name'], 16)}"
                        )
                    )
                else:
                    cases.append(
                        _make_ac_stack_case(project, slug, layers, freq, ac_options, core, all_assumptions)
                    )
            if ac_mode == "per_layer" or (ac_mode == "both" and n_layers > 1):
                for idx, layer in enumerate(layers):
                    cases.append(
                        _make_ac_single_case(
                            project, slug, layer, freq, ac_options, core, f"L{idx + 1}-{_safe_slug(layer['name'], 16)}"
                        )
                    )

    ids = [c["case_id"] for c in cases]
    if len(set(ids)) != len(ids):
        raise ValueError(f"duplicate case ids generated: {ids}")
    for case in cases:
        case["input_hash"] = case_input_hash(case)
    return _clean_json(cases)


# ---------------------------------------------------------------------------
# Live execution helpers
# ---------------------------------------------------------------------------
class _CaseTimeout(RuntimeError):
    """Cooperative case deadline exceeded."""


class _LockBusy(RuntimeError):
    """Shared FEMM lock is held by another process / stale lock."""


def _empty_metrics() -> dict[str, Any]:
    return {
        "mesh_nodes": None,
        "mesh_elements": None,
        "energy_j": None,
        "resistance_ohm": None,
        "reactance_ohm": None,
        "inductance_h": None,
        "loss_w": None,
        "p_sheet_w": None,
        "p_barrel_w": None,
        "f_r": None,
        "sharing_factor": None,
        "geometry_factor_total": None,
        "geometry_factor_sheet": None,
        "r_sheet_eff_ohm": None,
        "r_barrel_eff_ohm": None,
        "r_total_eff_ohm": None,
        "via_current_max_over_mean": None,
        "via_current_min_over_mean": None,
        "total_current_a": None,
        "current_peak_a": None,
        "temperature_c": None,
    }


def _headline_metrics(metrics: Any) -> dict[str, Any] | None:
    if not isinstance(metrics, Mapping):
        return None
    keys = ("mesh_nodes", "mesh_elements", "energy_j", "resistance_ohm", "reactance_ohm", "inductance_h", "loss_w", "f_r", "sharing_factor", "geometry_factor_total")
    return {k: metrics.get(k) for k in keys}


def _check_deadline(deadline: float, stage: str, timeout_s: float) -> None:
    if time.monotonic() > deadline:
        raise _CaseTimeout(f"case timeout {timeout_s:g}s exceeded at stage {stage}")


def _compact_preflight(pf: Mapping[str, Any]) -> dict[str, Any]:
    checks = pf.get("checks") if isinstance(pf.get("checks"), list) else []
    failed = [c for c in checks if isinstance(c, Mapping) and c.get("status") == "FAIL"]
    warns = [c for c in checks if isinstance(c, Mapping) and c.get("status") == "WARN"]
    return {
        "ok": bool(pf.get("ok")),
        "status": pf.get("status"),
        "failed_checks": [str(c.get("name")) for c in failed],
        "warn_checks": [str(c.get("name")) for c in warns],
        "diagnostics": [str(d) for d in (pf.get("diagnostics") or [])][:8],
    }


def _lock_wait_and_info(lock_path: Path, lock_wait_s: float) -> dict[str, Any]:
    """Bounded poll for shared lock file disappearance (read-only)."""
    deadline = time.monotonic() + max(0.0, float(lock_wait_s))
    state = _lock_state(lock_path)
    while state.get("exists") and time.monotonic() < deadline:
        time.sleep(min(0.25, max(0.05, deadline - time.monotonic())))
        state = _lock_state(lock_path)
    return state


def _open_session_bounded(deadline: float, timeout_s: float, lock_wait_s: float) -> Any:
    """Open existing adapter.FemmSession with bounded lock wait; never touches other processes."""
    lock_path = _adapter_lock_path()
    if lock_path.exists():
        wait_budget = max(0.0, min(float(lock_wait_s), max(0.0, deadline - time.monotonic())))
        state = _lock_wait_and_info(lock_path, wait_budget)
        if state.get("exists"):
            holder = f"pid={state.get('holder_pid')} alive={state.get('holder_alive')} age={state.get('age_s')}s"
            raise _LockBusy(
                f"FEMM shared lock is busy/stale at {lock_path} ({holder}); waited {wait_budget:g}s; "
                "not starting a concurrent FEMM session and not deleting lock files"
            )
    if time.monotonic() > deadline:
        raise _CaseTimeout(f"case timeout {timeout_s:g}s exceeded before session open")
    lock_cls = getattr(femm_adapter, "_FemmFileLock", None)
    old_timeout = getattr(lock_cls, "timeout_s", None)
    remaining = max(1.0, deadline - time.monotonic())
    try:
        if lock_cls is not None and old_timeout is not None:
            lock_cls.timeout_s = min(float(old_timeout), remaining)
        session = femm_adapter.FemmSession()
        session.__enter__()
        return session
    finally:
        if lock_cls is not None and old_timeout is not None:
            lock_cls.timeout_s = old_timeout


def _prepare_temp_dir(temp_root: Path, run_id: str) -> Path:
    temp_root.mkdir(parents=True, exist_ok=True)
    base = temp_root / f"{_safe_slug(run_id, 80)}_tmp"
    candidate = base
    suffix = 1
    while True:
        try:
            candidate.mkdir(parents=False, exist_ok=False)
            return candidate
        except FileExistsError:
            suffix += 1
            candidate = temp_root / f"{_safe_slug(run_id, 80)}_tmp_{suffix}"


def _collect_manifest(run_temp: Path) -> list[dict[str, Any]]:
    files: list[dict[str, Any]] = []
    if not run_temp.exists():
        return files
    for path in sorted(run_temp.rglob("*")):
        if path.is_file():
            try:
                size = int(path.stat().st_size)
                digest = _sha256_file(path)
            except Exception:
                size = None
                digest = None
            files.append(
                {
                    "name": path.relative_to(run_temp).as_posix(),
                    "bytes": size,
                    "sha256": digest,
                    "deleted": False,
                }
            )
    return files


def _cleanup_temp_dir(run_temp: Path) -> dict[str, Any]:
    existed_before = run_temp.exists()
    manifest = _collect_manifest(run_temp)
    try:
        shutil.rmtree(run_temp, ignore_errors=True)
    except Exception:
        pass
    still_there = run_temp.exists()
    for item in manifest:
        item["deleted"] = not (run_temp / item["name"]).exists()
    total = sum(int(i["bytes"] or 0) for i in manifest)
    return {
        "temp_dir": str(run_temp),
        "temp_dir_existed": bool(existed_before),
        "files": manifest,
        "file_count": len(manifest),
        "total_bytes": int(total),
        "all_deleted": bool((not still_there) and all(i["deleted"] for i in manifest)),
        "temp_dir_exists_after_cleanup": bool(still_there),
        "policy": "raw FEMM temp files are staged under <temp_root>/<run_id>_tmp, SHA-256 listed before deletion; only compact JSON kept",
    }


def _allocate_run_dir(
    out_dir: str | os.PathLike[str] | None,
    root: str | os.PathLike[str] | None,
    run_id: str,
    case_id: str,
) -> Path:
    if out_dir is None:
        root_path = Path(root).resolve() if root is not None else PROJECT_ROOT
        base = root_path / "artifacts" / "v1_studio" / "femm_runs" / _safe_slug(case_id, 64) / run_id
    else:
        base = Path(os.fspath(out_dir))
        if base.exists():
            base = base / f"run_{run_id}"
    base = base.resolve() if base.is_absolute() else (Path.cwd() / base).resolve()
    candidate = base
    suffix = 1
    while True:
        try:
            candidate.mkdir(parents=True, exist_ok=False)
            return candidate
        except FileExistsError:
            suffix += 1
            candidate = base.parent / f"{base.name}_{suffix}"


def _allocate_sweep_dir(out_root: Path, run_id: str) -> Path:
    out_root = out_root.resolve() if out_root.is_absolute() else (Path.cwd() / out_root).resolve()
    if not out_root.exists():
        out_root.mkdir(parents=True, exist_ok=False)
        return out_root
    candidate = out_root / f"sweep_{run_id}"
    suffix = 1
    while True:
        try:
            candidate.mkdir(parents=False, exist_ok=False)
            return candidate
        except FileExistsError:
            suffix += 1
            candidate = out_root / f"sweep_{run_id}_{suffix}"


def _new_run_id(tag: str) -> str:
    return f"{_compact_utc()}_{_safe_slug(tag, 28)}_{uuid.uuid4().hex[:6]}"


def _finalize_result(result: dict[str, Any], out_path: Path, start_perf: float) -> dict[str, Any]:
    finished = _utcnow()
    result.setdefault("timestamps_utc", {})
    result["timestamps_utc"]["finished"] = finished
    result["timestamps_utc"]["elapsed_s"] = round(max(0.0, time.perf_counter() - start_perf), 4)
    result_path = out_path / "result.json"
    result["artifact"] = {"json": str(result_path)}
    result = _clean_json(result)
    meta = _write_json_atomic(result_path, result)
    result["artifact"] = meta
    return _clean_json(result)


# ---------------------------------------------------------------------------
# Live solvers (each returns a patch dict merged into the result record)
# ---------------------------------------------------------------------------
def _solve_live_dc(case: Mapping[str, Any], run_temp: Path, session: Any, deadline: float, timeout_s: float) -> dict[str, Any]:
    coupon = _coupon_from_spec(case["coupon"])
    raw_dir = run_temp / "dc_coupon"
    _check_deadline(deadline, "before_dc_solve", timeout_s)
    adapter_res = femm_adapter.solve_via_coupon(coupon, raw_dir, session=session, write_artifacts=True)
    _check_deadline(deadline, "after_dc_solve", timeout_s)
    if not isinstance(adapter_res, Mapping):
        raise RuntimeError(f"adapter.solve_via_coupon returned {type(adapter_res).__name__}, expected mapping")
    m = adapter_res.get("metrics") if isinstance(adapter_res.get("metrics"), Mapping) else {}
    mesh_src = adapter_res.get("mesh") if isinstance(adapter_res.get("mesh"), Mapping) else {}
    nodes = _as_int(mesh_src.get("reported_nodes"))
    elements = _as_int(mesh_src.get("reported_elements"))
    checks = {
        "adapter_status_passed": adapter_res.get("status") == "PASSED",
        "adapter_converged": adapter_res.get("converged") is True,
        "current_balance_ok": _finite_lt(m.get("i_in_residual_rel"), 1e-5),
        "kcl_via_ok": _finite_lt(m.get("kcl_via_residual_rel"), 1e-5),
        "p_sheet_nonnegative": _finite_ge(m.get("p_sheet_w"), 0.0),
        "mesh_reported": bool(nodes is not None and nodes > 0 and elements is not None and elements > 0),
    }
    passed = all(checks.values())
    i_total = float(coupon.total_current_a)
    r_total = _as_float(m.get("r_total_eff_ohm"))
    r_barrel = _as_float(m.get("r_barrel_eff_ohm"))
    p_sheet = _as_float(m.get("p_sheet_w"))
    p_barrel = r_barrel * i_total * i_total if r_barrel is not None else None
    p_total = r_total * i_total * i_total if r_total is not None else None
    metrics = _empty_metrics()
    metrics.update(
        {
            "mesh_nodes": nodes,
            "mesh_elements": elements,
            "energy_j": None,
            "resistance_ohm": r_total,
            "loss_w": p_total,
            "p_sheet_w": p_sheet,
            "p_barrel_w": p_barrel,
            "sharing_factor": _as_float(m.get("sharing_factor")),
            "geometry_factor_total": _as_float(m.get("geometry_factor_total")),
            "geometry_factor_sheet": _as_float(m.get("geometry_factor_sheet")),
            "r_sheet_eff_ohm": _as_float(m.get("r_sheet_eff_ohm")),
            "r_barrel_eff_ohm": r_barrel,
            "r_total_eff_ohm": r_total,
            "via_current_max_over_mean": _as_float(m.get("via_current_max_over_mean")),
            "via_current_min_over_mean": _as_float(m.get("via_current_min_over_mean")),
            "total_current_a": i_total,
            "temperature_c": float(coupon.temp_c),
        }
    )
    return {
        "status": "VERIFIED_LIVE_DC" if passed else "FAILED",
        "checks": checks,
        "mesh": {
            "nodes": nodes,
            "elements": elements,
            "settings": case.get("mesh"),
            "note": "nodes/elements from adapter result.mesh.reported_nodes/reported_elements",
        },
        "metrics": metrics,
        "solver": {
            "name": str(adapter_res.get("solver") or "FEMM current-flow (csolv) 2-D planar"),
            "version": str(adapter_res.get("solver_version") or _solver_version_string()),
            "api": "planarmag.solvers.femm.adapter.solve_via_coupon (FemmSession)",
            "tier": _TIER_BY_TYPE[CASE_TYPE_DC],
        },
        "source_result_summary": {
            "status": adapter_res.get("status"),
            "converged": adapter_res.get("converged"),
            "solver": adapter_res.get("solver"),
            "solver_version": adapter_res.get("solver_version"),
            "physics": adapter_res.get("physics"),
            "tier": adapter_res.get("tier"),
            "problem_info": adapter_res.get("problem_info"),
            "mesh": {"reported_nodes": nodes, "reported_elements": elements},
            "metrics_headline": _headline_metrics(metrics),
            "via_currents_a": adapter_res.get("via_currents_a"),
        },
    }


def _solve_live_coupled(case: Mapping[str, Any], run_temp: Path, session: Any, deadline: float, timeout_s: float) -> dict[str, Any]:
    coupon = _coupon_from_spec(case["coupon"])
    raw_extract = run_temp / "coupled_extraction"
    raw_direct = run_temp / "coupled_direct"
    _check_deadline(deadline, "before_coupled_extraction", timeout_s)
    extraction = femm_coupled.extract_port_conductance_matrix(coupon, session=session, artifact_dir=raw_extract)
    _check_deadline(deadline, "after_coupled_extraction", timeout_s)
    if not isinstance(extraction, Mapping):
        raise RuntimeError("extract_port_conductance_matrix returned non-mapping")
    r_b = float(coupon.analytical()["single_via_r_dc_ohm"])
    r_b_alt = femm_coupled.via_dc_resistance(
        coupon.finished_diameter_m, coupon.plating_thickness_m, coupon.barrel_length_m, coupon.effective_resistivity()
    )
    r_b_consistent = abs(r_b - r_b_alt) <= 1e-12 * max(r_b, 1e-30)
    coupled_net = femm_coupled.solve_coupled_network(extraction["conductance_s"], r_b, coupon.total_current_a)
    direct_coupon = replace(coupon, coupon_id=f"{coupon.coupon_id}-coupled-direct")
    _check_deadline(deadline, "before_coupled_direct", timeout_s)
    direct = femm_coupled.solve_femm_with_via_potentials(
        direct_coupon,
        coupled_net["via_electrode_potentials_v"],
        raw_direct,
        session=session,
        write_artifacts=True,
    )
    _check_deadline(deadline, "after_coupled_direct", timeout_s)
    if not isinstance(direct, Mapping):
        raise RuntimeError("solve_femm_with_via_potentials returned non-mapping")
    ec = extraction.get("checks") if isinstance(extraction.get("checks"), Mapping) else {}
    nc = coupled_net.get("checks") if isinstance(coupled_net.get("checks"), Mapping) else {}
    i_total = float(coupon.total_current_a)
    i_direct = [float(x) for x in (direct.get("via_currents_a") or [])]
    i_coupled = [float(x) for x in coupled_net.get("via_currents_a", [])]
    if len(i_direct) != len(i_coupled):
        raise RuntimeError(
            f"direct FEMM via current count {len(i_direct)} does not match coupled network count {len(i_coupled)}"
        )
    max_abs_diff = max((abs(a - b) for a, b in zip(i_direct, i_coupled)), default=0.0)
    via_rel = max_abs_diff / i_total
    direct_metrics = direct.get("metrics") if isinstance(direct.get("metrics"), Mapping) else {}
    p_sheet_rel = _safe_rel_diff(direct_metrics.get("p_sheet_w"), coupled_net.get("p_sheet_w"))
    v_in_rel = _safe_rel_diff(direct_metrics.get("v_in_v"), coupled_net.get("v_in_v"))
    direct_tol = 1e-2
    checks = {
        "barrel_r_consistent_with_analytical": bool(r_b_consistent),
        "extraction_reciprocity_ok": _finite_lt(ec.get("reciprocity_rel"), 1e-2),
        "extraction_row_sum_ok": _finite_lt(ec.get("row_sum_sym_rel"), 1e-4),
        "extraction_passivity_ok": bool(ec.get("passivity_ok") is True and ec.get("vv_positive_definite_ok") is True),
        "extraction_block_power_ok": _finite_lt(ec.get("max_block_vs_driven_power_rel"), 1e-2),
        "extraction_mesh_consistent": bool(ec.get("same_mesh_counts_all_ports") is True),
        "coupled_kcl_ok": bool(nc.get("kcl_ok") is True),
        "coupled_energy_ok": bool(nc.get("energy_ok") is True),
        "coupled_power_identity_ok": bool(nc.get("power_identity_ok") is True),
        "coupled_barrel_law_ok": bool(nc.get("barrel_law_ok") is True),
        "coupled_non_negativity_ok": bool(nc.get("non_negativity_ok") is True),
        "direct_femm_status_ok": direct.get("status") == "PASSED",
        "direct_via_currents_agree_ok": bool(via_rel < direct_tol),
        "direct_sheet_loss_agree_ok": bool(p_sheet_rel is not None and p_sheet_rel < direct_tol),
        "direct_vin_agree_ok": bool(v_in_rel is not None and v_in_rel < direct_tol),
    }
    passed = all(checks.values())
    coupled_m = femm_coupled.coupon_resistance_metrics(
        coupon, coupled_net["via_currents_a"], coupled_net["p_sheet_w"], p_barrel_w=coupled_net["p_barrel_w"]
    )
    ext_mesh = extraction.get("mesh") if isinstance(extraction.get("mesh"), Mapping) else {}
    nodes = _as_int(ext_mesh.get("reported_nodes"))
    elements = _as_int(ext_mesh.get("reported_elements"))
    metrics = _empty_metrics()
    metrics.update(
        {
            "mesh_nodes": nodes,
            "mesh_elements": elements,
            "energy_j": None,
            "resistance_ohm": _as_float(coupled_m.get("r_total_eff_ohm")),
            "loss_w": _as_float(coupled_m.get("p_total_w")),
            "p_sheet_w": _as_float(coupled_m.get("p_sheet_w")),
            "p_barrel_w": _as_float(coupled_m.get("p_barrel_w")),
            "sharing_factor": _as_float(coupled_m.get("sharing_factor")),
            "geometry_factor_total": _as_float(coupled_m.get("geometry_factor_total")),
            "geometry_factor_sheet": _as_float(coupled_m.get("geometry_factor_sheet")),
            "r_sheet_eff_ohm": _as_float(coupled_m.get("r_sheet_eff_ohm")),
            "r_barrel_eff_ohm": _as_float(coupled_m.get("r_barrel_eff_ohm")),
            "r_total_eff_ohm": _as_float(coupled_m.get("r_total_eff_ohm")),
            "via_current_max_over_mean": _as_float(coupled_m.get("via_current_max_over_mean")),
            "via_current_min_over_mean": _as_float(coupled_m.get("via_current_min_over_mean")),
            "total_current_a": i_total,
            "temperature_c": float(coupon.temp_c),
        }
    )
    agreement = {
        "max_abs_via_current_diff_a": float(max_abs_diff),
        "max_via_current_diff_rel_i_total": float(via_rel),
        "p_sheet_direct_w": _as_float(direct_metrics.get("p_sheet_w")),
        "p_sheet_network_w": _as_float(coupled_net.get("p_sheet_w")),
        "p_sheet_rel_diff": p_sheet_rel,
        "v_in_direct_v": _as_float(direct_metrics.get("v_in_v")),
        "v_in_network_v": _as_float(coupled_net.get("v_in_v")),
        "v_in_rel_diff": v_in_rel,
        "tolerance_rel": direct_tol,
    }
    return {
        "status": "VERIFIED_LIVE_DC" if passed else "FAILED",
        "checks": checks,
        "mesh": {
            "nodes": nodes,
            "elements": elements,
            "settings": case.get("mesh"),
            "same_counts_all_ports": bool(ec.get("same_mesh_counts_all_ports") is True),
            "per_port_nodes": ext_mesh.get("per_port_nodes"),
            "per_port_elements": ext_mesh.get("per_port_elements"),
        },
        "metrics": metrics,
        "solver": {
            "name": "FEMM current-flow (csolv) 2-D planar + multi-port coupled barrel network",
            "version": _solver_version_string(),
            "api": "coupled.extract_port_conductance_matrix + solve_coupled_network + solve_femm_with_via_potentials (FemmSession)",
            "tier": _TIER_BY_TYPE[CASE_TYPE_COUPLED],
        },
        "source_result_summary": {
            "extraction": {
                "n_solves": extraction.get("n_solves"),
                "checks": dict(ec),
                "mesh": {"reported_nodes": nodes, "reported_elements": elements},
            },
            "coupled_network": {
                "status": coupled_net.get("status"),
                "converged": coupled_net.get("converged"),
                "v_in_v": coupled_net.get("v_in_v"),
                "r_eq_ohm": coupled_net.get("r_eq_ohm"),
                "via_currents_a": coupled_net.get("via_currents_a"),
                "via_electrode_potentials_v": coupled_net.get("via_electrode_potentials_v"),
                "checks": dict(nc),
            },
            "direct_femm_check": {
                "status": direct.get("status"),
                "converged": direct.get("converged"),
                "metrics": dict(direct_metrics),
                "via_currents_a": i_direct,
                "problem_info": direct.get("problem_info"),
            },
            "agreement": agreement,
            "metrics_headline": _headline_metrics(metrics),
        },
    }


def _solve_live_ac_single(case: Mapping[str, Any], run_temp: Path, session: Any, deadline: float, timeout_s: float) -> dict[str, Any]:
    spec = _ac_spec_from_spec(case["ac"]["spec"])
    work = run_temp / "ac_single"
    _check_deadline(deadline, "before_ac_single_solve", timeout_s)
    rec = femm_ac_probe.simulate_ac_foil_case(
        spec,
        float(case["frequency_hz"]),
        work,
        session=session,
        case_id=case["case_id"],
        mesh_copper_m=spec.mesh_copper_m,
    )
    _check_deadline(deadline, "after_ac_single_solve", timeout_s)
    if not isinstance(rec, Mapping):
        raise RuntimeError("ac_probe.simulate_ac_foil_case returned non-mapping")
    try:
        imp = rec["impedance"]
        r_ac = _as_float(imp["re_ohm"])
        x_eq = _as_float(imp["im_ohm"])
        losses = rec["losses"]
        checks_src = rec["checks"]
        mesh_src = rec["mesh"]
        nodes = _as_int(mesh_src["nodes"])
        elements = _as_int(mesh_src["elements"])
        cur_res = _as_float(checks_src["current_residual_rel"])
        pow_res = _as_float(checks_src["power_identity_rel"])
        loss_w = _as_float(losses["resistive_loss_block_integral_w"])
        energy_j = _as_float(losses["magnetic_energy_block_integral_j"])
        ind_h = _as_float(imp.get("equivalent_inductance_from_X_h"))
    except (KeyError, TypeError, ValueError) as exc:
        raise femm_ac_probe.FemmAcProbeError("readout", f"incomplete AC readout fields: {exc}", str(case["case_id"])) from exc
    r_dc = spec.r_dc_analytic_ohm
    ratio = r_ac / r_dc if (r_ac is not None and r_dc > 0) else None
    freq = float(case["frequency_hz"])
    # Eddy currents cannot lower AC resistance below the DC value; allow tiny numerical slack.
    threshold = 1.0 - 1e-6
    checks = {
        "finite_impedance": bool(r_ac is not None and x_eq is not None),
        "current_matches_prescribed": bool(cur_res is not None and cur_res <= 1e-5),
        "block_loss_power_identity": bool(pow_res is not None and pow_res <= 1e-5),
        "r_ac_not_below_r_dc": bool(ratio is not None and ratio > threshold),
        "mesh_reported": bool(nodes is not None and nodes > 0 and elements is not None and elements > 0),
    }
    passed = all(checks.values())
    metrics = _empty_metrics()
    metrics.update(
        {
            "mesh_nodes": nodes,
            "mesh_elements": elements,
            "energy_j": energy_j,
            "resistance_ohm": r_ac,
            "reactance_ohm": x_eq,
            "inductance_h": ind_h,
            "loss_w": loss_w,
            "f_r": ratio,
            "current_peak_a": float(spec.current_peak_a),
            "temperature_c": None,
        }
    )
    return {
        "status": "VERIFIED_LIVE_AC" if passed else "FAILED",
        "checks": checks,
        "mesh": {"nodes": nodes, "elements": elements, "settings": case.get("mesh"), "note": "from simulate_ac_foil_case rec.mesh"},
        "metrics": metrics,
        "solver": {
            "name": "FEMM 4.2 planar time-harmonic magnetics (mi_*/mo_*) single isolated foil probe",
            "version": _solver_version_string(),
            "api": "planarmag.solvers.femm.ac_probe.simulate_ac_foil_case (FemmSession)",
            "tier": _TIER_BY_TYPE[CASE_TYPE_AC],
        },
        "source_result_summary": {
            "case_id": rec.get("case_id"),
            "frequency_hz": rec.get("frequency_hz"),
            "femm_problem_info": rec.get("femm_problem_info"),
            "mesh": {"nodes": nodes, "elements": elements},
            "circuit_excitation": rec.get("circuit_excitation"),
            "impedance": dict(imp),
            "losses": {
                "resistive_loss_block_integral_w": loss_w,
                "magnetic_energy_block_integral_j": energy_j,
                "expected_power_from_circuit_w": losses.get("expected_power_from_circuit_w"),
                "power_basis": losses.get("power_basis"),
            },
            "r_dc_analytic_ohm": r_dc,
            "r_ac_over_r_dc": ratio,
            "gating": {
                "thresholds": {
                    "current_residual_rel_max": 1e-5,
                    "power_identity_rel_max": 1e-5,
                    "r_ac_over_r_dc_min": threshold,
                },
                "observations": {
                    "current_residual_rel": cur_res,
                    "power_identity_rel": pow_res,
                    "r_ac_over_r_dc": ratio,
                    "r_ac_above_rdc_by_1pct": bool(ratio is not None and ratio > 1.001),
                    "r_dc_analytic_ohm": r_dc,
                },
            },
            "checks": dict(checks_src),
            "timings_s": rec.get("timings_s"),
            "metrics_headline": _headline_metrics(metrics),
        },
    }


def _solve_live_ac_stack(case: Mapping[str, Any], run_temp: Path, session: Any, deadline: float, timeout_s: float) -> dict[str, Any]:
    bridge, reason = _multilayer_bridge_from_case(case)
    if bridge is None:
        raise RuntimeError(f"multilayer stack live bridge unavailable: {reason}")
    module = _load_multilayer_probe_module()
    cfg = module.MultilayerScanConfig(**bridge["config"])
    entry = dict(bridge["entry"])
    work = run_temp / "ac_multilayer"
    _check_deadline(deadline, "before_ac_multilayer_solve", timeout_s)
    rec = module.simulate_multilayer_case(cfg, entry, work, session=session)
    _check_deadline(deadline, "after_ac_multilayer_solve", timeout_s)
    if not isinstance(rec, Mapping):
        raise RuntimeError("simulate_multilayer_case returned non-mapping")
    try:
        record = module.build_case_record(entry, rec, cfg)
    except Exception as exc:
        raise femm_ac_probe.FemmAcProbeError("readout", f"multilayer build_case_record failed: {exc}", str(case["case_id"])) from exc
    try:
        totals = record["totals"]
        layers_out = record["layers"]
        chk_src = record["checks"]
        mesh_src = record["mesh"]
        nodes = _as_int(mesh_src["nodes"])
        elements = _as_int(mesh_src["elements"])
        r_ac_total = _as_float(totals["r_ac_total_series_equiv_ohm"])
        loss_total = _as_float(totals["p_total_block_loss_w"])
        f_r_total = _as_float(totals["f_r_total"])
    except (KeyError, TypeError, ValueError) as exc:
        raise femm_ac_probe.FemmAcProbeError("readout", f"incomplete multilayer readout fields: {exc}", str(case["case_id"])) from exc
    checks = {str(k): bool(v) for k, v in chk_src.items() if isinstance(v, bool) and k != "passed"}
    checks["mesh_reported"] = bool(nodes is not None and nodes > 0 and elements is not None and elements > 0)
    passed = bool(chk_src.get("passed") is True and checks["mesh_reported"])
    checks["passed"] = passed
    raw_layers = rec.get("layers") if isinstance(rec.get("layers"), list) else []
    energy_j = None
    try:
        energies = [_as_float(layer.get("magnetic_energy_j")) for layer in raw_layers if isinstance(layer, Mapping)]
        if energies and all(v is not None for v in energies):
            energy_j = float(sum(v for v in energies if v is not None))
    except Exception:
        energy_j = None
    layers_summary = []
    for layer in layers_out or []:
        if isinstance(layer, Mapping):
            layers_summary.append(
                {
                    "layer_index": layer.get("layer_index"),
                    "circuit_name": layer.get("circuit_name"),
                    "y_center_mm": layer.get("y_center_mm"),
                    "current_set_peak_a": layer.get("current_set_peak_a"),
                    "block_resistive_loss_w": _as_float(layer.get("block_resistive_loss_w")),
                    "r_ac_from_loss_ohm": _as_float(layer.get("r_ac_from_loss_ohm")),
                    "f_r_from_loss": _as_float(layer.get("f_r_from_loss")),
                }
            )
    metrics = _empty_metrics()
    metrics.update(
        {
            "mesh_nodes": nodes,
            "mesh_elements": elements,
            "energy_j": energy_j,
            "resistance_ohm": r_ac_total,
            "loss_w": loss_total,
            "f_r": f_r_total,
            "temperature_c": 20.0,
            "r_dc_total_ohm": _as_float(totals.get("r_dc_total_series_equiv_ohm")),
            "q_total_terminal_var": _as_float(totals.get("q_total_terminal_var")),
        }
    )
    return {
        "status": "VERIFIED_LIVE_AC" if passed else "FAILED",
        "checks": checks,
        "mesh": {"nodes": nodes, "elements": elements, "settings": case.get("mesh"), "note": "from simulate_multilayer_case rec.mesh"},
        "metrics": metrics,
        "solver": {
            "name": "FEMM 4.2 planar time-harmonic magnetics (mi_*/mo_*) 4-layer stack probe",
            "version": _solver_version_string(),
            "api": "scripts/run_femm_ac_multilayer.py::simulate_multilayer_case + build_case_record (FemmSession)",
            "tier": _TIER_BY_TYPE[CASE_TYPE_AC],
        },
        "source_result_summary": {
            "case_id": rec.get("case_id"),
            "frequency_hz": rec.get("frequency_hz"),
            "femm_problem_info": rec.get("femm_problem_info"),
            "mesh": {"nodes": nodes, "elements": elements},
            "totals": dict(totals),
            "layers": layers_summary,
            "checks": dict(chk_src),
            "research_topology": bridge["topology"],
            "source_checks": {
                k: v for k, v in chk_src.items() if k in ("passed", "kcl_limit", "block_kcl_limit", "power_limit", "fr_ge_one_tol")
            },
            "timings_s": rec.get("timings_s"),
            "metrics_headline": _headline_metrics(metrics),
            "bridge_topology": bridge["topology"],
        },
    }


def _execute_live_solver(
    case: Mapping[str, Any], run_temp: Path, session: Any, deadline: float, timeout_s: float
) -> dict[str, Any]:
    ct = case["case_type"]
    if ct == CASE_TYPE_DC:
        return _solve_live_dc(case, run_temp, session, deadline, timeout_s)
    if ct == CASE_TYPE_COUPLED:
        return _solve_live_coupled(case, run_temp, session, deadline, timeout_s)
    if ct == CASE_TYPE_AC:
        model = case["ac"].get("model")
        if model == "single_foil_isolated":
            return _solve_live_ac_single(case, run_temp, session, deadline, timeout_s)
        return _solve_live_ac_stack(case, run_temp, session, deadline, timeout_s)
    raise ValueError(f"unsupported case_type {ct!r}")


# ---------------------------------------------------------------------------
# Public run_femm_case
# ---------------------------------------------------------------------------
def run_femm_case(
    case: Mapping[str, Any],
    out_dir: str | os.PathLike[str] | None = None,
    allow_live: bool = False,
    *,
    timeout_s: float | None = None,
    temp_root: str | os.PathLike[str] | None = None,
    run_id: str | None = None,
    preflight: Mapping[str, Any] | None = None,
    root: str | os.PathLike[str] | None = None,
    lock_wait_s: float = DEFAULT_LOCK_WAIT_S,
) -> dict[str, Any]:
    """Run one FEMM 2-D case: dry-run by default; live only when allow_live=True."""
    if not isinstance(case, Mapping):
        raise ValueError("case must be a mapping (dict)")
    normalized = validate_case(case)
    ct = normalized["case_type"]
    ac_model = normalized["ac"].get("model") if ct == CASE_TYPE_AC else None
    default_timeout_key = "ac_eddy_current_multilayer" if ac_model == "multilayer_stack" else ct
    if timeout_s is None:
        timeout_s_val = float(DEFAULT_TIMEOUT_S.get(default_timeout_key, 300.0))
    else:
        timeout_s_val = _as_float(timeout_s)
        if timeout_s_val is None or timeout_s_val <= 0:
            raise ValueError(f"timeout_s must be positive finite, got {timeout_s!r}")
    if not isinstance(lock_wait_s, (int, float)) or isinstance(lock_wait_s, bool) or not math.isfinite(lock_wait_s) or lock_wait_s < 0:
        raise ValueError("lock_wait_s must be finite >= 0")
    if run_id is None:
        run_id_val = _new_run_id(normalized["case_id"])
    else:
        run_id_val = str(run_id)
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}", run_id_val):
            raise ValueError(f"invalid run_id {run_id!r}: must be ASCII [A-Za-z0-9_.-], <= 80 chars")
    live_cap, cap_reason = _case_live_capability(normalized)
    start_perf = time.perf_counter()
    started = _utcnow()
    base = {
        "schema_version": RESULT_SCHEMA,
        "run_id": run_id_val,
        "case_id": normalized["case_id"],
        "case_type": ct,
        "model_scope": normalized["model_scope"],
        "model_scope_label": normalized["model_scope_label"],
        "tier": normalized["tier"],
        "hardware": HARDWARE,
        "status": None,
        "executed": False,
        "solver_invoked": False,
        "allow_live": bool(allow_live),
        "live_supported": bool(live_cap),
        "live_supported_reason": cap_reason,
        "input_hash": normalized["input_hash"],
        "timestamp_utc": started,
        "timestamps_utc": {"started": started, "finished": None, "elapsed_s": None},
        "solver": {
            "name": normalized.get("solver"),
            "version": None,
            "api": normalized.get("solver_api"),
            "tier": normalized["tier"],
        },
        "frequency_hz": normalized["frequency_hz"],
        "current": normalized.get("current"),
        "geometry": normalized.get("geometry"),
        "materials": normalized.get("materials"),
        "layer_stack": normalized.get("layer_stack"),
        "core": normalized.get("core"),
        "mesh": {"nodes": None, "elements": None, "settings": normalized.get("mesh")},
        "metrics": _empty_metrics(),
        "checks": {},
        "limitations": list(normalized.get("limitations") or []),
        "assumptions": list(normalized.get("assumptions") or []),
        "is_l2_dc_target": normalized.get("is_l2_dc_target"),
        "is_ac_research_probe": normalized.get("is_ac_research_probe"),
        "may_enter_l2_dc_training": normalized.get("may_enter_l2_dc_training"),
        "mixing_policy": normalized.get("mixing_policy"),
        "timeout_s": timeout_s_val,
        "errors": [],
        "blocked_reason": None,
        "preflight_summary": None,
        "raw_cleanup": None,
        "output_dir": None,
        "artifact": None,
        "source_result_summary": None,
        "case_spec": normalized,
    }
    if ac_model == "winding_section":
        base.update(ok=not allow_live, eligible_for_rerank=False, copper_loss_w=None,
                    dc_loss_w=None, validation={}, geometry_hash=normalized["ac"]["geometry_hash"])
    if not allow_live:
        base["status"] = "DRY_RUN"
        base["dry_run_note"] = (
            "默认 dry-run：已校验 case 规格并计算 input_hash；未调用任何 FEMM 求解器/适配器，未写求解结果，未创建输出目录。"
            "传入 allow_live=True 才会尝试真实运行（需 preflight 通过）。"
        )
        base["timestamps_utc"]["finished"] = _utcnow()
        base["timestamps_utc"]["elapsed_s"] = round(max(0.0, time.perf_counter() - start_perf), 4)
        return _clean_json(base)

    out_path = _allocate_run_dir(out_dir, root, run_id_val, normalized["case_id"])
    base["output_dir"] = str(out_path)
    result = base
    if ac_model == "winding_section" and live_cap:
        from .winding_ac import execute_section

        execute_section(result, out_path, temp_root, start_perf, lock_wait_s)
        return _finalize_result(result, out_path, start_perf)
    temp_dir: Path | None = None
    session: Any = None
    env_prev = os.environ.get("PMDOS_FEMM_WORKDIR")
    try:
        if not live_cap:
            result["status"] = "BLOCKED"
            result["blocked_reason"] = f"live_supported=false: {cap_reason}"
            result["errors"].append({"stage": "capability", "type": "UnsupportedLiveCase", "message": str(cap_reason)})
        else:
            pf = dict(preflight) if preflight is not None else preflight_femm(root=root, temp_root=temp_root)
            result["preflight_summary"] = _compact_preflight(pf)
            if not pf.get("ok"):
                failed = [c for c in (pf.get("checks") or []) if isinstance(c, Mapping) and c.get("status") == "FAIL"]
                reason = "; ".join(f"{c.get('name')}: {c.get('detail')}" for c in failed) or "preflight ok=false"
                result["status"] = "BLOCKED"
                result["blocked_reason"] = f"preflight_femm not ok: {reason}"
                result["errors"].append({"stage": "preflight", "type": "PreflightBlocked", "message": reason[:600]})
            else:
                tmp_root = _resolve_temp_root(temp_root)
                if not str(tmp_root).isascii():
                    result["status"] = "BLOCKED"
                    result["blocked_reason"] = f"FEMM temp_root must be an ASCII path, got {tmp_root}"
                    result["errors"].append({"stage": "temp_root", "type": "NonAsciiTempRoot", "message": str(result["blocked_reason"])})
                else:
                    temp_dir = _prepare_temp_dir(tmp_root, run_id_val)
                    os.environ["PMDOS_FEMM_WORKDIR"] = str(temp_dir)
                    deadline = start_perf + timeout_s_val
                    try:
                        session = _open_session_bounded(deadline, timeout_s_val, lock_wait_s)
                    except _LockBusy as exc:
                        result["status"] = "BLOCKED"
                        result["blocked_reason"] = str(exc)
                        result["errors"].append({"stage": "lock", "type": "LockBusy", "message": str(exc)[:600]})
                    except _CaseTimeout as exc:
                        result["status"] = "BLOCKED"
                        result["blocked_reason"] = str(exc)
                        result["errors"].append({"stage": "timeout", "type": "CaseTimeout", "message": str(exc)[:600]})
                    except Exception as exc:
                        result["status"] = "BLOCKED"
                        msg = f"FEMM session open failed before solve: {_short_error(exc)}"
                        result["blocked_reason"] = msg
                        result["errors"].append({"stage": "session_open", "type": type(exc).__name__, "message": msg[:600]})
                    if session is not None:
                        result["executed"] = True
                        result["solver_invoked"] = True
                        try:
                            _check_deadline(deadline, "case_start", timeout_s_val)
                            patch = _execute_live_solver(normalized, temp_dir, session, deadline, timeout_s_val)
                            for key in ("status", "checks", "mesh", "metrics", "solver", "source_result_summary"):
                                if key in patch:
                                    result[key] = patch[key]
                        except _CaseTimeout as exc:
                            result["status"] = "FAILED"
                            result["errors"].append({"stage": "timeout", "type": "CaseTimeout", "message": str(exc)[:600]})
                        except Exception as exc:
                            stage = str(getattr(exc, "stage", None) or "solve")
                            if isinstance(exc, femm_ac_probe.FemmAcProbeError) and stage == "readout":
                                result["status"] = "SOLVED_UNVERIFIED"
                            else:
                                result["status"] = "FAILED"
                            result["errors"].append(
                                {"stage": stage, "type": type(exc).__name__, "message": str(exc)[:600]}
                            )
                        finally:
                            try:
                                session.__exit__(None, None, None)
                            except Exception as exc:
                                result["errors"].append(
                                    {"stage": "session_close", "type": type(exc).__name__, "message": _short_error(exc)[:300]}
                                )
    finally:
        if env_prev is None:
            os.environ.pop("PMDOS_FEMM_WORKDIR", None)
        else:
            os.environ["PMDOS_FEMM_WORKDIR"] = env_prev
        if temp_dir is not None:
            result["raw_cleanup"] = _cleanup_temp_dir(temp_dir)
        if result.get("status") is None:
            result["status"] = "FAILED"
            result["errors"].append({"stage": "internal", "type": "MissingStatus", "message": "no status assigned"})
    return _finalize_result(result, out_path, start_perf)


# ---------------------------------------------------------------------------
# Sweep queue
# ---------------------------------------------------------------------------
def _sweep_overall_status(counts: Mapping[str, int], allow_live: bool) -> str:
    if not allow_live:
        return "DRY_RUN" if counts.get("DRY_RUN", 0) > 0 else "EMPTY"
    live_total = sum(
        int(counts.get(k, 0)) for k in ("VERIFIED_LIVE_AC", "VERIFIED_LIVE_DC", "SOLVED_UNVERIFIED", "FAILED", "BLOCKED")
    )
    if live_total == 0:
        return "EMPTY"
    verified = int(counts.get("VERIFIED_LIVE_AC", 0)) + int(counts.get("VERIFIED_LIVE_DC", 0))
    if verified == live_total:
        return "VERIFIED"
    if verified > 0:
        return "PARTIAL"
    if int(counts.get("BLOCKED", 0)) == live_total:
        return "BLOCKED"
    if int(counts.get("FAILED", 0)) + int(counts.get("SOLVED_UNVERIFIED", 0)) > 0:
        return "FAILED"
    return "BLOCKED"


def run_femm_sweep(
    cases: Sequence[Mapping[str, Any]],
    out_dir: str | os.PathLike[str],
    allow_live: bool = False,
    *,
    stop_on_failure: bool = False,
    max_cases: int | None = None,
    timeout_s: float | None = None,
    temp_root: str | os.PathLike[str] | None = None,
    preflight: Mapping[str, Any] | None = None,
    root: str | os.PathLike[str] | None = None,
    lock_wait_s: float = DEFAULT_LOCK_WAIT_S,
) -> dict[str, Any]:
    """Batch case queue + compact summary; never overwrites an existing out_dir."""
    if isinstance(cases, (str, bytes, Mapping)) or cases is None:
        raise ValueError("cases must be a non-empty sequence of case mappings")
    case_list = list(cases)
    if not case_list:
        raise ValueError("cases must not be empty")
    if any(not isinstance(c, Mapping) for c in case_list):
        raise ValueError("every case must be a mapping")
    if max_cases is not None:
        if isinstance(max_cases, bool) or not isinstance(max_cases, int) or max_cases < 1:
            raise ValueError("max_cases must be an integer >= 1 or None")
    truncated = False
    if max_cases is not None and len(case_list) > max_cases:
        case_list = case_list[:max_cases]
        truncated = True
    # Fail fast on malformed/mixed-scope case specs before allocating any output directory.
    for idx, case in enumerate(case_list):
        try:
            validate_case(case)
        except ValueError as exc:
            raise ValueError(f"cases[{idx}] invalid: {exc}") from exc
    if timeout_s is not None:
        tv = _as_float(timeout_s)
        if tv is None or tv <= 0:
            raise ValueError(f"timeout_s must be positive finite, got {timeout_s!r}")
    if out_dir is None or not str(out_dir).strip():
        raise ValueError("out_dir must be a non-empty path")
    start_perf = time.perf_counter()
    run_id = _new_run_id("sweep")
    sweep_dir = _allocate_sweep_dir(Path(os.fspath(out_dir)), run_id)
    shared_pf: dict[str, Any] | None = None
    if allow_live:
        shared_pf = dict(preflight) if preflight is not None else preflight_femm(root=root, temp_root=temp_root)
    counts: dict[str, int] = {s: 0 for s in ALLOWED_STATUSES}
    counts["SKIPPED"] = 0
    entries: list[dict[str, Any]] = []
    stopped = False
    for idx, case in enumerate(case_list, 1):
        raw_cid = case.get("case_id")
        cid = raw_cid if isinstance(raw_cid, str) and raw_cid else f"case-{idx:02d}"
        if stopped:
            entries.append(
                {
                    "index": idx,
                    "case_id": cid,
                    "case_type": case.get("case_type"),
                    "model_scope": case.get("model_scope"),
                    "frequency_hz": case.get("frequency_hz"),
                    "status": "SKIPPED",
                    "output_dir": None,
                    "errors": [],
                }
            )
            counts["SKIPPED"] += 1
            continue
        case_out = sweep_dir / "cases" / f"{idx:02d}_{_safe_slug(cid, 48)}"
        try:
            res = run_femm_case(
                case,
                case_out,
                allow_live=allow_live,
                timeout_s=timeout_s,
                temp_root=temp_root,
                preflight=shared_pf,
                root=root,
                lock_wait_s=lock_wait_s,
            )
        except Exception as exc:
            res = {
                "status": "FAILED",
                "case_id": cid,
                "case_type": case.get("case_type"),
                "model_scope": case.get("model_scope"),
                "frequency_hz": case.get("frequency_hz"),
                "output_dir": None,
                "artifact": None,
                "executed": False,
                "errors": [{"stage": "sweep_case", "type": type(exc).__name__, "message": _short_error(exc)}],
            }
        status = str(res.get("status") or "FAILED")
        if status not in counts:
            counts[status] = 0
        counts[status] += 1
        entries.append(
            {
                "index": idx,
                "case_id": res.get("case_id", cid),
                "case_type": res.get("case_type", case.get("case_type")),
                "model_scope": res.get("model_scope", case.get("model_scope")),
                "tier": res.get("tier"),
                "frequency_hz": res.get("frequency_hz", case.get("frequency_hz")),
                "status": status,
                "executed": bool(res.get("executed")),
                "live_supported": res.get("live_supported"),
                "output_dir": res.get("output_dir"),
                "result_json": (res.get("artifact") or {}).get("json") if isinstance(res.get("artifact"), Mapping) else None,
                "blocked_reason": res.get("blocked_reason"),
                "errors": res.get("errors") or [],
                "metrics_headline": _headline_metrics(res.get("metrics")),
            }
        )
        if allow_live and stop_on_failure and status in ("FAILED", "BLOCKED"):
            stopped = True
    overall = _sweep_overall_status(counts, allow_live)
    summary = {
        "schema_version": SWEEP_SCHEMA,
        "run_id": run_id,
        "generated_at_utc": _utcnow(),
        "hardware": HARDWARE,
        "allow_live": bool(allow_live),
        "dry_run": not bool(allow_live),
        "status": overall,
        "out_dir": str(sweep_dir),
        "requested_cases": len(case_list),
        "truncated_by_max_cases": truncated,
        "max_cases": max_cases,
        "stop_on_failure": bool(stop_on_failure),
        "stopped_early": stopped,
        "counts": counts,
        "preflight_summary": _compact_preflight(shared_pf) if shared_pf is not None else None,
        "cases": entries,
        "elapsed_s": round(max(0.0, time.perf_counter() - start_perf), 4),
        "limitations": [
            "批量汇总仅聚合每个 case 的结果记录；live 验证状态仅覆盖该 case 的 2-D FEMM 模型与门控检查，不代表 3-D/热/绝缘/硬件放行。",
            "winding_section 的原生工程及逐网格结果保存在 raw_dir，其他试片记录 SHA-256 清理清单后删除临时文件。",
        ],
    }
    summary = _clean_json(summary)
    summary_path = sweep_dir / "sweep_summary.json"
    meta = _write_json_atomic(summary_path, summary)
    summary["sweep_summary"] = meta
    return _clean_json(summary)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _load_project_arg(value: str) -> dict[str, Any]:
    path = Path(value)
    candidates = [path]
    if path.is_dir():
        candidates = [path / "project.json", path / "project_spec.json"]
    for candidate in candidates:
        if candidate.is_file():
            data = json.loads(candidate.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError(f"project JSON root must be an object: {candidate}")
            return data
    raise FileNotFoundError(f"project file not found: {value}")


def _load_options_arg(value: str | None) -> dict[str, Any]:
    if value is None:
        return {}
    path = Path(value)
    if path.is_file():
        data = json.loads(path.read_text(encoding="utf-8"))
    else:
        data = json.loads(value)
    if not isinstance(data, dict):
        raise ValueError("options JSON must be an object")
    return data


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m planarmag.studio.femm_runner",
        description=(
            "PM-DOS Studio V1 FEMM 2-D automation entry: read-only preflight/catalog, dry-run case generation "
            "and optional live solves via existing adapters (NEVER starts FEMM without --allow-live; hardware NOT_RELEASED)."
        ),
    )
    parser.add_argument("--project", help="project JSON file or directory containing project.json/project_spec.json")
    parser.add_argument("--options", help="options JSON file path or inline JSON object string")
    parser.add_argument("--dry-run", action="store_true", help="dry-run only (default when --allow-live is absent)")
    parser.add_argument("--allow-live", action="store_true", help="allow real FEMM solves through existing adapters/probes")
    parser.add_argument("--out", help="sweep output root directory (fresh run sub-directory is created if it exists)")
    parser.add_argument("--preflight", action="store_true", help="print read-only FEMM preflight dict and exit")
    parser.add_argument("--catalog", action="store_true", help="print read-only existing FEMM evidence catalog and exit")
    parser.add_argument("--list-cases", action="store_true", help="print generated case specs and exit (no sweep)")
    parser.add_argument("--timeout-s", type=float, default=None)
    parser.add_argument("--max-cases", type=int, default=None)
    parser.add_argument("--temp-root", default=None)
    parser.add_argument("--stop-on-failure", action="store_true")
    parser.add_argument("--indent", type=int, default=None, help="pretty-print JSON (default compact)")
    args = parser.parse_args(argv)
    if args.dry_run and args.allow_live:
        parser.error("--dry-run and --allow-live are mutually exclusive")

    def emit(obj: Any) -> None:
        print(_json_dumps(obj, indent=args.indent))

    if args.preflight:
        pf = preflight_femm(temp_root=args.temp_root)
        emit(pf)
        return 0 if pf.get("ok") else 3
    if args.catalog:
        cat = catalog_existing_evidence()
        emit(cat)
        return 0 if cat.get("ok") else 3
    if not args.project:
        parser.error("--project is required for case generation/sweep (or use --preflight/--catalog)")
    try:
        project = _load_project_arg(args.project)
        options = _load_options_arg(args.options)
        cases = list_femm_cases(project, options)
    except Exception as exc:
        emit({"ok": False, "status": "FAILED", "error": _short_error(exc)})
        return 1
    if args.list_cases:
        emit({"schema_version": "studio_femm_cases_preview_v1", "hardware": HARDWARE, "case_count": len(cases), "cases": cases})
        return 0
    allow_live = bool(args.allow_live)
    if not args.out and not allow_live:
        preview = {
            "schema_version": "studio_femm_dry_run_preview_v1",
            "hardware": HARDWARE,
            "dry_run": True,
            "status": "DRY_RUN",
            "case_count": len(cases),
            "counts_by_scope": {scope: sum(1 for c in cases if c.get("model_scope") == scope) for scope in sorted(MODEL_SCOPES.values())},
            "cases": cases,
            "note": "dry-run: 仅生成/校验 case 规格并计算 input_hash；未调用 FEMM、未写求解结果、未创建输出目录。",
        }
        emit(preview)
        return 0
    out_dir = args.out or str(DEFAULT_RUN_ROOT)
    try:
        summary = run_femm_sweep(
            cases,
            out_dir,
            allow_live=allow_live,
            stop_on_failure=args.stop_on_failure,
            max_cases=args.max_cases,
            timeout_s=args.timeout_s,
            temp_root=args.temp_root,
        )
    except Exception as exc:
        emit({"ok": False, "status": "FAILED", "error": _short_error(exc)})
        return 1
    emit(summary)
    if summary.get("status") in ("DRY_RUN", "VERIFIED", "PARTIAL"):
        return 0
    return 3


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
