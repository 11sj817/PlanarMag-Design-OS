#!/usr/bin/env python
"""Read-only summariser for optional V0.1.3-V0.1.6 new-data artifacts.

Scans only small JSON/JSONL/Markdown files at the documented optional paths,
never FEMM raw ``.anc``/``.fec`` files.  Missing or partially written outputs
are recorded as ``NOT_FOUND`` / ``UNVERIFIED`` (``availability`` is
``NOT_AVAILABLE`` for missing items); the script never fails a run because an
optional artifact is absent or malformed.

Outputs (and nothing else):
    artifacts/validation/new_data_summary.json
    artifacts/validation/new_data_summary.md

Status semantics:
    VERIFIED    file exists, parses, and its own recorded solver/post-check
                evidence satisfies the per-kind rule below (software-level
                check only; physical designs remain NOT_RELEASED).
    UNVERIFIED  file exists but is unsolved, metadata-only, malformed, empty,
                failed, or lacks explicit verification/execution evidence.
    NOT_FOUND   path/glob matched no file (availability=NOT_AVAILABLE).
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import tempfile
from collections import Counter, deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

SCHEMA_VERSION = "new_data_summary_v1"
STATUS_VERIFIED = "VERIFIED"
STATUS_UNVERIFIED = "UNVERIFIED"
STATUS_NOT_FOUND = "NOT_FOUND"
ALL_STATUSES = (STATUS_VERIFIED, STATUS_UNVERIFIED, STATUS_NOT_FOUND)

MAX_JSON_BYTES = 8 * 1024 * 1024
MAX_TEXT_PREVIEW = 360
MAX_EXTRA_ROWS = 40

# ---------------------------------------------------------------------------
# generic value helpers
# ---------------------------------------------------------------------------


def _is_number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v))


def _to_bool(v: Any) -> bool | None:
    if isinstance(v, bool):
        return v
    if isinstance(v, str):
        s = v.strip().lower()
        if s in ("true", "yes", "1", "ok", "passed", "pass"):
            return True
        if s in ("false", "no", "0", "failed", "fail"):
            return False
    return None


def _truthy_nonempty(v: Any) -> bool:
    if v is None:
        return False
    if isinstance(v, bool):
        return v
    if isinstance(v, str):
        return bool(v.strip()) and v.strip().lower() not in ("none", "null")
    if isinstance(v, (list, tuple, dict)):
        return len(v) > 0
    if _is_number(v):
        return float(v) != 0.0
    return True


def _compact(v: Any, max_list: int = 8, max_str: int = 160, depth: int = 0) -> Any:
    """Return a JSON-safe, size-bounded copy of *v*."""
    if v is None or isinstance(v, bool):
        return v
    if isinstance(v, int):
        return v
    if isinstance(v, float):
        return v if math.isfinite(v) else str(v)
    if isinstance(v, str):
        return v if len(v) <= max_str else v[: max_str - 1] + "…"
    if isinstance(v, (list, tuple)):
        if depth >= 4:
            return f"<list len={len(v)}>"
        out = [_compact(x, max_list, max_str, depth + 1) for x in list(v)[:max_list]]
        if len(v) > max_list:
            out.append(f"…+{len(v) - max_list}")
        return out
    if isinstance(v, dict):
        if depth >= 4:
            return f"<dict keys={len(v)}>"
        out: dict[str, Any] = {}
        for i, (k, x) in enumerate(v.items()):
            if i >= max_list:
                out["…"] = f"+{len(v) - max_list} keys"
                break
            out[str(k)] = _compact(x, max_list, max_str, depth + 1)
        return out
    return str(v)[:max_str]


def _iter_kv(obj: Any, max_depth: int = 6) -> Iterable[tuple[tuple[str, ...], str, Any]]:
    """Breadth-first walk yielding (path_tuple, key, value) for dict entries."""
    dq: deque[tuple[tuple[str, ...], Any, int]] = deque([((), obj, 0)])
    while dq:
        path, node, depth = dq.popleft()
        if depth >= max_depth:
            continue
        if isinstance(node, dict):
            for k, v in node.items():
                ks = str(k)
                yield path, ks, v
                if isinstance(v, (dict, list)):
                    dq.append((path + (ks,), v, depth + 1))
        elif isinstance(node, list):
            for i, v in enumerate(node):
                if isinstance(v, (dict, list)):
                    dq.append((path + (f"[{i}]",), v, depth + 1))


def _iter_dict_only(
    obj: Any,
    max_dict_depth: int = 1,
    skip_key_tokens: tuple[str, ...] = (),
) -> Iterable[tuple[str, str, Any]]:
    """Walk dictionary entries only (never descend into lists)."""

    def walk(node: Any, prefix: str, depth: int) -> Iterable[tuple[str, str, Any]]:
        if not isinstance(node, dict) or depth > max_dict_depth:
            return
        for k, v in node.items():
            ks = str(k)
            kl = ks.lower()
            if skip_key_tokens and any(tok in kl for tok in skip_key_tokens):
                continue
            path = f"{prefix}.{ks}" if prefix else ks
            yield path, ks, v
            if isinstance(v, dict) and depth < max_dict_depth:
                yield from walk(v, path, depth + 1)

    yield from walk(obj, "", 0)


def _collect_kv(
    obj: Any,
    key_pred,
    max_depth: int = 6,
    skip_key_tokens: tuple[str, ...] = (),
) -> list[tuple[str, str, Any]]:
    """Collect BFS matches.  If *skip_key_tokens* is given, matching subtrees are pruned."""
    hits: list[tuple[str, str, Any]] = []

    def walk(node: Any, prefix: str, depth: int) -> None:
        if depth >= max_depth:
            return
        if isinstance(node, dict):
            for k, v in node.items():
                ks = str(k)
                kl = ks.lower()
                if skip_key_tokens and any(tok in kl for tok in skip_key_tokens):
                    continue
                path = f"{prefix}.{ks}" if prefix else ks
                if key_pred(kl):
                    hits.append((path, kl, v))
                if isinstance(v, (dict, list)):
                    walk(v, path, depth + 1)
        elif isinstance(node, list):
            for i, v in enumerate(node):
                if isinstance(v, (dict, list)):
                    walk(v, f"{prefix}[{i}]", depth + 1)

    walk(obj, "", 0)
    return hits


def _load_json_file(path: Path) -> tuple[Any, bool, str | None]:
    """Return (data, exists, note).  *data* is None when missing/unreadable."""
    try:
        st = path.stat()
    except FileNotFoundError:
        return None, False, "文件缺失"
    except OSError as exc:
        return None, True, f"无法访问: {exc.__class__.__name__}"
    if path.is_dir():
        return None, True, "路径是目录，不是 JSON 文件"
    if st.st_size == 0:
        return None, True, "空文件 (0 bytes)"
    if st.st_size > MAX_JSON_BYTES:
        return None, True, f"文件过大 ({st.st_size} bytes > {MAX_JSON_BYTES})，未解析"
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return None, True, f"读取失败: {exc.__class__.__name__}"
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        return None, True, f"JSON 解析失败（可能尚未写完/损坏）: line {exc.lineno} col {exc.colno}"
    return data, True, None


def _read_text_head(path: Path, max_bytes: int = 65536) -> tuple[str | None, str | None]:
    try:
        st = path.stat()
    except FileNotFoundError:
        return None, "文件缺失"
    except OSError as exc:
        return None, f"无法访问: {exc.__class__.__name__}"
    if st.st_size == 0:
        return None, "空文件 (0 bytes)"
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            return fh.read(min(st.st_size, max_bytes)), None
    except OSError as exc:
        return None, f"读取失败: {exc.__class__.__name__}"


def _text_title_summary(text: str | None) -> tuple[str | None, str | None]:
    if not text:
        return None, None
    title = None
    summary_parts: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("```"):
            continue
        if title is None and line.startswith("#"):
            title = line.lstrip("#").strip()
            continue
        if line.startswith("#"):
            continue
        if title is None:
            title = line[:160]
        cleaned = line.replace("|", "／").strip()
        if cleaned:
            summary_parts.append(cleaned)
        if len(" ".join(summary_parts)) >= MAX_TEXT_PREVIEW:
            break
    summary = " ".join(summary_parts)[:MAX_TEXT_PREVIEW] or None
    return title, summary


# ---------------------------------------------------------------------------
# status / flag / failure / cleanup extraction
# ---------------------------------------------------------------------------

NEGATIVE_STATUS_TOKENS = (
    "UNVERIFIED",
    "NOT_VERIFIED",
    "FAIL",
    "NOT_EXECUTED",
    "NOT_SOLVED",
    "NO_SOLVE",
    "SKIPPED",
    "BLOCKED",
    "ERROR",
    "ABORTED",
    "PARTIAL",
    "PENDING",
    "MISSING",
    "INCOMPLETE",
    "IN_PROGRESS",
    "NOT_RUN",
    "UNCONVERGED",
    "NOT_AVAILABLE",
)
POSITIVE_STATUS_TOKENS = ("VERIFIED", "PASSED", "SUCCESS", "COMPLETED", "SOLVED", "PASS", "OK")
STATUS_KEYS = {
    "status",
    "result_status",
    "verification_status",
    "state",
    "outcome",
    "validation_status",
    "artifact_status",
    "canonical_status",
    "live_status",
}


def _classify_status_text(text: Any) -> str | None:
    if not isinstance(text, str):
        return None
    t = text.strip().upper()
    if not t:
        return None
    if any(tok in t for tok in NEGATIVE_STATUS_TOKENS):
        return "negative"
    if any(tok in t for tok in POSITIVE_STATUS_TOKENS):
        return "positive"
    return None


def _status_texts(obj: Any, max_dict_depth: int = 1) -> list[str]:
    out: list[str] = []
    for _p, k, v in _iter_dict_only(
        obj, max_dict_depth=max_dict_depth, skip_key_tokens=("clean", "close")
    ):
        if k.lower() in STATUS_KEYS and isinstance(v, str) and v.strip():
            s = v.strip()
            if len(s) > 160:
                s = s[:159] + "…"
            if s not in out:
                out.append(s)
    return out


def _status_summary(obj: Any, max_dict_depth: int = 1) -> tuple[list[str], bool, bool]:
    texts = _status_texts(obj, max_dict_depth=max_dict_depth)
    pols = [_classify_status_text(t) for t in texts]
    return texts, any(p == "positive" for p in pols), any(p == "negative" for p in pols)


def _collect_flags(obj: Any, flag_keys: set[str], max_dict_depth: int = 1) -> dict[str, bool]:
    flags: dict[str, bool] = {}
    for p, k, v in _iter_dict_only(
        obj, max_dict_depth=max_dict_depth, skip_key_tokens=("clean", "close")
    ):
        kl = k.lower()
        if kl in flag_keys:
            b = _to_bool(v)
            if b is not None:
                flags[p] = b
    return flags


def _failure_notes(obj: Any, max_dict_depth: int = 1) -> list[str]:
    notes: list[str] = []
    for p, k, v in _iter_dict_only(
        obj, max_dict_depth=max_dict_depth, skip_key_tokens=("clean", "close")
    ):
        kl = k.lower()
        if kl in ("failed", "has_failure", "has_failed", "any_failed") and _to_bool(v) is True:
            notes.append(f"{p}=true")
        elif kl in ("failed_checks", "failures", "failed_postchecks") and isinstance(v, (list, tuple, dict)) and len(v) > 0:
            if isinstance(v, (list, tuple)):
                names = [str(x) for x in v[:4] if isinstance(x, (str, int, float))]
                detail = (" " + ",".join(names)) if names else ""
            else:
                detail = ""
            notes.append(f"{p} 非空({len(v)}){detail}")
        elif kl in ("error", "errors", "failure_reason", "exception") and _truthy_nonempty(v):
            notes.append(f"{p}={_compact(v, max_str=80)}")
        elif (
            kl.endswith("_error")
            and not _is_number(v)
            and not any(
                tok in kl
                for tok in ("close", "cleanup", "relative", "rel_", "deviation", "pct", "percent", "analytic", "dowell")
            )
            and _truthy_nonempty(v)
        ):
            notes.append(f"{p}={_compact(v, max_str=80)}")
    seen: list[str] = []
    for n in notes:
        if n not in seen:
            seen.append(n)
    return seen[:6]


def _extract_cleanup(obj: Any) -> tuple[bool | None, dict[str, Any]]:
    info: dict[str, Any] = {}
    tokens = (
        "clean",
        "close",
        "closed",
        "orphan",
        "lingering",
        "leftover",
        "pids_after",
        "process_closed",
        "aedt_closed",
        "shutdown",
        "teardown",
        "deleted",
        "removed",
        "exists_after",
    )
    for p, k, v in _iter_dict_only(obj, max_dict_depth=2):
        kl = k.lower()
        if not any(tok in kl for tok in tokens):
            continue
        if len(info) >= 14 or p in info:
            continue
        if isinstance(v, dict):
            # children are visited separately; keep the output compact
            continue
        if isinstance(v, list):
            if v and isinstance(v[0], dict):
                info[p] = f"<list len={len(v)}>"
            else:
                info[p] = _compact(v, max_list=4, max_str=100)
        elif isinstance(v, str) and len(v) > 100:
            info[p] = v[:99] + "…"
        else:
            info[p] = v
    closed_vals: list[bool] = []
    for _p, k, v in _iter_dict_only(obj, max_dict_depth=2):
        if k.lower() in (
            "closed_cleanly",
            "cleanup_ok",
            "closed_ok",
            "cleanup_success",
            "removed",
            "all_deleted",
            "temp_dir_removed",
        ):
            b = _to_bool(v)
            if b is not None:
                closed_vals.append(b)
    err = False
    for p, k, v in _iter_dict_only(obj, max_dict_depth=2):
        kl = k.lower()
        pl = p.lower()
        if kl in ("close_error", "cleanup_error") or kl.endswith("_close_error"):
            if _truthy_nonempty(v):
                err = True
                info[p] = _compact(v)
        elif kl in ("error", "errors") and ("clean" in pl or "cleanup" in pl) and _truthy_nonempty(v):
            err = True
            info[p] = _compact(v)
    if err:
        ok: bool | None = False
    elif closed_vals:
        ok = all(closed_vals)
    else:
        ok = None
    return ok, info


# ---------------------------------------------------------------------------
# incremental helpers for V0.1.4/V0.1.5/V0.1.6 compact artifact records
# ---------------------------------------------------------------------------


def _cleanup_from_dict(rec: Any) -> dict[str, Any] | None:
    """Extract file count / deleted bytes / status from one cleanup-like dict."""
    if not isinstance(rec, dict):
        return None
    files: int | None = None
    for k in ("file_count", "deleted_file_count", "total_files", "files_count", "n_files"):
        if _is_number(rec.get(k)):
            files = int(rec[k])
            break
    if files is None:
        for k in ("files", "deleted_files"):
            if isinstance(rec.get(k), list):
                files = len(rec[k])
                break
    nbytes: int | None = None
    for k in (
        "total_bytes_deleted",
        "total_bytes",
        "deleted_total_bytes",
        "bytes_deleted",
        "total_deleted_bytes",
        "size_bytes_deleted",
    ):
        if _is_number(rec.get(k)):
            nbytes = int(rec[k])
            break
    if nbytes is None:
        fl = rec.get("files")
        if isinstance(fl, list) and fl and all(isinstance(x, dict) and _is_number(x.get("bytes")) for x in fl):
            nbytes = int(sum(int(x["bytes"]) for x in fl))
    status = rec.get("status") if isinstance(rec.get("status"), str) else None
    ok: bool | None = None
    for k in ("all_deleted", "all_removed", "removed", "deleted"):
        b = _to_bool(rec.get(k))
        if b is not None:
            ok = b
            break
    if ok is None:
        for k in ("completed", "manifest_complete"):
            b = _to_bool(rec.get(k))
            if b is not None:
                ok = b
                break
    if _to_bool(rec.get("manifest_complete")) is False:
        ok = False
    err = rec.get("error")
    if isinstance(err, str) and err.strip():
        ok = False
    elif isinstance(err, (list, dict)) and len(err) > 0:
        ok = False
    if files is None and nbytes is None and ok is None:
        return None
    out: dict[str, Any] = {}
    if files is not None:
        out["files"] = files
    if nbytes is not None:
        out["bytes"] = nbytes
    if ok is not None:
        out["ok"] = ok
    if status:
        out["status"] = status
    prior = rec.get("prior_failed_attempts")
    if isinstance(prior, list) and prior:
        p_files = 0
        p_bytes = 0
        p_items: list[dict[str, Any]] = []
        for a in prior:
            if not isinstance(a, dict):
                continue
            pf = int(a["file_count"]) if _is_number(a.get("file_count")) else (
                len(a["files"]) if isinstance(a.get("files"), list) else 0
            )
            if _is_number(a.get("total_bytes")):
                pb = int(a["total_bytes"])
            elif isinstance(a.get("files"), list):
                pb = int(
                    sum(
                        int(f["bytes"])
                        for f in a["files"]
                        if isinstance(f, dict) and _is_number(f.get("bytes"))
                    )
                )
            else:
                pb = 0
            p_files += pf
            p_bytes += pb
            p_items.append(
                {
                    "files": pf,
                    "bytes": pb,
                    "ok": _to_bool(a.get("all_deleted")) if a.get("all_deleted") is not None else _to_bool(a.get("deleted")),
                    "attempt": str(a.get("attempt") or a.get("reason") or "")[:200],
                }
            )
        if p_files or p_bytes:
            out["prior_attempts_files"] = p_files
            out["prior_attempts_bytes"] = p_bytes
            out["prior_attempts"] = p_items[:4]
    return out


def _cleanup_record(obj: Any) -> dict[str, Any] | None:
    """Find the canonical self-reported cleanup manifest of one artifact.

    Prefers top-level ``raw_cleanup`` / ``raw_cleanup_total`` / ``raw_artifacts``
    then a nested ``summary.raw_cleanup``.  Returns None when the artifact does
    not record file counts or deleted bytes.
    """
    if not isinstance(obj, dict):
        return None
    keys = ("raw_cleanup", "raw_cleanup_total", "raw_cleanup_totals", "raw_artifacts")
    for key in keys:
        res = _cleanup_from_dict(obj.get(key))
        if res:
            return res
    for parent in ("summary", "overall"):
        sub = obj.get(parent)
        if isinstance(sub, dict):
            for key in keys:
                res = _cleanup_from_dict(sub.get(key))
                if res:
                    return res
    return None


def _timestamps_section(obj: Any, max_depth: int = 2) -> dict[str, Any] | None:
    """Collect timestamp / elapsed fields from shallow dictionary levels."""
    if not isinstance(obj, dict):
        return None
    out: dict[str, Any] = {}
    stamps: list[tuple[str, str]] = []
    for p, k, v in _iter_dict_only(obj, max_dict_depth=max_depth):
        kl = k.lower()
        if isinstance(v, str) and len(v) <= 64 and any(
            tok in kl
            for tok in (
                "timestamp",
                "generated_at",
                "generated_utc",
                "created_at",
                "started",
                "finished",
                "deleted_at",
                "recorded_utc",
            )
        ):
            if len(stamps) < 8:
                stamps.append((p, v))
        elif kl in ("elapsed_s", "total_s", "elapsed_wall_s", "elapsed") and _is_number(v):
            if p not in out and len(out) < 4:
                out[p] = float(v)
    for p, v in stamps:
        if p not in out and len(out) < 12:
            out[p] = v
    return out or None


def _limitations_list(obj: Any, max_items: int = 4, max_len: int = 180) -> list[str] | None:
    """Collect limitation strings from top level, summary or a nested target."""
    if not isinstance(obj, dict):
        return None
    candidates: list[Any] = []
    for container in (obj, obj.get("summary"), obj.get("femm_target"), obj.get("overall")):
        if isinstance(container, dict) and isinstance(container.get("limitations"), list):
            candidates = container["limitations"]
            break
    out: list[str] = []
    for item in candidates:
        if isinstance(item, str) and item.strip():
            s = item.strip().replace("\n", " ")
            if len(s) > max_len:
                s = s[: max_len - 1] + "…"
            if s not in out:
                out.append(s)
        if len(out) >= max_items:
            break
    return out or None


def _residuals_summary(obj: Any) -> dict[str, Any] | None:
    """Pick compact solver residual / check flags from common containers."""
    if not isinstance(obj, dict):
        return None
    containers = [obj]
    for key in ("checks", "summary"):
        sub = obj.get(key)
        if isinstance(sub, dict):
            if isinstance(sub.get("checks"), dict):
                containers.append(sub["checks"])
            if key == "checks":
                containers.append(sub)
            elif key == "summary" and isinstance(sub.get("checks"), dict):
                containers.append(sub["checks"])
    out: dict[str, Any] = {}
    wanted = (
        "max_kcl_current_residual_rel",
        "max_kcl_block_current_residual_rel",
        "max_power_identity_rel",
        "max_current_residual_rel",
        "max_net_ampturn_residual_rel",
        "max_block_current_residual_rel",
        "max_vi_consistency_rel",
        "max_complex_vi_consistency_rel",
        "all_solved_runs_passed",
        "all_solved_levels_passed",
        "all_solved_cases_passed",
        "all_solved_runs_passed",
        "all_solved_cases_passed",
    )
    for c in containers:
        for k in wanted:
            if k in c and k not in out and (_is_number(c[k]) or isinstance(c[k], bool) or c[k] is None):
                out[k] = c[k]
    return out or None


# solver / execution flags
SOLVED_FLAG_KEYS = {
    "solved",
    "is_solved",
    "solve_executed",
    "live_solve_executed",
    "real_solve",
    "real_solve_executed",
    "solver_solved",
    "solver_completed",
    "solver_executed",
    "analyze_executed",
    "solve_completed",
    "solve_ok",
    "maxwell_solved",
    "aedt_solved",
}
VERIFIED_FLAG_KEYS = {
    "verified",
    "is_verified",
    "verified_live",
    "live_verified",
    "solver_verified",
    "validated",
}
PLECS_EXEC_FLAG_KEYS = {
    "live_simulation_executed",
    "simulation_executed",
    "run_executed",
    "simulation_ran",
    "live_run_executed",
}
PLECS_VERIFIED_KEYS = {"verified", "verified_live", "live_verified", "simulation_verified"}


def _flag_summary(
    obj: Any,
    keys: set[str],
    max_dict_depth: int = 1,
) -> tuple[dict[str, bool], list[str], list[str]]:
    flags = _collect_flags(obj, keys, max_dict_depth=max_dict_depth)
    pos = [k for k, v in flags.items() if v]
    neg = [k for k, v in flags.items() if not v]
    return flags, pos, neg


# ---------------------------------------------------------------------------
# metric extraction helpers
# ---------------------------------------------------------------------------


def _extract_frequencies(obj: Any) -> list[float]:
    out: list[float] = []
    for _p, k, v in _collect_kv(obj, lambda key: "freq" in key, max_depth=6):
        if any(tok in k for tok in ("count", "note", "unit", "sweep_points", "points", "n_")):
            continue
        mult = 1.0
        if "khz" in k:
            mult = 1e3
        elif "mhz" in k:
            mult = 1e6
        elif "ghz" in k:
            mult = 1e9
        vals = v if isinstance(v, (list, tuple)) else [v]
        for x in vals:
            if _is_number(x):
                hz = float(x) * mult
                if hz >= 0:
                    rv = round(hz, 6)
                    if rv not in out:
                        out.append(rv)
        if len(out) >= 32:
            break
    return sorted(out)


def _is_res_key(key: str, kind: str) -> bool:
    k = key.lower()
    if kind == "ac":
        return (
            "r_ac" in k
            or "rac" in k
            or "ac_resistance" in k
            or "resistance_ac" in k
            or (k.startswith("r") and "_ac" in k)
        )
    return (
        "r_dc" in k
        or "rdc" in k
        or "dc_resistance" in k
        or "resistance_dc" in k
        or (k.startswith("r") and "_dc" in k)
    )


RES_SKIP_TOKENS = (
    "ratio",
    "over",
    "factor",
    "ideal",
    "analytic",
    "dowell",
    "reference",
    "error",
    "dev",
    "diff",
    "pct",
    "percent",
    "alpha",
    "coeff",
    "temp",
    "budget",
    "limit",
    "margin",
    "min",
    "max",
    "range",
    "avg",
    "micro",
    "note",
    "source",
    "barrel",
    "single_barrel",
    "single_via",
    "single-hole",
    "per_barrel",
    "via_",
)
RES_PATH_SKIP_TOKENS = ("analytic", "dowell", "reference", "ideal", "alternative")


def _extract_resistances(obj: Any, kind: str, max_depth: int = 6) -> list[dict[str, Any]]:
    hits: list[dict[str, Any]] = []
    seen: set[tuple[str, float]] = set()
    for p, k, v in _collect_kv(obj, lambda key: _is_res_key(key, kind), max_depth=max_depth):
        if any(tok in k for tok in RES_SKIP_TOKENS):
            continue
        if any(tok in p.lower() for tok in RES_PATH_SKIP_TOKENS):
            continue
        vals = v if isinstance(v, (list, tuple)) else [v]
        nums = [x for x in vals if _is_number(x)]
        if not nums:
            continue
        if "mohm" in k:
            unit, label = 1e-3, "mohm"
        elif "uohm" in k or "µohm" in k:
            unit, label = 1e-6, "uohm"
        elif "kohm" in k:
            unit, label = 1e3, "kohm"
        else:
            unit, label = 1.0, "ohm"
        for n in nums:
            key = (p, float(n))
            if key in seen:
                continue
            seen.add(key)
            hits.append(
                {
                    "key": k,
                    "path": p,
                    "raw": float(n),
                    "unit": label,
                    "ohm": float(n) * unit,
                }
            )
        if len(hits) >= 24:
            break
    return hits


def _flatten_selected(obj: Any, keys: set[str], max_depth: int = 3) -> dict[str, float]:
    out: dict[str, float] = {}
    for _p, k, v in _collect_kv(obj, lambda key: key in keys, max_depth=max_depth):
        if _is_number(v) and k not in out:
            out[k] = float(v)
    return out


def _extract_section(obj: Any, tokens: tuple[str, ...], max_entries: int = 12) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for p, k, v in _collect_kv(obj, lambda key: any(t in key for t in tokens), max_depth=4):
        if len(out) >= max_entries:
            break
        if any(tok in k for tok in ("path", "file", "script", "note", "count")):
            continue
        if isinstance(v, dict):
            for p2, _k2, v2 in _collect_kv(v, lambda _key: True, max_depth=1):
                if len(out) >= max_entries:
                    break
                if _is_number(v2) or isinstance(v2, bool) or (isinstance(v2, str) and len(v2) <= 100):
                    key = p2 if (len(p2) >= len(k) and p2 not in out) else f"{k}.{p2}"
                    if key not in out and v2 not in ("", None):
                        out[key] = v2
        elif _is_number(v) or isinstance(v, bool) or (isinstance(v, str) and len(v) <= 100):
            if p not in out and v not in ("", None):
                out[p] = v
    return out


MODEL_SCALAR_PRIORITY = (
    "model",
    "model_name",
    "model_id",
    "probe_id",
    "spec_id",
    "benchmark_id",
    "coupon_id",
    "project_name",
    "case_name",
    "design_name",
    "variant",
    "project",
    "solver_model",
    "name",
    "label",
)
MODEL_DICT_FIELDS = (
    "coupon_id",
    "name",
    "id",
    "probe_id",
    "spec_id",
    "benchmark_id",
    "n_rows",
    "n_cols",
    "n_vias",
    "pattern",
    "pitch_x_mm",
    "pitch_y_mm",
    "pad_width_mm",
    "finished_diameter_mm",
    "plating_um",
    "copper_thickness_um",
    "mesh_size_mm",
    "arc_max_deg",
    "frequency_hz",
    "temp_c",
    "model",
    "model_name",
    "project_name",
    "title",
)


def _extract_model(obj: Any) -> tuple[str | None, dict[str, Any]]:
    info: dict[str, Any] = {}
    scalar_candidates: list[tuple[int, int, str]] = []
    for p, k, v in _collect_kv(obj, lambda key: key in MODEL_SCALAR_PRIORITY, max_depth=3):
        if isinstance(v, str) and v.strip() and k in MODEL_SCALAR_PRIORITY:
            scalar_candidates.append((MODEL_SCALAR_PRIORITY.index(k), p.count("."), v.strip()))
            info.setdefault(k, v.strip())
    # summarise dict-like model/coupon/design blocks
    for _p, k, v in _collect_kv(
        obj, lambda key: key in ("coupon", "design", "geometry", "model", "project"), max_depth=2
    ):
        if isinstance(v, dict):
            for k2, v2 in v.items():
                k2l = str(k2).lower()
                if k2l in MODEL_DICT_FIELDS and (
                    _is_number(v2) or (isinstance(v2, str) and len(v2) <= 100 and v2.strip())
                ):
                    info.setdefault(f"{k}.{k2l}", v2)
            if isinstance(v.get("coupon_id"), str):
                info.setdefault("coupon_id", v["coupon_id"])
            if isinstance(v.get("name"), str):
                info.setdefault("name", v["name"])
    if scalar_candidates:
        scalar_candidates.sort(key=lambda x: (x[0], x[1]))
        display: str | None = scalar_candidates[0][2]
    else:
        display = None
        for key in ("coupon_id", "model", "model_name", "project_name", "name"):
            if isinstance(info.get(key), str) and info[key]:
                display = info[key]
                break
        if display is None and info:
            parts = [f"{k}={_compact(v, max_str=40)}" for k, v in list(info.items())[:4]]
            display = " ".join(parts)
    if display is not None and len(display) > 160:
        display = display[:159] + "…"
    return display, {k: _compact(v, max_str=100) for k, v in list(info.items())[:10]}


def _context_notes(obj: Any, max_items: int = 3) -> list[str]:
    notes: list[str] = []
    if isinstance(obj, dict):
        for key in (
            "limitations",
            "scope",
            "physics",
            "physics_scope",
            "notes",
            "status_reason",
            "summary",
            "description",
        ):
            if key not in obj:
                continue
            v = obj[key]
            items = v if isinstance(v, list) else [v]
            for item in items:
                if isinstance(item, str) and item.strip():
                    s = item.strip().replace("\n", " ")
                    if len(s) > 180:
                        s = s[:179] + "…"
                    if s not in notes:
                        notes.append(s)
                if len(notes) >= max_items:
                    return notes
    return notes


def _extract_named_scalar(obj: Any, keys: Iterable[str], max_depth: int = 5) -> float | None:
    wanted = set(keys)
    for _p, k, v in _collect_kv(obj, lambda key: key in wanted, max_depth=max_depth):
        if _is_number(v):
            return float(v)
    return None


def _collect_named_metrics(obj: Any, keys: Iterable[str], max_depth: int = 4) -> dict[str, float]:
    wanted = set(keys)
    out: dict[str, float] = {}
    for _p, k, v in _collect_kv(obj, lambda key: key in wanted, max_depth=max_depth):
        if _is_number(v) and k not in out:
            out[k] = float(v)
    return out


# ---------------------------------------------------------------------------
# FEMM coupled metric helpers
# ---------------------------------------------------------------------------

COUPLED_BASE_KEYS = {
    "sharing_factor",
    "s_factor",
    "geometry_factor_total",
    "geometry_factor_sheet",
    "k_geom_total",
    "k_geom_sheet",
    "kgeom_total",
    "r_total_eff_ohm",
    "r_sheet_eff_ohm",
    "r_barrel_eff_ohm",
    "r_total_ideal_ohm",
    "r_sheet_ideal_ohm",
    "r_barrel_ideal_ohm",
    "p_total_w",
    "p_sheet_w",
    "p_barrel_w",
    "via_current_max_over_mean",
    "via_current_min_over_mean",
    "via_current_max_a",
    "via_current_min_a",
    "kcl_via_residual_rel",
    "i_in_residual_rel",
    "n_vias",
    "n_solves",
    "mesh_nodes",
    "mesh_elements",
    "elapsed_s",
}
_MILLI_MAP = {
    "r_total_eff_mohm": "r_total_eff_ohm",
    "r_sheet_eff_mohm": "r_sheet_eff_ohm",
    "r_barrel_eff_mohm": "r_barrel_eff_ohm",
    "r_total_eff_mω": "r_total_eff_ohm",
}
_ALIAS_MAP = {
    "k_geom_total": "geometry_factor_total",
    "kgeom_total": "geometry_factor_total",
    "k_geom_sheet": "geometry_factor_sheet",
    "s_factor": "sharing_factor",
}
COUPLED_KEYS = COUPLED_BASE_KEYS | set(_MILLI_MAP) | set(_ALIAS_MAP)


def _norm_metric_key(k: str, v: Any) -> tuple[str, float] | None:
    if not _is_number(v):
        return None
    kl = k.lower()
    if kl in _MILLI_MAP:
        return _MILLI_MAP[kl], float(v) * 1e-3
    name = _ALIAS_MAP.get(kl, kl)
    return name, float(v)


def _interp_metrics(
    obj: Any,
    keys: set[str],
    max_depth: int = 3,
    skip_key_tokens: tuple[str, ...] = (),
) -> dict[str, float]:
    out: dict[str, float] = {}
    for _p, k, v in _collect_kv(
        obj, lambda key: key in keys, max_depth=max_depth, skip_key_tokens=skip_key_tokens
    ):
        nv = _norm_metric_key(k, v)
        if nv is None:
            continue
        name, val = nv
        if name not in out:
            out[name] = val
    return out


def _extract_coupled_metrics(row: Any) -> dict[str, float]:
    """Extract coupled-barrel metrics, preferring coupled/coupon_metrics sections.

    Sections named old/fixed/reference/legacy are never used as fallback.
    """
    if not isinstance(row, dict):
        return {}
    merged: dict[str, float] = {}
    preferred_dicts: list[Any] = []
    for _p, k, v in _collect_kv(
        row,
        lambda key: key in ("coupled", "coupled_metrics", "coupled_result", "coupled_view", "barrel_coupled", "coupled_model"),
        max_depth=5,
        skip_key_tokens=("old", "fixed", "reference", "legacy"),
    ):
        if not isinstance(v, dict):
            continue
        cm = v.get("coupon_metrics")
        if isinstance(cm, dict):
            for name, val in _interp_metrics(cm, COUPLED_KEYS, max_depth=2).items():
                merged.setdefault(name, val)
        else:
            preferred_dicts.append(v)
    for node in preferred_dicts:
        for name, val in _interp_metrics(node, COUPLED_KEYS, max_depth=2).items():
            merged.setdefault(name, val)
    if merged:
        return merged
    # direct row-level metrics, pruning old/fixed/reference/legacy subtrees
    direct = _interp_metrics(row, COUPLED_KEYS, max_depth=2)
    # also allow a direct "metrics"/"coupon_metrics" container
    for _p, k, v in _collect_kv(
        row,
        lambda key: key in ("metrics", "coupon_metrics", "result_metrics"),
        max_depth=1,
        skip_key_tokens=("old", "fixed", "reference", "legacy"),
    ):
        if isinstance(v, dict):
            for name, val in _interp_metrics(v, COUPLED_KEYS, max_depth=2).items():
                direct.setdefault(name, val)
    return direct


def _find_record_list(
    obj: Any,
    preferred: tuple[str, ...],
    max_depth: int = 2,
) -> tuple[str | None, list[Any] | None]:
    pref = {p.lower() for p in preferred}
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).lower() in pref and isinstance(v, list) and v and isinstance(v[0], dict):
                return str(k), v
    for p, k, v in _collect_kv(obj, lambda key: key in pref, max_depth=max_depth):
        if isinstance(v, list) and v and isinstance(v[0], dict):
            return p, v
    return None, None


_METRIC_ROW_KEYS = {
    "tag",
    "level_coupon_id",
    "coupon_id",
    "label",
    "name",
    "layout",
    "id",
    "status",
    "converged",
    "verified",
    "mesh_size_mm",
    "mesh_size_m",
    "arc_max_deg",
    "mesh_nodes",
    "mesh_elements",
    "sharing_factor",
    "geometry_factor_total",
    "geometry_factor_sheet",
    "r_total_eff_ohm",
    "r_sheet_eff_ohm",
    "r_total_eff_mohm",
    "r_sheet_eff_mohm",
    "k_geom_total",
    "k_geom_sheet",
    "via_current_max_over_mean",
    "kcl_via_residual_rel",
    "elapsed_s",
}


def _row_summary(row: dict[str, Any]) -> dict[str, Any]:
    vals = _collect_kv(row, lambda key: key in _METRIC_ROW_KEYS, max_depth=2)
    picked: dict[str, Any] = {}
    for _p, k, v in vals:
        if k in ("tag", "level_coupon_id", "coupon_id", "label", "name", "layout", "id", "status") and isinstance(
            v, str
        ):
            picked.setdefault(k, v[:80])
        elif k in ("converged", "verified"):
            b = _to_bool(v)
            if b is not None:
                picked.setdefault(k, b)
        elif k in ("mesh_nodes", "mesh_elements") and _is_number(v):
            picked.setdefault(k, int(v))
        elif k == "mesh_size_m" and _is_number(v):
            picked.setdefault("mesh_size_mm", float(v) * 1e3)
        elif k == "arc_max_deg" and _is_number(v):
            picked.setdefault(k, float(v))
        elif k == "r_total_eff_mohm" and _is_number(v):
            picked.setdefault("r_total_eff_ohm", float(v) * 1e-3)
        elif k == "r_sheet_eff_mohm" and _is_number(v):
            picked.setdefault("r_sheet_eff_ohm", float(v) * 1e-3)
        elif k in ("mesh_size_mm", "sharing_factor", "geometry_factor_total", "geometry_factor_sheet",
                   "r_total_eff_ohm", "r_sheet_eff_ohm", "via_current_max_over_mean",
                   "kcl_via_residual_rel", "elapsed_s", "k_geom_total", "k_geom_sheet") and _is_number(v):
            picked.setdefault(k, float(v))
    # aliases
    for alias, target in (("k_geom_total", "geometry_factor_total"), ("k_geom_sheet", "geometry_factor_sheet")):
        if target not in picked and alias in picked:
            picked[target] = picked[alias]
    ident = None
    for key in ("tag", "level_coupon_id", "coupon_id", "label", "name", "layout", "id"):
        if picked.get(key):
            ident = str(picked[key])
            break
    status = picked.get("status")
    verified = picked.get("verified")
    out = {
        "id": ident,
        "status": status,
        "verified": verified,
        "converged": picked.get("converged"),
        "metrics": {
            k: v
            for k, v in picked.items()
            if k
            not in (
                "tag",
                "level_coupon_id",
                "coupon_id",
                "label",
                "name",
                "layout",
                "id",
                "status",
                "verified",
                "converged",
            )
        },
    }
    return out


def _range(values: list[float]) -> list[float] | None:
    vals = [float(v) for v in values if _is_number(v)]
    if not vals:
        return None
    return [min(vals), max(vals)]


# ---------------------------------------------------------------------------
# per-kind assessors
# ---------------------------------------------------------------------------


def _maxwell_frequency_rows(obj: Any) -> list[dict[str, Any]]:
    """Extract per-frequency result rows from Maxwell result files (if present)."""
    if not isinstance(obj, dict):
        return []
    for key in ("results", "frequency_results", "results_by_frequency"):
        lst = obj.get(key)
        if not isinstance(lst, list):
            continue
        rows: list[dict[str, Any]] = []
        for item in lst:
            if not isinstance(item, dict) or not _is_number(item.get("frequency_hz")):
                continue
            r_ac = None
            for rk in ("r_ac_total_ohm", "r_ac_ohm", "rac_ohm", "r_ac", "r_ac_mohm"):
                if _is_number(item.get(rk)):
                    r_ac = float(item[rk]) * (1e-3 if rk.endswith("mohm") else 1.0)
                    break
            r_dc = None
            for rk in ("r_dc_uniform_total_ohm", "r_dc_total_ohm", "r_dc_ohm", "rdc_ohm"):
                if _is_number(item.get(rk)):
                    r_dc = float(item[rk])
                    break
            ratio = None
            for rk in ("r_ac_over_r_dc_total", "r_ac_over_r_dc", "rac_rdc_ratio"):
                if _is_number(item.get(rk)):
                    ratio = float(item[rk])
                    break
            err = None
            for ek in (
                "error_vs_matching_analytic_pct",
                "error_vs_analytic_pct",
                "deviation_pct",
                "relative_error_pct",
            ):
                if _is_number(item.get(ek)):
                    err = float(item[ek])
                    break
            if r_ac is None and r_dc is None:
                continue
            row: dict[str, Any] = {"frequency_hz": float(item["frequency_hz"])}
            if r_ac is not None:
                row["r_ac_ohm"] = r_ac
            if r_dc is not None:
                row["r_dc_ohm"] = r_dc
            if ratio is not None:
                row["r_ac_over_r_dc"] = ratio
            if err is not None:
                row["error_vs_analytic_pct"] = err
            rows.append(row)
        if rows:
            return rows
    return []


def _looks_like_maxwell_case_list(items: list[Any]) -> bool:
    indicators = {
        "status",
        "result_status",
        "verification_status",
        "solved",
        "is_solved",
        "solve_executed",
        "live_solve_executed",
        "verified",
        "verified_live",
        "model",
        "model_name",
        "case_id",
        "run_id",
        "cases",
    }
    for item in items[:5]:
        if isinstance(item, dict) and any(str(k).lower() in indicators for k in item.keys()):
            return True
    return False


def _assess_maxwell_single(obj: Any) -> dict[str, Any]:
    texts, pos_status, neg_status = _status_summary(obj, max_dict_depth=1)
    solved_flags, pos_flags, neg_flags = _flag_summary(obj, SOLVED_FLAG_KEYS, max_dict_depth=1)
    ver_flags, pos_ver, neg_ver = _flag_summary(obj, VERIFIED_FLAG_KEYS, max_dict_depth=1)
    failures = _failure_notes(obj, max_dict_depth=1)
    freq_rows = _maxwell_frequency_rows(obj)
    rac_hits = _extract_resistances(obj, "ac")
    rdc_hits = _extract_resistances(obj, "dc")
    rac = rac_hits[0]["ohm"] if rac_hits else None
    rdc = rdc_hits[0]["ohm"] if rdc_hits else None
    freqs = _extract_frequencies(obj)
    ratio = _extract_named_scalar(
        obj, ("r_ac_over_r_dc", "ac_dc_ratio", "rac_rdc_ratio", "r_ac_r_dc_ratio")
    )
    if freq_rows:
        freqs = sorted({row["frequency_hz"] for row in freq_rows})
        ac_rows = [r for r in freq_rows if _is_number(r.get("r_ac_ohm")) and r["frequency_hz"] > 0]
        if ac_rows:
            rac = ac_rows[0]["r_ac_ohm"]
            ratio = ac_rows[0].get("r_ac_over_r_dc", ratio)
        dc_rows = [r for r in freq_rows if _is_number(r.get("r_dc_ohm"))]
        if dc_rows and rdc is None:
            rdc = dc_rows[0]["r_dc_ohm"]
    if ratio is None and rac is not None and rdc is not None and rdc > 0:
        ratio = rac / rdc
    analytical = _extract_section(
        obj, ("analytic", "dowell", "comparison", "reference", "deviation", "rel_error", "error_pct")
    )
    if freq_rows:
        errs = [r["error_vs_analytic_pct"] for r in freq_rows if _is_number(r.get("error_vs_analytic_pct"))]
        if errs:
            analytical.setdefault("max_error_vs_analytic_pct", max(errs))
            # keep the table compact but informative
            extra = {k: v for k, v in analytical.items() if k != "max_error_vs_analytic_pct"}
            trimmed = dict(list(extra.items())[: 11])
            trimmed["max_error_vs_analytic_pct"] = max(errs)
            analytical = trimmed
    cleanup_ok, cleanup = _extract_cleanup(obj)
    model, model_info = _extract_model(obj)
    reasons: list[str] = []
    if neg_status:
        reasons.append("状态未通过: " + ", ".join(texts[:3]))
    if neg_flags:
        reasons.append("solved 标志为 false: " + ", ".join(neg_flags))
    if neg_ver:
        reasons.append("verified 标志为 false: " + ", ".join(neg_ver))
    if not pos_flags:
        reasons.append("缺少明确 solved/is_solved=true 证据")
    if failures:
        reasons.append("失败/错误字段: " + "; ".join(failures[:3]))
    if rac is None or rac <= 0:
        reasons.append("缺少有效 R_ac")
    if cleanup_ok is False:
        reasons.append("清理信息未正常结束/存在清理错误")
    verified = not reasons
    solved = True if (pos_flags and not neg_flags) else (False if neg_flags else None)
    metrics: dict[str, Any] = {
        "model": model,
        "model_info": model_info or None,
        "tier": obj.get("source_tier") if isinstance(obj, dict) and isinstance(obj.get("source_tier"), str) else None,
        "hardware_release_status": obj.get("hardware_release_status")
        if isinstance(obj, dict) and isinstance(obj.get("hardware_release_status"), str)
        else None,
        "frequencies_hz": freqs or None,
        "r_ac_ohm": rac,
        "r_dc_ohm": rdc,
        "r_ac_over_r_dc": ratio,
        "r_ac_by_frequency": freq_rows or None,
        "analytical": analytical or None,
        "solved": solved,
        "solved_flags": solved_flags or None,
        "verified_flags": ver_flags or None,
        "cleanup_ok": cleanup_ok,
        "cleanup": cleanup or None,
        "status_texts": texts or None,
        "r_ac_sources": [h["key"] for h in rac_hits[:3]] or None,
        "r_dc_sources": [h["key"] for h in rdc_hits[:3]] or None,
    }
    if len({round(h["ohm"], 15) for h in rac_hits}) > 1:
        metrics["r_ac_values_ohm"] = [h["ohm"] for h in rac_hits[:8]]
    if len({round(h["ohm"], 15) for h in rdc_hits}) > 1:
        metrics["r_dc_values_ohm"] = [h["ohm"] for h in rdc_hits[:8]]
    notes = list(reasons)
    if cleanup_ok is None:
        notes.append("未记录清理信息")
    for n in _context_notes(obj, max_items=2):
        if n not in notes:
            notes.append(n)
    if isinstance(obj, dict):
        metrics["cleanup_record"] = _cleanup_record(obj)
        metrics["timestamps"] = _timestamps_section(obj, 2)
        if obj.get("record_type") == "auxiliary_crosscheck_comparison":
            cc = _crosscheck_summary(obj)
            if cc:
                metrics["record_type"] = "auxiliary_crosscheck_comparison"
                metrics["crosscheck"] = cc
                info_note = (
                    "auxiliary_crosscheck_comparison (CROSSCHECK_COMPLETE): 辅助交叉核对记录，"
                    "不改变 Maxwell 主记录或校验判定；无 solved 标志故保持 UNVERIFIED"
                )
                if info_note not in notes:
                    notes.insert(0, info_note)
                if cc.get("summary_note") and cc["summary_note"] not in notes:
                    notes.append(cc["summary_note"])
    return {"verified": verified, "reasons": reasons, "metrics": metrics, "notes": notes}


def _crosscheck_summary(obj: Any) -> dict[str, Any] | None:
    if not isinstance(obj, dict):
        return None
    ev = obj.get("evaluation") if isinstance(obj.get("evaluation"), dict) else {}
    comp = ev.get("comparison_5mm_vs_maxwell_block") if isinstance(ev.get("comparison_5mm_vs_maxwell_block"), dict) else {}
    rows: list[dict[str, Any]] = []
    for r in comp.get("rows") or []:
        if not isinstance(r, dict):
            continue
        rel = r.get("ratio_rel_diff")
        rows.append(
            {
                "frequency_hz": r.get("frequency_hz"),
                "femm_r_ac_over_r_dc": r.get("femm_r_ac_over_r_dc"),
                "maxwell_r_ac_over_r_dc": r.get("maxwell_r_ac_over_r_dc"),
                "ratio_rel_diff": rel,
                "ratio_rel_diff_pct": round(float(rel) * 100.0, 4) if _is_number(rel) else None,
                "femm_r_ac_ohm": r.get("femm_r_ac_ohm"),
                "maxwell_r_ac_ohm": r.get("maxwell_r_ac_ohm"),
                "within_5pct": r.get("within_5pct"),
                "within_8pct": r.get("within_8pct"),
            }
        )
    checks = ev.get("femm_validation_checks") if isinstance(ev.get("femm_validation_checks"), list) else []
    verdict = ev.get("verdict") if isinstance(ev.get("verdict"), dict) else {}
    verdict_compact = {
        k: verdict[k]
        for k in (
            "femm_2d_dc_anchor_ohm_w5_d20",
            "femm_2d_vs_maxwell_block_within_5pct_both",
            "femm_2d_vs_maxwell_block_within_8pct_both",
            "max_abs_ratio_rel_diff",
            "finite_width_2d_edge_effect_explanation_supported",
        )
        if k in verdict
    }
    interp = verdict.get("interpretation") if isinstance(verdict.get("interpretation"), str) else None
    out: dict[str, Any] = {
        "status": obj.get("status"),
        "record_type": obj.get("record_type"),
        "femm_validation_checks_total": len(checks),
        "femm_validation_all_passed": ev.get("femm_validation_all_passed"),
        "rows": rows[:6],
        "verdict": verdict_compact or None,
    }
    if interp:
        out["summary_note"] = interp[:200]
    return out or None


def _summarize_maxwell_file(data: Any, kind: str) -> tuple[str, dict[str, Any], list[str]]:
    if not isinstance(data, (dict, list)):
        return (
            STATUS_UNVERIFIED,
            {"json_type": type(data).__name__},
            ["顶层既不是对象也不是数组"],
        )
    cases: list[Any] | None = None
    case_key: str | None = None
    if isinstance(data, list):
        cases = data
        case_key = "[]"
    else:
        for key in ("cases", "runs", "models", "entries", "validations", "samples", "results"):
            v = data.get(key)
            if not isinstance(v, list) or not v or not isinstance(v[0], dict):
                continue
            if key == "results" and not _looks_like_maxwell_case_list(v):
                continue
            case_key, cases = key, v
            break
    if cases:
        assessed: list[dict[str, Any]] = []
        for i, c in enumerate(cases):
            if isinstance(c, dict):
                assessed.append(_assess_maxwell_single(c))
            else:
                assessed.append({"verified": False, "reasons": ["case 非对象"], "metrics": {}})
        n = len(assessed)
        nv = sum(1 for a in assessed if a["verified"])
        global_reasons: list[str] = []
        top_metrics: dict[str, Any] = {}
        if isinstance(data, dict):
            top = _assess_maxwell_single(data)
            # Only global blockers apply to the wrapper; per-case checks are above.
            _t, _ps, neg_status = _status_summary(data, max_dict_depth=1)
            _sf, _pf, neg_flags = _flag_summary(data, SOLVED_FLAG_KEYS, max_dict_depth=1)
            _vf, _pvf, neg_ver = _flag_summary(data, VERIFIED_FLAG_KEYS, max_dict_depth=1)
            failures = _failure_notes(data, max_dict_depth=1)
            cleanup_ok, cleanup = _extract_cleanup(data)
            if neg_status:
                global_reasons.append("汇总状态未通过: " + ", ".join(_t[:2]))
            if neg_flags:
                global_reasons.append("汇总 solved 标志为 false: " + ", ".join(neg_flags))
            if neg_ver:
                global_reasons.append("汇总 verified 标志为 false: " + ", ".join(neg_ver))
            if failures:
                global_reasons.append("汇总失败/错误字段: " + "; ".join(failures[:3]))
            if cleanup_ok is False:
                global_reasons.append("汇总清理信息显示未正常关闭")
            top_metrics = top["metrics"]
        else:
            cleanup_ok, cleanup = None, {}
        if nv < n:
            global_reasons.append(f"cases 未全部验证 ({nv}/{n})")
        verified = n > 0 and nv == n and not global_reasons
        case_rows = []
        for i, (c, a) in enumerate(zip(cases, assessed)):
            m = a["metrics"]
            case_rows.append(
                {
                    "index": i,
                    "model": m.get("model"),
                    "frequencies_hz": m.get("frequencies_hz"),
                    "r_ac_ohm": m.get("r_ac_ohm"),
                    "r_dc_ohm": m.get("r_dc_ohm"),
                    "r_ac_over_r_dc": m.get("r_ac_over_r_dc"),
                    "r_ac_by_frequency": m.get("r_ac_by_frequency"),
                    "analytical": m.get("analytical"),
                    "solved": m.get("solved"),
                    "cleanup_ok": m.get("cleanup_ok"),
                    "verified": a["verified"],
                    "reasons": a["reasons"][:2],
                }
            )
        top_solved = top_metrics.get("solved")
        if top_solved is None and n > 0:
            top_solved = True if nv == n else False
        metrics = {
            "model": top_metrics.get("model") or (case_rows[0]["model"] if case_rows else None),
            "frequencies_hz": top_metrics.get("frequencies_hz")
            or sorted({f for r in case_rows for f in (r.get("frequencies_hz") or [])})[:32]
            or None,
            "r_ac_ohm": top_metrics.get("r_ac_ohm"),
            "r_dc_ohm": top_metrics.get("r_dc_ohm"),
            "r_ac_over_r_dc": top_metrics.get("r_ac_over_r_dc"),
            "r_ac_by_frequency": top_metrics.get("r_ac_by_frequency"),
            "analytical": top_metrics.get("analytical"),
            "solved": top_solved,
            "tier": top_metrics.get("tier"),
            "hardware_release_status": top_metrics.get("hardware_release_status"),
            "cleanup_ok": cleanup_ok if isinstance(data, dict) else None,
            "cleanup": cleanup or None,
            "cases_total": n,
            "cases_verified": nv,
            "cases_key": case_key,
            "cases": case_rows[:30],
            "status_texts": top_metrics.get("status_texts"),
            "cleanup_record": _cleanup_record(data) if isinstance(data, dict) else None,
            "timestamps": _timestamps_section(data, 2) if isinstance(data, dict) else None,
        }
        notes = list(global_reasons)
        for r in case_rows:
            if not r["verified"]:
                notes.append(f"case[{r['index']}] 未验证: " + "; ".join(r["reasons"]))
        if cleanup_ok is None:
            notes.append("未记录清理(closed_cleanly/close_error)信息")
        for n_txt in _context_notes(data, max_items=2):
            if n_txt not in notes:
                notes.append(n_txt)
        return (STATUS_VERIFIED if verified else STATUS_UNVERIFIED), metrics, notes
    # single record
    a = _assess_maxwell_single(data)
    return (STATUS_VERIFIED if a["verified"] else STATUS_UNVERIFIED), a["metrics"], a["notes"]


def _assess_femm_n20_full(data: Any) -> tuple[str, dict[str, Any], list[str]]:
    if not isinstance(data, (dict, list)):
        return STATUS_UNVERIFIED, {"json_type": type(data).__name__}, ["顶层既不是对象也不是数组"]
    obj = data if isinstance(data, dict) else {}
    texts, pos_status, neg_status = _status_summary(obj, max_dict_depth=1)
    fail = _failure_notes(obj, max_dict_depth=1)
    verify_flag_keys = {
        "verified",
        "all_verified",
        "all_layouts_verified",
        "all_passed",
        "all_ok",
        "all_checks_passed",
    }
    complete_flag_keys = {"complete", "is_complete", "all_completed", "all_requested_layouts_completed"}
    flags_v, _pv, _nv = _flag_summary(obj, verify_flag_keys, max_dict_depth=1)
    flags_c, _pc, _nc = _flag_summary(obj, complete_flag_keys, max_dict_depth=1)
    flags = {**flags_v, **flags_c}
    pos_flags = [k for k, v in flags_v.items() if v]
    neg_flags = [k for k, v in flags.items() if not v]
    checks = obj.get("checks") if isinstance(obj, dict) else None
    checks_all_true = bool(
        isinstance(checks, dict)
        and checks
        and all(_to_bool(v) is True for v in checks.values())
    )
    list_key, rows = _find_record_list(
        obj if isinstance(obj, dict) else data,
        ("layouts", "results", "cases", "coupons", "runs", "rows", "items"),
    )
    row_summaries: list[dict[str, Any]] = []
    row_unverified: list[str] = []
    if rows:
        for i, row in enumerate(rows):
            if not isinstance(row, dict):
                row_unverified.append(f"row[{i}] 非对象")
                continue
            rs = _row_summary(row)
            rm = _extract_coupled_metrics(row)
            rs["metrics"] = rm or rs["metrics"]
            rtexts, rpos, rneg = _status_summary(row, max_dict_depth=1)
            rflags, rpf, rnf = _flag_summary(row, {"verified", "all_verified", "passed"}, max_dict_depth=1)
            row_fail = _failure_notes(row, max_dict_depth=1)
            explicit_flag = rs.get("verified")
            if explicit_flag is None:
                explicit_flag = rs.get("converged")
            row_negative = bool(rneg or row_fail or rnf or explicit_flag is False)
            row_positive = bool(rpos or rpf or explicit_flag is True)
            has_metrics = bool(rm or rs["metrics"])
            if row_negative:
                row_state: bool | None = False
                row_unverified.append(f"layout[{i}]({rs.get('id') or '?'}) 未验证/失败")
            elif row_positive and has_metrics:
                row_state = True
            else:
                row_state = None  # neutral: neither explicit pass nor explicit fail
            rs["verified"] = row_state
            row_summaries.append(rs)
    top_metrics: dict[str, float] = {}
    if obj:
        for k, v in obj.items():
            kl = str(k).lower()
            if kl in COUPLED_KEYS:
                nv = _norm_metric_key(kl, v)
                if nv is not None:
                    top_metrics.setdefault(nv[0], nv[1])
            elif kl in ("metrics", "summary", "coupled") and isinstance(v, dict):
                for name, val in _interp_metrics(v, COUPLED_KEYS, max_depth=2).items():
                    top_metrics.setdefault(name, val)
    n_layouts_scalar = None
    if obj:
        for key in ("n_layouts", "n_cases", "layout_count", "n_coupons", "n_completed"):
            if _is_number(obj.get(key)):
                n_layouts_scalar = int(obj[key])
                break
    n_layouts = len(row_summaries) if row_summaries else n_layouts_scalar
    ranges: dict[str, Any] = {}
    for metric in (
        "sharing_factor",
        "geometry_factor_total",
        "geometry_factor_sheet",
        "r_total_eff_ohm",
        "r_sheet_eff_ohm",
        "p_total_w",
    ):
        vals = [r["metrics"][metric] for r in row_summaries if _is_number(r["metrics"].get(metric))]
        if not vals and _is_number(top_metrics.get(metric)):
            vals = [top_metrics[metric]]
        rng = _range(vals)
        if rng is not None:
            ranges[metric + "_range"] = rng
    positive = (
        pos_status
        or bool(pos_flags)
        or checks_all_true
        or (bool(row_summaries) and all(r.get("verified") is True for r in row_summaries))
    )
    negative = neg_status or neg_flags or bool(fail) or bool(row_unverified)
    reasons: list[str] = []
    if neg_status:
        reasons.append("状态为未验证/未完成: " + ", ".join(texts[:3]))
    if neg_flags:
        reasons.append("标志为 false: " + ", ".join(neg_flags))
    if fail:
        reasons.append("失败/错误字段: " + "; ".join(fail[:3]))
    if row_unverified:
        reasons.append("部分布局未验证: " + "; ".join(row_unverified[:4]))
    if not positive:
        reasons.append("缺少 VERIFIED/PASSED 或 verified=true 证据")
    if n_layouts is not None and n_layouts <= 0:
        negative = True
        reasons.append("布局数为 0")
    if not ranges and not top_metrics and not row_summaries:
        reasons.append("未找到耦合指标")
    verified = positive and not negative and not reasons
    metrics: dict[str, Any] = {
        "n_layouts": n_layouts,
        "layouts_key": list_key,
        "verified": verified,
        "status_texts": texts or None,
        "flags": flags or None,
        "checks_all_true": checks_all_true if isinstance(checks, dict) else None,
        "top_level_metrics": top_metrics or None,
        **ranges,
        "rows_total": len(rows) if rows else (1 if row_summaries else 0),
        "rows_verified": sum(1 for r in row_summaries if r.get("verified") is True) if row_summaries else None,
        "rows_neutral": sum(1 for r in row_summaries if r.get("verified") is None) if row_summaries else None,
        "layouts": row_summaries[:MAX_EXTRA_ROWS] if row_summaries else None,
    }
    notes = list(reasons)
    for n in _context_notes(obj, max_items=2):
        if n not in notes:
            notes.append(n)
    if isinstance(obj, dict) and "limitations" in obj:
        lim = obj.get("limitations")
        if isinstance(lim, list) and lim and isinstance(lim[0], str):
            s = "限制: " + lim[0].replace("\n", " ")[:160]
            if s not in notes:
                notes.append(s)
    return (STATUS_VERIFIED if verified else STATUS_UNVERIFIED), metrics, notes


def _assess_femm_n20_layout(data: Any) -> tuple[str, dict[str, Any], list[str]]:
    if not isinstance(data, dict):
        return STATUS_UNVERIFIED, {"json_type": type(data).__name__}, ["顶层不是对象"]
    texts, pos_status, neg_status = _status_summary(data, max_dict_depth=1)
    flags, pos_flags, neg_flags = _flag_summary(
        data, {"verified", "is_verified", "solver_verified", "validated", "passed"}, max_dict_depth=1
    )
    fail = _failure_notes(data, max_dict_depth=1)
    model, model_info = _extract_model(data)
    cm = _extract_coupled_metrics(data)
    positive = pos_status or any(v is True for v in flags.values())
    negative = neg_status or any(v is False for v in flags.values()) or bool(fail)
    reasons: list[str] = []
    if neg_status:
        reasons.append("状态为未验证/失败: " + ", ".join(texts[:3]))
    if any(v is False for v in flags.values()):
        reasons.append("verified 标志为 false")
    if fail:
        reasons.append("失败/错误字段: " + "; ".join(fail[:3]))
    if not positive:
        reasons.append("缺少 VERIFIED/PASSED/verified=true 证据")
    if not cm:
        reasons.append("未找到耦合指标")
    verified = positive and not negative and bool(cm)
    metrics = {
        "model": model,
        "model_info": model_info or None,
        "coupon_id": model,
        "status_texts": texts or None,
        "flags": flags or None,
        **cm,
    }
    notes = list(reasons) + [n for n in _context_notes(data, max_items=1) if n not in reasons]
    return (STATUS_VERIFIED if verified else STATUS_UNVERIFIED), metrics, notes


def _extract_relative_changes(obj: Any) -> dict[str, float]:
    """Collect |relative change| per metric without confusing metric values for changes."""
    out: dict[str, float] = {}
    change_keys = {
        "relative_change_fine_vs_coarse",
        "relative_change_two_finest",
        "relative_changes",
        "relative_differences",
        "relative_change",
    }
    for _p, k, v in _collect_kv(obj, lambda key: key in change_keys, max_depth=3):
        if not isinstance(v, dict):
            continue
        for mk, mv in v.items():
            mkl = str(mk).lower()
            label = f"{k}.{mkl}"
            if _is_number(mv):
                out.setdefault(label, abs(float(mv)))
                continue
            if not isinstance(mv, dict):
                continue
            val: float | None = None
            for cand in ("abs_relative_change", "relative_change"):
                if _is_number(mv.get(cand)):
                    val = abs(float(mv[cand]))
                    break
            if val is None:
                coarse, fine = mv.get("coarse"), mv.get("fine")
                if _is_number(coarse) and _is_number(fine) and float(coarse) != 0.0:
                    val = abs((float(fine) - float(coarse)) / float(coarse))
                elif _is_number(mv.get("abs_change")) and _is_number(coarse) and float(coarse) != 0.0:
                    val = abs(float(mv["abs_change"]) / float(coarse))
            if val is not None:
                out.setdefault(label, val)
    # explicit max_relative_change scalar(s)
    for _p, k, v in _collect_kv(obj, lambda key: key == "max_relative_change", max_depth=3):
        if _is_number(v):
            out.setdefault("max_relative_change", abs(float(v)))
    if not out:
        # generic fallback: keys that are literally relative-change fields
        for p, k, v in _collect_kv(
            obj,
            lambda key: (key == "relative_change" or key.endswith("abs_relative_change") or key.endswith("_relative_change")),
            max_depth=4,
        ):
            if _is_number(v) and "definition" not in p.lower():
                out.setdefault(p, abs(float(v)))
    return out


def _assess_n20_mesh(data: Any) -> tuple[str, dict[str, Any], list[str]]:
    if not isinstance(data, (dict, list)):
        return STATUS_UNVERIFIED, {"json_type": type(data).__name__}, ["顶层既不是对象也不是数组"]
    obj = data if isinstance(data, dict) else {}
    texts, pos_status, neg_status = _status_summary(obj, max_dict_depth=1)
    verify_flag_keys = {
        "verified",
        "mesh_converged",
        "converged",
        "mesh_refinement_effective",
        "within_tolerance",
        "all_within_tolerance",
        "all_levels_passed",
        "all_recorded_metrics_within_tolerance",
        "coupled_mesh_sensitive_pass",
        "all_requested_levels_verified",
    }
    complete_flag_keys = {"complete", "is_complete"}
    flags_v, _pv, _nv = _flag_summary(obj, verify_flag_keys, max_dict_depth=1)
    flags_c, _pc, _nc = _flag_summary(obj, complete_flag_keys, max_dict_depth=1)
    flags = {**flags_v, **flags_c}
    pos_flags = [k for k, v in flags_v.items() if v]
    neg_flags = [k for k, v in flags.items() if not v]
    # nested bool dicts: key_metrics_within_tolerance / refinement_check / pass metrics
    nested_bool_false: list[str] = []
    nested_bool_true: list[str] = []
    for section_key in (
        "key_metrics_within_tolerance",
        "pass_metrics_within_tolerance",
        "secondary_metrics_within_tolerance",
        "refinement_check",
        "checks",
    ):
        sec = obj.get(section_key) if isinstance(obj, dict) else None
        if isinstance(sec, dict):
            for k, v in sec.items():
                b = _to_bool(v)
                if b is True:
                    nested_bool_true.append(f"{section_key}.{k}")
                elif b is False:
                    nested_bool_false.append(f"{section_key}.{k}")
    fail = _failure_notes(obj, max_dict_depth=1)
    rel_change = _extract_relative_changes(obj)
    max_rel = max(rel_change.values(), default=None)
    tolerance = None
    if obj:
        for key in ("tolerance", "rel_tolerance", "relative_tolerance", "threshold"):
            if _is_number(obj.get(key)):
                tolerance = float(obj[key])
                break
    tol_exceeded = bool(max_rel is not None and tolerance is not None and max_rel > tolerance)
    list_key, rows = _find_record_list(
        obj if isinstance(obj, dict) else data,
        ("levels", "refinements", "runs", "cases", "results", "rows"),
    )
    row_summaries = [_row_summary(r) for r in rows[:MAX_EXTRA_ROWS]] if rows else []
    row_unverified: list[str] = []
    row_positive_count = 0
    if rows:
        for i, (row, rs) in enumerate(zip(rows[:MAX_EXTRA_ROWS], row_summaries)):
            st = rs.get("status")
            pol = _classify_status_text(st) if isinstance(st, str) else None
            conv = rs.get("verified")
            if conv is None:
                conv = rs.get("converged")
            row_fail = _failure_notes(row, max_dict_depth=1)
            if conv is False or pol == "negative" or row_fail:
                row_unverified.append(
                    f"level[{i}]({rs.get('id') or '?'})" + (" 未通过" if not row_fail else " 含错误字段")
                )
            elif conv is True or pol == "positive":
                row_positive_count += 1
    n_levels = len(rows) if rows else None
    if n_levels is None and obj:
        for key in ("n_levels", "n_refinements", "n_cases"):
            if _is_number(obj.get(key)):
                n_levels = int(obj[key])
                break
    if n_levels is None and row_summaries:
        n_levels = len(row_summaries)
    metric_vals: dict[str, float] = {}
    if rows:
        for metric in ("sharing_factor", "geometry_factor_total", "r_total_eff_ohm"):
            vals = [r["metrics"].get(metric) for r in row_summaries if _is_number(r["metrics"].get(metric))]
            if vals:
                metric_vals[metric + "_range"] = _range(vals)
    top_metrics = _extract_coupled_metrics(obj) if obj else {}
    rows_all_positive = bool(row_summaries) and row_positive_count == len(row_summaries) and not row_unverified
    positive = (
        pos_status
        or bool(pos_flags)
        or bool(nested_bool_true)
        or rows_all_positive
    )
    negative = neg_status or any(v is False for v in flags.values()) or bool(nested_bool_false) or bool(fail) or bool(row_unverified) or tol_exceeded
    reasons: list[str] = []
    if neg_status:
        reasons.append("状态为未验证/未通过: " + ", ".join(texts[:3]))
    if neg_flags:
        reasons.append("标志为 false: " + ", ".join(neg_flags))
    if nested_bool_false:
        reasons.append("子检查为 false: " + ", ".join(nested_bool_false[:4]))
    if fail:
        reasons.append("失败/错误字段: " + "; ".join(fail[:3]))
    if row_unverified:
        reasons.append("网格层级未通过: " + ", ".join(row_unverified[:4]))
    if tol_exceeded:
        reasons.append(f"最大相对变化 {max_rel:.3g} > 容差 {tolerance:.3g}")
    if not positive:
        reasons.append("缺少 VERIFIED/PASSED/converged=true 证据")
    verified = positive and not negative and not reasons
    cleanup_info = None
    cleanup_ok: bool | None = None
    if isinstance(obj, dict) and isinstance(obj.get("cleanup"), dict):
        cleanup_info = _compact(obj["cleanup"], max_list=8, max_str=140)
        cobj = obj["cleanup"]
        c_errors = cobj.get("errors")
        if isinstance(c_errors, (list, tuple, dict, str)) and len(c_errors) > 0:
            cleanup_ok = False
        elif _to_bool(cobj.get("removed")) is True and _to_bool(cobj.get("tmp_dir_removed")) is True:
            cleanup_ok = True
        elif _to_bool(cobj.get("completed")) is True:
            cleanup_ok = True
    metrics: dict[str, Any] = {
        "n_levels": n_levels,
        "levels_key": list_key,
        "verified": verified,
        "mesh_converged": _flag_value(flags, "mesh_converged", "converged", "verified"),
        "mesh_refinement_effective": _flag_value(flags, "mesh_refinement_effective"),
        "tolerance": tolerance,
        "max_relative_change": max_rel,
        "relative_changes": rel_change or None,
        "within_tolerance_ok": (not nested_bool_false) if (nested_bool_true or nested_bool_false) else None,
        "status_texts": texts or None,
        "flags": flags or None,
        "cleanup_ok": cleanup_ok,
        "cleanup": cleanup_info,
        **{k: v for k, v in metric_vals.items()},
        "top_level_metrics": top_metrics or None,
        "levels": row_summaries[:MAX_EXTRA_ROWS] if row_summaries else None,
    }
    notes = list(reasons)
    if cleanup_ok is False:
        notes.append("清理信息含错误/未完成")
    for n in _context_notes(obj, max_items=2):
        if n not in notes:
            notes.append(n)
    return (STATUS_VERIFIED if verified else STATUS_UNVERIFIED), metrics, notes


def _flag_value(flags: dict[str, bool], *names: str) -> bool | None:
    for name in names:
        for key, val in flags.items():
            if key.split(".")[-1].lower() == name:
                return val
    return None


def _ac_probe_cases(data: dict[str, Any]) -> list[dict[str, Any]]:
    """Summarise per-frequency cases with impedance.re_ohm (time-harmonic probes)."""
    cases = data.get("cases")
    if not isinstance(cases, list):
        return []
    rows: list[dict[str, Any]] = []
    for c in cases:
        if not isinstance(c, dict):
            continue
        f = c.get("frequency_hz") if _is_number(c.get("frequency_hz")) else c.get("frequency")
        if not _is_number(f) and not isinstance(f, (int, float)):
            f = c.get("frequency")
        freq = float(f) if _is_number(f) else None
        imp = c.get("impedance") if isinstance(c.get("impedance"), dict) else {}
        r_val = None
        for key in ("re_ohm", "r_ohm", "r_ac_ohm", "resistance_ohm", "r_dc_ohm"):
            if _is_number(imp.get(key)):
                r_val = float(imp[key])
                break
        if r_val is None:
            for key in ("r_ac_ohm", "r_ohm", "re_ohm", "resistance_ohm", "r_dc_ohm"):
                if _is_number(c.get(key)):
                    r_val = float(c[key])
                    break
        if r_val is None:
            continue
        row: dict[str, Any] = {
            "case_id": c.get("case_id") or c.get("label") or c.get("tag") or c.get("name"),
            "frequency_hz": freq,
            "r_ohm": r_val,
        }
        if _is_number(imp.get("im_ohm")):
            row["x_ohm"] = float(imp["im_ohm"])
        if _is_number(imp.get("phase_deg")):
            row["phase_deg"] = float(imp["phase_deg"])
        losses = c.get("losses") if isinstance(c.get("losses"), dict) else {}
        for lk in ("resistive_loss_block_integral_w", "total_loss_block_integral_w"):
            if _is_number(losses.get(lk)):
                row[lk] = float(losses[lk])
        checks = c.get("checks") if isinstance(c.get("checks"), dict) else None
        if checks:
            bools = [b for b in (_to_bool(v) for v in checks.values()) if b is not None]
            if bools:
                row["checks_all_true"] = all(bools)
        rows.append(row)
    return rows


def _assess_femm_ac(data: Any) -> tuple[str, dict[str, Any], list[str]]:
    if not isinstance(data, dict):
        return STATUS_UNVERIFIED, {"json_type": type(data).__name__}, ["顶层不是对象"]
    texts, pos_status, neg_status = _status_summary(data, max_dict_depth=1)
    flags, _pf, neg_flags = _flag_summary(data, VERIFIED_FLAG_KEYS, max_dict_depth=1)
    fail = _failure_notes(data, max_dict_depth=1)
    freqs = _extract_frequencies(data)
    case_rows = _ac_probe_cases(data)
    case_ac = [(r["frequency_hz"], r["r_ohm"]) for r in case_rows if r["frequency_hz"] and r["frequency_hz"] > 0]
    case_dc = [r["r_ohm"] for r in case_rows if r["frequency_hz"] == 0.0]
    rac_hits = _extract_resistances(data, "ac")
    rdc_hits = _extract_resistances(data, "dc")
    rac = rac_hits[0]["ohm"] if rac_hits else None
    rdc = rdc_hits[0]["ohm"] if rdc_hits else None
    r_dc_source = None
    if case_dc:
        rdc = case_dc[0]
        r_dc_source = "case_0hz"
    elif rdc is not None:
        r_dc_source = rdc_hits[0]["key"]
    if case_ac:
        rac = case_ac[0][1]
        freqs = sorted({r["frequency_hz"] for r in case_rows if r["frequency_hz"] is not None})
    elif rdc is None:
        analytic_dc = _extract_named_scalar(data, ("r_dc_analytic_ohm",))
        if analytic_dc is not None:
            rdc = analytic_dc
            r_dc_source = "r_dc_analytic_ohm"
    ratio = _extract_named_scalar(
        data, ("r_ac_over_r_dc", "ac_dc_ratio", "rac_rdc_ratio", "r_ac_r_dc_ratio")
    )
    if ratio is None and rac is not None and rdc is not None and rdc > 0:
        ratio = rac / rdc
    named = _collect_named_metrics(
        data,
        (
            "p_ac_w",
            "p_total_w",
            "p_cu_w",
            "ac_loss_w",
            "p_sheet_w",
            "p_barrel_w",
            "k_ac",
            "k_ac_sheet",
            "dowell_factor",
            "mesh_nodes",
            "mesh_elements",
            "fine_nodes",
            "fine_elements",
            "coarse_nodes",
            "coarse_elements",
        ),
    )
    analytical = _extract_section(
        data, ("analytic", "dowell", "comparison", "reference", "deviation", "rel_error", "error_pct")
    )
    model, model_info = _extract_model(data)
    solver_name = None
    if isinstance(data.get("solver"), dict) and isinstance(data["solver"].get("name"), str):
        solver_name = data["solver"]["name"]
    elif isinstance(data.get("solver"), str):
        solver_name = data["solver"]
    solver_version = None
    if isinstance(data.get("solver"), dict) and isinstance(data["solver"].get("pyfemm_version"), str):
        solver_version = data["solver"]["pyfemm_version"]
    elif isinstance(data.get("solver_version"), str):
        solver_version = data["solver_version"]
    tier = data.get("tier") if isinstance(data.get("tier"), str) else None
    if tier is None and isinstance(data.get("solver"), dict) and isinstance(data["solver"].get("tier_tag"), str):
        tier = data["solver"]["tier_tag"]
    physics_parts: list[str] = []
    for key in ("physics", "scope"):
        if isinstance(data.get(key), str):
            physics_parts.append(data[key])
    if isinstance(data.get("solver"), dict) and isinstance(data["solver"].get("model_scope"), str):
        physics_parts.append(data["solver"]["model_scope"])
    if isinstance(data.get("kind"), str):
        physics_parts.append(data["kind"])
    physics = " | ".join(physics_parts)[:240] if physics_parts else None
    # gating validation checks (list of {name, gating, passed, ...} or dict of bools)
    check_failed: list[str] = []
    check_failed_nongating: list[str] = []
    checks_total = 0
    vchecks = data.get("validation_checks")
    if isinstance(vchecks, list):
        for item in vchecks:
            if not isinstance(item, dict):
                continue
            b = _to_bool(item.get("passed"))
            if b is None:
                continue
            checks_total += 1
            if b is False:
                name = str(item.get("name") or "check")
                if item.get("gating") is False:
                    check_failed_nongating.append(name)
                else:
                    check_failed.append(name)
    elif isinstance(vchecks, dict):
        for k, v in vchecks.items():
            b = _to_bool(v)
            if b is None:
                continue
            checks_total += 1
            if b is False:
                check_failed.append(str(k))
    case_checks_failed = [
        str(r.get("case_id") or r.get("frequency_hz"))
        for r in case_rows
        if r.get("checks_all_true") is False
    ]
    cleanup_ok, cleanup = _extract_cleanup(data)
    if cleanup_ok is None and isinstance(data.get("raw_artifacts"), dict):
        ra = data["raw_artifacts"]
        if (
            _to_bool(ra.get("all_deleted")) is True
            or _to_bool(ra.get("removed")) is True
            or _to_bool(ra.get("temp_dir_exists_after_cleanup")) is False
        ):
            cleanup_ok = True
    result_present = any(v is not None for v in (rac, ratio)) or bool(case_rows) or any(
        k in named for k in ("p_ac_w", "p_total_w", "p_cu_w", "ac_loss_w", "k_ac", "k_ac_sheet", "dowell_factor")
    )
    positive = pos_status or any(v is True for v in flags.values())
    negative = (
        neg_status
        or any(v is False for v in flags.values())
        or bool(fail)
        or bool(check_failed)
        or bool(case_checks_failed)
    )
    reasons: list[str] = []
    if neg_status:
        reasons.append("状态为未验证/失败: " + ", ".join(texts[:3]))
    if any(v is False for v in flags.values()):
        reasons.append("verified 标志为 false")
    if fail:
        reasons.append("失败/错误字段: " + "; ".join(fail[:3]))
    if check_failed:
        reasons.append("门控校验未通过: " + ", ".join(check_failed[:4]))
    if case_checks_failed:
        reasons.append("case 校验未通过: " + ", ".join(case_checks_failed[:4]))
    if not positive:
        reasons.append("缺少 VERIFIED/PASSED/verified=true 证据")
    if not result_present:
        reasons.append("未找到 AC 结果指标 (R_ac/比值/AC 损耗)")
    physics_l = (physics or "").lower()
    if ("dc conduction" in physics_l or "0 hz" in physics_l or "dc only" in physics_l) and not any(
        f > 0 for f in freqs
    ):
        negative = True
        reasons.append("物理范围显示仅 DC/0 Hz，与 AC 探针不符")
    verified = positive and not negative and not reasons
    r_ac_by_frequency: list[dict[str, Any]] = []
    _seen_freqs: set[float] = set()
    for f, r in case_ac:
        if f in _seen_freqs:
            continue
        _seen_freqs.add(f)
        r_ac_by_frequency.append({"frequency_hz": f, "r_ohm": r})
    r_ac_by_frequency = r_ac_by_frequency or None
    metrics: dict[str, Any] = {
        "model": model,
        "model_info": model_info or None,
        "frequencies_hz": freqs or None,
        "ac_frequencies_hz": sorted({f for f, _ in case_ac}) or None,
        "r_ac_ohm": rac,
        "r_dc_ohm": rdc,
        "r_dc_source": r_dc_source,
        "r_ac_over_r_dc": ratio,
        "r_ac_by_frequency": r_ac_by_frequency,
        "cases": case_rows[:20] or None,
        "metrics": named or None,
        "analytical": analytical or None,
        "verified_flags": flags or None,
        "status_texts": texts or None,
        "validation_checks_total": checks_total or None,
        "validation_checks_failed": check_failed or None,
        "validation_checks_failed_nongating": check_failed_nongating or None,
        "cleanup_ok": cleanup_ok,
        "cleanup": cleanup or None,
        "physics": physics,
        "tier": tier,
        "solver": solver_name,
        "solver_version": solver_version,
    }
    if len({round(h["ohm"], 15) for h in rac_hits}) > 1:
        metrics["r_ac_values_ohm"] = [h["ohm"] for h in rac_hits[:8]]
    subkind = None
    if data.get("probe_id") == "femm_ac_magnetics_probe":
        subkind = "ac_magnetics_probe"
    elif data.get("scan_id") == "femm_ac_foil_scan_v014":
        subkind = "foil_scan_v014"
    if subkind:
        metrics["subkind"] = subkind
    if subkind == "foil_scan_v014":
        kr = _foil_scan_key_results(data)
        if kr:
            metrics["key_results"] = kr
    metrics["cleanup_record"] = _cleanup_record(data)
    metrics["timestamps"] = _timestamps_section(data, 3)
    lim = _limitations_list(data)
    if lim:
        metrics["limitations"] = lim
    notes = list(reasons)
    if check_failed_nongating:
        notes.append("非门控校验未通过(仅记录): " + ", ".join(check_failed_nongating[:3]))
    if cleanup_ok is False:
        notes.append("清理信息异常")
    for n in _context_notes(data, max_items=2):
        if n not in notes:
            notes.append(n)
    return (STATUS_VERIFIED if verified else STATUS_UNVERIFIED), metrics, notes


def _float_range(d: Any) -> list[float] | None:
    if not isinstance(d, dict):
        return None
    if _is_number(d.get("min")) and _is_number(d.get("max")):
        return [float(d["min"]), float(d["max"])]
    return None


def _foil_scan_key_results(data: dict[str, Any]) -> dict[str, Any]:
    s = data.get("summary") if isinstance(data.get("summary"), dict) else {}
    ratio = s.get("r_ac_over_r_dc") if isinstance(s.get("r_ac_over_r_dc"), dict) else {}
    byf = ratio.get("by_frequency_khz") if isinstance(ratio.get("by_frequency_khz"), dict) else {}
    trends = s.get("trends") if isinstance(s.get("trends"), dict) else {}
    width = trends.get("width_ordering") if isinstance(trends.get("width_ordering"), dict) else {}
    freqm = trends.get("frequency_monotonic") if isinstance(trends.get("frequency_monotonic"), dict) else {}
    base = s.get("baseline_v013_overlap") if isinstance(s.get("baseline_v013_overlap"), dict) else {}
    pairs_checked = width.get("pairs_checked") if _is_number(width.get("pairs_checked")) else None
    pairs_ordered = width.get("pairs_ordered") if _is_number(width.get("pairs_ordered")) else None
    wider_higher = (
        int(pairs_checked) - int(pairs_ordered)
        if pairs_checked is not None and pairs_ordered is not None
        else None
    )
    out: dict[str, Any] = {
        "cases_recorded": s.get("cases_recorded"),
        "cases_solved": s.get("cases_solved"),
        "cases_passed_checks": s.get("cases_passed_checks"),
        "r_ac_over_r_dc_range": _float_range(ratio.get("overall")),
        "r_ac_over_r_dc_range_by_frequency_khz": {
            "100": _float_range(byf.get("100")),
            "400": _float_range(byf.get("400")),
        },
        "width_trend": {
            "pairs_checked": pairs_checked,
            "narrower_higher_pairs": pairs_ordered,
            "wider_higher_pairs": wider_higher,
            "preregistered_hypothesis_all_ok": width.get("all_ok"),
            "preregistered_hypothesis": width.get("pre_registered_hypothesis"),
        },
        "frequency_monotonic": {
            "pairs_checked": freqm.get("pairs_checked"),
            "pairs_satisfied": freqm.get("pairs_satisfied"),
            "all_ok": freqm.get("all_ok"),
        },
        "baseline_v013_overlap_max_abs_rel_diff": base.get("max_abs_rel_diff"),
        "mesh": s.get("mesh"),
    }
    return {k: v for k, v in out.items() if v is not None}


def _assess_plecs_live(data: Any) -> tuple[str, dict[str, Any], list[str]]:
    if not isinstance(data, dict):
        return STATUS_UNVERIFIED, {"json_type": type(data).__name__}, ["顶层不是对象"]
    texts, pos_status, neg_status = _status_summary(data, max_dict_depth=1)
    exec_flags, exec_pos, exec_neg = _flag_summary(data, PLECS_EXEC_FLAG_KEYS, max_dict_depth=1)
    ver_flags, ver_pos, ver_neg = _flag_summary(data, PLECS_VERIFIED_KEYS, max_dict_depth=1)
    fail = _failure_notes(data, max_dict_depth=1)
    model, model_info = _extract_model(data)
    stop_time = _extract_named_scalar(
        data, ("stop_time_s", "stop_time", "t_end_s", "t_stop_s", "simulation_time_s", "duration_s")
    )
    version = None
    for key in ("version", "plecs_version", "solver_version", "software_version"):
        if isinstance(data.get(key), (str, int, float)) and not isinstance(data.get(key), bool):
            version = str(data[key])
            break
    named = _collect_named_metrics(
        data,
        (
            "p_out_w",
            "p_in_w",
            "p_loss_w",
            "efficiency",
            "efficiency_pct",
            "v_out_v",
            "v_in_v",
            "i_out_a",
            "i_in_a",
            "fsw_hz",
            "v_out_mean_v",
            "i_out_mean_a",
            "elapsed_s",
            "elapsed_wall_s",
            "duration_s",
            "step_count",
            "points",
        ),
    )
    counts: dict[str, int] = {}
    if isinstance(data, dict):
        for key in ("waveforms", "signals", "outputs", "results", "traces", "checks"):
            v = data.get(key)
            if isinstance(v, (list, dict)):
                counts[key] = len(v)
    positive_exec = any(v is True for v in exec_flags.values())
    positive = positive_exec and (pos_status or any(v is True for v in ver_flags.values()))
    negative = (
        neg_status
        or any(v is False for v in exec_flags.values())
        or any(v is False for v in ver_flags.values())
        or bool(fail)
    )
    reasons: list[str] = []
    if not positive_exec:
        reasons.append("未发现 live_simulation_executed/simulation_executed=true 证据")
    if neg_status:
        reasons.append("状态为未验证/失败: " + ", ".join(texts[:3]))
    if any(v is False for v in exec_flags.values()):
        reasons.append("执行标志为 false: " + ", ".join(exec_neg))
    if any(v is False for v in ver_flags.values()):
        reasons.append("verified 标志为 false: " + ", ".join(ver_neg))
    if fail:
        reasons.append("失败/错误字段: " + "; ".join(fail[:3]))
    if positive_exec and not pos_status and not any(v is True for v in ver_flags.values()):
        reasons.append("已执行但状态/verified 未给出通过证据")
    verified = positive and not negative and not reasons
    metrics: dict[str, Any] = {
        "model": model,
        "model_info": model_info or None,
        "version": version,
        "stop_time_s": stop_time,
        "execution_flags": exec_flags or None,
        "verified_flags": ver_flags or None,
        "status_texts": texts or None,
        "simulated": positive_exec and not any(v is False for v in exec_flags.values()) if exec_flags else None,
        "counts": counts or None,
        "metrics": named or None,
        "cleanup_record": _cleanup_from_dict(data.get("cleanup")) or _cleanup_record(data),
        "timestamps": _timestamps_section(data, 2),
    }
    extra_context = [n for n in _context_notes(data, max_items=3)]
    notes = list(reasons)
    for n in extra_context:
        if n not in notes:
            notes.append(n)
    return (STATUS_VERIFIED if verified else STATUS_UNVERIFIED), metrics, notes


def _assess_plecs_live_attempt_summary(data: Any) -> tuple[str, dict[str, Any], list[str]]:
    """V0.1.5 PLECS live-attempt summary: real transport, failed bounded simulate."""
    if not isinstance(data, dict):
        return STATUS_UNVERIFIED, {"json_type": type(data).__name__}, ["顶层不是对象"]
    overall = data.get("overall") if isinstance(data.get("overall"), dict) else {}
    probe = data.get("transport_probe") if isinstance(data.get("transport_probe"), dict) else {}
    runs_in = data.get("runs") if isinstance(data.get("runs"), list) else []
    runs: list[dict[str, Any]] = []
    cleanup_files = 0
    cleanup_bytes = 0
    cleanup_ok = True
    cleanup_paths: list[str] = []
    errors: list[str] = []
    run_errors: list[str] = []
    if isinstance(overall.get("real_errors"), list):
        errors.extend(str(x) for x in overall["real_errors"] if isinstance(x, str))
    for r in runs_in:
        if not isinstance(r, dict):
            continue
        row: dict[str, Any] = {
            "file": r.get("file"),
            "run_id": r.get("run_id"),
            "generated_at": r.get("generated_at"),
            "status": r.get("status"),
            "block_code": r.get("block_code"),
            "error": r.get("error"),
            "live_simulation_executed": _to_bool(r.get("live_simulation_executed")),
            "simulation_result_received": _to_bool(r.get("simulation_result_received")),
            "solver_timeout_s": r.get("solver_timeout_s"),
            "sim_rpc_timeout_s": r.get("sim_rpc_timeout_s"),
            "source_unchanged": _to_bool(r.get("source_unchanged")),
        }
        if isinstance(r.get("simulation_window"), dict):
            sw = r["simulation_window"]
            row["simulation_window"] = {
                k: sw.get(k)
                for k in ("start_time_s", "time_span_s", "stop_time_s", "covers_full_model_header_window")
                if k in sw
            }
        cl = r.get("cleanup") if isinstance(r.get("cleanup"), dict) else {}
        cbytes = cl.get("deleted_total_bytes") if _is_number(cl.get("deleted_total_bytes")) else None
        cfiles = len(cl.get("deleted_files")) if isinstance(cl.get("deleted_files"), list) else None
        if cfiles is not None:
            cleanup_files += cfiles
        if cbytes is not None:
            cleanup_bytes += int(cbytes)
        if _to_bool(cl.get("deleted")) is False or (isinstance(cl.get("error"), str) and cl["error"].strip()):
            cleanup_ok = False
        if isinstance(r.get("error"), str) and r["error"].strip() and r["error"].strip() not in run_errors:
            run_errors.append(r["error"].strip())
        if r.get("file"):
            cleanup_paths.append(f"artifacts/plecs_live/{r['file']}")
        runs.append(row)
    if not errors and run_errors:
        errors = list(run_errors)
    cleanup_record: dict[str, Any] | None = None
    if cleanup_files or cleanup_bytes:
        cleanup_record = {
            "files": cleanup_files,
            "bytes": cleanup_bytes,
            "ok": cleanup_ok,
            "status": "deleted_after_hash_manifest" if cleanup_ok else "cleanup_incomplete",
        }
        if cleanup_paths:
            cleanup_record["aggregate_of"] = cleanup_paths
    status_vals = [str(overall.get("simulation_status") or "")] + [str(r.get("status") or "") for r in runs]
    texts = [s for s in status_vals if s]
    if isinstance(overall.get("physical_verification"), str) and overall["physical_verification"] not in texts:
        texts.append(overall["physical_verification"])
    live = _to_bool(overall.get("live_simulation_executed"))
    received = _to_bool(overall.get("simulation_result_received"))
    reasons: list[str] = []
    if live is not True:
        reasons.append("overall.live_simulation_executed=false（未产生实时仿真执行）")
    if received is not True:
        reasons.append("overall.simulation_result_received=false（无波形/结果返回）")
    if any(_classify_status_text(t) == "negative" for t in texts) or any(
        _classify_status_text(str(r.get("status") or "")) == "negative" for r in runs
    ):
        reasons.append("状态为 FAILED/UNVERIFIED: " + ", ".join(texts[:3]))
    if errors:
        reasons.append("失败原因: " + "; ".join(errors[:2]))
    # never VERIFIED unless results were actually received and verified
    verified = (
        live is True
        and received is True
        and bool(texts)
        and all(_classify_status_text(t) != "negative" for t in texts)
        and any(_classify_status_text(t) == "positive" for t in texts)
        and _classify_status_text(str(overall.get("physical_verification") or "")) == "positive"
        and not errors
    )
    metrics: dict[str, Any] = {
        "model": "LLC16K",
        "subkind": "llc_sim_live_attempt_summary_v015",
        "capability": data.get("capability"),
        "generator": data.get("generator"),
        "status_texts": texts or None,
        "simulation_status": overall.get("simulation_status"),
        "live_simulation_executed": live,
        "simulation_result_received": received,
        "physical_verification": overall.get("physical_verification"),
        "hardware_release": overall.get("hardware_release"),
        "simulated": live,
        "execution_flags": {
            "overall.live_simulation_executed": live,
            "overall.simulation_result_received": received,
        },
        "verified_flags": {"overall.physical_verification_verified": _classify_status_text(str(overall.get("physical_verification") or "")) == "positive"},
        "failure_reasons": errors[:4] or None,
        "runs": runs[:4],
        "runs_count": len(runs),
        "solver_timeouts_s": [r.get("solver_timeout_s") for r in runs if _is_number(r.get("solver_timeout_s"))],
        "full_window_s": overall.get("full_window_s"),
        "partial_window_tried_s": overall.get("partial_window_tried_s"),
        "total_plecs_wall_wait_s": overall.get("total_plecs_wall_wait_s"),
        "transport_probe": {
            k: probe.get(k)
            for k in (
                "port_listening",
                "port_state",
                "method",
                "connected",
                "response_received",
                "http_status",
                "fault_code",
                "fault_string",
                "live_simulation_executed",
            )
            if k in probe
        }
        or None,
        "model_source_sha256": overall.get("model_source_sha256"),
        "model_source_unchanged": overall.get("model_source_sha256") == overall.get("model_source_sha256_now")
        if overall.get("model_source_sha256") and overall.get("model_source_sha256_now")
        else None,
        "temp_leftover_dirs": overall.get("temp_leftover_dirs"),
        "cleanup_record": cleanup_record,
        "timestamps": _timestamps_section(data, 2),
        "scope_note": data.get("scope_note") if isinstance(data.get("scope_note"), str) else None,
    }
    notes = list(reasons)
    if data.get("scope_note") and isinstance(data["scope_note"], str):
        notes.append("范围: " + data["scope_note"][:170])
    if cleanup_record:
        notes.append(
            f"临时副本已哈希清理: {cleanup_record.get('files')} 文件 / {cleanup_record.get('bytes')} B; 源模型 SHA 未变"
            if metrics.get("model_source_unchanged")
            else f"清理记录: {cleanup_record.get('files')} 文件 / {cleanup_record.get('bytes')} B"
        )
    return (STATUS_VERIFIED if verified else STATUS_UNVERIFIED), metrics, notes


def _summarize_plecs_structure(data: Any) -> tuple[str, dict[str, Any], list[str]]:
    if not isinstance(data, dict):
        return STATUS_UNVERIFIED, {"json_type": type(data).__name__}, ["结构信息：顶层不是对象"]
    model, model_info = _extract_model(data)
    counts: dict[str, int] = {}
    for key in ("blocks", "components", "signals", "parameters", "nets", "subsystems", "instances", "top_level_keys"):
        v = data.get(key)
        if isinstance(v, (list, dict)):
            counts[key] = len(v)
    metrics: dict[str, Any] = {
        "model": model,
        "model_info": model_info or None,
        "counts": counts or None,
        "keys": list(data.keys())[:20],
        "title": data.get("title") if isinstance(data.get("title"), str) else None,
        "status_text": data.get("status") if isinstance(data.get("status"), str) else None,
        "live_simulation_executed": _to_bool(data.get("live_simulation_executed")),
    }
    notes = ["PLECS 模型结构/只读解析信息，非实时仿真求解结果（不作为求解成功证据）"]
    for n in _context_notes(data, max_items=2):
        if n not in notes:
            notes.append(n)
    return STATUS_UNVERIFIED, metrics, notes


# ---------------------------------------------------------------------------
# V0.1.4 / V0.1.5 / V0.1.6 compact artifact assessors
# ---------------------------------------------------------------------------


def _clip(value: Any, max_len: int = 200) -> str | None:
    if not isinstance(value, str):
        return None
    s = " ".join(value.split())
    if not s:
        return None
    return s if len(s) <= max_len else s[: max_len - 1] + "…"


def _maxwell_config_label(data: dict[str, Any]) -> str | None:
    model = data.get("model") if isinstance(data.get("model"), dict) else {}
    cfg = model.get("config") if isinstance(model.get("config"), dict) else {}
    proj = cfg.get("project_name")
    design = cfg.get("design_name")
    if isinstance(proj, str) and isinstance(design, str):
        return f"{proj}/{design}"
    if isinstance(proj, str):
        return proj
    return data.get("run_id") if isinstance(data.get("run_id"), str) else None


def _femm_ac_common(data: dict[str, Any], model: str, subkind: str, texts: list[str]) -> dict[str, Any]:
    solver = data.get("solver") if isinstance(data.get("solver"), dict) else {}
    if not solver and isinstance(data.get("metadata"), dict) and isinstance(data["metadata"].get("solver"), dict):
        solver = data["metadata"]["solver"]
    solver_name = solver.get("name") if isinstance(solver.get("name"), str) else None
    solver_version = None
    if isinstance(solver.get("pyfemm_version"), str):
        solver_version = solver["pyfemm_version"]
    elif isinstance(solver.get("femm_environment"), dict) and isinstance(
        solver["femm_environment"].get("pyfemm_version"), str
    ):
        solver_version = solver["femm_environment"]["pyfemm_version"]
    tier = solver.get("tier_tag") if isinstance(solver.get("tier_tag"), str) else None
    physics = solver.get("model_scope") if isinstance(solver.get("model_scope"), str) else None
    out: dict[str, Any] = {
        "model": model,
        "subkind": subkind,
        "status_texts": texts or None,
        "solver": solver_name,
        "solver_version": solver_version,
        "tier": tier,
        "physics": physics,
        "hardware_release_status": data.get("hardware_release_status")
        if isinstance(data.get("hardware_release_status"), str)
        else None,
        "timestamps": _timestamps_section(data, 3),
        "cleanup_record": _cleanup_record(data),
        "limitations": _limitations_list(data),
    }
    return out


def _femm_ac_cleanup_ok(data: dict[str, Any], record: dict[str, Any] | None) -> bool | None:
    if record and record.get("ok") is not None:
        return bool(record["ok"])
    raw = data.get("raw_cleanup") if isinstance(data.get("raw_cleanup"), dict) else None
    if raw is None and isinstance(data.get("summary"), dict) and isinstance(data["summary"].get("raw_cleanup"), dict):
        raw = data["summary"]["raw_cleanup"]
    if isinstance(raw, dict):
        b = _to_bool(raw.get("all_deleted"))
        if b is None:
            b = _to_bool(raw.get("completed"))
        if b is not None:
            return b
    raw_art = data.get("raw_artifacts") if isinstance(data.get("raw_artifacts"), dict) else None
    if isinstance(raw_art, dict):
        b = _to_bool(raw_art.get("all_deleted"))
        if b is not None:
            return b
    return None


def _assess_maxwell_via_live(data: Any) -> tuple[str, dict[str, Any], list[str]]:
    if not isinstance(data, dict):
        return STATUS_UNVERIFIED, {"json_type": type(data).__name__}, ["顶层不是对象"]
    texts, pos_status, neg_status = _status_summary(data, max_dict_depth=1)
    solved_flags = _collect_flags(data, SOLVED_FLAG_KEYS, max_dict_depth=2)
    ver_flags = _collect_flags(data, VERIFIED_FLAG_KEYS, max_dict_depth=1)
    failures = _failure_notes(data, max_dict_depth=1)
    solve = data.get("solve") if isinstance(data.get("solve"), dict) else {}
    is_solved = _to_bool(solve.get("is_solved"))
    analyze_returned = _to_bool(solve.get("analyze_returned"))
    solve_completed = _to_bool(solve.get("solve_completed"))
    failed_post = (
        [str(x) for x in data.get("failed_postchecks") if str(x).strip()]
        if isinstance(data.get("failed_postchecks"), list)
        else []
    )
    post_np = (
        [str(x) for x in data.get("postchecks_not_performed") if str(x).strip()]
        if isinstance(data.get("postchecks_not_performed"), list)
        else []
    )
    post_checks: dict[str, Any] = {}
    raw_post = data.get("postchecks") if isinstance(data.get("postchecks"), dict) else {}
    for k, v in raw_post.items():
        if isinstance(v, dict):
            b = _to_bool(v.get("passed"))
            if b is not None:
                post_checks[f"{k}.passed"] = b
                if v.get("required") is False:
                    post_checks[f"{k}.required"] = False
    results = data.get("results") if isinstance(data.get("results"), list) else []
    result_rows: list[dict[str, Any]] = []
    for r in results:
        if not isinstance(r, dict):
            continue
        result_rows.append(
            {
                k: r.get(k)
                for k in (
                    "frequency_hz",
                    "raw_solid_loss_w",
                    "amplitude_a",
                    "amplitude_convention",
                    "loss_convention",
                    "r_ac_equivalent_ohm",
                    "r_dc_naive_segments_ohm",
                    "r_ac_over_r_dc_naive",
                )
                if k in r
            }
        )
    first = result_rows[0] if result_rows else {}
    mc = data.get("mesh_and_convergence") if isinstance(data.get("mesh_and_convergence"), dict) else {}
    stats = mc.get("statistics") if isinstance(mc.get("statistics"), dict) else {}
    objects = stats.get("objects") if isinstance(stats.get("objects"), dict) else {}
    copper = objects.get("top_copper") if isinstance(objects.get("top_copper"), dict) else {}
    passes = mc.get("adaptive_passes") if isinstance(mc.get("adaptive_passes"), list) else []
    harness = data.get("harness") if isinstance(data.get("harness"), dict) else {}
    process_cleanup_ok = _to_bool(harness.get("process_cleanup_ok"))
    leftover_pids = harness.get("leftover_pids")
    rdc_naive = data.get("r_dc_naive_reference") if isinstance(data.get("r_dc_naive_reference"), dict) else {}
    cleanup_ok, _cleanup = _extract_cleanup(data)
    cleanup_record = _cleanup_record(data)
    if cleanup_ok is None and cleanup_record and cleanup_record.get("ok") is not None:
        cleanup_ok = bool(cleanup_record["ok"])
    model_name = _maxwell_config_label(data) or "via3d_coupon"
    required_post_failed = [
        k for k, v in post_checks.items() if k.endswith(".passed") and v is False
    ]
    reasons: list[str] = []
    if neg_status:
        reasons.append("状态未通过: " + ", ".join(texts[:3]))
    if any(v is False for v in ver_flags.values()):
        reasons.append("verified 标志为 false: " + ", ".join(k for k, v in ver_flags.items() if v is False))
    if failures:
        reasons.append("失败/错误字段: " + "; ".join(failures[:3]))
    if failed_post:
        reasons.append("failed_postchecks: " + ", ".join(failed_post[:4]))
    if post_np:
        reasons.append("未完成后验: " + "; ".join(post_np[:3]))
    if required_post_failed:
        reasons.append("必需后验未通过: " + ", ".join(required_post_failed[:4]))
    if is_solved is not True:
        reasons.append("缺少 solve.is_solved=true")
    if data.get("is_solver_result") is not True:
        reasons.append("is_solver_result 非 true")
    if not pos_status and not any(v is True for v in ver_flags.values()):
        reasons.append("缺少 VERIFIED/VERIFIED_LIVE 证据")
    if cleanup_ok is False:
        reasons.append("清理信息异常")
    verified = (
        not reasons
        and pos_status
        and is_solved is True
        and analyze_returned is True
        and solve_completed is True
        and ver_flags.get("verified_live") is True
        and data.get("is_solver_result") is True
        and not failed_post
        and not post_np
    )
    metrics: dict[str, Any] = {
        "model": model_name,
        "subkind": "via3d_live_summary",
        "record_status": data.get("status"),
        "status_texts": texts or None,
        "hardware_release_status": data.get("hardware_release_status")
        if isinstance(data.get("hardware_release_status"), str)
        else None,
        "source_tier": data.get("source_tier") if isinstance(data.get("source_tier"), str) else None,
        "solver": data.get("solver") if isinstance(data.get("solver"), str) else None,
        "verified_live": _to_bool(data.get("verified_live")),
        "is_solver_result": _to_bool(data.get("is_solver_result")),
        "has_live_loss_result": _to_bool(data.get("has_live_loss_result")),
        "solved": is_solved,
        "solved_flags": solved_flags or None,
        "verified_flags": ver_flags or None,
        "analyze_returned": analyze_returned,
        "solve_completed": solve_completed,
        "frequencies_hz": [
            float(r["frequency_hz"]) for r in result_rows if _is_number(r.get("frequency_hz"))
        ]
        or None,
        "r_ac_ohm": first.get("r_ac_equivalent_ohm"),
        "r_dc_naive_ohm": rdc_naive.get("r_dc_naive_total_ohm"),
        "r_ac_over_r_dc_naive": first.get("r_ac_over_r_dc_naive"),
        "raw_solid_loss_w": first.get("raw_solid_loss_w"),
        "amplitude_convention": first.get("amplitude_convention"),
        "results": result_rows[:4] or None,
        "mesh": {
            "total_mesh_elements": stats.get("total_mesh_elements"),
            "top_copper_tets": copper.get("num_tets"),
            "adaptive_passes": len(passes),
            "mesh_convergence_study_performed": _to_bool(mc.get("mesh_convergence_study_performed")),
            "adaptive_converged_warning_present": _to_bool(mc.get("adaptive_converged_warning_present")),
        },
        "postchecks": post_checks or None,
        "failed_postchecks": failed_post,
        "postchecks_not_performed": post_np or None,
        "verification_gaps": post_np or None,
        "failure_reasons": [],
        "process_cleanup_ok": process_cleanup_ok,
        "leftover_pids": leftover_pids if isinstance(leftover_pids, dict) else None,
        "cleanup_ok": cleanup_ok,
        "cleanup_record": cleanup_record,
        "timestamps": _timestamps_section(data, 2),
        "limitations": _limitations_list(data, 4),
    }
    notes = list(reasons)
    if post_np:
        notes.append("未做后验项: " + "; ".join(post_np[:3]))
    for lim in (_limitations_list(data, 1) or []):
        if lim not in notes:
            notes.append(lim)
    return (STATUS_VERIFIED if verified else STATUS_UNVERIFIED), metrics, notes


def _assess_maxwell_via3d_validation(data: Any) -> tuple[str, dict[str, Any], list[str]]:
    if not isinstance(data, dict):
        return STATUS_UNVERIFIED, {"json_type": type(data).__name__}, ["顶层不是对象"]
    status = data.get("status")
    status_pol = _classify_status_text(str(status or ""))
    campaign = data.get("campaign") if isinstance(data.get("campaign"), dict) else {}
    cases = data.get("cases") if isinstance(data.get("cases"), list) else []
    case_rows: list[dict[str, Any]] = []
    failure_reasons: list[str] = []
    solver_errors: list[str] = []
    for c in cases:
        if not isinstance(c, dict):
            continue
        solve = c.get("solve") if isinstance(c.get("solve"), dict) else {}
        errs: list[str] = []
        msgs = solve.get("aedt_messages_tail") if isinstance(solve.get("aedt_messages_tail"), list) else []
        for m in msgs:
            if isinstance(m, str):
                low = m.lower()
                if "[error]" in low:
                    txt = _clip(m[low.find("[error]") + 7 :], 180)
                    if txt and txt not in errs:
                        errs.append(txt)
        res = c.get("results") if isinstance(c.get("results"), list) else []
        first = res[0] if res and isinstance(res[0], dict) else {}
        freq = c.get("frequency_hz")
        if not _is_number(freq) and _is_number(c.get("frequency_khz")):
            freq = float(c["frequency_khz"]) * 1e3
        failed_pc = (
            [str(x) for x in c.get("failed_postchecks")][:8]
            if isinstance(c.get("failed_postchecks"), list)
            else None
        )
        case_status_up = str(c.get("case_status") or "").strip().upper()
        not_run = case_status_up == "NOT_RUN" or case_status_up.startswith("SKIPPED")
        row: dict[str, Any] = {
            "case_id": c.get("case_id"),
            "frequency_hz": float(freq) if _is_number(freq) else None,
            "mesh_level": c.get("mesh_level"),
            "required": _to_bool(c.get("required")),
            "case_status": c.get("case_status"),
            "solved": _to_bool(c.get("solved")),
            "not_run": not_run,
            "explicit_solver_error": _to_bool(c.get("explicit_solver_error")),
            "failure_reason": _clip(c.get("failure_reason"), 180),
            "solver_errors": errs[:3] or None,
            "failed_postchecks": failed_pc,
            "elapsed_s": c.get("elapsed_s"),
            "r_ac_ohm": first.get("r_ac_equivalent_ohm"),
            "raw_solid_loss_w": first.get("raw_solid_loss_w"),
        }
        case_rows.append(row)
        bad = (not not_run) and (
            _classify_status_text(case_status_up) == "negative"
            or row["solved"] is not True
            or bool(errs)
            or bool(c.get("explicit_solver_error") is True)
        )
        if bad:
            why = "; ".join(errs[:2]) if errs else str(row.get("failure_reason") or row.get("case_status"))
            failure_reasons.append(f"{row['case_id']} ({row['frequency_hz']} Hz): {why}"[:240])
        for e in errs:
            if e not in solver_errors:
                solver_errors.append(e)
    # Optional skipped cases (e.g. 100k_coarse_repro SKIPPED_BUDGET) must not
    # downgrade an otherwise verified campaign; skipped REQUIRED cases still do.
    failed_cases = [
        r
        for r in case_rows
        if not r.get("not_run")
        and (_classify_status_text(str(r.get("case_status") or "")) == "negative" or r.get("solved") is not True)
    ]
    not_run_cases = [r for r in case_rows if r.get("not_run")]
    required_not_run_cases = [r for r in not_run_cases if r.get("required") is True]
    optional_skipped_cases = [r for r in not_run_cases if r.get("required") is not True]
    executed_n = campaign.get("executed_case_count")
    solved_n = campaign.get("solved_case_count")
    failed_n = campaign.get("failed_case_count")
    skipped_n = campaign.get("skipped_case_count")
    repro_in = data.get("reproducibility") if isinstance(data.get("reproducibility"), dict) else {}
    repro = {
        k: repro_in.get(k)
        for k in (
            "case_id",
            "performed",
            "required",
            "passed",
            "tolerance_relative",
            "case_status",
            "reference_r_ac_mohm",
            "repro_r_ac_mohm",
            "relative_difference",
            "same_geometry_signature",
            "same_mesh_settings",
            "mesh_stats_identical",
        )
        if k in repro_in
    }
    mesh_conv = data.get("mesh_convergence") if isinstance(data.get("mesh_convergence"), dict) else {}
    mesh_per = mesh_conv.get("per_frequency") if isinstance(mesh_conv.get("per_frequency"), dict) else {}
    mesh_by_freq: dict[str, Any] = {}
    for fk, fv in mesh_per.items():
        if isinstance(fv, dict):
            mesh_by_freq[str(fk)] = {
                "passed": _to_bool(fv.get("passed")),
                "abs_relative_change": fv.get("abs_relative_change"),
                "delta_r_ac_mohm": fv.get("delta_r_ac_mohm"),
                "problems": [str(x)[:120] for x in (fv.get("problems") or [])][:3] or None,
            }
    mesh_conv_compact = {
        "all_passed": _to_bool(mesh_conv.get("all_passed")),
        "tolerance_relative": mesh_conv.get("tolerance_relative"),
        "criterion": _clip(mesh_conv.get("criterion"), 180),
        "by_frequency": mesh_by_freq or None,
    }
    ftrend_in = data.get("frequency_trend") if isinstance(data.get("frequency_trend"), dict) else {}
    freq_trend = {
        k: ftrend_in.get(k)
        for k in ("criterion", "direction", "passed")
        if k in ftrend_in
    }
    comp_in = data.get("comparison_to_v014") if isinstance(data.get("comparison_to_v014"), dict) else {}
    comp_cases = []
    for cc in comp_in.get("cases") or []:
        if isinstance(cc, dict):
            comp_cases.append(
                {
                    k: cc.get(k)
                    for k in (
                        "case_id",
                        "frequency_hz",
                        "mesh_max_length_mm",
                        "r_ac_mohm",
                        "relative_difference_vs_v014",
                        "same_mesh_as_v014",
                    )
                    if k in cc
                }
            )
    raw_total = data.get("raw_cleanup_total") if isinstance(data.get("raw_cleanup_total"), dict) else {}
    proc = data.get("process_cleanup") if isinstance(data.get("process_cleanup"), dict) else {}
    cleanup_record = _cleanup_record(data)
    # V0.1.6 resume: the completed campaign summary reuses the cleanup records
    # of already-solved cases from its partial source (avoid double counting the
    # same physical deletions), while any extra bytes/files from a failed
    # attempt in the prior summary are recorded as prior_attempts.
    resume_meta = campaign.get("resume") if isinstance(campaign.get("resume"), dict) else {}
    if resume_meta.get("resume_from") and cleanup_record:
        cleanup_record["aggregate_of"] = [str(resume_meta.get("resume_from"))]
        prior_tot = resume_meta.get("prior_raw_cleanup_total") if isinstance(resume_meta.get("prior_raw_cleanup_total"), dict) else {}
        reused_ids = {str(x) for x in (resume_meta.get("reused_case_ids") or [])}
        reused_files = 0
        reused_bytes = 0
        for c in cases:
            if not isinstance(c, dict) or str(c.get("case_id")) not in reused_ids:
                continue
            rc = c.get("raw_cleanup") if isinstance(c.get("raw_cleanup"), dict) else {}
            if _is_number(rc.get("deleted_file_count")):
                reused_files += int(rc["deleted_file_count"])
            if _is_number(rc.get("total_bytes_deleted")):
                reused_bytes += int(rc["total_bytes_deleted"])
        if _is_number(prior_tot.get("deleted_file_count")) and _is_number(prior_tot.get("total_bytes_deleted")):
            extra_files = int(prior_tot["deleted_file_count"]) - reused_files
            extra_bytes = int(prior_tot["total_bytes_deleted"]) - reused_bytes
            if extra_files > 0 or extra_bytes > 0:
                cleanup_record["prior_attempts_files"] = max(0, extra_files)
                cleanup_record["prior_attempts_bytes"] = max(0, extra_bytes)
                cleanup_record["prior_attempts"] = [
                    {
                        "files": max(0, extra_files),
                        "bytes": max(0, extra_bytes),
                        "note": "failed/abandoned files in the prior partial attempt beyond reused solved-case manifests",
                    }
                ]
    cleanup_ok = _to_bool(raw_total.get("all_removed"))
    if cleanup_ok is None and cleanup_record and cleanup_record.get("ok") is not None:
        cleanup_ok = bool(cleanup_record["ok"])
    if proc and _to_bool(proc.get("cleanup_ok")) is False:
        cleanup_ok = False
    overall_solved = bool(case_rows) and all(r.get("solved") is True for r in case_rows) and status_pol != "negative"
    reasons: list[str] = []
    if status_pol == "negative":
        reasons.append(f"状态为失败/未验证: {status}")
    elif status_pol != "positive":
        reasons.append(f"状态未给出通过证据: {status}")
    if _to_bool(data.get("verified_live")) is not True:
        reasons.append("verified_live 非 true")
    if failed_cases:
        reasons.append(f"存在失败/未求解 case: {len(failed_cases)}/{len(case_rows)}")
    if required_not_run_cases:
        reasons.append(f"存在未运行的必需 case: {len(required_not_run_cases)}/{len(case_rows)}")
    if _to_bool(data.get("campaign_complete")) is not True:
        reasons.append("campaign_complete 非 true")
    if mesh_conv_compact.get("all_passed") is not True:
        reasons.append("mesh_convergence.all_passed 非 true（无网格收敛）")
    if _to_bool(freq_trend.get("passed")) is not True:
        reasons.append(f"frequency_trend 未通过 ({freq_trend.get('direction')})")
    if case_rows and _is_number(executed_n) and _is_number(solved_n) and int(solved_n) != int(executed_n):
        reasons.append(f"已执行 {executed_n} 例仅 {solved_n} 例求解")
    if cleanup_ok is False:
        reasons.append("清理信息异常")
    verified = (
        not reasons
        and status_pol == "positive"
        and _to_bool(data.get("verified_live")) is True
        and _to_bool(data.get("verified_live_benchmark")) is True
        and _to_bool(data.get("campaign_complete")) is True
        and not failed_cases
        and not required_not_run_cases
        and mesh_conv_compact.get("all_passed") is True
        and _to_bool(freq_trend.get("passed")) is True
    )
    metrics: dict[str, Any] = {
        "model": "via3d_validation_campaign",
        "subkind": "via3d_validation_summary",
        "record_status": status,
        "status_texts": [str(status)] if status else None,
        "hardware_release_status": data.get("hardware_release_status")
        if isinstance(data.get("hardware_release_status"), str)
        else None,
        "source_tier": data.get("source_tier") if isinstance(data.get("source_tier"), str) else None,
        "solver": data.get("solver") if isinstance(data.get("solver"), str) else None,
        "verified_live": _to_bool(data.get("verified_live")),
        "verified_live_benchmark": _to_bool(data.get("verified_live_benchmark")),
        "campaign_complete": _to_bool(data.get("campaign_complete")),
        "solved": overall_solved if case_rows else None,
        "campaign": {
            k: campaign.get(k)
            for k in (
                "executed_case_count",
                "solved_case_count",
                "failed_case_count",
                "skipped_case_count",
                "required_case_ids",
                "optional_case_ids",
                "coarse_mesh_mm",
                "fine_mesh_mm",
                "coarse_max_elements",
                "fine_max_elements",
                "maximum_passes",
                "percent_error",
                "budget_exhausted",
                "elapsed_s",
            )
            if k in campaign
        }
        or None,
        "elapsed_s": data.get("elapsed_s"),
        "cases_executed": executed_n,
        "cases_solved": solved_n,
        "cases_failed": failed_n,
        "cases_skipped": skipped_n,
        "cases_not_run": len(not_run_cases),
        "not_run_cases": [
            f"{r.get('case_id')} ({r.get('frequency_hz')} Hz)" for r in not_run_cases
        ]
        or None,
        "optional_skipped_cases": [
            f"{r.get('case_id')} ({r.get('case_status')})" for r in optional_skipped_cases
        ]
        or None,
        "cases": case_rows[:8],
        "failure_reasons": failure_reasons[:6] or None,
        "solver_errors": solver_errors[:6] or None,
        "reproducibility": repro or None,
        "comparison_to_v014": {
            "reference_r_ac_mohm": comp_in.get("reference_r_ac_mohm"),
            "reference_frequency_hz": comp_in.get("reference_frequency_hz"),
            "cases": comp_cases[:4],
        }
        if comp_in
        else None,
        "mesh_convergence": mesh_conv_compact,
        "frequency_trend": freq_trend or None,
        "process_cleanup": {
            "cleanup_ok": _to_bool(proc.get("cleanup_ok")),
            "temp_cleanup_ok": _to_bool(proc.get("temp_cleanup_ok")),
            "leftover_pids": proc.get("leftover_pids") if isinstance(proc.get("leftover_pids"), dict) else None,
            "new_temp_dirs_remaining": proc.get("new_temp_dirs_remaining")
            if isinstance(proc.get("new_temp_dirs_remaining"), list)
            else None,
        }
        if proc
        else None,
        "cleanup_ok": cleanup_ok,
        "cleanup_record": cleanup_record,
        "timestamps": _timestamps_section(data, 2),
        "limitations": _limitations_list(data, 4),
        "status_reason": _clip(data.get("status_reason"), 180),
    }
    notes = list(reasons)
    if failure_reasons:
        notes.append("失败/未求解 case: " + " | ".join(failure_reasons[:3])[:300])
    if required_not_run_cases:
        notes.append("未运行/跳过必需 case: " + ", ".join(str(r.get("case_id")) for r in required_not_run_cases[:4]))
    if optional_skipped_cases:
        notes.append(
            "可选 case 按预算跳过（允许）: "
            + ", ".join(f"{r.get('case_id')} ({r.get('case_status')})" for r in optional_skipped_cases[:4])
        )
    if repro:
        notes.append(
            "可选 100k_coarse_repro: status={}; R_ac={} mΩ; relative_difference={}".format(
                repro.get("case_status"), repro.get("repro_r_ac_mohm"), repro.get("relative_difference")
            )
        )
    if mesh_conv_compact.get("all_passed") is not True or _to_bool(freq_trend.get("passed")) is not True:
        notes.append("网格/频率收敛未完成：不得声称收敛（mesh_convergence.all_passed=False; frequency_trend.direction=not_confirmed_increasing）")
    if cleanup_record:
        notes.append(
            "清理: {} 文件 / {} B (all_removed={})；进程清理 ok={}，无残留进程={}".format(
                cleanup_record.get("files"),
                cleanup_record.get("bytes"),
                raw_total.get("all_removed"),
                proc.get("cleanup_ok"),
                proc.get("leftover_pids") == {},
            )
        )
    for lim in (_limitations_list(data, 1) or []):
        if lim not in notes:
            notes.append(lim)
    return (STATUS_VERIFIED if verified else STATUS_UNVERIFIED), metrics, notes


def _assess_maxwell_via_validation_summary(data: Any) -> tuple[str, dict[str, Any], list[str]]:
    if not isinstance(data, dict):
        return STATUS_UNVERIFIED, {"json_type": type(data).__name__}, ["顶层不是对象"]
    overall = data.get("overall_status")
    counts = data.get("counts") if isinstance(data.get("counts"), dict) else {}
    files_in = data.get("files") if isinstance(data.get("files"), list) else []
    files_out: list[dict[str, Any]] = []
    for f in files_in:
        if not isinstance(f, dict):
            continue
        pts = f.get("points") if isinstance(f.get("points"), list) else []
        cov = f.get("coverage") if isinstance(f.get("coverage"), dict) else {}
        cov_out: dict[str, Any] = {}
        for ck, cv in cov.items():
            if isinstance(cv, dict):
                cov_out[str(ck)] = {
                    "status": cv.get("status"),
                    "reason": _clip(cv.get("reason"), 160),
                }
        checks = f.get("checks") if isinstance(f.get("checks"), list) else []
        files_out.append(
            {
                "file": f.get("file"),
                "kind": f.get("kind"),
                "status": f.get("status"),
                "declared_status": f.get("declared_status"),
                "points_total": len(pts),
                "frequencies_hz": sorted(
                    {float(p["frequency_hz"]) for p in pts if isinstance(p, dict) and _is_number(p.get("frequency_hz"))}
                )
                or None,
                "r_ac_ohm": [
                    float(p["r_ac_ohm"]) for p in pts if isinstance(p, dict) and _is_number(p.get("r_ac_ohm"))
                ]
                or None,
                "raw_solid_loss_w": [
                    float(p["raw_solid_loss_w"])
                    for p in pts
                    if isinstance(p, dict) and _is_number(p.get("raw_solid_loss_w"))
                ]
                or None,
                "mesh_elements": [
                    int(p["mesh_elements"])
                    for p in pts
                    if isinstance(p, dict) and _is_number(p.get("mesh_elements"))
                ]
                or None,
                "coverage": cov_out or None,
                "checks_total": len(checks) or None,
                "checks_failed": [c.get("name") for c in checks if isinstance(c, dict) and c.get("passed") is False][:6]
                or None,
                "missing_evidence": [str(x)[:170] for x in (f.get("missing_evidence") or [])][:4] or None,
                "errors": [str(x)[:170] for x in (f.get("errors") or [])][:4] or None,
                "problems": [str(x)[:190] for x in (f.get("problems") or [])][:6] or None,
                "status_reason": _clip(f.get("status_reason"), 180),
            }
        )
    problems = data.get("problems") if isinstance(data.get("problems"), list) else []
    failure_reasons = [_clip(str(x), 220) or str(x)[:220] for x in problems][:6]
    counts_clean = {k: counts.get(k) for k in ("verified", "unverified_live", "failed", "auxiliary", "total") if k in counts}
    positive = _classify_status_text(str(overall or "")) == "positive"
    verified = (
        positive
        and not counts_clean.get("failed")
        and not counts_clean.get("unverified_live")
        and not problems
        and bool(files_out)
    )
    inputs = data.get("inputs") if isinstance(data.get("inputs"), list) else []
    reasons: list[str] = []
    if not positive:
        reasons.append(
            "独立校验器总体状态 {}（VERIFIED {} / UNVERIFIED_LIVE {} / FAILED {} / total {}）".format(
                overall,
                counts_clean.get("verified", 0),
                counts_clean.get("unverified_live", 0),
                counts_clean.get("failed", 0),
                counts_clean.get("total", len(files_out)),
            )
        )
    if problem_res := failure_reasons:
        reasons.append("problems 非空({}): {}".format(len(problems), "; ".join(problem_res[:2])[:260]))
    metrics: dict[str, Any] = {
        "model": "maxwell_via_validation_summary",
        "subkind": "maxwell_via_validation_summary_v1",
        "record_status": overall,
        "status_texts": [str(overall)] if overall else None,
        "overall_status": overall,
        "counts": counts_clean or None,
        "inputs_count": len(inputs),
        "thresholds": data.get("thresholds") if isinstance(data.get("thresholds"), dict) else None,
        "files": files_out[:6],
        "problems_count": len(problems),
        "problems": failure_reasons[:6] or None,
        "failure_reasons": failure_reasons[:6] or None,
        "validator": data.get("validator") if isinstance(data.get("validator"), str) else None,
        "hardware_release_status": data.get("hardware_release_status")
        if isinstance(data.get("hardware_release_status"), str)
        else None,
        "timestamps": _timestamps_section(data, 2),
        "solved": False if not verified else None,
        "cleanup_record": None,
    }
    notes = list(reasons)
    for frow in files_out[:3]:
        notes.append(f"{frow.get('file')}: {frow.get('status')} (points={frow.get('points_total')})")
    return (STATUS_VERIFIED if verified else STATUS_UNVERIFIED), metrics, notes


def _assess_ac_model_comparison(data: Any) -> tuple[str, dict[str, Any], list[str]]:
    if not isinstance(data, dict):
        return STATUS_UNVERIFIED, {"json_type": type(data).__name__}, ["顶层不是对象"]
    status = data.get("status")
    status_pol = _classify_status_text(str(status or ""))
    checks = data.get("checks") if isinstance(data.get("checks"), list) else []
    gating = [c for c in checks if isinstance(c, dict) and c.get("gating") is not False]
    gating_failed = [c.get("name") for c in gating if c.get("passed") is not True]
    checks_failed = [c.get("name") for c in checks if isinstance(c, dict) and c.get("passed") is False]
    matched = data.get("matched_summary") if isinstance(data.get("matched_summary"), dict) else {}
    matched_comp = data.get("matched_comparisons") if isinstance(data.get("matched_comparisons"), list) else []
    rows: list[dict[str, Any]] = []
    for r in matched_comp:
        if not isinstance(r, dict):
            continue
        fm = r.get("femm") if isinstance(r.get("femm"), dict) else {}
        mw = r.get("maxwell") if isinstance(r.get("maxwell"), dict) else {}
        cmp_ = r.get("femm_vs_maxwell") if isinstance(r.get("femm_vs_maxwell"), dict) else {}
        rel = cmp_.get("r_ac_over_r_dc_rel_diff")
        rows.append(
            {
                "pair_family": r.get("pair_family"),
                "frequency_hz": r.get("frequency_hz"),
                "frequency_label": r.get("frequency_label"),
                "femm_source": fm.get("source"),
                "femm_case_id": fm.get("case_id"),
                "maxwell_source": mw.get("source"),
                "maxwell_record_status": mw.get("record_status"),
                "femm_r_ac_over_r_dc": fm.get("r_ac_over_r_dc"),
                "maxwell_r_ac_over_r_dc": mw.get("r_ac_over_r_dc"),
                "r_ac_over_r_dc_rel_diff": rel,
                "rel_diff_pct": round(float(rel) * 100.0, 4) if _is_number(rel) else None,
                "femm_r_ac_ohm": fm.get("r_ac_ohm"),
                "maxwell_r_ac_ohm": mw.get("r_ac_ohm"),
            }
        )
    max_rel_obj = matched.get("max_relative_difference") if isinstance(matched.get("max_relative_difference"), dict) else {}
    mean_obj = matched.get("mean_absolute_relative_difference") if isinstance(matched.get("mean_absolute_relative_difference"), dict) else {}
    max_rel = max_rel_obj.get("abs_value")
    mean_abs = mean_obj.get("value")
    matched_count = matched.get("count")
    unmatched = data.get("unmatched_summary") if isinstance(data.get("unmatched_summary"), dict) else {}
    oa_root = data.get("one_d_applicability") if isinstance(data.get("one_d_applicability"), dict) else {}
    oa = oa_root.get("foil_scan_18") if isinstance(oa_root.get("foil_scan_18"), dict) else {}
    two = ((oa.get("vs_two_sided_symmetric") or {}).get("overall") or {}) if isinstance(oa.get("vs_two_sided_symmetric"), dict) else {}
    dow = ((oa.get("vs_one_sided_dowell_m1") or {}).get("overall") or {}) if isinstance(oa.get("vs_one_sided_dowell_m1"), dict) else {}
    br = oa.get("bracket") if isinstance(oa.get("bracket"), dict) else {}
    one_d = {
        "n_points": oa.get("n_points"),
        "vs_two_sided_symmetric": {
            k: two.get(k) for k in ("min", "max", "mean_abs", "max_abs", "min_case", "max_case") if k in two
        }
        or None,
        "vs_one_sided_dowell_m1": {
            k: dow.get(k) for k in ("min", "max", "mean_abs", "max_abs", "min_case", "max_case") if k in dow
        }
        or None,
        "bracket": {
            k: br.get(k) for k in ("between_count", "outside_count", "total", "between_fraction") if k in br
        }
        or None,
    }
    if not any(v for v in one_d.values()):
        one_d = None
    reasons: list[str] = []
    if status_pol == "negative":
        reasons.append(f"状态未通过: {status}")
    elif status_pol != "positive":
        reasons.append(f"状态未显示 VERIFIED: {status}")
    if gating_failed:
        reasons.append("门控校验失败: " + ", ".join(str(x) for x in gating_failed[:4]))
    if checks_failed:
        reasons.append("校验失败: " + ", ".join(str(x) for x in checks_failed[:4]))
    if not _is_number(matched_count) or int(matched_count) < 1:
        reasons.append("无匹配对比点")
    if not _is_number(max_rel):
        reasons.append("缺少最大相对差")
    fail = _failure_notes(data, 1)
    if fail:
        reasons.append("失败/错误字段: " + "; ".join(fail[:3]))
    verified = not reasons and status_pol == "positive"
    metrics: dict[str, Any] = {
        "model": "ac_model_comparison_v015",
        "subkind": "ac_model_comparison_v015",
        "record_type": data.get("record_type"),
        "status_texts": [str(status)] if status else None,
        "matched_count": matched_count,
        "max_relative_difference": max_rel,
        "mean_absolute_relative_difference": mean_abs,
        "matched_comparisons": rows[:8],
        "unmatched": {
            "count": unmatched.get("count"),
            "comparable_false_count": unmatched.get("comparable_false_count"),
            "excluded_from_matched_statistics": unmatched.get("excluded_from_matched_statistics"),
            "by_reason_code": unmatched.get("by_reason_code"),
        }
        if unmatched
        else None,
        "checks_total": len(checks),
        "checks_gating_total": len(gating),
        "checks_gating_failed": gating_failed or None,
        "checks_failed": checks_failed or None,
        "one_d_applicability": one_d,
        "hardware_release_status": data.get("hardware_release_status")
        if isinstance(data.get("hardware_release_status"), str)
        else None,
        "status_basis": _clip(data.get("status_basis"), 180),
        "failure_reasons": [],
        "cleanup_record": None,
        "timestamps": _timestamps_section(data, 2),
        "limitations": _limitations_list(data, 4),
    }
    notes = list(reasons)
    if _is_number(matched_count) and _is_number(max_rel):
        notes.append(
            "辅助跨模型对比（record_type=auxiliary_cross_model_comparison；非新求解运行）: 匹配 {} 点，"
            "FEMM 2-D vs Maxwell 3-D R_ac/R_dc 最大 |rel|={:.2f}%，平均 {:.2f}%；{} 个不匹配配对全部排除统计".format(
                int(matched_count),
                float(max_rel) * 100.0,
                float(mean_abs) * 100.0 if _is_number(mean_abs) else float("nan"),
                unmatched.get("count") if unmatched else "—",
            )
        )
        notes.append(
            "校验 {}/{} 门控通过（{} 项检查，失败 {}）；1-D 适用性: {}".format(
                len(gating) - len(gating_failed),
                len(gating),
                len(checks),
                len(checks_failed),
                "18 点中 10 点在两 1-D 参考之间、8 点高于两者" if br.get("between_count") == 10 else "见指标",
            )
        )
    for lim in (_limitations_list(data, 1) or []):
        if lim not in notes:
            notes.append(lim)
    return (STATUS_VERIFIED if verified else STATUS_UNVERIFIED), metrics, notes


def _assess_dowell_femm_comparison(data: Any) -> tuple[str, dict[str, Any], list[str]]:
    if not isinstance(data, dict):
        return STATUS_UNVERIFIED, {"json_type": type(data).__name__}, ["顶层不是对象"]
    status = data.get("status")
    prov = data.get("provenance") if isinstance(data.get("provenance"), dict) else {}
    sv = data.get("source_validation") if isinstance(data.get("source_validation"), dict) else {}
    aggs = data.get("aggregates") if isinstance(data.get("aggregates"), dict) else {}
    agg = aggs.get("overall") if isinstance(aggs.get("overall"), dict) else {}
    trends = data.get("trends") if isinstance(data.get("trends"), dict) else {}
    wt = trends.get("width_at_fixed_thickness_frequency") if isinstance(trends.get("width_at_fixed_thickness_frequency"), dict) else {}
    tt = trends.get("thickness_at_fixed_width_frequency") if isinstance(trends.get("thickness_at_fixed_width_frequency"), dict) else {}
    ft = trends.get("frequency_at_fixed_width_thickness") if isinstance(trends.get("frequency_at_fixed_width_thickness"), dict) else {}
    vs_two = agg.get("vs_symmetric_1d") if isinstance(agg.get("vs_symmetric_1d"), dict) else {}
    vs_dow = agg.get("vs_dowell_m1") if isinstance(agg.get("vs_dowell_m1"), dict) else {}
    f_r_range = _float_range(agg.get("f_r_femm_2d_range"))
    cases = data.get("cases") if isinstance(data.get("cases"), list) else []
    source_validation = {
        k: sv.get(k)
        for k in (
            "cases_in_source",
            "cases_validated",
            "all_solved",
            "all_checks_passed",
            "max_kcl_current_residual_rel",
            "max_kcl_block_current_residual_rel",
            "max_power_identity_rel",
            "mesh_nodes_min",
            "mesh_nodes_max",
            "mesh_elements_min",
            "mesh_elements_max",
            "max_abs_rel_diff_r_ac_over_r_dc_recomputed_vs_stored",
            "max_rel_diff_stored_f_r_symmetric_slab",
            "max_rel_diff_stored_f_r_dowell_m1",
            "max_abs_diff_stored_rel_diff_vs_symmetric_1d",
            "max_abs_diff_stored_rel_diff_vs_dowell_m1",
        )
        if k in sv
    }
    overall = {
        "n": agg.get("n"),
        "between_1d_refs_count": agg.get("between_1d_refs_count"),
        "above_both_count": agg.get("above_both_count"),
        "below_both_count": agg.get("below_both_count"),
        "on_boundary_count": agg.get("on_boundary_count"),
        "f_r_range": f_r_range,
        "vs_symmetric_1d": {
            k: vs_two.get(k)
            for k in (
                "mean_signed_rel_err",
                "mean_abs_rel_err",
                "max_abs_rel_err",
                "min_signed_rel_err",
                "max_signed_rel_err",
                "min_signed_case_id",
                "max_signed_case_id",
                "max_abs_case_id",
            )
            if k in vs_two
        }
        or None,
        "vs_dowell_m1": {
            k: vs_dow.get(k)
            for k in (
                "mean_signed_rel_err",
                "mean_abs_rel_err",
                "max_abs_rel_err",
                "min_signed_rel_err",
                "max_signed_rel_err",
                "min_signed_case_id",
                "max_signed_case_id",
                "max_abs_case_id",
            )
            if k in vs_dow
        }
        or None,
    }
    trend_compact = {
        "width": {
            k: wt.get(k)
            for k in (
                "pairs_checked",
                "pairs_increasing_f_r_femm_2d",
                "pairs_increasing_vs_symmetric_1d",
                "pairs_increasing_vs_dowell_m1",
            )
            if k in wt
        }
        or None,
        "thickness": {
            k: tt.get(k)
            for k in ("pairs_checked", "pairs_increasing_vs_symmetric_1d", "pairs_decreasing_vs_dowell_m1")
            if k in tt
        }
        or None,
        "frequency": {
            k: ft.get(k)
            for k in ("pairs_checked", "pairs_increasing_vs_symmetric_1d", "pairs_increasing_vs_dowell_m1")
            if k in ft
        }
        or None,
    }
    reasons: list[str] = [
        "离线确定性对照（status=COMPLETED；无新求解器运行），本汇总保守保持 UNVERIFIED，不作为独立求解验证"
    ]
    metrics: dict[str, Any] = {
        "model": "dowell_vs_femm_ac_scan_v015",
        "subkind": "dowell_vs_femm_ac_scan_v015",
        "record_status": status,
        "status_texts": [str(status)] if status else None,
        "source_scan_json": prov.get("source_scan_json"),
        "source_scan_id": prov.get("source_scan_id"),
        "source_scan_status": prov.get("source_scan_status"),
        "source_cases_used": prov.get("source_cases_used"),
        "analysis_type": prov.get("analysis_type"),
        "solver_invocation": _clip(prov.get("solver_invocation"), 120),
        "cases_total": len(cases) or None,
        "source_validation": source_validation or None,
        "overall": overall,
        "trends": trend_compact,
        "hardware_status": data.get("hardware_status")
        if isinstance(data.get("hardware_status"), str)
        else None,
        "failure_reasons": [],
        "cleanup_record": None,
        "timestamps": _timestamps_section(data, 2),
        "limitations": _limitations_list(data, 4),
    }
    notes = list(reasons)
    if _is_number(vs_two.get("mean_signed_rel_err")) and _is_number(vs_dow.get("mean_signed_rel_err")):
        notes.append(
            "相对对称双面 1-D 平均 {:+.2f}%、最大 {:+.2f}%（全部高于双面 1-D）；相对单面 Dowell m=1 平均 signed {:+.2f}%、"
            "平均绝对 {:.2f}%、范围 {:+.2f}%…{:+.2f}%；落在两 1-D 参考之间 {}/{}，高于两者 {}".format(
                float(vs_two["mean_signed_rel_err"]) * 100.0,
                float(vs_two.get("max_abs_rel_err", 0.0)) * 100.0,
                float(vs_dow["mean_signed_rel_err"]) * 100.0,
                float(vs_dow.get("mean_abs_rel_err", 0.0)) * 100.0,
                float(vs_dow.get("min_signed_rel_err", 0.0)) * 100.0,
                float(vs_dow.get("max_signed_rel_err", 0.0)) * 100.0,
                agg.get("between_1d_refs_count"),
                agg.get("n"),
                agg.get("above_both_count"),
            )
        )
    if wt.get("pairs_checked"):
        notes.append(
            "宽度趋势: 相邻宽度对 {} 对中 F_R 递增 {}/{}；固定网格 18 点经验观察，不是通用设计规则".format(
                wt.get("pairs_checked"), wt.get("pairs_increasing_f_r_femm_2d"), wt.get("pairs_checked")
            )
        )
    for lim in (_limitations_list(data, 1) or []):
        if lim not in notes:
            notes.append(lim)
    return STATUS_UNVERIFIED, metrics, notes


def _assess_ood_family_check(data: Any) -> tuple[str, dict[str, Any], list[str]]:
    if not isinstance(data, dict):
        return STATUS_UNVERIFIED, {"json_type": type(data).__name__}, ["顶层不是对象"]
    status = data.get("status")
    status_pol = _classify_status_text(str(status or ""))
    ood = data.get("ood_design") if isinstance(data.get("ood_design"), dict) else {}
    fm = data.get("femm_target") if isinstance(data.get("femm_target"), dict) else {}
    fmet = fm.get("metrics") if isinstance(fm.get("metrics"), dict) else {}
    fm_mesh = fm.get("mesh") if isinstance(fm.get("mesh"), dict) else {}
    fm_kcl = fm.get("kcl") if isinstance(fm.get("kcl"), dict) else {}
    ev = data.get("v003_evaluation") if isinstance(data.get("v003_evaluation"), dict) else {}
    fd = ev.get("feature_domain") if isinstance(ev.get("feature_domain"), dict) else {}
    rd = ev.get("raw_param_domain") if isinstance(ev.get("raw_param_domain"), dict) else {}
    hp = ev.get("hard_prediction_observation_only") if isinstance(ev.get("hard_prediction_observation_only"), dict) else {}
    fm_status = fm.get("status")
    clean_record = _cleanup_record(data)
    reasons: list[str] = []
    if status_pol != "positive":
        reasons.append(f"状态未显示通过: {status}")
    if ev.get("decision") != "OUT_OF_DOMAIN_FALLBACK_TO_REAL_SIMULATION":
        reasons.append(f"decision={ev.get('decision')}")
    if _to_bool(ev.get("fallback_to_real_simulation")) is not True:
        reasons.append("fallback_to_real_simulation 非 true")
    if _to_bool(fd.get("in_domain")) is not False:
        reasons.append("feature_domain.in_domain 非 false（OOD 未被特征域拒绝）")
    if _to_bool(rd.get("in_domain")) is not False:
        reasons.append("raw_param_domain.in_domain 非 false（OOD 未被原始参数域拒绝）")
    if _to_bool(ev.get("domain_gate_effective")) is not True:
        reasons.append("domain_gate_effective 非 true")
    if _to_bool(ev.get("domain_gate_failure")) is True:
        reasons.append("domain_gate_failure=true")
    if _classify_status_text(str(fm_status or "")) != "positive":
        reasons.append(f"FEMM 目标状态未通过: {fm_status}")
    if _to_bool(fm.get("converged")) is not True:
        reasons.append("FEMM 未收敛")
    if _to_bool(fm_kcl.get("kcl_residual_pass")) is not True or _to_bool(fm_kcl.get("current_residual_pass")) is not True:
        reasons.append("FEMM KCL/电流残差未通过")
    fail = _failure_notes(data, 2)
    if fail:
        reasons.append("失败/错误字段: " + "; ".join(fail[:3]))
    verified = not reasons and status_pol == "positive"
    metrics: dict[str, Any] = {
        "model": "via-coupon-kgeom-dc v{} / ood check".format(ev.get("version") or "?"),
        "subkind": "ood_family_check_v015",
        "check_id": data.get("check_id"),
        "record_status": status,
        "status_texts": [str(status)] if status else None,
        "hardware_status": data.get("hardware_status") if isinstance(data.get("hardware_status"), str) else None,
        "ood_family": ood.get("family"),
        "coupon_id": ood.get("coupon_id"),
        "decision": ev.get("decision"),
        "fallback_to_real_simulation": _to_bool(ev.get("fallback_to_real_simulation")),
        "domain_gate_effective": _to_bool(ev.get("domain_gate_effective")),
        "domain_gate_failure": _to_bool(ev.get("domain_gate_failure")),
        "feature_domain": {
            "in_domain": _to_bool(fd.get("in_domain")),
            "outside_z": fd.get("outside_z"),
            "outside_z_limit": fd.get("outside_z_limit"),
            "outside_features": fd.get("outside_features"),
            "n_training_samples_used": fd.get("n_training_samples_used"),
        },
        "raw_param_domain": {
            "in_domain": _to_bool(rd.get("in_domain")),
            "outside": rd.get("outside"),
            "n_outside": rd.get("n_outside"),
        },
        "hard_prediction_observation_only": {
            "k_geom_pred": hp.get("k_geom_pred"),
            "k_geom_std": hp.get("k_geom_std"),
            "would_be_used": _to_bool(hp.get("would_be_used")),
            "usable_for_design": _to_bool(hp.get("usable_for_design")),
            "rel_error_pct": hp.get("rel_error_pct"),
            "in_domain": _to_bool(hp.get("in_domain")),
        },
        "v003_evaluation": {
            "model_id": ev.get("model_id"),
            "version": ev.get("version"),
            "loaded_read_only": _to_bool(ev.get("loaded_read_only")),
            "refit": _to_bool(ev.get("refit")),
            "model_files_unchanged_after_evaluation": _to_bool(ev.get("model_files_unchanged_after_evaluation")),
        },
        "femm_target": {
            "status": fm_status,
            "solver_status": fm.get("solver_status"),
            "converged": _to_bool(fm.get("converged")),
            "tier": fm.get("tier"),
            "k_geom_total": fmet.get("geometry_factor_total"),
            "k_geom_sheet": fmet.get("geometry_factor_sheet"),
            "sharing_factor": fmet.get("sharing_factor"),
            "r_total_eff_ohm": fmet.get("r_total_eff_ohm"),
            "kcl_via_residual_rel": fmet.get("kcl_via_residual_rel"),
            "i_in_residual_rel": fmet.get("i_in_residual_rel"),
            "mesh_nodes": fm_mesh.get("reported_nodes"),
            "mesh_elements": fm_mesh.get("reported_elements"),
            "elapsed_s": fm.get("elapsed_s"),
        },
        "k_geom_target_femm": fmet.get("geometry_factor_total"),
        "k_geom_pred_observation_only": hp.get("k_geom_pred"),
        "hard_prediction_rel_error_pct": hp.get("rel_error_pct"),
        "would_be_used": _to_bool(hp.get("would_be_used")),
        "failure_reasons": [],
        "cleanup_ok": clean_record.get("ok") if clean_record else None,
        "cleanup_record": clean_record,
        "timestamps": _timestamps_section(data, 2),
        "limitations": _limitations_list(data, 4),
    }
    notes = list(reasons)
    if verified and _is_number(fmet.get("geometry_factor_total")):
        notes.append(
            "v003 适用域门禁正确拒绝未见几何族 {} 并回退真实 FEMM（feature in_domain={}, outside_z={}; raw in_domain={}, outside={}）；"
            "FEMM K_geom={:.6g}, KCL 残差={:.3g}".format(
                ood.get("family"),
                fd.get("in_domain"),
                fd.get("outside_z"),
                rd.get("in_domain"),
                rd.get("outside"),
                float(fmet["geometry_factor_total"]),
                float(fmet.get("kcl_via_residual_rel") or 0.0),
            )
        )
    if _is_number(hp.get("k_geom_pred")):
        notes.append(
            "硬预测 K_pred={:.4f}（would_be_used={}, usable_for_design={}）相对 FEMM 偏差 {:+.3f}% 仅观察记录，不构成模型精度声明".format(
                float(hp["k_geom_pred"]),
                hp.get("would_be_used"),
                hp.get("usable_for_design"),
                float(hp.get("rel_error_pct") or 0.0),
            )
        )
    if clean_record:
        notes.append(
            "临时 raw 已哈希清理: {} 文件 / {} B (deleted={})".format(
                clean_record.get("files"), clean_record.get("bytes"), clean_record.get("ok")
            )
        )
    for lim in (_limitations_list(data, 1) or []):
        if lim not in notes:
            notes.append(lim)
    return (STATUS_VERIFIED if verified else STATUS_UNVERIFIED), metrics, notes


def _assess_core_loss_examples(data: Any) -> tuple[str, dict[str, Any], list[str]]:
    if not isinstance(data, dict):
        return STATUS_UNVERIFIED, {"json_type": type(data).__name__}, ["顶层不是对象"]
    ds = data.get("dataset") if isinstance(data.get("dataset"), dict) else {}
    summary = data.get("summary") if isinstance(data.get("summary"), dict) else {}
    examples_in = data.get("examples") if isinstance(data.get("examples"), list) else []
    examples: list[dict[str, Any]] = []
    for e in examples_in:
        if not isinstance(e, dict):
            continue
        row = {
            k: e.get(k)
            for k in (
                "example_id",
                "category",
                "status",
                "material",
                "record_id",
                "f_hz",
                "b_pk_t",
                "temp_c",
                "pv_w_m3",
                "k_si",
                "alpha",
                "beta",
                "extrapolation",
                "allow_extrapolation",
                "verification_status",
            )
            if k in e
        }
        if isinstance(e.get("extrapolation_reasons"), list):
            row["extrapolation_reasons"] = [str(x)[:110] for x in e["extrapolation_reasons"]][:4]
        if isinstance(e.get("warnings"), list):
            row["warnings_count"] = len(e["warnings"])
        examples.append(row)
    metrics: dict[str, Any] = {
        "model": "core_loss_examples_v015",
        "subkind": "core_loss_examples_v015",
        "generated_by": data.get("generated_by") if isinstance(data.get("generated_by"), str) else None,
        "dataset": {
            "path": ds.get("path"),
            "record_count": ds.get("record_count"),
            "materials": ds.get("materials"),
            "sha256": ds.get("sha256"),
        }
        if ds
        else None,
        "summary": {
            k: summary.get(k)
            for k in (
                "total",
                "computed",
                "computed_in_domain",
                "computed_extrapolation",
                "rejected",
                "all_outcomes_match_expectations",
            )
            if k in summary
        },
        "examples": examples[:8],
        "values": {
            e.get("example_id"): e.get("pv_w_m3")
            for e in examples_in
            if isinstance(e, dict) and e.get("example_id") and _is_number(e.get("pv_w_m3"))
        }
        or None,
        "failure_reasons": [],
        "cleanup_record": None,
        "timestamps": _timestamps_section(data, 2),
        "limitations": _limitations_list(data, 4),
    }
    notes = [
        "L0 研究示例（非求解器新运行；使用 v013 厂商提取数据集，非验证设计输入、非材料数据验证、非设计放行）",
        "示例 {n}: in-domain {i} / 显式外推 {e} / 拒绝 {r}；all_outcomes_match_expectations={ok}".format(
            n=summary.get("total"),
            i=summary.get("computed_in_domain"),
            e=summary.get("computed_extrapolation"),
            r=summary.get("rejected"),
            ok=summary.get("all_outcomes_match_expectations"),
        ),
    ]
    for lim in (_limitations_list(data, 1) or []):
        if lim not in notes:
            notes.append(lim)
    return STATUS_UNVERIFIED, metrics, notes


def _assess_femm_ac_airbox(data: Any) -> tuple[str, dict[str, Any], list[str]]:
    if not isinstance(data, dict):
        return STATUS_UNVERIFIED, {"json_type": type(data).__name__}, ["顶层不是对象"]
    texts, pos_status, neg_status = _status_summary(data, max_dict_depth=1)
    flags, _pf, neg_flags = _flag_summary(data, VERIFIED_FLAG_KEYS, max_dict_depth=1)
    fail = _failure_notes(data, max_dict_depth=1)
    s = data.get("summary") if isinstance(data.get("summary"), dict) else {}
    wt = s.get("width_trend") if isinstance(s.get("width_trend"), dict) else {}
    bs = s.get("box_sensitivity") if isinstance(s.get("box_sensitivity"), dict) else {}
    expanded = bs.get("expanded_vs_standard") if isinstance(bs.get("expanded_vs_standard"), dict) else {}
    extra = bs.get("extra_large_vs_standard") if isinstance(bs.get("extra_large_vs_standard"), dict) else {}
    ex_vs_exp = bs.get("extra_large_vs_expanded") if isinstance(bs.get("extra_large_vs_expanded"), dict) else {}
    checks_in = s.get("checks") if isinstance(s.get("checks"), dict) else {}
    errors = data.get("errors") if isinstance(data.get("errors"), list) else []
    cases = data.get("cases") if isinstance(data.get("cases"), list) else []
    freqs = sorted({float(c["frequency_hz"]) for c in cases if isinstance(c, dict) and _is_number(c.get("frequency_hz"))})
    v014 = wt.get("v014") if isinstance(wt.get("v014"), dict) else {}
    std14 = s.get("standard_vs_v014") if isinstance(s.get("standard_vs_v014"), dict) else {}
    cleanup_record = _cleanup_record(data)
    cleanup_ok = _femm_ac_cleanup_ok(data, cleanup_record)
    key_results = {
        "cases_planned": s.get("cases_planned"),
        "solves_planned": s.get("solves_planned"),
        "solves_recorded": s.get("solves_recorded"),
        "solves_solved": s.get("solves_solved"),
        "solves_passed_checks": s.get("solves_passed_checks"),
        "boxes": [b.get("box_id") for b in (s.get("box_chain") or []) if isinstance(b, dict)],
        "expanded_60x40_max_abs_rel_change_r_ac": expanded.get("max_abs_rel_change_r_ac"),
        "expanded_60x40_max_abs_rel_change_case": expanded.get("max_abs_rel_change_r_ac_case"),
        "extra_large_80x50_max_abs_rel_change_r_ac": extra.get("max_abs_rel_change_r_ac"),
        "extra_large_vs_expanded_max_abs_rel_change_r_ac": ex_vs_exp.get("max_abs_rel_change_r_ac"),
        "any_abs_gt_minor": bool(expanded.get("any_abs_gt_minor") or extra.get("any_abs_gt_minor")),
        "any_abs_gt_material": bool(expanded.get("any_abs_gt_material") or extra.get("any_abs_gt_material")),
        "width_trend_robust_to_airbox": _to_bool(wt.get("width_trend_robust_to_airbox")),
        "width_trend_v014_pairs_checked": v014.get("pairs_checked"),
        "width_trend_v014_wider_higher_pairs": v014.get("pairs_wider_higher"),
        "standard_vs_v014_max_abs_rel_diff": std14.get("max_abs_rel_diff_r_ac"),
    }
    checks_out = {
        k: checks_in.get(k)
        for k in (
            "max_kcl_current_residual_rel",
            "max_kcl_block_current_residual_rel",
            "max_power_identity_rel",
            "all_solved_runs_passed",
        )
        if k in checks_in
    }
    reasons: list[str] = []
    if neg_status:
        reasons.append("状态未通过: " + ", ".join(texts[:3]))
    if neg_flags:
        reasons.append("verified 标志为 false: " + ", ".join(neg_flags))
    if fail:
        reasons.append("失败/错误字段: " + "; ".join(fail[:3]))
    if errors:
        reasons.append(f"errors 非空({len(errors)})")
    planned, recorded, solved, passed = (
        s.get("solves_planned"),
        s.get("solves_recorded"),
        s.get("solves_solved"),
        s.get("solves_passed_checks"),
    )
    if not (
        _is_number(planned)
        and _is_number(recorded)
        and _is_number(solved)
        and _is_number(passed)
        and int(planned) > 0
        and int(planned) == int(recorded) == int(solved) == int(passed)
    ):
        reasons.append("(case, box) 求解/校验数量不完整或为 0")
    if _to_bool(checks_in.get("all_solved_runs_passed")) is not True:
        reasons.append("checks.all_solved_runs_passed 非 true")
    if key_results["width_trend_robust_to_airbox"] is not True:
        reasons.append("width_trend_robust_to_airbox 非 true")
    if cleanup_ok is False:
        reasons.append("清理信息异常")
    positive = pos_status or any(v is True for v in flags.values())
    if not positive:
        reasons.append("缺少 VERIFIED/PASSED 证据")
    verified = positive and not reasons
    metrics: dict[str, Any] = {
        **_femm_ac_common(data, str(data.get("study_id") or "femm_ac_airbox_sensitivity_v015"), "airbox_sensitivity_v015", texts),
        "study_id": data.get("study_id"),
        "frequencies_hz": freqs or None,
        "key_results": key_results,
        "checks": checks_out or None,
        "mesh": s.get("mesh"),
        "cleanup_ok": cleanup_ok,
        "failure_reasons": [],
    }
    notes = list(reasons)
    if cleanup_record:
        notes.append(f"清理: {cleanup_record.get('files')} 文件 / {cleanup_record.get('bytes')} B")
    for lim in (_limitations_list(data, 1) or []):
        if lim not in notes:
            notes.append(lim)
    return (STATUS_VERIFIED if verified else STATUS_UNVERIFIED), metrics, notes


def _assess_femm_ac_mesh_conv(data: Any) -> tuple[str, dict[str, Any], list[str]]:
    if not isinstance(data, dict):
        return STATUS_UNVERIFIED, {"json_type": type(data).__name__}, ["顶层不是对象"]
    texts, pos_status, neg_status = _status_summary(data, max_dict_depth=1)
    flags, _pf, neg_flags = _flag_summary(data, VERIFIED_FLAG_KEYS, max_dict_depth=1)
    fail = _failure_notes(data, max_dict_depth=1)
    s = data.get("summary") if isinstance(data.get("summary"), dict) else {}
    by_case_in = s.get("by_case") if isinstance(s.get("by_case"), dict) else {}
    checks_in = s.get("checks") if isinstance(s.get("checks"), dict) else {}
    errors = data.get("errors") if isinstance(data.get("errors"), list) else []
    by_case: list[dict[str, Any]] = []
    for cid, c in by_case_in.items():
        if not isinstance(c, dict):
            continue
        by_case.append(
            {
                "case_id": cid,
                "levels_planned": c.get("levels_planned"),
                "levels_recorded": c.get("levels_recorded"),
                "levels_solved": c.get("levels_solved"),
                "levels_valid": c.get("levels_valid"),
                "mesh_copper_levels_mm": c.get("mesh_copper_levels_mm"),
                "nodes": c.get("nodes"),
                "elements": c.get("elements"),
                "r_ac_ohm": c.get("r_ac_ohm"),
                "r_ac_over_r_dc": c.get("r_ac_over_r_dc"),
                "finest_two_from_mesh_mm": c.get("finest_two_from_mesh_mm"),
                "finest_two_to_mesh_mm": c.get("finest_two_to_mesh_mm"),
                "finest_two_abs_rel_change": c.get("finest_two_abs_rel_change"),
                "converged": c.get("converged"),
                "mesh_refinement_effective": c.get("mesh_refinement_effective"),
            }
        )
    cases = data.get("cases") if isinstance(data.get("cases"), list) else []
    freqs = sorted({float(c["frequency_hz"]) for c in cases if isinstance(c, dict) and _is_number(c.get("frequency_hz"))})
    cleanup_record = _cleanup_record(data)
    cleanup_ok = _femm_ac_cleanup_ok(data, cleanup_record)
    threshold = s.get("convergence_threshold_rel")
    max_change = s.get("max_finest_two_abs_rel_change")
    key_results = {
        "cases": s.get("cases"),
        "cases_converged": s.get("cases_converged"),
        "cases_mesh_refinement_effective": s.get("cases_mesh_refinement_effective"),
        "all_cases_converged": _to_bool(s.get("all_cases_converged")),
        "all_cases_mesh_refinement_effective": _to_bool(s.get("all_cases_mesh_refinement_effective")),
        "convergence_threshold_rel": threshold,
        "max_finest_two_abs_rel_change": max_change,
        "by_case": by_case,
    }
    checks_out = {
        k: checks_in.get(k)
        for k in (
            "max_kcl_current_residual_rel",
            "max_kcl_block_current_residual_rel",
            "max_power_identity_rel",
            "max_vi_consistency_rel",
            "all_solved_levels_passed",
        )
        if k in checks_in
    }
    reasons: list[str] = []
    if neg_status:
        reasons.append("状态未通过: " + ", ".join(texts[:3]))
    if neg_flags:
        reasons.append("verified 标志为 false: " + ", ".join(neg_flags))
    if fail:
        reasons.append("失败/错误字段: " + "; ".join(fail[:3]))
    if errors:
        reasons.append(f"errors 非空({len(errors)})")
    if _to_bool(s.get("all_cases_converged")) is not True:
        reasons.append("all_cases_converged 非 true")
    if _to_bool(s.get("all_cases_mesh_refinement_effective")) is not True:
        reasons.append("all_cases_mesh_refinement_effective 非 true")
    if _to_bool(checks_in.get("all_solved_levels_passed")) is not True:
        reasons.append("checks.all_solved_levels_passed 非 true")
    if _is_number(threshold) and _is_number(max_change) and float(max_change) > float(threshold):
        reasons.append(f"最细两档变化 {max_change} 超过阈值 {threshold}")
    if not (by_case and all(c.get("levels_valid") == c.get("levels_planned") for c in by_case)):
        reasons.append("网格层级数量不完整")
    if cleanup_ok is False:
        reasons.append("清理信息异常")
    positive = pos_status or any(v is True for v in flags.values())
    if not positive:
        reasons.append("缺少 VERIFIED/PASSED 证据")
    verified = positive and not reasons
    metrics: dict[str, Any] = {
        **_femm_ac_common(data, str(data.get("study_id") or "femm_ac_mesh_convergence_v015"), "mesh_convergence_v015", texts),
        "study_id": data.get("study_id"),
        "frequencies_hz": freqs or None,
        "key_results": key_results,
        "checks": checks_out or None,
        "cleanup_ok": cleanup_ok,
        "failure_reasons": [],
    }
    notes = list(reasons)
    if by_case:
        notes.append(
            "铜网格收敛: {} case × 4 档；最细两档 |ΔR_ac|: {}；阈值 {}".format(
                len(by_case),
                ", ".join(
                    "{}={:.3%}".format(c["case_id"], float(c["finest_two_abs_rel_change"]))
                    for c in by_case
                    if isinstance(c.get("case_id"), str) and _is_number(c.get("finest_two_abs_rel_change"))
                ),
                threshold,
            )
        )
    if cleanup_record:
        notes.append(f"清理: {cleanup_record.get('files')} 文件 / {cleanup_record.get('bytes')} B")
    for lim in (_limitations_list(data, 1) or []):
        if lim not in notes:
            notes.append(lim)
    return (STATUS_VERIFIED if verified else STATUS_UNVERIFIED), metrics, notes


def _assess_femm_ac_multilayer(data: Any) -> tuple[str, dict[str, Any], list[str]]:
    if not isinstance(data, dict):
        return STATUS_UNVERIFIED, {"json_type": type(data).__name__}, ["顶层不是对象"]
    texts, pos_status, neg_status = _status_summary(data, max_dict_depth=1)
    flags, _pf, neg_flags = _flag_summary(data, VERIFIED_FLAG_KEYS, max_dict_depth=1)
    fail = _failure_notes(data, max_dict_depth=1)
    s = data.get("summary") if isinstance(data.get("summary"), dict) else {}
    comp = s.get("comparison") if isinstance(s.get("comparison"), dict) else {}
    byf = comp.get("by_frequency_khz") if isinstance(comp.get("by_frequency_khz"), dict) else {}
    checks_in = s.get("checks") if isinstance(s.get("checks"), dict) else {}
    mesh_chk = s.get("mesh_check") if isinstance(s.get("mesh_check"), dict) else {}
    errors = data.get("errors") if isinstance(data.get("errors"), list) else []
    cases = data.get("cases") if isinstance(data.get("cases"), list) else []
    freqs = sorted({float(c["frequency_hz"]) for c in cases if isinstance(c, dict) and _is_number(c.get("frequency_hz"))})
    f_r: dict[str, Any] = {}
    for fk, v in byf.items():
        if not isinstance(v, dict):
            continue
        femm = v.get("femm") if isinstance(v.get("femm"), dict) else {}
        dow = v.get("dowell") if isinstance(v.get("dowell"), dict) else {}
        fb = femm.get("block") if isinstance(femm.get("block"), dict) else {}
        fi = femm.get("interleaved") if isinstance(femm.get("interleaved"), dict) else {}
        db = dow.get("block") if isinstance(dow.get("block"), dict) else {}
        di = dow.get("interleaved") if isinstance(dow.get("interleaved"), dict) else {}
        nums = [fb.get("f_r_total"), fi.get("f_r_total"), db.get("f_r_total"), di.get("f_r_total")]
        below_both = (
            bool(float(fb["f_r_total"]) < float(db["f_r_total"]) and float(fi["f_r_total"]) < float(di["f_r_total"]))
            if all(_is_number(x) for x in nums)
            else None
        )
        f_r[str(fk)] = {
            "femm_block_f_r": fb.get("f_r_total"),
            "femm_interleaved_f_r": fi.get("f_r_total"),
            "dowell_block_f_r": db.get("f_r_total"),
            "dowell_interleaved_f_r": di.get("f_r_total"),
            "femm_interleaved_reduction_pct": femm.get("interleaved_reduction_pct"),
            "dowell_interleaved_reduction_pct": dow.get("interleaved_reduction_pct"),
            "femm_below_dowell_both": below_both,
            "femm_block_r_ac_total_ohm": fb.get("r_ac_total_ohm"),
            "femm_interleaved_r_ac_total_ohm": fi.get("r_ac_total_ohm"),
            "femm_block_p_total_w": fb.get("p_total_w"),
            "femm_interleaved_p_total_w": fi.get("p_total_w"),
        }
    pairs = mesh_chk.get("pairs") if isinstance(mesh_chk.get("pairs"), list) else []
    max_layer_rel = max(
        (
            float(p["max_abs_rel_diff_per_layer_r_ac"])
            for p in pairs
            if isinstance(p, dict) and _is_number(p.get("max_abs_rel_diff_per_layer_r_ac"))
        ),
        default=None,
    )
    max_total_rel = max(
        (
            float(p["rel_diff_r_ac_total_coarse_vs_fine"])
            for p in pairs
            if isinstance(p, dict) and _is_number(p.get("rel_diff_r_ac_total_coarse_vs_fine"))
        ),
        default=None,
    )
    cleanup_record = _cleanup_record(data)
    cleanup_ok = _femm_ac_cleanup_ok(data, cleanup_record)
    key_results = {
        "cases_recorded": s.get("cases_recorded"),
        "cases_solved": s.get("cases_solved"),
        "cases_passed_checks": s.get("cases_passed_checks"),
        "f_r_by_frequency_khz": f_r,
        "mesh_check": {
            "tolerance": mesh_chk.get("tolerance"),
            "all_within_limit": _to_bool(mesh_chk.get("all_within_limit")),
            "max_abs_rel_diff_per_layer_r_ac": max_layer_rel,
            "max_rel_diff_r_ac_total_coarse_vs_fine": max_total_rel,
        },
        "topology_trend": comp.get("topology_trend") if isinstance(comp.get("topology_trend"), dict) else None,
    }
    checks_out = {
        k: checks_in.get(k)
        for k in (
            "max_current_residual_rel",
            "max_net_ampturn_residual_rel",
            "max_block_current_residual_rel",
            "max_net_block_current_residual_rel",
            "max_power_identity_total_rel",
            "all_solved_cases_passed",
            "all_per_layer_loss_positive",
            "all_per_layer_f_r_ge_one",
        )
        if k in checks_in
    }
    recorded, solved, passed = s.get("cases_recorded"), s.get("cases_solved"), s.get("cases_passed_checks")
    reasons: list[str] = []
    if neg_status:
        reasons.append("状态未通过: " + ", ".join(texts[:3]))
    if neg_flags:
        reasons.append("verified 标志为 false: " + ", ".join(neg_flags))
    if fail:
        reasons.append("失败/错误字段: " + "; ".join(fail[:3]))
    if errors:
        reasons.append(f"errors 非空({len(errors)})")
    if not (
        _is_number(recorded)
        and _is_number(solved)
        and _is_number(passed)
        and int(recorded) > 0
        and int(recorded) == int(solved) == int(passed)
    ):
        reasons.append("求解/校验数量不完整或为 0")
    if _to_bool(checks_in.get("all_solved_cases_passed")) is not True:
        reasons.append("checks.all_solved_cases_passed 非 true")
    if _to_bool(mesh_chk.get("all_within_limit")) is not True:
        reasons.append("mesh_check.all_within_limit 非 true")
    if cleanup_ok is False:
        reasons.append("清理信息异常")
    positive = pos_status or any(v is True for v in flags.values())
    if not positive:
        reasons.append("缺少 VERIFIED/PASSED 证据")
    verified = positive and not reasons
    metrics: dict[str, Any] = {
        **_femm_ac_common(data, str(data.get("scan_id") or "femm_ac_multilayer_scan_v015"), "multilayer_scan_v015", texts),
        "scan_id": data.get("scan_id"),
        "frequencies_hz": freqs or None,
        "key_results": key_results,
        "checks": checks_out or None,
        "cleanup_ok": cleanup_ok,
        "failure_reasons": [],
    }
    notes = list(reasons)
    if cleanup_record and cleanup_record.get("prior_attempts"):
        pa = cleanup_record["prior_attempts"][0]
        notes.append(
            "另有 1 次先前已解算尝试在清单收集阶段 MemoryError，已哈希清理 {} 文件 / {} B（不影响本次 {} 求解；见 raw_cleanup.prior_failed_attempts）".format(
                pa.get("files"), pa.get("bytes"), recorded
            )
        )
    for fk in sorted(f_r):
        d = f_r[fk]
        if _is_number(d.get("femm_block_f_r")) and _is_number(d.get("femm_interleaved_f_r")):
            notes.append(
                "{} kHz: block F_R={:.4g} vs interleaved {:.4g} (FEMM)；Dowell block {:.4g} vs interleaved {:.4g}；FEMM 绝对 F_R 低于 Dowell={}".format(
                    fk,
                    float(d["femm_block_f_r"]),
                    float(d["femm_interleaved_f_r"]),
                    float(d.get("dowell_block_f_r") or float("nan")),
                    float(d.get("dowell_interleaved_f_r") or float("nan")),
                    d.get("femm_below_dowell_both"),
                )
            )
    for lim in (_limitations_list(data, 1) or []):
        if lim not in notes:
            notes.append(lim)
    return (STATUS_VERIFIED if verified else STATUS_UNVERIFIED), metrics, notes


def _assess_femm_ac_two_foil(data: Any) -> tuple[str, dict[str, Any], list[str]]:
    if not isinstance(data, dict):
        return STATUS_UNVERIFIED, {"json_type": type(data).__name__}, ["顶层不是对象"]
    texts, pos_status, neg_status = _status_summary(data, max_dict_depth=1)
    flags, _pf, neg_flags = _flag_summary(data, VERIFIED_FLAG_KEYS, max_dict_depth=1)
    fail = _failure_notes(data, max_dict_depth=1)
    mc = data.get("maxwell_3d_comparison") if isinstance(data.get("maxwell_3d_comparison"), dict) else {}
    rows_in = mc.get("rows") if isinstance(mc.get("rows"), list) else []
    rows: list[dict[str, Any]] = []
    for r in rows_in:
        if not isinstance(r, dict):
            continue
        fp = r.get("femm_2d_per_foil") if isinstance(r.get("femm_2d_per_foil"), dict) else {}
        mp = r.get("maxwell_3d_per_foil") if isinstance(r.get("maxwell_3d_per_foil"), dict) else {}
        cmp_ = r.get("femm_vs_maxwell_3d") if isinstance(r.get("femm_vs_maxwell_3d"), dict) else {}
        rel = cmp_.get("r_ac_over_r_dc_rel_diff")
        rows.append(
            {
                "frequency_hz": r.get("frequency_hz"),
                "femm_case_id": r.get("femm_case_id"),
                "femm_r_ac_over_r_dc": fp.get("r_ac_over_r_dc"),
                "maxwell_r_ac_over_r_dc": mp.get("r_ac_over_r_dc"),
                "r_ac_over_r_dc_rel_diff": rel,
                "rel_diff_pct": round(float(rel) * 100.0, 4) if _is_number(rel) else None,
                "within_10pct": _to_bool(cmp_.get("within_10pct")),
                "femm_r_ac_mean_ohm": fp.get("r_ac_mean_ohm"),
                "maxwell_r_ac_ohm": mp.get("r_ac_ohm"),
                "femm_r_dc_analytic_ohm": fp.get("r_dc_analytic_ohm"),
                "maxwell_r_dc_ohm": mp.get("r_dc_ohm"),
            }
        )
    sm = mc.get("summary") if isinstance(mc.get("summary"), dict) else {}
    checks_in = data.get("validation_checks") if isinstance(data.get("validation_checks"), list) else []
    failed_gating: list[str] = []
    failed_nongating: list[str] = []
    checks_total = 0
    for c in checks_in:
        if not isinstance(c, dict):
            continue
        b = _to_bool(c.get("passed"))
        if b is None:
            continue
        checks_total += 1
        if b is False:
            nm = str(c.get("name") or "check")
            if c.get("gating") is False:
                failed_nongating.append(nm)
            else:
                failed_gating.append(nm)
    cases = data.get("cases") if isinstance(data.get("cases"), list) else []
    errors = data.get("errors") if isinstance(data.get("errors"), list) else []
    cleanup_record = _cleanup_record(data)
    cleanup_ok = _femm_ac_cleanup_ok(data, cleanup_record)
    key_results = {
        "cases": len(cases),
        "maxwell_comparison": rows[:4],
        "max_abs_rel_diff_femm_vs_maxwell_r_ac_over_r_dc": sm.get("max_abs_rel_diff_femm_vs_maxwell_r_ac_over_r_dc"),
        "within_10pct_both_frequencies": _to_bool(sm.get("within_10pct_both_frequencies")),
        "max_abs_rel_diff_femm_vs_dowell_m1": sm.get("max_abs_rel_diff_femm_vs_dowell_m1"),
        "max_abs_rel_diff_maxwell_vs_dowell_m1": sm.get("max_abs_rel_diff_maxwell_vs_dowell_m1"),
        "validation_checks_total": checks_total,
    }
    reasons: list[str] = []
    if neg_status:
        reasons.append("状态未通过: " + ", ".join(texts[:3]))
    if neg_flags:
        reasons.append("verified 标志为 false: " + ", ".join(neg_flags))
    if fail:
        reasons.append("失败/错误字段: " + "; ".join(fail[:3]))
    if errors:
        reasons.append(f"errors 非空({len(errors)})")
    if failed_gating:
        reasons.append("门控校验未通过: " + ", ".join(failed_gating[:4]))
    if not cases:
        reasons.append("无 cases 记录")
    if len(rows) < 2:
        reasons.append("缺少 100/400 kHz 两个 Maxwell 对比点")
    if cleanup_ok is False:
        reasons.append("清理信息异常")
    positive = pos_status or any(v is True for v in flags.values())
    if not positive:
        reasons.append("缺少 VERIFIED/PASSED 证据")
    verified = positive and not reasons
    freqs = sorted({float(r["frequency_hz"]) for r in rows if _is_number(r.get("frequency_hz"))})
    metrics: dict[str, Any] = {
        **_femm_ac_common(data, str(data.get("record_id") or "femm_ac_two_foil_proximity_v015"), "two_foil_proximity_v015", texts),
        "record_id": data.get("record_id"),
        "frequencies_hz": freqs or None,
        "key_results": key_results,
        "validation_checks_total": checks_total or None,
        "validation_checks_failed": failed_gating or None,
        "validation_checks_failed_nongating": failed_nongating or None,
        "checks": {"gating_failed": failed_gating or None},
        "cleanup_ok": cleanup_ok,
        "failure_reasons": [],
    }
    notes = list(reasons)
    if checks_total:
        notes.append(f"校验 {checks_total - len(failed_gating)}/{checks_total} 通过（门控失败 {len(failed_gating)}）")
    for r in rows[:2]:
        if _is_number(r.get("femm_r_ac_over_r_dc")) and _is_number(r.get("maxwell_r_ac_over_r_dc")):
            notes.append(
                "{}: FEMM 每片 R_ac/R_dc={:.4g} vs Maxwell 3-D {:.4g} ({:+.2f}%)".format(
                    _fmt_freq([r.get("frequency_hz")]),
                    float(r["femm_r_ac_over_r_dc"]),
                    float(r["maxwell_r_ac_over_r_dc"]),
                    float(r.get("rel_diff_pct") or 0.0),
                )
            )
    if cleanup_record:
        notes.append(f"清理: {cleanup_record.get('files')} 文件 / {cleanup_record.get('bytes')} B")
    for lim in (_limitations_list(data, 1) or []):
        if lim not in notes:
            notes.append(lim)
    return (STATUS_VERIFIED if verified else STATUS_UNVERIFIED), metrics, notes


def _assess_femm_ac_dispatch(path: Path, data: Any) -> tuple[str, dict[str, Any], list[str]]:
    if isinstance(data, dict):
        sid = str(
            data.get("study_id") or data.get("scan_id") or data.get("record_id") or data.get("probe_id") or ""
        )
        name = path.name
        if sid == "femm_ac_airbox_sensitivity_v015" or "airbox_sensitivity_v015" in name:
            return _assess_femm_ac_airbox(data)
        if sid == "femm_ac_mesh_convergence_v015" or "mesh_convergence_v015" in name:
            return _assess_femm_ac_mesh_conv(data)
        if sid == "femm_ac_multilayer_scan_v015" or "multilayer_scan_v015" in name:
            return _assess_femm_ac_multilayer(data)
        if sid == "femm_ac_two_foil_proximity_v015" or "two_foil_proximity_v015" in name:
            return _assess_femm_ac_two_foil(data)
        status, metrics, notes = _assess_femm_ac(data)
        if name.endswith("_v016.json") or name.endswith("_v017.json"):
            sub = name[:-5]
            metrics["subkind"] = sub
            kr = _v016_key_results(data)
            if kr:
                metrics["key_results"] = kr
            errs = data.get("errors") if isinstance(data.get("errors"), list) else []
            msgs: list[str] = []
            for e in errs[:16]:
                if isinstance(e, dict):
                    m = _clip(e.get("message"), 130)
                elif isinstance(e, str):
                    m = _clip(e, 130)
                else:
                    m = None
                if m and m not in msgs:
                    msgs.append(m)
            if msgs:
                metrics["failure_reasons"] = msgs[:4]
            gate_fails = _v016_gate_failures(data, kr, msgs)
            if status == STATUS_VERIFIED and gate_fails:
                status = STATUS_UNVERIFIED
                notes = list(gate_fails) + list(notes)
            elif msgs:
                notes = list(notes)
                notes.insert(0, "错误示例: " + msgs[0])
            return status, metrics, notes
        return status, metrics, notes
    return _assess_femm_ac(data)


def _v016_gate_failures(data: dict[str, Any], kr: dict[str, Any], msgs: list[str]) -> list[str]:
    """Conservative extra gating before any optional V0.1.6 FEMM file may be VERIFIED."""
    fails: list[str] = []
    if msgs:
        fails.append(f"errors 非空({len(data.get('errors') or [])}): {msgs[0]}")
    s = data.get("summary") if isinstance(data.get("summary"), dict) else {}
    counts_issue = False
    for planned_k, solved_k, passed_k in (
        ("cases_recorded", "cases_solved", "cases_passed_checks"),
        ("runs_planned", "runs_solved", "runs_passed_checks"),
    ):
        if all(_is_number(s.get(k)) for k in (planned_k, solved_k, passed_k)):
            p, sv, pc = int(s[planned_k]), int(s[solved_k]), int(s[passed_k])
            if not (p > 0 and p == sv == pc):
                fails.append(f"{planned_k}={p}, {solved_k}={sv}, {passed_k}={pc} 不完整")
                counts_issue = True
    if not counts_issue and _is_number(s.get("runs_recorded")) and _is_number(s.get("runs_planned")):
        if int(s["runs_recorded"]) != int(s["runs_planned"]):
            fails.append(f"runs_recorded={s.get('runs_recorded')} != runs_planned={s.get('runs_planned')}")
    if kr.get("validation_checks_failed"):
        fails.append(f"validation_checks 失败 {kr.get('validation_checks_failed')} 项")
    if kr.get("validation_gating_failed"):
        fails.append("门控校验失败: " + ", ".join(str(x) for x in kr.get("validation_gating_failed")[:3]))
    if isinstance(kr.get("runs_count"), int) and isinstance(kr.get("runs_solved_count"), int):
        if kr["runs_count"] <= 0 or kr["runs_solved_count"] != kr["runs_count"]:
            fails.append(f"runs solved {kr['runs_solved_count']}/{kr['runs_count']}")
    if isinstance(kr.get("cases_count"), int) and isinstance(kr.get("cases_solved_count"), int):
        if kr["cases_count"] <= 0 or kr["cases_solved_count"] != kr["cases_count"]:
            fails.append(f"cases solved {kr['cases_solved_count']}/{kr['cases_count']}")
    if data.get("skipped_runs"):
        fails.append(f"skipped_runs 非空({len(data['skipped_runs'])})")
    checks = s.get("checks") if isinstance(s.get("checks"), dict) else None
    if isinstance(checks, dict):
        bad_flags = [k for k, v in checks.items() if isinstance(v, bool) and v is False and k != "limits"]
        if bad_flags:
            fails.append("summary.checks 含 false: " + ", ".join(bad_flags[:4]))
    cmc = kr.get("copper_mesh_convergence") or {}
    bad_conv = [k for k, v in cmc.items() if str(k).endswith(".converged") and v is False]
    if bad_conv:
        fails.append("铜网格未收敛: " + ", ".join(bad_conv[:3]))
    for key in ("air_mesh_sensitivity", "wide_box_sensitivity"):
        sub = kr.get(key) or {}
        if sub.get("passed") is False or sub.get("meets_threshold") is False:
            fails.append(f"{key} 未通过")
    rep = kr.get("reproducibility_vs_v015") or {}
    if rep.get("passed") is False:
        fails.append("reproducibility_vs_v015 未通过")
    return fails


def _v016_key_results(data: dict[str, Any]) -> dict[str, Any]:
    """Compact machine-readable key numbers for optional V0.1.6 FEMM AC study files."""
    out: dict[str, Any] = {}
    s = data.get("summary") if isinstance(data.get("summary"), dict) else {}
    for k in (
        "cases_recorded",
        "cases_solved",
        "cases_passed_checks",
        "runs_planned",
        "runs_recorded",
        "runs_solved",
        "runs_passed_checks",
        "required_runs_present",
        "required_runs_passed",
        "all_cases_converged",
        "all_cases_mesh_refinement_effective",
        "max_finest_two_abs_rel_change",
    ):
        if k in s:
            out[k] = s[k]
    for key in ("cases", "runs"):
        lst = data.get(key)
        if isinstance(lst, list):
            if key == "runs":
                out["runs_count"] = len(lst)
                out["runs_solved_count"] = sum(
                    1 for x in lst if isinstance(x, dict) and _to_bool(x.get("solved")) is True
                )
            elif key == "cases" and "cases_recorded" not in out:
                out["cases_count"] = len(lst)
                out["cases_solved_count"] = sum(
                    1 for x in lst if isinstance(x, dict) and _to_bool(x.get("solved")) is True
                )
    errors = data.get("errors") if isinstance(data.get("errors"), list) else []
    skipped = data.get("skipped_runs") if isinstance(data.get("skipped_runs"), list) else []
    out["errors_count"] = len(errors)
    if skipped:
        out["skipped_runs_count"] = len(skipped)
    mesh_noise = s.get("mesh_noise_summary") if isinstance(s.get("mesh_noise_summary"), dict) else {}
    if mesh_noise:
        out["mesh_noise_gating_ok"] = _to_bool(mesh_noise.get("mesh_noise_gating_ok"))
        out["mesh_noise_max_rel"] = mesh_noise.get("max_relative_difference")
    freq_mono = s.get("frequency_monotonic") if isinstance(s.get("frequency_monotonic"), dict) else {}
    if freq_mono:
        out["frequency_monotonic_all_ok"] = _to_bool(freq_mono.get("all_ok"))
        out["frequency_pairs"] = freq_mono.get("pairs_checked")
    vc = data.get("validation_checks")
    if isinstance(vc, list):
        failed = [c for c in vc if isinstance(c, dict) and c.get("passed") is False]
        gating_failed = [str(c.get("name")) for c in failed if c.get("gating") is not False]
        out["validation_checks_total"] = len(vc)
        out["validation_checks_failed"] = len(failed)
        if gating_failed:
            out["validation_gating_failed"] = gating_failed[:4]
    checks = s.get("checks") if isinstance(s.get("checks"), dict) else None
    if isinstance(checks, dict):
        for k in ("all_solved_runs_passed", "all_solved_cases_passed", "all_solved_levels_passed"):
            if k in checks:
                out[k] = checks[k]
        failed_flags = [
            k for k, v in checks.items() if isinstance(v, bool) and v is False and k != "limits"
        ]
        if failed_flags:
            out["checks_bool_failed"] = failed_flags[:4]
        out["max_residuals"] = {
            k: checks[k]
            for k in (
                "max_kcl_current_residual_rel",
                "max_kcl_block_current_residual_rel",
                "max_power_identity_rel",
                "max_current_residual_rel",
                "max_net_ampturn_residual_rel",
                "max_block_current_residual_rel",
                "max_power_identity_total_rel",
            )
            if k in checks
        } or None
    conv: dict[str, Any] = {}
    for p, k, v in _iter_dict_only(data, max_dict_depth=4):
        kl = k.lower()
        if _is_number(v) and any(
            t in kl for t in ("finest_two", "max_finest_two", "convergence_tol", "threshold_rel", "tolerance_rel")
        ):
            if len(conv) < 8 and p not in conv:
                conv[p] = v
    if conv:
        out["convergence_metrics"] = conv
    cmc = data.get("copper_mesh_convergence")
    if isinstance(cmc, dict):
        cmc_out: dict[str, Any] = {}
        for fk, fv in cmc.items():
            if isinstance(fv, dict):
                for k in (
                    "levels_planned",
                    "levels_recorded",
                    "levels_solved",
                    "levels_valid",
                    "finest_two_abs_rel_change",
                    "max_abs_rel_diff_per_layer_r_ac",
                    "converged",
                ):
                    if k in fv:
                        cmc_out[f"{fk}.{k}"] = fv[k]
        if cmc_out:
            out["copper_mesh_convergence"] = cmc_out
    for key in ("air_mesh_sensitivity", "wide_box_sensitivity"):
        v = data.get(key)
        if isinstance(v, dict):
            compact = {
                k: v.get(k)
                for k in ("available", "executed", "abs_rel_change", "meets_threshold", "passed", "threshold_rel")
                if k in v
            }
            if compact:
                out[key] = compact
    rep = data.get("reproducibility_vs_v015")
    if isinstance(rep, dict):
        out["reproducibility_vs_v015"] = {
            k: rep.get(k)
            for k in (
                "available",
                "passed",
                "tolerance_rel",
                "max_abs_rel_diff_r_ac_foil",
                "max_abs_rel_diff_r_ac_mean",
            )
            if k in rep
        }
    m3 = data.get("maxwell_3d_comparison")
    if isinstance(m3, dict):
        out["maxwell_3d_comparison"] = {
            k: m3.get(k)
            for k in ("available", "max_abs_rel_diff_r_ac_over_r_dc", "all_within_10pct")
            if k in m3
        }
    return out


# ---------------------------------------------------------------------------
# datasets / docs
# ---------------------------------------------------------------------------

PROVENANCE_KEYS = {
    "provenance",
    "source",
    "data_source",
    "source_tier",
    "tier",
    "evidence_tier",
    "origin",
    "lineage",
    "evidence",
    "solver",
    "solver_version",
    "geometry_version",
    "material_version",
    "operating_point_version",
    "run_id",
    "generated_by",
    "artifact",
    "artifact_path",
    "provenance_id",
    "experiment_id",
    "created_by",
    # common provenance/source-record fields in literature/Zotero datasets
    "source_api",
    "source_type",
    "source_url",
    "source_id",
    "retrieved_at",
    "collected_at",
    "doi",
    "openalex_id",
    "zotero_key",
    "attachment_key",
    "pdf_sha256",
}


def _nonempty_value(v: Any) -> bool:
    if v is None:
        return False
    if isinstance(v, str):
        return bool(v.strip())
    if isinstance(v, (list, tuple, dict)):
        return len(v) > 0
    if isinstance(v, float):
        return math.isfinite(v)
    return True


def _is_nonempty_record(rec: Any) -> bool:
    if rec is None:
        return False
    if isinstance(rec, dict):
        return any(_nonempty_value(v) for v in rec.values())
    if isinstance(rec, (list, tuple)):
        return len(rec) > 0
    if isinstance(rec, str):
        return bool(rec.strip())
    return True


def _provenance_keys_in(rec: Any, depth: int = 0, max_depth: int = 4) -> list[str]:
    found: list[str] = []
    if depth > max_depth:
        return found
    if isinstance(rec, dict):
        for k, v in rec.items():
            kl = str(k).lower()
            if kl in PROVENANCE_KEYS and _nonempty_value(v):
                found.append(kl)
            if isinstance(v, (dict, list)):
                for sub in _provenance_keys_in(v, depth + 1, max_depth):
                    if sub not in found:
                        found.append(sub)
    elif isinstance(rec, list):
        for item in rec:
            if isinstance(item, (dict, list)):
                for sub in _provenance_keys_in(item, depth + 1, max_depth):
                    if sub not in found:
                        found.append(sub)
    return found


def _finalize_dataset_metrics(metrics: dict[str, Any], fields_found: set[str]) -> None:
    n = int(metrics.get("record_count", 0))
    prov = int(metrics.get("provenance_records", 0))
    metrics["provenance_ratio"] = (prov / n) if n > 0 else 0.0
    metrics["missing_provenance_records"] = max(0, n - prov)
    metrics["nonempty_ratio"] = (int(metrics.get("nonempty_records", 0)) / n) if n > 0 else 0.0
    metrics["provenance_fields_found"] = sorted(fields_found)[:16] or None


def _dataset_reasons(metrics: dict[str, Any]) -> list[str]:
    reasons: list[str] = []
    if metrics.get("invalid_lines", 0):
        reasons.append(f"存在 {metrics['invalid_lines']} 行无效 JSON")
    n = int(metrics.get("record_count", 0))
    if n <= 0:
        reasons.append("无记录（空文件或空数据集）")
    elif int(metrics.get("nonempty_records", 0)) != n:
        reasons.append(f"空记录 {n - int(metrics.get('nonempty_records', 0))}/{n}")
    if n > 0 and int(metrics.get("provenance_records", 0)) != n:
        reasons.append(f"缺少 provenance 字段的记录 {n - int(metrics.get('provenance_records', 0))}/{n}")
    return reasons


def _summarize_jsonl(root: Path, path: Path, kind: str) -> dict[str, Any]:
    rel = _rel(root, path)
    try:
        st = path.stat()
        canonical_size = _canonical_text_size(path)
    except FileNotFoundError:
        return make_item(rel, False, kind, STATUS_NOT_FOUND, {}, ["文件缺失"])
    except OSError as exc:
        return make_item(rel, True, kind, STATUS_UNVERIFIED, {}, [f"无法访问: {exc.__class__.__name__}"])
    metrics: dict[str, Any] = {
        "bytes": canonical_size,
        "lines_total": 0,
        "blank_lines": 0,
        "record_count": 0,
        "invalid_lines": 0,
        "invalid_line_numbers": [],
        "nonempty_records": 0,
        "empty_records": 0,
        "provenance_records": 0,
    }
    fields_found: set[str] = set()
    fields_sample: list[str] | None = None
    bad_lines: list[int] = []
    err_note: str | None = None
    if canonical_size > 0:
        try:
            with open(path, "r", encoding="utf-8") as fh:
                for lineno, line in enumerate(fh, 1):
                    metrics["lines_total"] += 1
                    s = line.strip()
                    if not s:
                        metrics["blank_lines"] += 1
                        continue
                    try:
                        rec = json.loads(s)
                    except json.JSONDecodeError:
                        metrics["invalid_lines"] += 1
                        if len(bad_lines) < 5:
                            bad_lines.append(lineno)
                        continue
                    metrics["record_count"] += 1
                    if _is_nonempty_record(rec):
                        metrics["nonempty_records"] += 1
                    else:
                        metrics["empty_records"] += 1
                    pk = _provenance_keys_in(rec)
                    if pk:
                        metrics["provenance_records"] += 1
                        fields_found.update(pk)
                    if fields_sample is None and isinstance(rec, dict):
                        fields_sample = [str(k) for k in list(rec.keys())[:20]]
        except (OSError, UnicodeDecodeError) as exc:
            err_note = f"读取/解码失败: {exc.__class__.__name__}"
    if err_note:
        return make_item(rel, True, kind, STATUS_UNVERIFIED, metrics, [err_note])
    metrics["invalid_line_numbers"] = bad_lines or None
    metrics["fields_sample"] = fields_sample
    _finalize_dataset_metrics(metrics, fields_found)
    reasons = _dataset_reasons(metrics)
    notes = list(reasons)
    if canonical_size == 0:
        notes = ["空文件 (0 bytes)"]
    verified = not reasons
    if verified:
        notes.append("JSONL 解析、非空与 provenance 覆盖检查通过（不代表物理正确）")
    return make_item(rel, True, kind, STATUS_VERIFIED if verified else STATUS_UNVERIFIED, metrics, notes)


def _summarize_dataset_json(root: Path, path: Path, kind: str) -> dict[str, Any]:
    rel = _rel(root, path)
    data, exists, note = _load_json_file(path)
    if data is None:
        status = STATUS_NOT_FOUND if not exists else STATUS_UNVERIFIED
        metrics: dict[str, Any] = {"bytes": _safe_size(path)}
        return make_item(rel, exists, kind, status, metrics, [note or "不可用"])
    assert isinstance(note, str) or note is None
    structure = "unknown"
    records: list[Any]
    if isinstance(data, list):
        records = data
        structure = "list"
    elif isinstance(data, dict):
        list_key = None
        for key in ("records", "samples", "rows", "items", "entries", "data"):
            v = data.get(key)
            if isinstance(v, list) and (not v or isinstance(v[0], (dict, list, str, int, float))):
                list_key = key
                break
        if list_key is not None:
            records = data[list_key]
            structure = f"object:{list_key}"
        else:
            records = [data]
            structure = "object"
    else:
        records = [data]
        structure = "scalar"
    metrics = {
        "bytes": _safe_size(path),
        "structure": structure,
        "record_count": len(records),
        "nonempty_records": sum(1 for r in records if _is_nonempty_record(r)),
        "empty_records": sum(1 for r in records if not _is_nonempty_record(r)),
        "provenance_records": 0,
        "invalid_lines": 0,
        "fields_sample": None,
        "top_level_keys": [str(k) for k in list(data.keys())[:20]] if isinstance(data, dict) else None,
    }
    fields_found: set[str] = set()
    if isinstance(data, dict):
        for key in ("title", "name", "description", "schema_version", "dataset", "status"):
            if isinstance(data.get(key), str) and data[key].strip():
                metrics[key] = data[key].strip()[:160]
    for r in records:
        pk = _provenance_keys_in(r)
        if pk:
            metrics["provenance_records"] += 1
            fields_found.update(pk)
        if metrics["fields_sample"] is None and isinstance(r, dict):
            metrics["fields_sample"] = [str(k) for k in list(r.keys())[:20]]
    _finalize_dataset_metrics(metrics, fields_found)
    reasons = _dataset_reasons(metrics)
    verified = not reasons
    notes = list(reasons)
    if verified:
        notes.append("JSON 解析、非空与 provenance 覆盖检查通过（不代表物理正确）")
    return make_item(rel, True, kind, STATUS_VERIFIED if verified else STATUS_UNVERIFIED, metrics, notes)


_TEXT_CANONICAL_SUFFIXES = {
    ".json", ".jsonl", ".md", ".txt", ".csv", ".py", ".toml", ".yml", ".yaml", ".h",
}


def _canonical_text_size(path: Path) -> int:
    """Byte size with CRLF normalised to LF for text files (cross-platform stable).

    Windows git checkouts may have CRLF while Linux checkouts have LF for the
    same tracked text; size/hash summaries must not depend on line endings.
    """
    try:
        data = path.read_bytes()
    except OSError:
        return path.stat().st_size
    if path.suffix.lower() in _TEXT_CANONICAL_SUFFIXES:
        data = data.replace(b"\r\n", b"\n")
    return len(data)


def _safe_size(path: Path) -> int | None:
    try:
        return _canonical_text_size(path)
    except OSError:
        return None


def _summarize_text_doc(root: Path, path: Path, kind: str, extra_notes: list[str] | None = None) -> dict[str, Any]:
    rel = _rel(root, path)
    text, err = _read_text_head(path)
    if text is None:
        status = STATUS_NOT_FOUND if err == "文件缺失" else STATUS_UNVERIFIED
        return make_item(rel, err != "文件缺失", kind, status, {"bytes": _safe_size(path)}, [err or "读取失败"])
    title, summary = _text_title_summary(text)
    metrics = {
        "bytes": _safe_size(path),
        "title": title,
        "summary_preview": summary,
    }
    notes = ["仅统计存在与标题/摘要，未逐条核验内容"]
    if extra_notes:
        notes = list(extra_notes) + notes
    return make_item(rel, True, kind, STATUS_UNVERIFIED, metrics, notes)


def _summarize_manifest(root: Path, path: Path) -> dict[str, Any]:
    rel = _rel(root, path)
    suffix = path.suffix.lower()
    if suffix == ".json":
        data, exists, note = _load_json_file(path)
        if data is None:
            status = STATUS_NOT_FOUND if not exists else STATUS_UNVERIFIED
            return make_item(
                rel,
                exists,
                "dataset_manifest",
                status,
                {"bytes": _safe_size(path)},
                [note or "不可用", "清单/元数据仅统计存在与摘要"],
            )
        metrics: dict[str, Any] = {"bytes": _safe_size(path), "suffix": ".json"}
        if isinstance(data, dict):
            metrics["top_level_keys"] = [str(k) for k in list(data.keys())[:20]]
            for key in ("title", "name", "description", "dataset", "version", "schema_version", "status", "generated_at"):
                if isinstance(data.get(key), (str, int, float)) and not isinstance(data.get(key), bool):
                    metrics[key] = _compact(data[key], max_str=160)
            list_counts = {
                str(k): len(v) for k, v in data.items() if isinstance(v, list)
            }
            if list_counts:
                metrics["list_counts"] = list_counts
        elif isinstance(data, list):
            metrics["record_count"] = len(data)
        notes = ["清单/元数据仅统计存在与摘要，不作为求解/数据正确性验证"]
        return make_item(rel, True, "dataset_manifest", STATUS_UNVERIFIED, metrics, notes)
    if suffix == ".jsonl":
        item = _summarize_jsonl(root, path, "dataset_manifest")
        item["status"] = STATUS_UNVERIFIED
        item["notes"] = ["清单/元数据仅统计记录数与摘要"] + [
            n for n in item["notes"] if "检查通过" not in n
        ]
        return item
    return _summarize_text_doc(root, path, "dataset_manifest", ["清单/元数据仅统计存在与摘要"])


# ---------------------------------------------------------------------------
# item construction / scan orchestration
# ---------------------------------------------------------------------------

def make_item(
    path: str,
    exists: bool,
    kind: str,
    status: str,
    metrics: dict[str, Any],
    notes: list[str],
) -> dict[str, Any]:
    return {
        "path": path,
        "exists": bool(exists),
        "availability": "AVAILABLE" if exists else "NOT_AVAILABLE",
        "kind": kind,
        "status": status,
        "metrics": _compact(metrics, max_list=40, max_str=200) if metrics else {},
        "notes": [str(n) for n in notes if str(n).strip()],
    }


def _placeholder(path: str, kind: str, notes: list[str]) -> dict[str, Any]:
    return make_item(path, False, kind, STATUS_NOT_FOUND, {}, notes)


def _rel(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


def _scan_json_dir(
    root: Path,
    rel_dir: str,
    pattern: str,
    kind: str,
    assessor,
    empty_note: str,
) -> list[dict[str, Any]]:
    d = root / rel_dir
    files: list[Path] = []
    if d.is_dir():
        files = sorted(p for p in d.rglob(pattern) if p.is_file())
    if not files:
        note = empty_note if not d.is_dir() else f"{rel_dir} 存在但无可扫描的 {pattern}"
        return [_placeholder(f"{rel_dir}/{pattern}", kind, [note])]
    items: list[dict[str, Any]] = []
    for p in files[:120]:
        rel = _rel(root, p)
        data, exists, note = _load_json_file(p)
        if data is None:
            status = STATUS_NOT_FOUND if not exists else STATUS_UNVERIFIED
            item = make_item(rel, exists, kind, status, {"bytes": _safe_size(p)}, [note or "不可用"])
        else:
            status, metrics, notes = assessor(data)
            item = make_item(rel, True, kind, status, metrics, notes)
        items.append(item)
    return items


def _scan_maxwell(root: Path) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    d = root / "artifacts" / "maxwell_v012"
    files = sorted(p for p in d.glob("*.json") if p.is_file()) if d.is_dir() else []
    if not files:
        note = "artifacts/maxwell_v012 目录缺失" if not d.is_dir() else "目录存在但无 *.json"
        items.append(_placeholder("artifacts/maxwell_v012/*.json", "maxwell_result", [note]))
    candidates = list(files)
    summary = root / "artifacts" / "validation" / "maxwell_validation_summary.json"
    candidates.append(summary)
    for p in candidates[:120]:
        rel = _rel(root, p)
        kind = "maxwell_validation_summary" if p == summary else "maxwell_result"
        data, exists, note = _load_json_file(p)
        if data is None:
            status = STATUS_NOT_FOUND if not exists else STATUS_UNVERIFIED
            items.append(make_item(rel, exists, kind, status, {"bytes": _safe_size(p)}, [note or "不可用"]))
        else:
            status, metrics, notes = _summarize_maxwell_file(data, kind)
            items.append(make_item(rel, True, kind, status, metrics, notes))
    return items


def _scan_maxwell_via3d(root: Path) -> list[dict[str, Any]]:
    path = root / "artifacts" / "maxwell_via3d" / "via3d_live_summary.json"
    rel = _rel(root, path)
    data, exists, note = _load_json_file(path)
    if data is None:
        if not exists:
            item = make_item(
                rel,
                False,
                "maxwell_via3d_live",
                STATUS_NOT_FOUND,
                {},
                [f"NOT_AVAILABLE: 文件缺失（V0.1.4 可选）: {note or '文件缺失'}"],
            )
        else:
            item = make_item(
                rel,
                True,
                "maxwell_via3d_live",
                STATUS_UNVERIFIED,
                {"bytes": _safe_size(path)},
                [note or "不可用"],
            )
        return [item]
    status, metrics, notes = _assess_maxwell_via_live(data)
    return [make_item(rel, True, "maxwell_via3d_live", status, metrics, notes)]


def _scan_maxwell_via3d_validation(root: Path) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    dirs = (
        ("artifacts/maxwell_via3d_validation", "V0.1.5"),
        ("artifacts/maxwell_via3d_validation_v016", "V0.1.6 首轮 partial"),
        ("artifacts/maxwell_via3d_validation_v016_complete", "V0.1.6 resume 完成"),
    )
    for rel_dir, label in dirs:
        d = root / rel_dir
        files = sorted(p for p in d.glob("*.json") if p.is_file()) if d.is_dir() else []
        if not files:
            note = (
                f"NOT_AVAILABLE: {rel_dir} 目录缺失（{label}，可选，不报错）"
                if not d.is_dir()
                else f"NOT_AVAILABLE: {rel_dir} 存在但无 *.json（{label}，可选，不报错）"
            )
            items.append(_placeholder(f"{rel_dir}/*.json", "maxwell_via3d_validation", [note]))
            continue
        for p in files[:40]:
            rel = _rel(root, p)
            data, exists, note = _load_json_file(p)
            if data is None:
                status = STATUS_NOT_FOUND if not exists else STATUS_UNVERIFIED
                items.append(
                    make_item(rel, exists, "maxwell_via3d_validation", status, {"bytes": _safe_size(p)}, [note or "不可用"])
                )
            else:
                status, metrics, notes = _assess_maxwell_via3d_validation(data)
                items.append(make_item(rel, True, "maxwell_via3d_validation", status, metrics, notes))
    return items


def _scan_femm_ac_probe(root: Path) -> list[dict[str, Any]]:
    rel_dir = "artifacts/data_factory/femm_ac_probe"
    d = root / rel_dir
    files = sorted(p for p in d.rglob("*.json") if p.is_file()) if d.is_dir() else []
    items: list[dict[str, Any]] = []
    if not files:
        note = (
            "artifacts/data_factory/femm_ac_probe 目录缺失"
            if not d.is_dir()
            else "artifacts/data_factory/femm_ac_probe 存在但无可扫描的 *.json"
        )
        items.append(_placeholder(f"{rel_dir}/*.json", "femm_ac_probe", [note]))
    for p in files[:120]:
        rel = _rel(root, p)
        data, exists, note = _load_json_file(p)
        if data is None:
            status = STATUS_NOT_FOUND if not exists else STATUS_UNVERIFIED
            items.append(make_item(rel, exists, "femm_ac_probe", status, {"bytes": _safe_size(p)}, [note or "不可用"]))
        else:
            status, metrics, notes = _assess_femm_ac_dispatch(p, data)
            items.append(make_item(rel, True, "femm_ac_probe", status, metrics, notes))
    if not any(p.name.endswith("_v016.json") for p in files):
        items.append(
            _placeholder(
                f"{rel_dir}/*_v016.json",
                "femm_ac_probe",
                ["NOT_AVAILABLE: 未发现 V0.1.6 *_v016.json（可选，不报错）"],
            )
        )
    return items


def _scan_plecs_live(root: Path) -> list[dict[str, Any]]:
    rel_dir = "artifacts/plecs_live"
    d = root / rel_dir
    files = sorted(p for p in d.rglob("*.json") if p.is_file()) if d.is_dir() else []
    items: list[dict[str, Any]] = []
    if not files:
        note = (
            "artifacts/plecs_live 目录缺失"
            if not d.is_dir()
            else "artifacts/plecs_live 存在但无可扫描的 *.json"
        )
        items.append(_placeholder(f"{rel_dir}/*.json", "plecs_live", [note]))
    for p in files[:120]:
        rel = _rel(root, p)
        data, exists, note = _load_json_file(p)
        is_attempt = p.name == "llc_sim_live_attempt_summary_v015.json" or (
            isinstance(data, dict) and data.get("schema_version") == "plecs_live_attempt_summary_v015"
        )
        kind = "plecs_live_attempt_summary" if is_attempt else "plecs_live"
        if data is None:
            status = STATUS_NOT_FOUND if not exists else STATUS_UNVERIFIED
            items.append(make_item(rel, exists, kind, status, {"bytes": _safe_size(p)}, [note or "不可用"]))
        elif is_attempt:
            status, metrics, notes = _assess_plecs_live_attempt_summary(data)
            items.append(make_item(rel, True, kind, status, metrics, notes))
        else:
            status, metrics, notes = _assess_plecs_live(data)
            items.append(make_item(rel, True, kind, status, metrics, notes))
    return items


def _scan_validation_and_models_new(root: Path) -> list[dict[str, Any]]:
    specs = (
        (
            "artifacts/validation/maxwell_via_validation_summary.json",
            "maxwell_via_validation_summary",
            _assess_maxwell_via_validation_summary,
            "V0.1.5 独立 via 校验器汇总",
        ),
        (
            "artifacts/validation/maxwell_via_validation_v016_summary.json",
            "maxwell_via_validation_summary",
            _assess_maxwell_via_validation_summary,
            "V0.1.6 独立 via 校验器汇总（complete）",
        ),
        (
            "artifacts/validation/ac_model_comparison_v015.json",
            "ac_model_comparison",
            _assess_ac_model_comparison,
            "V0.1.5 跨模型 AC 对比",
        ),
        (
            "artifacts/validation/dowell_vs_femm_ac_scan_v015.json",
            "dowell_femm_comparison",
            _assess_dowell_femm_comparison,
            "V0.1.5 Dowell vs FEMM 离线对照",
        ),
        (
            "artifacts/models/via-coupon-kgeom-dc/ood_family_check_v015.json",
            "ood_family_check",
            _assess_ood_family_check,
            "V0.1.5 OOD 门禁真实 FEMM 检查",
        ),
        (
            "artifacts/analytical/core_loss_examples_v015.json",
            "core_loss_examples",
            _assess_core_loss_examples,
            "V0.1.5 核心损耗示例",
        ),
    )
    items: list[dict[str, Any]] = []
    for rel, kind, assessor, label in specs:
        p = root / rel
        data, exists, note = _load_json_file(p)
        if data is None:
            if not exists:
                items.append(
                    make_item(
                        rel,
                        False,
                        kind,
                        STATUS_NOT_FOUND,
                        {},
                        [f"NOT_AVAILABLE: 文件缺失（{label}，可选，不报错）"],
                    )
                )
            else:
                items.append(
                    make_item(rel, True, kind, STATUS_UNVERIFIED, {"bytes": _safe_size(p)}, [note or "不可用"])
                )
        else:
            status, metrics, notes = assessor(data)
            items.append(make_item(rel, True, kind, status, metrics, notes))
    return items


def _assess_v017_analysis(kind: str, data: Any) -> tuple[str, dict[str, Any], list[str]]:
    """Compact, conservative assessment of V0.1.7 analysis/validation artifacts.

    These artifacts are mostly offline records, audits, ideal analytical examples
    or externally-sourced observations.  Only artifacts whose own status records
    a verified, read-only check/replay are mapped to VERIFIED; illustrative
    examples, external references and partial benchmark reproduction records stay
    UNVERIFIED and say why.
    """
    if not isinstance(data, dict):
        return STATUS_UNVERIFIED, {"json_type": type(data).__name__}, ["顶层不是对象"]
    notes: list[str] = []
    limitations = _limitations_list(data, 2) or []
    cleanup = _cleanup_record(data)
    cleanup_note = (
        f"清理 {cleanup.get('files')} 文件 / {_fmt_mb(cleanup.get('bytes'))} (ok={cleanup.get('ok')})"
        if cleanup
        else "无新求解/无清理清单"
    )
    metrics: dict[str, Any] = {
        "subkind": kind,
        "cleanup_record": cleanup,
        "cleanup_ok": cleanup.get("ok") if cleanup else None,
        "status_text": data.get("status"),
        "limitations": limitations,
    }
    if kind == "v017_domain_gate":
        s = data.get("summary") if isinstance(data.get("summary"), dict) else {}
        p1 = s.get("P1") if isinstance(s.get("P1"), dict) else {}
        p2 = s.get("P2") if isinstance(s.get("P2"), dict) else {}
        p3 = s.get("P3") if isinstance(s.get("P3"), dict) else {}
        cov = data.get("test_verify2_coverage") if isinstance(data.get("test_verify2_coverage"), dict) else {}
        test_cov = (cov.get("TEST") or {}).get("recomputed_domain_coverage") if isinstance(cov.get("TEST"), dict) else None
        v2_cov = (cov.get("VERIFY2") or {}).get("recomputed_domain_coverage") if isinstance(cov.get("VERIFY2"), dict) else None
        status_txt = str(data.get("status") or "")
        status = (
            STATUS_VERIFIED
            if status_txt.startswith("VERIFIED")
            and p1.get("after_in_domain") is False
            and p2.get("after_in_domain") is False
            and p3.get("after_in_domain") is True
            else STATUS_UNVERIFIED
        )
        metrics.update(
            {
                "v017_render": {
                    "quantity": f"P1/P2/P3 replay; TEST={test_cov}, VERIFY2={v2_cov}",
                    "key_result": (
                        f"P1 in_domain {p1.get('before_in_domain')}→{p1.get('after_in_domain')}; "
                        f"P2 {p2.get('before_in_domain')}→{p2.get('after_in_domain')}; "
                        f"P3 {p3.get('before_in_domain')}→{p3.get('after_in_domain')}; "
                        f"decision={p1.get('after_decision')}"
                    ),
                    "cleanup_note": "离线 gate replay；v003/DB/历史评估未改；非模型精度提升",
                },
                "summary": s,
                "coverage": cov,
            }
        )
        notes = ["离线域门禁加固重放（KI-14）；P1/P2 回退真实仿真，P3 仍域内；非模型物理精度提升，v003 未重训"]
    elif kind == "v017_additional_heldout":
        s = data.get("independent_observation_summary") if isinstance(data.get("independent_observation_summary"), dict) else {}
        m = s.get("metrics_all_femm_verified_points") if isinstance(s.get("metrics_all_femm_verified_points"), dict) else {}
        status_txt = str(data.get("status") or "")
        status = STATUS_VERIFIED if status_txt.startswith("VERIFIED") and s.get("n_femm_verified") == s.get("n_points") else STATUS_UNVERIFIED
        metrics.update(
            {
                "v017_render": {
                    "quantity": f"n={s.get('n_points')} (FEMM verified {s.get('n_femm_verified')}, in-domain {s.get('n_in_domain')})",
                    "key_result": (
                        f"R²={m.get('r2')}; MAPE={m.get('mape_pct')}%; max rel={m.get('max_abs_rel_error_pct')}%; "
                        f"domain coverage={s.get('domain_coverage')}"
                    ),
                    "cleanup_note": cleanup_note,
                },
                "summary": s,
            }
        )
        notes = ["独立观察，非官方 VERIFY2/TEST 指标；不修改 v003 状态/评估，不能用于晋级/发布；仅 r3_staggered 同族补充点"]
    elif kind == "v017_maxwell_v016_audit":
        basis = data.get("verdict_basis") if isinstance(data.get("verdict_basis"), dict) else {}
        verdict = str(data.get("verdict") or "")
        status = STATUS_VERIFIED if verdict == "VERIFIED_SCOPE_OK" and not data.get("differences") else STATUS_UNVERIFIED
        metrics.update(
            {
                "v017_render": {
                    "quantity": (
                        f"checks passed={basis.get('passed_count')}, concern={basis.get('concern_count')}, "
                        f"failed={basis.get('failed_count')}; differences={len(data.get('differences') or [])}"
                    ),
                    "key_result": f"verdict={verdict}; scope={_clip(data.get('scope'), 120)}",
                    "cleanup_note": "只读审计，无新求解；审计首轮 partial 保留与复用清理对账",
                },
                "verdict": verdict,
                "verdict_basis": basis,
            }
        )
        notes = ["仅审计 V0.1.6 简化 2via coupon 记录一致性（VERIFIED_SCOPE_OK），不是完整变压器验证或硬件放行"] + [
            f"限制: {x}" for x in limitations[:2]
        ]
    elif kind == "v017_curated_reproduction":
        s = data.get("summary") if isinstance(data.get("summary"), dict) else {}
        by_status = s.get("by_status") if isinstance(s.get("by_status"), dict) else {}
        status = STATUS_UNVERIFIED
        metrics.update(
            {
                "v017_render": {
                    "quantity": f"total_cases={s.get('total_cases')}; by_status={_fmt_counts_brief(by_status)}",
                    "key_result": (
                        f"REPRODUCED_L0={by_status.get('REPRODUCED_L0')}, UNIT_SANITY_ONLY={by_status.get('UNIT_SANITY_ONLY')}, "
                        f"NOT_REPRODUCIBLE_MISSING_INPUTS={by_status.get('NOT_REPRODUCIBLE_MISSING_INPUTS')}; "
                        f"classifications={_fmt_counts_brief(s.get('by_classification') or {})}"
                    ),
                    "cleanup_note": "离线复算，无新求解/无清理清单",
                },
                "summary": s,
            }
        )
        notes = ["仅 1/10 条 L0 闭式复现（Siemens 过孔桶 DC 电阻），4 条仅单位/算术 sanity，5 条缺输入未复算；不是目标量验证或设计规则"] + [
            f"限制: {x}" for x in limitations[:1]
        ]
    elif kind == "v017_fbw_external_trends":
        s = data.get("data_summary") if isinstance(data.get("data_summary"), dict) else {}
        tables = s.get("tables") if isinstance(s.get("tables"), dict) else {}
        fbw = tables.get("FBW") if isinstance(tables.get("FBW"), dict) else {}
        integ = tables.get("INT") if isinstance(tables.get("INT"), dict) else {}
        status = STATUS_UNVERIFIED
        metrics.update(
            {
                "v017_render": {
                    "quantity": f"FBW rows={fbw.get('numeric_rows')}, INT rows={integ.get('numeric_rows')}; 6 oz × 143 freq",
                    "key_result": (
                        "低频 P∝oz^-1；10 MHz 归一化上升随铜厚单调增；0.2 kHz INT/FBW 比值 1.0915–1.0922；"
                        "所有曲线低频浅谷；1 MHz 附近近似重复频点"
                    ),
                    "cleanup_note": "只读外部分析，无新求解；源外部数据/哈希未改",
                },
                "status_text": data.get("verification_status") or data.get("status"),
            }
        )
        notes = ["外部参考趋势仅无量纲/描述性分析，缺几何/激励/维度，不是 PM-DOS 验证、FEMM 复现或训练/设计放行依据"]
    elif kind == "v017_n20_temperature":
        sm = data.get("summary") if isinstance(data.get("summary"), dict) else {}
        by_t = sm.get("by_temperature") if isinstance(sm.get("by_temperature"), dict) else {}
        t100 = by_t.get("100") if isinstance(by_t.get("100"), dict) else {}
        c100 = t100.get("coupled") if isinstance(t100.get("coupled"), dict) else {}
        status_txt = str(data.get("status") or "")
        status = STATUS_VERIFIED if status_txt.startswith("VERIFIED") else STATUS_UNVERIFIED
        metrics.update(
            {
                "v017_render": {
                    "quantity": f"layouts={sm.get('n_layouts')}; temperatures={sm.get('temperatures_c')}; new_solver_runs={data.get('new_solver_runs')}",
                    "key_result": (
                        f"100°C 孔壁 {c100.get('p_barrel_w_range')} W, 总铜损 {c100.get('p_total_w_range')} W, "
                        f"0.25W 通过={c100.get('barrel_budget_0p25w_pass_count')}/12, N_min={c100.get('n_min_fixed_S_range')}"
                    ),
                    "cleanup_note": "只读温度线性缩放后处理，无新 FEMM/AEDT 求解/无清理清单",
                },
                "summary": sm,
            }
        )
        notes = ["仅 0 Hz 2-D 等温集总 R_b 数据的均匀等温线性外推；T 为输入而非热预测，未建模自热/梯度/AC/3-D/磁芯"] + [
            f"限制: {x}" for x in limitations[:1]
        ]
    elif kind == "v017_llc_fha_budget":
        s = data.get("summary") if isinstance(data.get("summary"), dict) else {}
        status = STATUS_UNVERIFIED
        metrics.update(
            {
                "v017_render": {
                    "quantity": (
                        f"scenarios={s.get('total')} (in-domain={s.get('computed_in_domain')}, "
                        f"extrapolation={s.get('computed_extrapolation')}, rejected={s.get('rejected')})"
                    ),
                    "key_result": (
                        f"nominal f={s.get('nominal_frequency_hz')} Hz, core={s.get('nominal_core_record_id')}: "
                        f"P_loss={s.get('nominal_total_loss_w')} W, eff={s.get('nominal_efficiency_percent')}%, "
                        f"T_winding={s.get('nominal_winding_temperature_c')} °C, T_core={s.get('nominal_core_temperature_c')} °C"
                    ),
                    "cleanup_note": "离线理想 FHA + 显式 L0/L1/热示例；不调用 PLECS/FEMM/Maxwell，无清理清单",
                },
                "summary": s,
            }
        )
        notes = ["研究级理想解析示例 + 显式 illustrative 假设；非 PLECS 波形/实验验证、非设计放行；波形/单频 FHA/磁芯形状等失配已记录"]
    elif kind == "v017_thermal_dynamic":
        s = data.get("summary") if isinstance(data.get("summary"), dict) else {}
        status = STATUS_UNVERIFIED
        metrics.update(
            {
                "v017_render": {
                    "quantity": (
                        f"curated steady-state={s.get('curated_steady_state_combination_examples')}; "
                        f"illustrative={s.get('illustrative_examples_computed')}; defaults={s.get('material_or_geometry_defaults_built_into_module')}"
                    ),
                    "key_result": (
                        "一阶阶跃/脉冲/分段恒定功率精确递推 + 过孔阵列热阻示例；"
                        f"curated 热容编造={s.get('curated_heat_capacities_fabricated')}, "
                        f"实测/FEA 表述={s.get('transient_results_presented_as_measured_or_fea')}, L4 校准={s.get('l4_measurements_calibrated')}"
                    ),
                    "cleanup_note": "离线解析/示例，无新求解/无清理清单",
                },
                "summary": s,
            }
        )
        notes = ["仅单节点线性恒物性集总模型；瞬态参数为显式合成，仅稳态并联为 curated sanity；非实测/FEA/热签核"]
    else:
        metrics["v017_render"] = {"quantity": "—", "key_result": "—", "cleanup_note": cleanup_note}
        status = STATUS_UNVERIFIED
    metrics["quantity"] = metrics["v017_render"]["quantity"]
    metrics["key_result"] = metrics["v017_render"]["key_result"]
    metrics["cleanup_note"] = metrics["v017_render"]["cleanup_note"]
    metrics["title"] = data.get("title") or data.get("study_id") or data.get("artifact") or kind
    for lim in limitations:
        if lim not in notes and len(notes) < 5:
            notes.append(f"限制: {lim}")
    return status, metrics, notes


def _scan_v017_artifacts(root: Path) -> list[dict[str, Any]]:
    """Scan V0.1.7 artifacts; missing optional files are simply skipped (no placeholder)."""
    items: list[dict[str, Any]] = []
    lowfreq_rel = "artifacts/maxwell_via3d_lowfreq_v017/via3d_lowfreq_summary.json"
    lowfreq_path = root / lowfreq_rel
    if lowfreq_path.is_file():
        data, exists, note = _load_json_file(lowfreq_path)
        if data is None:
            items.append(
                make_item(lowfreq_rel, True, "maxwell_via3d_validation", STATUS_UNVERIFIED, {"bytes": _safe_size(lowfreq_path)}, [note or "不可用"])
            )
        else:
            status, metrics, notes = _assess_maxwell_via3d_validation(data)
            items.append(make_item(lowfreq_rel, True, "maxwell_via3d_validation", status, metrics, notes))
    specs = (
        (
            "artifacts/models/via-coupon-kgeom-dc/domain_gate_hardening_v017.json",
            "v017_domain_gate",
        ),
        (
            "artifacts/models/via-coupon-kgeom-dc/additional_heldout_check_v017.json",
            "v017_additional_heldout",
        ),
        (
            "artifacts/validation/maxwell_via_v016_audit.json",
            "v017_maxwell_v016_audit",
        ),
        (
            "artifacts/validation/curated_benchmark_reproduction_v017.json",
            "v017_curated_reproduction",
        ),
        (
            "artifacts/validation/fbw_external_trends_v017.json",
            "v017_fbw_external_trends",
        ),
        (
            "artifacts/benchmark-001/n20_coupled_temperature_v017.json",
            "v017_n20_temperature",
        ),
        (
            "artifacts/analytical/llc_fha_budget_examples_v017.json",
            "v017_llc_fha_budget",
        ),
        (
            "artifacts/analytical/thermal_dynamic_examples_v017.json",
            "v017_thermal_dynamic",
        ),
    )
    for rel, kind in specs:
        p = root / rel
        if not p.is_file():
            continue
        data, exists, note = _load_json_file(p)
        if data is None:
            items.append(make_item(rel, True, kind, STATUS_UNVERIFIED, {"bytes": _safe_size(p)}, [note or "不可用"]))
            continue
        status, metrics, notes = _assess_v017_analysis(kind, data)
        items.append(make_item(rel, True, kind, status, metrics, notes))
    return items


def _assess_v018_analysis(kind: str, data: Any) -> tuple[str, dict[str, Any], list[str]]:
    """Compact conservative assessment for V0.1.8 artifacts."""
    if not isinstance(data, dict):
        return STATUS_UNVERIFIED, {"json_type": type(data).__name__}, ["顶层不是对象"]
    notes: list[str] = []
    limitations = _limitations_list(data, 2) or []
    cleanup = _cleanup_record(data)
    cleanup_note = (
        f"清理 {cleanup.get('files')} 文件 / {_fmt_mb(cleanup.get('bytes'))} (ok={cleanup.get('ok')})"
        if cleanup
        else "无新求解/无清理清单"
    )
    qty = "—"
    key = "—"
    status = STATUS_UNVERIFIED
    if kind == "v018_domain_gate":
        s = data.get("summary") if isinstance(data.get("summary"), dict) else {}
        cov = data.get("test_verify2_coverage") if isinstance(data.get("test_verify2_coverage"), dict) else {}
        status = STATUS_VERIFIED if str(data.get("status") or "").startswith("VERIFIED") else STATUS_UNVERIFIED
        qty = f"TEST={_dget_safe(cov, 'TEST', 'recomputed_domain_coverage')}, VERIFY2={_dget_safe(cov, 'VERIFY2', 'recomputed_domain_coverage')}"
        key = f"status={data.get('status')}; subtype={data.get('status_subtype')}; not_accuracy_improvement={data.get('not_a_model_accuracy_improvement')}"
        cleanup_note = "离线门禁重放；v003/DB/历史 artifacts 未改"
        notes = ["通用 joint-feature 支持门禁；P1/P2 OOD、P3/H1-H5/TEST/VERIFY2 保持；非模型精度提升，KI-14 仍 OPEN"]
    elif kind == "v018_v004_candidate":
        cmp_ = data.get("comparison") if isinstance(data.get("comparison"), dict) else {}
        cl = data.get("cleanup_manifest") if isinstance(data.get("cleanup_manifest"), dict) else {}
        status = STATUS_UNVERIFIED
        qty = f"val_r1 max={cmp_.get('candidate_val_r1_staggered_max_rel_error_pct')}%; test_r3 max={(cmp_.get('candidate_test_r3_staggered_metrics') or {}).get('max_abs_rel_error_pct') if isinstance(cmp_.get('candidate_test_r3_staggered_metrics'), dict) else None}%"
        key = f"status={data.get('status')}; KI-14={cmp_.get('ki14_verdict')}; v003_val_max={cmp_.get('v003_val_r1_staggered_max_rel_error_pct')}%; gate_pass={(data.get('gate') or {}).get('pass') if isinstance(data.get('gate'), dict) else None}"
        cleanup_note = f"真实 FEMM raw/临时 DB {cl.get('total_files_listed')} 文件 / {cl.get('total_bytes_listed')} B 已清理；主 DB/v003 未改"
        notes = ["隔离研究候选（CANDIDATE_RESEARCH_ONLY），未写主 DB/未晋级/未关闭 KI-14；仅 L2 FEMM 2-D DC，样本有限"]
    elif kind == "v018_multifamily":
        s = data.get("summary") if isinstance(data.get("summary"), dict) else {}
        m = s.get("metrics_all_femm_verified_points") if isinstance(s.get("metrics_all_femm_verified_points"), dict) else {}
        raw = data.get("raw_cleanup") if isinstance(data.get("raw_cleanup"), dict) else {}
        status = STATUS_VERIFIED if str(data.get("status") or "").startswith("VERIFIED") else STATUS_UNVERIFIED
        qty = f"n={s.get('n_points')}, FEMM verified={s.get('n_femm_verified')}, current-gate coverage={s.get('domain_coverage_current_gate')}"
        key = f"status={data.get('status')}; max in-domain rel={m.get('max_abs_rel_error_pct')}%; closes_ki14={data.get('closes_ki14')}"
        cleanup_note = cleanup_note if cleanup else f"临时 raw {raw.get('total_files')} 文件 / {raw.get('total_bytes')} B 已清理"
        notes = ["多族真实 FEMM 观察（4 族 10 点）；退化 r1_staggered 在旧边际门禁下仍有 3.09–4.58% 大偏差、当前通用门禁全拒；非官方 VERIFY2，不关闭 KI-14"]
    elif kind == "v018_maxwell_dc":
        status = STATUS_UNVERIFIED
        qty = f"status={data.get('status')}; real_dc_solved={data.get('real_dc_conduction_solved')}; verified_live={data.get('verified_live')}"
        key = f"reason={_clip(data.get('status_reason'), 120)}"
        cleanup_note = "未启动 AEDT/未创建临时工程（内存门槛阻断）；无 DC 求解/无 R_dc"
        notes = ["BLOCKED：可用物理内存 <5GB 门槛，真实 DC Conduction 未执行；无任何 R_dc/电流/功率结果；非求解失败/非验证"]
    elif kind == "v018_maxwell_terminal":
        s = data.get("summary") if isinstance(data.get("summary"), dict) else {}
        status = STATUS_UNVERIFIED
        qty = f"cases total={s.get('cases_total')}, solved={s.get('cases_solved')}, terminal PASS=0"
        key = f"overall={data.get('overall_status')}/{data.get('overall_verdict')}"
        cleanup_note = "只读扫描 5 份 summary；无新求解"
        notes = ["现有 V0.1.4–17 全部 9 个 SOLVED case 无端子电流/电压/复功率数据；仅 R_ac=2P/I² 可独立重算一致；端子平衡 UNVERIFIED"]
    elif kind == "v018_maxwell_plan":
        status = STATUS_UNVERIFIED
        qty = f"status={data.get('status')}; new_live_solver_runs={data.get('new_live_solver_runs')}; executed={data.get('executed')}"
        key = f"plan_only={data.get('plan_only')}; solve_executed={data.get('solve_executed')}"
        cleanup_note = "dry-run 规划；无新求解/无清理清单"
        notes = ["Maxwell A 焊盘/B 绕组/C 磁芯/D 热耦合分阶段方案与预算/门限，全部 executed=False；实体螺旋/磁材/热求解均未执行"]
    elif kind == "v018_plecs_signal_map":
        s = data.get("summary") if isinstance(data.get("summary"), dict) else {}
        status = STATUS_VERIFIED if int(s.get("unknown_columns") or 0) == 0 and int(s.get("mapped_columns") or 0) == 53 else STATUS_UNVERIFIED
        qty = f"mapped={s.get('mapped_columns')}/{s.get('total_columns')}, unknown={s.get('unknown_columns')}, value-corroborated={s.get('value_corroborated_columns_count')}"
        key = f"status={data.get('status')}; structural_only_zero={s.get('structural_only_zero_columns_count')}"
        cleanup_note = "只读解析模型/结构/CSV；未调用 RPC/未改模型/无清理"
        notes = ["53 列结构映射（12 Measurements + 34 Startup_SR OutputFcn + 7 ThermalInputs），7 列数值交叉确认；46 列依赖结构顺序，仍仅为 0.2 ms 局部窗口非稳态"]
    elif kind == "v018_plecs_strategy":
        status = STATUS_UNVERIFIED
        qty = f"status={data.get('status')}; live_sim_executed={data.get('live_simulation_executed')}; rpc_called={data.get('rpc_called')}"
        key = "0.1/0.2/0.5/1/2 ms 均在驱动前/母线起坡前；完整 0.475 s 外推约 0.6–10.5 h；建议先 0.1 ms 有界窗口（需批准）"
        cleanup_note = "只读/离线规划；无 RPC/无模型改动/无清理"
        notes = ["仅规划与估算，非收敛/稳态/物理验证；G1–G8 门禁未满足，硬件 NOT_RELEASED"]
    elif kind == "v018_insulation_emc":
        status = STATUS_UNVERIFIED
        sm = data.get("summary") if isinstance(data.get("summary"), dict) else {}
        qty = f"computed={sm.get('computed_examples')}, rejected={sm.get('rejected_examples')}; status={data.get('research_status')}"
        key = "6 个显式输入公式（均匀场/裕量/平行板电容/双圆线/宽片回流/共模位移电流）；illustrative 合成参数"
        cleanup_note = "离线 L0 示例；无求解/无清理"
        notes = ["仅 L0 教科书公式与显式合成示例，非绝缘/局放/EMC/安规签核或放行；无默认材料或标准限值"]
    elif kind == "v018_ac_coupled_data":
        s = data.get("summary") if isinstance(data.get("summary"), dict) else {}
        tr = s.get("total_records") if isinstance(s.get("total_records"), dict) else {}
        status = STATUS_UNVERIFIED
        qty = f"AC={tr.get('ac_foil_research')}, coupled={tr.get('coupled_n20_layout_research')}, combined={tr.get('combined_files')}"
        key = f"status={data.get('status')}; separate targets/no L2 DC mixing"
        cleanup_note = "只读 artifacts 抽取；无新求解/无临时文件"
        notes = ["独立 AC 与耦合 N=20 研究数据集（research-only，非训练集/非生产 AC 适配器）"]
    elif kind == "v018_coupled_candidate":
        s = data.get("status")
        status = STATUS_UNVERIFIED
        qty = f"status={s}; release_gate_pass={data.get('release_gate_pass')}"
        key = "12 layouts LOOCV/LOFO; ridge 3-factor K MAPE LOOCV 0.679%/LOFO 1.309%"
        cleanup_note = "只读 12 布局数据；无求解/无主 DB 写入"
        notes = ["仅 12 点探索性研究候选，UNVERIFIED_RESEARCH_ONLY；无独立验证集/无 L4，不能用于设计/放行"]
    elif kind == "v018_l4_package":
        status = STATUS_UNVERIFIED
        qty = f"artifact_status={data.get('artifact_status')}; contains_real_measurements={data.get('contains_real_measurements')}; energization_authorized={data.get('energization_authorized')}"
        key = "7 项审批全部 PENDING；空白模板/15 计划槽位，无任何测量数值"
        cleanup_note = "未执行实验/未加电；无清理"
        notes = ["L4 低能量实验就绪包（TEMPLATE_NOT_MEASUREMENT）；真实 L4=0，硬件 NOT_RELEASED"]
    elif kind in ("v018_l4_hardening", "v018_thermal_hardening"):
        status = STATUS_VERIFIED if str(data.get("status") or "").startswith("VERIFIED") else STATUS_UNVERIFIED
        qty = f"status={data.get('status')}"
        key = f"tests_total={data.get('tests_total') or (data.get('tests') or {}).get('total') if isinstance(data.get('tests'), dict) else data.get('tests_total')}; scope={_clip(data.get('scope'), 100)}"
        cleanup_note = "离线软件边界加固；无新求解/无清理清单"
        notes = ["仅软件边界加固/验证，不构成物理测量/热/L4/硬件验证"]
    elif kind in ("v018_loss_llc_hardening", "v018_waveform_hardening"):
        status = STATUS_UNVERIFIED
        qty = f"status={data.get('status') or data.get('evidence_status')}"
        key = f"evidence_status={data.get('evidence_status')}; is_measured={data.get('is_measured_evidence')}; is_solver={data.get('is_solver_evidence')}"
        cleanup_note = "离线软件加固；无新求解/无清理清单"
        notes = ["仅离线软件边界加固/测试记录，非实测或求解器证据"]
    elif kind == "v018_test_isolation_audit":
        sm = data.get("summary") if isinstance(data.get("summary"), dict) else {}
        status = STATUS_UNVERIFIED
        sev = sm.get("by_severity") if isinstance(sm.get("by_severity"), dict) else {}
        qty = f"findings_total={sm.get('findings_total')}, emitted={sm.get('findings_emitted')}; high={sev.get('high')}, medium={sev.get('medium')}"
        key = f"summary_status={sm.get('status')}; categories={_fmt_counts_brief(sm.get('by_category') or {})}"
        cleanup_note = "只读静态审计；无新求解"
        notes = ["测试隔离/可移植性审计记录（发现 CRLF/清单/硬编码路径等风险，非验证通过结论）"]
    else:
        status = STATUS_UNVERIFIED
    metrics: dict[str, Any] = {
        "subkind": kind,
        "cleanup_record": cleanup,
        "cleanup_ok": cleanup.get("ok") if cleanup else None,
        "title": data.get("title") or data.get("artifact") or kind,
        "limitations": limitations,
        "v018_render": {"quantity": qty, "key_result": key, "cleanup_note": cleanup_note},
        "quantity": qty,
        "key_result": key,
        "cleanup_note": cleanup_note,
    }
    for lim in limitations:
        if lim not in notes and len(notes) < 5:
            notes.append(f"限制: {lim}")
    return status, metrics, notes


def _dget_safe(obj: Any, *keys: str) -> Any:
    cur = obj
    for k in keys:
        if not isinstance(cur, dict):
            return None
        cur = cur.get(k)
    return cur


def _scan_v018_artifacts(root: Path) -> list[dict[str, Any]]:
    """Scan major V0.1.8 artifacts; missing optional files are skipped."""
    specs = (
        ("artifacts/models/via-coupon-kgeom-dc/domain_gate_general_support_v018.json", "v018_domain_gate"),
        ("artifacts/models/via-coupon-kgeom-dc/v004_candidate/evaluation.json", "v018_v004_candidate"),
        ("artifacts/models/via-coupon-kgeom-dc/multifamily_femm_check_v018.json", "v018_multifamily"),
        ("artifacts/maxwell_via3d_dc_v018/via3d_dc_summary.json", "v018_maxwell_dc"),
        ("artifacts/validation/maxwell_terminal_balance_v018.json", "v018_maxwell_terminal"),
        ("artifacts/maxwell_winding_core_plan_v018.json", "v018_maxwell_plan"),
        ("artifacts/plecs_live/signal_mapping_v018.json", "v018_plecs_signal_map"),
        ("artifacts/plecs_live/runtime_strategy_v018.json", "v018_plecs_strategy"),
        ("artifacts/analytical/insulation_emc_examples_v018.json", "v018_insulation_emc"),
        ("artifacts/data_factory/ac_coupled_research_v018/manifest.json", "v018_ac_coupled_data"),
        ("artifacts/models/coupled-layout-research-v018/evaluation.json", "v018_coupled_candidate"),
        ("artifacts/workflows/l4_package_template_v018.json", "v018_l4_package"),
        ("artifacts/validation/analytical_hardening_loss_llc_v018.json", "v018_loss_llc_hardening"),
        ("artifacts/validation/l4_hardening_v018.json", "v018_l4_hardening"),
        ("artifacts/validation/thermal_hardening_v018.json", "v018_thermal_hardening"),
        ("artifacts/validation/waveform_hardening_v018.json", "v018_waveform_hardening"),
        ("artifacts/validation/test_isolation_audit_v018.json", "v018_test_isolation_audit"),
    )
    items: list[dict[str, Any]] = []
    for rel, kind in specs:
        p = root / rel
        if not p.is_file():
            continue
        data, exists, note = _load_json_file(p)
        if data is None:
            items.append(make_item(rel, True, kind, STATUS_UNVERIFIED, {"bytes": _safe_size(p)}, [note or "不可用"]))
            continue
        status, metrics, notes = _assess_v018_analysis(kind, data)
        items.append(make_item(rel, True, kind, status, metrics, notes))
    return items


def _scan_femm_coupled_new(root: Path) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    probe_dir = root / "artifacts" / "data_factory" / "femm_coupled_probe"
    summary_path = probe_dir / "n20_full" / "n20_coupled_full_summary.json"
    data, exists, note = _load_json_file(summary_path)
    if data is None:
        status = STATUS_NOT_FOUND if not exists else STATUS_UNVERIFIED
        items.append(
            make_item(
                _rel(root, summary_path),
                exists,
                "femm_n20_full_summary",
                status,
                {"bytes": _safe_size(summary_path)},
                [note or "不可用"],
            )
        )
    else:
        status, metrics, notes = _assess_femm_n20_full(data)
        items.append(make_item(_rel(root, summary_path), True, "femm_n20_full_summary", status, metrics, notes))
    # extra per-layout JSONs under n20_full (partial-completion visibility)
    extra_dir = probe_dir / "n20_full"
    if extra_dir.is_dir():
        extras = sorted(
            p
            for p in extra_dir.rglob("*.json")
            if p.is_file() and p.resolve() != summary_path.resolve()
        )
        for p in extras[:MAX_EXTRA_ROWS]:
            rel = _rel(root, p)
            d2, ex2, note2 = _load_json_file(p)
            if d2 is None:
                st2 = STATUS_NOT_FOUND if not ex2 else STATUS_UNVERIFIED
                items.append(
                    make_item(rel, ex2, "femm_n20_full_layout", st2, {"bytes": _safe_size(p)}, [note2 or "不可用"])
                )
            else:
                st2, m2, n2 = _assess_femm_n20_layout(d2)
                items.append(make_item(rel, True, "femm_n20_full_layout", st2, m2, n2))
        if len(extras) > MAX_EXTRA_ROWS:
            items.append(
                _placeholder(
                    f"{_rel(root, extra_dir)}/**/*.json",
                    "femm_n20_full_layout",
                    [f"另有 {len(extras) - MAX_EXTRA_ROWS} 个额外 JSON 未纳入汇总"],
                )
            )
    # n20 mesh sensitivity: primary path, fallback under n20_full/
    mesh_candidates = [
        probe_dir / "n20_mesh_sensitivity.json",
        probe_dir / "n20_full" / "n20_mesh_sensitivity.json",
    ]
    mesh_path = mesh_candidates[0]
    if not mesh_path.is_file() and mesh_candidates[1].is_file():
        mesh_path = mesh_candidates[1]
    data, exists, note = _load_json_file(mesh_path)
    if data is None:
        status = STATUS_NOT_FOUND if not exists else STATUS_UNVERIFIED
        items.append(
            make_item(
                _rel(root, mesh_path),
                exists,
                "femm_n20_mesh_sensitivity",
                status,
                {"bytes": _safe_size(mesh_path)},
                [note or "不可用"],
            )
        )
    else:
        status, metrics, notes = _assess_n20_mesh(data)
        items.append(make_item(_rel(root, mesh_path), True, "femm_n20_mesh_sensitivity", status, metrics, notes))
    return items


def _scan_datasets(root: Path) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    ds = root / "datasets"
    jsonl_files = sorted(p for p in ds.rglob("*.jsonl") if p.is_file()) if ds.is_dir() else []
    if not jsonl_files:
        items.append(
            _placeholder(
                "datasets/**/*.jsonl",
                "dataset_jsonl",
                ["datasets 目录缺失" if not ds.is_dir() else "未发现 *.jsonl"],
            )
        )
    for p in jsonl_files[:120]:
        items.append(_summarize_jsonl(root, p, "dataset_jsonl"))
    json_files = sorted(p for p in ds.rglob("*.json") if p.is_file()) if ds.is_dir() else []
    manifest_files = [p for p in json_files if "manifest" in p.name.lower()]
    json_data_files = [p for p in json_files if "manifest" not in p.name.lower()]
    if not json_data_files:
        items.append(
            _placeholder(
                "datasets/**/*.json",
                "dataset_json",
                ["datasets 目录缺失" if not ds.is_dir() else "未发现非 manifest 的 *.json"],
            )
        )
    for p in json_data_files[:120]:
        items.append(_summarize_dataset_json(root, p, "dataset_json"))
    # README*
    readmes = sorted(p for p in ds.iterdir() if p.is_file() and p.name.lower().startswith("readme")) if ds.is_dir() else []
    if not readmes:
        items.append(
            _placeholder(
                "datasets/README*",
                "dataset_readme",
                ["datasets 目录缺失" if not ds.is_dir() else "未发现 README*"],
            )
        )
    for p in readmes[:20]:
        items.append(_summarize_text_doc(root, p, "dataset_readme"))
    # manifest* anywhere under datasets
    other_manifests: list[Path] = []
    if ds.is_dir():
        for p in sorted(p for p in ds.rglob("*") if p.is_file()):
            if "manifest" in p.name.lower() and p not in manifest_files and p.suffix.lower() in (
                ".json",
                ".jsonl",
                ".md",
                ".txt",
                ".yaml",
                ".yml",
                ".csv",
            ):
                other_manifests.append(p)
    manifest_all = manifest_files + other_manifests
    if not manifest_all:
        items.append(
            _placeholder(
                "datasets/**/manifest*",
                "dataset_manifest",
                ["datasets 目录缺失" if not ds.is_dir() else "未发现 manifest* 文件"],
            )
        )
    for p in manifest_all[:40]:
        items.append(_summarize_manifest(root, p))
    return items


def _scan_docs_and_misc(root: Path) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    research_dir = root / "docs" / "research"
    docs = sorted(p for p in research_dir.glob("*v013*.md") if p.is_file()) if research_dir.is_dir() else []
    if not docs:
        items.append(
            _placeholder(
                "docs/research/*v013*.md",
                "research_doc",
                ["docs/research 目录缺失" if not research_dir.is_dir() else "未发现 *v013*.md"],
            )
        )
    for p in docs[:40]:
        items.append(_summarize_text_doc(root, p, "research_doc"))
    # artifacts/pelec* and artifacts/plecs* extras (presence/title only)
    art = root / "artifacts"
    covered = {
        (art / "plecs_live").resolve(),
        (art / "plecs_llc16k_structure.json").resolve(),
    }
    matches: list[Path] = []
    if art.is_dir():
        seen: set[Path] = set()
        for pat in ("pelec*", "plecs*"):
            for p in sorted(art.glob(pat)):
                rp = p.resolve()
                if rp in seen or rp in covered:
                    continue
                seen.add(rp)
                matches.append(p)
    matches.sort(key=lambda p: p.name.lower())
    if not matches:
        items.append(
            _placeholder(
                "artifacts/pelec*",
                "misc_presence",
                ["未发现额外的 pelec*/plecs* 产物（artifacts/plecs_live 与 artifacts/plecs_llc16k_structure.json 已单独扫描）"],
            )
        )
    for p in matches[:40]:
        rel = _rel(root, p)
        if p.is_dir():
            children = sorted(x.name for x in p.iterdir())[:20]
            metrics = {
                "is_dir": True,
                "n_children": sum(1 for _ in p.iterdir()),
                "children_sample": children,
            }
            items.append(
                make_item(rel, True, "misc_presence", STATUS_UNVERIFIED, metrics, ["目录仅统计存在，未解析内容"])
            )
        elif p.suffix.lower() == ".md" or p.suffix.lower() == ".txt":
            items.append(_summarize_text_doc(root, p, "misc_presence"))
        elif p.suffix.lower() == ".json":
            data, exists, note = _load_json_file(p)
            if data is None:
                status = STATUS_NOT_FOUND if not exists else STATUS_UNVERIFIED
                items.append(
                    make_item(rel, exists, "misc_presence", status, {"bytes": _safe_size(p)}, [note or "不可用"])
                )
            else:
                title, _info = _extract_model(data) if isinstance(data, dict) else (None, {})
                title2 = None
                if isinstance(data, dict):
                    for k in ("title", "description", "name", "model"):
                        if isinstance(data.get(k), str) and data[k].strip():
                            title2 = data[k].strip()[:160]
                            break
                metrics = {"title": title2 or title, "json_keys": list(data.keys())[:15] if isinstance(data, dict) else None}
                items.append(
                    make_item(
                        rel,
                        True,
                        "misc_presence",
                        STATUS_UNVERIFIED,
                        metrics,
                        ["仅统计存在与标题/结构摘要，未解析为求解结论"],
                    )
                )
        else:
            metrics = {"bytes": _safe_size(p), "suffix": p.suffix.lower()}
            items.append(
                make_item(rel, True, "misc_presence", STATUS_UNVERIFIED, metrics, ["仅统计存在（非文本/JSON 文件）"])
            )
    return items


def scan_all(root: Path) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    items.extend(_scan_maxwell(root))
    items.extend(_scan_maxwell_via3d(root))
    items.extend(_scan_maxwell_via3d_validation(root))
    items.extend(_scan_femm_coupled_new(root))
    items.extend(_scan_femm_ac_probe(root))
    items.extend(_scan_plecs_live(root))
    # artifacts/plecs_llc16k_structure.json
    struct_path = root / "artifacts" / "plecs_llc16k_structure.json"
    data, exists, note = _load_json_file(struct_path)
    if data is None:
        status = STATUS_NOT_FOUND if not exists else STATUS_UNVERIFIED
        items.append(
            make_item(
                _rel(root, struct_path),
                exists,
                "plecs_structure",
                status,
                {"bytes": _safe_size(struct_path)},
                [note or "不可用"],
            )
        )
    else:
        status, metrics, notes = _summarize_plecs_structure(data)
        items.append(make_item(_rel(root, struct_path), True, "plecs_structure", status, metrics, notes))
    items.extend(_scan_validation_and_models_new(root))
    items.extend(_scan_v017_artifacts(root))
    items.extend(_scan_v018_artifacts(root))
    items.extend(_scan_datasets(root))
    items.extend(_scan_docs_and_misc(root))
    return items


# ---------------------------------------------------------------------------
# verified metric list & counts
# ---------------------------------------------------------------------------


def _collect_verified_metrics(item: dict[str, Any]) -> list[dict[str, Any]]:
    if item["status"] != STATUS_VERIFIED:
        return []
    m = item["metrics"]
    kind = item["kind"]
    path = item["path"]
    out: list[dict[str, Any]] = []

    def add(metric: str, value: Any, evidence: str) -> None:
        if value is None:
            return
        out.append(
            {
                "path": path,
                "kind": kind,
                "metric": metric,
                "value": _compact(value, max_list=8, max_str=120),
                "evidence": evidence[:200],
            }
        )

    if kind in ("maxwell_result", "maxwell_validation_summary"):
        ev = "status={}; solved={}; cleanup_ok={}".format(
            (m.get("status_texts") or ["?"])[0], m.get("solved"), m.get("cleanup_ok")
        )
        add("frequencies_hz", m.get("frequencies_hz"), ev)
        add("r_ac_ohm", m.get("r_ac_ohm"), ev)
        add("r_dc_ohm", m.get("r_dc_ohm"), ev)
        add("r_ac_over_r_dc", m.get("r_ac_over_r_dc"), ev)
        for row in (m.get("r_ac_by_frequency") or [])[:4]:
            if isinstance(row, dict):
                add(f"r_ac_ohm@{_fmt_freq([row['frequency_hz']])}", row.get("r_ac_ohm"), ev)
        if m.get("cases_total"):
            add("cases_verified", m.get("cases_verified"), f"cases_verified/cases_total={m.get('cases_verified')}/{m.get('cases_total')}")
        for i, c in enumerate((m.get("cases") or [])[:4]):
            if c.get("verified"):
                cev = f"case[{i}] verified; solved={c.get('solved')}"
                add(f"cases[{i}].frequencies_hz", c.get("frequencies_hz"), cev)
                add(f"cases[{i}].r_ac_ohm", c.get("r_ac_ohm"), cev)
                add(f"cases[{i}].r_dc_ohm", c.get("r_dc_ohm"), cev)
    elif kind in ("femm_n20_full_summary", "femm_n20_full_layout"):
        ev = "status={}; verified={}".format((m.get("status_texts") or ["?"])[0], m.get("verified"))
        if kind == "femm_n20_full_summary":
            add("n_layouts", m.get("n_layouts"), ev)
            for key in (
                "sharing_factor_range",
                "geometry_factor_total_range",
                "geometry_factor_sheet_range",
                "r_total_eff_ohm_range",
                "p_total_w_range",
            ):
                add(key, m.get(key), ev)
            for key in ("sharing_factor", "geometry_factor_total", "r_total_eff_ohm"):
                add(key, m.get(key), ev)
        else:
            for key in ("sharing_factor", "geometry_factor_total", "geometry_factor_sheet", "r_total_eff_ohm"):
                add(key, m.get(key), ev)
    elif kind == "femm_n20_mesh_sensitivity":
        ev = "status={}; mesh_converged={}".format((m.get("status_texts") or ["?"])[0], m.get("mesh_converged"))
        add("n_levels", m.get("n_levels"), ev)
        add("max_relative_change", m.get("max_relative_change"), ev)
        add("tolerance", m.get("tolerance"), ev)
        add("mesh_converged", m.get("mesh_converged"), ev)
        for key in ("sharing_factor_range", "geometry_factor_total_range", "r_total_eff_ohm_range"):
            add(key, m.get(key), ev)
    elif kind == "femm_ac_probe":
        ev = "status={}; validation_checks_failed={}".format(
            (m.get("status_texts") or ["?"])[0], m.get("validation_checks_failed")
        )
        sub = m.get("subkind")
        add("frequencies_hz", m.get("frequencies_hz"), ev)
        add("r_ac_ohm", m.get("r_ac_ohm"), ev)
        add("r_dc_ohm", m.get("r_dc_ohm"), ev)
        add("r_ac_over_r_dc", m.get("r_ac_over_r_dc"), ev)
        for row in (m.get("r_ac_by_frequency") or [])[:4]:
            add(f"r_ac_ohm@{_fmt_freq([row['frequency_hz']])}", row.get("r_ohm"), ev)
        for k, v in list((m.get("metrics") or {}).items())[:3]:
            add(k, v, ev)
        if sub:
            add("subkind", sub, ev)
        kr = m.get("key_results")
        if isinstance(kr, dict):
            if sub == "foil_scan_v014":
                add("cases_solved", kr.get("cases_solved"), ev)
                rng = kr.get("r_ac_over_r_dc_range_by_frequency_khz") or {}
                add("r_ac_over_r_dc_range_100khz", rng.get("100"), ev)
                add("r_ac_over_r_dc_range_400khz", rng.get("400"), ev)
                add("width_trend", kr.get("width_trend"), ev)
                add("frequency_monotonic", kr.get("frequency_monotonic"), ev)
            elif sub == "airbox_sensitivity_v015":
                add("solves_solved", kr.get("solves_solved"), ev)
                add("expanded_60x40_max_abs_rel_change_r_ac", kr.get("expanded_60x40_max_abs_rel_change_r_ac"), ev)
                add("extra_large_80x50_max_abs_rel_change_r_ac", kr.get("extra_large_80x50_max_abs_rel_change_r_ac"), ev)
                add("width_trend_robust_to_airbox", kr.get("width_trend_robust_to_airbox"), ev)
            elif sub == "mesh_convergence_v015":
                add("cases_converged", kr.get("cases_converged"), ev)
                add("max_finest_two_abs_rel_change", kr.get("max_finest_two_abs_rel_change"), ev)
                add("convergence_threshold_rel", kr.get("convergence_threshold_rel"), ev)
                add("by_case", kr.get("by_case"), ev)
            elif sub == "multilayer_scan_v015":
                add("cases_solved", kr.get("cases_solved"), ev)
                add("f_r_by_frequency_khz", kr.get("f_r_by_frequency_khz"), ev)
                add("mesh_check", kr.get("mesh_check"), ev)
            elif sub == "two_foil_proximity_v015":
                add("maxwell_comparison", kr.get("maxwell_comparison"), ev)
                add("validation_checks_total", m.get("validation_checks_total"), ev)
                add(
                    "max_abs_rel_diff_femm_vs_maxwell_r_ac_over_r_dc",
                    kr.get("max_abs_rel_diff_femm_vs_maxwell_r_ac_over_r_dc"),
                    ev,
                )
    elif kind == "ac_model_comparison":
        ev = "status={}; checks_failed={}; gating_total={}".format(
            (m.get("status_texts") or ["?"])[0], m.get("checks_failed"), m.get("checks_gating_total")
        )
        add("matched_count", m.get("matched_count"), ev)
        add("max_relative_difference", m.get("max_relative_difference"), ev)
        add("mean_absolute_relative_difference", m.get("mean_absolute_relative_difference"), ev)
        add("checks_total", m.get("checks_total"), ev)
        add("checks_gating_total", m.get("checks_gating_total"), ev)
        add("matched_comparisons", m.get("matched_comparisons"), ev)
        add("one_d_applicability", m.get("one_d_applicability"), ev)
    elif kind == "ood_family_check":
        ev = "status={}; decision={}; fallback={}".format(
            (m.get("status_texts") or ["?"])[0],
            m.get("decision"),
            m.get("fallback_to_real_simulation"),
        )
        add("ood_family", m.get("ood_family"), ev)
        add("k_geom_target_femm", m.get("k_geom_target_femm"), ev)
        add("k_geom_pred_observation_only", m.get("k_geom_pred_observation_only"), ev)
        add("hard_prediction_rel_error_pct", m.get("hard_prediction_rel_error_pct"), ev)
        add("fallback_to_real_simulation", m.get("fallback_to_real_simulation"), ev)
        add("feature_domain", m.get("feature_domain"), ev)
        add("raw_param_domain", m.get("raw_param_domain"), ev)
    elif kind == "plecs_live":
        ev = "execution_flags={}; status={}".format(
            m.get("execution_flags"), (m.get("status_texts") or ["?"])[0]
        )
        add("simulated", m.get("simulated"), ev)
        add("stop_time_s", m.get("stop_time_s"), ev)
        for k, v in list((m.get("metrics") or {}).items())[:5]:
            add(k, v, ev)
    elif kind in ("dataset_jsonl", "dataset_json"):
        ev = "records={}; nonempty={}; provenance={}".format(
            m.get("record_count"), m.get("nonempty_records"), m.get("provenance_records")
        )
        add("record_count", m.get("record_count"), ev)
        add("nonempty_records", m.get("nonempty_records"), ev)
        add("provenance_records", m.get("provenance_records"), ev)
        add("provenance_ratio", m.get("provenance_ratio"), ev)
    return out


def build_counts(items: list[dict[str, Any]]) -> dict[str, Any]:
    status_counts = Counter(it["status"] for it in items)
    kind_counts = Counter(it["kind"] for it in items)
    return {
        "total_items": len(items),
        "verified": status_counts.get(STATUS_VERIFIED, 0),
        "unverified": status_counts.get(STATUS_UNVERIFIED, 0),
        "not_found": status_counts.get(STATUS_NOT_FOUND, 0),
        "present_items": sum(1 for it in items if it["exists"]),
        "by_status": {s: status_counts.get(s, 0) for s in ALL_STATUSES},
        "by_kind": dict(sorted(kind_counts.items())),
    }


def build_cleanup_summary(items: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate self-reported cleanup manifests across scanned items (no double counting)."""
    aggregated: set[str] = set()
    for it in items:
        rec = (it.get("metrics") or {}).get("cleanup_record")
        if isinstance(rec, dict) and isinstance(rec.get("aggregate_of"), list):
            aggregated.update(str(x) for x in rec["aggregate_of"])
    rows: list[dict[str, Any]] = []
    total_bytes = 0
    total_files = 0
    prior_bytes = 0
    prior_files = 0
    all_ok = True
    for it in items:
        if it["path"] in aggregated:
            continue
        rec = (it.get("metrics") or {}).get("cleanup_record")
        if not isinstance(rec, dict):
            continue
        if rec.get("bytes") is None and rec.get("files") is None:
            continue
        b = int(rec["bytes"]) if _is_number(rec.get("bytes")) else 0
        f = int(rec["files"]) if _is_number(rec.get("files")) else 0
        pb = int(rec["prior_attempts_bytes"]) if _is_number(rec.get("prior_attempts_bytes")) else 0
        pf = int(rec["prior_attempts_files"]) if _is_number(rec.get("prior_attempts_files")) else 0
        ok = rec.get("ok")
        if ok is False:
            all_ok = False
        total_bytes += b
        total_files += f
        prior_bytes += pb
        prior_files += pf
        row: dict[str, Any] = {
            "path": it["path"],
            "kind": it["kind"],
            "status": it["status"],
            "files": f,
            "bytes": b,
            "ok": ok,
        }
        if rec.get("status"):
            row["cleanup_status"] = rec["status"]
        if pb or pf:
            row["prior_attempts_files"] = pf
            row["prior_attempts_bytes"] = pb
            if rec.get("prior_attempts"):
                row["prior_attempts"] = rec["prior_attempts"]
        rows.append(row)
    total_incl = total_bytes + prior_bytes
    return {
        "items_with_cleanup_record": len(rows),
        "total_files": total_files,
        "total_bytes": total_bytes,
        "total_mb_decimal": round(total_bytes / 1e6, 3),
        "prior_attempts_files": prior_files,
        "prior_attempts_bytes": prior_bytes,
        "total_bytes_including_prior_attempts": total_incl,
        "total_mb_including_prior_attempts": round(total_incl / 1e6, 3),
        "excluded_aggregate_source_paths": sorted(aggregated),
        "all_records_ok": all_ok if rows else None,
        "items": rows,
        "notes": [
            "字节/文件数来自各 artifact 自身记录的清理清单（原始文件已哈希后删除，无法从本汇总重新读取或复算哈希）。",
            "每个 scanned item 仅计一次；prior_failed_attempts 单列（如 multilayer_scan_v015 先前已解算尝试 MemoryError 清理）。",
            "PLECS attempt summary 聚合其 runs 的临时副本清理，底层 run JSON 不重复计入。",
            "仅覆盖本汇总扫描到的 item；数据集下载/OA PDF/GitHub 临时目录等其它清理不在本表。",
        ],
    }


