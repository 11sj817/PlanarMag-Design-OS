#!/usr/bin/env python
"""Static test-isolation and cross-platform portability audit (V0.1.8).

This script is a READ-ONLY static scanner for ``tests/test_*.py``.  It never
imports or executes tests, never calls a solver (FEMM / Maxwell / PLECS /
KiCad), never uses the network and never writes to the repository unless an
explicit ``--output`` / ``--snapshot-out`` path outside the protected tree is
provided (the designated audit artifact
``artifacts/validation/test_isolation_audit_v018.json`` is the only allowed
in-repo output path).

It looks for risks that tests could
  * overwrite real deliverable evidence (artifacts / datasets / databases /
    models / evaluation JSON / manifest / report / test_log);
  * invoke real solvers or network endpoints without an explicit opt-in;
  * rely on hard-coded Windows paths or backslash separators;
  * compare raw-byte SHA-256 digests of text files (line-ending sensitive);
  * require strict float equality across Python / library versions;
  * delete or scan temp directories outside the test's own sandbox;
  * depend on a missing ``.gitattributes`` / ``core.autocrlf`` setup.

``--verify-readonly`` hashes the protected tree before and after the scan and
records the result.  ``--snapshot-out`` / ``--compare-snapshot`` implement the
optional "hash before / after running tests externally" workflow without this
script ever running tests itself.

Exit codes: 0 scan completed; 2 high-severity findings with --fail-on-high;
3 snapshot drift with --fail-on-drift; 4 refused unsafe output path; 5 usage
error (missing root / tests directory).

Hardware status: NOT_RELEASED.  Findings are static observations, not proof
that tests are safe in every runtime environment.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

SCHEMA = "test_isolation_audit_v018"
SCHEMA_VERSION = "1.0"
AUDIT_REVISION = "V0.1.8"
TOOL_VERSION = "1.0.0"
HARDWARE_RELEASE_STATUS = "NOT_RELEASED"
DEFAULT_OUTPUT_REL = "artifacts/validation/test_isolation_audit_v018.json"
MAX_JSON_BYTES = 200 * 1024
MAX_FINDINGS = 420
MAX_EVIDENCE_CHARS = 170
MAX_RECOMMENDATION_CHARS = 240

TEXT_EXTENSIONS = {
    ".py", ".json", ".jsonl", ".md", ".txt", ".csv", ".tsv", ".toml",
    ".yml", ".yaml", ".cfg", ".ini", ".fec", ".anc", ".tab", ".dat", ".ps1",
}
SKIP_DIR_NAMES = {
    ".git", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache",
    ".venv", "venv", "node_modules",
}
PROTECTED_TOP_LEVEL = ("artifacts", "databases", "datasets", "docs", "src", "scripts", "tests")
PROTECTED_ROOT_FILES = ("AGENTS.md", "README.md", "pyproject.toml", ".gitignore", ".gitattributes")

SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2, "info": 3}
VALID_SEVERITIES = ("high", "medium", "low", "info")

SOLVER_SDK_ROOTS = {"pyfemm", "win32com", "comtypes", "ansys", "pyaedt", "plecs", "pcbnew", "kicad", "pyaess"}
NETWORK_ROOTS = {"requests", "urllib", "http", "socket", "xmlrpc", "httpx", "aiohttp"}
WRITE_METHODS = {"write_text", "write_bytes", "touch", "unlink", "rmdir"}
TEMP_CALL_NAMES = {
    "TemporaryDirectory", "mkdtemp", "mkstemp", "NamedTemporaryFile",
    "TemporaryFile", "SpooledTemporaryFile",
}
LIVE_SOLVER_CALLS = {
    "FemmSession", "openfemm", "solve_via_coupon", "run_mesh_convergence",
    "run_ac_probe", "run_study", "simulate_multilayer_case",
    "extract_port_conductance_matrix", "run_foil_scan", "run_airbox_study",
    "run_femm_job", "call_plecs_rpc", "run_plecs_live_probe", "run_drc",
    "export_via_array_board", "build_eddy_current_model",
    "extract_plecs_structure",
}
LIVE_SOLVER_NAME_RE = re.compile(
    r"(femm|maxwell|aedt|plecs|kicad|pcbnew|solve|simulate|analyze|drc|eda_)",
    re.IGNORECASE,
)
DELIVERABLE_TOKENS = (
    "DELIVERY_MANIFEST", "V0_1_RUN_REPORT", "V0_1_validation", "test_log.txt",
    "run_all_checks_console", "independent_audit.json", "new_data_summary",
)
RISKY_SCRIPT_NAMES = (
    "build_report.py", "audit_delivery.py", "summarize_new_data.py",
    "run_all_checks.py", "run_ci_checks.py", "compact_solver_artifacts.py",
)
OUTPUT_FLAGS = ("--out", "--json", "--md", "--output", "--out-dir", "--out-json", "--out-md", "-o")
HEX64_RE = re.compile(r"^[0-9a-fA-F]{64}$")
WIN_ABS_RE = re.compile(r"^(?:[A-Za-z]:[\\/]|\\\\[A-Za-z0-9_.-]+\\[A-Za-z0-9_.$-]+)")
REPO_REL_RE = re.compile(
    r"^(?:artifacts|databases|datasets|docs|src|scripts|tests|benchmarks|examples|projects|schemas|adapters)(?:[/\\]|$)"
)
REPO_REL_TOKENS = (
    "DELIVERY_MANIFEST", "V0_1_RUN_REPORT", "V0_1_validation", "test_log.txt",
    "simulation_factory.sqlite", "new_data_summary", "independent_audit",
)
TEXTUAL_PATH_TOKENS = (
    ".json", ".jsonl", ".md", ".txt", ".csv", ".py", ".toml", ".fec", ".anc",
    ".tab", "MODEL_DIR", "ARTIFACT", "SUMMARY_", "MANIFEST", "REPORT", "DOC_PATH",
    "DOMAIN_PY", "META_PATH", "EVAL_PATH", "SOURCE_JSON", "SCAN_JSON", "V015_JSON",
    "V016_JSON", "V014_JSON", "ART16", "ART17", "ART18", "ART15", "ARTIFACT_JSON",
    "ARTIFACT_MD", "SUMMARY_PATH", "README", "FBW_TAB", "INT_TAB", "DATA_DIR",
)
BINARY_PATH_TOKENS = (".sqlite", ".db", ".joblib", ".pkl", ".pickle", ".png", ".pdf", ".aedt", ".aedtresults", ".zip")
MODEL_API_FUNCS = {"evaluate_frozen_model", "rollback_model", "train_model_version", "set_model_status"}
MODEL_STORE_MUTATORS = {
    "transaction", "upsert_run", "upsert_sample", "upsert_model", "set_model_status",
    "register_model", "delete_model", "rollback_model", "execute", "executemany", "executescript",
}
SQL_WRITE_RE = re.compile(r"\b(INSERT|UPDATE|DELETE|REPLACE|CREATE|DROP|ALTER)\b", re.IGNORECASE)


# ---------------------------------------------------------------------------
# Generic helpers
# ---------------------------------------------------------------------------
def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def lf_normalize(data: bytes) -> bytes:
    return data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")


def _skip_rel_parts(rel_parts: Iterable[str]) -> bool:
    return any(part in SKIP_DIR_NAMES for part in rel_parts)


def _clip(text: str, limit: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _rel_posix(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except Exception:
        return path.as_posix()


def _iter_repo_files(root: Path) -> Iterable[Path]:
    """Yield files under protected top-level dirs plus root files, deterministic."""
    for name in PROTECTED_ROOT_FILES:
        p = root / name
        if p.is_file():
            yield p
    for top in PROTECTED_TOP_LEVEL:
        base = root / top
        if not base.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIR_NAMES)
            for fn in sorted(filenames):
                if fn.endswith((".pyc", ".pyo")):
                    continue
                yield Path(dirpath) / fn


def snapshot_tree(root: Path) -> dict[str, Any]:
    """Full SHA-256 snapshot of the protected tree (read-only)."""
    files: dict[str, dict[str, Any]] = {}
    total_bytes = 0
    h = hashlib.sha256()
    for path in sorted(_iter_repo_files(root), key=lambda p: _rel_posix(p, root)):
        rel = _rel_posix(path, root)
        if rel == "artifacts/validation/test_isolation_snapshot_v018.json":
            continue
        if rel.startswith("artifacts/experiments/PM020-") or rel.startswith("projects/EXPERIMENT-020/"):
            continue  # concurrent external experiment workspace, not part of this delivery
        size: int | None = None
        try:
            st = path.stat()
            size = st.st_size
            digest = sha256_file(path)
        except OSError as exc:
            # Files may be transiently locked by another process; record without failing.
            files[rel] = {"size": size, "sha256": None, "error": type(exc).__name__}
            continue
        files[rel] = {"size": st.st_size, "sha256": digest}
        total_bytes += st.st_size
        h.update(rel.encode("utf-8"))
        h.update(b"\0")
        h.update(digest.encode("ascii"))
        h.update(b"\n")
    return {
        "schema": "test_isolation_snapshot_v018",
        "created_at_utc": utc_now_iso(),
        "root": ".",
        "file_count": len(files),
        "total_bytes": total_bytes,
        "tree_sha256": h.hexdigest(),
        "files": files,
    }


def compare_snapshots(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    b = before.get("files") or {}
    a = after.get("files") or {}
    changed = sorted(k for k in b.keys() & a.keys() if b[k].get("sha256") != a[k].get("sha256") or b[k].get("size") != a[k].get("size"))
    added = sorted(a.keys() - b.keys())
    removed = sorted(b.keys() - a.keys())
    return {
        "before_tree_sha256": before.get("tree_sha256"),
        "after_tree_sha256": after.get("tree_sha256"),
        "before_file_count": len(b),
        "after_file_count": len(a),
        "changed_count": len(changed),
        "added_count": len(added),
        "removed_count": len(removed),
        "changed": changed[:25],
        "added": added[:25],
        "removed": removed[:25],
        "drift": bool(changed or added or removed),
        "snapshot_before_created_at_utc": before.get("created_at_utc"),
    }


# ---------------------------------------------------------------------------
# Repo text / EOL scanning and manifest analysis
# ---------------------------------------------------------------------------
def scan_repo_text_and_manifest(root: Path) -> dict[str, Any]:
    """Line-ending census of non-archive text files + manifest EOL dependency."""
    stats = {
        "text_files": 0, "lf_only": 0, "crlf_only": 0, "mixed": 0, "no_newline": 0,
        "by_area": {}, "archive_files_skipped": 0,
        "raw_sha_to_rel": {}, "lf_sha_to_rel": {}, "crlf_only_sha_to_rel": {},
    }
    raw_map: dict[str, list[str]] = {}
    lf_map: dict[str, list[str]] = {}
    crlf_only_map: dict[str, list[str]] = {}
    for top in PROTECTED_TOP_LEVEL:
        base = root / top
        if not base.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIR_NAMES)
            for fn in sorted(filenames):
                p = Path(dirpath) / fn
                if p.suffix.lower() not in TEXT_EXTENSIONS:
                    continue
                rel = _rel_posix(p, root)
                if rel.startswith("artifacts/archive/"):
                    stats["archive_files_skipped"] += 1
                    continue
                try:
                    data = p.read_bytes()
                except OSError:
                    continue
                n_crlf = data.count(b"\r\n")
                stripped = data.replace(b"\r\n", b"")
                n_lf = stripped.count(b"\n")
                n_cr = stripped.replace(b"\n", b"").count(b"\r")
                if n_crlf and not n_lf and not n_cr:
                    kind = "crlf_only"
                elif n_crlf and (n_lf or n_cr):
                    kind = "mixed"
                elif n_lf or n_cr:
                    kind = "lf_only"
                else:
                    kind = "no_newline"
                stats["text_files"] += 1
                stats[kind] += 1
                area = rel.split("/", 1)[0]
                area_stats = stats["by_area"].setdefault(area, {"lf_only": 0, "crlf_only": 0, "mixed": 0, "no_newline": 0})
                area_stats[kind] += 1
                raw_sha = sha256_bytes(data)
                lf_bytes = lf_normalize(data)
                lf_sha = sha256_bytes(lf_bytes)
                raw_map.setdefault(raw_sha, []).append(rel)
                lf_map.setdefault(lf_sha, []).append(rel)
                if raw_sha != lf_sha:
                    crlf_only_map.setdefault(raw_sha, []).append(rel)
    stats["raw_sha_to_rel"] = raw_map
    stats["lf_sha_to_rel"] = lf_map
    stats["crlf_only_sha_to_rel"] = crlf_only_map

    manifest_info: dict[str, Any] = {
        "exists": False, "entries": 0, "checked_text_entries": 0,
        "raw_match": 0, "lf_match": 0, "crlf_only_hash_count": 0,
        "lf_only_hash_count": 0, "mismatch_or_missing": 0,
        "crlf_only_examples": [],
    }
    manifest_path = root / "artifacts" / "DELIVERY_MANIFEST.json"
    if manifest_path.is_file():
        manifest_info["exists"] = True
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            files = manifest.get("files") if isinstance(manifest, dict) else None
            if isinstance(files, dict):
                manifest_info["entries"] = len(files)
                for rel, entry in sorted(files.items()):
                    if not isinstance(entry, dict):
                        continue
                    p = root / rel
                    if p.suffix.lower() not in TEXT_EXTENSIONS or not p.is_file():
                        continue
                    manifest_info["checked_text_entries"] += 1
                    data = p.read_bytes()
                    raw_sha = sha256_bytes(data)
                    lf_sha = sha256_bytes(lf_normalize(data))
                    recorded = entry.get("sha256")
                    if recorded == raw_sha:
                        manifest_info["raw_match"] += 1
                    if recorded == lf_sha:
                        manifest_info["lf_match"] += 1
                    if recorded == raw_sha and raw_sha != lf_sha:
                        manifest_info["crlf_only_hash_count"] += 1
                        if len(manifest_info["crlf_only_examples"]) < 8:
                            manifest_info["crlf_only_examples"].append({"path": rel, "crlf_bytes": len(data), "lf_bytes": len(lf_normalize(data))})
                    elif recorded == lf_sha and raw_sha != lf_sha:
                        manifest_info["lf_only_hash_count"] += 1
                    elif recorded != raw_sha and recorded != lf_sha:
                        manifest_info["mismatch_or_missing"] += 1
        except Exception as exc:  # noqa: BLE001 - malformed manifest is evidence
            manifest_info["parse_error"] = f"{type(exc).__name__}: {exc}"

    gitattributes = root / ".gitattributes"
    ga_info: dict[str, Any] = {"exists": gitattributes.is_file(), "lines": [], "has_text_auto": False, "has_eol_lf": False}
    if gitattributes.is_file():
        text = gitattributes.read_text(encoding="utf-8", errors="replace")
        lines = [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("#")]
        ga_info["lines"] = lines[:40]
        ga_info["has_text_auto"] = any("text=auto" in ln for ln in lines)
        ga_info["has_eol_lf"] = any("eol=lf" in ln for ln in lines)

    git_config: dict[str, Any] = {"exists": (root / ".git" / "config").is_file(), "core_autocrlf": None}
    cfg_path = root / ".git" / "config"
    if cfg_path.is_file():
        try:
            cfg_text = cfg_path.read_text(encoding="utf-8", errors="replace")
            m = re.search(r"^\s*autocrlf\s*=\s*(\S+)", cfg_text, re.MULTILINE | re.IGNORECASE)
            if m:
                git_config["core_autocrlf"] = m.group(1)
        except OSError:
            pass
    return {"eol": stats, "manifest": manifest_info, "gitattributes": ga_info, "git_config": git_config}


# ---------------------------------------------------------------------------
# AST / taint helpers
# ---------------------------------------------------------------------------
def _dotted(node: ast.AST | None) -> str:
    if node is None:
        return ""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _dotted(node.value)
        return f"{base}.{node.attr}" if base else node.attr
    if isinstance(node, ast.Call):
        return _dotted(node.func) + "()"
    if isinstance(node, ast.Subscript):
        return _dotted(node.value) + "[]"
    if isinstance(node, ast.Constant):
        return repr(node.value)
    return ""


def _attr_or_name(call: ast.Call) -> str:
    f = call.func
    if isinstance(f, ast.Attribute):
        return f.attr
    if isinstance(f, ast.Name):
        return f.id
    return ""


def _env_key(target: ast.AST) -> str | None:
    if isinstance(target, ast.Name):
        return target.id
    if isinstance(target, ast.Attribute):
        if isinstance(target.value, ast.Name) and target.value.id in ("self", "cls"):
            return f"{target.value.id}.{target.attr}"
        return None
    return None


def _is_temp_call(node: ast.AST) -> bool:
    if not isinstance(node, ast.Call):
        return False
    name = _attr_or_name(node)
    if name in TEMP_CALL_NAMES:
        return True
    dotted = _dotted(node.func)
    return any(dotted.endswith("." + n) or dotted == n for n in TEMP_CALL_NAMES)


def _const_str(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _const_repo_rel(text: str) -> bool:
    """Only path-like literals (top-level repo dir prefix) count as repo-relative.

    Bare filenames such as ``simulation_factory.sqlite`` or ``DELIVERY_MANIFEST``
    are intentionally NOT tainted: they are joined to either ROOT or a temp root
    and the prefix decides the owner.
    """
    t = text.strip()
    if not t:
        return False
    return bool(REPO_REL_RE.match(t))


def _combine(kinds: set[str]) -> str:
    kinds = {k for k in kinds if k and k != "unknown"}
    if not kinds:
        return "unknown"
    if "repo" in kinds:
        return "repo"
    if "winabs" in kinds:
        return "winabs"
    if "temp" in kinds:
        return "temp"
    if "repo_rel" in kinds:
        return "repo_rel"
    return "unknown"


def _expr_kind(node: ast.AST | None, env: dict[str, str]) -> str:
    """Lightweight taint: temp / repo / repo_rel / winabs / unknown."""
    if node is None:
        return "unknown"
    if isinstance(node, ast.Constant):
        if isinstance(node.value, str):
            s = node.value
            if WIN_ABS_RE.match(s):
                return "winabs"
            if _const_repo_rel(s):
                return "repo_rel"
        return "unknown"
    if isinstance(node, ast.Name):
        if node.id == "__file__":
            return "repo"
        return env.get(node.id, "unknown")
    if isinstance(node, ast.Attribute):
        if node.attr == "__file__":
            return "repo"
        full = _env_key(node)
        if full and full in env:
            return env[full]
        dotted = _dotted(node)
        if dotted.endswith("DEFAULT_TEMP_ROOT"):
            return "temp"
        # Leaf string attributes: temp paths stay temp; repo-leaf filenames do not taint joins
        if node.attr in ("name", "stem", "suffix"):
            base_kind = _expr_kind(node.value, env)
            return "temp" if base_kind == "temp" else "unknown"
        if node.attr in ("drive", "anchor"):
            return "unknown"
        # Module-level helper attribute (e.g. scan.DEFAULT_TEMP_ROOT) -> temp root
        if isinstance(node.value, ast.Name) and node.attr.startswith("DEFAULT_TEMP"):
            return "temp"
        return _expr_kind(node.value, env)
    if isinstance(node, ast.Subscript):
        return _expr_kind(node.value, env)
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Div, ast.Add)):
        return _combine({_expr_kind(node.left, env), _expr_kind(node.right, env)})
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        # Large literal tables are test data, never path targets; avoid deep traversal.
        if len(node.elts) > 16:
            return "unknown"
        return _combine({_expr_kind(e, env) for e in node.elts[:16]})
    if isinstance(node, ast.Dict):
        if len(node.values) > 16:
            return "unknown"
        return _combine({_expr_kind(v, env) for v in node.values[:16]})
    if isinstance(node, ast.JoinedStr):
        return _combine({_expr_kind(v, env) for v in node.values[:8]})
    if isinstance(node, (ast.Starred, ast.Await, ast.NamedExpr)):
        return _expr_kind(node.value, env)
    if isinstance(node, ast.UnaryOp):
        return _expr_kind(node.operand, env)
    if isinstance(node, ast.IfExp):
        return _combine({_expr_kind(node.body, env), _expr_kind(node.orelse, env)})
    if isinstance(node, ast.Call):
        dotted = _dotted(node.func)
        name = _attr_or_name(node)
        if _is_temp_call(node):
            return "temp"
        if dotted.endswith("DEFAULT_TEMP_ROOT"):
            return "temp"
        # Path(...) / str(...) / resolve() etc. propagate argument/receiver kind
        if name in ("Path", "PurePath", "PosixPath", "WindowsPath", "str", "resolve", "absolute", "expanduser", "join", "joinpath", "with_name", "with_suffix"):
            kinds = {_expr_kind(a, env) for a in node.args}
            if isinstance(node.func, ast.Attribute):
                kinds.add(_expr_kind(node.func.value, env))
            return _combine(kinds)
        if name in ("SimulationStore", "connect"):
            return _combine({_expr_kind(a, env) for a in node.args})
        if name in ("transaction", "cursor"):
            if isinstance(node.func, ast.Attribute):
                return _expr_kind(node.func.value, env)
            return "unknown"
        if name in ("get_samples", "list_models", "get_model", "summary"):
            return "unknown"
        lower = (name or "").lower()
        if any(tok in lower for tok in ("tempdir", "temp_dir", "tmpdir")):
            return "temp"
        if any(tok in lower for tok in ("fixture", "synthetic", "copy", "temp")):
            arg_kinds = {_expr_kind(a, env) for a in node.args}
            if "temp" in arg_kinds:
                return "temp"
        if "read_only" in lower or lower.startswith("_read"):
            return "unknown"
        return "unknown"
    return "unknown"


def _scope_data(func: ast.AST) -> tuple[list[tuple[list[ast.AST], ast.AST]], list[tuple[str, ast.AST]]]:
    """Collect assignments and with-bindings once per function (cached by caller)."""
    assigns: list[tuple[list[ast.AST], ast.AST]] = []
    with_items: list[tuple[str, ast.AST]] = []
    for node in ast.walk(func):
        if isinstance(node, ast.Assign):
            assigns.append((list(node.targets), node.value))
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            assigns.append(([node.target], node.value))
        elif isinstance(node, ast.AugAssign):
            assigns.append(([node.target], node.value))
        elif isinstance(node, ast.With):
            for item in node.items:
                key = _env_key(item.optional_vars) if item.optional_vars is not None else None
                if key:
                    with_items.append((key, item.context_expr))
    return assigns, with_items


def _function_assignments(func: ast.AST) -> list[tuple[list[ast.AST], ast.AST]]:
    return _scope_data(func)[0]


def _apply_with_bindings(with_items: list[tuple[str, ast.AST]], env: dict[str, str]) -> bool:
    """Add names bound by temporary-directory context managers / transactions."""
    changed = False
    for key, ctx in with_items:
        if _is_temp_call(ctx):
            kind = "temp"
        else:
            kind = _expr_kind(ctx, env)
        if kind in ("temp", "repo", "repo_rel", "winabs") and env.get(key) != kind:
            env[key] = kind
            changed = True
    return changed


def _compute_scope_env(
    func: ast.FunctionDef | ast.AsyncFunctionDef,
    base_env: dict[str, str],
    param_seed: dict[str, str] | None = None,
    scope_cache: dict[int, tuple[list[tuple[list[ast.AST], ast.AST]], list[tuple[str, ast.AST]]]] | None = None,
) -> dict[str, str]:
    cache = scope_cache if scope_cache is not None else {}
    data = cache.get(id(func))
    if data is None:
        data = _scope_data(func)
        cache[id(func)] = data
    assigns, with_items = data
    env = dict(base_env)
    seed = param_seed or {}
    for arg in list(func.args.posonlyargs) + list(func.args.args) + list(func.args.kwonlyargs):
        if arg.arg in ("self", "cls"):
            continue
        env[arg.arg] = seed.get(arg.arg, "unknown")
    if func.args.vararg:
        env[func.args.vararg.arg] = "unknown"
    if func.args.kwarg:
        env[func.args.kwarg.arg] = "unknown"
    changed = _apply_with_bindings(with_items, env)
    for _ in range(4):
        for targets, value in assigns:
            if isinstance(value, ast.Call) and _attr_or_name(value) == "TemporaryDirectory":
                kind = "temp"
            else:
                kind = _expr_kind(value, env)
            for t in targets:
                key = _env_key(t)
                if key and env.get(key) != kind:
                    if key in ("self", "cls"):
                        continue
                    env[key] = kind
                    changed = True
        if _apply_with_bindings(with_items, env):
            changed = True
        if not changed:
            break
        changed = False
    return env


def _collect_class_attrs(
    cls: ast.ClassDef,
    module_env: dict[str, str],
    param_seeds: dict[int, dict[str, str]] | None = None,
    scope_cache: dict[int, Any] | None = None,
) -> dict[str, str]:
    seeds = param_seeds or {}
    methods = [n for n in cls.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    attrs: dict[str, str] = {}
    for _ in range(2):
        for m in methods:
            env = dict(module_env)
            env.update(attrs)
            env = _compute_scope_env(m, env, seeds.get(id(m)), scope_cache)
            for key, kind in env.items():
                if key.startswith(("self.", "cls.")) and kind != "unknown":
                    attrs[key] = kind
    return attrs


def _build_module_env(tree: ast.Module) -> dict[str, str]:
    env: dict[str, str] = {}
    assigns: list[tuple[list[ast.AST], ast.AST]] = []
    for node in tree.body:
        if isinstance(node, ast.Assign):
            assigns.append((list(node.targets), node.value))
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            assigns.append(([node.target], node.value))
    for _ in range(4):
        changed = False
        for targets, value in assigns:
            kind = _expr_kind(value, env)
            for t in targets:
                if isinstance(t, ast.Name) and env.get(t.id) != kind:
                    env[t.id] = kind
                    changed = True
        if not changed:
            break
    return env


def _iter_calls_with_enclosing(tree: ast.AST):
    """Yield (call_node, enclosing_function, enclosing_class, ancestors)."""

    def walk(node: ast.AST, func: ast.AST | None, cls: ast.AST | None, ancestors: list[ast.AST]):
        if isinstance(node, ast.ClassDef):
            cls = node
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            func = node
        if isinstance(node, ast.Call):
            yield node, func, cls, ancestors
        for child in ast.iter_child_nodes(node):
            yield from walk(child, func, cls, ancestors + [node])

    yield from walk(tree, None, None, [])


def _enclosing_anchor(call: ast.Call) -> ast.AST | None:
    """Best-effort parent object for diagnostics."""
    return call


# ---------------------------------------------------------------------------
# Per-test-file analyzer
# ---------------------------------------------------------------------------
class TestFileAnalyzer:
    def __init__(self, path: Path, rel: str, root: Path, in_ci: bool, excluded_reason: str | None):
        self.path = path
        self.rel = rel
        self.root = root
        self.in_ci = in_ci
        self.excluded_reason = excluded_reason
        self.source = path.read_text(encoding="utf-8", errors="replace")
        self.lines = self.source.splitlines()
        try:
            self.tree = ast.parse(self.source)
        except SyntaxError as exc:
            self.tree = None
            self.syntax_error = f"{type(exc).__name__}: {exc}"
        else:
            self.syntax_error = None
        self.findings: list[dict[str, Any]] = []
        self.metrics: dict[str, int] = {}
        self.raw_hash_calls: list[dict[str, Any]] = []
        self.normalized_hashes: list[int] = []
        self.variant_hashes: list[int] = []
        self.optin_classes: list[str] = []
        self.availability_gated: list[str] = []
        self.eval_calls: list[dict[str, Any]] = []
        self.readonly_db_lines: list[int] = []
        self.module_env: dict[str, str] = {}
        self.func_envs: dict[int, dict[str, str]] = {}
        self.func_defs_by_name: dict[str, ast.FunctionDef] = {}
        self.method_defs_by_class: dict[str, dict[str, ast.FunctionDef]] = {}
        self.class_nodes: dict[str, ast.ClassDef] = {}
        self.param_kinds: dict[tuple[int, int], set[str]] = {}
        self.windows_abs_consts: dict[str, dict[str, Any]] = {}
        self._calls_cache: list[tuple[ast.Call, ast.AST | None, ast.AST | None, list[ast.AST]]] | None = None
        self._prepare()

    def _calls(self) -> list[tuple[ast.Call, ast.AST | None, ast.AST | None, list[ast.AST]]]:
        if self._calls_cache is None:
            self._calls_cache = list(_iter_calls_with_enclosing(self.tree)) if self.tree is not None else []
        return self._calls_cache

    # -- preparation --------------------------------------------------------
    def _line(self, lineno: int) -> str:
        if 1 <= lineno <= len(self.lines):
            return self.lines[lineno - 1].strip()
        return ""

    def _segment(self, node: ast.AST | None) -> str:
        if node is None:
            return ""
        start = getattr(node, "lineno", None)
        if not start:
            return ""
        end = getattr(node, "end_lineno", start) or start
        return "\n".join(self.lines[start - 1:end])

    def _prepare(self) -> None:
        if self.tree is None:
            return
        self.module_env = _build_module_env(self.tree)
        for node in ast.walk(self.tree):
            if isinstance(node, ast.ClassDef):
                self.class_nodes[node.name] = node
        module_funcs: list[ast.FunctionDef] = []
        class_methods: dict[str, dict[str, ast.FunctionDef]] = {}
        for node in self.tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self.func_defs_by_name[node.name] = node
                module_funcs.append(node)
            elif isinstance(node, ast.ClassDef):
                methods: dict[str, ast.FunctionDef] = {}
                for sub in node.body:
                    if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        methods[sub.name] = sub
                self.method_defs_by_class[node.name] = methods
                class_methods[node.name] = methods
        all_funcs: list[ast.FunctionDef] = list(module_funcs)
        for m in class_methods.values():
            all_funcs.extend(m.values())
        param_defs: dict[int, ast.FunctionDef] = {id(f): f for f in all_funcs}
        seeds: dict[int, dict[str, str]] = {id(f): {} for f in all_funcs}
        scope_cache: dict[int, Any] = {}
        self._calls_cache = list(_iter_calls_with_enclosing(self.tree))
        # iterative interprocedural propagation of temp/repo param kinds
        for _round in range(4):
            for f in module_funcs:
                self.func_envs[id(f)] = _compute_scope_env(f, self.module_env, seeds.get(id(f)), scope_cache)
            for cname, methods in class_methods.items():
                cls_node = self.class_nodes[cname]
                cattrs = _collect_class_attrs(cls_node, self.module_env, seeds, scope_cache)
                for m in methods.values():
                    base = dict(self.module_env)
                    base.update(cattrs)
                    self.func_envs[id(m)] = _compute_scope_env(m, base, seeds.get(id(m)), scope_cache)
            new_kinds: dict[tuple[int, int], set[str]] = {}
            for call, func, cls, _anc in self._calls():
                callee: ast.FunctionDef | None = None
                offset = 0
                if isinstance(call.func, ast.Name):
                    callee = self.func_defs_by_name.get(call.func.id)
                elif isinstance(call.func, ast.Attribute) and isinstance(call.func.value, ast.Name) and call.func.value.id in ("self", "cls") and cls is not None:
                    callee = self.method_defs_by_class.get(cls.name, {}).get(call.func.attr)
                    if callee is not None:
                        offset = 1
                if callee is None:
                    continue
                caller_env = self.func_envs.get(id(func), self.module_env) if func is not None else self.module_env
                params = [a.arg for a in list(callee.args.posonlyargs) + list(callee.args.args)]
                for idx, arg in enumerate(call.args):
                    pidx = idx + offset
                    if pidx < len(params):
                        new_kinds.setdefault((id(callee), pidx), set()).add(_expr_kind(arg, caller_env))
                for kw in call.keywords:
                    if kw.arg and kw.arg in params and kw.arg not in ("self", "cls"):
                        idx = params.index(kw.arg)
                        new_kinds.setdefault((id(callee), idx), set()).add(_expr_kind(kw.value, caller_env))
            new_seeds: dict[int, dict[str, str]] = {}
            for fid, f in param_defs.items():
                params = [a.arg for a in list(f.args.posonlyargs) + list(f.args.args)]
                seed: dict[str, str] = {}
                for idx, pname in enumerate(params):
                    if pname in ("self", "cls"):
                        continue
                    kinds = new_kinds.get((fid, idx), set())
                    if kinds == {"temp"}:
                        seed[pname] = "temp"
                    elif "repo" in kinds:
                        seed[pname] = "repo"
                    elif kinds == {"repo_rel"}:
                        seed[pname] = "repo_rel"
                    elif "winabs" in kinds:
                        seed[pname] = "winabs"
                    elif "temp" in kinds:
                        seed[pname] = "temp"
                    elif "repo_rel" in kinds:
                        seed[pname] = "repo_rel"
                    else:
                        seed[pname] = "unknown"
                new_seeds[fid] = seed
            if new_kinds == self.param_kinds and new_seeds == seeds:
                break
            self.param_kinds = new_kinds
            seeds = new_seeds

    def _env_for(self, func: ast.AST | None) -> dict[str, str]:
        if func is None:
            return self.module_env
        return self.func_envs.get(id(func), self.module_env)

    def _rhs_contains(self, name: str, func: ast.AST | None, needle: str) -> bool:
        scopes: list[ast.AST] = []
        if isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
            scopes.append(func)
        scopes.append(self.tree)
        for scope in scopes:
            for node in ast.walk(scope):
                if isinstance(node, ast.Assign):
                    targets, value = list(node.targets), node.value
                elif isinstance(node, ast.AnnAssign) and node.value is not None:
                    targets, value = [node.target], node.value
                else:
                    continue
                if any(isinstance(t, ast.Name) and t.id == name for t in targets):
                    if needle in ast.unparse(value):
                        return True
        return False

    def _resolve_target_kind(self, expr: ast.AST, func: ast.AST | None) -> str:
        env = self._env_for(func)
        kind = _expr_kind(expr, env)
        if kind != "unknown":
            return kind
        if isinstance(expr, ast.Name) and isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
            params = [a.arg for a in list(func.args.posonlyargs) + list(func.args.args)]
            if expr.id in params:
                kinds = self.param_kinds.get((id(func), params.index(expr.id)), set())
                if kinds:
                    if kinds & {"repo", "repo_rel"}:
                        return "repo"
                    if "winabs" in kinds:
                        return "winabs"
                    if kinds == {"temp"} or kinds <= {"temp"}:
                        return "temp"
        return "unknown"

    # -- finding helpers ----------------------------------------------------
    def add(self, severity: str, category: str, rule: str, lineno: int, evidence: str, recommendation: str, **extra: Any) -> None:
        item = {
            "severity": severity,
            "category": category,
            "rule": rule,
            "file": self.rel,
            "line": int(lineno or 0),
            "in_ci": bool(self.in_ci),
            "evidence": _clip(evidence, MAX_EVIDENCE_CHARS),
            "recommendation": _clip(recommendation, MAX_RECOMMENDATION_CHARS),
        }
        item.update(extra)
        self.findings.append(item)

    # -- main scan ----------------------------------------------------------
    def run(self) -> list[dict[str, Any]]:
        if self.tree is None:
            self.add(
                "medium", "repo_write", "test_file_syntax_error", 1,
                f"cannot parse {self.rel}: {self.syntax_error}",
                "Fix syntax error; unparsable tests cannot be audited statically.",
            )
            return self.findings
        self._scan_imports()
        self._scan_calls()
        self._scan_line_ending_hashes()
        self._scan_floats()
        self._scan_windows_paths()
        self._scan_optin_and_deliverables()
        return self.findings

    # -- imports ------------------------------------------------------------
    def _scan_imports(self) -> None:
        for node in ast.walk(self.tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root_mod = alias.name.split(".", 1)[0]
                    if root_mod in SOLVER_SDK_ROOTS:
                        self.add(
                            "high" if self.in_ci else "medium", "solver_network", "direct_solver_sdk_import",
                            node.lineno, f"import {alias.name}",
                            "Import solver SDK lazily behind an explicit opt-in gate; tests must not import pyfemm/win32com/ansys/plecs/pcbnew at module import time.",
                        )
            elif isinstance(node, ast.ImportFrom):
                root_mod = (node.module or "").split(".", 1)[0]
                if root_mod in SOLVER_SDK_ROOTS:
                    self.add(
                        "high" if self.in_ci else "medium", "solver_network", "direct_solver_sdk_import",
                        node.lineno, f"from {node.module} import ...",
                        "Import solver SDK lazily behind an explicit opt-in gate.",
                    )
        for idx, line in enumerate(self.lines, 1):
            if "PMDOS_RUN_" in line or "PMDOS_FEMM" in line:
                pass

    # -- calls / writes / solvers / cleanup ----------------------------------
    def _with_has_mock_patch(self, ancestors: list[ast.AST]) -> bool:
        for anc in ancestors:
            if isinstance(anc, ast.With):
                text = ast.unparse(anc)
                if "mock.patch" in text or "patch.object" in text:
                    return True
        return False

    def _scope_text(self, func: ast.AST | None, cls: ast.AST | None) -> str:
        parts = []
        if cls is not None:
            for dec in cls.decorator_list:
                parts.append(ast.unparse(dec))
            parts.append(getattr(cls, "name", ""))
        if func is not None:
            for dec in getattr(func, "decorator_list", []):
                parts.append(ast.unparse(dec))
            parts.append(getattr(func, "name", ""))
        return "\n".join(parts)

    def _is_optin_scope(self, func: ast.AST | None, cls: ast.AST | None) -> bool:
        text = self._scope_text(func, cls)
        if "PMDOS_" not in text:
            # body-level env gate: check function source for os.environ.get("PMDOS_...") == "1"
            if func is not None:
                src = self._segment(func)
                if "PMDOS_" in src and ("environ.get" in src or "getenv" in src) and ('== "1"' in src or "== '1'" in src):
                    return True
            return False
        return True

    def _availability_gate_in(self, func: ast.AST | None, cls: ast.AST | None) -> bool:
        src = ""
        if cls is not None:
            src += self._segment(cls)
        if func is not None:
            src = self._segment(func) or src
        if not src:
            return False
        gates = ("femm_environment(", "find_kicad_tools(", "skipTest", "importorskip", "pyaedt_module_importable")
        return any(g in src for g in gates) and "skipTest" in src

    def _scan_calls(self) -> None:
        enclosers: dict[int, tuple[ast.AST | None, ast.AST | None, list[ast.AST]]] = {}
        for call, func, cls, ancestors in self._calls():
            enclosers[id(call)] = (func, cls, ancestors)

        live_candidates: dict[tuple[str, str, int], dict[str, Any]] = {}

        for call in [n for n in ast.walk(self.tree) if isinstance(n, ast.Call)]:
            func, cls, ancestors = enclosers.get(id(call), (None, None, []))
            env = self._env_for(func)
            name = _attr_or_name(call)
            dotted = _dotted(call.func)
            lineno = getattr(call, "lineno", 0)
            line_txt = self._line(lineno)

            # --- path writes -------------------------------------------------
            if isinstance(call.func, ast.Attribute) and call.func.attr in WRITE_METHODS:
                target = call.func.value
                kind = self._resolve_target_kind(target, func)
                is_delete = call.func.attr in ("unlink", "rmdir")
                self._record_mutation(call, target, kind, func, cls, "delete" if is_delete else "write", lineno, line_txt)
                continue
            if name == "open" and isinstance(call.func, ast.Name):
                mode = "r"
                if len(call.args) >= 2 and isinstance(call.args[1], ast.Constant) and isinstance(call.args[1].value, str):
                    mode = call.args[1].value
                else:
                    for kw in call.keywords:
                        if kw.arg == "mode" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                            mode = kw.value.value
                if any(ch in mode for ch in "wax+"):
                    target = call.args[0] if call.args else call
                    kind = self._resolve_target_kind(target, func)
                    self._record_mutation(call, target, kind, func, cls, "write", lineno, line_txt)
                continue
            if isinstance(call.func, ast.Attribute) and dotted in ("shutil.copy", "shutil.copy2", "shutil.copyfile", "shutil.copytree", "shutil.move", "os.replace", "os.rename"):
                if len(call.args) >= 2:
                    src_arg, dst_arg = call.args[0], call.args[1]
                    for tag, arg in (("dest", dst_arg),):
                        kind = self._resolve_target_kind(arg, func)
                        self._record_mutation(call, arg, kind, func, cls, "write", lineno, f"{dotted}({ast.unparse(src_arg)[:40]}, {ast.unparse(arg)[:60]})", src_kind=self._resolve_target_kind(src_arg, func))
                    continue
            if isinstance(call.func, ast.Attribute) and dotted == "shutil.rmtree":
                if call.args:
                    target = call.args[0]
                    kind = self._resolve_target_kind(target, func)
                    self._record_mutation(call, target, kind, func, cls, "delete", lineno, line_txt, require_repo_only=False)
                continue
            if isinstance(call.func, ast.Attribute) and dotted in ("os.remove", "os.unlink", "os.rmdir", "os.removedirs"):
                if call.args:
                    target = call.args[0]
                    kind = self._resolve_target_kind(target, func)
                    self._record_mutation(call, target, kind, func, cls, "delete", lineno, line_txt)
                continue
            if isinstance(call.func, ast.Attribute) and call.func.attr == "mkdir":
                target = call.func.value
                kind = self._resolve_target_kind(target, func)
                if kind in ("repo", "repo_rel"):
                    self._record_mutation(call, target, kind, func, cls, "mkdir", lineno, line_txt)
                continue

            # --- database / store writes ------------------------------------
            if dotted in ("sqlite3.connect",) or name == "connect" and dotted.endswith("sqlite3.connect"):
                target = call.args[0] if call.args else None
                expr_text = ast.unparse(call)
                ro_uri = "mode=ro" in expr_text or (target is not None and "mode=ro" in ast.unparse(target))
                if not ro_uri and isinstance(target, ast.Name):
                    ro_uri = self._rhs_contains(target.id, func, "mode=ro")
                if ro_uri:
                    self.readonly_db_lines.append(lineno)
                    continue
                kind = self._resolve_target_kind(target, func) if target is not None else "unknown"
                if kind in ("repo", "repo_rel"):
                    self.add(
                        "high", "repo_write", "repo_sqlite_or_store_write", lineno,
                        f"sqlite3.connect on repo path (no mode=ro URI): {line_txt}",
                        "Open the delivered SQLite DB only via 'file:...?mode=ro&immutable=1' or copy it into a TemporaryDirectory before any writable connect.",
                    )
                elif kind == "temp":
                    self.metrics["sqlite_temp_connects"] = self.metrics.get("sqlite_temp_connects", 0) + 1
                elif kind == "unknown":
                    self.add(
                        "low", "repo_write", "sqlite_connect_unclassified", lineno,
                        f"sqlite3.connect target not statically classified: {line_txt}",
                        "Ensure this connection targets a TemporaryDirectory copy or a mode=ro&immutable=1 URI.",
                    )
                continue
            if name == "SimulationStore":
                target = call.args[0] if call.args else None
                kind = self._resolve_target_kind(target, func) if target is not None else "unknown"
                if kind in ("repo", "repo_rel"):
                    self.add(
                        "high", "repo_write", "repo_sqlite_or_store_write", lineno,
                        f"SimulationStore opened on repo path: {line_txt}",
                        "Copy the SQLite file into a TemporaryDirectory and open SimulationStore on the copy only.",
                    )
                elif kind == "temp":
                    self.metrics["store_temp_opens"] = self.metrics.get("store_temp_opens", 0) + 1
                else:
                    self.add(
                        "low", "repo_write", "store_open_unclassified", lineno,
                        f"SimulationStore target not statically classified: {line_txt}",
                        "Verify the store path is under a TemporaryDirectory before mutating it.",
                    )
                continue
            if name in ("transaction", "upsert_run", "upsert_sample", "upsert_model", "register_model", "set_model_status") or (
                name in ("execute", "executemany", "executescript") and isinstance(call.func, ast.Attribute)
            ):
                if name in ("execute", "executemany", "executescript"):
                    sql = _const_str(call.args[0]) if call.args else None
                    if sql is not None and not SQL_WRITE_RE.search(sql):
                        continue
                if name == "set_model_status":
                    receiver = None
                else:
                    receiver = call.func.value if isinstance(call.func, ast.Attribute) else None
                kind = self._resolve_target_kind(receiver, func) if receiver is not None else "unknown"
                if kind in ("repo", "repo_rel"):
                    self.add(
                        "high", "repo_write", "repo_model_api_write_risk", lineno,
                        f"{name} on repo-backed store: {line_txt}",
                        "Mutate only a temporary copy of the SQLite database/model directory.",
                    )
                elif kind == "temp":
                    self.metrics["store_mutations_temp"] = self.metrics.get("store_mutations_temp", 0) + 1
                elif kind == "unknown" and name not in ("execute", "executemany", "executescript"):
                    # `con.execute` inside tests often refers to a cursor from a temp store
                    self.add(
                        "low", "repo_write", "store_mutation_unclassified", lineno,
                        f"{name} receiver not statically classified: {line_txt}",
                        "Confirm the store is a TemporaryDirectory copy; avoid writable access to the delivered DB.",
                    )
                continue

            # --- model evaluation / training APIs ----------------------------
            if name in MODEL_API_FUNCS:
                self._check_model_api(call, name, func, cls, lineno, line_txt)
                continue

            # --- live solver / network calls ---------------------------------
            if physical_live := self._live_solver_reason(call, name, dotted):
                in_assert_raises = any(
                    isinstance(anc, ast.With) and any(
                        isinstance(it.context_expr, ast.Call) and _attr_or_name(it.context_expr) in ("assertRaises", "assertRaisesRegex")
                        for it in anc.items
                    )
                    for anc in ancestors
                )
                if not in_assert_raises and not self._with_has_mock_patch(ancestors) and not self._is_fake_scope(func, cls):
                    key = (cls.name if cls else "", func.name if func else "")
                    entry = live_candidates.setdefault(key, {
                        "lineno": lineno, "names": set(), "func": func, "cls": cls, "line": line_txt,
                    })
                    entry["lineno"] = min(entry["lineno"], lineno)
                    entry["names"].add(physical_live)
                    entry["lines"] = entry.get("lines", []) + [lineno]
            if self._network_call_reason(call, name, dotted):
                if not self._with_has_mock_patch(ancestors) and not self._mock_scope(func, cls):
                    self.add(
                        "high" if self.in_ci else "medium", "solver_network", "unmocked_network_call", lineno,
                        f"direct network call without mock/injection: {line_txt}",
                        "Inject a fake transport or wrap with mock.patch so the test never opens a socket / HTTP connection.",
                    )

        # report live solver candidates per function/class
        for key, entry in live_candidates.items():
            cls = entry["cls"]
            func = entry["func"]
            cls_name = cls.name if cls else ""
            func_name = func.name if func else "<module>"
            names = ", ".join(sorted(entry["names"]))
            optin = self._is_optin_scope(func, cls)
            avail = self._availability_gate_in(func, cls)
            ev = f"{func_name}: {names} ({entry['line'][:80]})"
            if optin:
                self.metrics["optin_live_solver_scopes"] = self.metrics.get("optin_live_solver_scopes", 0) + 1
                if cls_name:
                    self.optin_classes.append(f"{cls_name}.{func_name}@{entry['lineno']}")
                continue
            if avail:
                sev = "high" if self.in_ci else "medium"
                self.availability_gated.append(f"{cls_name + '.' if cls_name else ''}{func_name}@{entry['lineno']}")
                self.add(
                    sev, "solver_network", "live_solver_availability_gated", entry["lineno"], ev,
                    "Gate live solver integration tests behind an explicit env flag (e.g. @unittest.skipUnless(os.environ.get('PMDOS_RUN_...') == '1')) and keep them out of CI.",
                )
            else:
                sev = "high" if self.in_ci else "medium"
                self.add(
                    sev, "solver_network", "live_solver_call_unoptin", entry["lineno"], ev,
                    "Require explicit opt-in (env var == '1') before invoking a real solver/CLI; skip by default.",
                )

    def _is_fake_scope(self, func: ast.AST | None, cls: ast.AST | None) -> bool:
        text = self._scope_text(func, cls).lower()
        if any(tok in text for tok in ("fake", "mock", "dry", "plan", "offline")):
            return True
        src = self._segment(func)
        src_l = (src or "").lower()
        return any(tok in src_l for tok in ("fake_module", "failingmaxwell", "aedt_module=", "simplenamespace(maxwell", "fake_femm", "fake_rpc"))

    def _mock_scope(self, func: ast.AST | None, cls: ast.AST | None) -> bool:
        src = ""
        if func is not None:
            src = self._segment(func)
        if not src:
            return False
        return "mock.patch" in src or "monkeypatch" in src or "connection_factory" in src or "get_fn" in src

    def _live_solver_reason(self, call: ast.Call, name: str, dotted: str) -> str | None:
        if name in LIVE_SOLVER_CALLS:
            # run_drc/export_via_array_board/extract_plecs_structure are read-only helpers; only
            # flag run_drc when not targeted at a temp copy (real KiCad CLI invocation)
            if name == "extract_plecs_structure":
                return "read-only PLECS structure parse" if False else None
            if name in ("export_via_array_board",):
                return None
            return name
        if dotted.endswith(".solve_via_coupon") or dotted.endswith(".simulate_multilayer_case"):
            return name
        if isinstance(call.func, ast.Attribute):
            attr = call.func.attr
            receiver = _dotted(call.func.value).lower()
            if attr in ("simulate", "execute", "analyze") and any(tok in receiver for tok in ("plecs", "aedt", "maxwell", "femm", "kicad", "pcbnew")):
                return f"{receiver}.{attr}"
            if attr == "run" and any(tok in receiver for tok in ("femm", "maxwell", "plecs", "aedt", "kicad")):
                return f"{receiver}.run"
        if name == "run_drc":
            return "run_drc"
        return None

    def _network_call_reason(self, call: ast.Call, name: str, dotted: str) -> str | None:
        if dotted in ("requests.get", "requests.post", "requests.head", "requests.request") or dotted.endswith(".requests.get"):
            return "requests"
        if dotted in ("urllib.request.urlopen", "socket.create_connection", "socket.socket", "http.client.HTTPConnection", "xmlrpc.client.ServerProxy"):
            return dotted
        if dotted.endswith(".urlopen") or dotted.endswith(".create_connection"):
            return dotted
        return None

    def _record_mutation(self, call: ast.Call, target: ast.AST, kind: str, func: ast.AST | None, cls: ast.AST | None,
                         op: str, lineno: int, line_txt: str, require_repo_only: bool = False, **extra: Any) -> None:
        target_txt = _clip(ast.unparse(target), 80)
        if kind in ("repo", "repo_rel"):
            sev = "high"
            rule = "repo_write_direct" if op in ("write", "mkdir") else "repo_file_delete"
            self.add(
                sev, "repo_write", rule, lineno,
                f"{op} on repo path target={target_txt} ({line_txt[:110]})",
                "Redirect writes/deletes to a tempfile.TemporaryDirectory (or a temp fixture root); never mutate real artifacts/datasets/databases/models/docs.",
            )
            return
        if kind == "winabs":
            sev = "high" if op in ("write", "mkdir") else "low"
            if self._is_optin_scope(func, cls):
                sev = "low"
            self.add(
                sev, "hardcoded_paths", "windows_abs_path_in_fs", lineno,
                f"{op} on Windows absolute path literal target={target_txt}",
                "Use tempfile.TemporaryDirectory() instead of hard-coded Windows paths; on POSIX such paths become relative names inside the repo/CWD.",
            )
            return
        if kind == "temp":
            self.metrics[f"{op}_temp"] = self.metrics.get(f"{op}_temp", 0) + 1
            # shared temp root direct rmtree risk
            if op == "delete":
                t = ast.unparse(target)
                if re.search(r"TEMP_ROOT|TEMP_BASE|RAW_TEMP_DIR", t) and "mkdtemp" not in t and "tmp" not in t.lower().replace("temp_root", ""):
                    self.add(
                        "medium", "temp_cleanup", "shared_temp_root_delete_risk", lineno,
                        f"delete target is a shared/global temp root variable: {t}",
                        "Delete only child directories created by this test (tempfile.mkdtemp/TemporaryDirectory); never rmtree a shared root.",
                    )
            return
        if require_repo_only:
            return
        # unclassified target
        if op == "delete" and isinstance(target, ast.Name) and target.id in ("base",):
            # base.rmdir() only removes empty script temp root; low risk by itself
            self.add(
                "low", "temp_cleanup", "cleanup_target_unclassified", lineno,
                f"{op} target not statically classified: {target_txt}",
                "Verify the deleted path is a dedicated temp directory created by this test; prefer TemporaryDirectory.",
            )
        elif op in ("write", "delete"):
            self.add(
                "low", "repo_write", "write_target_unclassified", lineno,
                f"{op} target could not be classified as temp/repo: {target_txt}",
                "Make the temp/real distinction explicit (e.g. write only under TemporaryDirectory) so the audit can prove isolation.",
            )

    def _check_model_api(self, call: ast.Call, name: str, func: ast.AST | None, cls: ast.AST | None, lineno: int, line_txt: str) -> None:
        env = self._env_for(func)
        store_arg = call.args[0] if call.args else None
        store_kind = self._resolve_target_kind(store_arg, func) if store_arg is not None else "unknown"
        scope_node: ast.AST | None = func if func is not None else cls
        scope_src = self._segment(scope_node)
        class_src = self._segment(cls)
        combined_src = (scope_src or "") + "\n" + (class_src or "")
        has_copytree = "copytree" in combined_src
        has_artifact_dir_update = (
            "artifact_dir" in combined_src
            and ("UPDATE" in combined_src.upper() or "artifact_dir=" in combined_src or "artifact_dir" in combined_src and "SET" in combined_src.upper())
        )
        evidence_extra = {"has_copytree": has_copytree, "has_artifact_dir_update": has_artifact_dir_update}
        if name == "train_model_version":
            art_root = None
            for kw in call.keywords:
                if kw.arg == "artifact_root":
                    art_root = kw.value
            if art_root is None:
                kind = "repo_rel"
                detail = "artifact_root omitted (defaults to relative 'artifacts/models')"
            else:
                kind = self._resolve_target_kind(art_root, func)
                detail = f"artifact_root={ast.unparse(art_root)[:70]}"
            if kind == "temp":
                self.metrics["train_model_temp_calls"] = self.metrics.get("train_model_temp_calls", 0) + 1
                self.eval_calls.append({"api": name, "line": lineno, "mode": "temp", "evidence": detail})
            elif kind in ("repo", "repo_rel", "winabs") or art_root is None:
                self.add(
                    "high", "repo_write", "repo_model_api_write_risk", lineno,
                    f"{name} with non-temp artifact root ({detail})",
                    "Always pass artifact_root=<TemporaryDirectory path> and use a temp DB copy; never train into artifacts/models.",
                )
            else:
                self.add(
                    "medium", "repo_write", "repo_model_api_write_risk", lineno,
                    f"{name} artifact_root not statically proven temp ({detail})",
                    "Pass an explicit TemporaryDirectory artifact_root.",
                )
            return

        if name == "evaluate_frozen_model":
            if store_kind in ("repo", "repo_rel", "winabs"):
                self.add(
                    "high", "repo_write", "repo_model_api_write_risk", lineno,
                    f"{name} evaluated against repo/model store: {line_txt}",
                    "Copy the DB and model directory into a TemporaryDirectory, update models.artifact_dir to the temp copy, then evaluate.",
                )
                return
            if store_kind != "temp":
                self.add(
                    "high", "repo_write", "repo_model_api_write_risk", lineno,
                    f"{name} store not statically proven temp: {line_txt}",
                    "Use a temp DB copy (and temp model copy) before calling evaluate_frozen_model.",
                )
                return
            if not (has_copytree and has_artifact_dir_update):
                self.add(
                    "high", "repo_write", "repo_model_api_write_risk", lineno,
                    f"{name} on temp store but model artifact_dir is not proven redirected to a temp copy (copytree={has_copytree}, artifact_dir_update={has_artifact_dir_update})",
                    "Copy MODEL_DIR with shutil.copytree to temp and UPDATE models SET artifact_dir=<temp copy> so evaluation_verify2.json is never rewritten in the delivered model dir.",
                )
            else:
                self.metrics["frozen_eval_temp_calls"] = self.metrics.get("frozen_eval_temp_calls", 0) + 1
                self.eval_calls.append({"api": name, "line": lineno, "mode": "temp_copy", "evidence": f"shutil.copytree + artifact_dir redirect in {cls.name if cls else 'module'}"})
            return

        # rollback_model / set_model_status
        if store_kind == "temp":
            self.metrics["model_status_temp_calls"] = self.metrics.get("model_status_temp_calls", 0) + 1
            self.eval_calls.append({"api": name, "line": lineno, "mode": "temp", "evidence": line_txt[:80]})
        elif store_kind in ("repo", "repo_rel", "winabs"):
            self.add(
                "high", "repo_write", "repo_model_api_write_risk", lineno,
                f"{name} mutates repo store/model status: {line_txt}",
                "Run rollback/status changes only on a temp DB + temp model copy.",
            )
        else:
            self.add(
                "low", "repo_write", "store_mutation_unclassified", lineno,
                f"{name} receiver not statically classified: {line_txt}",
                "Confirm the store is a TemporaryDirectory copy.",
            )

    # -- line-ending raw hash detection --------------------------------------
    def _scan_line_ending_hashes(self) -> None:
        norm_lines: list[int] = []
        for idx, line in enumerate(self.lines, 1):
            if "replace(b\"\\r\\n\"" in line or "replace(b'\\r\\n'" in line or 'replace(b"\\r\\n"' in line or "replace(b'\\r\\n'" in line:
                if "b\"\\n\"" in line or "b'\\n'" in line:
                    norm_lines.append(idx)
            if "hash_candidates" in line or "variants" in line and "sha256" in line:
                self.variant_hashes.append(idx)
        self.normalized_hashes = norm_lines

        # raw hash helpers defined in this file
        raw_helper_names: set[str] = set()
        for node in ast.walk(self.tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                seg = self._segment(node)
                if "sha256" in seg and ("read_bytes" in seg or '"rb"' in seg or "'rb'" in seg):
                    if "replace(b\"\\r\\n\"" in seg or "replace(b'\\r\\n'" in seg or "hash_candidates" in seg or "variants" in seg:
                        continue
                    if "open(" in seg and "for chunk" in seg and node.name:
                        raw_helper_names.add(node.name)
                    elif node.name:
                        raw_helper_names.add(node.name)
        # direct calls to hashlib.sha256(...read_bytes()) not normalized
        raw_calls: list[tuple[int, str, ast.AST]] = []

        def is_raw_digest(node: ast.AST) -> bool:
            if isinstance(node, ast.Call):
                dotted = _dotted(node.func)
                if dotted.endswith("read_bytes().hexdigest") or dotted.endswith("read_bytes()"):
                    return True
                if dotted.endswith("hexdigest"):
                    inner = ast.unparse(node)
                    if "read_bytes" in inner and "replace(" not in inner:
                        return True
                nm = _attr_or_name(node)
                if nm in raw_helper_names or dotted in ("sha256_file",) or dotted.endswith(".sha256_file"):
                    return True
            return False

        for call in [n for n in ast.walk(self.tree) if isinstance(n, ast.Call)]:
            if not is_raw_digest(call):
                continue
            # determine hashed expression
            inner_expr: ast.AST | None = None
            nm = _attr_or_name(call)
            if nm in raw_helper_names or nm == "sha256_file" or _dotted(call.func).endswith(".sha256_file"):
                if call.args:
                    inner_expr = call.args[0]
            else:
                # extract <expr>.read_bytes()
                for sub in ast.walk(call):
                    if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute) and sub.func.attr == "read_bytes":
                        inner_expr = sub.func.value
                        break
            inner_txt = ast.unparse(inner_expr)[:100] if inner_expr is not None else ast.unparse(call)[:100]
            target_txt = self._resolve_expr_text(inner_expr) if inner_expr is not None else inner_txt
            is_text = any(tok in target_txt for tok in TEXTUAL_PATH_TOKENS)
            is_binary = any(tok in target_txt for tok in BINARY_PATH_TOKENS) and not any(tok in target_txt for tok in (".json", ".md", ".py", "metadata"))
            lineno = call.lineno
            self.raw_hash_calls.append({"line": lineno, "expr": inner_txt, "text": is_text, "binary": is_binary})
            if is_binary or not is_text:
                continue
            # is it compared against a stored/literal digest?
            compared, cmp_ev = self._compared_to_stored_hash(call, lineno)
            sev = "high" if compared else "medium"
            rule = "raw_byte_hash_line_ending_sensitive" if compared else "raw_byte_hash_on_repo_text"
            self.add(
                sev, "line_endings_hash", rule, lineno,
                f"raw-byte sha256 on text path ({target_txt[:70]}) compared={compared}; {self._line(lineno)[:70]}",
                "Normalize line endings before hashing (raw.replace(b'\\r\\n', b'\\n').replace(b'\\r', b'\\n')) or accept LF/CRLF variants; pin LF via .gitattributes and regenerate stored hashes from LF bytes.",
            )
        # module-level raw hash helper definitions are worth reporting if used on repo text
        used_raw = {c["line"] for c in self.raw_hash_calls if c["text"] and not c["binary"]}
        if raw_helper_names and not used_raw:
            # helper defined but no obvious repo-text call; only report if used in an assert with repo path
            pass

    def _resolve_expr_text(self, expr: ast.AST | None, depth: int = 0) -> str:
        if expr is None or depth > 2:
            return ""
        text = ast.unparse(expr)
        if isinstance(expr, ast.Name) and depth < 2:
            env = self.module_env
            # find module-level assignment for this name
            for node in self.tree.body:
                if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == expr.id for t in node.targets):
                    return text + " = " + self._resolve_expr_text(node.value, depth + 1)
                if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == expr.id and node.value is not None:
                    return text + " = " + self._resolve_expr_text(node.value, depth + 1)
        return text

    def _stored_hash_line(self, text: str) -> bool:
        if HEX64_RE.search(text):
            return True
        if re.search(r"EXPECTED|PINNED|OFFICIAL|DATASET_SHA|source_sha256|sha256_after|sha256_before", text):
            return True
        # subscript hash field on a pre-recorded artifact/report (not a dict produced in-run via json.loads)
        if "json.loads" not in text and re.search(r"\[\s*[\"'][^\"']*(?:sha256|sha|hash)", text, re.IGNORECASE):
            return True
        return False

    def _compared_to_stored_hash(self, call: ast.Call, lineno: int) -> tuple[bool, str]:
        """True if raw digest is compared with a stored/literal hash (incl. via local var).

        In-run before/after checks against a digest computed earlier in the same test
        return False (still reported as raw_byte_hash_on_repo_text, medium severity).
        """
        # inline assert on the same line or within the next 2 lines (multiline assert)
        for j in range(max(0, lineno - 2), min(len(self.lines), lineno + 2)):
            txt = self.lines[j]
            if re.search(r"assert(?:Equal|In|NotEqual|True)", txt) and self._stored_hash_line(txt):
                return True, "inline_assert"
        line = self.lines[lineno - 1] if lineno - 1 < len(self.lines) else ""
        # variable assigned from raw digest then asserted later
        m = re.search(r"([A-Za-z_][A-Za-z0-9_]*)\s*=\s*.*(?:sha256|sha256_file)", line)
        if m:
            var = m.group(1)
            if re.search(r"EXPECTED|PINNED", var.upper()):
                return True, f"var_{var}_expected"
            for j in range(lineno, min(len(self.lines), lineno + 140)):
                txt = self.lines[j]
                if re.search(r"assert", txt) and re.search(r"\b" + re.escape(var) + r"\b", txt):
                    if self._stored_hash_line(txt):
                        return True, f"var_{var}_line_{j + 1}"
                    # first later assertion on an in-run variable -> not a stored comparison
                    return False, ""
        return False, ""

    # -- float strictness ----------------------------------------------------
    def _scan_floats(self) -> None:
        def has_float_math(e: ast.AST) -> bool:
            for n in ast.walk(e):
                if isinstance(n, ast.BinOp) and isinstance(n.op, (ast.Div, ast.Pow)):
                    return True
                if isinstance(n, ast.Call):
                    f = n.func
                    if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.value.id in ("math", "np", "numpy"):
                        return True
                    if isinstance(f, ast.Name) and f.id in ("float", "abs", "round", "sqrt"):
                        return True
            return False

        strict_hits: list[int] = []
        high_precision: list[tuple[int, int, str]] = []
        for call in [n for n in ast.walk(self.tree) if isinstance(n, ast.Call)]:
            name = _attr_or_name(call)
            if name in ("assertEqual", "assertNotEqual") and len(call.args) >= 2:
                a, b = call.args[0], call.args[1]
                if has_float_math(a) or has_float_math(b):
                    # ignore pure integer sum/len style comparisons
                    if isinstance(a, ast.Call) and _attr_or_name(a) in ("sum", "len") and isinstance(b, ast.Constant) and isinstance(b.value, int):
                        continue
                    if isinstance(b, ast.Call) and _attr_or_name(b) in ("sum", "len") and isinstance(a, ast.Constant) and isinstance(a.value, int):
                        continue
                    strict_hits.append(call.lineno)
                    if len(strict_hits) <= 18:
                        self.add(
                            "low", "float_equality", "strict_float_equality", call.lineno,
                            ast.unparse(call)[:150],
                            "Prefer assertAlmostEqual (or exact rational/decimal checks) for computed floats; strict equality can differ across Python/libm/NumPy versions.",
                        )
            if name == "assertAlmostEqual":
                places = None
                for kw in call.keywords:
                    if kw.arg == "places" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, int):
                        places = kw.value.value
                if places is not None and places >= 14:
                    involved_math = any(has_float_math(a) for a in call.args[:2])
                    high_precision.append((call.lineno, places, ast.unparse(call)[:120]))
                    if involved_math or places >= 15:
                        self.add(
                            "low",
                            "float_equality", "float_high_precision_assert", call.lineno,
                            f"places={places}: {ast.unparse(call)[:130]}",
                            "Reduce precision to places<=12 or compare tolerance explicitly; avoid 14-20 decimal absolute assertions on math/NumPy results across Python versions.",
                        )
        self.metrics["strict_float_assert_sites"] = len(strict_hits)
        self.metrics["high_precision_assert_sites"] = len(high_precision)

    # -- Windows paths -------------------------------------------------------
    def _scan_windows_paths(self) -> None:
        enc_map = {id(c): (fn, cl) for c, fn, cl, _a in self._calls()}

        def is_optin_call(call: ast.Call) -> bool:
            fn, cl = enc_map.get(id(call), (None, None))
            return self._is_optin_scope(fn, cl)

        # Track module-level names bound to Windows absolute path literals.
        win_consts: dict[str, dict[str, Any]] = {}
        for node in self.tree.body:
            targets: list[ast.AST] = []
            value: ast.AST | None = None
            if isinstance(node, ast.Assign):
                targets, value = list(node.targets), node.value
            elif isinstance(node, ast.AnnAssign) and node.value is not None:
                targets, value = [node.target], node.value
            if value is None:
                continue
            s = self._find_win_abs_literal(value)
            if s is not None:
                for t in targets:
                    key = _env_key(t)
                    if key:
                        win_consts[key] = {"line": node.lineno, "value": s}
        # local variables too (e.g. temp_root = Path(r"D:\..."))
        for func in [n for n in ast.walk(self.tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]:
            for targets, value in _function_assignments(func):
                s = self._find_win_abs_literal(value)
                if s is not None:
                    for t in targets:
                        key = _env_key(t)
                        if key and not key.startswith(("self.", "cls.")):
                            win_consts[f"{func.name}::{key}"] = {"line": func.lineno, "value": s, "func": func, "name": key}
        self.windows_abs_consts = win_consts

        guarded_names: set[str] = set()
        # identify guarded accesses: `if NAME.drive and ...:` / os.name == "nt"
        for node in ast.walk(self.tree):
            if isinstance(node, ast.If):
                test_txt = ast.unparse(node.test)
                if ".drive" in test_txt or "os.name" in test_txt or "sys.platform" in test_txt:
                    for sub in ast.walk(node):
                        if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute) and sub.func.attr == "mkdir":
                            guarded_names.add(ast.unparse(sub.func.value))
                        if isinstance(sub, ast.Call) and _attr_or_name(sub) in ("TemporaryDirectory",):
                            for kw in sub.keywords:
                                if kw.arg == "dir":
                                    guarded_names.add(ast.unparse(kw.value))

        for key, meta in win_consts.items():
            name = meta.get("name") or key.split(".")[-1]
            # find mkdir calls on this constant
            for call in [n for n in ast.walk(self.tree) if isinstance(n, ast.Call)]:
                if isinstance(call.func, ast.Attribute) and call.func.attr == "mkdir":
                    recv_txt = ast.unparse(call.func.value)
                    if recv_txt == name or recv_txt == key:
                        if name in guarded_names or recv_txt in guarded_names or (meta.get("func") is not None and self._drive_guarded_in(meta["func"], name)):
                            self.metrics["windows_temp_guarded"] = self.metrics.get("windows_temp_guarded", 0) + 1
                        else:
                            sev = "low" if is_optin_call(call) else ("high" if self.in_ci else "medium")
                            self.add(
                                sev, "hardcoded_paths", "posix_windows_temp_dir_pollution",
                                call.lineno,
                                f"{recv_txt}.mkdir() on Windows absolute temp path {meta['value'][:70]} creates a literal relative directory tree inside the repo on Linux/macOS (parents are not cleaned).",
                                "Use tempfile.TemporaryDirectory() without a hard-coded Windows dir= (or guard with `if os.name == 'nt'` / `Path(temp_root).drive` and clean up the base directory).",
                            )
                if isinstance(call, ast.Call) and _is_temp_call(call):
                    for kw in call.keywords:
                        if kw.arg == "dir" and name in ast.unparse(kw.value) and name not in guarded_names:
                            if not (meta.get("func") is not None and self._drive_guarded_in(meta["func"], name)):
                                sev = "low" if is_optin_call(call) else ("high" if self.in_ci else "medium")
                                self.add(
                                    sev, "hardcoded_paths", "posix_windows_temp_dir_pollution",
                                    call.lineno,
                                    f"TemporaryDirectory(dir=...{name}...) uses a hard-coded Windows path without an os.name/drive guard.",
                                    "Use tempfile.TemporaryDirectory() default temp dir on POSIX, or guard Windows-specific paths explicitly.",
                                )

        # Windows absolute literals used directly in filesystem calls or scans
        for call in [n for n in ast.walk(self.tree) if isinstance(n, ast.Call)]:
            name = _attr_or_name(call)
            dotted = _dotted(call.func)
            if name == "Path":
                lit = self._find_win_abs_literal(call)
                if lit is not None:
                    sev = "low" if is_optin_call(call) else "medium"
                    self.add(
                        sev, "hardcoded_paths", "windows_abs_path_in_fs", call.lineno,
                        f"Path({lit[:80]!r}) uses a Windows absolute path",
                        "Build fixture/temp paths from tempfile.TemporaryDirectory()/Path(__file__).resolve().parents[1] instead of hard-coded drive paths.",
                    )
            if isinstance(call.func, ast.Attribute) and call.func.attr in ("is_dir", "exists", "iterdir", "glob", "rglob") and name in ("is_dir", "iterdir"):
                recv = ast.unparse(call.func.value)
                if recv in ("TEMP_ROOT", "TEMP_BASE", "RAW_TEMP_DIR") or recv.startswith("Path(r\"D:"):
                    # shared host temp root scan (skip if inside drive guard)
                    if recv not in guarded_names:
                        self.add(
                            "low", "temp_cleanup", "shared_host_temp_scan", call.lineno,
                            f"{recv}.{name}() inspects a shared host path (D:\\Temp\\19863\\opencode) outside the test's own temp dir",
                            "Prefer scanning only directories created by this test; shared temp-root scans can see other runs' leftovers and skip/fail spuriously.",
                        )

        # Other Windows literals: aggregate as informational (mostly sanitization fixtures)
        fixture_literals = 0
        examples: list[str] = []
        for node in ast.walk(self.tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value not in {v["value"] for v in win_consts.values()}:
                if WIN_ABS_RE.match(node.value):
                    fixture_literals += 1
                    if len(examples) < 3:
                        examples.append(f"L{node.lineno}:{node.value[:50]}")
        if fixture_literals:
            self.metrics["windows_path_literals_total"] = fixture_literals
            # only add an info finding when literal count is small or file is not primarily a sanitizer test
            self.add(
                "info", "hardcoded_paths", "windows_path_literal_occurrences", 0,
                f"{fixture_literals} Windows/UNC absolute path literals (e.g. {'; '.join(examples)}) — usually sanitization/negative fixtures; verify none are real host paths.",
                "Keep absolute-path literals only in synthetic negative fixtures; assert artifacts do not contain host paths.",
            )

    def _find_win_abs_literal(self, node: ast.AST) -> str | None:
        for sub in ast.walk(node):
            if isinstance(sub, ast.Constant) and isinstance(sub.value, str) and WIN_ABS_RE.match(sub.value):
                return sub.value
        return None

    def _drive_guarded_in(self, func: ast.AST, name: str) -> bool:
        for sub in ast.walk(func):
            if isinstance(sub, ast.If):
                t = ast.unparse(sub.test)
                if ".drive" in t or "os.name" in t or "sys.platform" in t:
                    return True
        return False

    # -- opt-in summary + deliverables --------------------------------------
    def _scan_optin_and_deliverables(self) -> None:
        # deliverable path references (read-only vs write)
        refs: list[int] = []
        for idx, line in enumerate(self.lines, 1):
            if any(tok in line for tok in DELIVERABLE_TOKENS):
                refs.append(idx)
        if refs:
            self.metrics["deliverable_reference_lines"] = len(refs)
            self.metrics["deliverable_ref_first_line"] = refs[0]
        # risky script invocation with real root and no output redirect
        for call, func, cls, ancestors in self._calls():
            if isinstance(call.func, ast.Attribute) and call.func.attr in ("run", "Popen", "check_output", "call"):
                args_txt = ast.unparse(call)
                if any(script in args_txt for script in RISKY_SCRIPT_NAMES):
                    if any(tok in args_txt for tok in ("ROOT", "root")) and not any(flag in args_txt for flag in OUTPUT_FLAGS):
                        self.add(
                            "high", "deliverable_side_effects", "deliverable_script_invocation_risk",
                            call.lineno, args_txt[:150],
                            "Pass explicit temp output paths (--output/--json-out/--md-out/--root <temp>) when invoking report/audit/summary scripts from tests.",
                        )


# ---------------------------------------------------------------------------
# Repository audit orchestration
# ---------------------------------------------------------------------------
def _load_ci_lists(root: Path) -> tuple[set[str], dict[str, str]]:
    path = root / "scripts" / "run_ci_checks.py"
    if not path.is_file():
        return set(), {}
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    except SyntaxError:
        return set(), {}
    ci: set[str] = set()
    excluded: dict[str, str] = {}
    for node in ast.walk(tree):
        targets: list[ast.AST] = []
        value_node: ast.AST | None = None
        if isinstance(node, ast.Assign):
            targets, value_node = list(node.targets), node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets, value_node = [node.target], node.value
        for t in targets:
            if isinstance(t, ast.Name) and t.id == "OFFLINE_TESTS":
                try:
                    value = ast.literal_eval(value_node)
                    ci = {str(item[0]) for item in value if isinstance(item, (list, tuple)) and item}
                except Exception:
                    pass
            if isinstance(t, ast.Name) and t.id == "EXCLUDED_TESTS":
                try:
                    value = ast.literal_eval(value_node)
                    if isinstance(value, dict):
                        excluded = {str(k): str(v) for k, v in value.items()}
                except Exception:
                    pass
    return ci, excluded


def _finding_sort_key(f: dict[str, Any]) -> tuple[Any, ...]:
    return (SEVERITY_ORDER.get(f.get("severity"), 9), str(f.get("category")), str(f.get("file")), int(f.get("line") or 0), str(f.get("rule")))


def audit_repository(
    root: Path | str,
    *,
    verify_readonly: bool = False,
) -> dict[str, Any]:
    root = Path(root).resolve()
    tests_dir = root / "tests"
    if not tests_dir.is_dir():
        raise FileNotFoundError(f"tests directory not found under {root}")
    before_snapshot = snapshot_tree(root) if verify_readonly else None
    generated_at = utc_now_iso()
    ci_modules, excluded = _load_ci_lists(root)
    test_files = sorted(tests_dir.glob("test_*.py"), key=lambda p: p.name)

    repo_scan = scan_repo_text_and_manifest(root)
    eol = repo_scan["eol"]
    manifest_info = repo_scan["manifest"]
    ga_info = repo_scan["gitattributes"]
    git_config = repo_scan["git_config"]

    findings: list[dict[str, Any]] = []
    file_summaries: list[dict[str, Any]] = []
    verified: dict[str, list[dict[str, Any]]] = {
        "readonly_sqlite_uri": [],
        "temp_model_copy_frozen_eval": [],
        "lf_normalized_hash": [],
        "hash_variant_candidates": [],
        "optin_solver_gates": [],
        "portable_windows_temp_guard": [],
        "safe_store_mutation": [],
    }
    total_raw_hash_text_sites = 0
    deliverable_refs: list[dict[str, Any]] = []
    for path in test_files:
        rel = _rel_posix(path, root)
        stem = path.stem
        in_ci = stem in ci_modules
        reason = excluded.get(stem)
        analyzer = TestFileAnalyzer(path, rel, root, in_ci, reason)
        fnds = analyzer.run()
        for f in fnds:
            f["id"] = ""
            findings.append(f)
        if analyzer.metrics.get("deliverable_reference_lines"):
            deliverable_refs.append({
                "file": rel,
                "reference_lines": analyzer.metrics["deliverable_reference_lines"],
                "first_line": analyzer.metrics.get("deliverable_ref_first_line"),
            })
        total_raw_hash_text_sites += sum(1 for c in analyzer.raw_hash_calls if c["text"] and not c["binary"])
        file_summaries.append({
            "file": rel,
            "in_ci": in_ci,
            "excluded": bool(reason),
            "findings": len(fnds),
            "high": sum(1 for f in fnds if f["severity"] == "high"),
            "medium": sum(1 for f in fnds if f["severity"] == "medium"),
        })
        # verified mitigations (computed, not asserted blindly)
        if analyzer.readonly_db_lines:
            verified["readonly_sqlite_uri"].append({
                "file": rel, "lines": sorted(set(analyzer.readonly_db_lines))[:6],
                "evidence": "mode=ro&immutable=1 URI / PRAGMA query_only",
            })
        if analyzer.eval_calls:
            for ev in analyzer.eval_calls:
                if ev["mode"] == "temp_copy":
                    verified["temp_model_copy_frozen_eval"].append({"file": rel, "line": ev["line"], "evidence": ev["evidence"]})
                if ev["mode"] == "temp" and ev["api"] in ("rollback_model", "set_model_status", "train_model_version"):
                    verified["safe_store_mutation"].append({"file": rel, "line": ev["line"], "evidence": f"{ev['api']} on temp copy"})
        if analyzer.normalized_hashes:
            verified["lf_normalized_hash"].append({
                "file": rel, "lines": sorted(set(analyzer.normalized_hashes))[:6],
                "evidence": "sha256 computed over LF-normalized bytes (CRLF/CR -> LF)",
            })
        if analyzer.variant_hashes:
            verified["hash_variant_candidates"].append({
                "file": rel, "lines": sorted(set(analyzer.variant_hashes))[:6],
                "evidence": "compares stored hash against raw/LF/CRLF variants",
            })
        if analyzer.optin_classes:
            verified["optin_solver_gates"].append({
                "file": rel, "scopes": analyzer.optin_classes[:8],
                "evidence": "live solver tests gated by PMDOS_* env == '1'",
            })
        if analyzer.metrics.get("windows_temp_guarded"):
            verified["portable_windows_temp_guard"].append({"file": rel, "evidence": "Windows temp path guarded by .drive / os.name / sys.platform"})
        # literal hex64 that matches CRLF-only working bytes of a repo text file
        for node in ast.walk(analyzer.tree) if analyzer.tree is not None else []:
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and HEX64_RE.match(node.value):
                lit = node.value.lower()
                rels = eol["crlf_only_sha_to_rel"].get(lit)
                if rels and lit not in eol["lf_sha_to_rel"]:
                    mitigated = bool(analyzer.variant_hashes)
                    sev = "low" if mitigated else "high"
                    findings.append({
                        "severity": sev, "category": "line_endings_hash",
                        "rule": "raw_hash_literal_crlf_only", "file": rel, "line": node.lineno,
                        "in_ci": in_ci,
                        "evidence": f"literal {lit[:12]}... matches CRLF working-tree bytes of {rels[0]} but not LF bytes (mitigated_by_variants={mitigated})",
                        "recommendation": "Pin LF via .gitattributes and store LF-normalized digests, or compare against raw/LF/CRLF variants (as test_plecs_llc_* / test_maxwell_via_lowfreq_v017 do).",
                    })

    # File-level normalized helper outside functions (e.g. test_assess_n20 _sha256_file)
    for path in test_files:
        rel = _rel_posix(path, root)
        if any(v["file"] == rel for v in verified["lf_normalized_hash"]):
            continue
        if path.suffix != ".py":
            continue
        src = path.read_text(encoding="utf-8", errors="replace")
        if "def " in src and ("replace(b\"\\r\\n\"" in src or "replace(b'\\r\\n'" in src) and "sha256" in src:
            # find line numbers
            lines = [i + 1 for i, ln in enumerate(src.splitlines()) if "replace(b\"\\r\\n\"" in ln or "replace(b'\\r\\n'" in ln]
            verified["lf_normalized_hash"].append({"file": rel, "lines": lines[:6], "evidence": "sha256 computed over LF-normalized bytes (CRLF/CR -> LF)"})

    # --- cross-file / repo-level deterministic checks -----------------------
    if not ga_info["exists"]:
        findings.append({
            "severity": "high", "category": "gitattributes", "rule": "gitattributes_missing",
            "file": ".gitattributes", "line": 0, "in_ci": True,
            "evidence": f".gitattributes absent; {eol['crlf_only']} text files are CRLF-only, {eol['lf_only']} LF-only, {eol['mixed']} mixed; manifest CRLF-dependent hashes={manifest_info['crlf_only_hash_count']}; .git/config core.autocrlf={git_config['core_autocrlf']}",
            "recommendation": "Add .gitattributes (e.g. '* text=auto eol=lf' plus '*.sqlite binary', '*.joblib binary', '*.png binary') and regenerate DELIVERY_MANIFEST / stored hashes from LF bytes; otherwise hashes differ between Windows and Linux checkouts.",
        })
    else:
        if not (ga_info["has_text_auto"] and ga_info["has_eol_lf"]):
            findings.append({
                "severity": "medium", "category": "gitattributes", "rule": "gitattributes_incomplete",
                "file": ".gitattributes", "line": 1, "in_ci": True,
                "evidence": f"text=auto={ga_info['has_text_auto']} eol=lf={ga_info['has_eol_lf']}",
                "recommendation": "Declare text=auto and eol=lf (plus binary rules) so checkouts are byte-stable across platforms.",
            })
    if manifest_info.get("exists"):
        if manifest_info["crlf_only_hash_count"] > 0:
            ex = manifest_info["crlf_only_examples"][:3]
            findings.append({
                "severity": "high", "category": "line_endings_hash", "rule": "manifest_eol_dependent_hash",
                "file": "artifacts/DELIVERY_MANIFEST.json", "line": 0, "in_ci": True,
                "evidence": f"{manifest_info['crlf_only_hash_count']} of {manifest_info['checked_text_entries']} text entries record CRLF-byte hashes (examples: {', '.join(e['path'] for e in ex)}); on an LF checkout audit_delivery manifest SHA check mismatches.",
                "recommendation": "Normalize hashing to LF bytes in build_report/audit_delivery or enforce LF checkout via .gitattributes and regenerate the manifest from LF content.",
            })
        if manifest_info.get("mismatch_or_missing", 0) > 0:
            findings.append({
                "severity": "medium", "category": "line_endings_hash", "rule": "manifest_hash_mismatch",
                "file": "artifacts/DELIVERY_MANIFEST.json", "line": 0, "in_ci": True,
                "evidence": f"{manifest_info['mismatch_or_missing']} manifest text entries match neither raw nor LF-normalized bytes",
                "recommendation": "Regenerate the manifest after material changes and after choosing the canonical line-ending policy.",
            })
    # raw hash on repo text severity bump when working tree has CRLF text files
    # (the per-file rule already marks compared raw hashes high; add portability context)
    # Verified safe patterns ------------------------------------------------
    # Real-root read-only summary regeneration / report-builder / audit_delivery patterns
    for path in test_files:
        rel = _rel_posix(path, root)
        src = path.read_text(encoding="utf-8", errors="replace")
        lines = src.splitlines()
        for idx, line in enumerate(lines, 1):
            if "--json-out" in line and "--md-out" in line and "TemporaryDirectory" not in line and ("tmp" in line or "_run(" in line or "subprocess" in line):
                verified["temp_redirected_script_outputs"] = [{"file": rel, "line": idx, "evidence": "real-root summarize_new_data run redirects --json-out/--md-out into TemporaryDirectory"}]
                break
        if path.name == "test_report_builder.py":
            calls_main = [i + 1 for i, ln in enumerate(lines) if "build_report.py" in ln and "subprocess" in ln]
            subprocess_lines = [i + 1 for i, ln in enumerate(lines) if "subprocess" in ln]
            if not calls_main and not subprocess_lines:
                # also ensure br.main is not called
                main_calls = [i + 1 for i, ln in enumerate(lines) if re.search(r"\bbr\.main\s*\(", ln)]
                if not main_calls:
                    verified["report_builder_no_main_write"] = [{"file": rel, "evidence": "test_report_builder imports pure helpers only; never calls build_report.main() or subprocess on real root (temp fixtures only)"}]
        if path.name == "test_audit_delivery.py":
            for idx, line in enumerate(lines, 1):
                if "run_audit(ROOT" in line and "db_path=db_copy" in line:
                    verified["readonly_real_root_audit"] = [{"file": rel, "line": idx, "evidence": "audit.run_audit(ROOT, db_path=<temp copy>) is read-only for the real root; only writes when --output is explicitly passed"}]
                    break

    # dedupe & sort findings, assign IDs, cap total with overflow summary
    # merge identical (rule,file,line,evidence)
    seen: set[tuple[Any, ...]] = set()
    unique: list[dict[str, Any]] = []
    for f in findings:
        f["evidence"] = _clip(f.get("evidence", ""), MAX_EVIDENCE_CHARS)
        f["recommendation"] = _clip(f.get("recommendation", ""), MAX_RECOMMENDATION_CHARS)
        key = (f["rule"], f["file"], f["line"], f["evidence"])
        if key in seen:
            continue
        seen.add(key)
        unique.append(f)
    unique.sort(key=_finding_sort_key)
    total_found = len(unique)
    # Keep all high/medium (capped per rule at 35) plus limited low/info samples
    per_rule: dict[str, int] = {}
    kept: list[dict[str, Any]] = []
    for f in unique:
        rule = f["rule"]
        cap = 80 if f["severity"] in ("high", "medium") else 8
        if per_rule.get(rule, 0) >= cap:
            continue
        if len(kept) >= MAX_FINDINGS:
            break
        per_rule[rule] = per_rule.get(rule, 0) + 1
        kept.append(f)
    for i, f in enumerate(kept, 1):
        f["id"] = f"TIS-{i:03d}"
    # order of keys in findings for readability
    ordered_keys = ("id", "severity", "category", "rule", "file", "line", "in_ci", "evidence", "recommendation")
    kept = [{k: f.get(k) for k in ordered_keys} for f in kept]

    by_sev = {s: 0 for s in VALID_SEVERITIES}
    by_cat: dict[str, int] = {}
    by_rule_all: dict[str, int] = {}
    for f in unique:
        by_sev[f["severity"]] += 1
        by_cat[f["category"]] = by_cat.get(f["category"], 0) + 1
        by_rule_all[f["rule"]] = by_rule_all.get(f["rule"], 0) + 1
    by_ci = {
        "ci": sum(1 for f in unique if f.get("in_ci")),
        "excluded_or_unlisted": sum(1 for f in unique if not f.get("in_ci")),
    }

    # compact eol summary (drop huge hash maps)
    eol_summary = {
        "text_files": eol["text_files"],
        "lf_only": eol["lf_only"],
        "crlf_only": eol["crlf_only"],
        "mixed": eol["mixed"],
        "no_newline": eol["no_newline"],
        "archive_files_skipped": eol["archive_files_skipped"],
        "by_area": eol["by_area"],
        "crlf_text_files_total": eol["crlf_only"] + eol["mixed"],
    }
    manifest_summary = {k: v for k, v in manifest_info.items() if k != "parse_error"}
    if "parse_error" in manifest_info:
        manifest_summary["parse_error"] = manifest_info["parse_error"]

    integrity: dict[str, Any] | None = None
    if verify_readonly and before_snapshot is not None:
        after_snapshot = snapshot_tree(root)
        comparison = compare_snapshots(before_snapshot, after_snapshot)
        comparison["scan_readonly"] = not comparison["drift"]
        comparison["note"] = "Protected tree hashed before and after this static scan only; no tests were executed by this script."
        integrity = comparison
        if comparison["drift"]:
            findings.append({
                "severity": "high", "category": "integrity", "rule": "scan_modified_protected_tree",
                "file": ".", "line": 0, "in_ci": False,
                "evidence": f"protected tree changed during scan: changed={comparison['changed'][:3]} added={comparison['added'][:3]} removed={comparison['removed'][:3]}",
                "recommendation": "Audit script must be read-only; investigate any concurrent writer or filesystem side effect.",
            })

    payload: dict[str, Any] = {
        "schema": SCHEMA,
        "schema_version": SCHEMA_VERSION,
        "audit_revision": AUDIT_REVISION,
        "tool_version": TOOL_VERSION,
        "generated_at_utc": generated_at,
        "root": ".",
        "hardware_release_status": HARDWARE_RELEASE_STATUS,
        "read_only": True,
        "tests_executed_by_audit": False,
        "scope": {
            "tests_glob": "tests/test_*.py",
            "modules_scanned": len(test_files),
            "ci_offline_modules_listed": len(ci_modules),
            "excluded_listed": len(excluded),
            "unlisted_modules": sorted(p.stem for p in test_files if p.stem not in ci_modules and p.stem not in excluded),
            "static_methods": ["ast", "regex", "read_only_tree_hash"],
            "tests_executed": False,
        },
        "summary": {
            "status": "FINDINGS" if unique else "CLEAN",
            "findings_total": total_found,
            "findings_emitted": len(kept),
            "findings_truncated": total_found > len(kept),
            "by_severity": by_sev,
            "by_category": dict(sorted(by_cat.items())),
            "by_rule": dict(sorted(by_rule_all.items())),
            "by_ci_scope": by_ci,
            "high_or_medium_rules": sorted({f["rule"] for f in unique if f["severity"] in ("high", "medium")}),
            "raw_hash_text_call_sites": total_raw_hash_text_sites,
            "scanned_files": [s["file"] for s in file_summaries],
            "per_file": file_summaries,
        },
        "checks": {
            "gitattributes": {"exists": ga_info["exists"], **{k: ga_info[k] for k in ("has_text_auto", "has_eol_lf")}, "git_config_core_autocrlf": git_config["core_autocrlf"]},
            "line_endings": eol_summary,
            "delivery_manifest": manifest_summary,
            "deliverable_side_effects": {
                "files_referencing_manifest_report_or_test_log": deliverable_refs,
                "direct_repo_write_findings": sum(1 for f in unique if f["category"] == "repo_write" and f["severity"] in ("high", "medium")),
                "unsafe_script_invocation_findings": sum(1 for f in unique if f["rule"] == "deliverable_script_invocation_risk"),
                "verified_safe_patterns": sorted(k for k in ("readonly_real_root_audit", "report_builder_no_main_write", "temp_redirected_script_outputs") if k in verified),
            },
            "solver_network": {
                "direct_sdk_import_findings": sum(1 for f in unique if f["rule"] == "direct_solver_sdk_import"),
                "unmocked_network_findings": sum(1 for f in unique if f["rule"] == "unmocked_network_call"),
                "live_solver_findings": sum(1 for f in unique if f["rule"] in ("live_solver_call_unoptin", "live_solver_availability_gated")),
                "optin_gated_files": len(verified.get("optin_solver_gates", [])),
            },
            "integrity": integrity,
        },
        "verified_mitigations": {k: v for k, v in verified.items() if v},
        "findings": kept,
        "limitations": [
            "Static AST/taint heuristics; dynamic aliasing, helper return flows and runtime monkeypatching may evade detection.",
            "No tests, solvers, git commands or network calls are executed by this audit.",
            "Line-ending and manifest checks cover the current working tree; a fresh git checkout may differ without .gitattributes.",
            "Findings are code/test-isolation risks, not hardware validation; all physical designs remain NOT_RELEASED.",
            "Finding list is capped (MAX_FINDINGS=120, per-rule cap) to stay compact; summary.by_rule holds full counts.",
        ],
    }

    # attach generated integrity finding (if any) after cap by rebuilding summary counts
    if verify_readonly and integrity is not None and not integrity["scan_readonly"]:
        drift_finding = {
            "id": f"TIS-{len(payload['findings']) + 1:03d}", "severity": "high", "category": "integrity",
            "rule": "scan_modified_protected_tree", "file": ".", "line": 0, "in_ci": False,
            "evidence": "protected tree changed during static scan",
            "recommendation": "Investigate concurrent writers; audit must be read-only.",
        }
        payload["findings"].append(drift_finding)
        payload["summary"]["findings_total"] += 1
        payload["summary"]["findings_emitted"] += 1
        payload["summary"]["by_severity"]["high"] += 1
        payload["summary"]["by_category"]["integrity"] = payload["summary"]["by_category"].get("integrity", 0) + 1
        payload["summary"]["by_rule"]["scan_modified_protected_tree"] = 1
        rules = set(payload["summary"]["high_or_medium_rules"])
        rules.add("scan_modified_protected_tree")
        payload["summary"]["high_or_medium_rules"] = sorted(rules)
    return payload


def _serialize_payload(payload: dict[str, Any]) -> str:
    for kwargs in ({"indent": 2}, {"indent": 1}, {"separators": (",", ":")}):
        text = json.dumps(payload, ensure_ascii=False, **kwargs)
        if len(text.encode("utf-8")) <= MAX_JSON_BYTES - 2048:
            return text + "\n"
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"


def _is_allowed_output(root: Path, output: Path) -> bool:
    out = output.resolve()
    root_res = root.resolve()
    try:
        rel = out.relative_to(root_res).as_posix()
    except ValueError:
        return True
    return rel == DEFAULT_OUTPUT_REL


def _write_text_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp.{os.getpid()}")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, path)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Read-only static test isolation / portability audit (V0.1.8)")
    parser.add_argument("--root", default=str(Path(__file__).resolve().parents[1]), help="repository root to audit")
    parser.add_argument("--output", default=None, help=f"write JSON result (default in-repo allowed path: {DEFAULT_OUTPUT_REL})")
    parser.add_argument("--snapshot-out", default=None, help="write read-only protected-tree SHA-256 snapshot JSON to this path")
    parser.add_argument("--compare-snapshot", default=None, help="compare current protected tree with a saved snapshot")
    parser.add_argument("--verify-readonly", action="store_true", help="verify the protected tree hash is unchanged by this static scan")
    parser.add_argument("--fail-on-high", action="store_true", help="return exit code 2 when any high-severity finding exists")
    parser.add_argument("--fail-on-drift", action="store_true", help="return exit code 3 when --compare-snapshot detects drift")
    parser.add_argument("--quiet", action="store_true", help="suppress human-readable summary")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    if not (root / "tests").is_dir():
        print(f"ERROR: tests directory not found under {root}", file=sys.stderr)
        return 5

    if args.output:
        out_path = Path(args.output)
        if not out_path.is_absolute():
            out_path = (Path.cwd() / out_path).resolve()
        if not _is_allowed_output(root, out_path):
            print(
                f"ERROR: refusing to write output inside protected repo tree: {out_path} "
                f"(only {DEFAULT_OUTPUT_REL} is allowed in-repo)",
                file=sys.stderr,
            )
            return 4

    drift = False
    comparison = None
    current_snapshot = None
    if args.compare_snapshot or args.snapshot_out:
        current_snapshot = snapshot_tree(root)
    if args.compare_snapshot:
        try:
            saved = json.loads(Path(args.compare_snapshot).read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            print(f"ERROR: cannot read snapshot: {exc}", file=sys.stderr)
            return 5
        comparison = compare_snapshots(saved, current_snapshot)
        drift = bool(comparison["drift"])
    if args.snapshot_out:
        snap_path = Path(args.snapshot_out)
        _write_text_atomic(snap_path, json.dumps(current_snapshot, ensure_ascii=False, indent=1) + "\n")

    payload = audit_repository(root, verify_readonly=bool(args.verify_readonly))
    if comparison is not None:
        payload["checks"]["integrity"] = {
            "snapshot_compare": comparison,
            "scan_readonly": (payload["checks"]["integrity"] or {}).get("scan_readonly"),
            "drift": drift,
        }
        if drift:
            # append a finding so consumers see drift explicitly
            finding = {
                "id": f"TIS-{len(payload['findings']) + 1:03d}",
                "severity": "high", "category": "integrity", "rule": "snapshot_drift",
                "file": ".",
                "line": 0,
                "in_ci": False,
                "evidence": f"compare-snapshot drift: changed={comparison['changed'][:5]} added={comparison['added'][:5]} removed={comparison['removed'][:5]}",
                "recommendation": "Run tests only in isolated copies or restore the protected tree; never let tests mutate delivered evidence.",
            }
            payload["findings"].append(finding)
            payload["summary"]["findings_total"] += 1
            payload["summary"]["findings_emitted"] += 1
            payload["summary"]["by_severity"]["high"] += 1
            payload["summary"]["by_category"]["integrity"] = payload["summary"]["by_category"].get("integrity", 0) + 1
            payload["summary"]["by_rule"]["snapshot_drift"] = 1
            rules = set(payload["summary"]["high_or_medium_rules"])
            rules.add("snapshot_drift")
            payload["summary"]["high_or_medium_rules"] = sorted(rules)

    text = _serialize_payload(payload)
    if args.output:
        out_path = Path(args.output)
        if not out_path.is_absolute():
            out_path = (Path.cwd() / out_path).resolve()
        _write_text_atomic(out_path, text)
    if not args.quiet:
        s = payload["summary"]
        print(f"test_isolation_audit_v018: modules={payload['scope']['modules_scanned']} findings={s['findings_total']} "
              f"(high={s['by_severity']['high']} medium={s['by_severity']['medium']} low={s['by_severity']['low']} info={s['by_severity']['info']})")
        for f in payload["findings"]:
            if f["severity"] in ("high", "medium"):
                print(f"  [{f['severity'].upper()}] {f['id']} {f['rule']} {f['file']}:{f['line']} - {f['evidence'][:120]}")
        if payload["checks"].get("integrity"):
            print(f"  integrity: {json.dumps({k: v for k, v in payload['checks']['integrity'].items() if k != 'snapshot_compare'}, ensure_ascii=False)}")

    if args.fail_on_drift and drift:
        return 3
    if args.fail_on_high and payload["summary"]["by_severity"]["high"] > 0:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
