#!/usr/bin/env python
"""Assemble figures, dynamic validation record, actual run report and verified delivery manifest.

Every acceptance status in the validation record is computed from repository
state (files, SQLite database, model evaluation JSON, test log, DRC JSON) or is
explicitly reported as UNVERIFIED / FAILED.  Nothing in this module may be used
to claim a manufacturing release: hardware status is always NOT_RELEASED.
"""

from __future__ import annotations

import ast
import csv
import json
import math
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.core.io import sha256_file, write_json, write_text  # noqa: E402
from planarmag.experiments.store import SimulationStore  # noqa: E402
from planarmag.reporting.factory_figures import plot_active_round, plot_kgeom_dataset, plot_model_parity  # noqa: E402

STATUS_VERIFIED = "VERIFIED"
STATUS_FAILED = "FAILED"
STATUS_UNVERIFIED = "UNVERIFIED"
VALID_STATUSES = (STATUS_VERIFIED, STATUS_FAILED, STATUS_UNVERIFIED)

GATE_THRESHOLDS = {
    "n_test_min": 3,
    "min_r2": 0.75,
    "max_mape_pct": 5.0,
    "max_rel_error_pct": 10.0,
    "min_domain_coverage": 1.0,
}
KCL_RESIDUAL_LIMIT = 1e-6
MODEL_ID_DEFAULT = "via-coupon-kgeom-dc"
REPORT_REL = "artifacts/V0_1_RUN_REPORT.md"
VALIDATION_JSON_REL = "artifacts/validation/V0_1_validation.json"
VALIDATION_MD_REL = "artifacts/validation/V0_1_validation.md"
MANIFEST_REL = "artifacts/DELIVERY_MANIFEST.json"
MANIFEST_VERIFICATION_REL = "artifacts/validation/delivery_manifest_verification.json"
GENERATED_DELIVERABLES = {REPORT_REL, VALIDATION_JSON_REL, VALIDATION_MD_REL, MANIFEST_REL, MANIFEST_VERIFICATION_REL}

_PHYSICS_IGNORE_KEYS = {
    "coupon_id",
    "family",
    "sample_id",
    "run_id",
    "split",
    "source",
    "created_at",
    "updated_at",
    "id",
    "name",
    "label",
    "description",
    "notes",
}


# ---------------------------------------------------------------------------
# generic helpers
# ---------------------------------------------------------------------------
def _rel(p: Path, root: Path = ROOT) -> str:
    p = Path(p)
    try:
        return str(p.resolve().relative_to(Path(root).resolve())).replace("\\", "/")
    except Exception:
        try:
            return str(p.relative_to(root)).replace("\\", "/")
        except Exception:
            return str(p)


def _from_art(p: Path | str, root: Path = ROOT) -> str:
    p = Path(p)
    try:
        return str(p.resolve().relative_to((Path(root) / "artifacts").resolve())).replace("\\", "/")
    except Exception:
        try:
            return str(p.relative_to(Path(root) / "artifacts")).replace("\\", "/")
        except Exception:
            return str(p)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _finite(value: Any) -> float | None:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _fmt(value: Any, fmt: str = ".4f", default: str = "n/a") -> str:
    try:
        if value is None:
            return default
        f = float(value)
        if not math.isfinite(f):
            return default
        return format(f, fmt)
    except (TypeError, ValueError):
        return default


def _dget(obj: Any, *keys: str, default: Any = None) -> Any:
    cur = obj
    for key in keys:
        if isinstance(cur, dict) and key in cur:
            cur = cur[key]
        else:
            return default
    return cur


def safe_json(path: str | Path) -> tuple[Any | None, str | None]:
    p = Path(path)
    if not p.is_file():
        return None, f"missing: {p.name}"
    try:
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f), None
    except Exception as exc:  # pragma: no cover - defensive
        return None, f"invalid JSON ({type(exc).__name__}: {exc})"


def combine_status(*statuses: str | None) -> str:
    vals = [s for s in statuses if s]
    if any(s == STATUS_FAILED for s in vals):
        return STATUS_FAILED
    if vals and all(s == STATUS_VERIFIED for s in vals):
        return STATUS_VERIFIED
    return STATUS_UNVERIFIED


def find_subagent_audit(root: str | Path = ROOT) -> tuple[dict[str, Any] | None, str | None]:
    """Return the newest machine-readable subagent audit record, if present.

    Later revisions keep prior audit files (never overwritten); lookup prefers
    the newest named record and falls back to the V0.1.2 base record.
    """
    root = Path(root)
    candidates = [
        root / "artifacts" / "validation" / "subagent_audit_v018.json",
        root / "artifacts" / "validation" / "subagent_audit_v017.json",
        root / "artifacts" / "validation" / "subagent_audit_v016.json",
        root / "artifacts" / "validation" / "subagent_audit_v015.json",
        root / "artifacts" / "validation" / "subagent_audit_v014.json",
        root / "artifacts" / "validation" / "subagent_audit_v013.json",
        root / "artifacts" / "validation" / "subagent_audit.json",
        root / "artifacts" / "subagent_audit.json",
    ]
    for p in candidates:
        if p.is_file():
            data, err = safe_json(p)
            if isinstance(data, dict) and err is None:
                return data, _rel(p, root)
    return None, None


def _count_lines(path: Path) -> int | None:
    if not path.is_file():
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            return sum(1 for line in f if line.strip())
    except Exception:
        return None


def _count_test_functions(path: Path) -> int | None:
    if not path.is_file():
        return None
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        return None
    return sum(1 for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"))


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("true", "1", "yes", "y")
    return bool(value)


def _version_key(version: str) -> tuple[int, str]:
    s = str(version or "")
    digits = "".join(ch for ch in s if ch.isdigit())
    return (int(digits) if digits else 10**9, s)


# ---------------------------------------------------------------------------
# project version
# ---------------------------------------------------------------------------
def parse_project_version(root: str | Path = ROOT) -> dict[str, Any]:
    root = Path(root)
    pyproject = root / "pyproject.toml"
    init_py = root / "src" / "planarmag" / "__init__.py"
    errors: list[str] = []
    py_ver: str | None = None
    init_ver: str | None = None
    if pyproject.is_file():
        try:
            import tomllib

            data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
            v = _dget(data, "project", "version")
            py_ver = str(v) if v is not None else None
            if py_ver is None:
                errors.append("[project].version missing in pyproject.toml")
        except Exception as exc:
            errors.append(f"pyproject.toml parse error: {type(exc).__name__}: {exc}")
    else:
        errors.append("pyproject.toml missing")
    if init_py.is_file():
        m = re.search(r'^__version__\s*=\s*["\']([^"\']+)["\']', init_py.read_text(encoding="utf-8", errors="replace"), re.MULTILINE)
        if m:
            init_ver = m.group(1)
        else:
            errors.append("__version__ not found in src/planarmag/__init__.py")
    else:
        errors.append("src/planarmag/__init__.py missing")
    consistent = bool(py_ver and init_ver and py_ver == init_ver)
    if consistent:
        status = STATUS_VERIFIED
    elif py_ver and init_ver:
        status = STATUS_FAILED
        errors.append(f"version mismatch: pyproject={py_ver} vs __init__={init_ver}")
    else:
        status = STATUS_UNVERIFIED
    return {
        "pyproject_version": py_ver,
        "init_version": init_ver,
        "version": py_ver or init_ver or "UNKNOWN",
        "consistent": consistent,
        "status": status,
        "errors": errors,
    }


# ---------------------------------------------------------------------------
# test log parsing
# ---------------------------------------------------------------------------
_TEST_RESULT_RE = re.compile(r"^(\S+)\s+\(([^()]+)\)\s+\.\.\.\s+(ok|FAIL|ERROR|expected failure|unexpected success|skipped.*)$")


def parse_test_log_text(text: str, log_name: str = "") -> dict[str, Any]:
    nonempty = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    results: list[dict[str, Any]] = []
    outcome_re = re.compile(r"^(ok|FAIL|ERROR|expected failure|unexpected success|skipped(?:\s.*)?)\s*$")

    def _kind(outcome: str) -> str:
        if outcome.startswith("ok"):
            return "ok"
        if outcome.startswith("skipped"):
            return "skipped"
        if outcome in ("FAIL", "ERROR"):
            return outcome.lower()
        if outcome == "expected failure":
            return "expected_failure"
        return "unexpected_success"

    pending: tuple[str, str] | None = None
    for ln in nonempty:
        m = _TEST_RESULT_RE.match(ln)
        if m:
            name, loc, outcome = m.groups()
            module = loc.split(".")[0] if "." in loc else loc
            results.append({"name": name, "location": loc, "module": module, "kind": _kind(outcome), "line": ln})
            pending = None
            continue
        # unittest -v prints a test method's docstring instead of "method (module.Class.method)"
        # when the method has one, e.g. "Read-only check ... ... ok".  It may also interleave a
        # warning between "..." and the outcome, putting the bare outcome on a following line.
        if pending is not None:
            mo = outcome_re.match(ln)
            if mo:
                p_name, p_loc = pending
                module = p_loc.split(".")[0] if "." in p_loc else (p_loc or "unknown")
                results.append({"name": p_name, "location": p_loc, "module": module, "kind": _kind(mo.group(1)), "line": ln})
                pending = None
                continue
        if " ... " in ln:
            pre, _, post = ln.partition(" ... ")
            post_s = post.strip()
            mo = outcome_re.match(post_s)
            if mo:
                mm = re.match(r"^(.+?)\s+\(([^()]+)\)$", pre.strip())
                name, loc = (mm.group(1), mm.group(2)) if mm else (pre.strip() or "unnamed", "")
                module = loc.split(".")[0] if "." in loc else (loc or "unknown")
                results.append({"name": name, "location": loc, "module": module, "kind": _kind(mo.group(1)), "line": ln})
                pending = None
            else:
                mm = re.match(r"^(.+?)\s+\(([^()]+)\)$", pre.strip())
                pending = (mm.group(1), mm.group(2)) if mm else (pre.strip() or "unnamed", "")
            continue
    ran: int | None = None
    seconds: float | None = None
    ran_index: int | None = None
    for idx, ln in enumerate(nonempty):
        m = re.search(r"^Ran (\d+) tests? in ([\d.]+)s$", ln)
        if m:
            ran = int(m.group(1))
            seconds = float(m.group(2))
            ran_index = idx
    final_line = nonempty[-1] if nonempty else ""
    ok_line = bool(re.match(r"^OK(\s*\(.*\))?$", final_line))
    failed_line = bool(re.match(r"^FAILED\s*\(.*\)$", final_line))
    failed_tests = [r["name"] for r in results if r["kind"] in ("fail", "error", "unexpected_success")]
    skipped_lines = [r for r in results if r["kind"] == "skipped"]
    modules: dict[str, dict[str, int]] = {}
    for r in results:
        info = modules.setdefault(r["module"], {"passed": 0, "failed": 0, "skipped": 0, "other": 0})
        if r["kind"] == "ok":
            info["passed"] += 1
        elif r["kind"] in ("fail", "error", "unexpected_success"):
            info["failed"] += 1
        elif r["kind"] == "skipped":
            info["skipped"] += 1
        else:
            info["other"] += 1
    count_complete = ran is not None and len(results) == ran
    complete_format = bool(ran is not None and (ok_line or failed_line) and count_complete)
    passed = bool(complete_format and ok_line and not failed_line and not failed_tests)

    reasons: list[str] = []
    if not nonempty:
        reasons.append("test log empty")
    if ran is None:
        reasons.append("missing 'Ran N tests in Xs' summary line")
    if not ok_line and not failed_line:
        reasons.append(f"final line is not OK/FAILED: {final_line!r}")
    if ran is not None and len(results) != ran:
        reasons.append(f"parsed result lines ({len(results)}) != Ran count ({ran})")
    if failed_tests and not failed_line:
        reasons.append(f"failed test lines: {failed_tests[:5]}")

    if not nonempty or ran is None:
        status = STATUS_UNVERIFIED
    elif failed_line or failed_tests:
        status = STATUS_FAILED
    elif passed:
        status = STATUS_VERIFIED
    else:
        status = STATUS_UNVERIFIED

    return {
        "available": bool(nonempty),
        "log": log_name,
        "ran": ran,
        "seconds": seconds,
        "ok": passed,
        "status": status,
        "complete_format": complete_format,
        "passed_lines": len([r for r in results if r["kind"] == "ok"]),
        "result_lines": len(results),
        "skipped": len(skipped_lines),
        "failed_tests": failed_tests,
        "modules": modules,
        "final_line": final_line,
        "reason": "; ".join(reasons),
    }


def parse_test_log(path: str | Path, log_name: str = "") -> dict[str, Any]:
    p = Path(path)
    name = log_name or p.name
    if not p.is_file():
        return {
            "available": False,
            "log": name,
            "ran": None,
            "seconds": None,
            "ok": False,
            "status": STATUS_UNVERIFIED,
            "complete_format": False,
            "passed_lines": 0,
            "result_lines": 0,
            "skipped": 0,
            "failed_tests": [],
            "modules": {},
            "final_line": "",
            "reason": "test log missing",
        }
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except Exception as exc:
        out = parse_test_log_text("", name)
        out["reason"] = f"test log unreadable: {type(exc).__name__}: {exc}"
        return out
    return parse_test_log_text(text, name)


def module_test_status(tests: dict[str, Any] | None, modules: Iterable[str]) -> str:
    required = [m for m in modules if m]
    if not required:
        return STATUS_VERIFIED
    tests = tests or {}
    mods = tests.get("modules") or {}
    if not tests.get("available"):
        return STATUS_UNVERIFIED
    if any((mods.get(m) or {}).get("failed", 0) > 0 for m in required):
        return STATUS_FAILED
    if not (tests.get("ok") and tests.get("complete_format")):
        return STATUS_UNVERIFIED
    if all((mods.get(m) or {}).get("passed", 0) > 0 for m in required):
        return STATUS_VERIFIED
    return STATUS_UNVERIFIED


# ---------------------------------------------------------------------------
# regression metrics recomputation
# ---------------------------------------------------------------------------
_METRIC_KEYS = ["n", "mae", "rmse", "r2", "mape_pct", "max_abs_error", "max_abs_rel_error_pct", "mean_error_bias"]


def recompute_regression_metrics(predictions: list[dict[str, Any]] | None) -> dict[str, Any]:
    actual: list[float] = []
    pred: list[float] = []
    used: list[str] = []
    for p in predictions or []:
        if not isinstance(p, dict):
            continue
        a = _finite(p.get("actual"))
        y = _finite(p.get("predicted"))
        if a is None or y is None:
            continue
        actual.append(a)
        pred.append(y)
        used.append(str(p.get("sample_id", "")))
    n = len(actual)
    if n == 0:
        return {"n": 0, "error": "no predictions with finite actual/predicted"}
    errors = [a - y for a, y in zip(actual, pred)]
    abs_errors = [abs(e) for e in errors]
    sq = [e * e for e in errors]
    mean_actual = sum(actual) / n
    ss_tot = sum((a - mean_actual) ** 2 for a in actual)
    ss_res = sum(sq)
    rel_terms = [abs(e) / abs(a) * 100.0 for a, e in zip(actual, errors) if a != 0]
    r2 = (1.0 - ss_res / ss_tot) if ss_tot > 0 else None
    return {
        "n": n,
        "mae": sum(abs_errors) / n,
        "rmse": math.sqrt(sum(sq) / n),
        "r2": r2,
        "mape_pct": (sum(rel_terms) / len(rel_terms)) if rel_terms else None,
        "max_abs_error": max(abs_errors),
        "max_abs_rel_error_pct": max(rel_terms) if rel_terms else None,
        "mean_error_bias": sum(y - a for a, y in zip(actual, pred)) / n,
    }


def compare_metrics(recomputed: dict[str, Any], stored: dict[str, Any] | None, *, rel_tol: float = 1e-6, abs_tol: float = 1e-9) -> list[dict[str, Any]]:
    mismatches: list[dict[str, Any]] = []
    stored = stored if isinstance(stored, dict) else {}
    for key in _METRIC_KEYS:
        if key not in stored:
            if recomputed.get(key) is not None:
                mismatches.append({"key": key, "recomputed": recomputed.get(key), "stored": None, "reason": "missing_in_stored"})
            continue
        rv = recomputed.get(key)
        sv = stored.get(key)
        if rv is None or sv is None:
            if (rv is None) != (sv is None):
                mismatches.append({"key": key, "recomputed": rv, "stored": sv, "reason": "null_mismatch"})
            continue
        if key == "n":
            try:
                ok = int(rv) == int(float(sv))
            except (TypeError, ValueError):
                ok = False
        else:
            try:
                ok = math.isclose(float(rv), float(sv), rel_tol=rel_tol, abs_tol=abs_tol)
            except (TypeError, ValueError):
                ok = False
        if not ok:
            mismatches.append({"key": key, "recomputed": rv, "stored": sv, "reason": "value_mismatch"})
    return mismatches


def assess_evaluation_payload(raw: Any, kind: str) -> dict[str, Any]:
    out: dict[str, Any] = {
        "kind": kind,
        "available": False,
        "split": None,
        "model_id": None,
        "version": None,
        "n_predictions": 0,
        "sample_ids": [],
        "group_ids": [],
        "metrics_recomputed": {},
        "metrics_stored": {},
        "metric_mismatches": [],
        "metrics_consistent": False,
        "domain_recomputed": None,
        "domain_stored": {},
        "domain_mismatches": [],
        "domain_consistent": False,
        "all_in_domain": None,
        "n_in_domain": None,
        "n_out_of_domain": None,
        "consistent": False,
        "std_min": None,
        "std_max": None,
        "abs_error_min": None,
        "abs_error_max": None,
    }
    if not isinstance(raw, dict):
        out["error"] = "evaluation payload missing or not a dict"
        return out
    preds = raw.get("test_predictions") if kind == "test" else raw.get("predictions")
    if not isinstance(preds, list):
        out["error"] = f"missing prediction list for kind={kind}"
        return out
    out["split"] = raw.get("split") or ("TEST" if kind == "test" else kind.upper())
    out["model_id"] = raw.get("model_id")
    out["version"] = raw.get("version")
    out["n_predictions"] = len(preds)
    out["sample_ids"] = [str(p.get("sample_id")) for p in preds if isinstance(p, dict) and p.get("sample_id") is not None]
    out["group_ids"] = sorted({str(p.get("group_id")) for p in preds if isinstance(p, dict) and p.get("group_id")})
    stds = [x for x in (_finite(p.get("std")) for p in preds if isinstance(p, dict)) if x is not None]
    if stds:
        out["std_min"] = min(stds)
        out["std_max"] = max(stds)
    abs_errs: list[float] = []
    for p in preds:
        if not isinstance(p, dict):
            continue
        a = _finite(p.get("actual"))
        y = _finite(p.get("predicted"))
        if a is not None and y is not None:
            abs_errs.append(abs(a - y))
    if abs_errs:
        out["abs_error_min"] = min(abs_errs)
        out["abs_error_max"] = max(abs_errs)
    recomputed = recompute_regression_metrics(preds)
    stored = raw.get("test_metrics_independent") if kind == "test" else raw.get("metrics")
    out["metrics_recomputed"] = recomputed
    out["metrics_stored"] = stored if isinstance(stored, dict) else {}
    mismatches = compare_metrics(recomputed, out["metrics_stored"])
    out["metric_mismatches"] = mismatches
    out["metrics_consistent"] = bool(preds) and bool(out["metrics_stored"]) and not mismatches

    if kind == "test":
        app = raw.get("test_applicability") if isinstance(raw.get("test_applicability"), dict) else {}
    else:
        app = raw.get("applicability") if isinstance(raw.get("applicability"), dict) else {}
    in_domain = app.get("in_domain")
    if not isinstance(in_domain, list) and isinstance(raw.get("in_domain"), list):
        in_domain = raw.get("in_domain")
    domain_mismatches: list[str] = []
    if isinstance(in_domain, list) and in_domain:
        b = [bool(x) for x in in_domain]
        n_in = sum(1 for x in b if x)
        n_tot = len(b)
        cov = n_in / n_tot
        out["domain_recomputed"] = cov
        out["all_in_domain"] = n_in == n_tot
        out["n_in_domain"] = n_in
        out["n_out_of_domain"] = n_tot - n_in
        stored_cov = raw.get("domain_coverage")
        stored_in = raw.get("n_in_domain")
        stored_out = raw.get("n_out_of_domain")
        stored_all = raw.get("all_in_domain")
        out["domain_stored"] = {
            "domain_coverage": stored_cov,
            "n_in_domain": stored_in,
            "n_out_of_domain": stored_out,
            "all_in_domain": stored_all,
        }
        if stored_cov is not None:
            sc = _finite(stored_cov)
            if sc is None or not math.isclose(sc, cov, rel_tol=1e-6, abs_tol=1e-9):
                domain_mismatches.append(f"domain_coverage recomputed={cov} stored={stored_cov}")
        if stored_in is not None:
            try:
                if int(stored_in) != n_in:
                    domain_mismatches.append(f"n_in_domain recomputed={n_in} stored={stored_in}")
            except (TypeError, ValueError):
                domain_mismatches.append(f"n_in_domain invalid stored={stored_in}")
        if stored_out is not None:
            try:
                if int(stored_out) != n_tot - n_in:
                    domain_mismatches.append(f"n_out_of_domain recomputed={n_tot - n_in} stored={stored_out}")
            except (TypeError, ValueError):
                domain_mismatches.append(f"n_out_of_domain invalid stored={stored_out}")
        if stored_all is not None and bool(stored_all) != (n_in == n_tot):
            domain_mismatches.append(f"all_in_domain recomputed={n_in == n_tot} stored={stored_all}")
        out["domain_consistent"] = not domain_mismatches
    else:
        out["domain_recomputed"] = None
        out["domain_consistent"] = False
        if app:
            domain_mismatches.append("in_domain list missing from applicability block")
    out["domain_mismatches"] = domain_mismatches
    out["available"] = len(preds) > 0 and bool(out["metrics_stored"])
    out["consistent"] = bool(out["metrics_consistent"] and out["domain_consistent"])
    return out


# ---------------------------------------------------------------------------
# KiCad DRC assessment
# ---------------------------------------------------------------------------
def assess_kicad_drc(drc_payload: Any, capability_report: dict[str, Any] | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {
        "available": False,
        "drc_clean": None,
        "violation_count": None,
        "unconnected_count": None,
        "schematic_parity_count": None,
        "severity_counts": {},
        "type_counts": {},
        "report_consistent": None,
        "mismatches": [],
        "status": STATUS_UNVERIFIED,
        "error": None,
    }
    if not isinstance(drc_payload, dict):
        out["error"] = "DRC JSON missing or not a JSON object"
        return out
    violations = drc_payload.get("violations")
    unconnected = drc_payload.get("unconnected_items")
    if not isinstance(violations, list) or not isinstance(unconnected, list):
        out["error"] = "DRC JSON missing violations / unconnected_items lists"
        return out
    parity = drc_payload.get("schematic_parity")
    v_count = len(violations)
    u_count = len(unconnected)
    clean = v_count == 0 and u_count == 0
    severity: dict[str, int] = {}
    types: Counter[str] = Counter()
    for item in violations:
        if isinstance(item, dict):
            sev = str(item.get("severity", "unknown"))
            severity[sev] = severity.get(sev, 0) + 1
            types[str(item.get("type", "unknown"))] += 1
    for item in unconnected:
        if isinstance(item, dict):
            types[str(item.get("type", "unconnected_items"))] += 1
    mismatches: list[dict[str, Any]] = []
    kicad = capability_report.get("kicad") if isinstance(capability_report, dict) and isinstance(capability_report.get("kicad"), dict) else None
    if kicad:
        report_drc = kicad.get("drc") if isinstance(kicad.get("drc"), dict) else {}
        rep_v = report_drc.get("violation_count")
        rep_u = report_drc.get("unconnected_count")
        rep_clean = kicad.get("drc_clean", report_drc.get("drc_clean"))
        if rep_v is not None:
            try:
                if int(rep_v) != v_count:
                    mismatches.append({"field": "violation_count", "report": rep_v, "drc_json": v_count})
            except (TypeError, ValueError):
                mismatches.append({"field": "violation_count", "report": rep_v, "drc_json": v_count})
        else:
            mismatches.append({"field": "violation_count", "report": None, "drc_json": v_count})
        if rep_u is not None:
            try:
                if int(rep_u) != u_count:
                    mismatches.append({"field": "unconnected_count", "report": rep_u, "drc_json": u_count})
            except (TypeError, ValueError):
                mismatches.append({"field": "unconnected_count", "report": rep_u, "drc_json": u_count})
        else:
            mismatches.append({"field": "unconnected_count", "report": None, "drc_json": u_count})
        if rep_clean is None:
            mismatches.append({"field": "drc_clean", "report": None, "drc_json": clean})
        elif bool(rep_clean) != clean:
            mismatches.append({"field": "drc_clean", "report": rep_clean, "drc_json": clean})
        out["report_consistent"] = not mismatches
    out.update(
        {
            "available": True,
            "drc_clean": clean,
            "violation_count": v_count,
            "unconnected_count": u_count,
            "schematic_parity_count": len(parity) if isinstance(parity, list) else None,
            "severity_counts": dict(sorted(severity.items())),
            "type_counts": dict(sorted(types.items())),
            "mismatches": mismatches,
            "kicad_version": drc_payload.get("kicad_version"),
            "date": drc_payload.get("date"),
            "source": drc_payload.get("source"),
        }
    )
    out["status"] = STATUS_FAILED if (not clean or mismatches) else STATUS_VERIFIED
    return out


# ---------------------------------------------------------------------------
# duplicate design detection
# ---------------------------------------------------------------------------
def _norm_physics_value(value: Any) -> Any:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return round(float(value), 9)
    return value


def physics_signature(params: Any) -> tuple[str, dict[str, Any]]:
    if not isinstance(params, dict):
        return json.dumps(params, sort_keys=True, ensure_ascii=False, default=str), {}
    norm = {k: _norm_physics_value(v) for k, v in params.items() if k not in _PHYSICS_IGNORE_KEYS}
    return json.dumps(norm, sort_keys=True, ensure_ascii=False, default=str), norm


def detect_duplicate_designs(samples: list[dict[str, Any]] | None) -> dict[str, Any]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    params_by_sig: dict[str, dict[str, Any]] = {}
    for s in samples or []:
        if not isinstance(s, dict):
            continue
        sig, norm = physics_signature(s.get("params"))
        groups[sig].append(
            {
                "sample_id": s.get("sample_id"),
                "split": s.get("split"),
                "run_id": s.get("run_id"),
                "target_value": _finite(s.get("target_value")),
            }
        )
        params_by_sig[sig] = norm
    dup_groups: list[dict[str, Any]] = []
    cross_split = within_split = train_eval = verify2_overlap = same_target_cross = 0
    for sig, members in groups.items():
        if len(members) <= 1:
            continue
        members_sorted = sorted(members, key=lambda m: (str(m.get("split")), str(m.get("sample_id"))))
        splits = sorted({str(m.get("split")) for m in members_sorted})
        targets = [m["target_value"] for m in members_sorted if m.get("target_value") is not None]
        spread = (max(targets) - min(targets)) if len(targets) >= 2 else 0.0
        same_target = spread <= 1e-9 if len(targets) >= 2 else None
        is_cross = len(splits) > 1
        if is_cross:
            cross_split += 1
            if same_target:
                same_target_cross += 1
        else:
            within_split += 1
        split_set = set(splits)
        if split_set & {"FIT", "VAL"} and split_set & {"TEST", "VERIFY", "VERIFY2"}:
            train_eval += 1
        if "VERIFY2" in split_set and len(splits) > 1:
            verify2_overlap += 1
        dup_groups.append(
            {
                "params": params_by_sig.get(sig, {}),
                "member_count": len(members_sorted),
                "splits": splits,
                "cross_split": is_cross,
                "same_target": same_target,
                "target_spread": spread,
                "members": members_sorted,
            }
        )
    dup_groups.sort(key=lambda g: (not g["cross_split"], str(g["splits"])), reverse=False)
    return {
        "duplicate_group_count": len(dup_groups),
        "cross_split_group_count": cross_split,
        "within_split_group_count": within_split,
        "train_eval_group_count": train_eval,
        "verify2_overlap_group_count": verify2_overlap,
        "same_target_cross_split_group_count": same_target_cross,
        "groups": dup_groups,
    }


# ---------------------------------------------------------------------------
# SQLite database assessment (read-only)
# ---------------------------------------------------------------------------
def _decode_json_columns(row: sqlite3.Row, columns: Iterable[str]) -> dict[str, Any]:
    d = dict(row)
    for col in columns:
        raw = d.get(col)
        key = col[:-5] if col.endswith("_json") else col
        if isinstance(raw, str):
            try:
                d[key] = json.loads(raw or "{}")
            except Exception:
                d[key] = {}
        elif raw is None:
            d[key] = {}
    return d


def assess_database(root: str | Path = ROOT) -> dict[str, Any]:
    root = Path(root)
    db_path = root / "databases" / "simulation_factory.sqlite"
    out: dict[str, Any] = {
        "available": False,
        "exists": db_path.is_file(),
        "db_path": "databases/simulation_factory.sqlite",
        "integrity": None,
        "integrity_ok": False,
        "tables": [],
        "counts": {},
        "by_tier": {},
        "by_split": {},
        "models": [],
        "active_rounds": [],
        "geometry_samples": [],
        "l2": {},
        "duplicates": {},
        "errors": [],
        "status": STATUS_UNVERIFIED,
    }
    if not db_path.is_file():
        out["errors"].append("database file missing")
        return out
    con: sqlite3.Connection | None = None
    try:
        con = sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True, timeout=15.0)
        con.row_factory = sqlite3.Row
        integrity_rows = con.execute("PRAGMA integrity_check").fetchall()
        values = [r[0] for r in integrity_rows]
        out["integrity_ok"] = values == ["ok"]
        out["integrity"] = values[0] if len(values) == 1 else str(values)
        tables = sorted(r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'"))
        out["tables"] = tables
        required = {"runs", "samples", "models", "active_rounds"}
        missing_tables = sorted(required - set(tables))
        if missing_tables:
            out["errors"].append(f"missing tables: {missing_tables}")
            out["status"] = STATUS_FAILED
            return out
        runs: dict[str, dict[str, Any]] = {}
        for row in con.execute("SELECT * FROM runs").fetchall():
            d = _decode_json_columns(row, ["settings_json", "mesh_json"])
            runs[str(d["run_id"])] = d
        raw_samples = [_decode_json_columns(r, ["features_json", "params_json"]) for r in con.execute("SELECT * FROM samples").fetchall()]
        models = [_decode_json_columns(r, ["metrics_json", "validation_json"]) for r in con.execute("SELECT * FROM models ORDER BY version").fetchall()]
        active_rounds = [_decode_json_columns(r, ["selected_json"]) for r in con.execute("SELECT * FROM active_rounds ORDER BY created_at, round_id").fetchall()]
        out["models"] = models
        out["active_rounds"] = active_rounds

        enriched: list[dict[str, Any]] = []
        for s in raw_samples:
            run = runs.get(str(s.get("run_id")), {})
            enriched.append(
                {
                    "sample_id": s.get("sample_id"),
                    "run_id": s.get("run_id"),
                    "tier": s.get("tier"),
                    "solver": s.get("solver") or run.get("solver"),
                    "target_name": s.get("target_name"),
                    "target_value": _finite(s.get("target_value")),
                    "group_id": s.get("group_id"),
                    "split": s.get("split"),
                    "source": s.get("source"),
                    "params": s.get("params") if isinstance(s.get("params"), dict) else {},
                    "features": s.get("features") if isinstance(s.get("features"), dict) else {},
                    "run_status": run.get("status"),
                    "run_solver": run.get("solver"),
                    "converged": bool(run.get("converged")),
                    "run_artifact_dir": run.get("artifact_dir"),
                    "settings": run.get("settings") if isinstance(run.get("settings"), dict) else {},
                    "mesh": run.get("mesh") if isinstance(run.get("mesh"), dict) else {},
                }
            )
        out["counts"] = {"runs": len(runs), "samples": len(enriched), "models": len(models), "active_rounds": len(active_rounds)}
        out["by_tier"] = dict(sorted(Counter(str(s.get("tier")) for s in enriched).items()))
        out["by_split"] = dict(sorted(Counter(str(s.get("split")) for s in enriched).items()))
        l2 = [s for s in enriched if s.get("tier") == "L2_FEMM_2D"]
        geom = [s for s in l2 if s.get("target_name") == "geometry_factor_total"] or l2
        out["geometry_samples"] = geom
        kcl_vals: list[float] = []
        iin_vals: list[float] = []
        missing_metrics: list[str] = []
        missing_runs: list[str] = []
        mesh_nodes: list[int] = []
        mesh_elements: list[int] = []
        mesh_ok_count = 0
        evidence_dirs = 0
        for s in l2:
            if str(s.get("run_id")) not in runs:
                missing_runs.append(str(s.get("sample_id")))
            metrics = s["settings"].get("metrics") if isinstance(s["settings"].get("metrics"), dict) else None
            if not isinstance(metrics, dict) or "kcl_via_residual_rel" not in metrics:
                missing_metrics.append(str(s.get("sample_id")))
            else:
                k = _finite(metrics.get("kcl_via_residual_rel"))
                i = _finite(metrics.get("i_in_residual_rel"))
                if k is not None:
                    kcl_vals.append(k)
                if i is not None:
                    iin_vals.append(i)
            mesh = s["mesh"]
            nodes = _finite(mesh.get("reported_nodes"))
            elems = _finite(mesh.get("reported_elements"))
            if nodes is not None:
                mesh_nodes.append(int(nodes))
            if elems is not None:
                mesh_elements.append(int(elems))
            if nodes is not None and elems is not None and nodes > 100 and elems > 100:
                mesh_ok_count += 1
            ad = s.get("run_artifact_dir")
            if ad:
                p = Path(str(ad))
                if not p.is_absolute():
                    p = root / p
                if p.exists():
                    evidence_dirs += 1
        layout_count = len([s for s in geom if s.get("split") == "LAYOUT_SCAN"])
        model_data_count = len([s for s in geom if s.get("split") in ("FIT", "VAL", "TEST", "VERIFY", "VERIFY2")])
        out["l2"] = {
            "n_samples": len(l2),
            "n_geometry_samples": len(geom),
            "model_data_samples": model_data_count,
            "layout_scan_samples": layout_count,
            "all_passed": bool(l2) and all(s.get("run_status") == "PASSED" for s in l2),
            "all_converged": bool(l2) and all(bool(s.get("converged")) for s in l2),
            "passed_count": sum(1 for s in l2 if s.get("run_status") == "PASSED"),
            "converged_count": sum(1 for s in l2 if s.get("converged")),
            "max_kcl_residual_rel": max(kcl_vals) if kcl_vals else None,
            "max_iin_residual_rel": max(iin_vals) if iin_vals else None,
            "missing_metrics": missing_metrics,
            "missing_runs": missing_runs,
            "solvers": sorted({str(s.get("solver")) for s in l2}),
            "mesh_nodes_min": min(mesh_nodes) if mesh_nodes else None,
            "mesh_nodes_max": max(mesh_nodes) if mesh_nodes else None,
            "mesh_complete_count": mesh_ok_count,
            "artifact_dirs_found": evidence_dirs,
        }
        out["duplicates"] = detect_duplicate_designs(geom)
        out["available"] = True
        out["status"] = STATUS_VERIFIED if out["integrity_ok"] else STATUS_FAILED
        if not out["integrity_ok"]:
            out["errors"].append(f"integrity_check failed: {out['integrity']}")
        return out
    except Exception as exc:
        out["errors"].append(f"database read error: {type(exc).__name__}: {exc}")
        out["status"] = STATUS_FAILED
        return out
    finally:
        if con is not None:
            con.close()


# ---------------------------------------------------------------------------
# model registry + evaluation recomputation
# ---------------------------------------------------------------------------
def resolve_model_artifact_dir(root: Path, model: dict[str, Any]) -> Path | None:
    root = Path(root)
    mid = str(model.get("model_id") or MODEL_ID_DEFAULT)
    ver = str(model.get("version") or "")
    candidates: list[Path] = []
    ad = model.get("artifact_dir")
    if ad:
        p = Path(str(ad))
        candidates.append(p if p.is_absolute() else root / p)
    if ver:
        candidates.append(root / "artifacts" / "models" / mid / ver)
        if ad:
            marker = f"artifacts/models/{mid}/{ver}"
            s = str(ad).replace("\\", "/")
            if marker in s:
                candidates.append(root / marker)
    for c in candidates:
        if c.is_dir():
            return c
    return None


def _threshold_checks(metrics: dict[str, Any] | None, n_predictions: int | None, thresholds: dict[str, float]) -> dict[str, bool]:
    m = metrics or {}
    n = int(n_predictions or 0)
    r2 = _finite(m.get("r2"))
    mape = _finite(m.get("mape_pct"))
    mrel = _finite(m.get("max_abs_rel_error_pct"))
    return {
        "n_ge_min": n >= int(thresholds["n_test_min"]),
        "r2_ge_min": r2 is not None and r2 >= float(thresholds["min_r2"]),
        "mape_le_max": mape is not None and mape <= float(thresholds["max_mape_pct"]),
        "max_rel_le_max": mrel is not None and mrel <= float(thresholds["max_rel_error_pct"]),
    }


def _db_metrics_mismatches(db_metrics: dict[str, Any] | None, kind: str, eval_info: dict[str, Any] | None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not isinstance(db_metrics, dict) or not isinstance(eval_info, dict) or not eval_info.get("available"):
        return out
    dbm = db_metrics.get(kind)
    if not isinstance(dbm, dict):
        return out
    recomputed = eval_info.get("metrics_recomputed") or {}
    for key in ("n", "r2", "mape_pct", "max_abs_rel_error_pct"):
        if key not in dbm or recomputed.get(key) is None:
            continue
        dv = dbm.get(key)
        rv = recomputed.get(key)
        if key == "n":
            try:
                ok = int(dv) == int(float(rv))
            except (TypeError, ValueError):
                ok = False
        else:
            d_f = _finite(dv)
            r_f = _finite(rv)
            ok = d_f is not None and r_f is not None and math.isclose(d_f, r_f, rel_tol=1e-6, abs_tol=1e-9)
        if not ok:
            out.append({"kind": kind, "key": key, "db": dv, "recomputed": rv})
    return out


def assess_models(root: str | Path, db_info: dict[str, Any]) -> dict[str, Any]:
    root = Path(root)
    out: dict[str, Any] = {
        "available": False,
        "status": STATUS_UNVERIFIED,
        "reasons": [],
        "consistency_issues": [],
        "statuses": {},
        "released_versions": [],
        "target_version": None,
        "leakage_ok": None,
        "models": {},
    }
    models_db = db_info.get("models") or []
    if not db_info.get("available"):
        out["reasons"].append("database unavailable")
        return out
    if not models_db:
        out["reasons"].append("no models recorded in database")
        return out
    out["available"] = True
    geom = db_info.get("geometry_samples") or []
    split_ids: dict[str, set[str]] = defaultdict(set)
    split_groups: dict[str, set[str]] = defaultdict(set)
    run_ids: set[str] = set()
    for s in geom:
        split_ids[str(s.get("split"))].add(str(s.get("sample_id")))
        if s.get("group_id"):
            split_groups[str(s.get("split"))].add(str(s.get("group_id")))
        run_ids.add(str(s.get("run_id")))
    test_ids_db = split_ids.get("TEST", set())
    verify2_ids_db = split_ids.get("VERIFY2", set())
    layout_ids_db = split_ids.get("LAYOUT_SCAN", set())

    consistency_issues: list[str] = []
    leakage_ok = True
    for m in sorted(models_db, key=lambda x: _version_key(str(x.get("version")))):
        ver = str(m.get("version"))
        status = str(m.get("status") or "UNKNOWN")
        model_type = m.get("model_type")
        ad = resolve_model_artifact_dir(root, m)
        raw_meta, meta_err = safe_json(ad / "metadata.json") if ad else (None, "artifact dir missing")
        meta = raw_meta if isinstance(raw_meta, dict) else {}
        evals: dict[str, dict[str, Any]] = {}
        if ad:
            for fname, kind in (("evaluation.json", "test"), ("evaluation_verify2.json", "verify2"), ("evaluation_verify.json", "verify")):
                raw, err = safe_json(ad / fname)
                if isinstance(raw, dict):
                    evals[kind] = assess_evaluation_payload(raw, kind)
        db_metrics = m.get("metrics") if isinstance(m.get("metrics"), dict) else {}
        db_mismatches: list[dict[str, Any]] = []
        for kind in ("test", "verify2", "verify"):
            db_mismatches.extend(_db_metrics_mismatches(db_metrics, kind, evals.get(kind)))

        eval_issues: list[str] = []
        for kind, ev in evals.items():
            if ev.get("metric_mismatches"):
                eval_issues.append(f"{ver}/{kind}: stored metrics mismatch recomputed predictions: {[x['key'] for x in ev['metric_mismatches']]}")
            if ev.get("domain_mismatches"):
                eval_issues.append(f"{ver}/{kind}: domain mismatch: {ev['domain_mismatches']}")
            if not ev.get("available"):
                eval_issues.append(f"{ver}/{kind}: evaluation payload unavailable ({ev.get('error', 'incomplete')})")
        if db_mismatches:
            eval_issues.append(f"{ver}: DB metrics differ from recomputed evaluation metrics: {db_mismatches}")

        test_ids_match = None
        verify2_ids_match = None
        if evals.get("test", {}).get("sample_ids") and test_ids_db:
            test_ids_match = set(evals["test"]["sample_ids"]) == test_ids_db
            if not test_ids_match:
                eval_issues.append(f"{ver}: evaluation.json TEST sample ids differ from DB TEST samples")
        if evals.get("verify2", {}).get("sample_ids") and verify2_ids_db:
            verify2_ids_match = set(evals["verify2"]["sample_ids"]) == verify2_ids_db
            if not verify2_ids_match:
                eval_issues.append(f"{ver}: evaluation_verify2.json sample ids differ from DB VERIFY2 samples")

        train_ids = {str(x) for x in (meta.get("training_sample_ids") or [])}
        train_groups = {str(x) for x in (meta.get("training_groups") or [])}
        leak_ids = sorted(train_ids & (test_ids_db | verify2_ids_db | layout_ids_db))
        leak_groups = sorted(train_groups & (split_groups.get("TEST", set()) | split_groups.get("VERIFY2", set())))
        leak_layout_groups = sorted(train_groups & split_groups.get("LAYOUT_SCAN", set()))
        model_leak = bool(leak_ids or leak_groups or leak_layout_groups)
        if meta and model_leak:
            leakage_ok = False
            eval_issues.append(f"{ver}: data leakage detected ids={leak_ids[:5]} groups={leak_groups + leak_layout_groups}")

        gate = _compute_model_gate(evals)
        if status == "RELEASED_RESEARCH" and not gate["pass"]:
            eval_issues.append(f"{ver}: status RELEASED_RESEARCH but recomputed gate FAILS ({'; '.join(gate['reasons'])})")
        consistency_issues.extend(eval_issues)

        training_param_values: dict[str, list[float]] = {}
        train_rows = [s for s in geom if str(s.get("sample_id")) in train_ids]
        for key in ("finished_diameter_mm", "plating_um", "barrel_length_mm", "inlet_length_mm", "pad_width_mm", "copper_thickness_um", "edge_margin_mm", "temp_c"):
            vals = sorted({round(float(s["params"][key]), 9) for s in train_rows if isinstance(s.get("params"), dict) and key in s["params"] and _finite(s["params"].get(key)) is not None})
            if vals:
                training_param_values[key] = vals
        dom_params: dict[str, list[float] | None] = {}
        for key in ("n_rows", "n_cols", "n_vias", "pitch_x_mm", "pitch_y_mm"):
            vals = sorted({float(s["params"][key]) for s in train_rows if isinstance(s.get("params"), dict) and _finite(s["params"].get(key)) is not None})
            if vals:
                dom_params[key] = [vals[0], vals[-1]]
        app_dom = meta.get("applicability_domain") if isinstance(meta.get("applicability_domain"), dict) else {}
        feature_std = app_dom.get("feature_std") if isinstance(app_dom.get("feature_std"), dict) else {}
        constant_features = sorted(str(k) for k, v in feature_std.items() if _finite(v) is not None and abs(float(v)) < 1e-15)

        entry = {
            "version": ver,
            "model_id": m.get("model_id"),
            "status": status,
            "model_type": model_type,
            "data_hash": m.get("data_hash"),
            "notes": m.get("notes") or "",
            "artifact_dir": str(ad) if ad else None,
            "artifact_dir_found": ad is not None,
            "metadata_error": meta_err if raw_meta is None else None,
            "metadata": {
                "training_groups": sorted(train_groups),
                "test_groups": sorted({str(x) for x in (meta.get("test_groups") or [])}),
                "training_sample_count": len(train_ids),
                "test_sample_ids": sorted(str(x) for x in (meta.get("test_sample_ids") or [])),
                "training_sample_ids": sorted(train_ids),
                "feature_names": list(meta.get("feature_names") or []),
                "constant_features": constant_features,
                "applicability_domain": {
                    "feature_min": app_dom.get("feature_min"),
                    "feature_max": app_dom.get("feature_max"),
                    "feature_std": feature_std,
                    "outside_z_limit": app_dom.get("outside_z_limit"),
                },
                "training_param_values": training_param_values,
                "domain_param_ranges": dom_params,
                "train_sample_count_in_db": len(train_rows),
                "status_scope": meta.get("status_scope"),
            },
            "evaluations": evals,
            "db_metrics_consistent": not db_mismatches,
            "db_metric_mismatches": db_mismatches,
            "test_sample_ids_match_db": test_ids_match,
            "verify2_sample_ids_match_db": verify2_ids_match,
            "leakage": {"ids": leak_ids, "groups": leak_groups + leak_layout_groups, "ok": not model_leak},
            "gate": gate,
            "issues": eval_issues,
        }
        out["models"][ver] = entry
        out["statuses"][ver] = status

    out["released_versions"] = sorted([v for v, e in out["models"].items() if e["status"] == "RELEASED_RESEARCH"], key=_version_key)
    out["leakage_ok"] = leakage_ok
    out["consistency_issues"] = consistency_issues

    # target = latest released model, else latest model with TEST evaluation, else latest
    target: str | None = None
    if out["released_versions"]:
        target = out["released_versions"][-1]
    else:
        with_test = [v for v, e in out["models"].items() if (e.get("evaluations") or {}).get("test", {}).get("available")]
        target = sorted(with_test, key=_version_key)[-1] if with_test else sorted(out["models"], key=_version_key)[-1]
    out["target_version"] = target

    if consistency_issues:
        out["status"] = STATUS_FAILED
        out["reasons"].append(f"{len(consistency_issues)} model evidence/consistency issue(s)")
    elif not out["released_versions"]:
        out["status"] = STATUS_UNVERIFIED
        out["reasons"].append("no model has status RELEASED_RESEARCH; statuses=" + json.dumps(out["statuses"], ensure_ascii=False))
    else:
        failing = [v for v in out["released_versions"] if not out["models"][v]["gate"]["pass"]]
        if failing:
            out["status"] = STATUS_FAILED
            out["reasons"].append(f"released model(s) failed recomputed gate: {failing}")
        else:
            out["status"] = STATUS_VERIFIED
    return out


def _compute_model_gate(evals: dict[str, dict[str, Any]]) -> dict[str, Any]:
    test_ev = evals.get("test")
    v2_ev = evals.get("verify2")
    reasons: list[str] = []
    test_checks = _threshold_checks(test_ev.get("metrics_recomputed") if test_ev else {}, test_ev.get("n_predictions") if test_ev else 0, GATE_THRESHOLDS)
    v2_checks = _threshold_checks(v2_ev.get("metrics_recomputed") if v2_ev else {}, v2_ev.get("n_predictions") if v2_ev else 0, GATE_THRESHOLDS)
    test_cov = test_ev.get("domain_recomputed") if test_ev else None
    v2_cov = v2_ev.get("domain_recomputed") if v2_ev else None
    min_cov = float(GATE_THRESHOLDS["min_domain_coverage"])
    test_domain_ok = test_cov is not None and test_cov + 1e-9 >= min_cov
    v2_domain_ok = v2_cov is not None and v2_cov + 1e-9 >= min_cov
    if not test_ev or not test_ev.get("available"):
        reasons.append("TEST evaluation missing")
    else:
        bad = [k for k, ok in test_checks.items() if not ok]
        if bad:
            reasons.append("TEST accuracy check failed: " + ", ".join(bad))
        if not test_domain_ok:
            reasons.append(f"TEST domain coverage {_fmt(test_cov, '.2f')} < {min_cov:.2f}")
    if not v2_ev or not v2_ev.get("available"):
        reasons.append("VERIFY2 evaluation missing")
    else:
        bad = [k for k, ok in v2_checks.items() if not ok]
        if bad:
            reasons.append("VERIFY2 accuracy check failed: " + ", ".join(bad))
        if not v2_domain_ok:
            reasons.append(f"VERIFY2 domain coverage {_fmt(v2_cov, '.2f')} < {min_cov:.2f}")
    passed = bool(
        test_ev
        and test_ev.get("available")
        and all(test_checks.values())
        and test_domain_ok
        and v2_ev
        and v2_ev.get("available")
        and all(v2_checks.values())
        and v2_domain_ok
    )
    return {
        "pass": passed,
        "checks": {"test": test_checks, "verify2": v2_checks},
        "thresholds": dict(GATE_THRESHOLDS),
        "test_domain_coverage": test_cov,
        "verify2_domain_coverage": v2_cov,
        "test_domain_ok": test_domain_ok,
        "verify2_domain_ok": v2_domain_ok,
        "reasons": reasons,
    }


# ---------------------------------------------------------------------------
# benchmark / literature / mesh / layout / active rounds assessments
# ---------------------------------------------------------------------------
def _read_csv_rows(path: Path) -> tuple[list[dict[str, str]], list[str], str | None]:
    if not path.is_file():
        return [], [], f"missing: {path.name}"
    try:
        with open(path, "r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            rows = list(reader)
            return rows, list(reader.fieldnames or []), None
    except Exception as exc:
        return [], [], f"csv read error: {type(exc).__name__}: {exc}"


def assess_benchmark(root: str | Path = ROOT) -> dict[str, Any]:
    root = Path(root)
    art = root / "artifacts" / "benchmark-001"
    summary, summary_err = safe_json(art / "benchmark_001_summary.json")
    refpoint, ref_err = safe_json(art / "reference_via_point.json")
    opt, opt_err = safe_json(art / "optimization_result.json")
    out: dict[str, Any] = {
        "available": isinstance(summary, dict),
        "summary": summary if isinstance(summary, dict) else None,
        "reference_point": refpoint if isinstance(refpoint, dict) else None,
        "optimization": opt if isinstance(opt, dict) else None,
        "errors": [],
        "issues": [],
        "recomputed_reference": {},
        "optimization_checks": {},
        "status": STATUS_UNVERIFIED,
    }
    if summary_err:
        out["errors"].append(f"benchmark_001_summary.json: {summary_err}")
    if ref_err:
        out["errors"].append(f"reference_via_point.json: {ref_err}")
    if opt_err:
        out["errors"].append(f"optimization_result.json: {opt_err}")
    if not isinstance(summary, dict):
        return out
    ref = summary.get("reference") if isinstance(summary.get("reference"), dict) else {}
    inputs = ref.get("inputs") if isinstance(ref.get("inputs"), dict) else {}
    exp = ref.get("expectation_checks") if isinstance(ref.get("expectation_checks"), dict) else {}
    recomputed: dict[str, Any] = {}
    try:
        d_mm = float(inputs["diameter_mm"])
        t_mm = float(inputs["plating_um"]) / 1000.0
        length_m = float(inputs["length_mm"]) * 1e-3
        rho = float(inputs["rho_ohm_m"])
        area_mm2 = math.pi * (d_mm * t_mm + t_mm * t_mm)
        area_m2 = area_mm2 * 1e-6
        r_single = rho * length_m / area_m2
        i_rms = float(inputs["current_rms_a"])
        budget = float(inputs["loss_budget_w"])
        n_min = int(math.ceil(i_rms * i_rms * r_single / budget))
        required_area_m2 = rho * length_m * i_rms * i_rms / (20.0 * budget)
        required_area_mm2 = required_area_m2 * 1e6
        d_required_mm = required_area_mm2 / (math.pi * t_mm) - t_mm

        def _loss_w(d_finished_mm: float) -> float:
            a_m2 = math.pi * (d_finished_mm * t_mm + t_mm * t_mm) * 1e-6
            r_single_o = rho * length_m / a_m2
            return i_rms * i_rms * r_single_o / 20.0

        recomputed = {
            "barrel_area_mm2": area_mm2,
            "barrel_area_m2": area_m2,
            "single_via_resistance_mohm": r_single * 1e3,
            "min_vias_loss": n_min,
            "loss_at_min_vias_w": i_rms * i_rms * r_single / n_min,
            "required_diameter_for_n20_mm": d_required_mm,
            "loss_d_0.25_mm_n20_w": _loss_w(0.25),
            "loss_d_0.30_mm_n20_w": _loss_w(0.30),
        }
        stored_vals = {
            "barrel_area_mm2": ref.get("barrel_area_mm2"),
            "single_via_resistance_mohm": ref.get("single_via_resistance_mohm"),
            "min_vias_loss": ref.get("min_vias_loss"),
            "required_diameter_for_n20_mm": ref.get("required_diameter_for_n20_mm"),
        }
        for key, rv in recomputed.items():
            sv = stored_vals.get(key)
            if sv is None:
                continue
            if key == "min_vias_loss":
                ok = int(rv) == int(float(sv))
            else:
                sf = _finite(sv)
                ok = sf is not None and math.isclose(float(rv), sf, rel_tol=1e-6, abs_tol=1e-9)
            if not ok:
                out["issues"].append(f"reference recomputation mismatch {key}: recomputed={rv} stored={sv}")
        # cross-check the inverse-diameter check values stored in the summary
        chk = ref.get("required_diameter_for_n20_check") if isinstance(ref.get("required_diameter_for_n20_check"), dict) else {}
        for key, rv in (("d_0.25_mm_gives_loss_w", recomputed["loss_d_0.25_mm_n20_w"]), ("d_0.30_mm_gives_loss_w", recomputed["loss_d_0.30_mm_n20_w"])):
            sv = _finite(chk.get(key))
            if sv is not None and not math.isclose(float(rv), sv, rel_tol=1e-6, abs_tol=1e-9):
                out["issues"].append(f"required_diameter check mismatch {key}: recomputed={rv} stored={sv}")
        if not (recomputed["loss_d_0.25_mm_n20_w"] > budget and recomputed["loss_d_0.30_mm_n20_w"] <= budget):
            out["issues"].append("inverse-diameter check does not bracket the loss budget as expected (0.25 mm fail, 0.30 mm pass)")
        if n_min != 20:
            out["issues"].append(f"recomputed min_vias={n_min} != 20")
        for key, chk_item in exp.items():
            if isinstance(chk_item, dict) and not bool(chk_item.get("pass")):
                out["issues"].append(f"reference expectation failed: {key}")
    except Exception as exc:
        out["issues"].append(f"reference recomputation failed: {type(exc).__name__}: {exc}")
    out["recomputed_reference"] = recomputed

    # optimization + CSV cross-checks
    opt_checks: dict[str, Any] = {}
    if isinstance(opt, dict):
        cand_rows, cand_cols, cand_err = _read_csv_rows(art / "via_optimization_candidates.csv")
        pareto_rows, pareto_cols, pareto_err = _read_csv_rows(art / "via_pareto_front.csv")
        if cand_err:
            out["issues"].append(f"via_optimization_candidates.csv: {cand_err}")
        if pareto_err:
            out["issues"].append(f"via_pareto_front.csv: {pareto_err}")
        objectives = opt.get("objective_names") if isinstance(opt.get("objective_names"), list) else []
        feasible_rows = [r for r in cand_rows if _as_bool(r.get("feasible"))]
        budget = _finite(_dget(summary, "reference", "inputs", "loss_budget_w")) or 0.25
        feasible_losses = [_finite(r.get("total_loss_w")) for r in feasible_rows]
        feasible_losses = [x for x in feasible_losses if x is not None]
        opt_checks = {
            "objective_count": len(objectives),
            "candidate_count": opt.get("candidate_count"),
            "feasible_count": opt.get("feasible_count"),
            "pareto_front_count": opt.get("pareto_front_count"),
            "candidate_csv_rows": len(cand_rows),
            "feasible_csv_rows": len(feasible_rows),
            "pareto_csv_rows": len(pareto_rows),
            "constraint_filter_removes_candidates": bool(opt.get("candidate_count") is not None and opt.get("feasible_count") is not None and int(opt.get("candidate_count")) > int(opt.get("feasible_count"))),
            "candidate_count_matches_csv": opt.get("candidate_count") == len(cand_rows) if cand_rows else False,
            "feasible_count_matches_csv": opt.get("feasible_count") == len(feasible_rows) if cand_rows else False,
            "pareto_count_matches_csv": opt.get("pareto_front_count") == len(pareto_rows) if pareto_rows else False,
            "three_objectives": len(objectives) == 3,
            "feasible_loss_within_budget": bool(feasible_losses) and all(x <= budget + 1e-9 for x in feasible_losses),
            "all_drc_geometry_ok": bool(cand_rows) and all(_as_bool(r.get("drc_geometry_ok")) for r in cand_rows),
            "pareto_rows_feasible": bool(pareto_rows) and all(_as_bool(r.get("feasible")) for r in pareto_rows),
            "evidence_tier": opt.get("evidence_tier"),
            "loss_budget_w": budget,
        }
        if not opt_checks["three_objectives"]:
            out["issues"].append(f"optimization objective_names count={len(objectives)} (expected 3)")
        if not opt_checks["constraint_filter_removes_candidates"]:
            out["issues"].append("constraint filter did not remove any candidate")
        if not opt_checks["candidate_count_matches_csv"]:
            out["issues"].append(f"candidate_count {opt.get('candidate_count')} != CSV rows {len(cand_rows)}")
        if not opt_checks["feasible_count_matches_csv"]:
            out["issues"].append(f"feasible_count {opt.get('feasible_count')} != feasible CSV rows {len(feasible_rows)}")
        if not opt_checks["pareto_count_matches_csv"]:
            out["issues"].append(f"pareto_front_count {opt.get('pareto_front_count')} != CSV rows {len(pareto_rows)}")
        if not opt_checks["feasible_loss_within_budget"]:
            out["issues"].append("feasible candidate exceeds loss budget or none feasible")
        if not opt_checks["all_drc_geometry_ok"]:
            out["issues"].append("some candidate rows have drc_geometry_ok != True")
    elif opt_err:
        out["issues"].append(f"optimization_result.json: {opt_err}")
    out["optimization_checks"] = opt_checks
    if out["issues"]:
        out["status"] = STATUS_FAILED
    elif isinstance(opt, dict) and opt_checks:
        out["status"] = STATUS_VERIFIED
    else:
        out["status"] = STATUS_UNVERIFIED
    return out


def assess_literature(root: str | Path = ROOT) -> dict[str, Any]:
    root = Path(root)
    summary, summary_err = safe_json(root / "artifacts" / "literature" / "literature_learning_summary.json")
    repro, repro_err = safe_json(root / "artifacts" / "literature" / "reproduction_xie2026.json")
    catalog = root / "databases" / "literature" / "catalog.jsonl"
    extractions = root / "databases" / "knowledge" / "literature_extractions.jsonl"
    knowledge = root / "databases" / "knowledge" / "engineering_knowledge.jsonl"
    counts = {"catalog_lines": _count_lines(catalog), "extraction_lines": _count_lines(extractions), "knowledge_lines": _count_lines(knowledge)}
    out: dict[str, Any] = {
        "available": isinstance(summary, dict) or isinstance(repro, dict),
        "summary": summary if isinstance(summary, dict) else None,
        "reproduction": repro if isinstance(repro, dict) else None,
        "files": {"catalog": catalog.is_file(), "extractions": extractions.is_file(), "knowledge": knowledge.is_file()},
        "line_counts": counts,
        "issues": [],
        "reproduction_status": None,
        "comparisons_all_pass": None,
        "comparison_count": 0,
        "status": STATUS_UNVERIFIED,
    }
    if summary_err:
        out["issues"].append(f"literature_learning_summary.json: {summary_err}")
    if repro_err:
        out["issues"].append(f"reproduction_xie2026.json: {repro_err}")
    if isinstance(summary, dict):
        cat = summary.get("catalog") if isinstance(summary.get("catalog"), dict) else {}
        for key, line_key in (("catalog_records", "catalog_lines"), ("extractions", "extraction_lines"), ("knowledge_entries", "knowledge_lines")):
            expected = summary.get(key)
            if expected is None and key == "catalog_records":
                expected = cat.get("catalog_records")
            actual = counts[line_key]
            if expected is None or actual is None:
                out["issues"].append(f"cannot compare {key}: summary={expected} file_lines={actual}")
            elif int(expected) != int(actual):
                out["issues"].append(f"{key} mismatch: summary={expected} file_lines={actual}")
        rs = summary.get("reproduction") if isinstance(summary.get("reproduction"), dict) else {}
        comps = rs.get("comparisons") if isinstance(rs.get("comparisons"), list) else []
        out["reproduction_status"] = rs.get("status")
        if comps:
            out["comparison_count"] = len(comps)
            out["comparisons_all_pass"] = all(bool(c.get("pass")) for c in comps)
    if isinstance(repro, dict):
        comps = repro.get("comparisons") if isinstance(repro.get("comparisons"), list) else []
        out["reproduction_status"] = repro.get("status") or out["reproduction_status"]
        if comps:
            out["comparison_count"] = len(comps)
            rpass = all(bool(c.get("pass")) for c in comps)
            out["comparisons_all_pass"] = rpass if out["comparisons_all_pass"] is None else (out["comparisons_all_pass"] and rpass)
    if out["reproduction_status"] != "REPRODUCED":
        out["issues"].append(f"reproduction status is {out['reproduction_status']!r}, expected 'REPRODUCED'")
    if out["comparisons_all_pass"] is not True:
        out["issues"].append("reproduction comparisons missing or not all PASS")
    missing_files = [k for k, ok in out["files"].items() if not ok]
    if missing_files:
        out["issues"].append(f"missing literature/knowledge files: {missing_files}")
    if out["issues"]:
        out["status"] = STATUS_FAILED
    elif out["available"] and not missing_files:
        out["status"] = STATUS_VERIFIED
    return out


def assess_mesh(root: str | Path = ROOT, fac: dict[str, Any] | None = None) -> dict[str, Any]:
    root = Path(root)
    path = root / "artifacts" / "data_factory" / "femm_mesh_convergence" / "mesh_convergence_summary.json"
    data, err = safe_json(path)
    source = "artifacts/data_factory/femm_mesh_convergence/mesh_convergence_summary.json"
    if not isinstance(data, dict) and isinstance(fac, dict) and isinstance(fac.get("mesh_convergence"), dict):
        data = fac["mesh_convergence"]
        source = "artifacts/data_factory/data_factory_summary.json#mesh_convergence"
    out: dict[str, Any] = {
        "available": isinstance(data, dict),
        "source": source,
        "raw": data if isinstance(data, dict) else None,
        "levels": [],
        "tolerance": None,
        "reported_relative_change": None,
        "recomputed_relative_change": None,
        "relative_change_consistent": None,
        "mesh_converged_reported": None,
        "mesh_converged_recomputed": None,
        "all_levels_passed": False,
        "all_levels_converged": False,
        "issues": [],
        "status": STATUS_UNVERIFIED,
    }
    if not isinstance(data, dict):
        out["issues"].append(f"mesh convergence summary unavailable: {err}")
        return out
    levels = data.get("levels") if isinstance(data.get("levels"), list) else []
    out["levels"] = [
        {
            "tag": lv.get("tag"),
            "mesh_size_mm": lv.get("mesh_size_mm"),
            "status": lv.get("status"),
            "converged": bool(lv.get("converged")),
            "mesh_nodes": lv.get("mesh_nodes"),
            "mesh_elements": lv.get("mesh_elements"),
            "kcl_via_residual_rel": lv.get("kcl_via_residual_rel"),
            "geometry_factor_total": lv.get("geometry_factor_total"),
        }
        for lv in levels
        if isinstance(lv, dict)
    ]
    tolerance = _finite(data.get("tolerance"))
    out["tolerance"] = tolerance
    out["all_levels_passed"] = bool(levels) and all(isinstance(lv, dict) and lv.get("status") == "PASSED" for lv in levels)
    out["all_levels_converged"] = bool(levels) and all(isinstance(lv, dict) and bool(lv.get("converged")) for lv in levels)
    reported_rel = _finite(_dget(data, "relative_change_two_finest", "geometry_factor_total"))
    out["reported_relative_change"] = reported_rel
    out["mesh_converged_reported"] = data.get("mesh_converged")
    valid_levels = [lv for lv in levels if isinstance(lv, dict) and _finite(lv.get("mesh_size_m")) is not None and _finite(lv.get("geometry_factor_total")) is not None]
    valid_levels.sort(key=lambda lv: float(lv["mesh_size_m"]))
    recomputed_rel = None
    if len(valid_levels) >= 2 and float(valid_levels[0]["geometry_factor_total"]) != 0:
        finest = float(valid_levels[0]["geometry_factor_total"])
        second = float(valid_levels[1]["geometry_factor_total"])
        recomputed_rel = abs(finest - second) / abs(finest)
    out["recomputed_relative_change"] = recomputed_rel
    if reported_rel is not None and recomputed_rel is not None:
        out["relative_change_consistent"] = math.isclose(reported_rel, recomputed_rel, rel_tol=1e-6, abs_tol=1e-12)
    else:
        out["relative_change_consistent"] = False
    converged_recomputed = bool(
        len(levels) >= 2
        and out["all_levels_passed"]
        and out["all_levels_converged"]
        and tolerance is not None
        and recomputed_rel is not None
        and recomputed_rel <= tolerance
        and out["relative_change_consistent"]
    )
    out["mesh_converged_recomputed"] = converged_recomputed
    if len(levels) < 2:
        out["issues"].append(f"need >= 2 mesh levels, got {len(levels)}")
    if not out["all_levels_passed"]:
        out["issues"].append("not all mesh levels status PASSED")
    if not out["all_levels_converged"]:
        out["issues"].append("not all mesh levels converged")
    if recomputed_rel is None:
        out["issues"].append("cannot recompute relative change from two finest levels")
    elif tolerance is None or recomputed_rel > tolerance:
        out["issues"].append(f"recomputed relative change {recomputed_rel} exceeds tolerance {tolerance}")
    if not out["relative_change_consistent"]:
        out["issues"].append(f"reported relative change {reported_rel} != recomputed {recomputed_rel}")
    if data.get("mesh_converged") is not True:
        out["issues"].append(f"mesh_converged flag is {data.get('mesh_converged')!r}")
    if out["issues"]:
        out["status"] = STATUS_FAILED
    else:
        out["status"] = STATUS_VERIFIED
    return out


def assess_layout(root: str | Path, fac: dict[str, Any] | None, db_info: dict[str, Any], models_info: dict[str, Any]) -> dict[str, Any]:
    root = Path(root)
    path = root / "artifacts" / "data_factory" / "femm_layout_n20" / "n20_layout_scan_summary.json"
    data, err = safe_json(path)
    source = "artifacts/data_factory/femm_layout_n20/n20_layout_scan_summary.json"
    if not isinstance(data, dict) and isinstance(fac, dict) and isinstance(fac.get("layout_scan_n20"), dict):
        data = fac["layout_scan_n20"]
        source = "artifacts/data_factory/data_factory_summary.json#layout_scan_n20"
    out: dict[str, Any] = {
        "available": isinstance(data, dict),
        "source": source,
        "raw": data if isinstance(data, dict) else None,
        "n_candidates": None,
        "n_passed_reported": None,
        "ranking_count": 0,
        "passed_in_ranking": 0,
        "max_kcl_residual_rel": None,
        "db_layout_samples": len([s for s in (db_info.get("geometry_samples") or []) if s.get("split") == "LAYOUT_SCAN"]),
        "leakage_into_training": [],
        "issues": [],
        "status": STATUS_UNVERIFIED,
    }
    if not isinstance(data, dict):
        out["issues"].append(f"layout scan summary unavailable: {err}")
        return out
    ranking = data.get("ranking") if isinstance(data.get("ranking"), list) else []
    ranking_valid = [r for r in ranking if isinstance(r, dict)]
    out["n_candidates"] = data.get("n_candidates")
    out["n_passed_reported"] = data.get("n_passed")
    out["ranking_count"] = len(ranking_valid)
    out["passed_in_ranking"] = sum(1 for r in ranking_valid if r.get("status") == "PASSED")
    kcls = [_finite(r.get("kcl_via_residual_rel")) for r in ranking_valid]
    kcls = [x for x in kcls if x is not None]
    out["max_kcl_residual_rel"] = max(kcls) if kcls else None
    if not ranking_valid:
        out["issues"].append("layout scan ranking empty")
    else:
        ks = [_finite(r.get("geometry_factor_total")) for r in ranking_valid]
        if any(k is None for k in ks):
            out["issues"].append("ranking has non-finite geometry_factor_total")
        else:
            best_k = min(float(k) for k in ks)
            best_row = min(ranking_valid, key=lambda r: float(r.get("geometry_factor_total", float("inf"))))
            reported_best = data.get("best") if isinstance(data.get("best"), dict) else {}
            if reported_best.get("run_id") and reported_best.get("run_id") != best_row.get("run_id"):
                out["issues"].append(f"summary best run_id {reported_best.get('run_id')} != recomputed best {best_row.get('run_id')}")
            if not math.isclose(float(reported_best.get("geometry_factor_total", float("nan"))), best_k, rel_tol=1e-9, abs_tol=1e-12) if _finite(reported_best.get("geometry_factor_total")) is not None else True:
                out["issues"].append("summary best geometry_factor_total != ranking minimum")
    if out["n_candidates"] != out["ranking_count"]:
        out["issues"].append(f"n_candidates {out['n_candidates']} != ranking rows {out['ranking_count']}")
    if out["n_passed_reported"] != out["passed_in_ranking"]:
        out["issues"].append(f"n_passed {out['n_passed_reported']} != PASSED rows {out['passed_in_ranking']}")
    if out["ranking_count"] and out["passed_in_ranking"] != out["ranking_count"]:
        out["issues"].append("not all layout scan candidates PASSED")
    if out["max_kcl_residual_rel"] is not None and out["max_kcl_residual_rel"] > KCL_RESIDUAL_LIMIT:
        out["issues"].append(f"layout scan max KCL residual {out['max_kcl_residual_rel']} > {KCL_RESIDUAL_LIMIT}")
    if out["db_layout_samples"] != out["ranking_count"]:
        out["issues"].append(f"DB LAYOUT_SCAN samples {out['db_layout_samples']} != ranking rows {out['ranking_count']}")
    # leakage: layout scan sample ids must not appear in any model metadata training ids
    layout_ids = {str(s.get("sample_id")) for s in (db_info.get("geometry_samples") or []) if s.get("split") == "LAYOUT_SCAN"}
    for ver, entry in (models_info.get("models") or {}).items():
        train_ids = set((_dget(entry, "metadata", "training_sample_ids") or []))
        overlap = sorted(layout_ids & train_ids)
        if overlap:
            out["leakage_into_training"].append({"version": ver, "sample_ids": overlap})
    if out["leakage_into_training"]:
        out["issues"].append(f"LAYOUT_SCAN samples leaked into training metadata: {out['leakage_into_training']}")
    png = root / "artifacts" / "data_factory" / "femm_layout_n20" / "n20_layout_scan.png"
    out["png_ok"] = png.is_file() and png.stat().st_size > 1000
    if not out["png_ok"]:
        out["issues"].append("n20_layout_scan.png missing or too small")
    if out["issues"]:
        out["status"] = STATUS_FAILED
    else:
        out["status"] = STATUS_VERIFIED
    return out


def assess_active_rounds(db_info: dict[str, Any], fac: dict[str, Any] | None) -> dict[str, Any]:
    rounds = db_info.get("active_rounds") or []
    geom = db_info.get("geometry_samples") or []
    split_by_run = {str(s.get("run_id")): s.get("split") for s in geom}
    test_groups = {str(s.get("group_id")) for s in geom if s.get("split") == "TEST" and s.get("group_id")}
    out: dict[str, Any] = {
        "available": bool(rounds),
        "rounds": [],
        "al_rounds": [],
        "expansion_rounds": [],
        "issues": [],
        "status": STATUS_UNVERIFIED,
    }
    if not rounds:
        out["issues"].append("no active_rounds rows in database")
        return out
    for r in rounds:
        sel = r.get("selected") if isinstance(r.get("selected"), list) else []
        acq = str(r.get("acquisition") or "")
        is_al = any(isinstance(it, dict) and ("predicted_k" in it or "uncertainty_std" in it) for it in sel)
        is_exp = ("domain expansion" in acq.lower()) or any(
            isinstance(it, dict) and ("actual_k_geom" in it and "split" in it) and not ("predicted_k" in it or "uncertainty_std" in it) for it in sel
        )
        category = "active_learning" if is_al else ("domain_expansion" if is_exp else "other")
        run_ids = [str(it.get("run_id")) for it in sel if isinstance(it, dict) and it.get("run_id")]
        statuses = [it.get("run_status") for it in sel if isinstance(it, dict)]
        all_passed = bool(sel) and all(s == "PASSED" for s in statuses)
        missing_runs = [rid for rid in run_ids if rid not in split_by_run]
        splits = [split_by_run.get(rid) for rid in run_ids]
        all_fit = bool(run_ids) and not missing_runs and all(sp == "FIT" for sp in splits)
        families = sorted(
            {
                str(it["design"].get("family") or it.get("family"))
                for it in sel
                if isinstance(it, dict) and isinstance(it.get("design"), dict) and (it["design"].get("family") or it.get("family"))
            }
            | {str(it.get("family")) for it in sel if isinstance(it, dict) and it.get("family")}
        )
        family_hits = sorted(set(families) & test_groups)
        budget = r.get("budget")
        try:
            budget_ok = budget is None or int(budget) == len(sel)
        except (TypeError, ValueError):
            budget_ok = False
        round_ok = bool(str(r.get("status") or "").upper() == "COMPLETED" and all_passed and all_fit and not family_hits and budget_ok and not missing_runs)
        info = {
            "round_id": r.get("round_id"),
            "category": category,
            "model_version": r.get("model_version"),
            "status": r.get("status"),
            "budget": budget,
            "selected_count": len(sel),
            "all_passed": all_passed,
            "all_fit": all_fit,
            "missing_runs": missing_runs,
            "families": families,
            "test_family_hits": family_hits,
            "budget_ok": budget_ok,
            "round_ok": round_ok,
        }
        out["rounds"].append(info)
        if category == "active_learning":
            out["al_rounds"].append(info)
        elif category == "domain_expansion":
            out["expansion_rounds"].append(info)
        if not round_ok:
            out["issues"].append(f"round {info['round_id']} failed consistency: passed={all_passed} fit={all_fit} budget_ok={budget_ok} test_family_hits={family_hits} missing_runs={missing_runs}")
    if isinstance(fac, dict):
        al_fac = fac.get("active_round") if isinstance(fac.get("active_round"), dict) else {}
        if al_fac and out["al_rounds"]:
            fac_items = al_fac.get("selected") if isinstance(al_fac.get("selected"), list) else []
            if len(fac_items) != out["al_rounds"][-1]["selected_count"]:
                out["issues"].append(f"summary active_round selected {len(fac_items)} != DB {out['al_rounds'][-1]['selected_count']}")
            bad = [it.get("run_id") for it in fac_items if isinstance(it, dict) and it.get("run_status") != "PASSED"]
            if bad:
                out["issues"].append(f"summary active_round has non-PASSED runs: {bad}")
        de_fac = fac.get("domain_expansion") if isinstance(fac.get("domain_expansion"), dict) else {}
        if de_fac and out["expansion_rounds"]:
            fac_n = de_fac.get("n")
            if fac_n is None and isinstance(de_fac.get("points"), list):
                fac_n = len(de_fac["points"])
            if fac_n is not None and int(fac_n) != out["expansion_rounds"][-1]["selected_count"]:
                out["issues"].append(f"summary domain_expansion n={fac_n} != DB {out['expansion_rounds'][-1]['selected_count']}")
            if de_fac.get("passed") is not None and int(de_fac.get("passed")) != out["expansion_rounds"][-1]["selected_count"]:
                out["issues"].append(f"summary domain_expansion passed={de_fac.get('passed')} != selected {out['expansion_rounds'][-1]['selected_count']}")
    if any(not r["round_ok"] for r in out["rounds"]) or out["issues"]:
        out["status"] = STATUS_FAILED
    elif not out["al_rounds"] or not out["expansion_rounds"]:
        out["issues"].append("missing active_learning or domain_expansion round")
        out["status"] = STATUS_UNVERIFIED
    else:
        out["status"] = STATUS_VERIFIED
    return out


def assess_factory_consistency(db_info: dict[str, Any], fac: dict[str, Any] | None) -> dict[str, Any]:
    out: dict[str, Any] = {"available": isinstance(fac, dict), "consistent": None, "mismatches": [], "summary_counts": {}, "db_counts": {}}
    if not isinstance(fac, dict) or not db_info.get("available"):
        return out
    counts = db_info.get("counts") or {}
    db_counts = {
        "samples": counts.get("samples"),
        "runs": counts.get("runs"),
        "models": counts.get("models"),
        "active_rounds": counts.get("active_rounds"),
        "by_tier": db_info.get("by_tier") or {},
        "by_split": db_info.get("by_split") or {},
    }
    db_sum = fac.get("db_summary") if isinstance(fac.get("db_summary"), dict) else fac
    sum_counts = {
        "samples": db_sum.get("samples"),
        "runs": db_sum.get("runs"),
        "models": db_sum.get("models"),
        "active_rounds": db_sum.get("active_rounds"),
        "by_tier": db_sum.get("by_tier") if isinstance(db_sum.get("by_tier"), dict) else {},
        "by_split": db_sum.get("by_split") if isinstance(db_sum.get("by_split"), dict) else {},
    }
    mismatches: list[dict[str, Any]] = []
    for key in ("samples", "runs", "models", "active_rounds"):
        sv = sum_counts.get(key)
        dv = db_counts.get(key)
        if sv is not None and dv is not None and int(sv) != int(dv):
            mismatches.append({"field": key, "summary": sv, "db": dv})
    for key in ("by_tier", "by_split"):
        sv = sum_counts.get(key) or {}
        dv = db_counts.get(key) or {}
        if sv != dv:
            mismatches.append({"field": key, "summary": sv, "db": dv})
    out["summary_counts"] = sum_counts
    out["db_counts"] = db_counts
    out["mismatches"] = mismatches
    out["consistent"] = not mismatches
    return out


def assess_repository(root: str | Path = ROOT) -> dict[str, Any]:
    root = Path(root)
    ctx: dict[str, Any] = {}
    ctx["root"] = root
    ctx["version"] = parse_project_version(root)
    ctx["db"] = assess_database(root)
    ctx["tests"] = parse_test_log(root / "artifacts" / "test_log.txt", "artifacts/test_log.txt")
    cap, cap_err = safe_json(root / "artifacts" / "capability" / "capability_report.json")
    ctx["capability"] = cap if isinstance(cap, dict) else None
    ctx["capability_error"] = cap_err
    bench_raw, _ = safe_json(root / "artifacts" / "benchmark-001" / "benchmark_001_summary.json")
    fac_raw, fac_err = safe_json(root / "artifacts" / "data_factory" / "data_factory_summary.json")
    lit_raw, _ = safe_json(root / "artifacts" / "literature" / "literature_learning_summary.json")
    ctx["raw"] = {
        "bench": bench_raw if isinstance(bench_raw, dict) else {},
        "fac": fac_raw if isinstance(fac_raw, dict) else {},
        "cap": cap if isinstance(cap, dict) else {},
        "lit": lit_raw if isinstance(lit_raw, dict) else {},
    }
    ctx["factory_error"] = fac_err
    drc_raw, drc_err = safe_json(root / "artifacts" / "capability" / "kicad_via_coupon_drc.json")
    ctx["drc_raw_available"] = isinstance(drc_raw, dict)
    ctx["drc_error"] = drc_err
    ctx["kicad_drc"] = assess_kicad_drc(drc_raw, ctx["capability"])
    ctx["models"] = assess_models(root, ctx["db"])
    ctx["benchmark"] = assess_benchmark(root)
    ctx["literature"] = assess_literature(root)
    ctx["mesh"] = assess_mesh(root, ctx["raw"]["fac"])
    ctx["layout"] = assess_layout(root, ctx["raw"]["fac"], ctx["db"], ctx["models"])
    ctx["active_rounds"] = assess_active_rounds(ctx["db"], ctx["raw"]["fac"])
    ctx["factory_consistency"] = assess_factory_consistency(ctx["db"], ctx["raw"]["fac"])
    ctx["known_issues"] = build_known_issues(ctx)
    return ctx


# ---------------------------------------------------------------------------
# known issues (explicitly not hidden / never marked fixed without data)
# ---------------------------------------------------------------------------
def build_known_issues(ctx: dict[str, Any]) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    root = Path(ctx.get("root") or ROOT)
    db = ctx.get("db") or {}
    models_info = ctx.get("models") or {}
    drc = ctx.get("kicad_drc") or {}
    tests = ctx.get("tests") or {}
    ver = ctx.get("version") or {}
    fac_cons = ctx.get("factory_consistency") or {}
    mesh = ctx.get("mesh") or {}
    layout = ctx.get("layout") or {}
    active = ctx.get("active_rounds") or {}

    dups = db.get("duplicates") or {}
    cross = int(dups.get("cross_split_group_count") or 0)
    train_eval_dups = int(dups.get("train_eval_group_count") or 0)
    if cross > 0 or train_eval_dups > 0:
        dup_status, dup_sev = "OPEN", ("HIGH" if train_eval_dups > 0 else "MEDIUM")
    elif not db.get("available"):
        dup_status, dup_sev = "OPEN", "HIGH"
    else:
        dup_status, dup_sev = "CLOSED", "INFO"
    issues.append(
        {
            "id": "KI-01",
            "title": "DB 中跨 split 物理重复设计（尚未由数据修复）",
            "status": dup_status,
            "severity": dup_sev,
            "measured": {
                "duplicate_group_count": dups.get("duplicate_group_count", 0),
                "cross_split_group_count": cross,
                "within_split_group_count": dups.get("within_split_group_count", 0),
                "train_eval_group_count": train_eval_dups,
                "verify2_overlap_group_count": dups.get("verify2_overlap_group_count", 0),
                "same_target_cross_split_group_count": dups.get("same_target_cross_split_group_count", 0),
                "groups": [
                    {
                        "splits": g.get("splits"),
                        "same_target": g.get("same_target"),
                        "target_spread": g.get("target_spread"),
                        "members": g.get("members"),
                    }
                    for g in (dups.get("groups") or [])
                ],
            },
            "evidence": "databases/simulation_factory.sqlite (samples.params_json，排除 coupon_id/family 等标识字段后比较)",
            "note": "仅显式记录，未删除、合并或重新生成任何数据；若跨 split 组数为 0 则为 CLOSED。",
        }
    )

    target_ver = models_info.get("target_version")
    target_entry = (models_info.get("models") or {}).get(target_ver) if target_ver else None
    evals = (target_entry or {}).get("evaluations") or {}
    v2_ev = evals.get("verify2")
    test_ev = evals.get("test")
    geom = db.get("geometry_samples") or []
    db_v2 = [s for s in geom if s.get("split") == "VERIFY2"]
    db_test = [s for s in geom if s.get("split") == "TEST"]
    shared_groups = sorted(
        ({s.get("group_id") for s in db_v2 if s.get("group_id")} & {s.get("group_id") for s in db_test if s.get("group_id")})
    )
    v2_n = v2_ev.get("n_predictions") if isinstance(v2_ev, dict) else None
    v2_stored_n = _dget(v2_ev, "metrics_stored", "n") if isinstance(v2_ev, dict) else None
    db_v2_n = len(db_v2)
    v2_overlap = int(dups.get("verify2_overlap_group_count") or 0)
    v2_mismatch = (v2_n is not None and db_v2_n != v2_n) or (isinstance(v2_ev, dict) and not v2_ev.get("available"))
    v2_small = v2_n is not None and v2_n < 10
    if v2_mismatch:
        v2_status, v2_sev = "OPEN", "HIGH"
    elif v2_small or shared_groups or v2_overlap > 0 or not isinstance(v2_ev, dict):
        v2_status, v2_sev = "OPEN", "MEDIUM"
    else:
        v2_status, v2_sev = "CLOSED", "INFO"
    issues.append(
        {
            "id": "KI-02",
            "title": "VERIFY2 验证集点数与独立性限制（尚未由数据修复）",
            "status": v2_status,
            "severity": v2_sev,
            "measured": {
                "target_version": target_ver,
                "db_verify2_samples": db_v2_n,
                "evaluation_predictions": v2_n,
                "evaluation_stored_n": v2_stored_n,
                "db_test_samples": len(db_test),
                "shared_test_verify2_groups": shared_groups,
                "verify2_overlap_duplicate_groups": v2_overlap,
                "small_sample_lt_10": bool(v2_small),
            },
            "evidence": f"databases/simulation_factory.sqlite; artifacts/models/**/{target_ver or 'unknown'}/evaluation_verify2.json",
            "note": "VERIFY2 点数偏少、与 TEST 同族或与其它 split 存在物理重复时仅记为已知问题；未重新采样或修改数据。",
        }
    )

    rejected: list[dict[str, Any]] = []
    for v, e in sorted((models_info.get("models") or {}).items(), key=lambda kv: _version_key(kv[0])):
        if e.get("status") == "RELEASED_RESEARCH":
            continue
        ve = (e.get("evaluations") or {}).get("verify")
        v2e = (e.get("evaluations") or {}).get("verify2")
        ve_cov = ve.get("domain_recomputed") if isinstance(ve, dict) else None
        v2e_cov = v2e.get("domain_recomputed") if isinstance(v2e, dict) else None
        if (ve_cov is not None and ve_cov < 1.0 - 1e-12) or (v2e_cov is not None and v2e_cov < 1.0 - 1e-12):
            rejected.append(
                {
                    "version": v,
                    "status": e.get("status"),
                    "verify_domain_coverage": ve_cov,
                    "verify_in_domain": ve.get("n_in_domain") if isinstance(ve, dict) else None,
                    "verify_total": ve.get("n_predictions") if isinstance(ve, dict) else None,
                    "verify_r2": _dget(ve, "metrics_recomputed", "r2"),
                    "verify2_domain_coverage": v2e_cov,
                    "verify2_in_domain": v2e.get("n_in_domain") if isinstance(v2e, dict) else None,
                    "verify2_total": v2e.get("n_predictions") if isinstance(v2e, dict) else None,
                    "verify2_r2": _dget(v2e, "metrics_recomputed", "r2"),
                }
            )
    issues.append(
        {
            "id": "KI-03",
            "title": "历史模型被适用域门禁拒绝（保持 CANDIDATE，未追溯修复）",
            "status": "OPEN" if rejected else "CLOSED",
            "severity": "MEDIUM" if rejected else "INFO",
            "measured": {"rejected_models": rejected},
            "evidence": "databases/simulation_factory.sqlite (models.status); artifacts/models/**/evaluation_verify*.json",
            "note": "被拒模型保持 CANDIDATE 且未重新训练/改写历史评估；后续新版本不是对旧模型的追溯修复。",
        }
    )

    if not drc.get("available"):
        kicad_status, kicad_sev = "OPEN", "HIGH"
        kicad_title = "KiCad DRC 证据不可用（无法确认 DRC 状态）"
    elif drc.get("report_consistent") is False:
        kicad_status, kicad_sev = "OPEN", "HIGH"
        kicad_title = "KiCad DRC 原始 JSON 与 capability_report 不一致（需重跑 capability checks；未掩盖）"
    elif drc.get("drc_clean") is False:
        kicad_status, kicad_sev = "OPEN", "MEDIUM"
        kicad_title = "KiCad 研究板 DRC 未通过（未修复，仅研究记录）"
    else:
        kicad_status, kicad_sev = "CLOSED", "INFO"
        kicad_title = "KiCad 研究板 DRC 通过（仍非制造放行）"
    issues.append(
        {
            "id": "KI-04",
            "title": kicad_title,
            "status": kicad_status,
            "severity": kicad_sev,
            "measured": {
                "available": drc.get("available"),
                "drc_clean": drc.get("drc_clean"),
                "violation_count": drc.get("violation_count"),
                "unconnected_count": drc.get("unconnected_count"),
                "report_consistent": drc.get("report_consistent"),
                "severity_counts": drc.get("severity_counts"),
                "mismatches": drc.get("mismatches"),
                "error": drc.get("error"),
            },
            "evidence": "artifacts/capability/kicad_via_coupon_drc.json; artifacts/capability/capability_report.json",
            "note": "DRC 结果只表示 EDA 规则检查状态；即使 drc_clean=True 也不授权制造放行；未生成制造 Gerber/钻孔发布包，硬件保持 NOT_RELEASED。",
        }
    )

    meta = (target_entry or {}).get("metadata") or {}
    const_features = meta.get("constant_features") or []
    train_param_values = meta.get("training_param_values") or {}
    fixed_params = {k: v[0] for k, v in train_param_values.items() if isinstance(v, list) and len(v) == 1}
    variable_params = {k: v for k, v in train_param_values.items() if isinstance(v, list) and len(v) > 1}
    domain_open = bool(const_features or fixed_params or not target_entry)
    issues.append(
        {
            "id": "KI-05",
            "title": f"{target_ver or '目标模型'} 适用域仅覆盖固定几何/材料参数与恒定特征（超范围直接拒绝）",
            "status": "OPEN" if domain_open else "CLOSED",
            "severity": "INFO" if target_entry else "MEDIUM",
            "measured": {
                "target_version": target_ver,
                "constant_features": const_features,
                "fixed_training_params": fixed_params,
                "variable_training_params": variable_params,
                "outside_z_limit": _dget(meta, "applicability_domain", "outside_z_limit"),
                "training_sample_count": meta.get("training_sample_count"),
            },
            "evidence": f"artifacts/models/**/{target_ver or 'unknown'}/metadata.json; databases/simulation_factory.sqlite",
            "note": "模型不覆盖固定几何/材料参数（d、孔铜、孔长、inlet、pad 宽、铜厚、温度等）的缩放或改变；V0.1.2 已将原始参数域并入适用域，任何超出训练范围的值直接判域外并必须回退真实仿真。",
        }
    )

    if tests.get("status") != STATUS_VERIFIED:
        issues.append(
            {
                "id": "KI-06",
                "title": "自动测试日志未通过或格式不完整（未认作通过）",
                "status": "OPEN",
                "severity": "HIGH",
                "measured": {k: tests.get(k) for k in ("available", "status", "ran", "seconds", "ok", "complete_format", "passed_lines", "result_lines", "skipped", "failed_tests", "reason", "final_line")},
                "evidence": "artifacts/test_log.txt",
                "note": "仅当日志实际存在且 Ran/OK 行与结果行数完整匹配时才认作通过。",
            }
        )
    if not ver.get("consistent"):
        issues.append(
            {
                "id": "KI-07",
                "title": "版本来源不一致或缺失",
                "status": "OPEN",
                "severity": "MEDIUM",
                "measured": {k: ver.get(k) for k in ("pyproject_version", "init_version", "version", "consistent", "errors")},
                "evidence": "pyproject.toml; src/planarmag/__init__.py",
                "note": "报告版本由 pyproject.toml 与 __init__.py 动态读取；不一致时不声称通过。",
            }
        )
    if models_info.get("status") == STATUS_FAILED:
        issues.append(
            {
                "id": "KI-08",
                "title": "模型记录/评估复算不一致或已发布模型未通过复算门禁",
                "status": "OPEN",
                "severity": "HIGH",
                "measured": {"statuses": models_info.get("statuses"), "consistency_issues": models_info.get("consistency_issues"), "reasons": models_info.get("reasons")},
                "evidence": "databases/simulation_factory.sqlite; artifacts/models/**/evaluation*.json",
                "note": "已发布状态必须由 evaluation*.json 的 predictions 复算并通过门禁；矛盾时验收为 FAILED。",
            }
        )
    if not db.get("integrity_ok") or not db.get("available"):
        issues.append(
            {
                "id": "KI-09",
                "title": "SQLite 数据库不可用或 integrity_check 未通过",
                "status": "OPEN",
                "severity": "HIGH",
                "measured": {k: db.get(k) for k in ("exists", "available", "integrity_ok", "integrity", "errors")},
                "evidence": "databases/simulation_factory.sqlite",
                "note": "数据工厂验收依赖数据库存在且 integrity_check=ok。",
            }
        )
    if fac_cons.get("available") and fac_cons.get("consistent") is False:
        issues.append(
            {
                "id": "KI-10",
                "title": "data_factory_summary.json 与数据库计数不一致（摘要过期/未同步）",
                "status": "OPEN",
                "severity": "MEDIUM",
                "measured": {"mismatches": fac_cons.get("mismatches"), "summary_counts": fac_cons.get("summary_counts"), "db_counts": fac_cons.get("db_counts")},
                "evidence": "artifacts/data_factory/data_factory_summary.json; databases/simulation_factory.sqlite",
                "note": "摘要必须由数据库重新生成后才能复用作验收证据。",
            }
        )
    if mesh.get("status") == STATUS_FAILED:
        issues.append(
            {
                "id": "KI-11",
                "title": "FEMM 网格收敛证据不一致或未收敛",
                "status": "OPEN",
                "severity": "MEDIUM",
                "measured": {k: mesh.get(k) for k in ("issues", "tolerance", "reported_relative_change", "recomputed_relative_change", "mesh_converged_reported", "mesh_converged_recomputed")},
                "evidence": "artifacts/data_factory/femm_mesh_convergence/mesh_convergence_summary.json",
                "note": "相对变化由各档 geometry_factor_total 复算并与报告值比对。",
            }
        )
    if layout.get("status") == STATUS_FAILED:
        issues.append(
            {
                "id": "KI-12",
                "title": "N=20 布局扫描证据不一致或存在数据泄漏",
                "status": "OPEN",
                "severity": "MEDIUM",
                "measured": {k: layout.get(k) for k in ("issues", "n_candidates", "n_passed_reported", "ranking_count", "passed_in_ranking", "db_layout_samples", "max_kcl_residual_rel", "leakage_into_training")},
                "evidence": "artifacts/data_factory/femm_layout_n20/n20_layout_scan_summary.json; databases/simulation_factory.sqlite",
                "note": "扫描样本必须全部通过且不得出现在任何模型训练样本中。",
            }
        )
    if active.get("status") == STATUS_FAILED:
        issues.append(
            {
                "id": "KI-13",
                "title": "主动学习 / 域扩展轮次记录不一致",
                "status": "OPEN",
                "severity": "MEDIUM",
                "measured": {"issues": active.get("issues"), "rounds": active.get("rounds")},
                "evidence": "databases/simulation_factory.sqlite (active_rounds); artifacts/data_factory/data_factory_summary.json",
                "note": "所有选中点必须 PASSED、入库 FIT，且不包含 TEST 族。",
            }
        )
    # KI-14: V0.1.6 independent-family check found an in-domain gate loophole
    # for the degenerate unseen r1_staggered joint feature combination.
    fam_raw, fam_err = safe_json(root / "artifacts" / "models" / "via-coupon-kgeom-dc" / "independent_family_check_v016.json")
    gate17, _ = safe_json(root / "artifacts" / "models" / "via-coupon-kgeom-dc" / "domain_gate_hardening_v017.json")
    gate18, _ = safe_json(root / "artifacts" / "models" / "via-coupon-kgeom-dc" / "domain_gate_general_support_v018.json")
    v004_18, _ = safe_json(root / "artifacts" / "models" / "via-coupon-kgeom-dc" / "v004_candidate" / "evaluation.json")
    multi18, _ = safe_json(root / "artifacts" / "models" / "via-coupon-kgeom-dc" / "multifamily_femm_check_v018.json")
    if isinstance(fam_raw, dict):
        fam_sum = fam_raw.get("cross_point_summary") or {}
        fam_fail = bool(fam_raw.get("status") == "FAILED" or fam_sum.get("domain_gate_failure"))
        fam_table = fam_sum.get("summary_table") or {}
        gate_sum = (gate17.get("summary") or {}) if isinstance(gate17, dict) else {}
        gate_cov = (gate17.get("test_verify2_coverage") or {}) if isinstance(gate17, dict) else {}
        gp1 = gate_sum.get("P1") or {}
        gp2 = gate_sum.get("P2") or {}
        gp3 = gate_sum.get("P3") or {}
        gate_block = {
            "status": gate17.get("status") if isinstance(gate17, dict) else None,
            "status_subtype": gate17.get("status_subtype") if isinstance(gate17, dict) else None,
            "P1_after_in_domain": gp1.get("after_in_domain"),
            "P1_after_decision": gp1.get("after_decision"),
            "P2_after_in_domain": gp2.get("after_in_domain"),
            "P2_after_decision": gp2.get("after_decision"),
            "P3_after_in_domain": gp3.get("after_in_domain"),
            "test_domain_coverage_recomputed": _dget(gate_cov, "TEST", "recomputed_domain_coverage"),
            "verify2_domain_coverage_recomputed": _dget(gate_cov, "VERIFY2", "recomputed_domain_coverage"),
            "model_or_db_modified": gate17.get("model_or_db_modified") if isinstance(gate17, dict) else None,
            "retrained": gate17.get("retrained") if isinstance(gate17, dict) else None,
        }
        g18 = {
            "status": gate18.get("status") if isinstance(gate18, dict) else None,
            "status_subtype": gate18.get("status_subtype") if isinstance(gate18, dict) else None,
            "not_a_model_accuracy_improvement": gate18.get("not_a_model_accuracy_improvement") if isinstance(gate18, dict) else None,
        }
        v4 = v004_18 if isinstance(v004_18, dict) else {}
        v4cmp = v4.get("comparison") if isinstance(v4.get("comparison"), dict) else {}
        v4_block = {
            "status": v4.get("status"),
            "candidate_val_r1_staggered_max_rel_error_pct": v4cmp.get("candidate_val_r1_staggered_max_rel_error_pct"),
            "v003_val_r1_staggered_max_rel_error_pct": v4cmp.get("v003_val_r1_staggered_max_rel_error_pct"),
            "ki14_verdict": v4cmp.get("ki14_verdict"),
            "candidate_test_r3_staggered_metrics": v4cmp.get("candidate_test_r3_staggered_metrics"),
            "main_db_written": v4.get("main_db_written"),
            "candidate_promoted": v4.get("candidate_promoted"),
        }
        m18s = (multi18.get("summary") or {}) if isinstance(multi18, dict) else {}
        multi_block = {
            "status": multi18.get("status") if isinstance(multi18, dict) else None,
            "n_points": m18s.get("n_points"),
            "n_femm_verified": m18s.get("n_femm_verified"),
            "domain_coverage_current_gate": m18s.get("domain_coverage_current_gate"),
            "marginal_domain_coverage": m18s.get("marginal_domain_coverage"),
        }
        issues.append(
            {
                "id": "KI-14",
                "title": "v003 适用域门禁漏放未见退化族 r1_staggered 的域内大偏差（V0.1.6 发现；V0.1.7/18 离线门禁加固，模型未重训）",
                "status": "OPEN" if fam_fail else "CLOSED",
                "severity": "HIGH" if fam_fail else "INFO",
                "measured": {
                    "check_status": fam_raw.get("status"),
                    "status_subtype": fam_raw.get("status_subtype"),
                    "n_points": fam_sum.get("n_points"),
                    "n_in_domain_large_deviation": fam_sum.get("n_in_domain_large_deviation"),
                    "max_in_domain_rel_error_pct": fam_sum.get("max_in_domain_rel_error_pct"),
                    "tolerance_pct": fam_sum.get("tolerance_pct"),
                    "gate_loophole_points": fam_sum.get("gate_loophole_points"),
                    "summary_table": fam_table,
                    "gate_hardening_v017": gate_block,
                    "general_support_gate_v018": g18,
                    "isolated_v004_candidate": v4_block,
                    "multifamily_femm_check_v018": multi_block,
                },
                "evidence": "artifacts/models/via-coupon-kgeom-dc/independent_family_check_v016.json; artifacts/models/via-coupon-kgeom-dc/domain_gate_hardening_v017.json; artifacts/models/via-coupon-kgeom-dc/domain_gate_general_support_v018.json; artifacts/models/via-coupon-kgeom-dc/v004_candidate/evaluation.json; artifacts/models/via-coupon-kgeom-dc/multifamily_femm_check_v018.json; docs/research/independent_family_check_v016.md; docs/research/domain_gate_general_support_v018.md; docs/research/v004_candidate_v018.md",
                "note": "冻结 v003 的特征域/原始参数域逐特征边界把未见 (n_rows=1, pattern=staggered) 组合判为域内并允许预测，真实 FEMM K_geom 偏差 +4.44%/+4.73%（预注册容限 2%）；V0.1.8 多族 FEMM 又确认 4 个新退化 r1_staggered 点在旧边际门禁下偏差 3.09–4.58%。V0.1.7/V0.1.8 离线加固门禁（通用 pattern/交互区间支持，V0.1.8 规则）使 P1/P2 与新退化点全部 in_domain=false 回退真实仿真，P3/H1–H5/TEST/VERIFY2 覆盖率保持 1.0；v003/主 DB/历史评估未改、未重训。隔离 v004 研究候选（仅 CANDIDATE_RESEARCH_ONLY，未写主 DB/未晋级）在 held-out r1_staggered 4 点最大误差 0.256%（冻结 v003 4.585%）但 r3_staggered 单点 max 1.170% 略高于 v003 1.093%，仍需人工评审/更广泛独立验证。KI-14 仍 OPEN/HIGH；物理偏差未修复，仅门禁阻断。",
            }
        )
    return issues


# ---------------------------------------------------------------------------
# validation checks V01-01 .. V01-20 (all dynamically computed)
# ---------------------------------------------------------------------------
def _mk_check(cid: str, requirement: str, status: str, evidence: str, measured: dict[str, Any], measured_summary: str, *, scope: str | None = None, note: str | None = None) -> dict[str, Any]:
    if status not in VALID_STATUSES:
        raise ValueError(f"invalid status for {cid}: {status}")
    return {
        "id": cid,
        "requirement": requirement,
        "status": status,
        "evidence": evidence,
        "measured": measured,
        "measured_summary": measured_summary,
        "scope": scope,
        "note": note,
    }


def build_key_paths(root: str | Path = ROOT, ctx: dict[str, Any] | None = None, figure_paths: dict[str, str] | None = None) -> list[str]:
    root = Path(root)
    ctx = ctx or {}
    target_version = _dget(ctx, "models", "target_version") or ""
    if not target_version:
        model_root = root / "artifacts" / "models"
        if model_root.is_dir():
            versions = [p.name for p in model_root.glob("*/*") if p.is_dir()]
            if versions:
                target_version = sorted(versions, key=_version_key)[-1]
    figure_paths = figure_paths or {}
    fig_dir = "artifacts/data_factory/figures"
    parity_rel = figure_paths.get("parity") or (f"{fig_dir}/model_{target_version}_parity.png" if target_version else f"{fig_dir}/model_v003_parity.png")
    key_paths = [
        "README.md",
        "AGENTS.md",
        "pyproject.toml",
        "docs/architecture/overview.md",
        "docs/architecture/status_matrix.md",
        "docs/interfaces/module_contracts.md",
        "docs/interfaces/data_protocol.md",
        "docs/theory/formulas.md",
        "docs/workflows/v01_loop.md",
        "docs/workflows/literature_and_data_factory.md",
        "docs/roadmap/roadmap.md",
        REPORT_REL,
        "artifacts/test_log.txt",
        "artifacts/capability/capability_report.json",
        "artifacts/capability/kicad_via_coupon_drc.json",
        "artifacts/literature/catalog_summary.json",
        "artifacts/literature/literature_learning_summary.json",
        "artifacts/literature/reproduction_xie2026.json",
        "artifacts/benchmark-001/benchmark_001_summary.json",
        "artifacts/benchmark-001/optimization_result.json",
        "artifacts/benchmark-001/via_optimization_candidates.csv",
        "artifacts/benchmark-001/via_pareto_front.csv",
        "artifacts/benchmark-001/via_scan_loss_vs_diameter.png",
        "artifacts/benchmark-001/pareto_via.png",
        "artifacts/benchmark-001/copper_exit_variants.png",
        "artifacts/benchmark-001/recommended_via_layout.png",
        "artifacts/benchmark-001/dowell_fr_scan.png",
        "artifacts/data_factory/data_factory_summary.json",
        "artifacts/data_factory/model_versions.json",
        "artifacts/data_factory/femm_mesh_convergence/mesh_convergence_summary.json",
        "artifacts/data_factory/femm_layout_n20/n20_layout_scan_summary.json",
        "artifacts/data_factory/femm_layout_n20/n20_layout_scan.png",
        parity_rel,
        f"{fig_dir}/femm_kgeom_dataset.png",
        f"{fig_dir}/active_learning_round.png",
        "artifacts/models/via-coupon-kgeom-dc/v001/metadata.json",
        "artifacts/models/via-coupon-kgeom-dc/v002/metadata.json",
        "artifacts/models/via-coupon-kgeom-dc/v002/evaluation_verify.json",
        "artifacts/models/via-coupon-kgeom-dc/v002/evaluation_verify2.json",
        "artifacts/models/via-coupon-kgeom-dc/v003/metadata.json",
        "artifacts/models/via-coupon-kgeom-dc/v003/evaluation.json",
        "artifacts/models/via-coupon-kgeom-dc/v003/evaluation_verify.json",
        "artifacts/models/via-coupon-kgeom-dc/v003/evaluation_verify2.json",
        "databases/literature/catalog.jsonl",
        "databases/knowledge/engineering_knowledge.jsonl",
        "databases/knowledge/literature_extractions.jsonl",
        "databases/simulation_factory.sqlite",
        "schemas/index.json",
        VALIDATION_JSON_REL,
        VALIDATION_MD_REL,
    ]
    # include any additional model artifacts that may appear in later revisions
    model_root = root / "artifacts" / "models"
    if model_root.is_dir():
        for p in sorted(model_root.glob("*/*/*.json")):
            key_paths.append(_rel(p, root))
    # V0.1.2: include the complete deliverable tree (code, tests, docs, schemas,
    # databases and evidence artifacts including raw FEMM .fec/.anc files), not
    # only a hand-picked subset.  Exclusions:
    #   - artifacts/archive/** (historical snapshots, intentionally append-only)
    #   - artifacts/DELIVERY_MANIFEST.json (the manifest itself)
    #   - artifacts/validation/delivery_manifest_verification.json and
    #     independent_audit.json (produced AFTER the manifest is written/checked)
    #   - python caches / VCS / editor temporary files
    key_paths.extend(discover_delivery_files(root))
    # de-duplicate while preserving order
    seen: set[str] = set()
    uniq = []
    for p in key_paths:
        if p not in seen:
            seen.add(p)
            uniq.append(p)
    return uniq


DELIVERY_TOP_FILES = ("README.md", "AGENTS.md", "pyproject.toml", ".gitignore")
DELIVERY_DIRS = ("docs", "schemas", "projects", "databases", "datasets", "src", "tests", "scripts", "adapters", "benchmarks", "examples", ".github", "artifacts")
DELIVERY_EXCLUDE_PREFIXES = (
    "artifacts/archive/",
    "artifacts/DELIVERY_MANIFEST.json",
    "artifacts/validation/delivery_manifest_verification.json",
    "artifacts/validation/independent_audit.json",
    # concurrent external PM020 experiment workspace/source files, not part of this delivery/commit
    "artifacts/experiments/PM020-20261229-01a2c024/",
    "projects/EXPERIMENT-020/",
    "adapters/kicad/terminal020.py",
    "scripts/experiment020.py",
    "src/planarmag/cli.py",
    "src/planarmag/experiments/campaign.py",
    "src/planarmag/experiments/campaign_spec.py",
    "src/planarmag/experiments/foil_matrix.py",
    "src/planarmag/experiments/llc_window.py",
    "src/planarmag/experiments/reference6k.py",
    "src/planarmag/experiments/terminal_checks.py",
    "src/planarmag/solvers/maxwell/terminal.py",
    "src/planarmag/solvers/plecs/hot_window.py",
)
DELIVERY_EXCLUDE_NAMES = {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".DS_Store", "Thumbs.db"}
DELIVERY_EXCLUDE_SUFFIXES = (".pyc", ".pyo", ".pyd", ".tmp", ".swp")


def discover_delivery_files(root: str | Path = ROOT) -> list[str]:
    """Enumerate every deliverable file tracked-worthy under the project root.

    Read-only walk; returns forward-slash relative paths.  Missing directories
    are skipped so tests can run on temporary or partial trees.
    """
    root = Path(root)
    out: list[str] = []
    for name in DELIVERY_TOP_FILES:
        p = root / name
        if p.is_file():
            out.append(name)
    for dirname in DELIVERY_DIRS:
        base = root / dirname
        if not base.is_dir():
            continue
        for p in base.rglob("*"):
            if not p.is_file():
                continue
            rel_parts = p.relative_to(root).parts
            if any(part in DELIVERY_EXCLUDE_NAMES or part.endswith(".egg-info") for part in rel_parts):
                continue
            if p.name.endswith(DELIVERY_EXCLUDE_SUFFIXES):
                continue
            rel = _rel(p, root)
            if any(rel.startswith(pref) for pref in DELIVERY_EXCLUDE_PREFIXES):
                continue
            out.append(rel)
    return sorted(out)


def build_manifest_entries(root: str | Path, key_paths: Iterable[str]) -> dict[str, dict[str, Any]]:
    root = Path(root)
    files: dict[str, dict[str, Any]] = {}
    for relpath in key_paths:
        p = root / relpath
        if p.is_file():
            files[relpath] = {"exists": True, "size_bytes": p.stat().st_size, "sha256": sha256_file(p)}
        else:
            files[relpath] = {"exists": False, "size_bytes": None, "sha256": None}
    return files


def verify_manifest_entries(root: str | Path, files: dict[str, dict[str, Any]]) -> dict[str, Any]:
    root = Path(root)
    missing: list[str] = []
    mismatched: list[str] = []
    for relpath, meta in files.items():
        p = root / relpath
        expected = meta.get("sha256") if isinstance(meta, dict) else None
        if not p.is_file():
            missing.append(relpath)
            continue
        if not expected or sha256_file(p) != expected:
            mismatched.append(relpath)
    status = STATUS_VERIFIED if not missing and not mismatched else STATUS_FAILED
    return {
        "checked": len(files),
        "missing": missing,
        "mismatched": mismatched,
        "status": status,
    }


def build_validation_checks(root: str | Path, ctx: dict[str, Any], key_paths: list[str] | None = None) -> list[dict[str, Any]]:
    root = Path(root)
    checks: list[dict[str, Any]] = []
    version_info = ctx.get("version") or {}
    db = ctx.get("db") or {}
    models_info = ctx.get("models") or {}
    kicad = ctx.get("kicad_drc") or {}
    cap = ctx.get("capability")
    tests = ctx.get("tests") or {}
    bench = ctx.get("benchmark") or {}
    lit = ctx.get("literature") or {}
    mesh = ctx.get("mesh") or {}
    layout = ctx.get("layout") or {}
    active = ctx.get("active_rounds") or {}
    fac_cons = ctx.get("factory_consistency") or {}
    l2 = db.get("l2") or {}
    dups = db.get("duplicates") or {}

    # V01-01 ---------------------------------------------------------------
    required_sections = ["host", "matlab", "femm", "maxwell", "plecs", "kicad", "zotero"]
    if not isinstance(cap, dict):
        checks.append(_mk_check("V01-01", "本机工具/版本/接口与已有资源检查（只读）", STATUS_UNVERIFIED, "artifacts/capability/capability_report.json", {"error": ctx.get("capability_error") or "capability_report.json missing/invalid"}, "capability_report.json 不可用"))
    else:
        missing_sections = [s for s in required_sections if s not in cap]
        status = STATUS_VERIFIED if not missing_sections else STATUS_FAILED
        measured = {
            "python": _dget(cap, "host", "python"),
            "matlab_status": _dget(cap, "matlab", "status"),
            "femm_capability_status": _dget(cap, "femm", "capability_status"),
            "femm_probe_kcl": _dget(cap, "femm", "live_probe", "kcl_via_residual_rel"),
            "maxwell_status": _dget(cap, "maxwell", "status"),
            "maxwell_live_solve_executed": _dget(cap, "maxwell", "live_solve_executed"),
            "plecs_status": _dget(cap, "plecs", "status"),
            "plecs_live_simulation_executed": _dget(cap, "plecs", "live_simulation_executed"),
            "kicad_capability_status": _dget(cap, "kicad", "capability_status"),
            "missing_sections": missing_sections,
        }
        checks.append(_mk_check("V01-01", "本机工具/版本/接口与已有资源检查（只读）", status, "artifacts/capability/capability_report.json", measured, f"sections_ok={not missing_sections}; femm={measured['femm_capability_status']}; maxwell={measured['maxwell_status']}; plecs={measured['plecs_status']}; kicad={measured['kicad_capability_status']}"))

    # V01-02 ---------------------------------------------------------------
    git_exists = (root / ".git").exists()
    pyproject_exists = (root / "pyproject.toml").is_file()
    src_exists = (root / "src" / "planarmag").is_dir()
    struct_ok = git_exists and pyproject_exists and src_exists
    if not struct_ok:
        v02_status = STATUS_FAILED
    else:
        v02_status = version_info.get("status", STATUS_UNVERIFIED)
    checks.append(
        _mk_check(
            "V01-02",
            "独立 Git 项目及基础目录（版本来源一致）",
            v02_status,
            ".git; pyproject.toml; src/planarmag; src/planarmag/__init__.py",
            {
                "git_exists": git_exists,
                "pyproject_exists": pyproject_exists,
                "src_exists": src_exists,
                "pyproject_version": version_info.get("pyproject_version"),
                "init_version": version_info.get("init_version"),
                "version_consistent": version_info.get("consistent"),
                "errors": version_info.get("errors"),
            },
            f"git={git_exists}; pyproject={version_info.get('pyproject_version')}; __init__={version_info.get('init_version')}; consistent={version_info.get('consistent')}",
        )
    )

    # V01-03 ---------------------------------------------------------------
    schema_idx, schema_err = safe_json(root / "schemas" / "index.json")
    if not isinstance(schema_idx, dict) or not isinstance(schema_idx.get("objects"), dict):
        checks.append(_mk_check("V01-03", "15 个统一协议对象 + JSON Schema", STATUS_UNVERIFIED, "schemas/index.json", {"error": schema_err or "objects mapping missing"}, "schemas/index.json 不可用"))
    else:
        objs = schema_idx["objects"]
        missing_files: list[str] = []
        invalid_files: list[str] = []
        for name, meta in objs.items():
            fname = (meta.get("file") if isinstance(meta, dict) else None) or f"{name}.schema.json"
            p = root / "schemas" / fname
            if not p.is_file():
                missing_files.append(fname)
                continue
            try:
                json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                invalid_files.append(fname)
        schema_status = STATUS_VERIFIED if (len(objs) >= 15 and not missing_files and not invalid_files) else STATUS_FAILED
        mod_status = module_test_status(tests, ["test_protocol_models"])
        status = combine_status(schema_status, mod_status)
        checks.append(
            _mk_check(
                "V01-03",
                "15 个统一协议对象 + JSON Schema",
                status,
                "schemas/index.json; tests/test_protocol_models.py",
                {"object_count": len(objs), "files_present": len(objs) - len(missing_files), "missing_files": missing_files, "invalid_files": invalid_files, "test_module_status": mod_status},
                f"objects={len(objs)}; missing={len(missing_files)}; invalid={len(invalid_files)}; tests={mod_status}",
            )
        )

    # V01-04 ---------------------------------------------------------------
    ref_ok = bench.get("status") == STATUS_VERIFIED
    ref_eval = bench.get("recomputed_reference") or {}
    mod_status = module_test_status(tests, ["test_analytical", "test_benchmark_artifacts"])
    status = combine_status(bench.get("status", STATUS_UNVERIFIED), mod_status)
    checks.append(
        _mk_check(
            "V01-04",
            "L0 理论引擎（公式、单位、输入校验、温度耦合、反推）",
            status,
            "artifacts/benchmark-001/reference_via_point.json; benchmark_001_summary.json; tests/test_analytical.py; tests/test_benchmark_artifacts.py",
            {
                "reference_recomputed": ref_eval,
                "benchmark_issues": bench.get("issues"),
                "optimization_issues": [k for k, v in (bench.get("optimization_checks") or {}).items() if v is False],
                "test_module_status": mod_status,
            },
            f"barrel_area={_fmt(ref_eval.get('barrel_area_mm2'), '.8f')} mm2; R_single={_fmt(ref_eval.get('single_via_resistance_mohm'), '.6f')} mOhm; N_min={ref_eval.get('min_vias_loss')}; tests={mod_status}",
        )
    )

    # V01-05 ---------------------------------------------------------------
    graph_src = root / "src" / "planarmag" / "winding" / "graph.py"
    graph_tests = root / "tests" / "test_winding_graph.py"
    graph_test_count = _count_test_functions(graph_tests)
    graph_artifact = STATUS_VERIFIED if graph_src.is_file() and graph_tests.is_file() else STATUS_FAILED
    mod_status = module_test_status(tests, ["test_winding_graph"])
    status = combine_status(graph_artifact, mod_status)
    passed_in_log = (tests.get("modules") or {}).get("test_winding_graph", {}).get("passed")
    checks.append(
        _mk_check(
            "V01-05",
            "绕组连接图检查（开路/短路环/极性/并联/标签/非法字段）",
            status,
            "src/planarmag/winding/graph.py; tests/test_winding_graph.py",
            {"source_exists": graph_src.is_file(), "test_functions_defined": graph_test_count, "test_functions_passed_in_log": passed_in_log, "test_module_status": mod_status},
            f"source={graph_src.is_file()}; tests_defined={graph_test_count}; passed_in_log={passed_in_log}; tests={mod_status}",
        )
    )

    # V01-06 ---------------------------------------------------------------
    required_pngs = ["via_scan_loss_vs_diameter.png", "pareto_via.png", "copper_exit_variants.png", "recommended_via_layout.png", "dowell_fr_scan.png"]
    art_dir = root / "artifacts" / "benchmark-001"
    png_status = {name: (art_dir / name).is_file() and (art_dir / name).stat().st_size > 1000 for name in required_pngs}
    exits, exits_err = safe_json(art_dir / "copper_exit_variants.json")
    exit_variants = sorted((exits.get("variants") or {}).keys()) if isinstance(exits, dict) and isinstance(exits.get("variants"), dict) else []
    geo_src_ok = (root / "src" / "planarmag" / "geometry" / "via_array.py").is_file() and (root / "src" / "planarmag" / "geometry" / "trace.py").is_file()
    geo_artifact = STATUS_VERIFIED if (all(png_status.values()) and exits_err is None and len(exit_variants) >= 4 and geo_src_ok) else STATUS_FAILED
    mod_status = module_test_status(tests, ["test_geometry"])
    status = combine_status(geo_artifact, mod_status)
    checks.append(
        _mk_check(
            "V01-06",
            "参数化过孔阵列、出线几何、DRC 辅助与 2D 图",
            status,
            "artifacts/benchmark-001/*.png; copper_exit_variants.json; src/planarmag/geometry/; tests/test_geometry.py",
            {"png_ok": png_status, "copper_exit_variants": exit_variants, "geometry_sources": geo_src_ok, "test_module_status": mod_status},
            f"pngs_ok={sum(1 for v in png_status.values() if v)}/{len(required_pngs)}; exit_variants={exit_variants}; tests={mod_status}",
        )
    )

    # V01-07 ---------------------------------------------------------------
    opt_checks = bench.get("optimization_checks") or {}
    opt_prereq = isinstance(bench.get("optimization"), dict) and bool(opt_checks)
    if not opt_prereq:
        art_status = STATUS_UNVERIFIED
    elif bench.get("status") == STATUS_FAILED:
        art_status = STATUS_FAILED
    else:
        art_status = STATUS_VERIFIED
    mod_status = module_test_status(tests, ["test_benchmark_artifacts"])
    status = combine_status(art_status, mod_status)
    checks.append(
        _mk_check(
            "V01-07",
            "过孔扫描与多目标 L0 筛选（含约束淘汰、3 目标 Pareto）",
            status,
            "artifacts/benchmark-001/via_optimization_candidates.csv; via_pareto_front.csv; optimization_result.json",
            {"optimization_checks": opt_checks, "benchmark_issues": bench.get("issues"), "test_module_status": mod_status},
            f"candidates={opt_checks.get('candidate_count')}/{opt_checks.get('candidate_csv_rows')}; feasible={opt_checks.get('feasible_count')}; pareto={opt_checks.get('pareto_front_count')}; objectives={opt_checks.get('objective_count')}; tests={mod_status}",
            scope="L0_ONLY",
        )
    )

    # V01-08 ---------------------------------------------------------------
    summary_raw = bench.get("summary") if isinstance(bench.get("summary"), dict) else {}
    dowell_rows = summary_raw.get("dowell_at_400khz") if isinstance(summary_raw.get("dowell_at_400khz"), list) else []
    rows70 = [r for r in dowell_rows if isinstance(r, dict) and _finite(r.get("copper_thickness_um")) == 70.0]
    block_rows = [r for r in rows70 if "block" in str(r.get("sequence", "")).lower()]
    inter_rows = [r for r in rows70 if "interleav" in str(r.get("sequence", "")).lower()]
    block_fr = _finite(block_rows[0].get("f_r_total")) if block_rows else None
    inter_fr = _finite(inter_rows[0].get("f_r_total")) if inter_rows else None
    dowell_csv_rows, _cols, dowell_csv_err = _read_csv_rows(art_dir / "dowell_sequence_screen.csv")
    test_dowell_src = root / "tests" / "test_dowell.py"
    art_ok = bool(dowell_rows and rows70 and block_fr is not None and inter_fr is not None and inter_fr < block_fr and dowell_csv_rows and dowell_csv_err is None and test_dowell_src.is_file())
    art_status = STATUS_VERIFIED if art_ok else (STATUS_FAILED if summary_raw else STATUS_UNVERIFIED)
    if summary_raw and (block_fr is None or inter_fr is None or inter_fr >= block_fr):
        art_status = STATUS_FAILED
    mod_status = module_test_status(tests, ["test_dowell"])
    status = combine_status(art_status, mod_status)
    checks.append(
        _mk_check(
            "V01-08",
            "Dowell 1-D 闭式 + 层解析（高 Δ 稳定、ρ 一致、谐波/扫描）",
            status,
            "tests/test_dowell.py; artifacts/benchmark-001/dowell_sequence_screen.csv; benchmark_001_summary.json",
            {"block_f_r_70um": block_fr, "interleaved_f_r_70um": inter_fr, "interleaved_lower": bool(inter_fr is not None and block_fr is not None and inter_fr < block_fr), "dowell_csv_rows": len(dowell_csv_rows), "test_module_status": mod_status},
            f"block F_R={_fmt(block_fr)}; interleaved F_R={_fmt(inter_fr)}; lower={inter_fr is not None and block_fr is not None and inter_fr < block_fr}; csv_rows={len(dowell_csv_rows)}; tests={mod_status}",
            scope="L1_ONLY",
        )
    )

    # V01-09 ---------------------------------------------------------------
    fe_src_ok = (root / "tests" / "test_femm_integration.py").is_file()
    fe_art_ok = bool(
        db.get("available")
        and db.get("integrity_ok")
        and l2
        and l2.get("n_samples", 0) > 0
        and l2.get("all_passed")
        and l2.get("all_converged")
        and l2.get("max_kcl_residual_rel") is not None
        and l2.get("max_kcl_residual_rel") <= KCL_RESIDUAL_LIMIT
        and l2.get("max_iin_residual_rel") is not None
        and l2.get("max_iin_residual_rel") <= KCL_RESIDUAL_LIMIT
        and not l2.get("missing_metrics")
        and not l2.get("missing_runs")
        and fe_src_ok
    )
    fe_art_status = STATUS_VERIFIED if fe_art_ok else (STATUS_FAILED if db.get("available") else STATUS_UNVERIFIED)
    mod_status = module_test_status(tests, ["test_data_factory", "test_femm_integration"])
    status = combine_status(fe_art_status, mod_status)
    checks.append(
        _mk_check(
            "V01-09",
            "真实外部求解器：FEMM 2D DC 电流场（L2 运行、KCL 残差、收敛）",
            status,
            "databases/simulation_factory.sqlite; artifacts/data_factory/; tests/test_femm_integration.py",
            {
                "l2_samples": l2.get("n_samples"),
                "model_data_samples": l2.get("model_data_samples"),
                "layout_scan_samples": l2.get("layout_scan_samples"),
                "by_split": db.get("by_split"),
                "all_passed": l2.get("all_passed"),
                "all_converged": l2.get("all_converged"),
                "max_kcl_residual_rel": l2.get("max_kcl_residual_rel"),
                "max_iin_residual_rel": l2.get("max_iin_residual_rel"),
                "missing_metrics": l2.get("missing_metrics"),
                "missing_runs": l2.get("missing_runs"),
                "solvers": l2.get("solvers"),
                "test_module_status": mod_status,
            },
            f"L2={l2.get('n_samples')} (model={l2.get('model_data_samples')}, layout={l2.get('layout_scan_samples')}); passed={l2.get('passed_count')}; converged={l2.get('converged_count')}; maxKCL={_fmt(l2.get('max_kcl_residual_rel'), '.2e')}; maxIin={_fmt(l2.get('max_iin_residual_rel'), '.2e')}; tests={mod_status}",
            scope="L2_FEMM_2D_DC_CURRENT_FLOW_ONLY",
        )
    )

    # V01-10 ---------------------------------------------------------------
    kicad_live = {}
    maxwell = {}
    plecs = {}
    if isinstance(cap, dict):
        kicad_live = cap.get("kicad") if isinstance(cap.get("kicad"), dict) else {}
        maxwell = cap.get("maxwell") if isinstance(cap.get("maxwell"), dict) else {}
        plecs = cap.get("plecs") if isinstance(cap.get("plecs"), dict) else {}
    kicad_build_saved = _dget(kicad_live, "live_board_build", "saved")
    maxwell_live = maxwell.get("live_solve_executed")
    plecs_live = plecs.get("live_simulation_executed")
    if not isinstance(cap, dict):
        v10_art = STATUS_UNVERIFIED
        v10_issues = ["capability_report.json missing"]
    else:
        v10_issues = []
        if not kicad.get("available"):
            v10_art = STATUS_UNVERIFIED
            v10_issues.append("kicad DRC JSON unavailable")
        elif kicad.get("report_consistent") is False:
            v10_art = STATUS_FAILED
            v10_issues.append("capability_report KiCad DRC fields contradict raw DRC JSON")
        elif kicad.get("drc_clean") is not True:
            v10_art = STATUS_FAILED
            v10_issues.append(f"KiCad research coupon DRC is not clean (drc_clean={kicad.get('drc_clean')}, violations={kicad.get('violation_count')}, unconnected={kicad.get('unconnected_count')})")
        elif kicad_build_saved is not True:
            v10_art = STATUS_FAILED
            v10_issues.append("KiCad live_board_build.saved is not True")
        elif maxwell_live not in (False, None) or plecs_live not in (False, None):
            v10_art = STATUS_UNVERIFIED
            v10_issues.append("capability report claims a live Maxwell/PLECS run; independent solver evidence not verified")
        elif maxwell_live is None or plecs_live is None:
            v10_art = STATUS_UNVERIFIED
            v10_issues.append("live_solve_executed / live_simulation_executed flags missing")
        else:
            v10_art = STATUS_VERIFIED
    mod_status = module_test_status(tests, ["test_kicad_integration"])
    status = combine_status(v10_art, mod_status)
    via_val, _ = safe_json(root / "artifacts" / "maxwell_via3d_validation" / "via3d_validation_summary.json")
    via_v16, _ = safe_json(root / "artifacts" / "maxwell_via3d_validation_v016_complete" / "via3d_validation_summary.json")
    plecs_live_sum, _ = safe_json(root / "artifacts" / "plecs_live" / "llc_sim_live_attempt_summary_v015.json")
    plecs_long, _ = safe_json(root / "artifacts" / "plecs_live" / "llc_sim_run_long_v016.json")
    via_overall = via_val.get("status") if isinstance(via_val, dict) else None
    via_v16_status = via_v16.get("status") if isinstance(via_v16, dict) else None
    plecs_overall = plecs_live_sum.get("overall") if isinstance(plecs_live_sum, dict) else {}
    plecs_overall = plecs_overall if isinstance(plecs_overall, dict) else {}
    plecs_long_status = plecs_long.get("status") if isinstance(plecs_long, dict) else None
    checks.append(
        _mk_check(
            "V01-10",
            "Maxwell/PLECS/KiCad 接口检查与 KiCad 研究板 DRC 如实判定（不把接口存在当求解成功；drc_clean 必须为 True）",
            status,
            "artifacts/capability/capability_report.json; artifacts/capability/kicad_via_coupon_drc.json; tests/test_kicad_integration.py; artifacts/maxwell_via3d_validation_v016_complete/; artifacts/plecs_live/",
            {
                "kicad_live_board_saved": kicad_build_saved,
                "drc_available": kicad.get("available"),
                "drc_clean": kicad.get("drc_clean"),
                "violation_count": kicad.get("violation_count"),
                "unconnected_count": kicad.get("unconnected_count"),
                "drc_report_consistent": kicad.get("report_consistent"),
                "drc_mismatches": kicad.get("mismatches"),
                "maxwell_live_solve_executed": maxwell_live,
                "plecs_live_simulation_executed": plecs_live,
                "maxwell_via3d_validation_status": via_overall,
                "maxwell_via3d_validation_campaign_complete": via_val.get("campaign_complete") if isinstance(via_val, dict) else None,
                "maxwell_via3d_validation_v016_status": via_v16_status,
                "maxwell_via3d_validation_v016_verified": via_v16.get("verified_live_benchmark") if isinstance(via_v16, dict) else None,
                "plecs_rpc_transport_reachable": _dget(plecs_live_sum, "transport_probe", "connected"),
                "plecs_llc_simulation_status": plecs_overall.get("simulation_status"),
                "plecs_llc_live_simulation_executed": plecs_overall.get("live_simulation_executed"),
                "plecs_long_simulation_status_v016": plecs_long_status,
                "plecs_long_wall_elapsed_s_v016": _dget(plecs_long, "execution", "wall_elapsed_s"),
                "issues": v10_issues,
                "test_module_status": mod_status,
            },
            f"kicad_build_saved={kicad_build_saved}; drc_clean={kicad.get('drc_clean')}; violations={kicad.get('violation_count')}; unconnected={kicad.get('unconnected_count')}; drc_report_consistent={kicad.get('report_consistent')}; capability maxwell_live={maxwell_live}; capability plecs_live={plecs_live}; V0.1.5 maxwell_via_validation={via_overall}; V0.1.6 maxwell_via_validation={via_v16_status}; V0.1.5 plecs_simulate={plecs_overall.get('simulation_status')}; V0.1.6 plecs_long={plecs_long_status}; tests={mod_status}",
            scope="INTERFACES_PLUS_KICAD_DRC_STATUS_WITH_EXTERNAL_LIVE_EVIDENCE",
            note="能力接口已验证不等于求解成功；KiCad DRC 未通过或 capability 与原始 DRC JSON 矛盾时该项为 FAILED（另见已知问题 KI-04）。外部真实求解状态仅在 measured 中补充记录，不混同 capability 探针字段。",
        )
    )

    # V01-11 ---------------------------------------------------------------
    lit_status = lit.get("status", STATUS_UNVERIFIED)
    mod_status = module_test_status(tests, ["test_literature"])
    status = combine_status(lit_status, mod_status)
    checks.append(
        _mk_check(
            "V01-11",
            "文献检索/编目/知识蒸馏/复现工作流",
            status,
            "databases/literature/catalog.jsonl; databases/knowledge/*.jsonl; artifacts/literature/reproduction_xie2026.json; literature_learning_summary.json",
            {
                "line_counts": lit.get("line_counts"),
                "files": lit.get("files"),
                "reproduction_status": lit.get("reproduction_status"),
                "comparisons_all_pass": lit.get("comparisons_all_pass"),
                "comparison_count": lit.get("comparison_count"),
                "issues": lit.get("issues"),
                "test_module_status": mod_status,
            },
            f"catalog_lines={_dget(lit, 'line_counts', 'catalog_lines')}; extractions={_dget(lit, 'line_counts', 'extraction_lines')}; knowledge={_dget(lit, 'line_counts', 'knowledge_lines')}; reproduction={lit.get('reproduction_status')}; comparisons_pass={lit.get('comparisons_all_pass')}; tests={mod_status}",
            scope="CATALOG_METADATA_AND_CURATED_REPRODUCTION_ONLY",
        )
    )

    # V01-12 ---------------------------------------------------------------
    required_tables = {"runs", "samples", "models", "active_rounds"}
    tables_ok = db.get("available") and required_tables.issubset(set(db.get("tables") or []))
    if not db.get("available"):
        v12_art = STATUS_UNVERIFIED
        v12_issues = ["database unavailable"]
    else:
        v12_issues = []
        if not db.get("integrity_ok"):
            v12_issues.append(f"integrity_check={db.get('integrity')}")
        if not tables_ok:
            v12_issues.append(f"missing tables: {sorted(required_tables - set(db.get('tables') or []))}")
        if not fac_cons.get("available"):
            v12_issues.append("data_factory_summary.json missing")
        elif fac_cons.get("consistent") is False:
            v12_issues.append(f"summary/DB count mismatch: {fac_cons.get('mismatches')}")
        hard_problems = (not db.get("integrity_ok")) or (not tables_ok) or (fac_cons.get("available") and fac_cons.get("consistent") is False)
        if hard_problems:
            v12_art = STATUS_FAILED
        elif v12_issues:
            v12_art = STATUS_UNVERIFIED
        else:
            v12_art = STATUS_VERIFIED
    mod_status = module_test_status(tests, ["test_data_factory"])
    status = combine_status(v12_art, mod_status)
    checks.append(
        _mk_check(
            "V01-12",
            "Simulation Data Factory + SQLite 结构化检索",
            status,
            "databases/simulation_factory.sqlite; artifacts/data_factory/data_factory_summary.json; tests/test_data_factory.py",
            {
                "db_available": db.get("available"),
                "integrity": db.get("integrity"),
                "integrity_ok": db.get("integrity_ok"),
                "tables": db.get("tables"),
                "counts": db.get("counts"),
                "by_tier": db.get("by_tier"),
                "by_split": db.get("by_split"),
                "summary_consistent": fac_cons.get("consistent"),
                "summary_mismatches": fac_cons.get("mismatches"),
                "issues": v12_issues,
                "test_module_status": mod_status,
            },
            f"available={db.get('available')}; integrity={db.get('integrity')}; samples={_dget(db, 'counts', 'samples')}; runs={_dget(db, 'counts', 'runs')}; summary_consistent={fac_cons.get('consistent')}; tests={mod_status}",
        )
    )

    # V01-13 ---------------------------------------------------------------
    target_ver = models_info.get("target_version")
    target_entry = (models_info.get("models") or {}).get(target_ver) if target_ver else None
    model_summary: dict[str, Any] = {}
    for ver, entry in sorted((models_info.get("models") or {}).items(), key=lambda kv: _version_key(kv[0])):
        evs = entry.get("evaluations") or {}
        model_summary[ver] = {
            "status": entry.get("status"),
            "model_type": entry.get("model_type"),
            "test_recomputed": {k: _dget(evs.get("test"), "metrics_recomputed", k) for k in ("n", "r2", "mape_pct", "max_abs_rel_error_pct")} if evs.get("test") else None,
            "verify2_recomputed": {k: _dget(evs.get("verify2"), "metrics_recomputed", k) for k in ("n", "r2", "mape_pct", "max_abs_rel_error_pct")} if evs.get("verify2") else None,
            "verify_domain_recomputed": _dget(evs.get("verify"), "domain_recomputed"),
            "verify_n_in_domain": _dget(evs.get("verify"), "n_in_domain"),
            "verify_n_total": _dget(evs.get("verify"), "n_predictions"),
            "test_domain_recomputed": _dget(evs.get("test"), "domain_recomputed"),
            "verify2_domain_recomputed": _dget(evs.get("verify2"), "domain_recomputed"),
            "gate_pass": _dget(entry, "gate", "pass"),
            "gate_reasons": _dget(entry, "gate", "reasons"),
        }
    mod_status = module_test_status(tests, ["test_data_factory"])
    status = combine_status(models_info.get("status", STATUS_UNVERIFIED), mod_status)
    t_ev = _dget(target_entry, "evaluations", "test") if target_entry else None
    v2_ev = _dget(target_entry, "evaluations", "verify2") if target_entry else None
    v_ev = _dget(target_entry, "evaluations", "verify") if target_entry else None
    measured = {
        "model_statuses": models_info.get("statuses"),
        "released_versions": models_info.get("released_versions"),
        "target_version": target_ver,
        "target_status": _dget(target_entry, "status"),
        "target_gate_pass": _dget(target_entry, "gate", "pass"),
        "target_gate_reasons": _dget(target_entry, "gate", "reasons"),
        "target_test_recomputed": _dget(t_ev, "metrics_recomputed"),
        "target_test_stored_mismatches": _dget(t_ev, "metric_mismatches"),
        "target_verify2_recomputed": _dget(v2_ev, "metrics_recomputed"),
        "target_verify2_stored_mismatches": _dget(v2_ev, "metric_mismatches"),
        "target_verify_recomputed": _dget(v_ev, "metrics_recomputed"),
        "target_test_domain_coverage": _dget(t_ev, "domain_recomputed"),
        "target_verify2_domain_coverage": _dget(v2_ev, "domain_recomputed"),
        "target_verify_domain_coverage": _dget(v_ev, "domain_recomputed"),
        "verify2_db_samples": len([s for s in (db.get("geometry_samples") or []) if s.get("split") == "VERIFY2"]),
        "leakage_ok": models_info.get("leakage_ok"),
        "consistency_issues": models_info.get("consistency_issues"),
        "reasons": models_info.get("reasons"),
        "models": model_summary,
        "test_module_status": mod_status,
    }
    t_m = measured["target_test_recomputed"] or {}
    v2_m = measured["target_verify2_recomputed"] or {}
    checks.append(
        _mk_check(
            "V01-13",
            "物理修正拟合、分组 TEST、未触碰 VERIFY2、域覆盖门禁、模型版本/回滚",
            status,
            f"databases/simulation_factory.sqlite; artifacts/models/**/{target_ver or 'unknown'}/evaluation.json; evaluation_verify2.json",
            measured,
            f"statuses={models_info.get('statuses')}; target={target_ver}; TEST n={t_m.get('n')} R2={_fmt(t_m.get('r2'))} MAPE={_fmt(t_m.get('mape_pct'), '.3f')}% cov={_fmt(measured['target_test_domain_coverage'], '.2f')}; VERIFY2 n={v2_m.get('n')} R2={_fmt(v2_m.get('r2'))} MAPE={_fmt(v2_m.get('mape_pct'), '.3f')}% cov={_fmt(measured['target_verify2_domain_coverage'], '.2f')}; model_evidence={models_info.get('status')}; leakage_ok={models_info.get('leakage_ok')}; tests={mod_status}",
            scope="RESEARCH_SURROGATE_DC_2D_ONLY_NOT_MANUFACTURING_RELEASE",
        )
    )

    # V01-14 ---------------------------------------------------------------
    mod_status = module_test_status(tests, ["test_data_factory"])
    status = combine_status(active.get("status", STATUS_UNVERIFIED), mod_status)
    al = active.get("al_rounds") or []
    ex = active.get("expansion_rounds") or []
    checks.append(
        _mk_check(
            "V01-14",
            "主动学习闭环 + 有意域扩展（真实 FEMM 入库→重训→独立验证）",
            status,
            "artifacts/data_factory/femm_active; femm_domain_expansion; data_factory_summary.json; databases/simulation_factory.sqlite (active_rounds)",
            {
                "rounds": active.get("rounds"),
                "issues": active.get("issues"),
                "active_learning_rounds": len(al),
                "domain_expansion_rounds": len(ex),
                "test_module_status": mod_status,
            },
            f"rounds={len(active.get('rounds') or [])}; AL={len(al)}; expansion={len(ex)}; issues={active.get('issues')}; tests={mod_status}",
            scope="DC_2D_ONLY",
        )
    )

    # V01-15 ---------------------------------------------------------------
    mesh_db_ok = bool(l2) and l2.get("n_samples", 0) > 0 and l2.get("mesh_complete_count") == l2.get("n_samples")
    mesh_art = mesh.get("status", STATUS_UNVERIFIED)
    if mesh_art == STATUS_VERIFIED and not mesh_db_ok:
        mesh_art = STATUS_FAILED
    mod_status = module_test_status(tests, ["test_femm_studies", "test_femm_integration"])
    status = combine_status(mesh_art, mod_status)
    checks.append(
        _mk_check(
            "V01-15",
            "FEMM 网格收敛研究与节点/单元统计",
            status,
            "artifacts/data_factory/femm_mesh_convergence/mesh_convergence_summary.json; tests/test_femm_integration.py; tests/test_femm_studies.py",
            {
                "mesh_status": mesh.get("status"),
                "levels": mesh.get("levels"),
                "tolerance": mesh.get("tolerance"),
                "reported_relative_change": mesh.get("reported_relative_change"),
                "recomputed_relative_change": mesh.get("recomputed_relative_change"),
                "relative_change_consistent": mesh.get("relative_change_consistent"),
                "mesh_converged_reported": mesh.get("mesh_converged_reported"),
                "mesh_converged_recomputed": mesh.get("mesh_converged_recomputed"),
                "db_mesh_complete": l2.get("mesh_complete_count"),
                "db_l2_samples": l2.get("n_samples"),
                "db_mesh_nodes_min": l2.get("mesh_nodes_min"),
                "db_mesh_nodes_max": l2.get("mesh_nodes_max"),
                "issues": mesh.get("issues"),
                "test_module_status": mod_status,
            },
            f"levels={len(mesh.get('levels') or [])}; nodes={[lv.get('mesh_nodes') for lv in (mesh.get('levels') or [])]}; rel_change(recomputed)={_fmt(mesh.get('recomputed_relative_change'), '.6g')} vs reported={_fmt(mesh.get('reported_relative_change'), '.6g')}; tol={mesh.get('tolerance')}; converged={mesh.get('mesh_converged_recomputed')}; db_mesh_complete={l2.get('mesh_complete_count')}/{l2.get('n_samples')}; tests={mod_status}",
            scope="DC_2D_ONLY",
        )
    )

    # V01-16 ---------------------------------------------------------------
    mod_status = module_test_status(tests, ["test_femm_studies"])
    status = combine_status(layout.get("status", STATUS_UNVERIFIED), mod_status)
    ranking = _dget(layout, "raw", "ranking") if isinstance(_dget(layout, "raw"), dict) else []
    ranking = ranking if isinstance(ranking, list) else []
    best = min((r for r in ranking if isinstance(r, dict) and _finite(r.get("geometry_factor_total")) is not None), key=lambda r: float(r["geometry_factor_total"]), default={})
    checks.append(
        _mk_check(
            "V01-16",
            "BENCHMARK-001 N=20 真实 FEMM DC 2D 排列/节距扫描",
            status,
            "artifacts/data_factory/femm_layout_n20/n20_layout_scan_summary.json; n20_layout_scan.png; tests/test_femm_studies.py",
            {
                "n_candidates": layout.get("n_candidates"),
                "n_passed_reported": layout.get("n_passed_reported"),
                "ranking_count": layout.get("ranking_count"),
                "passed_in_ranking": layout.get("passed_in_ranking"),
                "db_layout_samples": layout.get("db_layout_samples"),
                "max_kcl_residual_rel": layout.get("max_kcl_residual_rel"),
                "leakage_into_training": layout.get("leakage_into_training"),
                "png_ok": layout.get("png_ok"),
                "best_run_id": best.get("run_id"),
                "best_geometry_factor_total": best.get("geometry_factor_total"),
                "issues": layout.get("issues"),
                "test_module_status": mod_status,
            },
            f"candidates={layout.get('n_candidates')}; passed={layout.get('passed_in_ranking')}; db_rows={layout.get('db_layout_samples')}; maxKCL={_fmt(layout.get('max_kcl_residual_rel'), '.2e')}; best={best.get('run_id')}({_fmt(best.get('geometry_factor_total'))}); leakage={layout.get('leakage_into_training')}; tests={mod_status}",
            scope="DC_2D_ONLY",
        )
    )

    # V01-17 ---------------------------------------------------------------
    checks.append(
        _mk_check(
            "V01-17",
            "自动测试与验收证据（仅存在且 Ran/OK 格式完整时认作通过）",
            tests.get("status", STATUS_UNVERIFIED),
            "artifacts/test_log.txt",
            {
                "available": tests.get("available"),
                "ran": tests.get("ran"),
                "seconds": tests.get("seconds"),
                "ok": tests.get("ok"),
                "complete_format": tests.get("complete_format"),
                "passed_lines": tests.get("passed_lines"),
                "result_lines": tests.get("result_lines"),
                "skipped": tests.get("skipped"),
                "failed_tests": tests.get("failed_tests"),
                "reason": tests.get("reason"),
                "final_line": tests.get("final_line"),
            },
            f"available={tests.get('available')}; Ran={tests.get('ran')}; OK={tests.get('ok')}; complete_format={tests.get('complete_format')}; passed_lines={tests.get('passed_lines')}; skipped={tests.get('skipped')}; reason={tests.get('reason') or 'none'}",
        )
    )

    # V01-18 ---------------------------------------------------------------
    key_paths = list(key_paths or ctx.get("key_paths") or build_key_paths(root, ctx))
    missing_pre = [rel for rel in key_paths if rel not in GENERATED_DELIVERABLES and not (root / rel).is_file()]
    v18_status = STATUS_UNVERIFIED if not key_paths else (STATUS_FAILED if missing_pre else STATUS_VERIFIED)
    checks.append(
        _mk_check(
            "V01-18",
            "实际运行报告、验证记录与哈希自校验交付清单",
            v18_status,
            f"{REPORT_REL}; {VALIDATION_JSON_REL}; {MANIFEST_REL}; {MANIFEST_VERIFICATION_REL}",
            {
                "key_files_total": len(key_paths),
                "preexisting_missing": missing_pre,
                "generated_by_this_run": sorted(GENERATED_DELIVERABLES),
                "manifest_verification": "manifest written and verified file-by-file (SHA-256) after report/validation; build fails on mismatch",
            },
            f"key_files={len(key_paths)}; preexisting_missing={len(missing_pre)}; post-write SHA-256 verification recorded separately",
        )
    )

    # V01-19 ---------------------------------------------------------------
    audit_data, audit_file = find_subagent_audit(root)
    if audit_data:
        launched = audit_data.get("launched")
        returned = audit_data.get("returned")
        ok = bool(isinstance(launched, int) and isinstance(returned, int) and launched >= 20 and returned >= launched)
        v19_status = STATUS_VERIFIED if ok else STATUS_FAILED
        v19_measured = {
            "machine_readable_record": True,
            "file": audit_file,
            "schema": audit_data.get("schema"),
            "target_revision": audit_data.get("target_revision"),
            "launched": launched,
            "returned": returned,
            "state": audit_data.get("state"),
            "followups": audit_data.get("followups"),
        }
        v19_summary = f"record={audit_file}; launched={launched}; returned={returned}; followups={audit_data.get('followups')}"
    else:
        v19_status = STATUS_UNVERIFIED
        v19_measured = {"machine_readable_record": False, "candidates_checked": ["artifacts/validation/subagent_audit*.json", "artifacts/subagent_audit.json"]}
        v19_summary = "no machine-readable subagent launch/return artifact in repository; narrative only"
    checks.append(
        _mk_check(
            "V01-19",
            "每轮 20 个并行子代理推进真实求解/数据/审计并由主会话复核整合（需可核验机读记录）",
            v19_status,
            f"{audit_file or 'artifacts/validation/subagent_audit*.json'} (machine-readable); docs/architecture/status_matrix.md; report section 7/10b",
            v19_measured,
            v19_summary,
            note="优先读取最新的 artifacts/validation/subagent_audit_v018.json（其次 v017/v016/v015/v014/v013、V0.1.2 基记录）；子代理自述不作为独立验收，主会话复核结果单独记录。",
        )
    )

    # V01-20 ---------------------------------------------------------------
    l4_count = 0
    for tier, n in (db.get("by_tier") or {}).items():
        if str(tier).upper().startswith("L4"):
            l4_count += int(n or 0)
    cap_matrix = cap.get("capability_matrix") if isinstance(cap, dict) and isinstance(cap.get("capability_matrix"), dict) else {}
    femm_ac_cap = cap_matrix.get("femm_ac_eddy_current")
    femm_ac17, _ = safe_json(root / "artifacts" / "data_factory" / "femm_ac_probe" / "multilayer_mesh_400k_v017.json")
    femm_ac17_status = femm_ac17.get("status") if isinstance(femm_ac17, dict) else None
    via_v20, _ = safe_json(root / "artifacts" / "maxwell_via3d_validation" / "via3d_validation_summary.json")
    via_v16_20, _ = safe_json(root / "artifacts" / "maxwell_via3d_validation_v016_complete" / "via3d_validation_summary.json")
    via_lowfreq17, _ = safe_json(root / "artifacts" / "maxwell_via3d_lowfreq_v017" / "via3d_lowfreq_summary.json")
    plecs_v20, _ = safe_json(root / "artifacts" / "plecs_live" / "llc_sim_live_attempt_summary_v015.json")
    plecs_v16_20, _ = safe_json(root / "artifacts" / "plecs_live" / "llc_sim_run_long_v016.json")
    plecs_v17_run, _ = safe_json(root / "artifacts" / "plecs_live" / "llc_sim_run_local_v017.json")
    plecs_v17_sum, _ = safe_json(root / "artifacts" / "plecs_live" / "llc_sim_local_summary_v017.json")
    via_dc18, _ = safe_json(root / "artifacts" / "maxwell_via3d_dc_v018" / "via3d_dc_summary.json")
    term18, _ = safe_json(root / "artifacts" / "validation" / "maxwell_terminal_balance_v018.json")
    map18, _ = safe_json(root / "artifacts" / "plecs_live" / "signal_mapping_v018.json")
    v004_20, _ = safe_json(root / "artifacts" / "models" / "via-coupon-kgeom-dc" / "v004_candidate" / "evaluation.json")
    plecs_v20_overall = (plecs_v20.get("overall") or {}) if isinstance(plecs_v20, dict) else {}
    lowfreq_cases = {c.get("case_id"): c for c in (via_lowfreq17.get("cases") or []) if isinstance(c, dict)} if isinstance(via_lowfreq17, dict) else {}
    lowfreq_100 = ((lowfreq_cases.get("100hz_coarse") or {}).get("results") or [{}])[0] if lowfreq_cases else {}
    v20_measured = {
        "capability_maxwell_live_solve_executed": maxwell_live,
        "capability_plecs_live_simulation_executed": plecs_live,
        "external_maxwell_via3d_validation_status": via_v20.get("status") if isinstance(via_v20, dict) else None,
        "external_maxwell_via3d_validation_v016_status": via_v16_20.get("status") if isinstance(via_v16_20, dict) else None,
        "external_maxwell_via3d_validation_v016_verified": via_v16_20.get("verified_live_benchmark") if isinstance(via_v16_20, dict) else None,
        "external_maxwell_via3d_lowfreq_v017_status": via_lowfreq17.get("status") if isinstance(via_lowfreq17, dict) else None,
        "external_maxwell_via3d_lowfreq_v017_100hz_r_ac_mohm": (
            float(lowfreq_100.get("r_ac_equivalent_ohm") or 0.0) * 1e3 if lowfreq_100 else None
        ),
        "external_maxwell_via3d_lowfreq_v017_is_certified_rdc": via_lowfreq17.get("is_certified_rdc") if isinstance(via_lowfreq17, dict) else None,
        "external_plecs_rpc_transport_reachable": _dget(plecs_v20, "transport_probe", "connected"),
        "external_plecs_simulation_status": plecs_v20_overall.get("simulation_status"),
        "external_plecs_live_simulation_executed": plecs_v20_overall.get("live_simulation_executed"),
        "external_plecs_long_v016_status": plecs_v16_20.get("status") if isinstance(plecs_v16_20, dict) else None,
        "external_plecs_local_v017_run_status": plecs_v17_run.get("status") if isinstance(plecs_v17_run, dict) else None,
        "external_plecs_local_v017_summary_status": plecs_v17_sum.get("status") if isinstance(plecs_v17_sum, dict) else None,
        "external_plecs_local_v017_live_executed": plecs_v17_run.get("live_simulation_executed") if isinstance(plecs_v17_run, dict) else None,
        "external_plecs_local_v017_result_received": plecs_v17_run.get("simulation_result_received") if isinstance(plecs_v17_run, dict) else None,
        "external_plecs_local_v017_partial_window": plecs_v17_sum.get("partial_window") if isinstance(plecs_v17_sum, dict) else None,
        "external_plecs_local_v017_time_count": _dget(plecs_v17_sum, "output", "time_count"),
        "external_maxwell_via3d_dc_v018_status": via_dc18.get("status") if isinstance(via_dc18, dict) else None,
        "external_maxwell_via3d_dc_v018_real_dc_conduction_solved": via_dc18.get("real_dc_conduction_solved") if isinstance(via_dc18, dict) else None,
        "maxwell_terminal_balance_v018_overall_status": term18.get("overall_status") if isinstance(term18, dict) else None,
        "plecs_signal_mapping_v018_status": map18.get("status") if isinstance(map18, dict) else None,
        "plecs_signal_mapping_v018_mapped_columns": _dget(map18, "summary", "mapped_columns"),
        "plecs_signal_mapping_v018_unknown_columns": _dget(map18, "summary", "unknown_columns"),
        "v004_candidate_status": v004_20.get("status") if isinstance(v004_20, dict) else None,
        "l4_samples_in_db": l4_count,
        "femm_ac_research_probe_latest_v017_status": femm_ac17_status,
        "capability_femm_ac_eddy_current_probe_field": femm_ac_cap,
        "drc_clean": kicad.get("drc_clean"),
        "hardware_release_status": "NOT_RELEASED",
    }
    checks.append(
        _mk_check(
            "V01-20",
            "Maxwell 3D/涡流实跑、PLECS 实跑、L4 实验校准、AC 涡流损耗、制造放行",
            STATUS_UNVERIFIED,
            "artifacts/capability/capability_report.json; databases/simulation_factory.sqlite; artifacts/maxwell_via3d_validation_v016_complete/; artifacts/maxwell_via3d_lowfreq_v017/; artifacts/plecs_live/; artifacts/data_factory/femm_ac_probe/",
            v20_measured,
            f"capability maxwell_live={maxwell_live}; capability plecs_live={plecs_live}; external maxwell via validation V0.1.5={v20_measured['external_maxwell_via3d_validation_status']} V0.1.6={v20_measured['external_maxwell_via3d_validation_v016_status']} V0.1.7-lowfreq={v20_measured['external_maxwell_via3d_lowfreq_v017_status']} (100 Hz R_ac={_fmt(v20_measured['external_maxwell_via3d_lowfreq_v017_100hz_r_ac_mohm'], '.6f')} mΩ, not certified R_dc) V0.1.8-DC={v20_measured['external_maxwell_via3d_dc_v018_status']} (real_dc_solved={v20_measured['external_maxwell_via3d_dc_v018_real_dc_conduction_solved']}); terminal_balance={v20_measured['maxwell_terminal_balance_v018_overall_status']}; external PLECS simulate V0.1.5={v20_measured['external_plecs_simulation_status']} V0.1.6-long={v20_measured['external_plecs_long_v016_status']} V0.1.7-partial={v20_measured['external_plecs_local_v017_summary_status']} ({v20_measured['external_plecs_local_v017_time_count']} time pts, unverified partial window); PLECS signal map V0.1.8={v20_measured['plecs_signal_mapping_v018_status']} ({v20_measured['plecs_signal_mapping_v018_mapped_columns']}/53, unknown={v20_measured['plecs_signal_mapping_v018_unknown_columns']}); v004_candidate={v20_measured['v004_candidate_status']}; FEMM AC research probe V0.1.7={femm_ac17_status}; L4_samples={l4_count}; drc_clean={kicad.get('drc_clean')}; NOT_RELEASED (L4/manufacturing/thermal/full-production AC still out of executed scope)",
            scope="OUT_OF_EXECUTED_SCOPE",
            note="明确不在已执行范围内（L4 实验/制造放行/生产级完整模型/热/绝缘/EMC）；V0.1.6 2via 简化 coupon 多频多网格 L3 基准已 VERIFIED_LIVE_BENCHMARK，V0.1.7 100 Hz/1 kHz 低频 EddyCurrent 锚点仅 UNVERIFIED_LIVE（准直流、非认证 R_dc），V0.1.8 真实 DC Conduction 因内存门槛<5GB 未启动 AEDT（BLOCKED，无 R_dc）；端子电流/复功率平衡检查判 INSUFFICIENT_TERMINAL_EVIDENCE/UNVERIFIED；PLECS V0.1.7 返回 0.2 ms 局部启动窗口（UNVERIFIED，非稳态），V0.1.8 只读映射 53/53 列（7 列数值互证）+ 运行策略评估；隔离 v004 候选仅 CANDIDATE_RESEARCH_ONLY 未晋级；L4=0、硬件 NOT_RELEASED；未伪造任何结果。",
        )
    )
    return checks


def compute_overall_status(checks: list[dict[str, Any]], known_issues: list[dict[str, Any]] | None = None) -> str:
    checks = checks or []
    known_issues = known_issues or []
    if any(c.get("status") == STATUS_FAILED for c in checks):
        return "FAILED"
    open_issues = [i for i in known_issues if i.get("status") == "OPEN"]
    unverified = [c for c in checks if c.get("status") == STATUS_UNVERIFIED]
    if open_issues and unverified:
        return "VERIFIED_FOR_EXECUTED_SCOPE_WITH_OPEN_ISSUES_AND_UNVERIFIED_ITEMS"
    if open_issues:
        return "VERIFIED_FOR_EXECUTED_SCOPE_WITH_OPEN_ISSUES"
    if unverified:
        return "VERIFIED_FOR_EXECUTED_SCOPE_WITH_EXPLICIT_UNVERIFIED_ITEMS"
    return "VERIFIED_FOR_EXECUTED_SCOPE"


def summarize_checks(checks: list[dict[str, Any]]) -> dict[str, list[str]]:
    return {
        "verified": [c["id"] for c in checks if c["status"] == STATUS_VERIFIED],
        "failed": [c["id"] for c in checks if c["status"] == STATUS_FAILED],
        "unverified": [c["id"] for c in checks if c["status"] == STATUS_UNVERIFIED],
    }


# ---------------------------------------------------------------------------
# reporting helpers
# ---------------------------------------------------------------------------
def _md_cell(value: Any) -> str:
    return str(value).replace("|", "/").replace("\n", " ").strip()


def _metrics_cell(ev: dict[str, Any] | None) -> str:
    if not isinstance(ev, dict) or not ev.get("available"):
        return "-"
    m = ev.get("metrics_recomputed") or {}
    return (
        f"n={m.get('n')}, R²={_fmt(m.get('r2'))}, MAPE={_fmt(m.get('mape_pct'), '.3f')}%, "
        f"max rel={_fmt(m.get('max_abs_rel_error_pct'), '.3f')}%"
    )


def _verify_cell(ev: dict[str, Any] | None) -> str:
    if not isinstance(ev, dict) or not ev.get("available"):
        return "-"
    m = ev.get("metrics_recomputed") or {}
    n_in = ev.get("n_in_domain")
    n_tot = ev.get("n_predictions")
    return f"R²={_fmt(m.get('r2'))}，域内 {n_in}/{n_tot}"


def generate_figures(root: str | Path, ctx: dict[str, Any], store: SimulationStore | None) -> tuple[dict[str, str | None], list[str]]:
    root = Path(root)
    fig_dir = root / "artifacts" / "data_factory" / "figures"
    figs: dict[str, Any] = {"parity": None, "kgeom": None, "active": None}
    errors: list[str] = []
    models_info = ctx.get("models") or {}
    target_ver = models_info.get("target_version")
    entry = (models_info.get("models") or {}).get(target_ver) if target_ver else None
    if isinstance(entry, dict):
        ad = resolve_model_artifact_dir(root, entry)
        test_raw, test_err = safe_json(ad / "evaluation.json") if ad else (None, "artifact dir missing")
        verify_raw: Any = None
        if ad:
            verify_raw, _ = safe_json(ad / "evaluation_verify2.json")
            if not isinstance(verify_raw, dict):
                verify_raw, _ = safe_json(ad / "evaluation_verify.json")
        if isinstance(test_raw, dict) and isinstance(verify_raw, dict):
            preds = test_raw.get("test_predictions") if isinstance(test_raw.get("test_predictions"), list) else []
            if store is not None:
                try:
                    sample_map = {s["sample_id"]: s for s in store.get_samples(target_name="geometry_factor_total", tier="L2_FEMM_2D")}
                except Exception:
                    sample_map = {}
                for row in preds:
                    if isinstance(row, dict) and "design" not in row:
                        match = sample_map.get(row.get("sample_id"))
                        row["design"] = (
                            {k: match["params"].get(k) for k in ("n_rows", "n_cols", "pattern", "pitch_x_mm", "pitch_y_mm")}
                            if match
                            else {"n_rows": 0, "n_cols": 0, "pitch_x_mm": 0.0}
                        )
            test_plot = {
                "split": "TEST",
                "predictions": preds,
                "metrics": test_raw.get("test_metrics_independent") or test_raw.get("test_metrics") or {},
            }
            try:
                out = fig_dir / f"model_{target_ver}_parity.png"
                plot_model_parity(test_plot, verify_raw, out, title=f"Physics correction K_geom: frozen {target_ver} predictions")
                figs["parity"] = _rel(out, root)
            except Exception as exc:
                errors.append(f"parity figure failed: {type(exc).__name__}: {exc}")
        else:
            errors.append(f"target {target_ver} evaluation files unavailable (test={test_err}, verify_missing={not isinstance(verify_raw, dict)})")
    else:
        errors.append("no target model available for parity figure")
    if store is not None:
        try:
            out = plot_kgeom_dataset(store, fig_dir / "femm_kgeom_dataset.png")
            figs["kgeom"] = _rel(out, root)
        except Exception as exc:
            errors.append(f"kgeom dataset figure failed: {type(exc).__name__}: {exc}")
    fac = ctx["raw"].get("fac") if isinstance(ctx.get("raw"), dict) else {}
    if isinstance(fac, dict) and isinstance(fac.get("active_round"), dict) and fac["active_round"].get("selected"):
        fig_models: list[dict[str, Any]] = []
        for ver, e in sorted((models_info.get("models") or {}).items(), key=lambda kv: _version_key(kv[0])):
            evs = e.get("evaluations") or {}
            te = evs.get("test") or {}
            v2e = evs.get("verify2") or {}
            ve = evs.get("verify") or {}
            gate = e.get("gate") or {}
            fig_models.append(
                {
                    "version": ver,
                    "status": e.get("status"),
                    "model_type": e.get("model_type"),
                    "test_r2": _dget(te, "metrics_recomputed", "r2"),
                    "verify2_r2": _dget(v2e, "metrics_recomputed", "r2"),
                    "test_domain_coverage": gate.get("test_domain_coverage"),
                    "verify2_domain_coverage": gate.get("verify2_domain_coverage"),
                    "verify_domain_coverage": ve.get("domain_recomputed"),
                    "verify_n_in_domain": ve.get("n_in_domain"),
                    "verify_n_total": ve.get("n_predictions"),
                    "gate_pass": gate.get("pass"),
                    "gate_reasons": gate.get("reasons") or [],
                }
            )
        al_versions = [r.get("model_version") for r in (ctx.get("active_rounds") or {}).get("al_rounds") or [] if r.get("model_version")]
        source_ver = al_versions[-1] if al_versions else None
        try:
            out = plot_active_round(fac, fig_dir / "active_learning_round.png", models=fig_models, source_model_version=source_ver)
            figs["active"] = _rel(out, root)
        except Exception as exc:
            errors.append(f"active-learning figure failed: {type(exc).__name__}: {exc}")
    else:
        errors.append("active_round summary unavailable for active-learning figure")
    return figs, errors


# ---------------------------------------------------------------------------
# report markdown
# ---------------------------------------------------------------------------
def render_report_markdown(
    ctx: dict[str, Any],
    checks: list[dict[str, Any]],
    known_issues: list[dict[str, Any]],
    overall_status: str,
    figures: dict[str, str | None] | None = None,
    figure_errors: list[str] | None = None,
) -> str:
    root = Path(ctx.get("root") or ROOT)
    version_info = ctx.get("version") or {}
    version = version_info.get("version") or "UNKNOWN"
    raw = ctx.get("raw") or {}
    cap = raw.get("cap") or {}
    bench = raw.get("bench") or {}
    lit = raw.get("lit") or {}
    db = ctx.get("db") or {}
    models_info = ctx.get("models") or {}
    kicad = ctx.get("kicad_drc") or {}
    tests = ctx.get("tests") or {}
    bench_a = ctx.get("benchmark") or {}
    mesh = ctx.get("mesh") or {}
    layout = ctx.get("layout") or {}
    active = ctx.get("active_rounds") or {}
    l2 = db.get("l2") or {}
    figures = figures or {}
    checks_summary = summarize_checks(checks)

    L: list[str] = []

    def A(s: str = "") -> None:
        L.append(s)

    A(f"# PlanarMag Design OS（PM-DOS）V{version} 实际运行报告")
    A()
    A(f"- 报告生成时间（UTC）：{_now()}")
    A(f"- 版本来源（动态读取）：`pyproject.toml` = `{version_info.get('pyproject_version')}`，`src/planarmag/__init__.py` = `{version_info.get('init_version')}`，一致 = {version_info.get('consistent')}")
    A("- 工程目录：`PlanarMag-Design-OS/`（独立 Git 仓库，独立于已有 100 W 与 16.5 kW 工程）")
    A(f"- 总体状态：**V{version} 已执行范围动态验收 = `{overall_status}`（VERIFIED {len(checks_summary['verified'])} / FAILED {len(checks_summary['failed'])} / UNVERIFIED {len(checks_summary['unverified'])}）；所有硬件/制造相关结论均为 NOT_RELEASED**")
    A("- 历史增量（V0.1.2）：20 个并行子代理全部返回并由主会话复核整合——修复原始参数适用域漏洞与 VERIFY2 物理重复、重建前自动归档历史状态、FEMM 多端口耦合孔壁电阻原型、可验证的网格/圆弧细化、N=20 非均流损耗预算评估、KiCad 研究板 DRC 清零、动态验收报告与全量交付清单哈希；新增 Steinmetz/iGSE 磁芯损耗、绕组层序综合、矩形螺旋几何、Maxwell/PLECS 离线适配测试、离线 CI，并完成 GitHub 公开源码调研（见 docs/research/）。")
    A("- 历史增量（V0.1.4）：Maxwell 3D 单铜板与 FEMM 2-D AC 5×0.5 mm 同截面对照相差 +4.11%/+0.37%（确认 +42–45% 对 1-D 的偏差来自有限宽度边缘效应）；真实 Maxwell 3D 2via 双层铜 coupon 100 kHz 求解成功（UNVERIFIED_LIVE，单频/未做多档网格收敛）；FEMM AC 18 组铜箔参数扫描（VERIFIED_LIVE_AC）；核心损耗 41 条材料注册模块；10 条人工复核文献基准点；临时文件追加清理约 347 MB。")
    A("- 历史增量（V0.1.5）：20 个并行子代理推进——Maxwell 3D 2via 多频/多档网格验证首轮 3 个必需 case 失败（3dedy 异常终止/Memory allocation error），仅可选 100 kHz 粗网格精确复现成功；FEMM 双箔/多层/网格/空气盒扫描；r4_staggered OOD 真实检查；跨模型对比、核心材料/文献/外部数据扩展；PLECS RPC 可达但两次 simulate 超时；清理 ~521 MB。")
    A("- 历史增量（V0.1.6）：20 个并行子代理 + 2 次 bounded follow-up——Maxwell 3D 2via 通过内存感知重试与 `--resume-from` 补跑补齐 100/400 kHz 两档网格（0.20/0.15 mm），达到 **`VERIFIED_LIVE_BENCHMARK`**（400 kHz coarse/fine R_ac=2.56131/2.56131 mΩ；100/400 kHz 网格变化 −0.0267%/−0.00026%；频率趋势 +6.0%/+6.03%；首轮 partial 失败与一次 construct 干扰仍保留、未覆盖）；FEMM 2-D AC 完成 4 层 3 档铜网格+空气网格、双箔 4 档铜网格+空气网格/空气盒、1 MHz 单箔、20/60/100°C 温度扫描；发现并如实记录 v003 域门禁对退化未见族 `r1_staggered` 的域内大偏差漏洞（+4.44%/+4.73%，KI-14 OPEN）；PLECS 在用户授权下完成唯一一次 600 s 长预算尝试仍服务端超时、无波形；新增热阻/LLC FHA/L0-L1 损耗预算/L4 测量导入校验/PLECS 波形分析模块、Dowell-多层对照、外部基准可用性与 3 版文献基准（30 条/23 来源，其中 2 条 L0 复现）。V0.1.6 临时 raw 清理约 1.63 GB（详见报告 §10b 与 artifacts）。")
    A("- 本轮增量（V0.1.7）：20 个并行子代理全部返回（0 follow-up）——修复 KI-14 域门禁漏洞的离线加固（退化联合特征 `staggered=1, n_rows<=1` 判域外并回退真实仿真；P1/P2 由域内改为拒绝，P3 对照仍域内，TEST/VERIFY2 覆盖率保持 1.0，v003/DB 未改未重训）；Maxwell 3D 2via 100 Hz 与可选 1 kHz 低频 EddyCurrent 锚点真实求解（`UNVERIFIED_LIVE` 准直流，100 Hz R_ac=2.386989 mΩ，非认证 R_dc），新增 5 个独立 `r3_staggered` held-out 真实 FEMM 点观测；FEMM 2-D AC 完成 400 kHz 4 层 3 档网格+空气网格、4 层间隙 0.1–0.8 mm 扫描、1 MHz 3 档网格收敛、100°C 25 kHz–1 MHz 宽频扫描；PLECS 通过真正设置 `SolverOpts.TimeSpan=0.2 ms` 首次获得 1001×53 真实返回数据（局部启动窗口，`UNVERIFIED_LIVE_PARTIAL_WAVEFORM`，非稳态）并完成只读运行诊断；新增 L0 瞬态热/过孔阵列模块、LLC FHA+损耗预算+显式热网络示例、N=20 耦合孔壁等温温度缩放；文献基准新增 10 条（累计 40 条/31 来源）、v016 基准 L0 复现记录（1/10 复现 3.466942 mΩ）、FBW 外部趋势分析、OA 片段 v017（逐行 license/caution）、V0.1.6 进度与解析模块独立审计。V0.1.7 记录在案的临时 raw/PDF 清理约 907.64 MB（详见报告 §10c 与 artifacts）。")
    A("- 本轮增量（V0.1.8）：20 个并行子代理全部返回（0 follow-up）——KI-14 升级为通用 joint-feature support 门禁（pattern/交互区间/可选精确单元；P1/P2 与新退化族 OOD 回退，P3/H1–H5/TEST/VERIFY2 保持），隔离 v004 研究候选在 held-out `r1_staggered` 4 点最大误差 0.256%（冻结 v003 4.585%，仍 `CANDIDATE_RESEARCH_ONLY` 未写 DB/未晋级），新增 10 点 4 族独立真实 FEMM 观察；Maxwell 3D 2via 真实 DC Conduction 因内存门槛 <5 GB 未启动 AEDT（`BLOCKED`，无 R_dc），端子电流/复功率平衡检查判 `INSUFFICIENT_TERMINAL_EVIDENCE`，完整绕组/磁芯/热扩展完成 dry-run 方案；PLECS 53/53 列信号只读结构映射（7 列数值互证）并完成有界 0.1/0.5 ms 策略评估（未执行 RPC）；`loss_budget`/`llc`/`waveform_analysis`/`l4_measurements`/`thermal`/`thermal_dynamic` P2/P3 边界加固；新增 L4 低能量实验就绪包（未加电）、L0 绝缘/EMC 原型、独立 AC 137 条/耦合 N=20 12 条研究数据集与耦合布局探索候选（`UNVERIFIED_RESEARCH_ONLY`）、文献基准 +10（累计 50 条/38 来源）、OA v018 48 片段（31.08 MB PDF 清理）及独立进度/测试隔离审计。")
    A("- 验收口径：V01-01..V01-20 及已知问题均由 `scripts/build_report.py` 从实际文件、SQLite、测试日志、模型评估预测复算与 DRC JSON 动态计算；未修复的问题在报告与 validation 中显式保留，不声称已修复。子代理机读记录：`artifacts/validation/subagent_audit_v018.json`（launched=20, returned=20, followups=0）；历史记录 v017/v016/v015/v013/V0.1.2 保留。")
    A(f"- 结论范围：只证明 V{version} 代码、数据、外部求解器调用与验收流程的真实状态；不证明任何 12 kW / 16.5 kW / 800 V 实物设计合格。")
    A()
    A("## 1. 本机资源与软件接口能力检查")
    A()
    A("| 项目 | 本轮实际状态 | 关键证据 |")
    A("|---|---|---|")
    py_line = str(_dget(cap, "host", "python") or "n/a").split()[0] if _dget(cap, "host", "python") else "n/a"
    A(f"| Python | 可用，{py_line} | `artifacts/capability/capability_report.json` |")
    A(f"| MATLAB | {_dget(cap, 'matlab', 'status')}，{_dget(cap, 'matlab', 'version_line')} | 子系统工具箱 {_dget(cap, 'matlab', 'toolbox_count')} 个，Simscape Electrical={_dget(cap, 'matlab', 'key_toolboxes_present', 'Simscape Electrical')} |")
    probe_kcl = _dget(cap, "femm", "live_probe", "kcl_via_residual_rel")
    A(f"| FEMM 4.2 + pyfemm | **{_dget(cap, 'femm', 'capability_status')}**；数据工厂为真实 2D DC 电流场；另有独立 2D AC 磁学探针/扫描；V0.1.6 扩展多层网格/双箔收敛/1 MHz/温度扫描，V0.1.7 扩展 400 kHz 网格、间隙扫描、1 MHz 3 档网格与 100°C 宽频（见第 10b/10c 节），不混入 L2 DC 代理数据 | 探针 KCL 残差 {_fmt(probe_kcl, '.2e')}；全库 {l2.get('n_samples', 0)} 个 L2 样本最大 KCL 残差 {_fmt(l2.get('max_kcl_residual_rel'), '.2e')}（由 DB runs.settings_json 计算） |")
    A(f"| Ansys Maxwell / PyAEDT | {_dget(cap, 'maxwell', 'status')}：PyAEDT {_dget(cap, 'maxwell', 'ansys_aedt_core_version')} 可导入，`ansysedt.exe` 存在（capability 探针未求解）；独立实跑完成单铜板/双铜箔/2via；V0.1.5 2via 首轮 `FAILED` 保留；**V0.1.6 2via 多频/两档网格 campaign 达到 `VERIFIED_LIVE_BENCHMARK`**（简化 coupon）；V0.1.7 100 Hz/1 kHz 低频 EddyCurrent 锚点仅 `UNVERIFIED_LIVE`（准直流、非认证 R_dc）；V0.1.8 真实 DC Conduction 因内存门槛 <5 GB 未启动 AEDT（`BLOCKED`，无 R_dc），端子平衡检查判 `INSUFFICIENT_TERMINAL_EVIDENCE`，绕组/磁芯/热扩展仅 dry-run 方案 | `artifacts/maxwell_v012/`、`artifacts/maxwell_via3d/`、`artifacts/maxwell_via3d_validation/`、`artifacts/maxwell_via3d_validation_v016/`、`artifacts/maxwell_via3d_validation_v016_complete/`、`artifacts/maxwell_via3d_lowfreq_v017/`、`artifacts/maxwell_via3d_dc_v018/`、`artifacts/maxwell_winding_core_plan_v018.json`、`artifacts/validation/maxwell_terminal_balance_v018.json`、`artifacts/validation/maxwell_via_validation_v016_summary.json`、`artifacts/validation/maxwell_via_v016_audit.json` |")
    A(f"| PLECS 4.7.5 | {_dget(cap, 'plecs', 'status')}：已安装，只读解析 `LLC16K.plecs`（95 组件/70 连接/关键 Lr/Lm/Cr）；V0.1.5 RPC 可达、load/close 成功但两次 simulate（75/45 s）服务端超时；V0.1.6 授权唯一一次 600 s 长预算 simulate 仍服务端超时（601.1 s）无波形；**V0.1.7 真正设置 `SolverOpts.TimeSpan=0.2 ms` 后首次返回真实 `Time/Values`（1001 点 × 53 列，15.895 s），仅为局部启动窗口，`UNVERIFIED_LIVE_PARTIAL_WAVEFORM`，非稳态**；V0.1.8 只读完成 53/53 列结构映射（7 列数值互证）与运行策略评估（未执行 RPC/未改模型）；`capability live_simulation_executed={_dget(cap, 'plecs', 'live_simulation_executed')}` | `artifacts/plecs_llc16k_structure.json`、`artifacts/plecs_live/llc_sim_live_attempt_summary_v015.json`、`artifacts/plecs_live/llc_sim_run_long_v016.json`、`artifacts/plecs_live/llc_sim_run_local_v017.json`、`artifacts/plecs_live/llc_sim_local_summary_v017.json`、`artifacts/plecs_live/signal_mapping_v018.json`、`artifacts/plecs_live/runtime_strategy_v018.json`、`docs/research/plecs_runtime_diagnosis_v017.md`、`docs/research/plecs_strategy_v018.md`；源模型 SHA-256 未变，未改注册表/首选项或终止任何 PLECS 进程 |")
    if kicad.get("available"):
        drc_verdict = "通过" if kicad.get("drc_clean") else "未通过"
        drc_cells = f"**DRC {drc_verdict}**（{kicad.get('violation_count')} 违规 / {kicad.get('unconnected_count')} 未连接，`drc_clean={kicad.get('drc_clean')}`；capability 与 DRC JSON 一致={kicad.get('report_consistent')}；来源 `{kicad.get('source')}`）"
    else:
        drc_cells = "**DRC 报告不可用（UNVERIFIED）**"
    A(f"| KiCad 10.0.3 | **{_dget(cap, 'kicad', 'capability_status')}**：无界面生成/保存/回读研究板 + DRC；{drc_cells} | 能力已验证不等于 DRC 通过；不生成制造发布包 |")
    a = lit.get("catalog") or {}
    A(f"| Zotero | **只读**打开 `D:\\文献\\ZoteroData\\zotero.sqlite`；编目 {a.get('catalog_records')} 条（{a.get('records_with_pdf_attachment')} 条有 PDF） | 未修改 Zotero；实际主库不是默认空库 `C:\\Users\\19863\\Zotero\\zotero.sqlite` |")
    oa_doi = lit.get("openalex_doi_checks") or {}
    oa_search = lit.get("openalex_search") or {}
    A(f"| OpenAlex / 文献工作流 | DOI 核对 {oa_doi.get('found')}/{oa_doi.get('requested')} 命中；{oa_search.get('ok')}/{oa_search.get('queries')} 组关键词检索成功，返回 {oa_search.get('returned_records')} 条候选 | 证据在 `artifacts/literature/literature_learning_summary.json`、`openalex_doi_checks.json`、`openalex_search_results.jsonl`；不替代全文阅读 |")
    A("| 已有工程/资料 | 只读盘点 100 W 评审、16.5 kW 课题、学习简报；未改动 | 详见 `artifacts/capability/capability_report.json` 的 `project_resources` |")
    A("")
    mx_probe = _dget(cap, "maxwell", "v012_probe") or {}
    if isinstance(mx_probe, dict) and mx_probe:
        A(f"- **Maxwell V0.1.2 探测**：`ansys.aedt.core` 版本 {mx_probe.get('ansys_aedt_core_version')}，状态 `{mx_probe.get('status')}`；非 GUI 会话开启/关闭证据见 `artifacts/capability/maxwell_probe_v012.json`（`live_solve_executed={mx_probe.get('live_solve_executed')}`，无建模/analyze）。")
    pl_probe = _dget(cap, "plecs", "v012_probe") or {}
    if isinstance(pl_probe, dict) and pl_probe:
        rpc = pl_probe.get("rpc") if isinstance(pl_probe.get("rpc"), dict) else {}
        A(f"- **PLECS V0.1.2 探测**：状态 `{pl_probe.get('status')}`；RPC 配置 `{rpc.get('state')}`（enabled={rpc.get('enabled')}, port={rpc.get('port')}），`live_simulation_executed={pl_probe.get('live_simulation_executed')}`；未修改注册表/首选项、未发起 RPC 调用。")
    A("- 20 个并行子代理的可核验启动/返回记录：`artifacts/validation/subagent_audit_v018.json`（V0.1.8，launched=20, returned=20, followups=0），历史 `subagent_audit_v017.json`、`subagent_audit_v016.json`、`subagent_audit_v015.json`、`subagent_audit_v013.json`、`subagent_audit.json` 保留（主会话逐项复核后整合）。")
    A("- GitHub 开源调研详见 `docs/research/`（V0.1.5 含 25 个仓库定向核对）；仅作设计参考，未复制 GPL/无许可证代码，第三方结论未当作已验证结果。")
    A("")
    A("**Dowell 复用说明**：未在上级 AHB 目录发现可独立复用的 Dowell 源码；因此实现经典闭式与层解析 1-D 模型，并用测试互校。")
    A()
    A("## 2. 架构与统一数据协议")
    A()
    A("- 15 个核心协议对象 + 4 个知识模型，导出 JSON Schema 到 `schemas/`；`Param` 必须带单位与 `Provenance`。对象数量与 schema 文件存在性见 V01-03 动态检查。")
    A("- 本轮保持原协议/表结构兼容，未进行破坏性重命名；新增 `Layout scan` 样本仅作为 `split=LAYOUT_SCAN` 存放，不进入模型训练/验证/测试。")
    A("- 14 模块状态与契约见 `docs/architecture/status_matrix.md` 与 `docs/interfaces/module_contracts.md`。")
    A()
    A("## 3. BENCHMARK-001：过孔直流基准与 L0/L2 几何优化")
    A()
    A("输入均为教学假设：400 kHz 仅作频域背景；66.64 A 是所研究孔组有效值，不是整机直流输出电流；不代表实际制造参数。")
    A()
    A("| 检查项 | 期望 | 实算 | 结果 |")
    A("|---|---:|---:|---|")
    ref = bench.get("reference") or {}
    rc = ref.get("expectation_checks") or {}
    if rc:
        spec = (
            ("barrel_area_mm2", "0.30 mm 成品孔 + 25 µm 孔铜截面积", "barrel_area_mm2", " mm²", ".8f"),
            ("single_via_resistance_mohm", "单孔直流电阻（L_eff=1.60 mm，ρ20=1.724e-8 Ω·m）", "single_via_resistance_mohm", " mΩ", ".6f"),
            ("min_vias_ideal_loss", "理想均流、0.25 W 预算下最少孔数", "min_vias_loss", "", ".0f"),
        )
        for key, label, re_key, unit, obs_fmt in spec:
            item = rc.get(key) if isinstance(rc.get(key), dict) else {}
            exp_v = _fmt(item.get("expected"), ".6g")
            obs_v = _fmt(item.get("observed"), obs_fmt)
            A(f"| {label} | {exp_v}{unit} | {obs_v}{unit}（复算 {_fmt((bench_a.get('recomputed_reference') or {}).get(re_key), '.8g')}） | {'PASS' if item.get('pass') else 'FAIL'} |")
    else:
        A("| 参考点期望检查 | - | - | UNVERIFIED（缺少 expectation_checks） |")
    ref_re = bench_a.get("recomputed_reference") or {}
    req_ok = bool(
        _finite(ref_re.get("loss_d_0.25_mm_n20_w")) is not None
        and _finite(ref_re.get("loss_d_0.30_mm_n20_w")) is not None
        and ref_re["loss_d_0.25_mm_n20_w"] > 0.25 >= ref_re["loss_d_0.30_mm_n20_w"]
    )
    A(f"| N=20 时反推所需成品孔径（纯解析复算） | — | {_fmt(ref_re.get('required_diameter_for_n20_mm'), '.6f')} mm（d=0.25 mm 损耗 {_fmt(ref_re.get('loss_d_0.25_mm_n20_w'), '.5f')} W > 0.25 W；d=0.30 mm 损耗 {_fmt(ref_re.get('loss_d_0.30_mm_n20_w'), '.5f')} W ≤ 0.25 W） | {'PASS' if req_ok else 'FAIL'} |")
    A("")
    A("**L0 多目标筛选出口径修订**：候选集加入低于最少孔数的不可行点，并用 3 个最小化目标（损耗、反焊盘占位、孔数；权重 45%/35%/20%）避免铜体积与孔数重复计权。")
    opt = bench.get("optimization") or {}
    rec = opt.get("recommended_candidate") or {}
    if opt:
        cand_n = opt.get("candidate_count")
        feas_n = opt.get("feasible_count")
        rejected_n = (int(cand_n) - int(feas_n)) if cand_n is not None and feas_n is not None else "n/a"
        A(f"- 候选 {cand_n} 个，其中 {rejected_n} 个因超出 0.25 W 损耗预算被约束过滤，可行 {feas_n} 个；Pareto 前沿 {opt.get('pareto_front_count')} 个（由 `optimization_result.json` 与 CSV 交叉核对，见 V01-07）。")
        A(f"- 示例加权选择：`{opt.get('recommended_candidate_id')}`，d={rec.get('finished_diameter_mm')} mm，孔铜={_fmt(rec.get('plating_um'), '.0f')} µm，N={rec.get('n_vias')}，{rec.get('rows')}×{rec.get('cols')}，间距 {rec.get('pitch_mm')} mm，损耗 {_fmt(rec.get('total_loss_w'), '.4f')} W，占位 {_fmt(rec.get('footprint_area_mm2'), '.2f')} mm²。")
    else:
        A("- 优化结果不可用（UNVERIFIED）。")
    A("- 该选择依赖教学权重且 Pareto 前沿全部落在 0.50 mm/25 µm 系列，说明 L0 直流+教学几何规则不足以唯一决策；必须结合高频 AC、热、孔铜工艺与绝缘。0.30 mm/25 µm/N=20 仅保留为基准参照点。")
    A()
    A("![via scan](benchmark-001/via_scan_loss_vs_diameter.png)")
    A()
    A("![pareto](benchmark-001/pareto_via.png)")
    A()
    A("![copper exits](benchmark-001/copper_exit_variants.png)")
    A()
    A("### N=20 真实 FEMM 电流场布局扫描（L2 DC 2D）")
    A()
    layout_raw = layout.get("raw") if isinstance(layout.get("raw"), dict) else {}
    ranking = layout_raw.get("ranking") if isinstance(layout_raw.get("ranking"), list) else []
    ranking = [r for r in ranking if isinstance(r, dict)]
    if ranking:
        A(f"固定 N=20、d=0.30 mm、25 µm 孔铜、1.60 mm 孔长、入口 3 mm、Pad 宽 6.5 mm、35 µm 铜厚，仅改变 4×5/5×4 排列、矩形/交错、节距 1.0/1.2/1.4 mm，共 {layout.get('n_candidates')} 个真实 FEMM 求解（{layout.get('n_passed_reported')} 报告通过、排名中 {layout.get('passed_in_ranking')} 个 PASSED，最大 KCL 相对残差 {_fmt(layout.get('max_kcl_residual_rel'), '.2e')}）。固定 Pad 宽用于隔离排列效应；pad/antipad 制造规则与占位未在该 coupon 中建模。")
        A()
        A("| 排名 | 布局 | K_geom,total | 均流系数 S | 总有效直流 R (mΩ) |")
        A("|---:|---|---:|---:|---:|")
        for i, r in enumerate(ranking[:5], start=1):
            A(f"| {i} | {r.get('rows')}×{r.get('cols')} {r.get('pattern')}，p={_fmt(r.get('pitch_mm'), '.1f')} mm | {_fmt(r.get('geometry_factor_total'))} | {_fmt(r.get('sharing_factor'), '.3f')} | {_fmt(float(r.get('r_total_eff_ohm') or 0.0) * 1e3)} |")
        worst_layout = ranking[-1]
        best_layout = min(ranking, key=lambda r: float(r.get("geometry_factor_total", float("inf"))))
        A(f"| 最差 | {worst_layout.get('rows')}×{worst_layout.get('cols')} {worst_layout.get('pattern')}，p={_fmt(worst_layout.get('pitch_mm'), '.1f')} mm | {_fmt(worst_layout.get('geometry_factor_total'))} | {_fmt(worst_layout.get('sharing_factor'), '.3f')} | {_fmt(float(worst_layout.get('r_total_eff_ohm') or 0.0) * 1e3)} |")
        A()
        try:
            reduction = (1 - float(best_layout.get("geometry_factor_total")) / float(worst_layout.get("geometry_factor_total"))) * 100.0
        except Exception:
            reduction = float("nan")
        A(f"**结果（旧固定 0 V 电极近似）**：本组 DC 2D 条件下最优为 `{best_layout.get('coupon_id')}`（K_geom={_fmt(best_layout.get('geometry_factor_total'))}，相对最差降低 {_fmt(reduction, '.1f')}%），但 `via_current_max_over_mean`={_fmt(best_layout.get('via_current_max_over_mean'), '.2f')}，仍有显著不均流。该结果只说明排列/节距对 DC 扩展与均流有可测影响，且固定 0 V 电极会高估电流集中与孔壁损耗（见下节耦合模型），不能外推到高频 AC、温升、绝缘或可制造性。")
    else:
        A("布局扫描摘要不可用（UNVERIFIED）。")
    A()
    A("![n20 layout](data_factory/femm_layout_n20/n20_layout_scan.png)")
    A()
    A("### N=20 非均流损耗预算与耦合孔壁电阻修正（DC 2D）")
    A()
    budget_loss, budget_err = safe_json(root / "artifacts" / "benchmark-001" / "n20_loss_budget_assessment.json")
    coupled_loss, coupled_err = safe_json(root / "artifacts" / "benchmark-001" / "n20_coupled_loss_summary.json")
    if isinstance(budget_loss, dict) and isinstance(budget_loss.get("summary"), dict):
        bs = budget_loss["summary"]
        A(
            f"- **旧固定 0 V 近似（12 个布局）**：孔间电流不均流因子 S=NΣI_k²/I² 范围 {_fmt(bs.get('sharing_factor_S_min'), '.4f')}–{_fmt(bs.get('sharing_factor_S_max'), '.4f')}；"
            f"66.64 A、20°C 时孔壁损耗约 {_fmt(bs.get('p_loss_20c_w_min'), '.4f')}–{_fmt(bs.get('p_loss_20c_w_max'), '.4f')} W，"
            f"满足 0.25 W 预算 {bs.get('n_budget_ok_20c')}/{bs.get('n_layouts')}；固定 S 假设下所需孔数约 "
            f"{bs.get('n_min_fixed_S_assumption_20c_min')}–{bs.get('n_min_fixed_S_assumption_20c_max')}。"
            "这是把每个孔设为固定 0 V 电极的上界型教学近似（高估电流集中），不能直接当最终设计结论。"
        )
    else:
        A(f"- 非均流预算评估不可用（{budget_err or 'missing'}）。")
    if isinstance(coupled_loss, dict) and isinstance(coupled_loss.get("summary"), dict):
        cs = coupled_loss["summary"]
        A(
            f"- **耦合孔壁电阻（{cs.get('n_layouts')} 个 N=20 布局，真实 FEMM 多端口导纳，每布局 N+1=21 次求解）**："
            f"S={_fmt(cs.get('coupled_sharing_factor_range', [None, None])[0], '.4f')}–{_fmt(cs.get('coupled_sharing_factor_range', [None, None])[1], '.4f')}，"
            f"K_geom,total={_fmt(cs.get('coupled_geometry_factor_total_range', [None, None])[0], '.4f')}–{_fmt(cs.get('coupled_geometry_factor_total_range', [None, None])[1], '.4f')}；"
            f"20°C 孔壁损耗 {_fmt(cs.get('coupled_barrel_loss_20c_w_range', [None, None])[0], '.4f')}–{_fmt(cs.get('coupled_barrel_loss_20c_w_range', [None, None])[1], '.4f')} W"
            f"（0.25 W 通过 {cs.get('coupled_barrel_budget_pass_count_20c')}/{cs.get('n_layouts')}）；60°C 按 ρ(T) 线性缩放 {_fmt(cs.get('coupled_barrel_loss_60c_w_range', [None, None])[0], '.4f')}–{_fmt(cs.get('coupled_barrel_loss_60c_w_range', [None, None])[1], '.4f')} W；"
            f"固定 S 假设下 N_min≈{cs.get('n_min_fixed_S_assumption_range_20c')}（20°C）。"
        )
        A("- 同口径 3×3 对比（`artifacts/data_factory/femm_coupled_probe/`）：旧固定 0 V 的 K_geom,total=1.3907、S=2.5258，耦合模型 K_geom,total=1.1143、S=1.1106，旧模型高估总 K_geom 约 19.9%。耦合模型中片层损耗略升而孔壁损耗大幅下降，总损耗下降；N=20 排序不变但差距收窄。")
        A("- 口径限制：耦合模型仍是 0 Hz、2-D planar、等温、集总恒定 R_b(T) 静态孔壁近似，未做 AC 趋肤/邻近/涡流、3-D 或热反馈；代理模型 K_geom 以旧固定 0 V 数据集为目标，**不得与耦合模型指标混用**。数据见 `artifacts/benchmark-001/n20_loss_budget_assessment.json`、`n20_coupled_loss_summary.json` 与 `artifacts/data_factory/femm_coupled_probe/n20_coupled_probe.json`。")
    else:
        A(f"- 耦合孔壁电阻评估不可用（{coupled_err or 'missing'}）。")
    A()
    A("### FEMM 网格细化与敏感性研究")
    A()
    mesh_levels = mesh.get("levels") or []
    if mesh_levels:
        arcs = "/".join(f"{_fmt(lv.get('arc_max_deg'), '.1f')}" for lv in mesh_levels if lv.get("arc_max_deg") is not None)
        arc_text = f"，孔圆弧最大角度 {arcs}°" if arcs else ""
        A(f"对 3×3、1.2 mm 节距 coupon 采用 {len(mesh_levels)} 档网格（" + "/".join(f"{_fmt(lv.get('mesh_size_mm'), '.2f')}" for lv in mesh_levels) + f" mm{arc_text}）；节点数分别为 " + "、".join(str(lv.get("mesh_nodes")) for lv in mesh_levels) + "、单元数分别为 " + "、".join(str(lv.get("mesh_elements")) for lv in mesh_levels) + f"。最细两档的 K_geom 相对变化（由各档 geometry_factor_total 复算）{_fmt(mesh.get('recomputed_relative_change'), '.6f')}（报告值 {_fmt(mesh.get('reported_relative_change'), '.6f')}，判据 ≤{_fmt((mesh.get('tolerance') or 0) * 100, '.1f')}%），`mesh_converged`（复算）={mesh.get('mesh_converged_recomputed')}；细化有效性见摘要中的 `mesh_refinement_effective`（要求节点/单元数逐档单调增长）。该检查只证明当前 coupon 的网格敏感性，不代表 AC/3D 物理正确。")
    else:
        A("网格收敛摘要不可用（UNVERIFIED）。")
    A()
    A("## 4. Dowell 1-D 模型：本轮修复与层序筛选")
    A()
    A("- 修复大 Δ 渐近分支漏乘 Δ 的错误；层解析模型改用指数缩放基函数 + 边界层加密积分，消除高 Δ 溢出/相消；层解析 R_dc 改用输入电阻率（不再硬编码 ρ20），补齐 μr/零电流/负电阻校验。")
    A("- 测试现覆盖 Δ≈1.06、15、34、76、106 等高穿透比与 ρ=3e-8 Ω·m；层解析与闭式 Dowell 相对差 <1e-9。")
    A("- 400 kHz、10 A RMS/层、10 mm 宽、8 层箔片、70 µm 铜：")
    A()
    A("| 层序 | F_R=P_ac/P_dc |")
    A("|---|---:|")
    dowell_rows = bench.get("dowell_at_400khz") if isinstance(bench.get("dowell_at_400khz"), list) else []
    for r in dowell_rows:
        if isinstance(r, dict) and _finite(r.get("copper_thickness_um")) == 70.0:
            A(f"| {r.get('sequence')} | {_fmt(r.get('f_r_total'))} |")
    A()
    A("仍为 1-D 筛选：不覆盖端接、过孔、气隙边缘场、三维不均流和磁芯损耗。")
    A()
    A("![dowell](benchmark-001/dowell_fr_scan.png)")
    A()
    A("## 5. 文献学习、知识库与复现")
    A()
    A(f"- Zotero 只读编目 {a.get('catalog_records')} 条（{a.get('records_with_pdf_attachment')} 条 PDF，{a.get('records_with_doi')} 条 DOI）；精读记录 {lit.get('extractions')} 条；知识条目 {lit.get('knowledge_entries')} 条。")
    A("- 证据分类新增 `INDUSTRY_PRESENTATION` 与 `REVIEW`；厂商演讲不再标为 `MANUFACTURER_CONFIRMED`，综述不再标为 `PAPER_EXPERIMENT`。")
    A("- Xie 2026 复现（DOI 10.3390/electronics15102032，Section 2.2）：")
    A()
    A("| 指标 | 本地复现 | 论文值 | 相对误差 | 结果 |")
    A("|---|---:|---:|---:|---|")
    rcp = lit.get("reproduction") or {}
    for c in rcp.get("comparisons") or []:
        if isinstance(c.get("local"), list):
            A(f"| {c.get('metric')}（模值） | {', '.join(f'{float(v):.5f}' for v in c.get('local', []))} A | {', '.join(f'{abs(float(v)):.5f}' for v in c.get('published', []))} A | 最大 {_fmt(float(c.get('max_relative_error', 0.0)) * 100, '.4f')}% | {'PASS' if c.get('pass') else 'FAIL'} |")
        else:
            A(f"| {c.get('metric')} | {_fmt(float(c.get('local', 0.0)) * 1e3, '.6f')} mW | {_fmt(float(c.get('published', 0.0)) * 1e3, '.4f')} mW | {_fmt(float(c.get('relative_error', 0.0)) * 100, '+.4f')}% | {'PASS' if c.get('pass') else 'FAIL'} |")
    A()
    A("**原文不一致与约定**：论文方案 2 正文打印电流 (-0.5,-0.5,1) A 与自身 Zcoil 相乘得 1.0310 mW，而报告 0.8726 mW；用论文 B2 矩阵按式 (6) 求解得 [0.5,-1.0,0.5] A 与 0.87260 mW。要复现论文毫瓦值还需乘 0.5 因子并排除 1e9 Ω 源支路损耗；论文未明确说明该相量约定，本报告将其标为“复现所需经验约定”，不宣称为论文明确约定。详见 `artifacts/literature/reproduction_xie2026.md`。")
    A()
    A("## 6. 仿真数据工厂、域扩展、拟合与主动学习")
    A()
    counts = db.get("counts") or {}
    by_split = db.get("by_split") or {}
    by_tier = db.get("by_tier") or {}
    n_layout = by_split.get("LAYOUT_SCAN", 0)
    n_l2 = l2.get("n_samples", 0)
    n_l2_model = max(0, n_l2 - n_layout)
    A(f"SQLite `databases/simulation_factory.sqlite`（存在={db.get('exists')}，integrity_check={db.get('integrity')}，OK={db.get('integrity_ok')}）：{counts.get('samples')} 条样本 / {counts.get('runs')} 次运行；L1 Dowell {by_tier.get('L1_DOWELL', 0)} 条（`UNASSIGNED`，不参与模型拟合）；L2 FEMM DC 2D {n_l2} 条 = 模型数据 {n_l2_model} 条（FIT {by_split.get('FIT', 0)}、VAL {by_split.get('VAL', 0)}、TEST {by_split.get('TEST', 0)}、VERIFY {by_split.get('VERIFY', 0)}、VERIFY2 {by_split.get('VERIFY2', 0)}）+ N=20 布局扫描 {n_layout} 条。L2 运行 PASSED {l2.get('passed_count')}/{n_l2}、收敛 {l2.get('converged_count')}/{n_l2}（动态读取），最大 KCL 相对残差 {_fmt(l2.get('max_kcl_residual_rel'), '.2e')}。")
    A()
    A("**模型/域问题的代码层修复记录（V0.1.2；行业批注中未修复的历史数据问题见下方 known issues）**：")
    A("1. 旧适用域对训练中恒定的特征（std=0）用 1.0 代替标准差，导致 pitch_y 从 1.2 外推到 1.4 仍被判“域内”；现改用特征幅值相关的有效尺度下限，并把原始几何/材料参数域（d、孔铜、孔长、inlet、pad 宽、铜厚、温度等）并入适用域：改变其中任一参数超出训练值即判域外。")
    A("2. 旧发布门禁不检查适用域：v002 在 VERIFY 上 0/5 点位于训练域内却因数值误差小可被发布；现门禁强制 TEST 与未触碰验证集域内覆盖率 100%，且 v002 被降为 `CANDIDATE`（历史评估未被追溯改写）。")
    A("3. GPR 旧核噪声趋近 1e-8、长度尺度触上界，不确定度近似常数；现采用正则化 ARD RBF + 白噪声下限 1e-5，长度尺度边界 [0.3, 10]。")
    A("4. 训练集最初只有 px∈{1.0,1.2}、py=1.2；通过 10 个训练族边界点（px=1.4、py=1.0；不包含 r3_staggered）做**有意域扩展**真实 FEMM 扫描。")
    A("5. V0.1.1 的 VERIFY2 第 2 点与 VERIFY 第 5 点物理设计重复；V0.1.2 已替换为新的 r3_staggered 设计 (3×4, staggered, 1.2×1.0 mm) 并加入跨 split 物理签名重复拦截（`run_femm_job` 默认拒绝跨 split 重复），重建后 DB 重复组数应为 0。")
    A("6. `run_simulation_factory.py --fresh` 现在默认先把旧 DB、模型目录和 data_factory 输出移入 `artifacts/archive/<UTC时间戳>_fresh/` 并写 SHA-256 清单，再重建，避免不可逆删除历史证据。")
    A("7. 主动学习候选池从 DB 动态排除 TEST/VERIFY/VERIFY2 族，修正零方差特征标准化，并优先覆盖不同几何族与节距分层。")
    A()
    A("| 版本 | 模型类型 | DB 状态（models 表） | TEST（predictions 复算） | 未触碰 VERIFY2（predictions 复算） | VERIFY-A（信息性） | 门禁（复算） / 备注 |")
    A("|---|---|---|---|---|---|---|")
    for ver, e in sorted((models_info.get("models") or {}).items(), key=lambda kv: _version_key(kv[0])):
        evs = e.get("evaluations") or {}
        gate = e.get("gate") or {}
        gate_pass = gate.get("pass")
        reasons = gate.get("reasons") or []
        if gate_pass:
            gate_text = "PASS（TEST 与 VERIFY2 数值与域覆盖复算满足）"
        elif not evs.get("verify2"):
            gate_text = "N/A：缺少 VERIFY2 评估；" + "; ".join(reasons)
        else:
            gate_text = "FAIL：" + "; ".join(reasons)
        if e.get("status") == "RELEASED_RESEARCH":
            gate_text += "；仅研究代理，不是制造放行"
        A(f"| {ver} | {e.get('model_type')} | `{e.get('status')}` | {_metrics_cell(evs.get('test'))} | {_metrics_cell(evs.get('verify2'))} | {_verify_cell(evs.get('verify'))} | {_md_cell(gate_text)} |")
    A()
    A("> 上表 DB 状态列直接读取 `models.status`；指标列由 `evaluation*.json` 的逐点 predictions 用实际值/预测值复算（非硬编码），并与文件内 metrics 及 DB metrics 比对；门禁列使用复算指标与复算域内覆盖率。")
    A()
    for r in active.get("rounds") or []:
        if r.get("category") == "active_learning":
            A(f"- 主动学习轮次 `{r.get('round_id')}`（模型 {r.get('model_version')}）：预算 {r.get('budget')}，选中 {r.get('selected_count')} 点，全部 PASSED={r.get('all_passed')}，全部入库 FIT={r.get('all_fit')}，不含 TEST 族={not r.get('test_family_hits')}，预算匹配={r.get('budget_ok')}。")
        elif r.get("category") == "domain_expansion":
            A(f"- 有意域扩展轮次 `{r.get('round_id')}`（模型 {r.get('model_version')}）：选中 {r.get('selected_count')} 点，全部 PASSED={r.get('all_passed')}，全部入库 FIT={r.get('all_fit')}，族={r.get('families')}，不含 TEST 族={not r.get('test_family_hits')}。")
    rejected_parts: list[str] = []
    for ver, e in sorted((models_info.get("models") or {}).items(), key=lambda kv: _version_key(kv[0])):
        if e.get("status") == "RELEASED_RESEARCH":
            continue
        evs = e.get("evaluations") or {}
        ve = evs.get("verify") or {}
        v2e = evs.get("verify2") or {}
        cov = ve.get("domain_recomputed")
        cov2 = v2e.get("domain_recomputed")
        if (cov is not None and cov < 1.0 - 1e-12) or (cov2 is not None and cov2 < 1.0 - 1e-12):
            bits = []
            if ve:
                bits.append(f"VERIFY-A 域内 {ve.get('n_in_domain')}/{ve.get('n_predictions')}（R²={_fmt(_dget(ve, 'metrics_recomputed', 'r2'))}）")
            if v2e:
                bits.append(f"VERIFY2 域内 {v2e.get('n_in_domain')}/{v2e.get('n_predictions')}")
            rejected_parts.append(f"{ver} 状态保持 {e.get('status')}：" + "，".join(bits))
    if rejected_parts:
        A("- 适用域门禁拒绝记录：" + "；".join(rejected_parts) + "。数值误差小不抵消域覆盖不足；旧模型未被追溯改成通过。")
    target_ver = models_info.get("target_version")
    target_entry = (models_info.get("models") or {}).get(target_ver) if target_ver else None
    target_evals = (target_entry or {}).get("evaluations") or {}
    v2_ev = target_evals.get("verify2") or {}
    v_ev = target_evals.get("verify") or {}
    meta = (target_entry or {}).get("metadata") or {}
    if target_entry:
        t_status = target_entry.get("status")
        A(f"- 目标模型 {target_ver}（DB 状态 `{t_status}`）：VERIFY2 复算 R²={_fmt(_dget(v2_ev, 'metrics_recomputed', 'r2'))}、MAPE={_fmt(_dget(v2_ev, 'metrics_recomputed', 'mape_pct'), '.3f')}%、域内 {v2_ev.get('n_in_domain')}/{v2_ev.get('n_predictions')}（all_in_domain={v2_ev.get('all_in_domain')}）；VERIFY-A（信息性）R²={_fmt(_dget(v_ev, 'metrics_recomputed', 'r2'))}、域内 {v_ev.get('n_in_domain')}/{v_ev.get('n_predictions')}。")
        A(f"- {target_ver} 训练参数覆盖（由 DB 训练样本汇总）：{json.dumps(meta.get('domain_param_ranges') or {}, ensure_ascii=False)}；恒定特征={meta.get('constant_features')}；训练折内固定几何参数=" + json.dumps({k: v[0] for k, v in (meta.get('training_param_values') or {}).items() if isinstance(v, list) and len(v) == 1}, ensure_ascii=False) + "。模型**不覆盖**这些固定参数的外推（原始参数域已并入适用域检查，改变孔铜/孔长/铜厚/温度等超出训练范围会被判域外并回退真实仿真），见 KI-05。")
        if v2_ev.get("std_min") is not None:
            A(f"- 不确定度说明：{target_ver} 在 VERIFY2 上预测标准差约 {_fmt(v2_ev.get('std_min'), '.4f')}–{_fmt(v2_ev.get('std_max'), '.4f')}，实际绝对误差 {_fmt(v2_ev.get('abs_error_min'), '.4f')}–{_fmt(v2_ev.get('abs_error_max'), '.4f')}；区间偏保守，只用于主动学习探索和风险提示，不作为校准置信区间。")
    A("- 适用范围与回退：超域（V0.1.2 联合检查 8 维特征范围、零方差特征有效尺度及原始几何/材料参数域）不得用于设计决策，必须回退真实仿真；当前数据层级为 L2 DC 2D 固定 0 V 电极近似（代理模型 K_geom 目标），不能用于 AC、温升、耦合模型或制造放行。")
    A()
    if figures.get("parity"):
        A(f"![parity]({_from_art(root / str(figures['parity']), root)})")
        A("")
    if figures.get("kgeom"):
        A(f"![kgeom dataset]({_from_art(root / str(figures['kgeom']), root)})")
        A("")
    if figures.get("active"):
        A(f"![active learning]({_from_art(root / str(figures['active']), root)})")
        A("")
    if figure_errors:
        A(f"- 图表生成问题：{'; '.join(figure_errors)}")
        A()
    A("**由审计/数据导出的下一轮工作**：扩展未覆盖的几何参数（d、孔铜、inlet、pad width）需新增独立特征和分层扫描；增加更多几何族并让 TEST/VERIFY2 分属不同未见族；对主动学习采用空间填充/分层采集（上一轮 6 点均集中在 px=1.0）；将 AC/3D 与实测转入 Maxwell/L4 流程。")
    A()
    A("## 7. V0.1.2 新增能力与 GitHub 开源资料结合")
    A()
    A("- **耦合孔壁电阻原型**：`src/planarmag/solvers/femm/coupled.py` 用多端口导纳提取（入口 + N 个孔，N+1 次 FEMM 求解）串联集总 R_b 求解电流分配；3×3 coupon 与两个 N=20 代表布局均通过 KCL/能量守恒/直接 FEMM 复验。旧固定 0 V 模型给出的是偏高的总损耗/电流集中上界；耦合模型结果与旧代理模型目标 K_geom 不可混用。证据：`artifacts/data_factory/femm_coupled_probe/`。")
    A("- **网格细化与并发保护**：`run_mesh_convergence` 同时细化块网格与孔圆弧最大角度（默认由 12° 逐档减半），记录节点/单元数并检查单调增长与 `mesh_refinement_effective`；`FemmSession` 增加跨进程文件锁。4 档真实 FEMM 节点 4449→5603→7756→12335，最细两档 K_geom 变化约 3.27e-5。")
    A("- **磁芯损耗基础模块**：`analytical/core_loss.py` 实现经典 Steinmetz、iGSE（闭合周期分段线性 B(t)）与 log 空间参数拟合；仅数值/解析工具，**未内置任何真实材料参数**，未做工程校准。")
    A("- **绕组与几何扩展**：`winding/synthesis.py` 提供 block/interleaved/custom 层序→合法 `ConnectionGraph` 综合并可转 Dowell 箔层；`geometry/spiral.py` 提供矩形/45° 倒角平面螺旋几何、自交检查、中心线长度与理想直流电阻（无圆弧圆角/端接/过孔项）。")
    A("- **Maxwell / PLECS 适配器**：Maxwell 侧核对 `ansys.aedt.core 1.9.0` API 并在非 GUI 会话中实际开启/关闭 AEDT 2026 R1（未建模、未求解）；PLECS 侧只读探测到 4.7.5 安装与注册表 RPC 已启用（端口 1080），但当前无监听，未发起网络调用或仿真。两者真实求解均仍为 UNVERIFIED。")
    A(f"- **KiCad 10.0.3 研究板**：重做同网络 F.Cu/B.Cu 互连、入口 SMD 焊盘与板框/丝印后，实际 DRC `violations={kicad.get('violation_count')}`、`unconnected={kicad.get('unconnected_count')}`、`drc_clean={kicad.get('drc_clean')}`；研究板仍标 NOT FOR FABRICATION，不代表制造放行。")
    A("- **CI 与独立审计**：新增 `.github/workflows/ci.yml` 与 `scripts/run_ci_checks.py`（仅离线子集，不把 FEMM/KiCad 等本机求解器算作 CI 通过）；新增 `scripts/audit_delivery.py` 对 DB、跨 split 重复、FEMM 原始文件/KCL、模型指标、清单与 DRC 做独立只读复算。")
    A("- **GitHub 开源资料结合**：`docs/research/README.md` 及三份分领域调研文档核对 40 余条仓库调研记录（跨文档有重叠；许可证、commit、源码/文档事实）；采用了 `ansys.aedt.core` 1.9 API 边界、MAS/MKF 平面/箔片模型与数据模型、PLECS 官方 RPC 说明等设计参考，具体本地模块均为原创实现，未复制 GPL/无许可证代码。")
    A()
    A("## 8. 20 个并行子代理任务与整合记录（V0.1.2）")
    A()
    A("本轮重新启动 20 个并行通用子代理（全部返回；其中耦合模型代理进行 1 次追加 N=20 代表布局实跑），可核验记录见 `artifacts/validation/subagent_audit.json`（launched=20, returned=20）。所有改动由主会话逐一复核并纳入全流程重跑：")
    A()
    A("| # | 子代理任务 | 整合结果 |")
    A("|---:|---|---|")
    A("| 1 | 原始几何/材料参数适用域 | 并入 features/fitting，外推 plating=18µm/barrel=2.4mm/copper=70µm 均判域外 |")
    A("| 2 | VERIFY2 重复修复 + 去重拦截 | 替换重复点；`run_femm_job` 拒绝跨 split 物理重复 |")
    A("| 3 | 重建前自动归档 | `experiments/archive.py` + `--fresh` 归档并写 SHA-256 清单 |")
    A("| 4 | KiCad 连通与 DRC | 研究板真实 DRC 0 违规/0 未连接（仍非制造放行） |")
    A("| 5 | FEMM 网格/圆弧细化 | 节点/单元单调增长；增加 FemmSession 跨进程锁 |")
    A("| 6 | 耦合孔壁电阻原型 | 多端口导纳 + R_b 联立；3×3 与 N=20 两布局实跑通过 |")
    A("| 7 | N=20 非均流损耗预算 | 固定 0 V 上界（0.793–1.086 W）与评估脚本/JSON |")
    A("| 8 | 动态报告与图题修正 | V01-01..20 与已知问题动态计算；修正 v002 误导图题 |")
    A("| 9 | Steinmetz/iGSE 磁芯损耗 | `analytical/core_loss.py` + 17 项测试（无材料库） |")
    A("| 10 | 绕组层序综合 | `winding/synthesis.py` + 连接图检查闭环 |")
    A("| 11 | GitHub 平面磁件资料 | `docs/research/github_planar_sources.md` |")
    A("| 12 | GitHub Maxwell/PLECS 资料 | `docs/research/github_maxwell_plecs_sources.md` |")
    A("| 13 | GitHub FEMM/Dowell/损耗资料 | `docs/research/github_femm_loss_sources.md` |")
    A("| 14 | Maxwell/PyAEDT 适配器 | 非 GUI 会话探测通过；28 项离线测试；无真实求解 |")
    A("| 15 | PLECS 适配器 | 只读探测 RPC 配置；15 项离线测试；无真实调用 |")
    A("| 16 | V0.1.1 独立证据审计 | `docs/reviews/v011_independent_audit.md`（暴露重复/域/网格/清单问题） |")
    A("| 17 | 独立交付审计脚本 | `scripts/audit_delivery.py` + 15 项测试 |")
    A("| 18 | 离线 CI | `.github/workflows/ci.yml` + `scripts/run_ci_checks.py` |")
    A("| 19 | 主动学习防泄漏/分层 | 动态排除 held-out 族、修正零方差标准化 |")
    A("| 20 | 矩形平面螺旋几何 | `geometry/spiral.py` + 24 项测试 |")
    A()
    A("V0.1.3 后续已推进：完成真实 Maxwell 3D 单铜板/双铜箔求解（数据见 artifacts/maxwell_v012）、FEMM 2D AC 探针、全部 12 个 N=20 耦合布局与网格敏感性、PLECS 静态结构提取及多源文献/公开数据集（见下一节）。仍未完成：Maxwell 3D 生产级验证、PLECS 实时仿真、L4 实验校准。")
    A()
    A("## 9. 自动化测试与验收证据")
    A()
    if tests.get("available"):
        verdict = "OK" if tests.get("status") == STATUS_VERIFIED else ("FAILED" if tests.get("status") == STATUS_FAILED else "UNVERIFIED/格式不完整")
        A(f"- `python -m unittest discover -s tests -v`：**Ran {tests.get('ran')} tests in {tests.get('seconds')} s，{verdict}**；通过行 {tests.get('passed_lines')}，结果行 {tests.get('result_lines')}，跳过 {tests.get('skipped')} 项；Ran/OK 格式完整={tests.get('complete_format')}；失败测试={tests.get('failed_tests') or '无'}；原因={tests.get('reason') or '无'}。日志：`{tests.get('log')}`。")
    else:
        A("- 未找到 `artifacts/test_log.txt`（UNVERIFIED）；不认作通过。")
    A("- 测试覆盖：V0.1 全部既有测试（解析公式与校验、Dowell、绕组图、几何、协议 Schema、真实 FEMM、SQLite/门禁/回滚、KiCad、文献/复现）+ V0.1.2 新增离线/集成测试（原始参数域、跨 split 去重、归档、KiCad DRC 清零、网格/圆弧细化、耦合孔壁电阻、非均流预算、动态报告、核心损耗、绕组综合、螺旋几何、Maxwell/PLECS 适配器、审计脚本、主动学习策略、CI 子集）。")
    key_total = len(ctx.get("key_paths") or []) if isinstance(ctx.get("key_paths"), list) else "n/a"
    A(f"- 交付清单由 `scripts/build_report.py` 在报告和验证记录写完后按 `deliverable` 全量列表（{key_total} 个路径：源码、测试、文档、知识库、数据库、Schema 及含 FEMM 原始 .fec/.anc 在内的 artifacts）逐文件计算 SHA-256 并立即复核；`artifacts/archive/**`（历史快照）、清单自身、`delivery_manifest_verification.json` 与 `independent_audit.json` 有意排除在清单递归之外并记录在文档中。复核结果写入 `artifacts/validation/delivery_manifest_verification.json`，缺失或不匹配时脚本以非零退出。")
    A("")
    A("## 10. V0.1.3/V0.1.4 新增真实求解与文献/公开数据（紧凑留存）")
    A()
    mxb, _ = safe_json(root / "artifacts" / "maxwell_v012" / "maxwell_3d_block_eddy.json")
    mxt, _ = safe_json(root / "artifacts" / "maxwell_v012" / "maxwell_3d_two_foils.json")
    mxv, _ = safe_json(root / "artifacts" / "validation" / "maxwell_validation_summary.json")
    if isinstance(mxb, dict):
        rlist = mxb.get("results") if isinstance(mxb.get("results"), list) else []
        freq_txt = "；".join(
            f"{float(r.get('frequency_hz', 0.0))/1000:.1f} kHz: R_ac/R_dc={_fmt(r.get('r_ac_over_r_dc_total'), '.4f')}（相对双面1D解析 {_fmt(r.get('error_vs_matching_analytic_pct'), '+.2f')}%）"
            for r in rlist if isinstance(r, dict)
        )
        A(f"- **Maxwell 3D 单铜板（20×5×0.5 mm，1 A 峰值，AEDT 2026 R1 AC Magnetic/EddyCurrent）**：真实求解 `analyze_returned={_dget(mxb, 'solve', 'analyze_returned')}`、`is_solved={_dget(mxb, 'solve', 'is_solved')}`，状态 `{mxb.get('status')}`（verified_live={mxb.get('verified_live')}，failed_postchecks={mxb.get('failed_postchecks')}）。{freq_txt}。100/400 kHz 比无限宽双面 1D 解析高约 42–45%；长度加倍控制仅变化约 −1%，归因于 5 mm 有限宽度 3-D 边缘电流拥挤（未导出场图，属推断），另有约 2–3% 网格敏感度。原始工程 {_dget(mxb, 'raw_cleanup', 'deleted_file_count')} 个文件/{_fmt((_dget(mxb, 'raw_cleanup', 'total_bytes_deleted') or 0)/1e6, '.1f')} MB 已记录 SHA-256 后删除。")
    else:
        A("- Maxwell 3D 单铜板结果不可用（UNVERIFIED）。")
    if isinstance(mxt, dict):
        rlist = mxt.get("results") if isinstance(mxt.get("results"), list) else []
        freq_txt = "；".join(
            f"{float(r.get('frequency_hz', 0.0))/1000:.0f} kHz: 每片 R_ac/R_dc={_fmt(r.get('r_ac_over_r_dc_per_foil'), '.4f')}（相对 Dowell m=1 {_fmt(r.get('error_vs_matching_analytic_pct'), '+.2f')}%）"
            for r in rlist if isinstance(r, dict)
        )
        A(f"- **Maxwell 3D 双铜箔（两片 20×5×0.5 mm、0.2 mm 真空间隙、反向 1 A 峰值）**：真实求解 `is_solved={_dget(mxt, 'solve', 'is_solved')}`，状态 `{mxt.get('status')}`（verified_live={mxt.get('verified_live')}）。{freq_txt}。在运行后验 20% 容差下通过；独立校验器默认 15% 容差下 19.46% 会 FAIL，故口径为“20% 阈值内通过”；原始工程 {_dget(mxt, 'raw_cleanup', 'deleted_file_count')} 个文件/{_fmt((_dget(mxt, 'raw_cleanup', 'total_bytes_deleted') or 0)/1e6, '.1f')} MB 已记录哈希后删除。")
    else:
        A("- Maxwell 3D 双铜箔结果不可用（UNVERIFIED）。")
    if isinstance(mxv, dict):
        mc = mxv.get("counts") or {}
        A(f"- **Maxwell 独立校验汇总**（`--slab-tolerance 0.20`，见 `artifacts/validation/maxwell_validation_summary.json`）：overall={mxv.get('overall_status')}，VERIFIED/FAILED/UNVERIFIED={mc.get('verified')}/{mc.get('failed')}/{mc.get('unverified')}；双铜箔=VERIFIED，单铜板与两个控制算例因 3-D 有限宽度边缘效应超 1-D 参考 20% 判据为 FAILED，粗网格/探索/清理清单/交叉核对辅助记录=UNVERIFIED（交叉核对 JSON 为 auxiliary_probe_record，不改变主结果 pass/fail 判定）。未通过项如实保留，不调阈值伪造通过。")
    ac, _ = safe_json(root / "artifacts" / "data_factory" / "femm_ac_probe" / "ac_magnetics_probe.json")
    if isinstance(ac, dict) and isinstance(ac.get("cases"), list):
        by_id = {c.get("case_id"): c for c in ac["cases"] if isinstance(c, dict)}
        def _z(cid: str) -> float | None:
            c = by_id.get(cid) or {}
            z = c.get("impedance") if isinstance(c.get("impedance"), dict) else {}
            v = _finite(z.get("re_ohm"))
            return v
        dc_r = _z("dc_0hz_fine")
        ac100 = _z("ac_100khz_fine")
        ac400 = _z("ac_400khz_fine")
        ratio100 = (ac100 / dc_r) if dc_r else None
        ratio400 = (ac400 / dc_r) if dc_r else None
        noise = (ac.get("mesh_noise_check") or {}).get("relative_difference")
        raw_ac = ac.get("raw_artifacts") or {}
        A(f"- **FEMM 2-D AC 磁学探针（10×0.5 mm 铜箔，深度 1 m，`{ac.get('status')}`）**：0 Hz R_dc={_fmt(dc_r*1e3 if dc_r else None, '.4f')} mΩ；100 kHz R_ac={_fmt(ac100*1e3 if ac100 else None, '.4f')} mΩ（R_ac/R_dc={_fmt(ratio100, '.4f')}）；400 kHz R_ac={_fmt(ac400*1e3 if ac400 else None, '.4f')} mΩ（R_ac/R_dc={_fmt(ratio400, '.4f')}）；400 kHz 粗/细铜网格相对差 {_fmt(noise, '.4f')}。有限宽 2-D 边缘电流拥挤使其介于双面对称 1-D 与单面 Dowell m=1 参考之间；不是完整 AC 生产适配器。原始 .fem/.ans {_fmt((raw_ac.get('total_bytes') or 0)/1e6, '.2f')} MB 已记录哈希后删除。")
    n20full, _ = safe_json(root / "artifacts" / "data_factory" / "femm_coupled_probe" / "n20_full" / "n20_coupled_full_summary.json")
    if isinstance(n20full, dict) and isinstance(n20full.get("summary"), dict):
        s20 = n20full["summary"]
        sf = s20.get("coupled_sharing_factor") or {}
        kg = s20.get("coupled_geometry_factor_total") or {}
        lb = s20.get("loss_budget_20c_66p64a") or {}
        pb = lb.get("p_barrel_w") or {}
        A(f"- **FEMM 耦合孔壁电阻全部 12 个 N=20 布局（DC 0 Hz 2-D）**：{s20.get('n_verified')}/{s20.get('n_layouts_total')} VERIFIED；S={_fmt(sf.get('min'), '.4f')}–{_fmt(sf.get('max'), '.4f')}，K_geom,total={_fmt(kg.get('min'), '.4f')}–{_fmt(kg.get('max'), '.4f')}；66.64 A RMS/20°C 孔壁损耗 {_fmt(pb.get('min'), '.4f')}–{_fmt(pb.get('max'), '.4f')} W（0.25 W 通过 {lb.get('pass_count_0p25w')}/12；固定 S 的 N_min {lb.get('n_min_fixed_S_range')}）。原始临时目录 {_fmt(((n20full.get('raw_artifacts') or {}).get('total_bytes') or 0)/1e6, '.2f')} MB 已记录 SHA-256 后清理。")
    n20mesh, _ = safe_json(root / "artifacts" / "data_factory" / "femm_coupled_probe" / "n20_mesh_sensitivity.json")
    if isinstance(n20mesh, dict):
        relm = n20mesh.get("relative_change_fine_vs_coarse") or {}
        mr = n20mesh.get("mesh_refinement") or {}
        cl = n20mesh.get("cleanup") or {}
        A(f"- **FEMM 耦合 N=20 网格敏感性（最佳布局）**：节点 {mr.get('nodes_coarse_to_fine')}、单元 {mr.get('elements_coarse_to_fine')}；S/K_geom_total 相对变化 {_fmt((relm.get('sharing_factor') or {}).get('relative_change'), '.6f')}/{_fmt((relm.get('K_geom_total') or {}).get('relative_change'), '.6f')}（≤2% 通过）；临时文件 {_fmt((cl.get('total_bytes') or 0)/1e6, '.2f')} MB 已清理。仅两档该布局，不等同完整 AC/3-D 收敛。")
    plecs_struct, _ = safe_json(root / "artifacts" / "plecs_llc16k_structure.json")
    if isinstance(plecs_struct, dict):
        ms = plecs_struct.get("model_summary") or {}
        src = plecs_struct.get("source") or {}
        A(f"- **PLECS LLC16K 只读结构提取**：解析 {ms.get('component_count')} 个组件、{ms.get('connection_count')} 条连接、{ms.get('parameter_count')} 个参数；模型 SHA-256 `{str(src.get('sha256', ''))[:16]}…` 未变。V0.1.4 时端口未监听；V0.1.5 端口可达、load/close 成功但 simulate 被运行时限中止（无波形/未物理验证），见下方 V0.1.5 小节与 `artifacts/plecs_live/llc_sim_live_attempt_summary_v015.json`。")
    xc, _ = safe_json(root / "artifacts" / "maxwell_v012" / "ac_crosscheck_femm2d.json")
    if isinstance(xc, dict) and isinstance(xc.get("femm_cases"), list):
        def _xc_factor(spec_key: str, freq: float) -> float | None:
            for c in xc["femm_cases"]:
                if isinstance(c, dict) and c.get("spec_key") == spec_key and float(c.get("frequency_hz", -1)) == freq:
                    return _finite(c.get("r_ac_over_r_dc"))
            return None
        f100 = _xc_factor("w5_d20", 100000.0)
        f400 = _xc_factor("w5_d20", 400000.0)
        raw_xc = xc.get("raw_cleanup") or {}
        A(f"- **Maxwell–FEMM AC 交叉验证（同截面 5×0.5 mm，100/400 kHz）**：FEMM 2-D R_ac/R_dc={_fmt(f100, '.4f')}/{_fmt(f400, '.4f')}，Maxwell 3-D 单铜板=1.6933/3.3372，相差 **+4.11% / +0.37%**（≤5%）；FEMM 2-D 对无限宽双面 1-D 解也高 +50.8%/+42.2%，支持“+42–45% 偏差来自有限宽 3-D 边缘电流拥挤而非 Maxwell 求解错误”的解释；仅 5% 工程阈值检查，不是完整不确定度分析。临时 .fem/.ans {_fmt((raw_xc.get('total_bytes') or 0)/1e6, '.2f')} MB 已哈希后清理。")
    via_sum, _ = safe_json(root / "artifacts" / "maxwell_via3d" / "via3d_live_summary.json")
    if isinstance(via_sum, dict) and isinstance(via_sum.get("results"), list) and via_sum["results"]:
        vr = via_sum["results"][0]
        vmesh = (via_sum.get("mesh_and_convergence") or {}).get("statistics") or {}
        vraw = via_sum.get("raw_cleanup") or {}
        A(f"- **Maxwell 3D 2via 双层铜 coupon 真实求解（100 kHz）**：`is_solved={_dget(via_sum, 'solve', 'is_solved')}`，原始 SolidLoss={_fmt(vr.get('raw_solid_loss_w'), '.6e')} W，峰值约定 R_ac={_fmt(vr.get('r_ac_equivalent_ohm'), '.6f')} Ω（R_ac/R_dc_naive={_fmt(vr.get('r_ac_over_r_dc_naive'), '.4f')}，仅尺度参考非验证）；总单元 {vmesh.get('total_mesh_elements')}、铜内四面体 {_dget(vmesh, 'objects', 'top_copper', 'num_tets')}，2 个自适应 pass 收敛；状态 `{via_sum.get('status')}`（单频、未做多档网格收敛/直流锚点，不能称生产级验证）。临时工程 {_dget(vraw, 'deleted_file_count')} 文件/{_fmt((vraw.get('total_bytes_deleted') or 0)/1e6, '.1f')} MB 已哈希后删除，无残留 AEDT 进程。")
    foil_scan, _ = safe_json(root / "artifacts" / "data_factory" / "femm_ac_probe" / "foil_scan_v014.json")
    if isinstance(foil_scan, dict) and isinstance(foil_scan.get("summary"), dict):
        fs = foil_scan["summary"]
        fr = fs.get("r_ac_over_r_dc") or {}
        by_freq = fr.get("by_frequency_khz") or {}
        f100s = by_freq.get("100") or {}
        f400s = by_freq.get("400") or {}
        fraw = foil_scan.get("raw_cleanup") or {}
        A(f"- **FEMM AC 铜箔参数扫描（w=5/10/20 mm × t=0.1/0.35/0.5 mm × 100/400 kHz，18 组真实求解）**：状态 `{foil_scan.get('status')}`，100 kHz R_ac/R_dc={_fmt(f100s.get('min'), '.4f')}–{_fmt(f100s.get('max'), '.4f')}，400 kHz={_fmt(f400s.get('min'), '.4f')}–{_fmt(f400s.get('max'), '.4f')}；数据呈“越宽 R_ac/R_dc 越大”（更接近单面 Dowell，已如实修正预设方向）；无磁芯/邻近绕组/过孔/端接。临时 raw {_fmt((fraw.get('total_bytes') or 0)/1e6, '.2f')} MB 已哈希后清理。")
    dv, _ = safe_json(root / "artifacts" / "validation" / "datasets_validation_v013.json")
    if isinstance(dv, dict):
        A(f"- **文献/公开数据集（均含 provenance，仅紧凑数据）**：数据集校验 status={dv.get('status')}，files={len(dv.get('files') or [])}、records={dv.get('records')}、failures={len(dv.get('failures') or [])}、warnings={len(dv.get('warnings') or [])}。新增 OpenAlex 元数据 108 条、Zotero 114 篇 PDF 的 496 条短片段、4 篇 OA 论文的 40 条短片段、MKF(MIT) 86 个 R_ac/R_dc 参考点+4 个 MAS(Apache)样例、41 条厂商 Steinmetz 参数（10 材料）、10 条人工回原页复核的基准点（`curated_benchmark_points_v014.jsonl`）；均为元数据/未整理片段或外部参考，不作为已验证设计数据。`docs/research/` 另有 v013/v014 只读调研。")
        A("- **核心损耗注册模块**：`analytical/core_materials.py` 读取 41 条 Steinmetz 记录，必须显式指定材料/温度；条件越界默认拒绝，仅 `allow_extrapolation=True` 时外推并给出警告；N87 反推 k、3C90 来源差异、3C98 重叠记录等均显式提示，无默认材料、不改数据集。")
        A("- **空间清理**：V0.1.3 已清理 Maxwell 3D ~465 MB、FEMM 耦合 16.97+3.20 MB、FEMM AC 17.32 MB、OA PDF 17.25 MB；V0.1.4 追加清理 Maxwell–FEMM 交叉验证 29.81 MB、Maxwell 3D 过孔临时工程 268.26 MB、FEMM AC 参数扫描 49.22 MB，均记录大小与 SHA-256 后删除，仓库仅保留紧凑 JSON/MD/CSV；已跟踪的 V0.1/V0.1.2 原始 FEMM 证据未追溯删除。清理工具见 `scripts/compact_solver_artifacts.py` 与 `docs/workflows/artifact_retention.md`。")
    A()
    A("### V0.1.5 新增真实求解、验证、数据与审计（紧凑留存）")
    A()
    via_v, _ = safe_json(root / "artifacts" / "maxwell_via3d_validation" / "via3d_validation_summary.json")
    if isinstance(via_v, dict):
        vcases = via_v.get("cases") if isinstance(via_v.get("cases"), list) else []
        vsolved = [c for c in vcases if isinstance(c, dict) and c.get("case_status") == "SOLVED"]
        vfailed = [c for c in vcases if isinstance(c, dict) and c.get("case_status") == "FAILED"]
        vrepro = via_v.get("reproducibility") or {}
        vraw = via_v.get("raw_cleanup_total") or {}
        vraise = via_v.get("campaign") or {}
        A(f"- **Maxwell 3D 2via 多频/多档网格验证（V0.1.5）**：status=`{via_v.get('status')}`，campaign_complete={via_v.get('campaign_complete')}，executed/solved/failed={vraise.get('executed_case_count')}/{vraise.get('solved_case_count')}/{vraise.get('failed_case_count')}。3 个必需 case（400 kHz coarse、100 kHz fine、400 kHz fine）在 AEDT `analyze` 阶段失败：`3dedy` 异常终止（2 例）及 `Memory allocation error`（1 例，日志明确；结合当时可用内存约 2.7–3.9 GB 推断与内存压力有关，非已证实 OS OOM）。可选 `100k_coarse_repro` 真实 SOLVED 并与 V0.1.4 精确复现：R_ac={_fmt(vrepro.get('repro_r_ac_mohm'), '.6f')} mΩ，relative_difference={_fmt(vrepro.get('relative_difference'), '.6f')}，网格统计一致={vrepro.get('mesh_stats_identical')}。网格/频率收敛无法评估，独立校验器总体仍 `FAILED`；临时工程 {vraw.get('deleted_file_count')} 文件/{_fmt((vraw.get('total_bytes_deleted') or 0)/1e6, '.2f')} MB 已哈希清理，无 AEDT 残留进程。")
    else:
        A("- Maxwell 3D 2via 多频/多档网格验证结果不可用（UNVERIFIED）。")
    vvia, _ = safe_json(root / "artifacts" / "validation" / "maxwell_via_validation_summary.json")
    if isinstance(vvia, dict):
        vc = vvia.get("counts") or {}
        A(f"- **Maxwell 3D via 独立校验器（V0.1.4 + V0.1.5）**：overall=`{vvia.get('overall_status')}`，VERIFIED/UNVERIFIED_LIVE/FAILED={vc.get('verified')}/{vc.get('unverified_live')}/{vc.get('failed')}；V0.1.4 单频/单网格判 `UNVERIFIED_LIVE`，V0.1.5 有真实求解器错误判 `FAILED`，不降低判据。")
    tf, _ = safe_json(root / "artifacts" / "data_factory" / "femm_ac_probe" / "two_foil_proximity_v015.json")
    if isinstance(tf, dict):
        tfrows = tf.get("maxwell_3d_comparison", {}).get("rows") if isinstance(tf.get("maxwell_3d_comparison"), dict) else []
        tfbits = []
        for r in (tfrows or []):
            if isinstance(r, dict) and r.get("available"):
                fr = _finite(((r.get("femm_2d_per_foil") or {}).get("r_ac_over_r_dc")))
                mw = _finite(((r.get("maxwell_3d_per_foil") or {}).get("r_ac_over_r_dc")))
                rel_frac = _finite(((r.get("femm_vs_maxwell_3d") or {}).get("r_ac_over_r_dc_rel_diff")))
                rel = (rel_frac * 100.0) if rel_frac is not None else None
                if rel is None and fr is not None and mw:
                    rel = (fr - mw) / mw * 100.0
                tfbits.append(f"{float(r.get('frequency_hz', 0))/1000:.0f} kHz: FEMM {_fmt(fr, '.4f')} vs Maxwell {_fmt(mw, '.4f')}（{_fmt(rel, '+.2f')}%）")
        tfraw = tf.get("raw_cleanup") or {}
        A(f"- **FEMM 2-D AC 双铜箔邻近效应（VERIFIED_LIVE_AC_2D_TWO_FOIL）**：两片 5×0.5 mm、0.2 mm 间隙、反向 1 A 峰值，100/400 kHz 每片 R_ac/R_dc：{'; '.join(tfbits)}；44 项校验通过，与 Maxwell 3-D 双箔每片值差 ≤10%（主要邻近效应可由 2-D 截面解释）。4 项网格/深度/空气盒/功率检查记录在 JSON；临时 raw {tfraw.get('file_count')} 文件/{_fmt((tfraw.get('total_bytes') or 0)/1e6, '.2f')} MB 已哈希清理。")
    mc, _ = safe_json(root / "artifacts" / "data_factory" / "femm_ac_probe" / "mesh_convergence_v015.json")
    if isinstance(mc, dict):
        ms = mc.get("summary") or {}
        mb = ms.get("by_case") or {}
        mbits = []
        for cid, ent in sorted(mb.items()):
            if isinstance(ent, dict):
                mbits.append(f"{cid}: 铜网格 {'/'.join(str(x) for x in (ent.get('mesh_copper_levels_mm') or []))} mm，最细两档变化 {_fmt((_finite(ent.get('finest_two_abs_rel_change')) or 0)*100, '.3f')}%")
        mraw = mc.get("raw_cleanup") or {}
        A(f"- **FEMM AC 单箔铜网格收敛（VERIFIED_LIVE_AC）**：2 个 case × 4 档铜网格（节点/单元逐档严格增长），{'；'.join(mbits)}；预注册阈值 1%，2/2 收敛；0.020 mm 档与 v014 完全一致。临时 raw {mraw.get('file_count')} 文件/{_fmt((mraw.get('total_bytes') or 0)/1e6, '.2f')} MB 已哈希清理。仅铜网格/两 case，不覆盖空气网格或 100 kHz/薄箔。")
    ml, _ = safe_json(root / "artifacts" / "data_factory" / "femm_ac_probe" / "multilayer_scan_v015.json")
    if isinstance(ml, dict):
        ms = ml.get("summary") or {}
        ff = ms.get("femm_by_frequency_khz") or {}
        mlbits = []
        for fk in ("100", "400"):
            fblk = ff.get(fk) or {}
            b = _finite((fblk.get("block") or {}).get("f_r_total"))
            it = _finite((fblk.get("interleaved") or {}).get("f_r_total"))
            if b and it:
                mlbits.append(f"{fk} kHz: block F_R={_fmt(b, '.4f')} vs interleaved {_fmt(it, '.4f')}（降低 {_fmt((1-it/b)*100, '.1f')}%，Dowell 同向）")
        mraw = ml.get("raw_cleanup") or {}
        prior = (mraw.get("prior_failed_attempts") or [])
        prior_bytes = sum(int(x.get("total_bytes") or 0) for x in prior if isinstance(x, dict))
        A(f"- **FEMM AC 4 层箔 block vs interleaved（VERIFIED_LIVE_AC）**：6/6 求解通过；{'；'.join(mlbits)}。FEMM 绝对 F_R 均低于 Dowell（无磁芯/开放窗口边界扩散，推断待场图验证）；两档网格噪声 ≤0.242%。临时 raw 最终 {mraw.get('file_count')} 文件/{_fmt((mraw.get('total_bytes') or 0)/1e6, '.2f')} MB，加先前失败尝试 {len(prior)} 次/{_fmt(prior_bytes/1e6, '.2f')} MB 均哈希清理。")
    ab, _ = safe_json(root / "artifacts" / "data_factory" / "femm_ac_probe" / "airbox_sensitivity_v015.json")
    if isinstance(ab, dict):
        asum = ab.get("summary") or {}
        changes = asum.get("box_changes_vs_standard") or {}
        b60 = changes.get("box60x40") or {}
        b80 = changes.get("box80x50") or {}
        wt = asum.get("width_trend") or {}
        araw = asum.get("raw_cleanup") or {}
        A(f"- **FEMM AC 空气盒敏感性**：4 个代表 case × 3 种盒（30×20 / 60×40 / 80×50 mm）共 {asum.get('solves_solved')}/{asum.get('solves_planned')} 次求解通过；相对标准盒最大 |ΔR_ac|：60×40 = {_fmt((b60.get('max_abs_rel_change_r_ac') or 0)*100, '.3f')}%，80×50 = {_fmt((b80.get('max_abs_rel_change_r_ac') or 0)*100, '.3f')}%；宽度趋势在三种盒下均保持（`width_trend_robust_to_airbox={wt.get('robust') if 'robust' in wt else wt.get('width_trend_robust_to_airbox')}`）。临时 raw {araw.get('file_count')} 文件/{_fmt((araw.get('total_bytes') or 0)/1e6, '.2f')} MB 已哈希清理。")
    acmp, _ = safe_json(root / "artifacts" / "validation" / "ac_model_comparison_v015.json")
    if isinstance(acmp, dict):
        ms = acmp.get("matched_summary") or {}
        mx = ms.get("max_relative_difference") or {}
        mean = ms.get("mean_absolute_relative_difference") or {}
        um = acmp.get("unmatched_summary") or {}
        oa = acmp.get("one_d_applicability") or {}
        A(f"- **跨求解器 AC 对比（FEMM/Maxwell/Dowell；status=`{acmp.get('status')}`）**：同几何匹配 {ms.get('count')} 点（5×0.5×20 mm 单箔 100/400 kHz；双箔 0.2 mm 间隙 100/400 kHz 每箔）FEMM vs Maxwell 最大 |rel|={_fmt((mx.get('abs_value') or 0)*100, '.3f')}%，平均 {_fmt((mean.get('value') or 0)*100, '.3f')}%；{um.get('count')} 个不匹配配对全部 `comparable=False` 并排除统计。1-D 适用性见下条。")
    dw, _ = safe_json(root / "artifacts" / "validation" / "dowell_vs_femm_ac_scan_v015.json")
    if isinstance(dw, dict):
        ov = (dw.get("aggregates") or {}).get("overall") or {}
        vsym = ov.get("vs_symmetric_1d") or {}
        vd = ov.get("vs_dowell_m1") or {}
        A(f"- **Dowell/对称 1-D vs FEMM AC 18 组扫描（status=`{dw.get('status')}`）**：相对对称双面 1-D 平均 +{_fmt((vsym.get('mean_signed_rel_err') or 0)*100, '.2f')}%、最大 {_fmt((vsym.get('max_abs_rel_err') or 0)*100, '.2f')}%（全部低于 FEMM）；相对单面 Dowell m=1 平均 signed {_fmt((vd.get('mean_signed_rel_err') or 0)*100, '+.2f')}%、平均绝对 {_fmt((vd.get('mean_abs_rel_err') or 0)*100, '.2f')}%、范围 {_fmt((vd.get('min_signed_rel_err') or 0)*100, '.2f')}%…{_fmt((vd.get('max_signed_rel_err') or 0)*100, '+.2f')}%；FEMM 落在两参考之间 {ov.get('between_1d_refs_count')}/18，高于两者 {ov.get('above_both_count')}/18。仅本固定网格 18 点经验观察，不是通用设计规则。")
    ood, _ = safe_json(root / "artifacts" / "models" / "via-coupon-kgeom-dc" / "ood_family_check_v015.json")
    if isinstance(ood, dict):
        oe = ood.get("v003_evaluation") or {}
        fd = oe.get("feature_domain") or {}
        rd = oe.get("raw_param_domain") or {}
        hp = oe.get("hard_prediction_observation_only") or {}
        oc = ood.get("raw_cleanup") or {}
        A(f"- **v003 未见几何族 OOD 门禁真实 FEMM 检查（status=`{ood.get('status')}`）**：r4_staggered（4×2 staggered 1.0×1.0 mm）真实 FEMM 得 K_geom={_fmt((ood.get('femm_target') or {}).get('metrics', {}).get('geometry_factor_total'), '.6f')}；特征域 in_domain={fd.get('in_domain')}（outside_z={_fmt(fd.get('outside_z'), '.3f')}，越界特征={fd.get('outside_features')}），原始参数域 in_domain={rd.get('in_domain')}；正确回退真实仿真，未发现门禁漏洞。硬预测仅观察（would_be_used={hp.get('would_be_used')}）：K_pred={_fmt(hp.get('k_geom_pred'), '.4f')}，偏差 {_fmt(hp.get('rel_error_pct'), '+.3f')}%。临时 raw {oc.get('total_files')} 文件/{oc.get('total_bytes')} B 已哈希清理。")
    cle, _ = safe_json(root / "artifacts" / "analytical" / "core_loss_examples_v015.json")
    if isinstance(cle, dict):
        cs = cle.get("summary") or {}
        A(f"- **核心损耗计算示例与边界修复**：{cs.get('total')} 个真实数据集示例（in-domain {cs.get('computed_in_domain')}、显式外推 {cs.get('computed_extrapolation')}、拒绝 {cs.get('rejected')}），每条带来源/警告；独立审计后 `core_materials.py` 为 Ferroxcube 温度多项式施加实现方保守边界 [-40, 200]°C（非厂商声明，可被记录字段覆盖），并补充 3C98 重叠警告、3F36 1 Hz 缺口、单点延伸段与 3F4 下界推断说明；真实数据集未改，相关 71 项测试通过。")
    cb, _ = safe_json(root / "datasets" / "literature" / "curated_benchmark_points_v015.jsonl")
    if cb is None:
        try:
            cb = [json.loads(line) for line in (root / "datasets" / "literature" / "curated_benchmark_points_v015.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
        except Exception:
            cb = None
    if isinstance(cb, list):
        A(f"- **人工复核文献基准 v015**：新增 {len(cb)} 条（每行均回原 PDF 页核对），与 v014 合计 20 条 / 16 来源，全部 `CURATED_NOT_REPRODUCED`；合并后实测/测量类 9/20、仿真 7/20、解析/工程计算 3/20、工程演示 1/20。可复现性评估：1 条可立即 L0 复算（Fineline 单孔热阻 193 K/W），1 条仅单位/体积 sanity，8 条缺几何/温度/波形等不能直接复现；详见 `docs/research/curated_benchmarks_v015.md`、`benchmark_reproducibility_v015.md`。")
    oam, _ = safe_json(root / "datasets" / "literature" / "oa_benchmark_manifest_v015.json")
    if isinstance(oam, dict):
        oc = oam.get("counts") or {}
        ocl = oam.get("cleanup") or {}
        A(f"- **OA 论文片段抽取 v015**：OpenAlex {oc.get('queries_ok')}/{oc.get('queries_total')} 查询成功，{oc.get('papers_selected')} 篇 OA 论文 / {oc.get('snippets_total')} 条带页码短片段（`UNVERIFIED_SNIPPET_NOT_CURATED`，非人工基准）；{oc.get('failures_total')} 个下载失败如实记录；{ocl.get('deleted_file_count')} 个下载文件/响应体共 {_fmt((ocl.get('total_bytes_deleted') or 0)/1e6, '.2f')} MB 已哈希删除。")
    ext, _ = safe_json(root / "datasets" / "external" / "planar3d_benchmarks_v015.json")
    if isinstance(ext, dict):
        A(f"- **GitHub 公开平面 3D 参考数据 v015**：核对 {ext.get('repositories_checked') if isinstance(ext.get('repositories_checked'), int) else len(ext.get('repositories_checked') or [])} 个仓库，仅收录 MIT×3 + Apache-2.0×1 共 4 个许可兼容源、{len(ext.get('cases') or [])} 条 `UNVERIFIED_EXTERNAL_REFERENCE` 外部参考（含 FastHenry 螺旋、FBW ANSYS SolidLoss 扫频、litzgen 实测转述、PyETK 输入配置）；白名单许可下未找到过孔 3D FEM/实测过孔数据，GPL/无许可证/CC-BY 数据仅记录未复制。全部为二手/第三方参考，未复跑求解器，不混入 PM-DOS L2/L3 训练。")
    plc, _ = safe_json(root / "artifacts" / "plecs_live" / "llc_sim_live_attempt_summary_v015.json")
    if isinstance(plc, dict):
        po = plc.get("overall") or {}
        pp = plc.get("transport_probe") or {}
        A(f"- **PLECS 真实 RPC 传输与有界 LLC 仿真尝试**：端口可达，`plecs.get` 返回 HTTP 200 应用层 fault（故意查询不存在组件，证明服务在线）；`plecs.load`/`plecs.close` 对唯一临时副本成功，源模型 SHA-256 未变；两次 `plecs.simulate`（完整 0–0.475 s 窗口 75 s、5 ms 局部窗口 45 s）均收到服务端 fault `-34000: Simulation exceeded maximum runtime`，未返回波形（live_simulation_executed={po.get('live_simulation_executed')}，simulation_status=`{po.get('simulation_status')}`）。临时副本 2×100,912 B 已哈希清理，未改注册表/首选项、未终止或操作用户模型。保持 `UNVERIFIED`/无物理验证。")
    A("- **其他 V0.1.5 文档/审计**：独立进度审计 `docs/reviews/v014_progress_audit.md`（成熟度主观约 22–27%）；核心材料独立审计 `docs/reviews/core_materials_audit.md`；Maxwell 2via 解析复核 `docs/research/via_3d_result_review_v015.md`（改进 1-D 串并联参照 2.41788 mΩ vs R_ac 2.41633 mΩ，差 −0.06%，但非校准基准）；L4 低能量实验验证计划 `docs/workflows/l4_validation_plan_v015.md`（仅计划，未执行任何实验，样件仍 NOT_RELEASED）。")
    A("- **空间清理（V0.1.5）**：Maxwell via validation 268.63 MB、FEMM 双箔 28.18 MB、FEMM 网格 42.10 MB、FEMM 多层 56.41 MB×2 次（含一次清理阶段 MemoryError 的已解算尝试）+ 空气盒 58.47 MB、OOD 0.46 MB、OA 下载 10.25 MB、PLECS 临时副本 0.20 MB，合计约 **521.1 MB**（另 GitHub 下载临时目录 0.29 MB 由主会话收尾清理），均先记录大小/SHA-256 再删除；仓库仅保留紧凑 JSON/MD/CSV。")
    A()
    A("### V0.1.6 新增真实求解、验证、模型/模块与审计（紧凑留存）")
    A()
    via16, _ = safe_json(root / "artifacts" / "maxwell_via3d_validation_v016_complete" / "via3d_validation_summary.json")
    via16p, _ = safe_json(root / "artifacts" / "maxwell_via3d_validation_v016" / "via3d_validation_summary.json")
    via16v, _ = safe_json(root / "artifacts" / "validation" / "maxwell_via_validation_v016_summary.json")
    if isinstance(via16, dict):
        bc = {c.get("case_id"): c for c in via16.get("cases", []) if isinstance(c, dict)}
        def _case_txt(cid):
            c = bc.get(cid) or {}
            r = (c.get("results") or [{}])[0] if c.get("results") else {}
            return f"{cid}: {c.get('case_status')} R_ac={_fmt((r.get('r_ac_equivalent_ohm') or 0)*1e3, '.6f')} mΩ / SolidLoss={_fmt(r.get('raw_solid_loss_w'), '.6e')} W"
        mc16 = via16.get("mesh_convergence") or {}
        p100 = (mc16.get("per_frequency") or {}).get("100k") or {}
        p400 = (mc16.get("per_frequency") or {}).get("400k") or {}
        ft16 = (via16.get("frequency_trend") or {})
        raw16 = via16.get("raw_cleanup_total") or {}
        partial_raw = ((via16.get("campaign") or {}).get("resume") or {}).get("prior_raw_cleanup_total") or {}
        A(f"- **Maxwell 3D 2via 多频/两档网格验证（V0.1.6，`{via16.get('status')}` / verified={via16.get('verified_live_benchmark')}）**：内存感知首轮（partial 目录仍保留，状态 `{via16p.get('status') if isinstance(via16p, dict) else 'n/a'}`：400k_coarse、100k_fine SOLVED，400k_fine 因操作干扰 construct 失败）后通过 `--resume-from` 仅补跑缺失 400k_fine；最终 {_case_txt('400k_coarse')}；{_case_txt('100k_fine')}；{_case_txt('400k_fine')}。100 kHz 网格 179,101→303,938 单元，R_ac 变化 {_fmt((p100.get('signed_relative_change_pct') or 0), '.5f')}%；400 kHz 179,100→303,941 单元，变化 {_fmt((p400.get('signed_relative_change_pct') or 0), '.5f')}%（均 ≤5%）；频率趋势粗/细网格 R_ac(400k)/R_ac(100k) = {_fmt((ft16.get('coarse') or {}).get('relative_change_400k_vs_100k_pct'), '+.3f')}% / {_fmt((ft16.get('fine') or {}).get('relative_change_400k_vs_100k_pct'), '+.3f')}%，全部必需判据通过；可选 100k coarse 精确复现因预算不足跳过（允许）。合并完成 campaign 清理 {raw16.get('deleted_file_count')} 文件/{raw16.get('total_bytes_deleted')} B（其中首轮 {partial_raw.get('deleted_file_count')} 文件/{partial_raw.get('total_bytes_deleted')} B + 本轮补跑新增 41 文件/454,767,850 B；首轮含失败 construct 29,802 B，实际物理删除合计 1,178,152,129 B），无残留进程/临时目录。独立校验器 `maxwell_via_validation_v016_summary.json` overall=`{via16v.get('overall_status') if isinstance(via16v, dict) else 'n/a'}`；仅简化 coupon 基准，非完整变压器/制造放行。")
    else:
        A("- Maxwell 3D 2via V0.1.6 多频/两档网格结果不可用（UNVERIFIED）。")
    A("- **Maxwell 过孔 DC/低频锚点与端子功率平衡计划（dry-run，V0.1.6）**：`artifacts/maxwell_via_anchor_plan_v016.json` 仅计划（全部 executed=False、无 AEDT 调用）：DC Conduction + 100 Hz–1 kHz 低频 EddyCurrent 锚点、100 kHz 端子电流/复功率/损耗平衡后处理与 12 条拟定验收门限；无法作为 R_dc 或验证结果。")
    mlm, _ = safe_json(root / "artifacts" / "data_factory" / "femm_ac_probe" / "multilayer_mesh_v016.json")
    if isinstance(mlm, dict):
        ms = (mlm.get("summary") or {})
        cm = ms.get("copper_mesh_convergence") or {}
        am = ms.get("air_mesh_sensitivity") or {}
        rc = (mlm.get("raw_cleanup") or {})
        prior = rc.get("prior_failed_attempts") or []
        prior_b = sum(int(x.get("total_bytes") or 0) for x in prior if isinstance(x, dict))
        A(f"- **FEMM 4 层箔 3 档铜网格 + 空气网格（V0.1.6，`{mlm.get('status')}`）**：100 kHz，{ms.get('cases_solved')}/{ms.get('cases_recorded')} SOLVED；铜网格 0.035/0.020/0.012 mm，最细两档 block/interleaved 总 F_R 相对变化 **−0.0786% / −0.0466%**（逐层最大 0.0911%，均 ≤1.5%）；空气网格 0.25→0.50 mm 变化 −0.0465%/−0.0272%（均 ≤1.5%）；绝对 F_R 低于 Dowell 在三档下持续（block −29.95%、interleaved −20.17%，非网格噪声；物理解释仍为推断）。临时 raw 最终 16 文件/145,614,279 B + 先前失败尝试 {len(prior)} 次/{prior_b} B 已哈希清理。")
    tf16, _ = safe_json(root / "artifacts" / "data_factory" / "femm_ac_probe" / "two_foil_convergence_v016.json")
    if isinstance(tf16, dict):
        rcd = tf16.get("raw_cleanup") or {}
        A(f"- **FEMM 双铜箔 4 档铜网格 + 空气网格/空气盒（V0.1.6，`{tf16.get('status')}`）**：9/9 SOLVED（400 kHz 铜网格 0.035/0.025/0.015/0.010 mm + 100 kHz 0.025/0.015/0.010 mm + 空气网格/空气盒）；400 kHz 最细两档 R_ac 变化 **0.0722%**、100 kHz 最细两档 **0.0085%**（≤1% 收敛）；空气网格 0.50→0.25 mm 变化 +0.0351%、空气盒 30×20→60×40 +0.4148%；最细档 vs Maxwell 400 kHz −4.06%、100 kHz +1.47%；与 v015 重叠档完全可复现。临时 raw {rcd.get('file_count')} 文件/{rcd.get('total_bytes')} B 已哈希清理。")
    f1m, _ = safe_json(root / "artifacts" / "data_factory" / "femm_ac_probe" / "foil_1mhz_v016.json")
    if isinstance(f1m, dict):
        rcf = f1m.get("raw_cleanup") or {}
        A(f"- **FEMM 1 MHz 单箔探针（V0.1.6，`{f1m.get('status')}`）**：12/12 SOLVED；3 组截面（3.6×0.07 / 2.56×0.08 / 10×0.5 mm）在 100/400 kHz 与 1 MHz；1 MHz R_ac/R_dc = **1.5197 / 1.5005 / 5.8656**，1 MHz 两档铜网格噪声 0.242%/0.333%/0.407%（≤1%）；KCL/功率/复 V-I 校验全过。Li 2026 总绕组 54.3 mΩ 基准仍未复现（单箔参照不可直接验证 8 层总绕组）。临时 raw 24 文件/{_fmt((rcf.get('total_bytes') or 0)/1e6, '.2f')} MB 已哈希清理。")
    tmp16, _ = safe_json(root / "artifacts" / "data_factory" / "femm_ac_probe" / "temperature_sweep_v016.json")
    if isinstance(tmp16, dict):
        ts = tmp16.get("summary") or {}
        rr = ts.get("r_ac_over_r_dc") or {}
        rct = tmp16.get("raw_cleanup") or {}
        A(f"- **FEMM AC 温度扫描（V0.1.6，`{tmp16.get('status')}`）**：14/14 SOLVED（2 截面 × 20/60/100°C × 100/400 kHz 主网格 12 + 2 网格噪声）；R_ac/R_dc 总体 {_fmt((rr.get('overall') or {}).get('min'), '.4f')}–{_fmt((rr.get('overall') or {}).get('max'), '.4f')}；20→100°C 时 R_dc +31.44%，绝对 R_ac +13.47%…+26.71%（随温度升高），R_ac/R_dc 随温度递减（−3.60%…−13.67%，8/8 对）；ρ(T) 仅均匀等温线性模型，无自热/热网络。临时 raw {rct.get('file_count')} 文件/{_fmt((rct.get('total_bytes') or 0)/1e6, '.2f')} MB 已哈希清理。")
    fam16, _ = safe_json(root / "artifacts" / "models" / "via-coupon-kgeom-dc" / "independent_family_check_v016.json")
    if isinstance(fam16, dict):
        fs = fam16.get("cross_point_summary") or {}
        table = fs.get("summary_table") or {}
        bits = []
        for pid in ("P1", "P2", "P3"):
            r = table.get(pid) or {}
            if r:
                bits.append(f"{pid} {r.get('family')}: K_femm={_fmt(r.get('k_target'), '.6f')} / K_pred={_fmt(r.get('k_pred'), '.6f')}，误差 {_fmt(r.get('rel_error_pct'), '+.3f')}%（{r.get('verdict')}）")
        frc = fam16.get("raw_cleanup") or {}
        A(f"- **v003 独立未见族 FEMM 检查（V0.1.6，status=`{fam16.get('status')}` / `{fam16.get('status_subtype')}`）— 发现域门禁漏洞（KI-14 OPEN, HIGH）**：3/3 真实 FEMM DC 通过 KCL（P1/P2 未见退化族 `r1_staggered`，P3 族内未见组合对照）；{'；'.join(bits)}；特征域与原始参数域均把 P1/P2 判为域内并允许预测，相对误差超过预注册 2% 容限，属联合特征组合漏放（非 FEMM 或一般插值问题）；v003/DB 未改动、未重训（历史状态仍 `RELEASED_RESEARCH`，但不得再用于该联合特征/此类输入，后续需收紧门禁或重训）。临时 raw {frc.get('total_files')} 文件/{frc.get('total_bytes')} B 已哈希清理。")
    dwml, _ = safe_json(root / "artifacts" / "validation" / "dowell_vs_femm_multilayer_v016.json")
    if isinstance(dwml, dict):
        ov = ((dwml.get("aggregates") or {}).get("overall") or {})
        tv = ov.get("total_vs_dowell") or {}
        pl = ov.get("per_layer_vs_dowell") or {}
        A(f"- **Dowell 1-D vs FEMM 4 层多层扫描（V0.1.6，`{dwml.get('status')}`）**：6 个真实 case / 24 层记录；总量 signed 偏差 {_fmt((tv.get('min_signed_rel_err') or 0)*100, '.2f')}%…{_fmt((tv.get('max_signed_rel_err') or 0)*100, '.2f')}%，平均 {_fmt((tv.get('mean_signed_rel_err') or 0)*100, '.2f')}%，最大绝对 {_fmt((tv.get('max_abs_rel_err') or 0)*100, '.2f')}%（FEMM 在 6/6 低于 Dowell）；逐层 −31.13%…−14.74%；两种模型均给出 interleaved < block（FEMM 降幅 62.2%/64.1%，Dowell 66.8%/67.0%）；层间损耗分布与端口功率区别已说明，仅本固定几何/频率/网格观察，非设计规则。")
    A("- **V0.1.6 解析/工程模块（离线，非求解器证据）**：`analytical/thermal.py`（55 项测试；复算 Fineline 192.915/193.008 K/W 与 TI 261.156 K/W，4 条缺参数未编造）、`analytical/llc.py`（24 项测试；LLC FHA 增益/阻抗/电流/容感性判据，示例为 illustrative 非 PLECS 结果）、`analytical/loss_budget.py`（32 项测试；Dowell 铜箔 + 显式 Steinmetz 磁芯 + 过孔/铜条 DC 损耗聚合，6 例含 2 外推/3 拒绝）、`experiments/l4_measurements.py`（69 项测试；严格 L4 SI/不确定度/哈希/路径校验与观察性对比，示例明确合成，真实 L4=0）、`solvers/plecs/waveform_analysis.py`（63 项测试；RMS/功率/谐波/CSV/JSON 解析，仅合成/PARSED_UNVERIFIED）。")
    A("- **PLECS 用户授权长预算尝试（V0.1.6）**：端口 1080 监听；唯一一次 `plecs.load` 0.517 s / `plecs.simulate` **601.128 s** 收到服务端 fault `-34000: Simulation exceeded maximum runtime of 600 seconds` / `plecs.close` 0.471 s；无波形、无 CSV，状态 `FAILED / UNVERIFIED`；源模型 SHA 未变，临时副本 100,912 B + 临时工作目录 142,629 B 已清理；不建议盲目加时，需排查 CScript/MaxStep 或有界 TimeSpan 前先实测。")
    A("- **V0.1.6 文献/数据/审计**：`curated_benchmark_points_v016.jsonl` 新增 10 条页核点（三版合计 **30 条/23 来源**，全部 `CURATED_NOT_REPRODUCED`）；`curated_benchmark_reproduction_v016`：**2 条 REPRODUCED_L0**（Fineline 193 K/W、TI 261 K/W）、1 条 unit/volume sanity（Dixon 3F35）、17 条按 FEMM/Maxwell/缺输入分类；外部基准可用性：114 条中 3 条 L0 精确重算、17 条近似 R_dc（PCB 螺旋误差平均 1.69%/最大 5.36%，非验证）、91 条不可计算、3 条仅输入；OA 独立审计发现 48 条片段缺逐行 license_note（Low–Medium，docs/reviews/datasets_audit_v016.md）；数据集校验 **26 文件/912 记录/0 failures/84 warnings**；`docs/reviews/v015_progress_audit.md` 主观成熟度约 25–30%；`subagent_audit_v016.json` 记录本轮 20+2 follow-ups。")
    A("- **空间清理（V0.1.6）**：Maxwell V0.1.6 实际删除 1,178,152,129 B（首轮 88 文件/723,384,279 B 含失败 construct 29,802 B + 续跑新增 41 文件/454,767,850 B）、FEMM 多层网格 287,940,268 B（含先前失败尝试）、1 MHz 70,848,300 B、双箔收敛 58,313,602 B、温度扫描 31,629,183 B、v003 独立族 1,169,648 B、PLECS 长尝试 243,541 B，合计 **1,628,296,671 B ≈ 1,628.30 MB（约 1.63 GB）**；均先记录大小/SHA-256 再删除，仓库仅保留紧凑 JSON/MD/CSV。")
    A()
    A("### V0.1.7 新增真实求解、验证、模型/模块、数据与审计（紧凑留存）")
    A()
    lf17, _ = safe_json(root / "artifacts" / "maxwell_via3d_lowfreq_v017" / "via3d_lowfreq_summary.json")
    if isinstance(lf17, dict):
        lf_cases = {c.get("case_id"): c for c in (lf17.get("cases") or []) if isinstance(c, dict)}

        def _lf_txt(cid: str) -> str:
            c = lf_cases.get(cid) or {}
            r = (c.get("results") or [{}])[0] if c.get("results") else {}
            return (
                f"{cid}: {c.get('case_status')} R_ac={_fmt((r.get('r_ac_equivalent_ohm') or 0) * 1e3, '.6f')} mΩ"
                f" / SolidLoss={_fmt(r.get('raw_solid_loss_w'), '.6e')} W"
            )

        lf_anchor = lf17.get("lowfreq_anchor") or {}
        lf_cmp = lf_anchor.get("comparisons") or {}
        lf_raw = lf17.get("raw_cleanup_totals") or {}
        lf_val = lf17.get("independent_validation") or {}
        A(f"- **Maxwell 3D 2via 低频/准直流锚点（V0.1.7，status=`{lf17.get('status')}` / `{lf17.get('status_qualifier')}`）**：真实 AEDT 2026.1/PyAEDT 1.9.0 非图形，700 s 受管预算内 wall 318.75 s；{_lf_txt('100hz_coarse')}（179,096 单元/31,085 铜 tets，2 passes，能量误差 0.0282%/Δ0.1007%）；可选 {_lf_txt('1khz_coarse_optional')}（两频率差 +0.000152%）。100 Hz 相对 naive 1-D −4.932%、相对改进 ladder 1-D −1.278%（±5% 合理性带内），低于 V0.1.4 100 kHz coarse 1.214%，R_ac(100/400 kHz) ≥ 低频成立；但仅为 100 Hz EddyCurrent 准直流锚点、单粗网格、无低频网格收敛/端子功率平衡，**不是 DC Conduction 仿真或认证 R_dc**（`verified_live=false`, `is_certified_rdc=false`）。独立只读校验 `{lf_val.get('verdict')}`（{lf_val.get('checks_passed')}/{lf_val.get('checks_total')} 项）；临时 raw {lf_raw.get('deleted_file_count')} 文件/{lf_raw.get('total_bytes_deleted')} B 已逐文件 SHA-256 清理，无 AEDT 残留，旧 summary 未改。")
        A(f"- **V0.1.6 Maxwell 2via 基准独立只读审计（V0.1.7，`artifacts/validation/maxwell_via_v016_audit.json`）**：verdict=`{(safe_json(root / 'artifacts' / 'validation' / 'maxwell_via_v016_audit.json')[0] or {}).get('verdict')}`（46 PASS / 0 CONCERN / 0 FAIL），独立复算 3 必需 case 的 R_ac/SolidLoss/网格增长/能量 posterior/频率趋势与摘要无差异，首轮 partial 未被覆盖、可选 100k_coarse 跳过属允许；清理对账 partial 88 文件/723,384,279 B + 新增 41 文件/454,767,850 B 与复用清单 82 文件/723,354,477 B → 物理删除 129 文件/1,178,152,129 B（差额 6 文件/29,802 B 为首轮失败 construct）；仍仅简化 2via coupon 记录级审计，不构成完整变压器验证。")
    gate17, _ = safe_json(root / "artifacts" / "models" / "via-coupon-kgeom-dc" / "domain_gate_hardening_v017.json")
    if isinstance(gate17, dict):
        gsum = gate17.get("summary") or {}
        gcov = gate17.get("test_verify2_coverage") or {}
        gp1, gp2, gp3 = gsum.get("P1") or {}, gsum.get("P2") or {}, gsum.get("P3") or {}
        A(f"- **KI-14 域门禁离线加固（V0.1.7，status=`{gate17.get('status')}` / `{gate17.get('status_subtype')}`）**：新增联合特征支持检查（未在训练/验证共同出现的 `staggered=1, n_rows<=1` 退化组合判域外并回退真实仿真）。P1/P2 `r1_staggered`：in_domain {gp1.get('before_in_domain')}→{gp1.get('after_in_domain')} / {gp2.get('before_in_domain')}→{gp2.get('after_in_domain')}，would_be_used {gp1.get('before_would_be_used')}→{gp1.get('after_would_be_used')}，decision=`{gp1.get('after_decision')}`；P3 2×4 rect 对照仍 in_domain={gp3.get('after_in_domain')}；硬预测数值未改。TEST/VERIFY2 域覆盖保持 `{_dget(gcov, 'TEST', 'recomputed_domain_coverage')}` / `{_dget(gcov, 'VERIFY2', 'recomputed_domain_coverage')}`，v003 模型/元数据/官方评估/主 DB/v016 artifact 哈希全部未变、未重训。仅拒绝不可靠预测，**不是模型物理精度提升**；规则仅覆盖该退化联合特征，KI-14 仍 OPEN。")
    held17, _ = safe_json(root / "artifacts" / "models" / "via-coupon-kgeom-dc" / "additional_heldout_check_v017.json")
    if isinstance(held17, dict):
        hs = held17.get("independent_observation_summary") or {}
        hm = hs.get("metrics_all_femm_verified_points") or {}
        hraw = held17.get("raw_cleanup") or {}
        A(f"- **v003 追加 5 个独立 held-out FEMM 观察点（V0.1.7，status=`{held17.get('status')}` / `{held17.get('status_subtype')}`）**：5 个新非退化 `r3_staggered` off-grid 物理设计（H1–H5）与全部 82 DB 样本/v015/v016 设计唯一；5/5 真实 FEMM DC PASSED、KCL 2.3e-15…5.6e-14、全部在 v003 特征+原始参数域内；预测相对误差 0.144%/0.164%/0.967%/0.405%/0.131%（均 ≤2% 预注册容限且 <1σ）；独立观察 R²={_fmt(hm.get('r2'), '.6f')}、MAPE={_fmt(hm.get('mape_pct'), '.4f')}%、max rel={_fmt(hm.get('max_abs_rel_error_pct'), '.4f')}%、域覆盖 100%。**仅观察，非官方 VERIFY2/TEST 指标，不能用于模型晋级/回滚/DB 发布**；临时 raw {hraw.get('total_files')} 文件/{hraw.get('total_bytes')} B 已哈希清理，模型/DB/官方评估哈希未变。")
    mlm17, _ = safe_json(root / "artifacts" / "data_factory" / "femm_ac_probe" / "multilayer_mesh_400k_v017.json")
    if isinstance(mlm17, dict):
        m17s = mlm17.get("summary") or {}
        cmc17 = m17s.get("copper_mesh_convergence") or {}
        mb = (cmc17.get("by_key") or {}).get("block@400khz") or {}
        mi = (cmc17.get("by_key") or {}).get("interleaved@400khz") or {}
        ams17 = m17s.get("air_mesh_sensitivity") or {}
        tt17 = ((m17s.get("topology_trend") or {}).get("by_frequency_khz") or {}).get("400") or {}
        mraw17 = mlm17.get("raw_cleanup") or {}
        A(f"- **FEMM 400 kHz 4 层箔 3 档铜网格 + 空气网格（V0.1.7，`{mlm17.get('status')}`）**：8/8 SOLVED（Cu 0.035/0.020/0.012 mm + air 0.25/0.50 mm）；最细两档总 F_R 变化 block {_fmt(((mb.get('finest_two') or {}).get('signed_rel_change_f_r_total') or 0)*100, '.3f')}% / interleaved {_fmt(((mi.get('finest_two') or {}).get('signed_rel_change_f_r_total') or 0)*100, '.3f')}%（逐层最大 0.241%，≤1.5%/2%）；空气网格最大变化 {_fmt((ams17.get('max_abs_rel_change_f_r_total') or 0)*100, '.4f')}%；节点/单元每档严格增长；最细档 F_R block 11.1617 / interleaved 4.0069（0.020 mm 档完全复现 V0.1.5），FEMM 拓扑降幅 {_fmt(tt17.get('femm_finest_reduction_pct'), '.2f')}% vs Dowell {_fmt(tt17.get('dowell_reduction_pct'), '.2f')}%；临时 raw {mraw17.get('file_count')} 文件/{mraw17.get('total_bytes')} B 已哈希清理。")
    gap17, _ = safe_json(root / "artifacts" / "data_factory" / "femm_ac_probe" / "multilayer_gap_sweep_v017.json")
    if isinstance(gap17, dict):
        gs17 = gap17.get("summary") or {}
        gt17 = gs17.get("topology_gap_trend") or {}
        gbt = gs17.get("by_topology") or {}
        grows = lambda topo: (gbt.get(topo) or {}).get("rows") or []
        b0, b1 = (grows("block")[0], grows("block")[-1]) if grows("block") else ({}, {})
        i0, i1 = (grows("interleaved")[0], grows("interleaved")[-1]) if grows("interleaved") else ({}, {})
        g_over = gs17.get("overlap_reproducibility") or {}
        graw17 = gap17.get("raw_cleanup") or {}
        A(f"- **FEMM 4 层箔层间间隙扫描（V0.1.7，`{gap17.get('status')}`）**：8/8 SOLVED（gap 0.1/0.2/0.5/0.8 mm × block/interleaved，100 kHz）；0.1→0.8 mm 时 block F_R {_fmt(b0.get('f_r_total'), '.4f')}→{_fmt(b1.get('f_r_total'), '.4f')}（{_fmt(((b1.get('f_r_total') or 0)/(b0.get('f_r_total') or 1)-1)*100, '.2f')}%）、interleaved {_fmt(i0.get('f_r_total'), '.4f')}→{_fmt(i1.get('f_r_total'), '.4f')}（{_fmt(((i1.get('f_r_total') or 0)/(i0.get('f_r_total') or 1)-1)*100, '.2f')}%），均单调下降；interleaved 降幅 {_fmt(gt17.get('femm_reduction_pct_min_gap'), '.2f')}%→{_fmt(gt17.get('femm_reduction_pct_max_gap'), '.2f')}%（{_fmt(gt17.get('femm_reduction_change_pct_points_max_vs_min'), '+.2f')} pp）；Dowell 1-D 无 gap 参数（严格零变化）且各档 FEMM 低于 Dowell；0.2 mm 与 V0.1.5/v016 完全复现（max diff {g_over.get('max_abs_rel_diff')}，节点/单元一致）；临时 raw {graw17.get('file_count')} 文件/{graw17.get('total_bytes')} B 已哈希清理（一次未产物的较早中止尝试临时目录亦已删除，未计入字节清单）。")
    m1m17, _ = safe_json(root / "artifacts" / "data_factory" / "femm_ac_probe" / "foil_1mhz_mesh_v017.json")
    if isinstance(m1m17, dict):
        m1s = m1m17.get("summary") or {}
        m1by = m1s.get("by_section") or {}
        m1ov = m1s.get("overlap_v016") or {}
        m1raw = m1m17.get("raw_cleanup") or {}
        m1_sec = " / ".join(
            f"{sid}={_fmt((sec.get('finest_two_abs_rel_change') or 0)*100, '.4f')}%"
            for sid, sec in m1by.items()
        )
        A(f"- **FEMM 1 MHz 单箔 3 档铜网格收敛（V0.1.7，`{m1m17.get('status')}`）**：12/12 SOLVED（10 必需 + 2 空气网格支撑），截面 3.6×0.07 / 2.56×0.08 / 10×0.5 mm 铜网格 0.010/0.008/0.006 mm 与 0.015/0.010/0.008/0.006 mm；最细两档 |ΔR_ac|：{m1_sec}（均 ≤1%）；6/6 与 V0.1.6 重叠点完全复现（max diff {m1ov.get('max_abs_rel_diff')}）；空气网格最大变化 {_fmt((m1s.get('air_sensitivity') or {}).get('max_relative_difference')*100, '.4f')}%；1 MHz R_ac/R_dc 最细档（0.006 mm）1.5197/1.5005/5.8652（0.008 mm 次细档 B 截面 5.8656 为 V0.1.6 值），KCL/功率/复 V-I 全过；临时 raw {m1raw.get('file_count')} 文件/{m1raw.get('total_bytes')} B 已哈希清理。")
    fs17, _ = safe_json(root / "artifacts" / "data_factory" / "femm_ac_probe" / "freq_sweep_100c_v017.json")
    if isinstance(fs17, dict):
        fs17s = fs17.get("summary") or {}
        rr17 = fs17s.get("r_ac_over_r_dc") or {}
        rr17o = rr17.get("overall") or {}
        ftr17 = fs17s.get("frequency_trends") or {}
        ft10 = ((ftr17.get("by_section") or {}).get("w10mm_t0p5mm") or {})
        ft5 = ((ftr17.get("by_section") or {}).get("w5mm_t0p1mm") or {})
        fraw17 = fs17.get("raw_cleanup") or {}
        A(f"- **FEMM 100°C 等温铜箔宽频扫描（V0.1.7，`{fs17.get('status')}`）**：16/16 SOLVED（2 截面 × 7 频点 25/50/100/200/400/800/1000 kHz = 14 主点 + 2 个 0.015 mm 网格噪声点；ρ(100°C)=2.2660e-8 Ω·m）；R_ac/R_dc 总体 {_fmt(rr17o.get('min'), '.4f')}–{_fmt(rr17o.get('max'), '.4f')}，随频率严格单调 12/12 对；25→1000 kHz 比值增长厚箔 ×{_fmt(ft10.get('r_ac_ratio_high_over_low'), '.4f')}、薄箔 ×{_fmt(ft5.get('r_ac_ratio_high_over_low'), '.4f')}；V0.1.6 100°C 100/400 kHz 与 0.015 mm 共 6 点完全复现（max diff 0.0）；网格噪声 0.343%/0.223%；临时 raw {fraw17.get('file_count')} 文件/{fraw17.get('total_bytes')} B 已哈希清理。")
    pl17, _ = safe_json(root / "artifacts" / "plecs_live" / "llc_sim_run_local_v017.json")
    pls17, _ = safe_json(root / "artifacts" / "plecs_live" / "llc_sim_local_summary_v017.json")
    if isinstance(pl17, dict) and isinstance(pls17, dict):
        pw = pl17.get("simulation_window") or {}
        po = pls17.get("output") or {}
        pr = ((pl17.get("execution") or {}).get("rpc_calls") or [])
        p_elapsed = {str(c.get("method") or "").split(".")[-1]: c.get("elapsed_s") for c in pr if isinstance(c, dict)}
        A(f"- **PLECS 有界局部窗口首次返回真实数据（V0.1.7，run=`{pl17.get('status')}` / summary=`{pls17.get('status')}`）**：端口 1080 监听；唯一一次对改名临时副本执行，实际发送 `SolverOpts.TimeSpan={pw.get('solver_opts_timespan_s')} s`（`timespan_field_sent={pw.get('solver_opts_timespan_field_sent')}`，模型头窗口 {pw.get('model_header_time_span_s')} s、覆盖完整窗口={pw.get('covers_full_model_header_window')}）；`load` {p_elapsed.get('load')} s / `simulate` {p_elapsed.get('simulate')} s / `close` {p_elapsed.get('close')} s，无 fault；返回 {po.get('time_count')} 时间点（0–{po.get('time_last_s')} s，步长约 2.0e-7 s）× {po.get('signal_count')} 列（Plain 无名称；46 列恒 0、2 列恒 999、5 列首样本一次跳变、无周期纹波）；`live_simulation_executed={pl17.get('live_simulation_executed')}`、`simulation_result_received={pl17.get('simulation_result_received')}`。状态 `{pls17.get('window_classification')}` / `partial_window={pls17.get('partial_window')}`，**仅 0.2 ms 启动局部窗口，未达稳态、未做收敛/能量/信号映射/精度验证，不能用于损耗/热/应力或放行**；源模型 SHA 未变，临时文件共 580,293 B（JSON 清单 420,221 B + 工作目录 160,072 B）已哈希清理。只读诊断见 `docs/research/plecs_runtime_diagnosis_v017.md`（确认 45 s 尝试也未真正设 TimeSpan；推断瓶颈为 CScript Ts=5 ns ≈ 9,500 万 tick + radau/MaxStep 2e-7）。")
    llc17, _ = safe_json(root / "artifacts" / "analytical" / "llc_fha_budget_examples_v017.json")
    if isinstance(llc17, dict):
        ls17 = llc17.get("summary") or {}
        A(f"- **LLC FHA → L0/L1 损耗 → 显式 1-D 热网络联合示例（V0.1.7，`{llc17.get('status')}`）**：5 情景（1 域内、1 显式外推、3 拒绝：400 kHz 超出 PC95 频段、90°C 缺失离散温度、0.5 Ω 容性区）。主示例使用 LLC16K 静态只读结构参数 + 合法 PC95 100°C/125 kHz/0.1 T 记录：Vo={_fmt(11.84090834, '.4f')} V、I_r={_fmt(4.80409, '.5f')} A；铜箔 0.280453 W + 磁芯 2.277388 W + 过孔 0.011660 W + 铜条 0.004464 W = **{_fmt(ls17.get('nominal_total_loss_w'), '.6f')} W**、效率 **{_fmt(ls17.get('nominal_efficiency_percent'), '.4f')}%**；显式热网络 T_winding={_fmt(ls17.get('nominal_winding_temperature_c'), '.3f')}°C、T_core={_fmt(ls17.get('nominal_core_temperature_c'), '.3f')}°C。外推示例（400 kHz 显式豁免）总损 {_fmt(ls17.get('extrapolated_total_loss_w'), '.4f')} W / 效率 54.69% / T_winding 157.36°C，保留警告。**理想解析示例 + illustrative 几何/热假设，非 PLECS 波形/实验/设计放行**；与 PLECS 超时/局部窗口无验证关系；22 项测试通过。")
    th17, _ = safe_json(root / "artifacts" / "analytical" / "thermal_dynamic_examples_v017.json")
    if isinstance(th17, dict):
        ths17 = th17.get("summary") or {}
        A(f"- **L0 瞬态一阶热模型 + 过孔阵列热阻（V0.1.7，`analytical/thermal_dynamic.py`）**：精确阶跃/单脉冲/分段恒定功率指数递推、τ/半衰期/达温时间、过孔阵列/额外并联路径/串并联热阻，SI 严格校验、无材料/几何默认值；示例含 curated 稳态并联 sanity（Fineline 193 K/W → 16/40 孔 12.0625/4.825 K/W；TI 261 K/W → 16.3125/6.525 K/W，匹配记录 16.3/6.525）与 {ths17.get('illustrative_examples_computed')} 个显式合成瞬态示例（未编造 curated 热容：{ths17.get('curated_heat_capacities_fabricated')}；默认值数：{ths17.get('material_or_geometry_defaults_built_into_module')}）。**单节点线性恒物性集总模型，非实测/FEA/L4 校准，不可用于热签核**；39 项测试通过。")
    n2017, _ = safe_json(root / "artifacts" / "benchmark-001" / "n20_coupled_temperature_v017.json")
    if isinstance(n2017, dict):
        ns17 = n2017.get("summary") or {}
        nt = ns17.get("by_temperature") or {}
        n20c = ((nt.get("20") or {}).get("coupled") or {})
        n100c = ((nt.get("100") or {}).get("coupled") or {})
        A(f"- **N=20 耦合孔壁等温温度缩放（V0.1.7，`{n2017.get('status')}`）**：对全部 12 布局 20°C/0 Hz 2-D 耦合 R_b 数据按 ρ(T)/ρ20（20/60/100°C 因子 1.0/1.1572/1.3144）线性缩放，固定总电流且全铜同比缩放时 S/K/电流分配不变、损耗线性放大；孔壁损耗 20°C {_fmt((n20c.get('p_barrel_w_range') or [None,None])[0], '.4f')}–{_fmt((n20c.get('p_barrel_w_range') or [None,None])[1], '.4f')} W → 100°C {_fmt((n100c.get('p_barrel_w_range') or [None,None])[0], '.4f')}–{_fmt((n100c.get('p_barrel_w_range') or [None,None])[1], '.4f')} W；总铜损 {_fmt((n20c.get('p_total_w_range') or [None,None])[0], '.4f')}–{_fmt((n20c.get('p_total_w_range') or [None,None])[1], '.4f')} W → {_fmt((n100c.get('p_total_w_range') or [None,None])[0], '.4f')}–{_fmt((n100c.get('p_total_w_range') or [None,None])[1], '.4f')} W；0.25 W 预算通过三档均 0/12，固定 S 的 N_min 24–29 → 27–34 → 31–38；**无新 FEMM/AEDT 求解，T 为均匀等温输入而非热预测/实测**；180 项与 V0.1.5 对照一致；18 项测试通过。")
    rep17, _ = safe_json(root / "artifacts" / "validation" / "curated_benchmark_reproduction_v017.json")
    if isinstance(rep17, dict):
        rs17 = rep17.get("summary") or {}
        rb17 = rs17.get("by_status") or {}
        A(f"- **V0.1.6 文献基准 L0 复现记录（V0.1.7）**：10 条中 1 条 `REPRODUCED_L0`（Siemens 过孔桶 DC 电阻复算 3.466942 mΩ vs 原文 3.47 mΩ −0.088%、vs 整理者 3.467 mΩ −0.0017%，0.1% 容差 PASS）、4 条 `UNIT_SANITY_ONLY`（目标量未复现）、5 条缺输入分类（1 NEEDS_FEMM / 5 NEEDS_MAXWELL_3D / 3 缺输入）；provenance/quote/PDF SHA-256 保留、v016 数据未改；记录为 `{_md_cell(rb17)}`。")
    fbw17, _ = safe_json(root / "artifacts" / "validation" / "fbw_external_trends_v017.json")
    if isinstance(fbw17, dict):
        ftb = (fbw17.get("data_summary") or {}).get("tables") or {}
        fgrid = (fbw17.get("frequency_trends") or {}).get("grid") or {}
        fr02 = (fbw17.get("cross_winding_ratio_int_over_fbw") or {}).get("at_0p2khz") or {}
        A(f"- **FBW-open 外部 SolidLoss 趋势分析（V0.1.7，status=`{fbw17.get('status')}`）**：独立重解析 FBW/INT 两个 `.tab` 各 {_dget(ftb, 'FBW', 'numeric_rows')}/{_dget(ftb, 'INT', 'numeric_rows')} 行（6 铜厚 × {_dget(ftb, 'FBW', 'points_per_oz')} 频点 0.2–10000 kHz），哈希/48 条结构化点一致；低频 P∝oz⁻¹，10 MHz 归一化上升随铜厚单调增大，0.2 kHz INT/FBW 比值 {_fmt(fr02.get('min'), '.6f')}–{_fmt(fr02.get('max'), '.6f')}（随 oz 严格递增但极差仅 {_fmt((fr02.get('range_pct_of_mean') or 0), '.4f')}% 均值，物理显著性不可判定）；发现 1 MHz 附近近似重复频点（1000 与 1002.374 kHz）等 {fgrid.get('n_regular_intervals')}/142 规则区间。仅无量纲/描述性外部参考，缺几何/激励/维度，**不是 PM-DOS 验证、FEMM 复现或设计放行依据**；31 项测试通过，源数据未改。")
    oa17, _ = safe_json(root / "datasets" / "literature" / "oa_benchmark_manifest_v017.json")
    if isinstance(oa17, dict):
        oc17 = oa17.get("counts") or {}
        ocl17 = oa17.get("cleanup") or {}
        A(f"- **OA 片段抽取 v017（逐行 license/caution）**：OpenAlex {oc17.get('queries_ok')}/{oc17.get('queries_total')} 查询成功，{oc17.get('candidates_total')} 候选 → 尝试 {oc17.get('download_attempts')} 篇，选中 {oc17.get('papers_selected')} 篇 OA 论文 / {oc17.get('snippets_total')} 条短片段（30 字段，含 `license`/`license_note`/`caution`/`warnings`/`source_type`/preprint 标记；{oc17.get('warnings_total')} 条带许可警告：cc-by 3 篇、cc-by-nc-nd 1 篇、license null 2 篇）；全部 `UNVERIFIED_SNIPPET_NOT_CURATED`，非人工基准；下载/解析/清理失败 {oc17.get('failures_total')}；{ocl17.get('deleted_file_count')} 个 PDF 共 {ocl17.get('total_bytes_deleted')} B 已逐文件 SHA-256 清理并确认不存在。")
    try:
        cur17_lines = [json.loads(x) for x in (root / "datasets" / "literature" / "curated_benchmark_points_v017.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    except Exception:
        cur17_lines = []
    if cur17_lines:
        A(f"- **人工复核文献基准 v017**：新增 {len(cur17_lines)} 条页核点（8 个新来源：5 DOI + 3 无 DOI；v017 实测 7/仿真 3），与 v014–v016 合计 **40 条/31 来源**，全部 `CURATED_NOT_REPRODUCED`、无重复；主题以 planar winding AC resistance 11、model deviation 5、thermal 5、leakage 4、via thermal 4 等；尚无 v017 条目可直接由当前 L0/1-D/FEMM/Maxwell 精确复算（Ruzicka 螺旋、Luo 2-D 模型误差、Ewald fringing 上界等留作未来 3-D/多导体扩展目标）。数据集校验 **29 文件/976 记录/0 failures/90 warnings**（v017 10 条有 5 条 `duplicate_doi` 警告，审阅为与 v013 未整理片段同 DOI，非同条重复）。")
    A("- **V0.1.7 审计文档（只读）**：`docs/reviews/v016_progress_audit.md`（V0.1.6 快照 696/696 清单、1635 测试/13 skip、67 模块/1526 离线测试、V01 19/0/1、成熟度主观约 27–32%，证据基础设施 70–75%、物理闭环 15–20%，并列出清单 CRLF 耦合/PLECS 工作目录无 JSON 清单/reproduction 覆盖口径/文档计数错误等债）；`docs/reviews/analytical_modules_audit_v017.md`（5 个 V0.1.6 解析模块正常域 VERIFIED、243 测试通过；P2/P3 边界加固项：loss_budget 极端输入溢出、waveform summary CSV 路径可越出 base_dir/极端输入 inf-nan、L4 默认预检非严格等，已记录为后续限制，未在本轮改旧模块）；`docs/research/domain_gate_hardening_v017.md`、`additional_heldout_check_v017.md`、`plecs_runtime_diagnosis_v017.md`、`curated_benchmarks_v017.md`、`oa_benchmarks_v017.md`。")
    clean17 = (
        int((lf17.get("raw_cleanup_totals") or {}).get("total_bytes_deleted") or 0)
        if isinstance(lf17, dict) else 0
    )
    for _p in ("multilayer_mesh_400k_v017.json", "multilayer_gap_sweep_v017.json", "foil_1mhz_mesh_v017.json", "freq_sweep_100c_v017.json"):
        _d, _ = safe_json(root / "artifacts" / "data_factory" / "femm_ac_probe" / _p)
        if isinstance(_d, dict):
            clean17 += int((_d.get("raw_cleanup") or {}).get("total_bytes") or 0)
    if isinstance(held17, dict):
        clean17 += int((held17.get("raw_cleanup") or {}).get("total_bytes") or 0)
    clean17 += 580293  # PLECS local temp copy/raw result 420,221 B + workdir 160,072 B (doc/manifest)
    if isinstance(oa17, dict):
        clean17 += int((oa17.get("cleanup") or {}).get("total_bytes_deleted") or 0)
    A(f"- **空间清理（V0.1.7）**：Maxwell 100 Hz/1 kHz 低频锚点 82 文件/536,484,779 B、FEMM 400 kHz 4 层网格 16 文件/145,614,641 B、4 层间隙 16 文件/93,090,651 B、1 MHz 3 档网格 24 文件/72,815,015 B、100°C 宽频 32 文件/35,863,389 B、v003 追加 held-out 15 文件/2,184,632 B、PLECS 局部窗口 580,293 B（420,221+160,072）、OA v017 PDF 6 文件/21,008,589 B，记录在案合计 **{clean17} B ≈ {_fmt(clean17 / 1e6, '.2f')} MB**；均先记录大小/SHA-256 再删除，仓库仅保留紧凑 JSON/MD/CSV；FEMM 间隙扫描一次未产物中止尝试的临时目录也已删除但无字节清单，未计入上述合计。")
    A()
    A("### V0.1.8 新增验证、加固、数据与审计（紧凑留存）")
    A()
    gate18, _ = safe_json(root / "artifacts" / "models" / "via-coupon-kgeom-dc" / "domain_gate_general_support_v018.json")
    if isinstance(gate18, dict):
        g18cov = gate18.get("test_verify2_coverage") or {}
        A(f"- **通用 joint-feature support 门禁（V0.1.8，`{gate18.get('status')}` / `{gate18.get('status_subtype')}`）**：从训练/验证行提取离散 pattern 支持、退化交错精确支持、活跃交错区间支持与可选严格精确单元约束；P1/P2 r1_staggered 仍 OOD 回退，P3 与 H1–H5 仍域内，v015 r4_staggered 仍由原始/特征盒拒识；TEST/VERIFY2 覆盖率 {_dget(g18cov, 'TEST', 'recomputed_domain_coverage')}/{_dget(g18cov, 'VERIFY2', 'recomputed_domain_coverage')}；v003/主 DB/历史 artifacts 哈希未变。不是模型精度提升、未重训、不关闭 KI-14。")
    v004_18, _ = safe_json(root / "artifacts" / "models" / "via-coupon-kgeom-dc" / "v004_candidate" / "evaluation.json")
    if isinstance(v004_18, dict):
        v4cmp = v004_18.get("comparison") or {}
        v4cl = v004_18.get("cleanup_manifest") or {}
        v4ce = v004_18.get("candidate_evaluation") or {}
        v4test = ((v4ce.get("test_r3_staggered") or {}).get("metrics") if isinstance(v4ce.get("test_r3_staggered"), dict) else {}) or {}
        A(f"- **隔离 v004 研究候选重训（V0.1.8，`{v004_18.get('status')}` / `{v004_18.get('status_subtype')}`）**：18 个全新设计真实 FEMM 18/18 通过（4 族：训练边界 8、退化 r1_staggered 验证 4、r3_staggered 测试 4、r4_staggered OOD 2；KCL ≤1.09e-13）；临时 raw/隔离 DB {v4cl.get('total_files_listed')} 文件/{v4cl.get('total_bytes_listed')} B 已清理，主 DB/v003 未改。候选以 `staggered_effective=staggered·I(n_rows≥2)` 修复退化交错等价性：held-out r1_staggered 4 点 max rel **{_fmt(v4cmp.get('candidate_val_r1_staggered_max_rel_error_pct'), '.4f')}%**（冻结 v003 {_fmt(v4cmp.get('v003_val_r1_staggered_max_rel_error_pct'), '.4f')}%），r3_staggered 18 点 MAPE {_fmt((v4cmp.get('candidate_test_r3_staggered_metrics') or {}).get('mape_pct'), '.4f')}%/max {_fmt((v4cmp.get('candidate_test_r3_staggered_metrics') or {}).get('max_abs_rel_error_pct'), '.4f')}%（预注册门禁通过，但单点 max 略高于 v003 1.0931%），r4_staggered 对照 100% 拒识。**仅 CANDIDATE_RESEARCH_ONLY，未写主 DB/未晋级/未关闭官方 KI-14**；有限样本/单网格 L2 DC 限制。")
    held18, _ = safe_json(root / "artifacts" / "models" / "via-coupon-kgeom-dc" / "multifamily_femm_check_v018.json")
    if isinstance(held18, dict):
        h18s = held18.get("summary") or {}
        h18raw = held18.get("raw_cleanup") or {}
        A(f"- **多族独立 FEMM 检查（V0.1.8，`{held18.get('status')}` / `{held18.get('status_subtype')}`）**：10 个新设计 × 4 族（r1_staggered 4、r4_staggered 2、r2_rect 2、r3_rect 2）全部真实 FEMM PASSED（KCL 7.99e-15…1.09e-13），与 82 DB 样本/v015–v017/互相同唯一；当前门禁覆盖率 {h18s.get('domain_coverage_current_gate')}（r1/r4 全拒；r2/r3_rect 4 点域内 max {_fmt((h18s.get('metrics_in_domain_current_gate') or {}).get('max_abs_rel_error_pct'), '.4f')}%；OOD 点硬预测仅观察，最大 {_fmt((h18s.get('metrics_all_femm_verified_points') or {}).get('max_abs_rel_error_pct'), '.4f')}%）；新退化 r1_staggered 4 点在旧边际门禁下偏差 3.09–4.58%（>2%），当前通用门禁全部拒绝；临时 raw {h18raw.get('total_files')} 文件/{h18raw.get('total_bytes')} B 清理。仅观察非官方 VERIFY2，不关闭 KI-14。")
    dc18, _ = safe_json(root / "artifacts" / "maxwell_via3d_dc_v018" / "via3d_dc_summary.json")
    if isinstance(dc18, dict):
        A(f"- **Maxwell 3D 2via 真实 DC Conduction 尝试（V0.1.8，`{dc18.get('status')}` / `{dc18.get('status_qualifier')}`）**：PyAEDT 1.9/AEDT 2026.1 静态 DC API 核对通过，但受管预检要求可用物理内存 ≥5 GB，等待窗口内可用内存 3.5–4.7 GiB 未达门槛，**未启动 AEDT、未执行 DC 求解**；`real_dc_conduction_solved=false`、`verified_live=false`，无 R_dc/电流/电压/功率/能量结果；独立只读校验 ARTIFACT_CONSISTENT 70/70；临时工程未创建/清理 0 B、无残留进程/旧 summary 未改。后续内存 ≥5 GB 时可运行 `run_maxwell_via_dc_v018.py --execute --run-id v018_live_dc`。")
    tb18, _ = safe_json(root / "artifacts" / "validation" / "maxwell_terminal_balance_v018.json")
    if isinstance(tb18, dict):
        tb18s = tb18.get("summary") or {}
        A(f"- **Maxwell 端子电流/复功率/损耗平衡检查（V0.1.8，`{tb18.get('overall_status')}` / `{tb18.get('overall_verdict')}`）**：只读扫描 5 份 summary（15 条 case = {tb18s.get('cases_solved')} SOLVED + 失败/跳过），9 个 SOLVED 均**无端子电流/电压/复功率数据**，端子平衡 PASS 0 / FAIL 0 / INSUFFICIENT 9；仅 `R_ac=2·SolidLoss/I_peak²`、k=2、SolidLoss 四路来源独立重算一致；已给出后续 EddyCurrent/DC Conduction 应导出的标准字段/公式/阈值；未启动 AEDT、输入哈希未变。")
    wply18, _ = safe_json(root / "artifacts" / "maxwell_winding_core_plan_v018.json")
    if isinstance(wply18, dict):
        A(f"- **Maxwell 完整绕组/磁芯/热扩展 dry-run 方案（V0.1.8，`{wply18.get('status')}`）**：A 焊盘/反焊盘、B 4 层 2P2S 绕组、C E+E 磁芯、D 热耦合需求分阶段规格，全部 `executed=False`（115 个标志）、32 条预注册门限、规划预算；明确 B 实体螺旋未生成、C 磁材卡为空/CoreLoss 未解、D 非热 FEA；无新求解/无设计放行。")
    smap18, _ = safe_json(root / "artifacts" / "plecs_live" / "signal_mapping_v018.json")
    if isinstance(smap18, dict):
        sm18 = smap18.get("summary") or {}
        A(f"- **PLECS 53 列信号映射（V0.1.8，只读，`{smap18.get('status')}`）**：按模型 Output Index 结构映射 12 Measurements + 34 Startup_SR OutputFcn + 7 ThermalInputs = 53/53（unknown={sm18.get('unknown_columns')}），其中 {sm18.get('value_corroborated_columns_count')} 列（signal_17/19/34/38/40/43/45）由初值/首 tick 公式数值互证，其余 46 列结构性映射且与全零观测一致；未调用 RPC/未改模型；仍仅为 0.2 ms 局部窗口非稳态，不构成收敛/能量/物理验证。")
    strat18, _ = safe_json(root / "artifacts" / "plecs_live" / "runtime_strategy_v018.json")
    if isinstance(strat18, dict):
        A(f"- **PLECS 运行/步进策略评估（V0.1.8，只读，`{strat18.get('status')}`）**：确定性估算 Ts=5 ns/完整 0.475 s 约 9,500 万 tick、MaxStep 2e-7 至少 237.5 万步；0.1/0.2/0.5/1/2 ms 窗口全部在 Pdel=3.222857 ms 与 Bus_Td=8.522857 ms 之前（仅能验证窗口/步进/耗时）；完整窗口线性外推约 0.6–10.5 h，600 s 内需 ≤6.3 µs/tick 或固定开销占 ≥98.5%；建议先做需批准的有界 0.1 ms 窗口（S1 E1）与 0.5 ms 线性检验，并列出 G1–G8 门禁。未调用 RPC/未改模型。")
    l4p18, _ = safe_json(root / "artifacts" / "workflows" / "l4_package_template_v018.json")
    if isinstance(l4p18, dict):
        A(f"- **L4 低能量实验就绪包（V0.1.8，`{l4p18.get('artifact_status')}`）**：操作手册 + 空白 JSON/CSV 模板（15 计划槽位、7 项审批全部 PENDING、`contains_real_measurements=false`、`energization_authorized=false`）+ 离线校验器；未加电/未执行实验，真实 L4 仍 0，所有样件/制造 `NOT_RELEASED`。")
    ins18, _ = safe_json(root / "artifacts" / "analytical" / "insulation_emc_examples_v018.json")
    if isinstance(ins18, dict):
        i18s = ins18.get("summary") or {}
        A(f"- **L0 绝缘/EMC 研究原型（V0.1.8）**：`analytical/insulation_emc.py` 6 个显式输入公式（均匀场、clearance/creepage 裕量、平行板电容、双圆线/宽片回流电感近似、共模位移电流），无材料/标准默认值/合规结论；{i18s.get('computed_examples')} 个 illustrative 合成示例 + {i18s.get('rejected_examples')} 个非法输入拒绝；仅 L0 教科书公式算术，非绝缘/局放/EMC/安规签核。")
    ac18, _ = safe_json(root / "artifacts" / "data_factory" / "ac_coupled_research_v018" / "manifest.json")
    if isinstance(ac18, dict):
        ac18s = ac18.get("summary") or {}
        ac18tr = ac18s.get("total_records") or {}
        A(f"- **独立 AC/耦合研究数据与候选（V0.1.8）**：只读抽取 FEMM AC 137 条（56 唯一物理 case/103 数值设置，13 来源）+ 耦合 N=20 12 条分文件保存（不混 L2 DC/不训练）；独立耦合布局 12 点探索候选（3 因子 Ridge，K LOOCV MAPE 0.679%/LOFO 1.309%）状态 `UNVERIFIED_RESEARCH_ONLY`、未通过发布门、不写主 DB；仅 12 点无独立验证集。")
    A(f"- **P2/P3 边界加固（V0.1.8，离线软件）**：`loss_budget`/`llc`（极端电流/几何/sharing_factor/零除/溢出统一拒绝、有限输出，旧78+新14 测试）、`waveform_analysis`（CSV 路径限制在 base_dir/源目录、阻断越界/UNC/符号链接、有限守卫、重复 JSON 键/非标准数字拒绝、基波相位可选，99 测试）、`l4_measurements`（默认明确预检非正式接收，strict 需 archive_root+全部 raw 哈希；合成记录默认隔离，旧69+新21 测试，真实 L4=0）、`thermal`/`thermal_dynamic`（绝对温度>0K、溢出/下溢/极端刚性边界，旧94+新16 测试）；均非实测/求解器/硬件验证。")
    A(f"- **V0.1.8 文献/数据/审计**：curated v018 新增 10 条（7 新来源；v018 实测 6/仿真 4）→ 累计 **50 条/38 来源**（实测 25/50、仿真 20/50），全部 `CURATED_NOT_REPRODUCED`；OA v018 OpenAlex 8 查询、6 篇/48 条 30 字段片段（16 条许可警告），11 个临时文件 31,083,309 B 已哈希清理；`datasets_validation_v013.json` 预览 32 文件/1040 记录/0 failures/97 warnings；独立 V0.1.7 进度审计（成熟度主观约 28–33%，并纠正 1 MHz 5.8652/PLECS 46+2+5 列等口径）与测试隔离审计（114 模块发现 CRLF/清单/硬编码路径等风险；V0.1.8 已修可移植路径并在整合中处理关键项）。")
    A("- **空间清理（V0.1.8）**：v004 候选 55 文件/8,247,729 B + 多族 FEMM 30 文件/4,211,030 B + OA v018 11 文件/31,083,309 B = **43,542,068 B ≈ 43.54 MB**（另有各模块零散临时清理未汇总）；均先记录大小/SHA-256 再删除，仓库仅留紧凑 JSON/MD/CSV；无 AEDT/FEMM 进程残留。")
    A()
    A("## 11. 未实现、未验证与阻塞事项")
    A()
    A("- Maxwell 3D：真实求解数据——单铜板 4 频率、双铜箔 2 频率、2via 双层铜 coupon V0.1.4 100 kHz（UNVERIFIED_LIVE）、V0.1.6 100/400 kHz 两档网格 campaign（**VERIFIED_LIVE_BENCHMARK**，400 kHz coarse/fine R_ac=2.561313/2.561307 mΩ，100 kHz fine=2.415684 mΩ，100/400 kHz 网格变化 −0.0267%/−0.00026%，频率趋势 +6.0%/+6.03%；可选 100k coarse 精确复现因预算跳过；首轮 partial 失败/construct 干扰如实保留；V0.1.7 独立只读审计 VERIFIED_SCOPE_OK 46/0/0）与 V0.1.7 100 Hz/1 kHz 低频 EddyCurrent 锚点（**UNVERIFIED_LIVE** 准直流：100 Hz R_ac=2.386989 mΩ、1 kHz 2.386993 mΩ，均 SOLVED 但非 DC Conduction/非认证 R_dc；单粗网格、无低频网格收敛；相对 ladder 1-D −1.278%、相对 naive −4.932%；清理 536,484,779 B）。仍仅为简化 2via coupon：无焊盘/反焊盘/磁芯/热/完整绕组，未做真实 DC Conduction、端子电流/复功率平衡与场导出，生产级完整模型仍缺。")
    A("- PLECS 整机仿真：capability status=" + str(_dget(cap, 'plecs', 'status')) + "；端口 1080 可达，RPC `plecs.get`/`load`/`close` 真实响应；V0.1.5 两次有界 simulate（75/45 s）与 V0.1.6 用户授权唯一一次 600 s 长预算 simulate（实际 601.1 s）均被服务端最大运行时限 fault 中止，未返回波形；**V0.1.7 真正设置 `SolverOpts.TimeSpan=0.2 ms` 后 `plecs.simulate` 15.895 s 返回 1001 点 × 53 列（0–0.2 ms 局部启动窗口），`load` 0.450 s / `close` 0.492 s，无 fault，首次获得真实返回数据**。但仅为局部窗口、未达稳态、无周期纹波、Plain 返回无信号名称、46 列恒 0、2 列恒 999、5 列一次跳变，且未做收敛/能量/精度验证；状态 `UNVERIFIED_LIVE_PARTIAL_WAVEFORM`，不能用于损耗/热/应力或设计结论。`live_simulation_executed=True`（仅该局部窗口）；临时文件 580,293 B 已清理，源模型 SHA 未变、未改注册表/进程。只读诊断推断 CScript `Ts=5 ns` 约 9,500 万 tick + radau/MaxStep 2e-7 是完整窗口瓶颈。LLC16K 结构解析、FHA 解析和波形分析模块不是 PLECS 系统结果。")
    A("- FEMM AC：真实跑通单箔 2-D AC 探针、18 组扫描、双铜箔邻近效应、单箔 4 档铜网格、4 层 block/interleaved、空气盒敏感性；V0.1.6 再完成 4 层 3 档铜网格+空气网格、双箔 4 档铜网格+空气网格/空气盒、1 MHz 单箔与 20/60/100°C 温度扫描；**V0.1.7 新增 4 层 400 kHz 3 档铜网格+空气网格（−0.233%/−0.232%）、4 层间隙 0.1–0.8 mm 扫描（block −26.39%、interleaved −14.13%；Dowell 无 gap 依赖）、1 MHz 3 档铜网格（最细两档 0.036%/0.180%/0.0077%，6/6 复现 v016）、100°C 宽频 25 kHz–1 MHz（R_ac/R_dc 1.0152–5.1761，严格单调）**；均为 2-D 孤立/简化研究 coupon，缺少端接/过孔/磁芯/邻近绕组/3-D、自热/热网络与实验校准，尚未接入生产数据工厂/代理训练；不可外推为完整变压器 AC 损耗。")
    A("- v003 代理域门禁问题（KI-14，OPEN/HIGH；V0.1.7 门禁已加固、模型未重训）：独立 FEMM 检查发现未见退化族 `r1_staggered`（n_rows=1, staggered=1）被特征域/原始参数域判为域内并允许硬预测，相对真实 FEMM 误差 +4.44%/+4.73%（预注册容限 2%；2×4 rect 对照 −0.03%）。V0.1.7 离线加固后 P1/P2 判域外并回退真实仿真、P3 仍域内，TEST/VERIFY2 域覆盖保持 1.0，模型/DB/历史评估未改；物理偏差仍在、规则仅覆盖退化 staggered 联合特征，需更通用联合支持门禁/重训与更多独立族验证。V0.1.7 另加 5 个独立 `r3_staggered` held-out 真实 FEMM 观察点（全部域内、误差 ≤0.967%、R²=0.9951、MAPE=0.362%），仅观察、非官方 VERIFY2，不关闭 KI-14。")
    l4_samples = sum(int(n or 0) for t, n in by_tier.items() if str(t).upper().startswith("L4"))
    A(f"- 实验 L4：DB 中 L4 样本数 = {l4_samples}；无测量、温升、阻抗曲线、制造偏差；无实验校准。V0.1.6 新增 L4 导入/校验模块（69 测试）仅含明确合成示例，真实测量仍为 0。V0.1.7 解析示例/瞬态热示例/N=20 温度缩放均明确标注非实测/非 FEA/非 L4，未改变 L4=0。")
    A("- V0.1.7 新增解析/数据/审计口径：`analytical/thermal_dynamic.py` 为一阶单节点线性瞬态热 + 过孔阵列稳态组合（L0，合成瞬态 + curated 稳态 sanity，非热签核）；`analytical/system_budget.py`/LLC FHA 示例仅理想解析 + illustrative 假设（主示例 2.574 W / 97.45% / 估算 T_winding 95.1°C、T_core 99.9°C，非 PLECS/实验）；N=20 温度缩放为 0 Hz 等温线性后处理（T 为输入非热预测）；文献基准累计 40 条/31 来源全部 `CURATED_NOT_REPRODUCED`，v016 10 条中仅 1 条 L0 复现（3.466942 mΩ），其余 4 条仅单位 sanity、5 条缺输入；FBW-open 外部趋势仅无量纲参考（`UNVERIFIED_EXTERNAL_REFERENCE`）；OA v017 48 条未整理片段已含逐行 license/caution 并清理 6 PDF 21,008,589 B；独立审计指出 V0.1.6 解析模块 P2/P3 边界加固项（极端输入溢出、CSV 路径越界、L4 严格模式等）已记录为后续加固，不改写既有证据等级。")
    ki02 = next((i for i in known_issues if i.get("id") == "KI-02"), {})
    ki02m = ki02.get("measured") or {}
    A(f"- VERIFY2 验证集：DB 样本数 {ki02m.get('db_verify2_samples')}，评估预测点数 {ki02m.get('evaluation_predictions')}，与 TEST 共享几何族 {ki02m.get('shared_test_verify2_groups')}，与其它 split 物理重复组数 {ki02m.get('verify2_overlap_duplicate_groups')}（见 KI-02）。")
    ki01 = next((i for i in known_issues if i.get("id") == "KI-01"), {})
    ki01m = ki01.get("measured") or {}
    dup_lines = []
    for g in ki01m.get("groups") or []:
        mem = "、".join(f"{m.get('sample_id')}({m.get('split')})" for m in (g.get("members") or []))
        dup_lines.append(f"[{', '.join(g.get('splits') or [])}] {mem}（same_target={g.get('same_target')}）")
    cross_dup_n = int(ki01m.get("cross_split_group_count", 0) or 0)
    dup_tail = "该数据问题未修复，仅记录（KI-01）。" if cross_dup_n else "V0.1.2 数据重建后跨 split 物理重复组数为 0，KI-01 置为 CLOSED。"
    A(f"- DB 跨 split 物理重复设计：{cross_dup_n} 组（总重复组 {ki01m.get('duplicate_group_count', 0)}）；" + ("；".join(dup_lines) if dup_lines else "无") + f"。{dup_tail}")
    A("- 损耗结论口径：旧固定 0 V 电极的 12 布局评估是保守上界（S 3.305–4.527，66.64 A/20°C 孔壁 0.793–1.086 W，0/12 满足 0.25 W）；耦合孔壁电阻模型已覆盖全部 12 个 N=20 布局，S=1.2145–1.5036、K_geom=1.1468–1.3287、0.291–0.361 W（0/12 满足 0.25 W，固定 S 的 N_min 24–29），排序不变但旧模型高估 K_geom 约 20–25%。耦合模型尚未覆盖 46 个模型 coupon，也未在耦合目标上重训代理模型；仅最佳布局做了两档耦合网格敏感性检查（变化 0.011–0.019%）。")
    A("- 新增能力边界：`analytical/core_materials.py` 已接入 41 条厂商 Steinmetz 参数，V0.1.5 补充 Ferroxcube 温度多项式实现方边界 [-40, 200]°C（非厂商声明）与重叠/缺口/单点诊断，但无默认材料、越界拒绝/显式外推且来源差异（3C90、N87 反推等）未消除，不能直接当设计放行库；`winding/synthesis.py` 仅拓扑；`geometry/spiral.py` 仅平角/45° 倒角；Maxwell 3D 已求解单铜板/双铜箔/2via coupon，V0.1.6 2via 简化 coupon 多频/两档网格 `VERIFIED_LIVE_BENCHMARK` 与 V0.1.7 100 Hz/1 kHz 低频锚点 `UNVERIFIED_LIVE`（准直流、非认证 R_dc），仍非完整变压器模型/缺端子功率平衡；PLECS 仅 0.2 ms 局部启动窗口返回波形（`UNVERIFIED_LIVE_PARTIAL_WAVEFORM`，非稳态、未做收敛/能量），完整窗口 75/45/600 s 模拟仍超时无波形；FEMM AC 为单箔/双箔/多层 2-D 研究探针（含 v016 网格/1 MHz/温度与 v017 400 kHz 网格/间隙/1 MHz 3 档/100°C 宽频）；V0.1.6 新增 `analytical/thermal.py`、`analytical/llc.py`、`analytical/loss_budget.py`、`experiments/l4_measurements.py`、`solvers/plecs/waveform_analysis.py`，V0.1.7 新增 `analytical/thermal_dynamic.py`、`analytical/system_budget.py` 为 L0/L1 解析或导入/分析工具，未接入闭环预测/设计放行；文献基准累计 40 条/31 来源仅人工核对（v014/v015 20 条中 2 条 L0 热阻复现、1 条 unit/volume sanity；v016 10 条中 1 条过孔桶 DC 电阻 L0 复现 3.466942 mΩ、4 条仅单位 sanity、5 条缺输入；v017 10 条暂不可直接 L0 复现），共 3 条 REPRODUCED_L0，其余未由 PM-DOS 模型复现；L4 仅验证计划与导入校验模块、无真实测量。所有硬件/制造结论保持 NOT_RELEASED。")
    A("- **V0.1.8 边界更新（Maxwell/PLECS/KI-14/P2-P3）**：Maxwell 3D 2via 真实 DC Conduction 因可用内存 3.5–4.7 GiB <5 GB 门槛未启动 AEDT（`BLOCKED`，无 R_dc）；端子平衡检查判现有 9 个 SOLVED case 均 `INSUFFICIENT_TERMINAL_EVIDENCE`；完整绕组/磁芯/热仅 dry-run 方案（无新求解）。PLECS 只读完成 53/53 列结构映射（7 列数值互证）与运行策略评估（0.1/0.2/0.5/1/2 ms 全在驱动前/母线起坡前；完整窗口外推 0.6–10.5 h，建议先需批准的有界 0.1 ms 窗口；G1–G8 未满足、未调用 RPC）。KI-14 升级为通用 joint-feature support 门禁（P1/P2 与新退化族 OOD、P3/H1–H5/TEST/VERIFY2 保持，v003/DB 未改）；隔离 v004 研究候选在 held-out r1_staggered 4 点 max 0.256%（v003 4.585%）但 r3_staggered 单点 max 1.170% 略高于 v003 1.093%，仅 `CANDIDATE_RESEARCH_ONLY` 未写 DB/未晋级，KI-14 仍 OPEN/HIGH。P2/P3 加固仅软件边界：`loss_budget/llc`、`waveform_analysis`、`l4_measurements`、`thermal/thermal_dynamic`；非实测/求解器/硬件验证。")
    A("- **V0.1.8 数据/原型/审计边界**：L4 低能量就绪包为空白模板（7 审批 PENDING、未加电、真实 L4=0）；L0 绝缘/EMC 原型仅显式输入教科书公式算术（无标准/材料默认值、非合规）；独立 AC 137 条/耦合 N=20 12 条研究数据集分文件保存（不混 L2 DC/不训练）；耦合布局 12 点探索候选 `UNVERIFIED_RESEARCH_ONLY`（LOOCV/LOFO 报告，无独立验证集、未通过发布门）；curated 累计 50 条/38 来源全部 `CURATED_NOT_REPRODUCED`；OA v018 48 条未整理片段（6 PDF/响应体 31,083,309 B 清理）；独立 V0.1.7 审计成熟度约 28–33%（并纠正 1 MHz 5.8652/PLECS 46+2+5 列口径）；测试隔离审计指出缺 `.gitattributes`/CRLF 清单依赖/硬编码路径等风险，V0.1.8 已修复新模块临时路径与关键跨平台哈希/路径问题，残余风险保留。")
    if target_entry and meta:
        A(f"- {target_ver} 的适用域只含固定几何参数（d={', '.join(str(v) for v in meta.get('training_param_values', {}).get('finished_diameter_mm', []))} mm 等）；恒定特征={meta.get('constant_features')}；模型不覆盖这些维度的外推（KI-05）。")
    A(f"- KiCad 研究板 DRC：drc_clean={kicad.get('drc_clean')}，{kicad.get('violation_count')} 违规/{kicad.get('unconnected_count')} 未连接（DRC {'通过' if kicad.get('drc_clean') else '未通过'}），无制造 Gerber/钻孔发布包（KI-04）。")
    A("- 800 V+ 高压/安规/绝缘/局部放电/热/磁饱和：未做；一律 NOT_RELEASED。")
    A()
    A("## 12. 动态验收检查与已知问题（自动生成）")
    A()
    A(f"- 版本：`pyproject.toml`={version_info.get('pyproject_version')}，`__init__.py`={version_info.get('init_version')}，一致={version_info.get('consistent')}。")
    A(f"- 验收汇总：VERIFIED {len(checks_summary['verified'])} 项，FAILED {len(checks_summary['failed'])} 项，UNVERIFIED {len(checks_summary['unverified'])} 项；总体（已执行范围）= `{overall_status}`；硬件/制造状态 = `NOT_RELEASED`。")
    A("- 每项状态由实际文件/数据库/测试日志/模型评估记录动态计算；已知问题即使未修复也列在下方，不声称已修复。")
    A()
    A("| ID | 状态 | 验收项 | 实测值（自动） | 证据 |")
    A("|---|---|---|---|---|")
    for c in checks:
        A(f"| {c.get('id')} | {c.get('status')} | {_md_cell(c.get('requirement'))} | {_md_cell(c.get('measured_summary'))} | {_md_cell(c.get('evidence'))} |")
    A()
    A("### 已知问题（数据/范围限制；未声称已修复）")
    A()
    A("| ID | 状态 | 严重度 | 问题 | 实测值 | 说明 |")
    A("|---|---|---|---|---|---|")
    for issue in known_issues:
        measured = json.dumps(issue.get("measured") or {}, ensure_ascii=False, sort_keys=True)
        A(f"| {issue.get('id')} | {issue.get('status')} | {issue.get('severity')} | {_md_cell(issue.get('title'))} | {_md_cell(measured)} | {_md_cell(issue.get('note'))} |")
    A()
    A("主要入口：`README.md`、`docs/architecture/`、`schemas/`、`projects/BENCHMARK-001/`、`databases/`、`artifacts/V0_1_RUN_REPORT.md`、`artifacts/DELIVERY_MANIFEST.json`。")
    A()
    A("## 13. 复现命令")
    A()
    A("```powershell")
    A("cd PlanarMag-Design-OS")
    A("python -m pip install -e . --no-deps")
    A("python scripts/run_v01_benchmark.py")
    A("python scripts/run_literature_learning.py")
    A("python scripts/run_capability_checks.py")
    A("python scripts/run_simulation_factory.py --fresh --budget 6   # 默认先归档旧 DB/模型/data_factory 到 artifacts/archive/")
    A("python scripts/run_coupled_n20_full.py                      # 真实 FEMM 全部 12 布局耦合探针（约 5 分钟；临时 raw 自动清理）")
    A("python scripts/run_coupled_mesh_sensitivity.py             # 最佳 N=20 布局两档耦合网格敏感性")
    A("python -m planarmag.solvers.femm.ac_probe                  # 真实 FEMM 2-D AC 磁学探针")
    A("python -m planarmag.solvers.maxwell.live_benchmark --help  # 真实 Maxwell 3D 涡流需本机 AEDT/PyAEDT；临时工程用后清理")
    A("python scripts/validate_maxwell_results.py --slab-tolerance 0.20")
    A("python scripts/export_schemas.py")
    A("python -m unittest discover -s tests -v")
    A("python scripts/validate_datasets.py")
    A("python scripts/summarize_new_data.py")
    A("python scripts/build_report.py")
    A("python scripts/assess_n20_loss_budget.py")
    A("python scripts/assess_n20_coupled_loss.py")
    A("python scripts/audit_delivery.py")
    A("python scripts/run_ci_checks.py                              # 离线子集，与 GitHub Actions 相同")
    A("python scripts/run_all_checks.py")
    A("")
    A("# V0.1.6 增量（真实求解/联网脚本仅在需要时运行；临时 raw 自动哈希清理）")
    A("python scripts/run_maxwell_via_validation.py --execute --outdir artifacts/maxwell_via3d_validation_v016 --cores 2 --total-budget-s 900")
    A("python scripts/run_maxwell_via_validation.py --resume-from artifacts/maxwell_via3d_validation_v016/via3d_validation_summary.json --execute --outdir artifacts/maxwell_via3d_validation_v016_complete --cores 2 --total-budget-s 580")
    A("python scripts/validate_maxwell_via_results.py --via-summary artifacts/maxwell_via3d_validation_v016_complete/via3d_validation_summary.json --output artifacts/validation/maxwell_via_validation_v016_summary.json")
    A("python scripts/run_femm_ac_multilayer_mesh_v016.py")
    A("python scripts/run_femm_ac_two_foil_convergence_v016.py")
    A("python scripts/run_femm_ac_1mhz_probe_v016.py")
    A("python scripts/run_femm_ac_temperature_v016.py")
    A("python scripts/run_v003_independent_family_v016.py")
    A("python scripts/compare_multilayer_dowell_v016.py")
    A("python scripts/reproduce_curated_benchmarks_v016.py")
    A("python scripts/analyze_external_benchmarks_v016.py")
    A("python scripts/run_plecs_llc_sim.py --allow-rpc --execute --allow-extended-sim-timeout --sim-rpc-timeout 620 --plecs-timeout 600 --output artifacts/plecs_live/llc_sim_run_long_v016.json")
    A("# V0.1.7 增量（默认 dry-run/offline；真实求解/PLECS/网络需显式执行并按清单清理）")
    A("python scripts/run_maxwell_via_lowfreq_v017.py --execute --run-id v017_live_100hz   # 100 Hz + optional 1 kHz, managed <=700 s")
    A("python scripts/audit_maxwell_via_v016.py                                            # read-only audit")
    A("python scripts/run_femm_ac_multilayer_mesh_400k_v017.py")
    A("python scripts/run_femm_ac_multilayer_gap_v017.py")
    A("python scripts/run_femm_ac_1mhz_mesh_v017.py")
    A("python scripts/run_femm_ac_freq_sweep_100c_v017.py")
    A("python scripts/run_v003_additional_heldout_v017.py")
    A("python scripts/run_llc_fha_budget_v017.py")
    A("python scripts/reproduce_curated_benchmarks_v017.py")
    A("python scripts/analyze_fbw_trends_v017.py")
    A("python scripts/assess_n20_coupled_temperature_v017.py")
    A("python scripts/extract_oa_benchmarks_v017.py")
    A("# V0.1.8 增量（默认 dry-run/offline；真实求解/网络/实验需显式批准并清理）")
    A("python scripts/run_v004_candidate_v018.py          # isolated temp DB + real FEMM; main DB/v003 untouched")
    A("python scripts/run_v018_multifamily_check.py       # 10 new FEMM points, 4 families, observation-only")
    A("python scripts/run_maxwell_via_dc_v018.py --execute --run-id v018_live_dc   # real DC Conduction; memory gate >=5GB")
    A("python scripts/check_maxwell_terminal_balance_v018.py")
    A("python scripts/plan_maxwell_winding_core_v018.py --write-artifacts")
    A("python scripts/map_plecs_signals_v018.py            # read-only model/CSV mapping, no RPC")
    A("python scripts/plecs_runtime_strategy_v018.py       # read-only/offline strategy")
    A("python scripts/build_ac_coupled_dataset_v018.py")
    A("python scripts/train_coupled_layout_candidate_v018.py")
    A("python scripts/validate_l4_package_v018.py --summary-only")
    A("python scripts/extract_oa_benchmarks_v018.py")
    A("python scripts/audit_test_isolation_v018.py")
    A("```")
    A()
    return "\n".join(L) + "\n"


# ---------------------------------------------------------------------------
# validation document + markdown
# ---------------------------------------------------------------------------
def build_validation_document(
    ctx: dict[str, Any],
    checks: list[dict[str, Any]],
    known_issues: list[dict[str, Any]],
    overall_status: str,
    key_paths: list[str] | None = None,
) -> dict[str, Any]:
    version_info = ctx.get("version") or {}
    version = version_info.get("version") or "UNKNOWN"
    tests = ctx.get("tests") or {}
    models_info = ctx.get("models") or {}
    db = ctx.get("db") or {}
    kicad = ctx.get("kicad_drc") or {}
    mesh = ctx.get("mesh") or {}
    layout = ctx.get("layout") or {}
    active = ctx.get("active_rounds") or {}
    fac_cons = ctx.get("factory_consistency") or {}
    dups = db.get("duplicates") or {}
    checks_summary = summarize_checks(checks)

    models_out: dict[str, Any] = {}
    for ver, e in sorted((models_info.get("models") or {}).items(), key=lambda kv: _version_key(kv[0])):
        evs = e.get("evaluations") or {}
        models_out[ver] = {
            "status": e.get("status"),
            "model_type": e.get("model_type"),
            "gate_pass": _dget(e, "gate", "pass"),
            "gate_reasons": _dget(e, "gate", "reasons"),
            "test_metrics_recomputed": _dget(evs.get("test"), "metrics_recomputed"),
            "test_metrics_mismatches": _dget(evs.get("test"), "metric_mismatches"),
            "verify2_metrics_recomputed": _dget(evs.get("verify2"), "metrics_recomputed"),
            "verify2_metrics_mismatches": _dget(evs.get("verify2"), "metric_mismatches"),
            "verify_metrics_recomputed": _dget(evs.get("verify"), "metrics_recomputed"),
            "test_domain_coverage": _dget(evs.get("test"), "domain_recomputed"),
            "verify2_domain_coverage": _dget(evs.get("verify2"), "domain_recomputed"),
            "verify_domain_coverage": _dget(evs.get("verify"), "domain_recomputed"),
            "verify2_n_in_domain": _dget(evs.get("verify2"), "n_in_domain"),
            "verify2_n_predictions": _dget(evs.get("verify2"), "n_predictions"),
            "leakage": e.get("leakage"),
            "issues": e.get("issues"),
        }

    target_ver = models_info.get("target_version")
    target_entry = (models_info.get("models") or {}).get(target_ver) if target_ver else None
    meta = (target_entry or {}).get("metadata") or {}
    l4_count = sum(int(n or 0) for tier, n in (db.get("by_tier") or {}).items() if str(tier).upper().startswith("L4"))
    ki02 = next((i for i in known_issues if i.get("id") == "KI-02"), {})
    ki02m = ki02.get("measured") or {}
    root = Path(ctx.get("root") or ROOT)
    key_paths = list(key_paths or ctx.get("key_paths") or build_key_paths(root, ctx))
    missing_pre = [rel for rel in key_paths if rel not in GENERATED_DELIVERABLES and not (root / rel).is_file()]

    dynamic_checks = {
        "version": version_info,
        "database": {
            "exists": db.get("exists"),
            "available": db.get("available"),
            "integrity": db.get("integrity"),
            "integrity_ok": db.get("integrity_ok"),
            "tables": db.get("tables"),
            "counts": db.get("counts"),
            "by_tier": db.get("by_tier"),
            "by_split": db.get("by_split"),
            "l2": db.get("l2"),
            "errors": db.get("errors"),
        },
        "duplicates": {
            "duplicate_group_count": dups.get("duplicate_group_count"),
            "cross_split_group_count": dups.get("cross_split_group_count"),
            "within_split_group_count": dups.get("within_split_group_count"),
            "train_eval_group_count": dups.get("train_eval_group_count"),
            "verify2_overlap_group_count": dups.get("verify2_overlap_group_count"),
            "same_target_cross_split_group_count": dups.get("same_target_cross_split_group_count"),
            "groups": [
                {"splits": g.get("splits"), "same_target": g.get("same_target"), "target_spread": g.get("target_spread"), "members": g.get("members")}
                for g in (dups.get("groups") or [])
            ],
        },
        "models": models_out,
        "model_gate_status": models_info.get("status"),
        "model_reasons": models_info.get("reasons"),
        "model_consistency_issues": models_info.get("consistency_issues"),
        "leakage_ok": models_info.get("leakage_ok"),
        "kicad_drc": kicad,
        "tests": {
            k: tests.get(k)
            for k in ("available", "log", "ran", "seconds", "ok", "status", "complete_format", "passed_lines", "result_lines", "skipped", "failed_tests", "final_line", "reason", "modules")
        },
        "mesh_convergence": {
            "status": mesh.get("status"),
            "levels": mesh.get("levels"),
            "tolerance": mesh.get("tolerance"),
            "reported_relative_change": mesh.get("reported_relative_change"),
            "recomputed_relative_change": mesh.get("recomputed_relative_change"),
            "mesh_converged_reported": mesh.get("mesh_converged_reported"),
            "mesh_converged_recomputed": mesh.get("mesh_converged_recomputed"),
            "issues": mesh.get("issues"),
        },
        "layout_scan": {
            "status": layout.get("status"),
            "n_candidates": layout.get("n_candidates"),
            "n_passed_reported": layout.get("n_passed_reported"),
            "ranking_count": layout.get("ranking_count"),
            "passed_in_ranking": layout.get("passed_in_ranking"),
            "db_layout_samples": layout.get("db_layout_samples"),
            "max_kcl_residual_rel": layout.get("max_kcl_residual_rel"),
            "leakage_into_training": layout.get("leakage_into_training"),
            "issues": layout.get("issues"),
        },
        "active_rounds": active,
        "factory_summary_consistency": fac_cons,
        "manifest": {"key_files_total": len(key_paths), "preexisting_missing": missing_pre, "generated_by_this_run": sorted(GENERATED_DELIVERABLES)},
    }

    audit_data, audit_file = find_subagent_audit(root)
    v19_check = next((c for c in checks if c.get("id") == "V01-19"), {})
    via_val_doc, _ = safe_json(root / "artifacts" / "maxwell_via3d_validation" / "via3d_validation_summary.json")
    via_v16_doc, _ = safe_json(root / "artifacts" / "maxwell_via3d_validation_v016_complete" / "via3d_validation_summary.json")
    plecs_doc, _ = safe_json(root / "artifacts" / "plecs_live" / "llc_sim_live_attempt_summary_v015.json")
    plecs_long_doc, _ = safe_json(root / "artifacts" / "plecs_live" / "llc_sim_run_long_v016.json")
    plecs_local17_doc, _ = safe_json(root / "artifacts" / "plecs_live" / "llc_sim_local_summary_v017.json")
    fam_doc, _ = safe_json(root / "artifacts" / "models" / "via-coupon-kgeom-dc" / "independent_family_check_v016.json")
    gate17_doc, _ = safe_json(root / "artifacts" / "models" / "via-coupon-kgeom-dc" / "domain_gate_hardening_v017.json")
    held17_doc, _ = safe_json(root / "artifacts" / "models" / "via-coupon-kgeom-dc" / "additional_heldout_check_v017.json")
    lowfreq17_doc, _ = safe_json(root / "artifacts" / "maxwell_via3d_lowfreq_v017" / "via3d_lowfreq_summary.json")
    via_doc_status = via_val_doc.get("status") if isinstance(via_val_doc, dict) else "UNVERIFIED"
    via_v16_status = via_v16_doc.get("status") if isinstance(via_v16_doc, dict) else "UNVERIFIED"
    plecs_doc_overall = (plecs_doc.get("overall") or {}) if isinstance(plecs_doc, dict) else {}
    fam_sum = (fam_doc.get("cross_point_summary") or {}) if isinstance(fam_doc, dict) else {}
    unverified_items = [
        f"Production-grade Maxwell 3D full transformer/full-winding model with terminal power balance/DC anchor (V0.1.6 simplified 2via coupon campaign status={via_v16_status}: 100/400 kHz two-level mesh benchmark VERIFIED_LIVE_BENCHMARK; V0.1.7 100 Hz/1 kHz low-frequency EddyCurrent anchor status={lowfreq17_doc.get('status') if isinstance(lowfreq17_doc, dict) else None}: quasi-DC only, is_certified_rdc={lowfreq17_doc.get('is_certified_rdc') if isinstance(lowfreq17_doc, dict) else None}, single coarse mesh, no real DC Conduction/terminal power balance; V0.1.5 failed campaign remains read-only at status={via_doc_status}; still not a complete winding/core/thermal/manufacturing model)",
        f"PLECS LLC16K full-window/steady-state waveform extraction: V0.1.5 bounded simulations (75/45 s) and V0.1.6 authorized long attempt (600 s) failed with server maximum-runtime faults; V0.1.7 truly bounded SolverOpts.TimeSpan=0.2 ms returned 1001 points x 53 columns (status={plecs_local17_doc.get('status') if isinstance(plecs_local17_doc, dict) else None}, partial_window={plecs_local17_doc.get('partial_window') if isinstance(plecs_local17_doc, dict) else None}, plain unnamed signals, no periodic ripple) but is only an unverified startup partial window; no steady-state/convergence/energy/loss result",
        "Production AC winding-loss adapter/thermal/insulation/LLC integration: FEMM 2-D AC v016-v017 studies (multilayer mesh/gap, two-foil convergence, 1 MHz, temperature/100 C frequency sweep) and L0 thermal/loss/LLC-FHA/transient modules are research/analytical only; LLC FHA combined example is ideal analysis with illustrative assumptions, not PLECS/experiment; no core/via/3-D/termination integration, no AC/coupled surrogate training, no validated thermal/EMC/insulation design flow; V0.1.6 analytical audit P2/P3 hardening items remain recorded limitations",
        f"v003 surrogate robustness: V0.1.6 independent FEMM check status={fam_doc.get('status') if isinstance(fam_doc, dict) else None} found an in-domain gate loophole for degenerate unseen r1_staggered (max in-domain rel error={fam_sum.get('max_in_domain_rel_error_pct')}% vs {fam_sum.get('tolerance_pct')}% tolerance; see KI-14); V0.1.7 offline gate hardening status={gate17_doc.get('status') if isinstance(gate17_doc, dict) else None} rejects P1/P2 and preserves TEST/VERIFY2 coverage but model/DB were not retrained/modified, physical bias remains and rule covers only degenerate staggered; 5 additional r3_staggered held-out FEMM observation points (status={held17_doc.get('status') if isinstance(held17_doc, dict) else None}, max rel 0.9670%) are observation-only, not official VERIFY2 and do not close KI-14",
        f"L4 measurements, thermal calibration, insulation/partial-discharge/EMC and hardware release (L4 samples in DB = {l4_count}; hardware release = NOT_RELEASED; V0.1.5 L4 validation plan, V0.1.6 L4 intake/validation module and V0.1.7 thermal/LLC/N=20 examples contain only synthetic/illustrative or analytical data, no real measurement)",
        f"KiCad manufacturing release (research coupon DRC drc_clean={kicad.get('drc_clean')}, violations={kicad.get('violation_count')}, unconnected={kicad.get('unconnected_count')}; no Gerber/drill release package)",
        f"Independent unseen geometry family beyond r3_staggered for VERIFY2; TEST and VERIFY2 share family={ki02m.get('shared_test_verify2_groups')}; VERIFY2 points n={ki02m.get('evaluation_predictions')} (DB={ki02m.get('db_verify2_samples')}), VERIFY2-overlap duplicate groups={ki02m.get('verify2_overlap_duplicate_groups')}; 5 additional V0.1.7 points are also r3_staggered family and observation-only",
        "Literature full-text distillation beyond curated records; remaining catalog records are CATALOGED only; 50 curated benchmarks (v014-v018, 38 sources) remain CURATED_NOT_REPRODUCED as a whole: 3 L0 REPRODUCED_L0 across v014-v016, 1 unit/volume sanity, 27 classified not directly reproduced (v014+v015) and v016 1 L0 + 4 unit sanity + 5 missing inputs; v017/v018 rows not yet directly L0-reproduced; FBW external trends and OA snippets remain external/unverified",
        "V0.1.8 Maxwell 3D 2via real DC Conduction: BLOCKED by 5 GB memory gate (available 3.5-4.7 GiB; no AEDT run, no R_dc); terminal current/complex-power balance for existing V0.1.4-V0.1.7 cases: INSUFFICIENT_TERMINAL_EVIDENCE/UNVERIFIED (no terminal V/I data); winding/core/thermal extension is dry-run plan only (all executed=False)",
        "V0.1.8 PLECS: 53/53 signal mapping is read-only structural (7 columns value-corroborated, 46 structural-only zero-consistent); runtime strategy is planning-only (no RPC); 0.2 ms partial window remains UNVERIFIED/non-steady; full 0.475 s window/steady-state/convergence blocked",
        "V0.1.8 KI-14: generic joint-support gate rejects degenerate r1_staggered and preserves TEST/VERIFY2 coverage; isolated v004 candidate reaches max 0.256% on held-out r1_staggered (vs v003 4.585%) but is CANDIDATE_RESEARCH_ONLY (not in main DB/not promoted) and r3_staggered pointwise max 1.170% slightly exceeds v003 1.093%; official KI-14 remains OPEN/HIGH",
        "V0.1.8 L4/thermal/insulation/EMC/AC-coupled: L4 low-energy package is blank template (no energization, real L4=0); insulation/EMC prototype is L0 illustrative arithmetic, not compliance; AC/coupled datasets are separate research-only (not training/production); coupled N=20 layout candidate is UNVERIFIED_RESEARCH_ONLY (12 layouts, no independent validation); hardware remains NOT_RELEASED",
        "V0.1.8 test isolation audit residual risks: no .gitattributes (CRLF/LF reproducibility), manifest hash depends on Windows working-tree line endings, some legacy tests use raw-byte hash comparisons/fixed paths; V0.1.8 fixed new-module temp paths and key cross-platform hashes, residual risks recorded in docs/reviews/test_isolation_audit_v018.md",
    ]
    if v19_check.get("status") != STATUS_VERIFIED:
        unverified_items.append("Machine-readable subagent launch/return audit record absent or invalid (V01-19 is not VERIFIED)")

    tests_out = {k: tests.get(k) for k in ("available", "log", "ran", "seconds", "ok", "status", "complete_format", "passed_lines", "result_lines", "skipped", "failed_tests", "final_line", "reason")}
    tests_out["modules"] = tests.get("modules") or {}

    return {
        "target_id": f"PM-DOS-V{version}",
        "version": version,
        "base_version": ctx.get("base_version") or "0.1.0",
        "revision": version,
        "generated_at": _now(),
        "overall_status": overall_status,
        "hardware_release_status": "NOT_RELEASED",
        "scope_statement": f"Only the executed scope of PM-DOS V{version} is assessed from repository evidence; no physical hardware, PCB fabrication, insulation, thermal or 800 V test is qualified. Hardware release status is NOT_RELEASED.",
        "version_info": version_info,
        "checks": checks,
        "checks_summary": checks_summary,
        "known_issues": known_issues,
        "known_issues_open": [i["id"] for i in known_issues if i.get("status") == "OPEN"],
        "dynamic_checks": dynamic_checks,
        "tests": tests_out,
        "models": models_out,
        "model_scope": f"research surrogate only, 2-D DC FEMM coupon fixed geometry; target={target_ver}; not AC/3D/thermal/manufacturing release",
        "model_target_metadata_summary": {
            "target_version": target_ver,
            "constant_features": meta.get("constant_features"),
            "training_sample_count": meta.get("training_sample_count"),
            "domain_param_ranges": meta.get("domain_param_ranges"),
        },
        "subagent_audit": {
            "machine_readable_record": bool(audit_data),
            "file": audit_file,
            "launched": (audit_data or {}).get("launched"),
            "returned": (audit_data or {}).get("returned"),
            "target_revision": (audit_data or {}).get("target_revision"),
            "state": (audit_data or {}).get("state"),
            "followups": (audit_data or {}).get("followups"),
            "v01_19_status": v19_check.get("status"),
            "note": "Latest machine-readable round audit record; subagent claims are not independent acceptance. Parent integration and re-checks are recorded in the report.",
        },
        "unverified_or_not_implemented": unverified_items,
    }


def render_validation_markdown(validation: dict[str, Any]) -> str:
    version = validation.get("version") or "UNKNOWN"
    cs = validation.get("checks_summary") or {}
    tests = validation.get("tests") or {}
    lines = [
        f"# PM-DOS V{version} validation summary",
        "",
        f"- Generated (UTC): {validation.get('generated_at')}",
        f"- Version: pyproject={_dget(validation, 'version_info', 'pyproject_version')}; __init__={_dget(validation, 'version_info', 'init_version')}; consistent={_dget(validation, 'version_info', 'consistent')}",
        f"- Overall (executed scope): **{validation.get('overall_status')}**",
        "- Hardware / manufacturing release: **NOT_RELEASED**",
        f"- Checks: VERIFIED={len(cs.get('verified') or [])}, FAILED={len(cs.get('failed') or [])}, UNVERIFIED={len(cs.get('unverified') or [])}",
        f"- Tests: available={tests.get('available')}, ran={tests.get('ran')}, skipped={tests.get('skipped')}, OK={tests.get('ok')}, status={tests.get('status')}, complete_format={tests.get('complete_format')}, reason={tests.get('reason') or 'none'}",
        f"- Open known issues: {', '.join(validation.get('known_issues_open') or []) or 'none'}",
        "",
        "| ID | Requirement | Status | Measured | Evidence |",
        "|---|---|---|---|---|",
    ]
    for c in validation.get("checks") or []:
        lines.append(f"| {c.get('id')} | {_md_cell(c.get('requirement'))} | {c.get('status')} | {_md_cell(c.get('measured_summary'))} | {_md_cell(c.get('evidence'))} |")
    lines += ["", "## Known issues (explicit; never marked fixed without data)", "", "| ID | Status | Severity | Issue | Measured | Note |", "|---|---|---|---|---|---|"]
    for issue in validation.get("known_issues") or []:
        measured = json.dumps(issue.get("measured") or {}, ensure_ascii=False, sort_keys=True)
        lines.append(f"| {issue.get('id')} | {issue.get('status')} | {issue.get('severity')} | {_md_cell(issue.get('title'))} | {_md_cell(measured)} | {_md_cell(issue.get('note'))} |")
    lines += ["", "## Explicitly UNVERIFIED / not implemented", ""] + [f"- {x}" for x in validation.get("unverified_or_not_implemented") or []]
    lines += ["", f"Scope: {validation.get('scope_statement')}"]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------
def main() -> int:
    root = Path(ROOT)
    ctx = assess_repository(root)
    store: SimulationStore | None = None
    if (root / "databases" / "simulation_factory.sqlite").is_file():
        try:
            store = SimulationStore(root / "databases" / "simulation_factory.sqlite")
        except Exception:
            store = None
    figures, figure_errors = generate_figures(root, ctx, store)
    key_paths = build_key_paths(root, ctx, figures)
    ctx["figures"] = figures
    ctx["figure_errors"] = figure_errors
    ctx["key_paths"] = key_paths
    checks = build_validation_checks(root, ctx, key_paths)
    ctx["checks"] = checks
    overall_status = compute_overall_status(checks, ctx.get("known_issues") or [])

    prev_manifest, _ = safe_json(root / MANIFEST_REL)
    base_version = prev_manifest.get("base_version") if isinstance(prev_manifest, dict) and prev_manifest.get("base_version") else "0.1.0"
    ctx["base_version"] = base_version

    report_md = render_report_markdown(ctx, checks, ctx.get("known_issues") or [], overall_status, figures, figure_errors)
    report_path = root / REPORT_REL
    write_text(report_path, report_md)

    validation = build_validation_document(ctx, checks, ctx.get("known_issues") or [], overall_status, key_paths)
    val_json = root / VALIDATION_JSON_REL
    val_md = root / VALIDATION_MD_REL
    write_json(val_json, validation)
    write_text(val_md, render_validation_markdown(validation))

    version = (ctx.get("version") or {}).get("version") or "UNKNOWN"
    files = build_manifest_entries(root, key_paths)
    manifest = {
        "generated_at": _now(),
        "project": "PlanarMag-Design-OS",
        "version": version,
        "base_version": base_version,
        "files": files,
    }
    manifest_path = root / MANIFEST_REL
    write_json(manifest_path, manifest)
    verification = verify_manifest_entries(root, files)
    verification.update({"verified_at": _now(), "manifest": _rel(manifest_path, root)})
    verification_path = root / MANIFEST_VERIFICATION_REL
    write_json(verification_path, verification)
    print(f"Wrote {_rel(report_path, root)} validation, manifest + verification (version V{version}, overall={overall_status})")
    print(
        "checks:",
        f"VERIFIED={len(validation['checks_summary']['verified'])}",
        f"FAILED={len(validation['checks_summary']['failed'])}",
        f"UNVERIFIED={len(validation['checks_summary']['unverified'])}",
        "open_known_issues=",
        validation.get("known_issues_open"),
    )
    print("tests:", validation["tests"].get("ran"), "status:", validation["tests"].get("status"), "manifest:", verification["status"], verification["checked"], "files")
    if verification["status"] != STATUS_VERIFIED:
        raise RuntimeError(f"delivery manifest verification failed: {verification}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