def build_summary(root: Path) -> dict[str, Any]:
    items = scan_all(root)
    counts = build_counts(items)
    cleanup_summary = build_cleanup_summary(items)

    def _reason(it: dict[str, Any], default: str) -> str:
        s = "; ".join(it["notes"]) or default
        return s if len(s) <= 300 else s[:299] + "…"

    unverified = [
        {"path": it["path"], "kind": it["kind"], "status": it["status"], "reason": _reason(it, "缺少验证证据")}
        for it in items
        if it["status"] == STATUS_UNVERIFIED
    ]
    missing = [
        {"path": it["path"], "kind": it["kind"], "status": it["status"], "reason": _reason(it, "文件缺失")}
        for it in items
        if it["status"] == STATUS_NOT_FOUND
    ]
    combined = [dict(x) for x in missing + unverified]
    vmetrics: list[dict[str, Any]] = []
    for it in items:
        vmetrics.extend(_collect_verified_metrics(it))
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "counts": counts,
        "cleanup_summary": cleanup_summary,
        "items": items,
        "unverified": unverified,
        "missing": missing,
        "unverified_or_missing": combined,
        "verified_metric_list": vmetrics,
    }


# ---------------------------------------------------------------------------
# Markdown rendering
# ---------------------------------------------------------------------------


