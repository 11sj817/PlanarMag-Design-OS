"""Read-only environment diagnostics for the PlanarMag Design OS Studio V1.

Public API
----------
``scan_environment(root=None) -> dict``
    Collect interpreter, project, git, dependency, solver, resource and
    directory facts.  Every probe is read-only: no solver is launched, no
    PLECS XML-RPC request is sent, no process is started/stopped, no registry
    or preference is touched, and no probe file is written.  Hardware remains
    ``NOT_RELEASED``.
``format_report(env) -> str``
    Render a human-readable Chinese report.
``main(argv=None) -> int``
    ``python -m planarmag.studio.environment [--json] [--root PATH]``.

The scan never raises for missing packages, missing executables, failed
subprocesses or closed sockets; those become ``checks`` and Chinese
``diagnostics`` entries.  Environment variable values are never dumped (only
install-root paths used to locate solver executables are reported).
"""

from __future__ import annotations

import argparse
import csv
import ctypes
import importlib.metadata
import importlib.util
import io
import json
import os
import platform
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

HARDWARE_STATUS = "NOT_RELEASED"
SCHEMA_VERSION = "studio_environment_v1"
REQUIRES_PYTHON = (3, 11)
GIB = 1024 ** 3
MIN_AVAILABLE_MEMORY_GIB = 5.0  # heavy Maxwell 3D / mesh budget guidance (v0.1.8 planning gate)
MIN_FREE_DISK_GIB = 5.0

DEFAULT_ROOT = Path(__file__).resolve().parents[3]


# ---------------------------------------------------------------------------
# Dependency specifications
# ---------------------------------------------------------------------------
REQUIRED_DEPENDENCIES: tuple[dict[str, Any], ...] = (
    {"key": "numpy", "label": "NumPy", "import_names": ("numpy",), "distributions": ("numpy",), "required": True, "group": "required"},
    {"key": "scipy", "label": "SciPy", "import_names": ("scipy",), "distributions": ("scipy",), "required": True, "group": "required"},
    {"key": "pandas", "label": "pandas", "import_names": ("pandas",), "distributions": ("pandas",), "required": True, "group": "required"},
    {"key": "matplotlib", "label": "matplotlib", "import_names": ("matplotlib",), "distributions": ("matplotlib",), "required": True, "group": "required"},
    {"key": "pydantic", "label": "pydantic", "import_names": ("pydantic",), "distributions": ("pydantic",), "required": True, "group": "required", "pip": "pydantic>=2", "min_major": 2},
    {"key": "jsonschema", "label": "jsonschema", "import_names": ("jsonschema",), "distributions": ("jsonschema",), "required": True, "group": "required"},
    {"key": "pymupdf", "label": "PyMuPDF", "import_names": ("pymupdf", "fitz"), "distributions": ("PyMuPDF",), "required": True, "group": "required", "pip": "PyMuPDF"},
    {"key": "requests", "label": "requests", "import_names": ("requests",), "distributions": ("requests",), "required": True, "group": "required"},
)

OPTIONAL_DEPENDENCIES: tuple[dict[str, Any], ...] = (
    {"key": "sklearn", "label": "scikit-learn", "import_names": ("sklearn",), "distributions": ("scikit-learn",), "required": False, "group": "ml"},
    {"key": "xgboost", "label": "xgboost", "import_names": ("xgboost",), "distributions": ("xgboost",), "required": False, "group": "ml"},
    {"key": "lightgbm", "label": "lightgbm", "import_names": ("lightgbm",), "distributions": ("lightgbm",), "required": False, "group": "ml"},
    {"key": "docx", "label": "python-docx", "import_names": ("docx",), "distributions": ("python-docx",), "required": False, "group": "office"},
    {"key": "openpyxl", "label": "openpyxl", "import_names": ("openpyxl",), "distributions": ("openpyxl",), "required": False, "group": "office"},
    {"key": "reportlab", "label": "reportlab", "import_names": ("reportlab",), "distributions": ("reportlab",), "required": False, "group": "office"},
)

PYFEMM_SPEC: dict[str, Any] = {
    "key": "pyfemm",
    "label": "pyfemm",
    "import_names": ("pyfemm",),
    "distributions": ("pyfemm",),
    "required": False,
    "group": "solver",
}

ANSYS_DEFAULT_ROOTS = (
    r"D:\Ansys\ANSYS Inc",
    r"D:\ANSYS\ANSYS Inc",
    r"C:\Program Files\AnsysEM",
    r"C:\Program Files\Ansys Inc",
    r"C:\Program Files\ANSYS Inc",
)
FEMM_DEFAULT_ROOTS = (
    r"D:\Tools\femm42\bin",
    r"C:\Program Files\FEMM 4.2",
    r"C:\Program Files (x86)\FEMM 4.2",
    r"C:\femm42\bin",
    r"D:\femm42\bin",
)
PLECS_DEFAULT_ROOTS = (
    r"D:\PLECS",
    r"D:\plecs",
    r"C:\Program Files\PLECS",
    r"C:\Program Files\Plexim",
    r"C:\Program Files (x86)\PLECS",
)
PLECS_EXECUTABLE_NAMES = ("PLECS.exe", "PLECS_server.exe")
KICAD_DEFAULT_DIRS = (
    r"D:\kicad\KiCad\bin",
    r"C:\Program Files\KiCad\10.0\bin",
    r"C:\Program Files\KiCad\9.0\bin",
    r"C:\Program Files\KiCad\8.0\bin",
)

REQUIRED_DIRECTORY_SPECS = (
    ("datasets", "datasets", "数据集目录"),
    ("artifacts", "artifacts", "产物目录"),
    ("projects", "projects", "项目/实验目录"),
)
OPTIONAL_DIRECTORY_SPECS = (
    ("studio_static", "src/planarmag/studio/static", "Studio 前端静态资源目录"),
    ("studio_package", "src/planarmag/studio", "Studio 应用层包目录"),
    ("databases", "databases", "数据库目录"),
    ("schemas", "schemas", "Schema 目录"),
    ("scripts", "scripts", "脚本目录"),
    ("docs", "docs", "文档目录"),
    ("docs_v1", "docs/v1", "V1 文档目录"),
)
KEY_FILE_SPECS = (
    ("pyproject", "pyproject.toml", True, "项目配置"),
    ("readme", "README.md", True, "项目说明"),
    ("delivery_manifest", "artifacts/DELIVERY_MANIFEST.json", False, "交付清单"),
    ("studio_contract", "docs/v1/STUDIO_API_CONTRACT.md", False, "Studio V1 API 契约"),
)
V1_WORKSPACE_REL = "artifacts/v1_studio"


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def _short_error(exc: BaseException, limit: int = 180) -> str:
    text = f"{type(exc).__name__}: {exc}".replace("\r", " ").replace("\n", " ")
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _check(name: str, status: str, detail: str, required: bool) -> dict[str, Any]:
    return {"name": name, "status": status, "detail": detail, "required": bool(required)}


def _overall_status(checks: Sequence[Mapping[str, Any]]) -> str:
    if any(c.get("status") == "FAIL" and c.get("required") for c in checks):
        return "ERRORS"
    if any(c.get("status") in ("FAIL", "WARN") for c in checks):
        return "WARNINGS"
    return "OK"


def _dedupe(items: Sequence[str]) -> list[str]:
    return list(dict.fromkeys(str(item) for item in items if item))


