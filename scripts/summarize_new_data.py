#!/usr/bin/env python
"""Read-only summariser for optional V0.1.3 new-data artifacts.

Scans only small JSON/JSONL/Markdown files at the documented optional paths,
never FEMM raw ``.anc``/``.fec`` files.  Missing or partially written outputs
are recorded as ``NOT_FOUND`` / ``UNVERIFIED``; the script never fails a run
because an optional artifact is absent or malformed.

Outputs (and nothing else):
    artifacts/validation/new_data_summary.json
    artifacts/validation/new_data_summary.md

Status semantics:
    VERIFIED    file exists, parses, and its own recorded solver/post-check
                evidence satisfies the per-kind rule below (software-level
                check only; physical designs remain NOT_RELEASED).
    UNVERIFIED  file exists but is unsolved, metadata-only, malformed, empty,
                failed, or lacks explicit verification/execution evidence.
    NOT_FOUND   path/glob matched no file.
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
    return {"verified": verified, "reasons": reasons, "metrics": metrics, "notes": notes}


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
    notes = list(reasons)
    if check_failed_nongating:
        notes.append("非门控校验未通过(仅记录): " + ", ".join(check_failed_nongating[:3]))
    if cleanup_ok is False:
        notes.append("清理信息异常")
    for n in _context_notes(data, max_items=2):
        if n not in notes:
            notes.append(n)
    return (STATUS_VERIFIED if verified else STATUS_UNVERIFIED), metrics, notes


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
    }
    extra_context = [n for n in _context_notes(data, max_items=3)]
    notes = list(reasons)
    for n in extra_context:
        if n not in notes:
            notes.append(n)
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
    except FileNotFoundError:
        return make_item(rel, False, kind, STATUS_NOT_FOUND, {}, ["文件缺失"])
    except OSError as exc:
        return make_item(rel, True, kind, STATUS_UNVERIFIED, {}, [f"无法访问: {exc.__class__.__name__}"])
    metrics: dict[str, Any] = {
        "bytes": st.st_size,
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
    if st.st_size > 0:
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
    if st.st_size == 0:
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


def _safe_size(path: Path) -> int | None:
    try:
        return path.stat().st_size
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
    items.extend(_scan_femm_coupled_new(root))
    items.extend(
        _scan_json_dir(
            root,
            "artifacts/data_factory/femm_ac_probe",
            "*.json",
            "femm_ac_probe",
            _assess_femm_ac,
            "artifacts/data_factory/femm_ac_probe 目录缺失",
        )
    )
    items.extend(
        _scan_json_dir(
            root,
            "artifacts/plecs_live",
            "*.json",
            "plecs_live",
            _assess_plecs_live,
            "artifacts/plecs_live 目录缺失",
        )
    )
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
        add("frequencies_hz", m.get("frequencies_hz"), ev)
        add("r_ac_ohm", m.get("r_ac_ohm"), ev)
        add("r_dc_ohm", m.get("r_dc_ohm"), ev)
        add("r_ac_over_r_dc", m.get("r_ac_over_r_dc"), ev)
        for row in (m.get("r_ac_by_frequency") or [])[:4]:
            add(f"r_ac_ohm@{_fmt_freq([row['frequency_hz']])}", row.get("r_ohm"), ev)
        for k, v in list((m.get("metrics") or {}).items())[:3]:
            add(k, v, ev)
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


def build_summary(root: Path) -> dict[str, Any]:
    items = scan_all(root)
    counts = build_counts(items)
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
    return s if len(s) <= 110 else s[:109] + "…"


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
        "`UNVERIFIED` 表示存在但未求解/未通过校验/仅元数据/仅存在性；`NOT_FOUND` 表示缺失。"
        "任何阶段均为 `NOT_RELEASED`，不构成物理放行。"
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
    for it in by_kind.get("femm_ac_probe", []):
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
    lines.append("## 4. PLECS 实时仿真与模型结构")
    lines.append("")
    lines.append("| 路径 | 状态 | 类型 | 执行/校验 | 模型/版本 | 说明 |")
    lines.append("|---|---|---|---|---|---|")
    for it in by_kind.get("plecs_live", []) + by_kind.get("plecs_structure", []):
        m = it["metrics"]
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