def _md_cell(v: Any) -> str:
    if v is None:
        return "—"
    if isinstance(v, bool):
        return "是" if v else "否"
    if isinstance(v, float):
        if not math.isfinite(v):
            return str(v)
        return f"{v:.5g}"
    s = str(v).replace("|", "\\|").replace("\n", " ")
    return s if len(s) <= 200 else s[:199] + "…"


def _pct(v: Any, digits: int = 3) -> str:
    if not _is_number(v):
        return "—"
    return f"{float(v) * 100:.{digits}f}%"


def _fmt_mb(n: Any) -> str:
    if not _is_number(n):
        return "—"
    return f"{float(n) / 1e6:.3f} MB"


def _render_ac_study_cells(it: dict[str, Any]) -> tuple[Any, ...]:
    m = it["metrics"]
    sub = m.get("subkind") or "—"
    header = f"`{it['path']}`"
    if not it["exists"]:
        return (header, it["status"], sub, "—", "—", "; ".join(it["notes"]) or "—")
    kr = m.get("key_results") if isinstance(m.get("key_results"), dict) else {}
    study_label = {
        "foil_scan_v014": "V0.1.4 单箔 18 组扫描",
        "airbox_sensitivity_v015": "V0.1.5 空气盒敏感性",
        "mesh_convergence_v015": "V0.1.5 铜网格收敛",
        "multilayer_scan_v015": "V0.1.5 4 层 block vs interleaved",
        "two_foil_proximity_v015": "V0.1.5 双箔邻近 vs Maxwell 3-D",
        "foil_1mhz_v016": "V0.1.6 1 MHz 探针",
        "multilayer_mesh_v016": "V0.1.6 多层铜/空气网格收敛",
        "temperature_sweep_v016": "V0.1.6 温度扫描探针",
        "two_foil_convergence_v016": "V0.1.6 双箔网格/空气盒收敛",
        "multilayer_mesh_400k_v017": "V0.1.7 4 层 400 kHz 铜/空气网格",
        "multilayer_gap_sweep_v017": "V0.1.7 4 层间隙扫描",
        "foil_1mhz_mesh_v017": "V0.1.7 1 MHz 3 档网格收敛",
        "freq_sweep_100c_v017": "V0.1.7 100°C 宽频扫描",
    }.get(sub, f"V0.1.7 {sub[:-5]}" if isinstance(sub, str) and sub.endswith("_v017") else (f"V0.1.6 {sub[:-5]}" if isinstance(sub, str) and sub.endswith("_v016") else sub))
    key_results = ""
    if sub == "foil_scan_v014":
        byf = kr.get("r_ac_over_r_dc_range_by_frequency_khz") or {}
        r100, r400 = byf.get("100"), byf.get("400")

        def _rng(r: Any) -> str:
            return f"{float(r[0]):.4g}–{float(r[1]):.4g}" if isinstance(r, list) and len(r) == 2 else "—"

        wt = kr.get("width_trend") or {}
        fm = kr.get("frequency_monotonic") or {}
        key_results = (
            f"{kr.get('cases_solved')}/{kr.get('cases_recorded')} solved; R_ac/R_dc 100 kHz {_rng(r100)}, "
            f"400 kHz {_rng(r400)}; 宽箔更高 {wt.get('wider_higher_pairs')}/{wt.get('pairs_checked')}"
            f"（预注册窄箔更高 {wt.get('narrower_higher_pairs')}/{wt.get('pairs_checked')}）; "
            f"频率单调 {fm.get('pairs_satisfied')}/{fm.get('pairs_checked')}"
        )
    elif sub == "airbox_sensitivity_v015":
        key_results = (
            f"{kr.get('solves_solved')}/{kr.get('solves_planned')} solves; 最大|ΔR_ac| 60×40={_pct(kr.get('expanded_60x40_max_abs_rel_change_r_ac'))}, "
            f"80×50={_pct(kr.get('extra_large_80x50_max_abs_rel_change_r_ac'))}; "
            f"width_trend_robust={kr.get('width_trend_robust_to_airbox')}; "
            f"standard_vs_v014_max_diff={kr.get('standard_vs_v014_max_abs_rel_diff')}"
        )
    elif sub == "mesh_convergence_v015":
        by_case = kr.get("by_case") if isinstance(kr.get("by_case"), list) else []
        parts = [
            f"{c.get('case_id')}={_pct(c.get('finest_two_abs_rel_change'))}"
            for c in by_case
            if isinstance(c, dict) and c.get("case_id")
        ]
        key_results = (
            f"{kr.get('cases_converged')}/{kr.get('cases')} cases converged (4 档铜网格); "
            f"最细两档 |ΔR_ac|: {', '.join(parts) or '—'} (阈 {_pct(kr.get('convergence_threshold_rel'), 1)})"
        )
    elif sub == "multilayer_scan_v015":
        fr = kr.get("f_r_by_frequency_khz") or {}
        parts = []
        for fk in sorted(fr):
            v = fr[fk] if isinstance(fr[fk], dict) else {}
            if _is_number(v.get("femm_block_f_r")) and _is_number(v.get("femm_interleaved_f_r")):
                parts.append(
                    f"{fk} kHz block F_R={float(v['femm_block_f_r']):.4g} vs interleaved {float(v['femm_interleaved_f_r']):.4g}"
                    f" (Dowell {float(v.get('dowell_block_f_r') or 0):.4g}/{float(v.get('dowell_interleaved_f_r') or 0):.4g})"
                )
        mc = kr.get("mesh_check") or {}
        key_results = (
            f"{kr.get('cases_solved')}/{kr.get('cases_recorded')} solved; " + "; ".join(parts)
            + f"; 两档网格噪声 ≤{_pct(mc.get('max_abs_rel_diff_per_layer_r_ac'))}"
        )
    elif sub == "two_foil_proximity_v015":
        rows = kr.get("maxwell_comparison") if isinstance(kr.get("maxwell_comparison"), list) else []
        parts = []
        for r in rows[:2]:
            if isinstance(r, dict) and _is_number(r.get("femm_r_ac_over_r_dc")) and _is_number(r.get("maxwell_r_ac_over_r_dc")):
                parts.append(
                    f"{_fmt_freq([r.get('frequency_hz')])}: FEMM {float(r['femm_r_ac_over_r_dc']):.4g} vs Maxwell "
                    f"{float(r['maxwell_r_ac_over_r_dc']):.4g} ({float(r.get('rel_diff_pct') or 0.0):+.2f}%)"
                )
        key_results = (
            f"{kr.get('cases')} cases; " + "; ".join(parts)
            + f"; checks {m.get('validation_checks_total')} 项通过, 失败={m.get('validation_checks_failed')}"
        )
    elif sub.endswith("_v016") or sub.endswith("_v017"):
        parts = []
        if kr.get("cases_recorded") is not None:
            parts.append(
                f"cases solved {kr.get('cases_solved')}/{kr.get('cases_recorded')} (checks passed {kr.get('cases_passed_checks')})"
            )
        if kr.get("runs_planned") is not None:
            parts.append(
                f"runs solved {kr.get('runs_solved')}/{kr.get('runs_planned')} (recorded {kr.get('runs_recorded')})"
            )
        if kr.get("runs_count") is not None:
            parts.append(f"runs solved {kr.get('runs_solved_count')}/{kr.get('runs_count')}")
        if kr.get("validation_checks_total") is not None:
            parts.append(f"checks {kr.get('validation_checks_total')} failed={kr.get('validation_checks_failed')}")
        if kr.get("errors_count"):
            parts.append(f"errors={kr.get('errors_count')}")
        if kr.get("skipped_runs_count"):
            parts.append(f"skipped_runs={kr.get('skipped_runs_count')}")
        if kr.get("mesh_noise_gating_ok") is not None:
            parts.append(f"mesh_noise_gating_ok={kr.get('mesh_noise_gating_ok')}")
        if kr.get("frequency_monotonic_all_ok") is not None:
            parts.append(f"freq_monotonic_all_ok={kr.get('frequency_monotonic_all_ok')}")
        cmc = kr.get("copper_mesh_convergence") or {}
        f2 = [f"{k}={_pct(v)}" for k, v in cmc.items() if "finest_two" in str(k) and _is_number(v)]
        if f2:
            parts.append("finest_two: " + ", ".join(f2[:2]))
        ams = kr.get("air_mesh_sensitivity") or {}
        if ams:
            parts.append(f"air_mesh Δ={_pct(ams.get('abs_rel_change'))} passed={ams.get('passed')}")
        wbs = kr.get("wide_box_sensitivity") or {}
        if wbs:
            parts.append(f"wide_box Δ={_pct(wbs.get('abs_rel_change'))} passed={wbs.get('passed')}")
        rep = kr.get("reproducibility_vs_v015") or {}
        if rep:
            parts.append(f"repro_v015={rep.get('passed')}")
        m3 = kr.get("maxwell_3d_comparison") or {}
        if m3:
            parts.append(
                f"maxwell max|rel|={_pct(m3.get('max_abs_rel_diff_r_ac_over_r_dc'), 2)} within10pct={m3.get('all_within_10pct')}"
            )
        key_results = "; ".join(parts) or _fmt_kv_brief(kr, None, 4) if kr else "—"
    else:
        key_results = _fmt_kv_brief(kr, None, 4) if kr else "—"
    checks_bits: list[str] = []
    cr = m.get("cleanup_record") if isinstance(m.get("cleanup_record"), dict) else {}
    if cr:
        checks_bits.append(f"清理 {cr.get('files')} 文件 / {_fmt_mb(cr.get('bytes'))} (ok={cr.get('ok')})")
        if cr.get("prior_attempts_bytes"):
            checks_bits.append(
                f"先前失败尝试 {cr.get('prior_attempts_files')} 文件 / {_fmt_mb(cr.get('prior_attempts_bytes'))}"
            )
    if m.get("validation_checks_total") is not None and sub != "two_foil_proximity_v015":
        checks_bits.append(f"checks={m.get('validation_checks_total')} failed={m.get('validation_checks_failed')}")
    if m.get("cleanup_ok") is False:
        checks_bits.append("清理异常")
    return (header, it["status"], study_label, key_results or "—", "; ".join(checks_bits) or "—", "; ".join(it["notes"]) or "—")