def _run_subprocess(
    cmd: Sequence[str],
    *,
    timeout: float = 5.0,
    env: Mapping[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Single read-only subprocess entry point (git/tasklist/kicad-cli only)."""
    return subprocess.run(
        list(cmd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        env=dict(env) if env is not None else None,
        check=False,
    )


def _module_spec_exists(module_name: str) -> bool:
    try:
        return importlib.util.find_spec(module_name) is not None
    except Exception:
        return False


def _version_via_distribution_map(import_name: str) -> tuple[str | None, str | None]:
    try:
        mapping = importlib.metadata.packages_distributions()
    except Exception:
        return None, None
    top = import_name.split(".")[0]
    for dist_name in mapping.get(top, []) or []:
        try:
            return importlib.metadata.version(dist_name), dist_name
        except Exception:
            continue
    return None, None


def _probe_dependency(spec: Mapping[str, Any]) -> dict[str, Any]:
    """Metadata + find_spec probe; never imports the target module."""
    import_names = tuple(spec.get("import_names") or (spec["key"],))
    dist_names = tuple(spec.get("distributions") or (spec["key"],))
    version: str | None = None
    distribution: str | None = None
    metadata_error: str | None = None
    for name in dist_names:
        try:
            version = str(importlib.metadata.version(name))
            distribution = name
            break
        except importlib.metadata.PackageNotFoundError:
            continue
        except Exception as exc:
            metadata_error = _short_error(exc)
            continue
    importable = False
    matched_import: str | None = None
    spec_errors: list[str] = []
    for module_name in import_names:
        try:
            module_spec = importlib.util.find_spec(module_name)
        except Exception as exc:
            module_spec = None
            spec_errors.append(f"{module_name}: {_short_error(exc)}")
        if module_spec is not None:
            importable = True
            matched_import = module_name
            break
    if version is None and importable:
        fallback_version, fallback_dist = _version_via_distribution_map(import_names[0])
        if fallback_version:
            version = fallback_version
            distribution = fallback_dist
    result: dict[str, Any] = {
        "key": spec["key"],
        "label": spec.get("label", spec["key"]),
        "distribution": distribution,
        "candidate_distributions": list(dist_names),
        "import_name": matched_import or import_names[0],
        "candidate_import_names": list(import_names),
        "version": version,
        "installed": bool(version is not None or importable),
        "importable": importable,
        "required": bool(spec.get("required", False)),
        "group": spec.get("group", "required" if spec.get("required") else "optional"),
        "method": "importlib.metadata + importlib.util.find_spec (no module import)",
    }
    if metadata_error:
        result["metadata_error"] = metadata_error
    if spec_errors:
        result["spec_error"] = "; ".join(spec_errors)
    return result


def _iter_install_roots(defaults: Sequence[str], env_prefixes: Sequence[str]) -> list[str]:
    candidates: list[str] = list(defaults)
    for key in sorted(os.environ):
        upper = key.upper()
        if any(upper.startswith(prefix) for prefix in env_prefixes):
            value = os.environ.get(key)
            if value:
                candidates.append(value)
    seen: set[str] = set()
    out: list[str] = []
    for root in candidates:
        try:
            norm = os.path.normcase(os.path.abspath(root))
            is_dir = os.path.isdir(root)
        except Exception:
            continue
        if norm in seen or not is_dir:
            continue
        seen.add(norm)
        out.append(root)
    return out


# ---------------------------------------------------------------------------
# Python / project / git
# ---------------------------------------------------------------------------
def _collect_python() -> tuple[dict[str, Any], list[dict[str, Any]], list[str]]:
    vi = sys.version_info
    data = {
        "version": platform.python_version(),
        "version_info": [int(vi.major), int(vi.minor), int(vi.micro)],
        "implementation": platform.python_implementation(),
        "executable": sys.executable,
        "platform": platform.platform(),
        "system": platform.system(),
        "release": platform.release(),
        "machine": platform.machine(),
        "pointer_bits": struct.calcsize("P") * 8,
        "prefix": sys.prefix,
        "base_prefix": sys.base_prefix,
        "in_virtualenv": sys.prefix != sys.base_prefix,
        "bytecode_disabled": bool(sys.dont_write_bytecode),
    }
    checks: list[dict[str, Any]] = []
    diagnostics: list[str] = []
    if (int(vi.major), int(vi.minor)) >= REQUIRES_PYTHON:
        checks.append(
            _check(
                "python_version",
                "PASS",
                f"Python {data['version']}（{data['implementation']}，{data['pointer_bits']} 位）满足项目要求 >=3.11；"
                f"可执行文件 {data['executable']}；平台 {data['platform']}。",
                True,
            )
        )
    else:
        checks.append(
            _check("python_version", "FAIL", f"Python {data['version']} 低于项目要求 >=3.11。", True)
        )
        diagnostics.append(
            f"Python 版本过低（当前 {data['version']}）：请安装 Python 3.11 或更高版本，并在新虚拟环境中执行 "
            "`python -m pip install -e .` 重新安装项目依赖。"
        )
    return data, checks, diagnostics


def _collect_project(root: Path) -> tuple[dict[str, Any], list[dict[str, Any]], list[str]]:
    import planarmag

    try:
        import planarmag.studio as studio_pkg

        studio_version = getattr(studio_pkg, "__version__", None)
    except Exception:
        studio_version = None
    version = getattr(planarmag, "__version__", None)
    data = {
        "name": "PlanarMag Design OS (PM-DOS)",
        "root": str(root),
        "version": version,
        "studio_version": studio_version,
        "hardware": HARDWARE_STATUS,
        "requires_python": ">=3.11",
        "research_only": True,
    }
    checks: list[dict[str, Any]] = []
    diagnostics: list[str] = []
    if isinstance(version, str) and version.strip():
        checks.append(
            _check(
                "project_version",
                "PASS",
                f"planarmag.__version__ = {version}；Studio 版本 = {studio_version}；硬件状态 = {HARDWARE_STATUS}。",
                False,
            )
        )
    else:
        checks.append(_check("project_version", "WARN", "无法读取 planarmag.__version__。", False))
        diagnostics.append("无法读取项目版本 planarmag.__version__：请检查 `src/planarmag/__init__.py` 是否完整。")
    return data, checks, diagnostics


def _git_env() -> dict[str, str]:
    env = os.environ.copy()
    env["GIT_OPTIONAL_LOCKS"] = "0"
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def _read_dotgit_info(root: Path) -> dict[str, Any] | None:
    try:
        git_path = root / ".git"
        git_dir: Path | None = None
        if git_path.is_dir():
            git_dir = git_path
        elif git_path.is_file():
            text = git_path.read_text(encoding="utf-8", errors="replace").strip()
            if text.lower().startswith("gitdir:"):
                target = text.split(":", 1)[1].strip()
                candidate = Path(target)
                git_dir = candidate if candidate.is_absolute() else (root / candidate)
        if git_dir is None or not git_dir.is_dir():
            return None
        head_file = git_dir / "HEAD"
        if not head_file.is_file():
            return None
        content = head_file.read_text(encoding="utf-8", errors="replace").strip()
        branch: str | None = None
        head: str | None = None
        if content.startswith("ref:"):
            ref = content.split(":", 1)[1].strip()
            branch = ref[len("refs/heads/"):] if ref.startswith("refs/heads/") else ref
            ref_file = git_dir / ref
            if ref_file.is_file():
                head = ref_file.read_text(encoding="utf-8", errors="replace").strip() or None
            else:
                packed = git_dir / "packed-refs"
                if packed.is_file():
                    for line in packed.read_text(encoding="utf-8", errors="replace").splitlines():
                        parts = line.strip().split()
                        if len(parts) == 2 and parts[1] == ref:
                            head = parts[0]
                            break
        elif len(content) >= 7 and all(ch in "0123456789abcdefABCDEF" for ch in content):
            head = content.lower()
        if head and len(head) > 64:
            head = head[:64]
        return {
            "branch": branch,
            "head": head,
            "detached": branch is None and head is not None,
        }
    except Exception:
        return None


def _collect_git(root: Path) -> tuple[dict[str, Any], list[dict[str, Any]], list[str]]:
    info: dict[str, Any] = {
        "available": False,
        "branch": None,
        "head": None,
        "head_short": None,
        "detached": False,
        "worktree_entries": None,
        "dirty": None,
        "method": None,
        "error": None,
        "detail": None,
    }
    checks: list[dict[str, Any]] = []
    diagnostics: list[str] = []
    errors: list[str] = []
    env = _git_env()
    entries: int | None = None
    branch: str | None = None
    head: str | None = None
    detached = False

    def run(args: Sequence[str], timeout: float = 4.0) -> subprocess.CompletedProcess[str]:
        return _run_subprocess(["git", "-C", str(root)] + list(args), timeout=timeout, env=env)

    try:
        cp = run(["rev-parse", "--abbrev-ref", "HEAD"])
        if cp.returncode == 0:
            value = (cp.stdout or "").strip()
            if value == "HEAD":
                detached = True
            elif value:
                branch = value
        else:
            errors.append(f"rev-parse branch rc={cp.returncode}: {(cp.stderr or '').strip()[:100]}")
    except Exception as exc:
        errors.append(_short_error(exc))
    try:
        cp = run(["rev-parse", "HEAD"])
        if cp.returncode == 0:
            lines = [ln.strip() for ln in (cp.stdout or "").splitlines() if ln.strip()]
            if lines and len(lines[0]) >= 7 and all(ch in "0123456789abcdefABCDEF" for ch in lines[0]):
                head = lines[0].lower()
        else:
            errors.append(f"rev-parse HEAD rc={cp.returncode}: {(cp.stderr or '').strip()[:100]}")
    except Exception as exc:
        errors.append(_short_error(exc))
    try:
        cp = run(["status", "--porcelain=v1", "--untracked-files=normal"], timeout=6.0)
        if cp.returncode == 0:
            entries = len([ln for ln in (cp.stdout or "").splitlines() if ln.strip()])
        else:
            errors.append(f"status rc={cp.returncode}: {(cp.stderr or '').strip()[:100]}")
    except Exception as exc:
        errors.append(_short_error(exc))

    method: str | None = "git" if (branch or head) else None
    if not head and not branch:
        fallback = _read_dotgit_info(root)
        if fallback:
            branch = fallback.get("branch")
            head = fallback.get("head")
            detached = bool(fallback.get("detached"))
            method = "dotgit"
    errors = _dedupe(errors)
    available = bool(head or branch)
    info.update(
        {
            "available": available,
            "branch": branch,
            "head": head,
            "head_short": head[:7] if head else None,
            "detached": bool(detached or (available and branch is None and head is not None)),
            "worktree_entries": entries,
            "dirty": (entries > 0) if entries is not None else None,
            "method": method,
            "error": "; ".join(errors)[:300] if errors else None,
        }
    )
    if available:
        ref = f"{branch}@{info['head_short']}" if branch else f"(detached)@{info['head_short']}"
        wt = f"工作树条目数 {entries}" if entries is not None else "工作树条目数未知"
        info["detail"] = f"Git 仓库可用（只读 {method} 探测）：{ref}，{wt}。"
        checks.append(_check("git_repository", "PASS", info["detail"], False))
        if entries:
            diagnostics.append(
                f"Git 工作树包含 {entries} 个未提交/未跟踪条目（仅只读统计 `git status --porcelain`，扫描未修改/暂存/提交任何文件）。"
            )
    else:
        info["detail"] = "无法读取 Git 信息（git 不可用或目录不是 Git 仓库）。"
        suffix = f" 原因：{info['error']}" if info["error"] else ""
        checks.append(_check("git_repository", "WARN", info["detail"] + suffix, False))
        diagnostics.append(
            "未检测到可用的 Git 信息：请确认项目根目录包含 .git 且 git 在 PATH 中；这不影响 Studio 核心启动，但界面无法显示分支/提交状态。"
        )
    return info, checks, diagnostics


# ---------------------------------------------------------------------------
# Dependencies
# ---------------------------------------------------------------------------
def _collect_dependencies() -> tuple[dict[str, Any], list[dict[str, Any]], list[str]]:
    checks: list[dict[str, Any]] = []
    diagnostics: list[str] = []
    required_entries: dict[str, Any] = {}
    optional_entries: dict[str, Any] = {}
    ml_entries: dict[str, Any] = {}
    office_entries: dict[str, Any] = {}

    for spec in REQUIRED_DEPENDENCIES:
        key = spec["key"]
        label = spec["label"]
        pip_name = spec.get("pip", spec["distributions"][0])
        entry = _probe_dependency(spec)
        required_entries[key] = entry
        version = entry.get("version")
        too_old = False
        min_major = spec.get("min_major")
        if min_major and entry.get("importable") and version:
            try:
                too_old = int(str(version).split(".")[0]) < int(min_major)
            except (TypeError, ValueError):
                too_old = False
        if entry.get("importable") and not too_old:
            checks.append(
                _check(
                    f"dep_{key}",
                    "PASS",
                    f"{label} {version or '版本未知'} 可用（importlib.metadata/find_spec 检测，未导入模块）。",
                    True,
                )
            )
            continue
        if too_old:
            detail = f"{label} {version} 不满足 pyproject.toml 要求（需要 {pip_name}）。"
            hint = f"必需依赖 pydantic 版本过低（当前 {version}）：请执行 `python -m pip install -U \"{pip_name}\"`。"
        elif entry.get("installed") and not entry.get("importable"):
            detail = (
                f"发现 {label} 发行版元数据（版本 {version or '未知'}）但模块 {entry.get('import_name')} 不可导入，安装可能损坏。"
            )
            hint = (
                f"必需依赖 {label} 已安装但不可导入：请在项目 Python 环境重新安装"
                f"（`python -m pip install --force-reinstall {spec['distributions'][0]}`）。"
            )
        else:
            detail = f"缺少必需依赖 {label}（发行版 {spec['distributions'][0]}）。"
            hint = (
                f"缺少必需依赖 {label}：请在项目 Python 环境执行 `python -m pip install {pip_name}`，"
                "或执行 `python -m pip install -e .` 安装项目全部必需依赖。"
            )
        checks.append(_check(f"dep_{key}", "FAIL", detail, True))
        diagnostics.append(hint)

    for spec in OPTIONAL_DEPENDENCIES:
        key = spec["key"]
        label = spec["label"]
        group = spec["group"]
        entry = _probe_dependency(spec)
        optional_entries[key] = entry
        (ml_entries if group == "ml" else office_entries)[key] = entry
        if entry.get("importable"):
            checks.append(
                _check(
                    f"opt_{key}",
                    "PASS",
                    f"可选依赖 {label} {entry.get('version') or '版本未知'} 可用（未导入模块）。",
                    False,
                )
            )
        else:
            reason = "未安装" if not entry.get("installed") else "有发行版元数据但模块不可导入"
            checks.append(
                _check(
                    f"opt_{key}",
                    "WARN",
                    f"可选依赖 {label} {reason}（{group} 功能将降级/不可用）。",
                    False,
                )
            )
            diagnostics.append(
                f"可选依赖 {label}（{group} 功能）不可用：如需该功能请执行 "
                f"`python -m pip install {spec['distributions'][0]}`；缺少它不影响基础设计与环境检查。"
            )

    data = {
        "required": required_entries,
        "optional": optional_entries,
        "ml": ml_entries,
        "office": office_entries,
    }
    return data, checks, diagnostics


# ---------------------------------------------------------------------------
# Solver environment (read-only)
# ---------------------------------------------------------------------------
def _probe_pyaedt() -> dict[str, Any]:
    versions: dict[str, str] = {}
    errors: list[str] = []
    for name in ("ansys-aedt-core", "pyaedt"):
        try:
            versions[name] = str(importlib.metadata.version(name))
        except importlib.metadata.PackageNotFoundError:
            continue
        except Exception as exc:
            errors.append(_short_error(exc))
    version = versions.get("ansys-aedt-core") or versions.get("pyaedt")
    distribution = "ansys-aedt-core" if "ansys-aedt-core" in versions else ("pyaedt" if "pyaedt" in versions else None)
    core_importable = _module_spec_exists("ansys.aedt.core")
    legacy_importable = _module_spec_exists("pyaedt")
    importable = core_importable or legacy_importable
    result: dict[str, Any] = {
        "version": version,
        "distribution": distribution,
        "distributions": versions,
        "installed": bool(versions or importable),
        "importable": importable,
        "import_name": "ansys.aedt.core" if core_importable else ("pyaedt" if legacy_importable else None),
        "core_importable": core_importable,
        "legacy_importable": legacy_importable,
        "method": "importlib.metadata + importlib.util.find_spec (PyAEDT not imported)",
    }
    if errors:
        result["error"] = "; ".join(errors)
    return result


def _pe_version_strings(path: str | None) -> dict[str, str]:
    """Read PE file/product versions with the Win32 version API (no launch)."""
    if not path or os.name != "nt" or not os.path.isfile(path):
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


def _find_ansysedt() -> list[str]:
    hits: dict[str, str] = {}

    def add(candidate: str | None) -> bool:
        if not candidate:
            return False
        try:
            if os.path.isfile(candidate):
                absolute = os.path.abspath(candidate)
                hits.setdefault(os.path.normcase(absolute), absolute)
                return True
        except Exception:
            pass
        return False

    for name in ("ansysedt", "ansysedt.exe"):
        add(shutil.which(name))
    for root in _iter_install_roots(ANSYS_DEFAULT_ROOTS, ("ANSYSEM_ROOT", "AWP_ROOT", "ANSYSEMSV_ROOT")):
        found_in_root = add(os.path.join(root, "ansysedt.exe"))
        try:
            with os.scandir(root) as entries:
                for child in entries:
                    if child.is_dir():
                        candidate = os.path.join(child.path, "AnsysEM", "ansysedt.exe")
                        if add(candidate):
                            found_in_root = True
        except Exception:
            pass
        if found_in_root:
            continue
        try:
            for dirpath, dirnames, filenames in os.walk(root):
                lower = {f.lower(): f for f in filenames}
                if "ansysedt.exe" in lower:
                    add(os.path.join(dirpath, lower["ansysedt.exe"]))
                depth = dirpath.count(os.sep) - root.count(os.sep)
                if depth >= 4:
                    dirnames[:] = []
        except Exception:
            continue
    return sorted(hits.values(), key=lambda item: item.lower())[:12]


def _find_femm() -> dict[str, Any]:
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

    for name in ("femm", "femm.exe"):
        add(shutil.which(name))
    for root in _iter_install_roots(FEMM_DEFAULT_ROOTS, ()):
        add(os.path.join(root, "femm.exe"))
    paths = sorted(hits.values(), key=lambda item: item.lower())
    return {"found": bool(paths), "paths": paths, "path": paths[0] if paths else None}


def _find_plecs() -> dict[str, Any]:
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

    for name in PLECS_EXECUTABLE_NAMES + ("plecs",):
        add(shutil.which(name))
    roots = _iter_install_roots(PLECS_DEFAULT_ROOTS, ("PLECS_ROOT", "PLEXIM_ROOT"))
    for root in roots:
        for name in PLECS_EXECUTABLE_NAMES:
            add(os.path.join(root, name))
            add(os.path.join(root, "bin", name))
        try:
            with os.scandir(root) as entries:
                for child in entries:
                    if child.is_dir():
                        for name in PLECS_EXECUTABLE_NAMES:
                            add(os.path.join(child.path, name))
                            add(os.path.join(child.path, "bin", name))
        except Exception:
            pass
    paths = sorted(hits.values(), key=lambda item: item.lower())
    return {
        "found": bool(paths),
        "roots_checked": roots,
        "executables": paths,
        "path": paths[0] if paths else None,
    }


def _find_kicad_cli() -> dict[str, Any]:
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

    for name in ("kicad-cli", "kicad-cli.exe"):
        add(shutil.which(name))
    for directory in KICAD_DEFAULT_DIRS:
        add(os.path.join(directory, "kicad-cli.exe"))
    paths = sorted(hits.values(), key=lambda item: item.lower())
    return {"found": bool(paths), "paths": paths, "path": paths[0] if paths else None}


def _kicad_cli_version(path: str) -> dict[str, Any]:
    try:
        cp = _run_subprocess([path, "version"], timeout=5.0)
    except Exception as exc:
        return {"version": None, "returncode": None, "output": "", "error": _short_error(exc)}
    stdout = (getattr(cp, "stdout", "") or "").strip()
    stderr = (getattr(cp, "stderr", "") or "").strip()
    returncode = getattr(cp, "returncode", None)
    version = None
    if returncode == 0 and stdout:
        version = stdout.splitlines()[0].strip() or None
    error = stderr[:200] if returncode != 0 and stderr else (None if returncode == 0 else f"returncode={returncode}")
    return {"version": version, "returncode": returncode, "output": stdout[:200], "error": error}


def _list_processes() -> dict[str, Any]:
    result: dict[str, Any] = {
        "available": False,
        "platform": "windows" if os.name == "nt" else os.name,
        "processes": {},
        "error": None,
    }
    try:
        if os.name == "nt":
            cp = _run_subprocess(["tasklist", "/FO", "CSV", "/NH"], timeout=5.0)
            if getattr(cp, "returncode", 1) != 0:
                raise RuntimeError(f"tasklist rc={getattr(cp, 'returncode', None)}: {(getattr(cp, 'stderr', '') or '').strip()[:120]}")
            processes: dict[str, list[dict[str, Any]]] = {}
            for row in csv.reader(io.StringIO(getattr(cp, "stdout", "") or "")):
                if len(row) < 2:
                    continue
                name = (row[0] or "").strip()
                try:
                    pid = int((row[1] or "").strip())
                except ValueError:
                    continue
                if not name:
                    continue
                memory = row[4].strip() if len(row) > 4 and row[4] else None
                processes.setdefault(name.lower(), []).append({"pid": pid, "name": name, "memory": memory})
            result["processes"] = processes
            result["available"] = True
        else:
            cp = _run_subprocess(["ps", "-eo", "pid=,comm="], timeout=5.0)
            if getattr(cp, "returncode", 1) != 0:
                raise RuntimeError(f"ps rc={getattr(cp, 'returncode', None)}")
            processes = {}
            for line in (getattr(cp, "stdout", "") or "").splitlines():
                parts = line.strip().split(None, 1)
                if len(parts) != 2:
                    continue
                try:
                    pid = int(parts[0])
                except ValueError:
                    continue
                name = parts[1].strip()
                processes.setdefault(name.lower(), []).append({"pid": pid, "name": name, "memory": None})
            result["processes"] = processes
            result["available"] = True
    except Exception as exc:
        result["error"] = _short_error(exc)
    return result


def _probe_tcp_port(host: str, port: int, timeout: float = 0.25) -> dict[str, Any]:
    """TCP connect_ex probe only; never sends or receives payload bytes."""
    info: dict[str, Any] = {
        "host": host,
        "port": int(port),
        "listening": False,
        "timeout_s": float(timeout),
        "method": "tcp_connect_ex_no_payload",
        "error": None,
    }
    sock: socket.socket | None = None
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        rc = sock.connect_ex((host, int(port)))
        info["listening"] = rc == 0
        info["connect_ex_result"] = int(rc) if isinstance(rc, int) else rc
    except Exception as exc:
        info["error"] = _short_error(exc)
    finally:
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass
    return info


def _collect_solvers() -> tuple[dict[str, Any], list[dict[str, Any]], list[str]]:
    checks: list[dict[str, Any]] = []
    diagnostics: list[str] = []

    pyaedt = _probe_pyaedt()
    ansys_paths = _find_ansysedt()
    ansys_primary = ansys_paths[0] if ansys_paths else None
    ansys_pe = _pe_version_strings(ansys_primary) if ansys_primary else {}
    ansys_version = ansys_pe.get("product_version") or ansys_pe.get("file_version")

    femm_exec = _find_femm()
    femm_primary = femm_exec.get("path")
    femm_pe = _pe_version_strings(femm_primary) if femm_primary else {}
    femm_version = femm_pe.get("product_version") or femm_pe.get("file_version")
    pyfemm = _probe_dependency(PYFEMM_SPEC)

    plecs_install = _find_plecs()
    plecs_primary = plecs_install.get("path")
    plecs_pe = _pe_version_strings(plecs_primary) if plecs_primary else {}
    plecs_version = plecs_pe.get("product_version") or plecs_pe.get("file_version")

    kicad_found = _find_kicad_cli()
    kicad_version = _kicad_cli_version(kicad_found["path"]) if kicad_found.get("found") else {
        "version": None,
        "returncode": None,
        "output": "",
        "error": "kicad-cli not found",
    }

    process_probe = _list_processes()
    processes = process_probe.get("processes") if isinstance(process_probe.get("processes"), dict) else {}
    process_available = bool(process_probe.get("available"))

    def processes_for(names: Sequence[str]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for name in names:
            for proc in processes.get(name.lower(), []) or []:
                try:
                    out.append(dict(proc))
                except Exception:
                    continue
        return out

    ansys_procs = processes_for(["ansysedt.exe"])
    femm_procs = processes_for(["femm.exe"])
    plecs_procs = processes_for(["plecs.exe", "plecs_server.exe"])
    port = _probe_tcp_port("127.0.0.1", 1080, timeout=0.25)

    solvers: dict[str, Any] = {
        "pyaedt": pyaedt,
        "ansysedt": {
            "found": bool(ansys_paths),
            "path": ansys_primary,
            "paths": ansys_paths,
            "version": ansys_version,
            "version_info": ansys_pe,
            "running": bool(ansys_procs),
            "processes": ansys_procs,
        },
        "femm": {
            "found": femm_exec.get("found", False),
            "path": femm_primary,
            "paths": femm_exec.get("paths", []),
            "version": femm_version,
            "version_info": femm_pe,
            "running": bool(femm_procs),
            "processes": femm_procs,
            "pyfemm": pyfemm,
        },
        "plecs": {
            "install": {
                "found": plecs_install.get("found", False),
                "path": plecs_primary,
                "executables": plecs_install.get("executables", []),
                "roots_checked": plecs_install.get("roots_checked", []),
                "version": plecs_version,
                "version_info": plecs_pe,
            },
            "installed": bool(plecs_install.get("found")),
            "paths": plecs_install.get("executables", []),
            "version": plecs_version,
            "running": bool(plecs_procs),
            "processes": plecs_procs,
            "port": port,
            "port_1080_listening": bool(port.get("listening")),
        },
        "kicad": {
            "kicad_cli": {
                "found": bool(kicad_found.get("found")),
                "path": kicad_found.get("path"),
                "paths": kicad_found.get("paths", []),
                "version": kicad_version.get("version"),
                "version_output": kicad_version.get("output"),
                "returncode": kicad_version.get("returncode"),
                "error": kicad_version.get("error"),
            },
            "found": bool(kicad_found.get("found")),
            "path": kicad_found.get("path"),
            "version": kicad_version.get("version"),
        },
        "process_probe": {
            "available": process_available,
            "platform": process_probe.get("platform"),
            "error": process_probe.get("error"),
        },
    }

    # --- PyAEDT ---
    if pyaedt.get("importable"):
        checks.append(
            _check(
                "solver_pyaedt",
                "PASS",
                f"PyAEDT {pyaedt.get('version') or '版本未知'} 可导入（探测模块 {pyaedt.get('import_name')}，未实际导入）；"
                f"ansysedt.exe {'已找到' if ansys_paths else '未找到'}。",
                False,
            )
        )
    else:
        checks.append(
            _check("solver_pyaedt", "WARN", "未检测到可导入的 PyAEDT（ansys.aedt.core / pyaedt）；Maxwell 自动化不可用。", False)
        )
        diagnostics.append(
            "未检测到 PyAEDT：如需 Maxwell 自动化，请执行 `python -m pip install pyaedt`（或 `ansys-aedt-core`）并确认 "
            "ansysedt.exe 已安装；本检查不会导入或启动 AEDT。"
        )

    # --- ansysedt.exe ---
    if ansys_paths:
        state = (
            f"进程运行中（PID {', '.join(str(p.get('pid')) for p in ansys_procs)}）"
            if ansys_procs
            else "当前未检测到进程"
        )
        checks.append(
            _check(
                "solver_ansysedt",
                "PASS",
                f"ansysedt.exe 存在: {ansys_primary}；PE 版本 {ansys_version or '未知'}；{state}。只读探测，未启动/结束进程。",
                False,
            )
        )
        if ansys_procs:
            diagnostics.append(
                f"检测到 ansysedt.exe 正在运行（PID {', '.join(str(p.get('pid')) for p in ansys_procs)}）："
                "本环境检查完全只读，不会干扰或结束现有 AEDT 会话；求解期间请勿手动终止该进程。"
            )
    else:
        checks.append(
            _check(
                "solver_ansysedt",
                "WARN",
                "未找到 ansysedt.exe（已检查 PATH 与常见 AnsysEM 安装根）；Maxwell 自动化不可用。",
                False,
            )
        )
        diagnostics.append(
            "未找到 ansysedt.exe：如需 Maxwell 自动化，请安装 Ansys Electronics Desktop，或设置 ANSYSEM_ROOT* / AWP_ROOT* "
            "环境变量指向安装目录；本检查不会启动 AEDT。"
        )

    # --- pyfemm ---
    if pyfemm.get("importable"):
        checks.append(
            _check(
                "solver_pyfemm",
                "PASS",
                f"pyfemm {pyfemm.get('version') or '版本未知'} 可导入（仅 find_spec 探测，未导入模块、未启动 FEMM）。",
                False,
            )
        )
    else:
        if pyfemm.get("installed") and not pyfemm.get("importable"):
            detail = (
                f"发现 pyfemm 发行版元数据（版本 {pyfemm.get('version') or '未知'}）但模块不可导入；FEMM 自动化脚本将不可用。"
            )
        else:
            detail = "未检测到可导入的 pyfemm；FEMM 自动化脚本将不可用。"
        checks.append(_check("solver_pyfemm", "WARN", detail, False))
        diagnostics.append(
            "pyfemm 不可导入：可选执行 `python -m pip install pyfemm`，并确认 FEMM 安装路径/环境变量配置正确；"
            "本检查不会导入 pyfemm 或启动 FEMM。"
        )

    # --- FEMM executable ---
    if femm_exec.get("found"):
        state = f"进程运行中（PID {', '.join(str(p.get('pid')) for p in femm_procs)}）" if femm_procs else "当前未检测到进程"
        checks.append(
            _check(
                "solver_femm",
                "PASS",
                f"femm.exe 存在: {femm_primary}；PE 版本 {femm_version or '未知'}；{state}。只读探测，未启动/结束进程。",
                False,
            )
        )
        if femm_procs:
            diagnostics.append(
                f"检测到 femm.exe 正在运行（PID {', '.join(str(p.get('pid')) for p in femm_procs)}）："
                "本环境检查只读查询进程列表，不会启动或结束 FEMM。"
            )
    else:
        checks.append(
            _check("solver_femm", "WARN", "未找到 femm.exe（已检查 PATH 与常见 FEMM 安装目录）。", False)
        )
        diagnostics.append(
            "未找到 femm.exe：如需 FEMM 求解，请安装 FEMM 4.2 并将其 bin 目录加入 PATH（例如 D:\\Tools\\femm42\\bin）；"
            "本检查不会启动 FEMM。"
        )

    # --- PLECS install ---
    if plecs_install.get("found"):
        state = f"进程运行中（PID {', '.join(str(p.get('pid')) for p in plecs_procs)}）" if plecs_procs else "当前未检测到进程"
        checks.append(
            _check(
                "solver_plecs_install",
                "PASS",
                f"PLECS 安装存在: {plecs_primary}；PE 版本 {plecs_version or '未知'}；{state}。只读探测。",
                False,
            )
        )
        if plecs_procs:
            diagnostics.append(
                f"检测到 PLECS.exe 正在运行（PID {', '.join(str(p.get('pid')) for p in plecs_procs)}）："
                "本检查仅只读查询进程与 TCP 端口，不发送 RPC、不修改模型/注册表/首选项，也不会结束现有 PLECS 进程。"
            )
    else:
        checks.append(
            _check(
                "solver_plecs_install",
                "WARN",
                "未检测到 PLECS 安装（已检查 PATH 与常见 PLECS/Plexim 安装根）。",
                False,
            )
        )
        diagnostics.append(
            "未检测到 PLECS 安装：如需 PLECS 联调/仿真，请安装 PLECS Standalone 或将 PLECS.exe 所在目录加入 PATH；"
            "本检查不会启动 PLECS。"
        )

    # --- PLECS XML-RPC port (TCP connect_ex only) ---
    pids_text = ", ".join(str(p.get("pid")) for p in plecs_procs) if plecs_procs else "未检测到"
    if port.get("listening"):
        checks.append(
            _check(
                "solver_plecs_port_1080",
                "PASS",
                f"127.0.0.1:1080 处于监听状态（TCP connect_ex 探测，超时 {port.get('timeout_s')} s；未发送任何 RPC/XML-RPC 数据；PLECS 进程 PID: {pids_text}）。",
                False,
            )
        )
    else:
        err = f"；错误: {port.get('error')}" if port.get("error") else ""
        checks.append(
            _check(
                "solver_plecs_port_1080",
                "WARN",
                f"127.0.0.1:1080 未监听（TCP connect_ex 只读探测，超时 {port.get('timeout_s')} s；PLECS 进程 PID: {pids_text}{err}）。",
                False,
            )
        )
        diagnostics.append(
            "PLECS XML-RPC 端口 1080 未监听：如需 PLECS 联调，请在 PLECS 中手动开启 XML-RPC 服务并确认正在运行；"
            "本检查不启动 PLECS、不发送 RPC、不修改任何 PLECS 设置。"
        )

    # --- KiCad CLI ---
    if kicad_found.get("found") and kicad_version.get("version"):
        checks.append(
            _check(
                "solver_kicad_cli",
                "PASS",
                f"kicad-cli {kicad_version.get('version')} 可用: {kicad_found.get('path')}（通过 `kicad-cli version` 只读查询）。",
                False,
            )
        )
    elif kicad_found.get("found"):
        checks.append(
            _check(
                "solver_kicad_cli",
                "WARN",
                f"已找到 kicad-cli: {kicad_found.get('path')}，但版本查询失败（{kicad_version.get('error') or '未知原因'}）。",
                False,
            )
        )
        diagnostics.append(
            "kicad-cli 已找到但 `kicad-cli version` 查询失败：请确认 KiCad 安装完整且可在命令行运行；本检查不会修改 KiCad 配置。"
        )
    else:
        checks.append(_check("solver_kicad_cli", "WARN", "未找到 kicad-cli（已检查 PATH 与常见 KiCad 安装目录）。", False))
        diagnostics.append(
            "未找到 kicad-cli：如需 KiCad 导出/DRC 功能，请安装 KiCad 10 或将其 bin 目录加入 PATH；缺少它不影响 Studio 基础功能。"
        )

    # --- process list probe ---
    if process_available:
        checks.append(
            _check(
                "process_list_readable",
                "PASS",
                f"只读进程列表探测可用（{'tasklist' if os.name == 'nt' else 'ps'}）；仅用于匹配 ansysedt/FEMM/PLECS 进程，不输出完整进程列表。",
                False,
            )
        )
    else:
        checks.append(
            _check(
                "process_list_readable",
                "WARN",
                f"无法读取进程列表（{process_probe.get('error') or '未知原因'}）；求解器运行状态可能未知。",
                False,
            )
        )
        diagnostics.append(
            "进程列表只读探测失败：求解器进程是否正在运行无法确认，但不会影响环境检查其余项；请检查系统 tasklist/ps 命令是否可用。"
        )
    return solvers, checks, diagnostics


# ---------------------------------------------------------------------------
# Physical resources
# ---------------------------------------------------------------------------
def _format_gib(value_bytes: int | float | None) -> float | None:
    if value_bytes is None:
        return None
    try:
        return round(float(value_bytes) / GIB, 2)
    except (TypeError, ValueError):
        return None


def _memory_payload(
    available_bytes: int | None,
    total_bytes: int | None,
    source: str,
    used_bytes: int | None = None,
    error: str | None = None,
) -> dict[str, Any]:
    total = int(total_bytes) if total_bytes is not None else None
    available = int(available_bytes) if available_bytes is not None else None
    if used_bytes is None and total is not None and available is not None:
        used_bytes = total - available
    percent = None
    if total and available is not None:
        percent = round(available / total * 100.0, 1)
    return {
        "available_bytes": available,
        "total_bytes": total,
        "used_bytes": int(used_bytes) if used_bytes is not None else None,
        "available_gb": _format_gib(available),
        "total_gb": _format_gib(total),
        "percent_available": percent,
        "source": source,
        "ok": error is None and total is not None,
        "min_recommended_available_gb": MIN_AVAILABLE_MEMORY_GIB,
        "error": error,
    }


def _memory_from_psutil() -> dict[str, Any] | None:
    try:
        import psutil

        vm = psutil.virtual_memory()
        total = int(vm.total)
        available = int(vm.available)
        return _memory_payload(available, total, "psutil", used_bytes=total - available)
    except Exception:
        return None


def _memory_from_windows() -> dict[str, Any]:
    from ctypes import wintypes

    class _MEMORYSTATUSEX(ctypes.Structure):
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

    stat = _MEMORYSTATUSEX()
    stat.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
    ok = ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))
    if not ok:
        raise OSError("GlobalMemoryStatusEx failed")
    total = int(stat.ullTotalPhys)
    available = int(stat.ullAvailPhys)
    return _memory_payload(available, total, "ctypes_GlobalMemoryStatusEx", used_bytes=total - available)


def _memory_from_posix() -> dict[str, Any]:
    page = int(os.sysconf("SC_PAGE_SIZE"))
    total = page * int(os.sysconf("SC_PHYS_PAGES"))
    available: int | None = None
    try:
        names = getattr(os, "sysconf_names", {})
        if "SC_AVPHYS_PAGES" in names:
            available = page * int(os.sysconf("SC_AVPHYS_PAGES"))
    except Exception:
        available = None
    return _memory_payload(available, total, "os_sysconf", used_bytes=(total - available) if available is not None else None)


def _memory_from_os() -> dict[str, Any]:
    if os.name == "nt":
        return _memory_from_windows()
    return _memory_from_posix()


def _memory_info() -> dict[str, Any]:
    notes: list[str] = []
    psutil_memory = _memory_from_psutil()
    if psutil_memory is not None:
        return psutil_memory
    notes.append("psutil unavailable")
    try:
        os_memory = _memory_from_os()
        if os_memory is not None:
            if notes:
                os_memory["fallback_reason"] = "; ".join(notes)
            return os_memory
    except Exception as exc:
        notes.append(_short_error(exc))
    return _memory_payload(None, None, "unavailable", error="; ".join(_dedupe(notes)) or "memory probe failed")


def _cpu_info() -> dict[str, Any]:
    logical: int | None = None
    try:
        count = os.cpu_count()
        logical = int(count) if count else None
    except Exception:
        logical = None
    physical: int | None = None
    sources = ["os.cpu_count"]
    try:
        import psutil

        count = psutil.cpu_count(logical=False)
        if count:
            physical = int(count)
            sources.append("psutil")
    except Exception:
        pass
    return {"logical_cores": logical, "physical_cores": physical, "source": " + ".join(sources)}


def _disk_info(path_like: str | os.PathLike[str] | None) -> dict[str, Any]:
    if path_like is None:
        return {
            "path": None,
            "mount": None,
            "total_bytes": None,
            "used_bytes": None,
            "free_bytes": None,
            "free_gb": None,
            "total_gb": None,
            "ok": False,
            "error": "temp directory unavailable",
        }
    try:
        absolute = os.path.abspath(os.fspath(path_like))
        mount = Path(absolute).anchor or absolute
        usage = shutil.disk_usage(mount)
        total = int(usage.total)
        used = int(usage.used)
        free = int(usage.free)
        return {
            "path": str(path_like),
            "mount": mount,
            "total_bytes": total,
            "used_bytes": used,
            "free_bytes": free,
            "free_gb": _format_gib(free),
            "total_gb": _format_gib(total),
            "ok": True,
            "error": None,
        }
    except Exception as exc:
        return {
            "path": str(path_like),
            "mount": None,
            "total_bytes": None,
            "used_bytes": None,
            "free_bytes": None,
            "free_gb": None,
            "total_gb": None,
            "ok": False,
            "error": _short_error(exc),
        }


def _collect_resources(root: Path) -> tuple[dict[str, Any], list[dict[str, Any]], list[str]]:
    checks: list[dict[str, Any]] = []
    diagnostics: list[str] = []
    memory = _memory_info()
    cpu = _cpu_info()
    project_disk = _disk_info(root)
    try:
        temp_path: str | None = tempfile.gettempdir()
        temp_error: str | None = None
    except Exception as exc:
        temp_path = None
        temp_error = _short_error(exc)
    temp_disk = _disk_info(temp_path)
    if temp_error and not temp_disk.get("error"):
        temp_disk["error"] = temp_error

    available = memory.get("available_bytes")
    if memory.get("ok") and available is not None:
        available_gb = memory.get("available_gb")
        if available >= MIN_AVAILABLE_MEMORY_GIB * GIB:
            checks.append(
                _check(
                    "memory_available",
                    "PASS",
                    f"可用物理内存 {available_gb} GiB / 共 {memory.get('total_gb')} GiB（来源 {memory.get('source')}；"
                    f"重型 3D 求解建议门槛 {MIN_AVAILABLE_MEMORY_GIB} GiB）。",
                    False,
                )
            )
        else:
            checks.append(
                _check(
                    "memory_available",
                    "WARN",
                    f"可用物理内存仅 {available_gb} GiB / 共 {memory.get('total_gb')} GiB（来源 {memory.get('source')}），"
                    f"低于重型 3D 求解建议门槛 {MIN_AVAILABLE_MEMORY_GIB} GiB。",
                    False,
                )
            )
            diagnostics.append(
                f"可用物理内存仅 {available_gb} GiB（共 {memory.get('total_gb')} GiB）：低于 Maxwell 3D 等重型求解的 "
                f"{MIN_AVAILABLE_MEMORY_GIB} GiB 建议门槛；轻量 L0/L1 分析与 Studio 页面不受影响，运行重任务前请关闭占用内存的程序"
                "或增加内存（不要终止他人的求解进程）。"
            )
    else:
        reason = memory.get("error") or ("可用物理内存未知" if memory.get("ok") else "未知原因")
        checks.append(
            _check(
                "memory_available",
                "WARN",
                f"物理内存探测不可用或可用量未知：{reason}。",
                False,
            )
        )
        diagnostics.append(
            "无法读取物理内存信息：请确认 psutil 可用，或检查系统接口（Windows GlobalMemoryStatusEx / Unix sysconf）；"
            "在确认可用内存前请避免启动重型 3D 求解。"
        )

    logical = cpu.get("logical_cores")
    if logical:
        physical = cpu.get("physical_cores")
        physical_text = str(physical) if physical else "未知"
        checks.append(
            _check(
                "cpu_cores",
                "PASS",
                f"CPU 逻辑核: {logical}（物理核: {physical_text}；来源 {cpu.get('source')}）。",
                False,
            )
        )
    else:
        checks.append(_check("cpu_cores", "WARN", "无法确定 CPU 逻辑核数。", False))
        diagnostics.append("无法确定 CPU 逻辑核数：请检查系统接口；并行任务数应保守设置。")

    for label, check_name, disk in (
        ("项目盘", "disk_project_free", project_disk),
        ("临时盘", "disk_temp_free", temp_disk),
    ):
        if disk.get("ok") and disk.get("free_bytes") is not None:
            free_bytes = disk["free_bytes"]
            if free_bytes >= MIN_FREE_DISK_GIB * GIB:
                checks.append(
                    _check(
                        check_name,
                        "PASS",
                        f"{label} {disk.get('mount')} 可用 {disk.get('free_gb')} GiB / 共 {disk.get('total_gb')} GiB"
                        f"（路径 {disk.get('path')}；建议保留 >= {MIN_FREE_DISK_GIB} GiB）。",
                        False,
                    )
                )
            else:
                checks.append(
                    _check(
                        check_name,
                        "WARN",
                        f"{label} {disk.get('mount')} 可用空间仅 {disk.get('free_gb')} GiB / 共 {disk.get('total_gb')} GiB"
                        f"（低于 {MIN_FREE_DISK_GIB} GiB 建议值）。",
                        False,
                    )
                )
                diagnostics.append(
                    f"{label}（{disk.get('mount')}）可用空间仅 {disk.get('free_gb')} GiB：低于 {MIN_FREE_DISK_GIB} GiB 建议值，"
                    "求解临时文件与产物写入可能失败；请清理临时文件或更换工作盘。"
                )
        else:
            checks.append(
                _check(check_name, "WARN", f"{label}磁盘空间探测失败：{disk.get('error') or '未知原因'}。", False)
            )
            diagnostics.append(
                f"{label}磁盘空间探测失败：无法确认可用空间；请检查路径与系统磁盘接口，避免在空间未知时启动大型求解/导出任务。"
            )

    data = {"memory": memory, "cpu": cpu, "disk": {"project": project_disk, "temp": temp_disk}}
    return data, checks, diagnostics


# ---------------------------------------------------------------------------
# Directories / data files / V1 workspace
# ---------------------------------------------------------------------------
def _collect_directories(root: Path) -> tuple[dict[str, Any], list[dict[str, Any]], list[str]]:
    checks: list[dict[str, Any]] = []
    diagnostics: list[str] = []
    data: dict[str, Any] = {}

    def path_entry(relative: str, label: str, required: bool, kind: str) -> dict[str, Any]:
        full = root / relative
        try:
            exists = full.exists()
            is_dir = full.is_dir()
            is_file = full.is_file()
        except Exception:
            exists = is_dir = is_file = False
        return {
            "path": str(full),
            "relative": relative,
            "label": label,
            "kind": kind,
            "exists": bool(exists),
            "is_dir": bool(is_dir),
            "is_file": bool(is_file),
            "required": bool(required),
        }

    for key, relative, label in REQUIRED_DIRECTORY_SPECS:
        entry = path_entry(relative, label, True, "dir")
        data[key] = entry
        if entry["exists"] and entry["is_dir"]:
            checks.append(_check(f"dir_{key}", "PASS", f"{label}存在: {entry['path']}。", True))
        else:
            checks.append(_check(f"dir_{key}", "FAIL", f"缺少必需目录 {relative}（{label}）；当前项目根可能不正确。", True))
            diagnostics.append(
                f"缺少必需目录 `{relative}`（{label}）：请确认在 PlanarMag-Design-OS 项目根目录运行（当前根: {root}），并检查仓库完整性。"
            )

    for key, relative, label in OPTIONAL_DIRECTORY_SPECS:
        entry = path_entry(relative, label, False, "dir")
        data[key] = entry
        if entry["exists"] and entry["is_dir"]:
            checks.append(_check(f"dir_{key}", "PASS", f"{label}存在: {entry['path']}。", False))
        else:
            checks.append(_check(f"dir_{key}", "WARN", f"缺少可选目录 {relative}（{label}）。", False))
            diagnostics.append(
                f"缺少可选目录 `{relative}`（{label}）：对应功能可能不可用；如项目应包含该目录，请确认仓库文件完整。"
            )

    for key, relative, required, label in KEY_FILE_SPECS:
        entry = path_entry(relative, label, required, "file")
        data[key] = entry
        if entry["exists"] and entry["is_file"]:
            checks.append(_check(f"file_{key}", "PASS", f"{label}存在: {entry['path']}。", required))
        else:
            status = "FAIL" if required else "WARN"
            prefix = "缺少必需" if required else "缺少可选"
            checks.append(_check(f"file_{key}", status, f"{prefix}文件 {relative}（{label}）。", required))
            diagnostics.append(
                f"{prefix}文件 `{relative}`（{label}）：请确认项目根目录正确（当前根: {root}）以及仓库文件完整。"
            )

    ws_path = root / V1_WORKSPACE_REL
    try:
        ws_exists = ws_path.exists()
        ws_is_dir = ws_path.is_dir()
    except Exception:
        ws_exists = ws_is_dir = False
    writable = False
    if ws_exists and ws_is_dir:
        try:
            writable = bool(os.access(ws_path, os.W_OK))
        except Exception:
            writable = False
    workspace = {
        "path": str(ws_path),
        "relative": V1_WORKSPACE_REL,
        "label": "V1 Studio 工作区",
        "kind": "dir",
        "exists": bool(ws_exists),
        "is_dir": bool(ws_is_dir),
        "is_file": False,
        "writable": bool(writable),
        "method": "os.access(W_OK); no probe file written",
        "required": False,
    }
    data["v1_workspace"] = workspace
    if not ws_exists:
        checks.append(
            _check(
                "workspace_v1_writable",
                "WARN",
                f"V1 工作区 {V1_WORKSPACE_REL} 不存在（未自动创建），可写性为 false。",
                False,
            )
        )
        diagnostics.append(
            f"V1 工作区 `{V1_WORKSPACE_REL}` 不存在：检查未创建该目录；在保存 V1 任务输出前，请由主控/用户创建并确认当前用户具有写权限。"
        )
    elif not ws_is_dir:
        checks.append(
            _check("workspace_v1_writable", "WARN", f"V1 工作区路径 {V1_WORKSPACE_REL} 存在但不是目录，可写性为 false。", False)
        )
        diagnostics.append(
            f"V1 工作区路径 `{V1_WORKSPACE_REL}` 不是目录：请检查该路径；检查未修改任何文件。"
        )
    elif writable:
        checks.append(
            _check(
                "workspace_v1_writable",
                "PASS",
                f"V1 工作区 {V1_WORKSPACE_REL} 存在且当前进程具有写权限（os.access W_OK；未写入探测文件）。",
                False,
            )
        )
    else:
        checks.append(
            _check(
                "workspace_v1_writable",
                "WARN",
                f"V1 工作区 {V1_WORKSPACE_REL} 存在但当前进程无写权限（os.access W_OK=false）。",
                False,
            )
        )
        diagnostics.append(
            f"V1 工作区 `{V1_WORKSPACE_REL}` 不可写：请检查目录权限或磁盘只读状态；检查未尝试创建/修改任何文件，任务输出可能失败。"
        )

    return data, checks, diagnostics


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
def _resolve_root(root: str | os.PathLike[str] | None) -> tuple[Path, str | None]:
    error: str | None = None
    if root is None:
        candidate = DEFAULT_ROOT
    else:
        try:
            candidate = Path(os.fspath(root)).expanduser()
        except Exception as exc:
            candidate = DEFAULT_ROOT
            error = f"无效的 root 参数（{_short_error(exc)}），已回退到默认项目根 {DEFAULT_ROOT}。"
    try:
        resolved = candidate.resolve()
    except Exception:
        try:
            resolved = Path(os.path.abspath(str(candidate)))
        except Exception:
            resolved = DEFAULT_ROOT
    return resolved, error


def _as_version(value: Any) -> str | None:
    if value is None:
        return None
    try:
        return str(value)
    except Exception:
        return None


def _build_versions(env: Mapping[str, Any]) -> dict[str, str | None]:
    python_info = env.get("python") if isinstance(env.get("python"), dict) else {}
    project = env.get("project") if isinstance(env.get("project"), dict) else {}
    dependencies = env.get("dependencies") if isinstance(env.get("dependencies"), dict) else {}
    required = dependencies.get("required") if isinstance(dependencies.get("required"), dict) else {}
    optional = dependencies.get("optional") if isinstance(dependencies.get("optional"), dict) else {}
    solvers = env.get("solvers") if isinstance(env.get("solvers"), dict) else {}
    femm = solvers.get("femm") if isinstance(solvers.get("femm"), dict) else {}
    plecs = solvers.get("plecs") if isinstance(solvers.get("plecs"), dict) else {}
    kicad = solvers.get("kicad") if isinstance(solvers.get("kicad"), dict) else {}
    pyaedt = solvers.get("pyaedt") if isinstance(solvers.get("pyaedt"), dict) else {}
    ansysedt = solvers.get("ansysedt") if isinstance(solvers.get("ansysedt"), dict) else {}
    plecs_install = plecs.get("install") if isinstance(plecs.get("install"), dict) else {}
    femm_pyfemm = femm.get("pyfemm") if isinstance(femm.get("pyfemm"), dict) else {}

    versions: dict[str, str | None] = {
        "python": _as_version(python_info.get("version")),
        "planarmag": _as_version(project.get("version")),
        "studio": _as_version(project.get("studio_version")),
    }
    for key in ("numpy", "scipy", "pandas", "matplotlib", "pydantic", "jsonschema", "pymupdf", "requests"):
        entry = required.get(key) if isinstance(required.get(key), dict) else {}
        versions[key] = _as_version(entry.get("version"))
    for key in ("sklearn", "xgboost", "lightgbm", "docx", "openpyxl", "reportlab"):
        entry = optional.get(key) if isinstance(optional.get(key), dict) else {}
        versions[key] = _as_version(entry.get("version"))
    versions["pyaedt"] = _as_version(pyaedt.get("version"))
    versions["ansysedt"] = _as_version(ansysedt.get("version"))
    versions["femm"] = _as_version(femm.get("version"))
    versions["pyfemm"] = _as_version(femm_pyfemm.get("version"))
    versions["plecs"] = _as_version(plecs_install.get("version") or plecs.get("version"))
    versions["kicad_cli"] = _as_version(kicad.get("version"))
    return versions


def scan_environment(root: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    """Run a complete, read-only environment scan and return JSON-safe dict."""
    scanned_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    root_path, root_error = _resolve_root(root)
    checks: list[dict[str, Any]] = []
    diagnostics: list[str] = []
    if root_error:
        checks.append(_check("root_argument", "WARN", root_error, False))
        diagnostics.append(root_error + " 请传入有效的项目根目录路径。")
    try:
        root_exists = bool(root_path.exists())
    except Exception:
        root_exists = False

    env: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "status": "OK",
        "hardware": HARDWARE_STATUS,
        "scanned_at": scanned_at,
        "scanned_at_utc": scanned_at,
        "root": str(root_path),
        "root_exists": root_exists,
        "python": {},
        "project": {},
        "git": {},
        "dependencies": {"required": {}, "optional": {}, "ml": {}, "office": {}},
        "solvers": {},
        "resources": {},
        "directories": {},
        "v1_workspace": {},
        "versions": {},
        "checks": [],
        "diagnostics": [],
    }

    collectors: tuple[tuple[str, Any, bool], ...] = (
        ("python", _collect_python, True),
        ("project", lambda: _collect_project(root_path), True),
        ("git", lambda: _collect_git(root_path), False),
        ("dependencies", _collect_dependencies, True),
        ("solvers", _collect_solvers, False),
        ("resources", lambda: _collect_resources(root_path), False),
        ("directories", lambda: _collect_directories(root_path), True),
    )
    for key, collector, required in collectors:
        try:
            data, section_checks, section_diagnostics = collector()
            env[key] = data
            checks.extend(section_checks)
            diagnostics.extend(section_diagnostics)
        except Exception as exc:
            env[key] = {"error": _short_error(exc)}
            status = "FAIL" if required else "WARN"
            checks.append(_check(f"{key}_probe", status, f"环境探测异常：{_short_error(exc)}", required))
            diagnostics.append(
                f"{key} 环境探测异常（{type(exc).__name__}）：该异常已隔离，其余检查继续执行；请检查本机环境或依赖安装。"
            )

    directories = env.get("directories")
    if isinstance(directories, dict) and isinstance(directories.get("v1_workspace"), dict):
        env["v1_workspace"] = directories["v1_workspace"]
    env["checks"] = checks
    env["diagnostics"] = _dedupe(diagnostics)
    env["status"] = _overall_status(checks)
    counts = {state: sum(1 for c in checks if c.get("status") == state) for state in ("PASS", "WARN", "FAIL")}
    counts["total"] = len(checks)
    env["check_counts"] = counts
    if not env["diagnostics"]:
        env["diagnostics"] = [
            "环境检查未发现需要处理的缺失项；求解器探测均为只读，硬件保持 NOT_RELEASED（仅研究用途，不可用于制造/上电）。"
        ]
    env["versions"] = _build_versions(env)
    return env


def format_report(env: Mapping[str, Any]) -> str:
    """Render a readable Chinese plain-text report from scan_environment()."""
    lines: list[str] = []
    status = env.get("status", "UNKNOWN")
    lines.append("PM-DOS Studio V1 环境检查报告")
    lines.append(
        f"状态: {status} | 硬件: {env.get('hardware', HARDWARE_STATUS)} | "
        f"扫描时间(UTC): {env.get('scanned_at_utc') or env.get('scanned_at')}"
    )
    lines.append(f"项目根: {env.get('root')}（存在: {env.get('root_exists')}）")

    py = env.get("python") if isinstance(env.get("python"), dict) else {}
    project = env.get("project") if isinstance(env.get("project"), dict) else {}
    lines.append(
        f"Python: {py.get('version')}（{py.get('implementation')}，可执行文件 {py.get('executable')}；平台 {py.get('platform')}）"
    )
    lines.append(
        f"项目/Studio 版本: {project.get('version')} / {project.get('studio_version')}；硬件状态: {env.get('hardware', HARDWARE_STATUS)}"
    )

    git = env.get("git") if isinstance(env.get("git"), dict) else {}
    if git.get("available"):
        ref = f"{git.get('branch') or '(detached)'}@{git.get('head_short') or git.get('head')}"
        lines.append(f"Git: {ref} | 工作树条目数: {git.get('worktree_entries')} | 探测方式: {git.get('method')}")
    else:
        error = f"（{git.get('error')}）" if git.get("error") else ""
        lines.append(f"Git: 不可用{error}")

    resources = env.get("resources") if isinstance(env.get("resources"), dict) else {}
    memory = resources.get("memory") if isinstance(resources.get("memory"), dict) else {}
    cpu = resources.get("cpu") if isinstance(resources.get("cpu"), dict) else {}
    disk = resources.get("disk") if isinstance(resources.get("disk"), dict) else {}
    project_disk = disk.get("project") if isinstance(disk.get("project"), dict) else {}
    temp_disk = disk.get("temp") if isinstance(disk.get("temp"), dict) else {}
    lines.append(
        f"物理资源: 可用内存 {memory.get('available_gb')} GiB / 总 {memory.get('total_gb')} GiB"
        f"（来源 {memory.get('source')}）；CPU 逻辑核 {cpu.get('logical_cores')}"
    )
    lines.append(
        f"磁盘: 项目盘 {project_disk.get('mount')} 可用 {project_disk.get('free_gb')} GiB；"
        f"临时盘 {temp_disk.get('mount')} 可用 {temp_disk.get('free_gb')} GiB"
    )

    dependencies = env.get("dependencies") if isinstance(env.get("dependencies"), dict) else {}
    required = dependencies.get("required") if isinstance(dependencies.get("required"), dict) else {}
    if required:
        req_parts = []
        for key, entry in required.items():
            if isinstance(entry, dict):
                state = entry.get("version") or ("可导入" if entry.get("importable") else "缺失")
                req_parts.append(f"{key}={state}")
        if req_parts:
            lines.append("必需依赖: " + ", ".join(req_parts))
    optional = dependencies.get("optional") if isinstance(dependencies.get("optional"), dict) else {}
    if optional:
        opt_parts = []
        for key, entry in optional.items():
            if isinstance(entry, dict):
                state = entry.get("version") or ("可导入" if entry.get("importable") else "未安装")
                opt_parts.append(f"{key}={state}")
        if opt_parts:
            lines.append("可选依赖: " + ", ".join(opt_parts))

    solvers = env.get("solvers") if isinstance(env.get("solvers"), dict) else {}
    if solvers and "pyaedt" in solvers:
        pyaedt = solvers.get("pyaedt") if isinstance(solvers.get("pyaedt"), dict) else {}
        ansysedt = solvers.get("ansysedt") if isinstance(solvers.get("ansysedt"), dict) else {}
        femm = solvers.get("femm") if isinstance(solvers.get("femm"), dict) else {}
        pyfemm = femm.get("pyfemm") if isinstance(femm.get("pyfemm"), dict) else {}
        plecs = solvers.get("plecs") if isinstance(solvers.get("plecs"), dict) else {}
        kicad = solvers.get("kicad") if isinstance(solvers.get("kicad"), dict) else {}
        pyaedt_state = pyaedt.get("version") or ("可导入" if pyaedt.get("importable") else "不可用")
        ansys_state = "已找到" if ansysedt.get("found") else "未找到"
        ansys_running = "（运行中）" if ansysedt.get("running") else ""
        femm_state = "已找到" if femm.get("found") else "未找到"
        femm_running = "（运行中）" if femm.get("running") else ""
        pyfemm_state = "可导入" if pyfemm.get("importable") else "不可导入"
        plecs_state = "已找到" if plecs.get("installed") else "未找到"
        plecs_running = "（运行中）" if plecs.get("running") else ""
        port_state = "监听" if plecs.get("port_1080_listening") else "未监听"
        kicad_state = kicad.get("version") or ("已找到" if kicad.get("found") else "未找到")
        lines.append(
            f"求解器: PyAEDT={pyaedt_state}；ansysedt={ansys_state}{ansys_running}@{ansysedt.get('version') or '版本未知'}；"
            f"FEMM={femm_state}{femm_running}；pyfemm={pyfemm_state}；PLECS={plecs_state}{plecs_running}；"
            f"端口1080={port_state}；kicad-cli={kicad_state}"
        )

    directories = env.get("directories") if isinstance(env.get("directories"), dict) else {}
    workspace = directories.get("v1_workspace") if isinstance(directories.get("v1_workspace"), dict) else {}
    if workspace:
        lines.append(
            f"V1 工作区: {workspace.get('relative')} 存在={workspace.get('exists')} 可写={workspace.get('writable')}"
            f"（{workspace.get('path')}）"
        )

    checks = env.get("checks") if isinstance(env.get("checks"), list) else []
    lines.append("")
    lines.append(f"检查项（共 {len(checks)} 项）:")
    for item in checks:
        if not isinstance(item, dict):
            continue
        required_flag = "必需" if item.get("required") else "可选"
        lines.append(f"  [{item.get('status')}] {item.get('name')} ({required_flag}): {item.get('detail')}")

    diagnostics = env.get("diagnostics") if isinstance(env.get("diagnostics"), list) else []
    lines.append("")
    lines.append("诊断与建议:")
    if diagnostics:
        for item in diagnostics:
            lines.append(f"  - {item}")
    else:
        lines.append("  - 无")
    lines.append("")
    lines.append("说明: 本报告为只读环境探测；硬件状态 NOT_RELEASED，不构成制造/上电/绝缘/热认证。")
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m planarmag.studio.environment",
        description="PlanarMag Design OS Studio V1 只读环境检查（硬件 NOT_RELEASED）",
    )
    parser.add_argument("--root", default=None, help="项目根目录（默认自动定位到 PlanarMag-Design-OS）")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出 scan_environment() 的完整结果")
    args = parser.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    env = scan_environment(args.root)
    if args.json:
        print(json.dumps(env, ensure_ascii=False, indent=2))
    else:
        print(format_report(env), end="")
    return 1 if env.get("status") == "ERRORS" else 0


if __name__ == "__main__":
    raise SystemExit(main())