def _render_analysis_cells(it: dict[str, Any]) -> tuple[Any, ...]:
    m = it["metrics"]
    kind = it["kind"]
    header = f"`{it['path']}`"
    cat = {
        "ac_model_comparison": "V0.1.5 跨模型 AC 对比（辅助）",
        "dowell_femm_comparison": "V0.1.5 Dowell vs FEMM 离线对照",
        "ood_family_check": "V0.1.5 v003 OOD 门禁检查",
        "core_loss_examples": "V0.1.5 核心损耗示例 (L0)",
        "v017_domain_gate": "V0.1.7 v003 域门禁加固 (KI-14)",
        "v017_additional_heldout": "V0.1.7 独立 held-out 观察 (FEMM)",
        "v017_maxwell_v016_audit": "V0.1.7 V0.1.6 Maxwell 2via 独立审计",
        "v017_curated_reproduction": "V0.1.7 v016 文献基准 L0 复现记录",
        "v017_fbw_external_trends": "V0.1.7 FBW 外部参考趋势分析",
        "v017_n20_temperature": "V0.1.7 N=20 耦合等温温度缩放",
        "v017_llc_fha_budget": "V0.1.7 LLC FHA 联合预算示例 (L0)",
        "v017_thermal_dynamic": "V0.1.7 L0 瞬态热 / 过孔阵列示例",
        "v018_domain_gate": "V0.1.8 通用联合支持门禁 (KI-14)",
        "v018_v004_candidate": "V0.1.8 隔离 v004 研究候选",
        "v018_multifamily": "V0.1.8 多族独立 FEMM 验证",
        "v018_maxwell_dc": "V0.1.8 Maxwell DC Conduction 记录",
        "v018_maxwell_terminal": "V0.1.8 Maxwell 端子平衡证据审计",
        "v018_maxwell_plan": "V0.1.8 Maxwell 绕组/磁芯/热 dry-run 方案",
        "v018_plecs_signal_map": "V0.1.8 PLECS 53 列信号映射 (只读)",
        "v018_plecs_strategy": "V0.1.8 PLECS 运行策略评估 (只读)",
        "v018_insulation_emc": "V0.1.8 L0 绝缘/EMC 原型示例",
        "v018_ac_coupled_data": "V0.1.8 独立 AC/耦合研究数据集",
        "v018_coupled_candidate": "V0.1.8 耦合 N=20 布局研究候选",
        "v018_l4_package": "V0.1.8 L4 低能量实验就绪包模板",
        "v018_l4_hardening": "V0.1.8 L4 导入模块边界加固",
        "v018_thermal_hardening": "V0.1.8 热模块边界加固",
        "v018_loss_llc_hardening": "V0.1.8 损耗/LLC 模块边界加固",
        "v018_waveform_hardening": "V0.1.8 波形分析模块边界加固",
        "v018_test_isolation_audit": "V0.1.8 测试隔离/可移植性审计",
    }.get(kind, kind)
    if not it["exists"]:
        return (cat, header, it["status"], "—", "—", "—", "; ".join(it["notes"]) or "—")
    qty = "—"
    kpi = "—"
    cleanup = "—"
    if isinstance(m.get("v017_render"), dict):
        qty = m["v017_render"].get("quantity") or "—"
        kpi = m["v017_render"].get("key_result") or "—"
        cleanup = m["v017_render"].get("cleanup_note") or "—"
    elif isinstance(m.get("v018_render"), dict):
        qty = m["v018_render"].get("quantity") or "—"
        kpi = m["v018_render"].get("key_result") or "—"
        cleanup = m["v018_render"].get("cleanup_note") or "—"
    elif kind == "ac_model_comparison":
        qty = f"matched={m.get('matched_count')}; unmatched={(m.get('unmatched') or {}).get('count')}"
        kpi = (
            f"FEMM 2-D vs Maxwell 3-D 最大|rel|={_pct(m.get('max_relative_difference'), 2)}, "
            f"平均={_pct(m.get('mean_absolute_relative_difference'), 2)}; "
            f"checks {m.get('checks_total')}（gating {m.get('checks_gating_total')}）failed={m.get('checks_failed')}"
        )
        cleanup = "本记录无清理清单"
    elif kind == "dowell_femm_comparison":
        ov = m.get("overall") or {}
        vs2 = ov.get("vs_symmetric_1d") or {}
        vsd = ov.get("vs_dowell_m1") or {}
        qty = f"cases={m.get('cases_total')}; status={m.get('record_status')}"
        kpi = (
            f"FEMM vs 双面 1-D 平均 signed {_pct(vs2.get('mean_signed_rel_err'), 2)} (最大 |{_pct(vs2.get('max_abs_rel_err'), 2)}|); "
            f"vs Dowell m=1 平均 signed {_pct(vsd.get('mean_signed_rel_err'), 2)}, 平均绝对 {_pct(vsd.get('mean_abs_rel_err'), 2)}, "
            f"范围 {_pct(vsd.get('min_signed_rel_err'), 2)}…{_pct(vsd.get('max_signed_rel_err'), 2)}; "
            f"落在 1-D 括号间 {ov.get('between_1d_refs_count')}/{ov.get('n')}, 高于两者 {ov.get('above_both_count')}"
        )
        cleanup = "离线对照，无新求解/无清理清单"
    elif kind == "ood_family_check":
        qty = f"{m.get('ood_family')}; decision={m.get('decision')}"
        kpi = (
            f"K_geom FEMM={m.get('k_geom_target_femm')}; feature in_domain={(m.get('feature_domain') or {}).get('in_domain')} "
            f"(outside_z={(m.get('feature_domain') or {}).get('outside_z')}); raw in_domain={(m.get('raw_param_domain') or {}).get('in_domain')}; "
            f"fallback={m.get('fallback_to_real_simulation')}; 硬预测 {m.get('k_geom_pred_observation_only')} "
            f"({_pct(float(m['hard_prediction_rel_error_pct']) / 100.0, 3) if _is_number(m.get('hard_prediction_rel_error_pct')) else '—'}) 仅观察"
        )
        cr = m.get("cleanup_record") or {}
        cleanup = f"清理 {cr.get('files')} 文件 / {_fmt_mb(cr.get('bytes'))} (ok={cr.get('ok')})" if cr else "—"
    elif kind == "core_loss_examples":
        s = m.get("summary") or {}
        ds = m.get("dataset") or {}
        qty = f"examples={s.get('total')}; dataset records={ds.get('record_count')}"
        kpi = (
            f"in-domain {s.get('computed_in_domain')} / 外推 {s.get('computed_extrapolation')} / 拒绝 {s.get('rejected')}; "
            f"all_outcomes_match_expectations={s.get('all_outcomes_match_expectations')}; 非验证设计输入"
        )
        cleanup = "无数值求解/无清理清单"
    return (cat, header, it["status"], qty, kpi, cleanup, "; ".join(it["notes"]) or "—")


def _fmt_ohm(v: Any) -> str:
    if not _is_number(v):
        return "—"
    x = float(v)
    if x == 0:
        return "0 Ω"
    if abs(x) < 1:
        return f"{x * 1e3:.4g} mΩ"
    return f"{x:.4g} Ω"


def _fmt_freq(freqs: Any) -> str:
    if not isinstance(freqs, (list, tuple)):
        return _fmt_ohm(freqs) if _is_number(freqs) else "—"
    vals = [float(f) for f in freqs if _is_number(f)]
    if not vals:
        return "—"
    parts = []
    for f in vals[:6]:
        if f >= 1e6:
            parts.append(f"{f / 1e6:.4g} MHz")
        elif f >= 1e3:
            parts.append(f"{f / 1e3:.4g} kHz")
        else:
            parts.append(f"{f:.4g} Hz")
    if len(vals) > 6:
        parts.append(f"…+{len(vals) - 6}")
    return ", ".join(parts)


def _fmt_dict_brief(d: Any, tokens: tuple[str, ...] | None = None, max_items: int = 2) -> str:
    if not isinstance(d, dict) or not d:
        return "—"
    items = []
    for k, v in d.items():
        key_l = str(k).lower().split(".")[-1]
        if tokens and not any(t in key_l for t in tokens):
            continue
        if _is_number(v) or isinstance(v, bool):
            items.append(f"{key_l}={_md_cell(v)}")
        if len(items) >= max_items:
            break
    return ", ".join(items) if items else "—"


def _fmt_analytical(m: dict[str, Any]) -> str:
    d = m.get("analytical")
    if not isinstance(d, dict) or not d:
        return "—"
    items: list[str] = []
    if _is_number(d.get("max_error_vs_analytic_pct")):
        items.append(f"max_err={_md_cell(d['max_error_vs_analytic_pct'])}%")
    rows = m.get("r_ac_by_frequency")
    if isinstance(rows, list):
        errs = [
            (r.get("frequency_hz"), r.get("error_vs_analytic_pct"))
            for r in rows
            if isinstance(r, dict) and _is_number(r.get("error_vs_analytic_pct"))
        ]
        if errs:
            lo = min(errs, key=lambda x: x[1])
            hi = max(errs, key=lambda x: x[1])
            items.append(
                f"err {lo[1]:.4g}%@{_fmt_freq([lo[0]])}~{hi[1]:.4g}%@{_fmt_freq([hi[0]])}"
            )
    def _label(key: str) -> str:
        parts = [p for p in str(key).lower().split(".") if p]
        leaf = parts[-1] if parts else str(key).lower()
        for part in parts[:-1]:
            if ("hz" in part or "khz" in part or "mhz" in part) and len(part) <= 16:
                return f"{part.replace('_', '')} {leaf}"
        return leaf

    if not items:
        seen_labels: set[str] = set()
        for tok in ("error_pct", "error", "deviation", "pct", "diff", "rel", "ratio"):
            for k, v in d.items():
                kl = str(k).lower().split(".")[-1]
                if tok in kl and _is_number(v):
                    label = _label(k)
                    if label not in seen_labels:
                        items.append(f"{label}={_md_cell(v)}")
                        seen_labels.add(label)
                    if len(items) >= 2:
                        break
            if len(items) >= 2:
                break
    if not items:
        for k, v in d.items():
            if _is_number(v):
                items.append(f"{_label(k)}={_md_cell(v)}")
            if len(items) >= 2:
                break
    return "; ".join(items[:2]) if items else "—"


def _fmt_counts_brief(d: Any) -> str:
    if not isinstance(d, dict) or not d:
        return "—"
    return ", ".join(f"{k}={v}" for k, v in list(d.items())[:6])


def render_markdown(summary: dict[str, Any]) -> str:
    items: list[dict[str, Any]] = summary["items"]
    by_kind: dict[str, list[dict[str, Any]]] = {}
    for it in items:
        by_kind.setdefault(it["kind"], []).append(it)
    c = summary["counts"]
    lines: list[str] = []
    lines.append("# 新产出数据汇总 (new_data_summary)")
    lines.append("")
    lines.append(f"- 生成时间 (UTC): `{summary['generated_at']}`")
    lines.append(
        "- 统计: 共 {total} 项；VERIFIED {v}；UNVERIFIED {u}；NOT_FOUND {n}（文件存在 {p} 项）".format(
            total=c["total_items"], v=c["verified"], u=c["unverified"], n=c["not_found"], p=c["present_items"]
        )
    )
    lines.append(
        "- 状态说明: `VERIFIED` 仅表示文件存在且其自身记录的真实求解/通过校验证据满足脚本核对规则；"
        "`UNVERIFIED` 表示存在但未求解/未通过校验/仅元数据/仅存在性；`NOT_FOUND` 表示缺失（`availability=NOT_AVAILABLE`）。"
        "任何阶段均为 `NOT_RELEASED`，不构成物理放行。"
    )
    cs = summary.get("cleanup_summary") or {}
    if cs:
        lines.append(
            "- 清理记录（artifact 自报，详见 §8）: {n} 项；合计 {files} 文件 / {mb:.3f} MB（{b} B）；"
            "先前失败尝试另计 {pf} 文件 / {pb} B；all_records_ok={ok}".format(
                n=cs.get("items_with_cleanup_record"),
                files=cs.get("total_files"),
                mb=float(cs.get("total_mb_decimal") or 0.0),
                b=cs.get("total_bytes"),
                pf=cs.get("prior_attempts_files"),
                pb=cs.get("prior_attempts_bytes"),
                ok=cs.get("all_records_ok"),
            )
        )
    lines.append("")
    lines.append("## 1. Maxwell 真实求解结果 (L3)")
    lines.append("")
    lines.append("| 路径 | 状态 | 模型 | 频率 | R_ac | R_dc | 解析对比 | 真实求解/校验 | 清理 | 备注 |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|")
    mw_items = by_kind.get("maxwell_result", []) + by_kind.get("maxwell_validation_summary", [])
    for it in mw_items:
        m = it["metrics"]
        if m.get("cases_total"):
            cases_note = f"cases {m.get('cases_verified')}/{m.get('cases_total')}"
            rac_vals = [x["r_ac_ohm"] for x in (m.get("cases") or []) if _is_number(x.get("r_ac_ohm"))]
            rdc_vals = [x["r_dc_ohm"] for x in (m.get("cases") or []) if _is_number(x.get("r_dc_ohm"))]
            rac_disp = _fmt_ohm(m["r_ac_ohm"]) if _is_number(m.get("r_ac_ohm")) else (
                ", ".join(f"{v * 1e3:.4g} mΩ" for v in rac_vals[:4]) + ("…" if len(rac_vals) > 4 else "") if rac_vals else "—"
            )
            rdc_disp = _fmt_ohm(m["r_dc_ohm"]) if _is_number(m.get("r_dc_ohm")) else (
                ", ".join(f"{v * 1e3:.4g} mΩ" for v in rdc_vals[:4]) + ("…" if len(rdc_vals) > 4 else "") if rdc_vals else "—"
            )
            solved_disp = "是" if m.get("solved") is True else ("否" if m.get("solved") is False else "—")
            solved_disp += f" ({cases_note})"
            if it["exists"] and it["status"] != STATUS_VERIFIED:
                solved_disp += "; 未通过/未验证"
        else:
            by_f = m.get("r_ac_by_frequency")
            if isinstance(by_f, list) and len(by_f) > 1:
                parts = []
                for row in by_f[:5]:
                    if isinstance(row, dict) and _is_number(row.get("r_ac_ohm")):
                        parts.append(f"{_fmt_freq([row['frequency_hz']])}: {_fmt_ohm(row['r_ac_ohm'])}")
                if len(by_f) > 5:
                    parts.append("…")
                rac_disp = "; ".join(parts) if parts else _fmt_ohm(m.get("r_ac_ohm"))
            else:
                rac_disp = _fmt_ohm(m.get("r_ac_ohm"))
            rdc_disp = _fmt_ohm(m.get("r_dc_ohm"))
            if not it["exists"]:
                solved_disp = "—"
            else:
                solved_bit = (
                    "已求解" if m.get("solved") is True else ("未求解" if m.get("solved") is False else "求解未记录")
                )
                verdict = "校验通过" if it["status"] == STATUS_VERIFIED else "未通过/未验证"
                solved_disp = f"{solved_bit}; {verdict}"
        cleanup_disp = "—"
        if m.get("cleanup_ok") is True:
            cleanup_disp = "正常"
        elif m.get("cleanup_ok") is False:
            cleanup_disp = "异常"
        elif it["exists"]:
            cleanup_disp = "未记录"
        freq_disp = _fmt_freq(m.get("frequencies_hz")) if m.get("frequencies_hz") else "—"
        anal_disp = _fmt_analytical(m) if it["exists"] else "—"
        lines.append(
            "| "
            + " | ".join(
                _md_cell(x)
                for x in (
                    f"`{it['path']}`",
                    it["status"],
                    m.get("model"),
                    freq_disp,
                    rac_disp,
                    rdc_disp,
                    anal_disp,
                    solved_disp,
                    cleanup_disp,
                    "; ".join(it["notes"]) if it["notes"] else "—",
                )
            )
            + " |"
        )

    lines.append("")
    lines.append("## 1b. Maxwell 3D 2via 过孔（V0.1.4 单次求解 / V0.1.5 验证 campaign / 独立校验器）")
    lines.append("")
    lines.append("| 路径 | 状态 | 声明状态 | 频率/网格 | 关键数值 | 清理/失败原因 | 备注 |")
    lines.append("|---|---|---|---|---|---|---|")
    for it in (
        by_kind.get("maxwell_via3d_live", [])
        + by_kind.get("maxwell_via3d_validation", [])
        + by_kind.get("maxwell_via_validation_summary", [])
    ):
        m = it["metrics"]
        kind = it["kind"]
        header = f"`{it['path']}`"
        if not it["exists"]:
            row = (header, it["status"], "—", "—", "—", "—", "; ".join(it["notes"]) or "—")
            lines.append("| " + " | ".join(_md_cell(x) for x in row) + " |")
            continue
        if kind == "maxwell_via3d_live":
            vals = []
            if _is_number(m.get("r_ac_ohm")):
                vals.append(f"R_ac={_fmt_ohm(m['r_ac_ohm'])}")
            if _is_number(m.get("raw_solid_loss_w")):
                vals.append(f"SolidLoss={float(m['raw_solid_loss_w']):.6g} W")
            if _is_number(m.get("r_ac_over_r_dc_naive")):
                vals.append(f"R_ac/R_dc_naive={float(m['r_ac_over_r_dc_naive']):.4g}")
            mesh = m.get("mesh") or {}
            if _is_number(mesh.get("total_mesh_elements")):
                vals.append(
                    f"elements={int(mesh['total_mesh_elements'])} (copper tets {mesh.get('top_copper_tets')}), passes={mesh.get('adaptive_passes')}, "
                    f"mesh_conv_study={mesh.get('mesh_convergence_study_performed')}"
                )
            cr = m.get("cleanup_record") or {}
            clean_disp = (
                f"{cr.get('files')} 文件 / {_fmt_mb(cr.get('bytes'))} (ok={cr.get('ok')}); 进程清理 ok={m.get('process_cleanup_ok')}"
                if cr
                else "—"
            )
            row = (
                header,
                it["status"],
                str(m.get("record_status") or "—"),
                _fmt_freq(m.get("frequencies_hz")),
                "; ".join(vals) or "—",
                clean_disp,
                "; ".join(it["notes"]) or "—",
            )
        elif kind == "maxwell_via3d_validation":
            camp = m.get("campaign") or {}
            vals = [
                f"executed={camp.get('executed_case_count')} / solved={camp.get('solved_case_count')} / "
                f"failed={camp.get('failed_case_count')} / skipped={camp.get('skipped_case_count')}"
            ]
            repro = m.get("reproducibility") or {}
            if repro.get("performed"):
                vals.append(
                    f"100k_coarse_repro={repro.get('case_status')}: R_ac={repro.get('repro_r_ac_mohm')} mΩ, "
                    f"Δrel={repro.get('relative_difference')}, same_mesh={repro.get('same_mesh_settings')}"
                )
            mc = m.get("mesh_convergence") or {}
            ft = m.get("frequency_trend") or {}
            vals.append(f"mesh_convergence.all_passed={mc.get('all_passed')}; freq_trend={ft.get('direction')} (passed={ft.get('passed')})")
            cr = m.get("cleanup_record") or {}
            clean_disp = f"{cr.get('files')} 文件 / {_fmt_mb(cr.get('bytes'))} (ok={cr.get('ok')})" if cr else "—"
            case_bits: list[str] = []
            for c in m.get("cases") or []:
                if not isinstance(c, dict) or c.get("not_run"):
                    continue
                if c.get("case_status") not in ("SOLVED", "PASSED", "VERIFIED") or c.get("solved") is not True:
                    errs_c = c.get("solver_errors") or []
                    reason = errs_c[0] if errs_c else (c.get("failure_reason") or c.get("case_status") or "")
                    reason = " ".join(str(reason).split())
                    if len(reason) > 28:
                        reason = reason[:27] + "…"
                    case_bits.append(f"{c.get('case_id')}: {reason}")
            if case_bits:
                clean_disp += "; 失败: " + "; ".join(case_bits[:3])
            row = (
                header,
                it["status"],
                str(m.get("record_status") or "—"),
                "100/400 kHz coarse/fine",
                "; ".join(vals),
                clean_disp,
                "; ".join(it["notes"]) or "—",
            )
        else:
            counts = m.get("counts") or {}
            vals = [
                f"VERIFIED={counts.get('verified')} / UNVERIFIED_LIVE={counts.get('unverified_live')} / "
                f"FAILED={counts.get('failed')} / total={counts.get('total')}; problems={m.get('problems_count')}"
            ]
            for frow in (m.get("files") or [])[:2]:
                vals.append(f"{frow.get('file')}: {frow.get('status')} (points={frow.get('points_total')})")
            frs = m.get("failure_reasons") or []
            row = (
                header,
                it["status"],
                str(m.get("overall_status") or "—"),
                "独立校验器",
                "; ".join(vals),
                "; ".join(str(x) for x in frs[:2]) if frs else "—",
                "; ".join(it["notes"]) or "—",
            )
        lines.append("| " + " | ".join(_md_cell(x) for x in row) + " |")

    lines.append("")
    lines.append("## 2. FEMM 耦合全布局 / 网格敏感度")
    lines.append("")
    lines.append("| 类别 | 路径 | 状态 | 数量 | 关键指标 | 备注 |")
    lines.append("|---|---|---|---|---|---|")
    for it in (
        by_kind.get("femm_n20_full_summary", [])
        + by_kind.get("femm_n20_full_layout", [])
        + by_kind.get("femm_n20_mesh_sensitivity", [])
    ):
        m = it["metrics"]
        if it["kind"] == "femm_n20_full_summary":
            cat = "耦合全布局"
            qty = f"layouts={_md_cell(m.get('n_layouts'))}"
            if m.get("rows_verified") is not None:
                qty += f" ({m.get('rows_verified')}/{m.get('rows_total')} verified)"
            bits = []
            for key, label in (
                ("sharing_factor_range", "S"),
                ("geometry_factor_total_range", "K_geom,total"),
                ("r_total_eff_ohm_range", "R_total"),
            ):
                rng = m.get(key)
                if isinstance(rng, list) and len(rng) == 2:
                    if "ohm" in key:
                        bits.append(f"{label} {_fmt_ohm(rng[0])}–{_fmt_ohm(rng[1])}")
                    else:
                        bits.append(f"{label} {_md_cell(rng[0])}–{_md_cell(rng[1])}")
            for key in ("sharing_factor", "geometry_factor_total"):
                if _is_number(m.get(key)):
                    bits.insert(0, f"{key}={_md_cell(m[key])}")
            if _is_number(m.get("r_total_eff_ohm")):
                bits.append(f"r_total_eff_ohm={_md_cell(m['r_total_eff_ohm'])}")
            kpi = "; ".join(bits) if bits else "—"
        elif it["kind"] == "femm_n20_full_layout":
            cat = "单布局结果"
            qty = _md_cell(m.get("coupon_id") or m.get("model"))
            bits = []
            for key, label in (("sharing_factor", "S"), ("geometry_factor_total", "K_geom,total")):
                if _is_number(m.get(key)):
                    bits.append(f"{label}={_md_cell(m[key])}")
            if _is_number(m.get("r_total_eff_ohm")):
                bits.append(f"R_total={_fmt_ohm(m['r_total_eff_ohm'])}")
            kpi = "; ".join(bits) if bits else "—"
        else:
            cat = "网格敏感度"
            qty = f"levels={_md_cell(m.get('n_levels'))}"
            bits = []
            if m.get("mesh_converged") is not None:
                bits.append(f"mesh_converged={_md_cell(m.get('mesh_converged'))}")
            if m.get("mesh_refinement_effective") is not None:
                bits.append(f"refinement_effective={_md_cell(m.get('mesh_refinement_effective'))}")
            if _is_number(m.get("max_relative_change")):
                bits.append(f"max_rel_change={_md_cell(m['max_relative_change'])}")
            if _is_number(m.get("tolerance")):
                bits.append(f"tol={_md_cell(m['tolerance'])}")
            rng = m.get("geometry_factor_total_range")
            if isinstance(rng, list) and len(rng) == 2:
                bits.append(f"K_geom,total {_md_cell(rng[0])}–{_md_cell(rng[1])}")
            kpi = "; ".join(bits) if bits else "—"
        lines.append(
            "| "
            + " | ".join(
                _md_cell(x)
                for x in (cat, f"`{it['path']}`", it["status"], qty, kpi, "; ".join(it["notes"]) or "—")
            )
            + " |"
        )

    lines.append("")
    lines.append("## 3. FEMM AC 探针")
    lines.append("")
    lines.append("| 路径 | 状态 | 频率 | R_ac | R_dc | R_ac/R_dc | 解析对比 | 备注 |")
    lines.append("|---|---|---|---|---|---|---|---|")
    ac_items = by_kind.get("femm_ac_probe", [])
    ac_classic = [it for it in ac_items if it["metrics"].get("subkind") in (None, "ac_magnetics_probe")]
    ac_studies = [it for it in ac_items if it not in ac_classic]
    for it in ac_classic:
        m = it["metrics"]
        by_f = m.get("r_ac_by_frequency")
        if isinstance(by_f, list) and by_f:
            rac_disp = "; ".join(
                f"{_fmt_freq([row['frequency_hz']])}: {_fmt_ohm(row.get('r_ohm'))}"
                for row in by_f[:6]
                if isinstance(row, dict)
            )
        else:
            rac_disp = _fmt_ohm(m.get("r_ac_ohm"))
        freq_list = m.get("ac_frequencies_hz") or m.get("frequencies_hz")
        anal_disp = _fmt_analytical(m)
        if m.get("r_dc_source") == "r_dc_analytic_ohm":
            anal_disp = (anal_disp + "; " if anal_disp != "—" else "") + "R_dc=解析值"
        lines.append(
            "| "
            + " | ".join(
                _md_cell(x)
                for x in (
                    f"`{it['path']}`",
                    it["status"],
                    _fmt_freq(freq_list) if freq_list else "—",
                    rac_disp,
                    _fmt_ohm(m.get("r_dc_ohm")),
                    _md_cell(m.get("r_ac_over_r_dc")),
                    anal_disp,
                    "; ".join(it["notes"]) or "—",
                )
            )
            + " |"
        )

    lines.append("")
    lines.append("### 3b. V0.1.4 / V0.1.5 / V0.1.6 FEMM AC 专项研究（补充）")
    lines.append("")
    lines.append("| 路径 | 状态 | 研究 | 关键结果 | 校验/清理 | 备注 |")
    lines.append("|---|---|---|---|---|---|")
    if not ac_studies:
        lines.append("| — | — | — | — | — | 当前未发现专项研究文件 |")
    for it in ac_studies:
        lines.append("| " + " | ".join(_md_cell(x) for x in _render_ac_study_cells(it)) + " |")

    lines.append("")
    lines.append("## 4. PLECS 实时仿真与模型结构")
    lines.append("")
    lines.append("| 路径 | 状态 | 类型 | 执行/校验 | 模型/版本 | 说明 |")
    lines.append("|---|---|---|---|---|---|")
    for it in (
        by_kind.get("plecs_live", [])
        + by_kind.get("plecs_live_attempt_summary", [])
        + by_kind.get("plecs_structure", [])
    ):
        m = it["metrics"]
        if it["kind"] == "plecs_live_attempt_summary":
            if not it["exists"]:
                row = (f"`{it['path']}`", it["status"], "实时仿真尝试汇总", "—", "—", "; ".join(it["notes"]) or "—")
                lines.append("| " + " | ".join(_md_cell(x) for x in row) + " |")
                continue
            typ = "实时仿真尝试汇总（V0.1.5）"
            exec_disp = "exec={} / 结果={} / {}".format(
                "是" if m.get("live_simulation_executed") is True else "否",
                "是" if m.get("simulation_result_received") is True else "否",
                m.get("simulation_status") or "—",
            )
            model_disp = _md_cell(m.get("model"))
            detail = []
            frs = m.get("failure_reasons") or []
            if frs:
                detail.append("失败原因: " + " | ".join(str(x) for x in frs[:2]))
            if m.get("solver_timeouts_s"):
                detail.append("solver_timeout_s=" + ",".join(f"{x:g}" for x in m["solver_timeouts_s"] if _is_number(x)))
            cr = m.get("cleanup_record") or {}
            if cr:
                detail.append(f"临时副本清理 {cr.get('files')} 文件 / {_fmt_mb(cr.get('bytes'))} (ok={cr.get('ok')})")
            detail.append("放行状态=" + str(m.get("hardware_release") or "—") + "; 物理验证=" + str(m.get("physical_verification") or "—"))
            notes = "; ".join(it["notes"])
            lines.append(
                "| "
                + " | ".join(
                    _md_cell(x)
                    for x in (
                        f"`{it['path']}`",
                        it["status"],
                        typ,
                        exec_disp,
                        model_disp,
                        "; ".join(x for x in (", ".join(detail), notes) if x) or "—",
                    )
                )
                + " |"
            )
            continue
        if it["kind"] == "plecs_live":
            typ = "实时仿真"
            exec_disp = "—" if not it["exists"] else "未记录"
            if it["exists"] and m.get("execution_flags"):
                exec_disp = "exec=" + ("是" if m.get("simulated") is True else ("否" if m.get("simulated") is False else "—"))
                if m.get("verified_flags") is not None:
                    exec_disp += " / verified=" + ("是" if any(m["verified_flags"].values()) and not any(not v for v in m["verified_flags"].values()) else "否/未全通过")
            elif it["exists"]:
                exec_disp = "无执行标志"
            model_disp = _md_cell(m.get("model"))
            if m.get("version"):
                model_disp += f" / v{_md_cell(m.get('version'))}"
        else:
            typ = "模型结构"
            exec_disp = "非仿真结果"
            model_disp = _md_cell(m.get("model") or m.get("title"))
        detail = []
        if it["kind"] == "plecs_live":
            if _is_number(m.get("stop_time_s")):
                detail.append(f"stop={_md_cell(m['stop_time_s'])} s")
            if m.get("metrics"):
                detail.append(_fmt_dict_brief(m.get("metrics"), None, 3))
            if m.get("counts"):
                detail.append(_fmt_counts_brief(m.get("counts")))
        else:
            if m.get("counts"):
                detail.append(_fmt_counts_brief(m.get("counts")))
        notes = "; ".join(it["notes"])
        lines.append(
            "| "
            + " | ".join(
                _md_cell(x)
                for x in (
                    f"`{it['path']}`",
                    it["status"],
                    typ,
                    exec_disp,
                    model_disp,
                    "; ".join(x for x in (", ".join(detail), notes) if x) or "—",
                )
            )
            + " |"
        )

    lines.append("")
    lines.append("## 5. 数据集 / 文献 / 其它文档")
    lines.append("")
    lines.append("| 类别 | 路径 | 状态 | 记录数/标题 | 溯源/摘要 | 备注 |")
    lines.append("|---|---|---|---|---|---|")
    for it in (
        by_kind.get("dataset_jsonl", [])
        + by_kind.get("dataset_json", [])
        + by_kind.get("dataset_readme", [])
        + by_kind.get("dataset_manifest", [])
        + by_kind.get("research_doc", [])
        + by_kind.get("misc_presence", [])
    ):
        m = it["metrics"]
        kind = it["kind"]
        cat = {
            "dataset_jsonl": "数据集 JSONL",
            "dataset_json": "数据集 JSON",
            "dataset_readme": "数据集 README",
            "dataset_manifest": "数据集 manifest",
            "research_doc": "研究文档 v013",
            "misc_presence": "其它产物",
        }.get(kind, kind)
        if kind in ("dataset_jsonl", "dataset_json"):
            qty = f"records={_md_cell(m.get('record_count'))}, nonempty={_md_cell(m.get('nonempty_records'))}"
            prov = "—"
            if it["exists"]:
                ratio = m.get("provenance_ratio")
                prov = f"provenance {_md_cell(m.get('provenance_records'))}/{_md_cell(m.get('record_count'))}"
                if _is_number(ratio):
                    prov += f" ({ratio * 100:.1f}%)"
                if m.get("provenance_fields_found"):
                    prov += "; fields=" + ",".join(list(m["provenance_fields_found"])[:5])
        elif kind == "dataset_manifest":
            qty = _md_cell(m.get("title") or m.get("name") or (f"lines={m.get('lines_total')}" if m.get("lines_total") is not None else None))
            prov = _fmt_counts_brief(m.get("list_counts")) if m.get("list_counts") else _md_cell(m.get("generated_at") or m.get("status"))
            if m.get("top_level_keys"):
                prov = "keys=" + ",".join(list(m["top_level_keys"])[:6])
        else:
            qty = _md_cell(m.get("title") or m.get("name") or (m.get("counts") and _fmt_counts_brief(m.get("counts"))))
            prov = _md_cell(m.get("summary_preview"))
        lines.append(
            "| "
            + " | ".join(
                _md_cell(x)
                for x in (
                    cat,
                    f"`{it['path']}`",
                    it["status"],
                    qty,
                    prov,
                    "; ".join(it["notes"]) or "—",
                )
            )
            + " |"
        )

    lines.append("")
    lines.append("## 5b. V0.1.4 / V0.1.5 跨模型对比 / 模型域门禁 / 核心损耗示例")
    lines.append("")
    lines.append("| 类别 | 路径 | 状态 | 数量/标识 | 关键结果 | 清理/运行性质 | 备注 |")
    lines.append("|---|---|---|---|---|---|---|")
    analysis_items = (
        by_kind.get("ac_model_comparison", [])
        + by_kind.get("dowell_femm_comparison", [])
        + by_kind.get("ood_family_check", [])
        + by_kind.get("core_loss_examples", [])
        + by_kind.get("v017_domain_gate", [])
        + by_kind.get("v017_additional_heldout", [])
        + by_kind.get("v017_maxwell_v016_audit", [])
        + by_kind.get("v017_curated_reproduction", [])
        + by_kind.get("v017_fbw_external_trends", [])
        + by_kind.get("v017_n20_temperature", [])
        + by_kind.get("v017_llc_fha_budget", [])
        + by_kind.get("v017_thermal_dynamic", [])
        + by_kind.get("v018_domain_gate", [])
        + by_kind.get("v018_v004_candidate", [])
        + by_kind.get("v018_multifamily", [])
        + by_kind.get("v018_maxwell_dc", [])
        + by_kind.get("v018_maxwell_terminal", [])
        + by_kind.get("v018_maxwell_plan", [])
        + by_kind.get("v018_plecs_signal_map", [])
        + by_kind.get("v018_plecs_strategy", [])
        + by_kind.get("v018_insulation_emc", [])
        + by_kind.get("v018_ac_coupled_data", [])
        + by_kind.get("v018_coupled_candidate", [])
        + by_kind.get("v018_l4_package", [])
        + by_kind.get("v018_l4_hardening", [])
        + by_kind.get("v018_thermal_hardening", [])
        + by_kind.get("v018_loss_llc_hardening", [])
        + by_kind.get("v018_waveform_hardening", [])
        + by_kind.get("v018_test_isolation_audit", [])
    )
    if not analysis_items:
        lines.append("| — | — | — | — | — | — | 当前未发现 V0.1.5 对比/模型/分析文件 |")
    for it in analysis_items:
        lines.append("| " + " | ".join(_md_cell(x) for x in _render_analysis_cells(it)) + " |")

    lines.append("")
    lines.append("## 6. 未验证 / 缺失清单")
    lines.append("")
    unv = summary["unverified"]
    miss = summary["missing"]
    lines.append(f"### UNVERIFIED ({len(unv)})")
    lines.append("")
    if unv:
        for x in unv:
            lines.append(f"- `{x['path']}` — {x['reason']}")
    else:
        lines.append("- 无")
    lines.append("")
    lines.append(f"### NOT_FOUND ({len(miss)})")
    lines.append("")
    if miss:
        for x in miss:
            lines.append(f"- `{x['path']}` — {x['reason']}")
    else:
        lines.append("- 无")
    lines.append("")
    lines.append("## 7. 已验证指标列表")
    lines.append("")
    vm = summary["verified_metric_list"]
    if vm:
        lines.append("| 路径 | 指标 | 值 | 证据 |")
        lines.append("|---|---|---|---|")
        for e in vm:
            lines.append(
                "| "
                + " | ".join(
                    _md_cell(x)
                    for x in (f"`{e['path']}`", e["metric"], _fmt_metric_value(e["metric"], e["value"]), e["evidence"])
                )
                + " |"
            )
    else:
        lines.append("- 无（当前没有满足验证规则的新产出）")
    lines.append("")
    lines.append("## 8. 清理汇总（artifact 自报）与限制")
    lines.append("")
    if cs:
        lines.append(
            "- 清理清单记录: {n} 项；合计 {files} 文件 / {bytes} B（{mb:.3f} MB）；"
            "先前失败尝试单列 {pf} 文件 / {pb} B（含先前尝试合计 {tmb:.3f} MB）；all_records_ok={ok}".format(
                n=cs.get("items_with_cleanup_record"),
                files=cs.get("total_files"),
                bytes=cs.get("total_bytes"),
                mb=float(cs.get("total_mb_decimal") or 0.0),
                pf=cs.get("prior_attempts_files"),
                pb=cs.get("prior_attempts_bytes"),
                tmb=float(cs.get("total_mb_including_prior_attempts") or 0.0),
                ok=cs.get("all_records_ok"),
            )
        )
        lines.append("")
        lines.append("| 路径 | 类别 | 状态 | 文件数 | 字节数 | 清理状态 | 备注 |")
        lines.append("|---|---|---|---:|---:|---|---|")
        for row in cs.get("items", []):
            note_bits = []
            if row.get("prior_attempts_bytes"):
                note_bits.append(
                    f"另含先前失败尝试 {row.get('prior_attempts_files')} 文件 / {row.get('prior_attempts_bytes')} B"
                )
            if row.get("prior_attempts"):
                for pa in row["prior_attempts"][:1]:
                    if isinstance(pa, dict) and pa.get("attempt"):
                        note_bits.append(str(pa["attempt"])[:120])
            lines.append(
                "| "
                + " | ".join(
                    _md_cell(x)
                    for x in (
                        f"`{row.get('path')}`",
                        row.get("kind"),
                        row.get("status"),
                        row.get("files"),
                        row.get("bytes"),
                        f"ok={row.get('ok')}" + (f"; {row.get('cleanup_status')}" if row.get("cleanup_status") else ""),
                        "; ".join(note_bits) or "—",
                    )
                )
                + " |"
            )
        lines.append("")
        for n in cs.get("notes", []):
            lines.append(f"- {n}")
    else:
        lines.append("- 无清理记录")
    lines.append("")
    lines.append("### 口径与限制")
    lines.append("")
    lines.append("- 本汇总只读解析紧凑 JSON/JSONL/Markdown 摘要，不重跑任何 FEMM/Maxwell/PLECS 求解器，不修改任何源文件，也不覆盖除 `new_data_summary.json/.md` 之外的产物。")
    lines.append("- `VERIFIED_LIVE`/`VERIFIED_LIVE_AC` 等源声明只按其自身证据与状态映射；`FAILED`/`UNVERIFIED_LIVE`/`UNVERIFIED`/仅离线对照不会被升级为 `VERIFIED`（例如 via3d 验证 campaign 为 `FAILED`，独立校验器总体 `FAILED`，PLECS 仿真 `FAILED`；V0.1.6 可选产物状态以各自 item 为准）。")
    lines.append("- 所有 FEMM AC 探针/扫描均为 2-D 有限宽研究 coupon（无 3-D 端接/过孔/磁芯/热/实验校准），Maxwell 3D 为 coupon 级；任何结果均不代表硬件放行，硬件保持 `NOT_RELEASED`。")
    lines.append("- 清理字节/文件数来自各 artifact 自报清单，原始文件已删除，无法在本汇总中重新哈希核实；`prior_failed_attempts` 与聚合来源按注释去重。")
    lines.append("- 缺失的可选 V0.1.5/V0.1.6 产物记录为 `NOT_FOUND` 且 `availability=NOT_AVAILABLE`（如 `artifacts/maxwell_via3d_validation_v016/*.json`、`artifacts/data_factory/femm_ac_probe/*_v016.json` 等），不导致脚本失败。")
    lines.append("")
    return "\n".join(lines)


def _fmt_metric_value(metric: str, value: Any) -> str:
    if metric.endswith("_ohm") or metric.endswith("_range") and "ohm" in metric:
        if isinstance(value, list):
            return "–".join(_fmt_ohm(v) for v in value)
        return _fmt_ohm(value)
    if metric == "frequencies_hz":
        return _fmt_freq(value)
    if isinstance(value, list):
        return "[" + ", ".join(_md_cell(v) for v in value) + "]"
    if isinstance(value, bool):
        return "true" if value else "false"
    return _md_cell(value)


# ---------------------------------------------------------------------------
# I/O
# ---------------------------------------------------------------------------


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else "")
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parents[1],
        help="Project root directory (default: repository root)",
    )
    parser.add_argument("--json-out", type=Path, default=None, help="Override JSON output path")
    parser.add_argument("--md-out", type=Path, default=None, help="Override Markdown output path")
    args = parser.parse_args(argv)
    root = args.root.resolve()
    if not root.is_dir():
        print(f"root directory not found: {root}", file=sys.stderr)
        return 2
    json_out = (args.json_out if args.json_out is not None else root / "artifacts" / "validation" / "new_data_summary.json")
    md_out = (args.md_out if args.md_out is not None else root / "artifacts" / "validation" / "new_data_summary.md")
    if not json_out.is_absolute():
        json_out = root / json_out
    if not md_out.is_absolute():
        md_out = root / md_out
    try:
        summary = build_summary(root)
        payload = json.dumps(summary, ensure_ascii=False, indent=2) + "\n"
        _atomic_write_text(json_out, payload)
        _atomic_write_text(md_out, render_markdown(summary))
    except Exception as exc:  # pragma: no cover - unexpected write failure
        print(f"failed to write summary: {exc.__class__.__name__}: {exc}", file=sys.stderr)
        if os.environ.get("PMDOS_SUMMARY_DEBUG"):
            import traceback

            traceback.print_exc()
        return 1
    c = summary["counts"]
    print(
        "new_data_summary written: "
        f"items={c['total_items']} VERIFIED={c['verified']} UNVERIFIED={c['unverified']} NOT_FOUND={c['not_found']}"
    )
    print(f"  {json_out}")
    print(f"  {md_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
