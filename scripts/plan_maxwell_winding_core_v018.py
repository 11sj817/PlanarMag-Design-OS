#!/usr/bin/env python
"""V0.1.8 staged Maxwell 3D winding / pad / core / thermal PLAN generator (offline only).

This script produces an auditable, **unexecuted** plan for extending the validated
simplified 2via Maxwell 3D EddyCurrent coupon towards a full planar winding with
capture pads / antipads, a multi-layer multi-turn winding, a magnetic core and a
thermal-coupling requirements stage:

* Stage A - 2via coupon + capture pads + floating antipad reference plane
* Stage B - 4-layer / multi-turn planar winding, series/parallel ports, excitation/return
* Stage C - planar core material/geometry + EddyCurrent vs Magnetic Transient applicability
* Stage D - thermal coupling requirements only (NOT a thermal FEA model)

Hard rules honoured here
------------------------
* No AEDT start, no ``ansys`` / ``pyaedt`` import, no solver run, no model build.
* Every plan operation / gate is ``executed=False`` / ``evaluated=False``.
* No new result, convergence value or design-release claim is produced.  Hardware
  remains ``NOT_RELEASED``; nothing in the artifact is usable for design release.
* Existing artifacts are read read-only for traceability (relative paths + SHA-256
  and quoted history values only); they are never modified.
* Default CLI mode writes nothing.  ``--write-artifacts`` writes only
  ``artifacts/maxwell_winding_core_plan_v018.json`` (< 150 KB) and ``.md``.

CLI
---
``python scripts/plan_maxwell_winding_core_v018.py``
    dry-run summary JSON to stdout; no file writes.
``python scripts/plan_maxwell_winding_core_v018.py --print-json``
    full artifact JSON to stdout; no file writes.
``python scripts/plan_maxwell_winding_core_v018.py --write-artifacts [--outdir DIR]``
    atomically write the compact JSON artifact and Markdown summary.
``python scripts/plan_maxwell_winding_core_v018.py --validate-artifact PATH``
    read-only schema / all-executed-false / host-path validator for an artifact JSON.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sys
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.solvers.maxwell import winding_core_plan_v018 as spec  # noqa: E402

GENERATOR = "scripts/plan_maxwell_winding_core_v018.py"
ARTIFACT_DIR = ROOT / "artifacts"
DEFAULT_JSON_PATH = ARTIFACT_DIR / spec.ARTIFACT_FILENAME
DEFAULT_MD_PATH = ARTIFACT_DIR / spec.MARKDOWN_FILENAME

EVIDENCE_FILES = {
    "v014_via3d_summary": "artifacts/maxwell_via3d/via3d_live_summary.json",
    "v015_validation_summary": "artifacts/maxwell_via3d_validation/via3d_validation_summary.json",
    "v016_partial_summary": "artifacts/maxwell_via3d_validation_v016/via3d_validation_summary.json",
    "v016_complete_validation_summary": "artifacts/maxwell_via3d_validation_v016_complete/via3d_validation_summary.json",
    "v017_lowfreq_summary": "artifacts/maxwell_via3d_lowfreq_v017/via3d_lowfreq_summary.json",
    "v016_anchor_plan": "artifacts/maxwell_via_anchor_plan_v016.json",
    "planar3d_plan": "artifacts/maxwell_planar3d_plan.json",
}

#: Host-path pattern for artifact hygiene (relative paths and <TEMP> placeholders only).
_HOST_PATH_RE = re.compile(r"[A-Za-z]:[\\/]|\\\\Users\\\\|/Users/|/home/|19863|AppData", re.IGNORECASE)

STATUS_PLAN = spec.STATUS_PLAN
STATUS_GATE = spec.STATUS_GATE
HARDWARE_RELEASE_STATUS = spec.HARDWARE_RELEASE_STATUS

#: Pre-registered thresholds for FUTURE live runs.  None is evaluated by this script.
GATE_THRESHOLDS: dict[str, float] = {
    "energy_error_pct_max": 1.0,
    "delta_energy_pct_max": 1.0,
    "mesh_convergence_rel_change_max_A": 0.03,
    "mesh_convergence_rel_change_max_B": 0.05,
    "mesh_convergence_rel_change_max_C": 0.05,
    "kcl_relative_imbalance_max": 0.01,
    "terminal_power_vs_solid_loss_relative_diff_max": 0.02,
    "terminal_power_target_relative_diff": 0.01,
    "r_from_voltage_vs_r_from_loss_relative_diff_max": 0.01,
    "loss_attribution_sum_relative_diff_max": 0.01,
    "ampere_turn_relative_imbalance_max": 0.01,
    "terminal_current_realization_relative_max": 0.01,
    "rms_peak_anchor_relative_diff_max": 0.01,
    "core_flux_margin_below_saturation_min": 0.20,
    "core_energy_balance_relative_diff_max": 0.02,
    "thermal_temperature_convergence_k": 1.0,
    "thermal_loss_convergence_relative": 0.01,
    "thermal_max_iterations": 3,
    "thermal_temperature_margin_k": 10.0,
    "planned_mesh_min_levels": 2,
    "planned_min_adaptive_passes": 1,
}

#: Relative time/convergence <-> budget gates that are checked per live case.
SHARED_GATE_RULES = {
    "CONV": (
        "Final adaptive pass Energy Error (%) <= 1.0 and Delta Energy (%) <= 1.0; normal completion "
        "message with no solver error; mesh statistics and setup readback saved."
    ),
    "PROV": (
        "Solver/version, geometry signature, material/operating point, mesh/setup settings, raw loss "
        "files/sha256, messages, timestamps and temp-cleanup manifest saved; old artifacts unchanged."
    ),
    "BUDGET": (
        "Case ran inside its recommended timebox and only after the runtime available-memory gate "
        "(memory_gate_gb) passed; no AEDT kill of pre-existing processes."
    ),
}


# ---------------------------------------------------------------------------
# Basic helpers
# ---------------------------------------------------------------------------
def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _dig(data: Any, *keys: Any, default: Any = None) -> Any:
    current = data
    for key in keys:
        if isinstance(current, dict) and key in current:
            current = current[key]
        elif isinstance(current, list) and isinstance(key, int) and 0 <= key < len(current):
            current = current[key]
        else:
            return default
        if current is None:
            return default
    return current


def _safe_float(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _mohm(ohm: Any) -> float | None:
    value = _safe_float(ohm)
    if value is None:
        return None
    return float(f"{value * 1e3:.12g}")


def _mm(value_m: Any) -> float | None:
    value = _safe_float(value_m)
    if value is None:
        return None
    return float(f"{value * 1e3:.12g}")


def _all_executed_false(value: Any, path: str = "$") -> tuple[bool, list[str]]:
    ok = True
    problems: list[str] = []
    if isinstance(value, dict):
        for key, item in value.items():
            if key == "executed" and item is not False:
                ok = False
                problems.append(f"{path}.executed={item!r}")
            child_ok, child_problems = _all_executed_false(item, f"{path}.{key}")
            ok = ok and child_ok
            problems.extend(child_problems)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            child_ok, child_problems = _all_executed_false(item, f"{path}[{index}]")
            ok = ok and child_ok
            problems.extend(child_problems)
    return ok, problems


def _count_executed_flags(value: Any) -> int:
    count = 0
    if isinstance(value, dict):
        for key, item in value.items():
            if key == "executed":
                count += 1
            count += _count_executed_flags(item)
    elif isinstance(value, list):
        for item in value:
            count += _count_executed_flags(item)
    return count


def _sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def write_text_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, path)


def serialize_json(payload: dict[str, Any]) -> str:
    """Compact strict JSON (single line, like maxwell_planar3d_plan.json) to stay well under 150 KB."""
    return json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n"


def write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    write_text_atomic(path, serialize_json(payload))


# ---------------------------------------------------------------------------
# Read-only evidence loading (relative paths + SHA-256 + quoted history only)
# ---------------------------------------------------------------------------
def load_evidence(root: str | Path | None = None) -> dict[str, Any]:
    """Read existing compact artifacts read-only; record hashes and quote history."""
    root_path = Path(root) if root is not None else ROOT
    files: dict[str, Any] = {}
    parsed: dict[str, Any] = {}
    for key, relpath in EVIDENCE_FILES.items():
        path = root_path / relpath
        entry: dict[str, Any] = {"relpath": relpath, "exists": False, "size_bytes": None, "sha256": None}
        if path.is_file():
            raw = path.read_bytes()
            canonical = raw.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
            entry["exists"] = True
            entry["size_bytes"] = len(canonical)
            entry["sha256"] = _sha256_bytes(canonical)
            if path.suffix.lower() == ".json":
                try:
                    data = json.loads(raw.decode("utf-8"))
                except Exception as exc:  # pragma: no cover - filesystem dependent
                    entry["parse_error"] = f"{type(exc).__name__}: {exc}"
                else:
                    if isinstance(data, dict):
                        parsed[key] = data
                    else:
                        entry["parse_error"] = "JSON root is not an object"
        files[key] = entry
    return {
        "policy": (
            "existing artifacts are read read-only; only relative repository paths, raw-byte SHA-256, "
            "sizes and compact quoted values are recorded; source files are never modified"
        ),
        "files": files,
        "quoted_history": _extract_quoted_history(parsed),
    }


def _extract_quoted_history(parsed: dict[str, Any]) -> dict[str, Any]:
    history: dict[str, Any] = {}

    # ---- V0.1.4 100 kHz coarse 2via coupon ----
    v014 = parsed.get("v014_via3d_summary")
    if isinstance(v014, dict):
        result0 = _dig(v014, "results", 0, default={}) or {}
        stats = _dig(v014, "mesh_and_convergence", "statistics", default={}) or {}
        passes = _dig(v014, "mesh_and_convergence", "adaptive_passes", default=[]) or []
        history["v014_100khz_coarse"] = {
            "available": True,
            "source": EVIDENCE_FILES["v014_via3d_summary"],
            "status": v014.get("status"),
            "verified_live": v014.get("verified_live"),
            "is_solver_result": v014.get("is_solver_result"),
            "frequency_hz": result0.get("frequency_hz"),
            "r_ac_mohm": _mohm(result0.get("r_ac_equivalent_ohm")),
            "raw_solid_loss_w": _safe_float(result0.get("raw_solid_loss_w")),
            "total_mesh_elements": stats.get("total_mesh_elements"),
            "top_copper_tets": _dig(stats, "objects", "top_copper", "num_tets"),
            "mesh_max_length_mm": _mm(_dig(v014, "model", "config", "mesh_max_length_m")),
            "adaptive_passes": len(passes),
            "note": "simplified 2via coupon, UNVERIFIED_LIVE; historical reference only",
        }
    else:
        history["v014_100khz_coarse"] = {"available": False, "source": EVIDENCE_FILES["v014_via3d_summary"]}

    # ---- V0.1.6 complete validation campaign ----
    v016 = parsed.get("v016_complete_validation_summary")
    if isinstance(v016, dict):
        cases: dict[str, Any] = {}
        for case in v016.get("cases", []) or []:
            if not isinstance(case, dict):
                continue
            case_id = str(case.get("case_id"))
            result0 = _dig(case, "results", 0, default={}) or {}
            stats = _dig(case, "mesh_and_convergence", "statistics", default={}) or {}
            harness = case.get("harness", {}) or {}
            cases[case_id] = {
                "case_status": case.get("case_status"),
                "solved": case.get("solved"),
                "required": case.get("required"),
                "frequency_hz": _safe_float(case.get("frequency_hz")),
                "mesh_max_length_mm": _safe_float(case.get("mesh_max_length_mm")),
                "total_mesh_elements": stats.get("total_mesh_elements"),
                "top_copper_tets": _dig(stats, "objects", "top_copper", "num_tets"),
                "r_ac_mohm": _mohm(result0.get("r_ac_equivalent_ohm")),
                "raw_solid_loss_w": _safe_float(result0.get("raw_solid_loss_w")),
                "elapsed_s": _safe_float(case.get("elapsed_s")),
                "solve_s": _safe_float(_dig(case, "solve", "solve_s")),
                "available_memory_gb_before": _safe_float(_dig(harness, "memory_before", "available_physical_gb")),
            }
        mesh_conv = _dig(v016, "mesh_convergence", "per_frequency", default={}) or {}
        history["v016_complete"] = {
            "available": True,
            "source": EVIDENCE_FILES["v016_complete_validation_summary"],
            "status": v016.get("status"),
            "campaign_complete": v016.get("campaign_complete"),
            "scope_note": "simplified 2via coupon benchmark only; no pads/antipads/core/thermal/full winding",
            "executed_case_count": _dig(v016, "campaign", "executed_case_count"),
            "solved_case_count": _dig(v016, "campaign", "solved_case_count"),
            "mesh_tolerance_rel": _dig(v016, "campaign", "mesh_tolerance_rel"),
            "cases": cases,
            "mesh_convergence_signed_change_pct": {
                key: _safe_float(_dig(mesh_conv, key, "signed_relative_change_pct"))
                for key in ("100k", "400k")
            },
            "frequency_trend": {
                "direction": _dig(v016, "frequency_trend", "direction"),
                "passed": _dig(v016, "frequency_trend", "passed"),
            },
            "raw_cleanup_total_bytes": _dig(v016, "raw_cleanup_total", "total_bytes_deleted"),
            "memory_peak_measured": False,
        }
    else:
        history["v016_complete"] = {"available": False, "source": EVIDENCE_FILES["v016_complete_validation_summary"]}

    # ---- V0.1.7 low-frequency quasi-DC anchor ----
    v017 = parsed.get("v017_lowfreq_summary")
    if isinstance(v017, dict):
        anchor = v017.get("lowfreq_anchor", {}) or {}
        v017_cases = []
        for case in v017.get("cases", []) or []:
            if not isinstance(case, dict):
                continue
            result0 = _dig(case, "results", 0, default={}) or {}
            stats = _dig(case, "mesh_and_convergence", "statistics", default={}) or {}
            v017_cases.append(
                {
                    "case_id": case.get("case_id"),
                    "case_status": case.get("case_status"),
                    "frequency_hz": _safe_float(case.get("frequency_hz")),
                    "elapsed_s": _safe_float(case.get("elapsed_s")),
                    "solve_s": _safe_float(_dig(case, "solve", "solve_s")),
                    "r_ac_mohm": _mohm(result0.get("r_ac_equivalent_ohm")),
                    "raw_solid_loss_w": _safe_float(result0.get("raw_solid_loss_w")),
                    "total_mesh_elements": stats.get("total_mesh_elements"),
                    "top_copper_tets": _dig(stats, "objects", "top_copper", "num_tets"),
                }
            )
        history["v017_lowfreq"] = {
            "available": True,
            "source": EVIDENCE_FILES["v017_lowfreq_summary"],
            "status": v017.get("status"),
            "status_qualifier": v017.get("status_qualifier"),
            "is_certified_rdc": v017.get("is_certified_rdc"),
            "verified_live": v017.get("verified_live"),
            "source_tier": v017.get("source_tier"),
            "anchor_100hz": {
                "r_ac_mohm": _mohm(anchor.get("r_ac_equivalent_ohm")),
                "raw_solid_loss_w": _safe_float(anchor.get("raw_solid_loss_w")),
                "frequency_hz": _safe_float(anchor.get("frequency_hz")),
            },
            "cases": v017_cases,
            "raw_cleanup_total_bytes": _dig(v017, "raw_cleanup_totals", "total_bytes_deleted"),
            "postchecks_not_performed_count": len(v017.get("postchecks_not_performed") or []),
            "note": "quasi-DC low-frequency EddyCurrent anchor ONLY; not DC Conduction and not a certified R_dc",
        }
    else:
        history["v017_lowfreq"] = {"available": False, "source": EVIDENCE_FILES["v017_lowfreq_summary"]}

    # ---- V0.1.6 anchor plan + planar3d dry-run plan (quoted as plan-only, not results) ----
    anchor_plan = parsed.get("v016_anchor_plan")
    if isinstance(anchor_plan, dict):
        flags_ok, _ = _all_executed_false(anchor_plan)
        history["v016_anchor_plan"] = {
            "available": True,
            "source": EVIDENCE_FILES["v016_anchor_plan"],
            "status": anchor_plan.get("status"),
            "artifact_kind": anchor_plan.get("artifact_kind"),
            "executed": anchor_plan.get("executed"),
            "all_executed_flags_false": flags_ok,
            "evaluated_gates": _dig(anchor_plan, "plan_summary", "evaluated_acceptance_criteria"),
            "note": "dry-run DC/low-frequency/power-balance plan only; never executed",
        }
    else:
        history["v016_anchor_plan"] = {"available": False, "source": EVIDENCE_FILES["v016_anchor_plan"]}

    planar3d = parsed.get("planar3d_plan")
    if isinstance(planar3d, dict):
        flags_ok, _ = _all_executed_false(planar3d)
        history["planar3d_dry_run"] = {
            "available": True,
            "source": EVIDENCE_FILES["planar3d_plan"],
            "status": planar3d.get("status"),
            "executed": planar3d.get("executed"),
            "solve_executed": planar3d.get("solve_executed"),
            "all_executed_flags_false": flags_ok,
            "model_scope": planar3d.get("model_scope"),
            "note": "dry-run 8-layer 4P4S block/interleaved coupon plan only; no core, no solve",
        }
    else:
        history["planar3d_dry_run"] = {"available": False, "source": EVIDENCE_FILES["planar3d_plan"]}
    return history


# ---------------------------------------------------------------------------
# Gate / export helpers
# ---------------------------------------------------------------------------
def make_gate(
    gate_id: str,
    stage_id: str,
    criterion: str,
    thresholds: dict[str, Any],
    evidence_required: list[str],
    applies_to: list[str],
    *,
    precondition_satisfied: bool | None = None,
) -> dict[str, Any]:
    gate: dict[str, Any] = {
        "gate_id": gate_id,
        "stage_id": stage_id,
        "criterion": criterion,
        "thresholds": dict(thresholds),
        "evidence_required": list(evidence_required),
        "applies_to": list(applies_to),
        "evaluated": False,
        "passed": None,
        "status": STATUS_GATE,
    }
    if precondition_satisfied is not None:
        gate["precondition_satisfied"] = bool(precondition_satisfied)
    return gate


def make_export(
    export_id: str,
    quantity: str,
    unit: str,
    how: str,
    *,
    status: str = "PLANNED_NOT_EXTRACTED",
) -> dict[str, Any]:
    return {
        "export_id": export_id,
        "quantity": quantity,
        "unit": unit,
        "how": how,
        "status": status,
        "extracted": False,
        "executed": False,
    }


def _budget_blocks(
    cases: list[dict[str, Any]],
    *,
    stage_campaign_budget_s: int | None,
    stage_campaign_budget_note: str,
    historical_host_note: str,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]:
    summary = spec.summarize_stage_budgets(cases)
    summary.update(
        {
            "applicable": True,
            "executed": False,
            "estimated": True,
            "estimate_kind": "planning_estimate_not_measured",
            "stage_campaign_budget_s": stage_campaign_budget_s,
            "stage_campaign_budget_note": stage_campaign_budget_note,
        }
    )
    mesh_budget = {
        "applicable": True,
        "estimated": True,
        "executed": False,
        "estimate_kind": "planning_estimate_not_measured",
        "per_case": {
            case["case_id"]: {
                "elements_low": case["elements_low"],
                "elements_base": case["elements_base"],
                "elements_high": case["elements_high"],
                "mesh_max_length_mm": case["mesh_max_length_mm"],
                "mesh_max_elements": case["mesh_max_elements"],
            }
            for case in cases
        },
        "required_elements_base_total": summary["required_elements_base_total"],
        "required_elements_high_total": summary["required_elements_high_total"],
        "note": "element counts are scaling estimates from 179100/303940-element 2via coupon history, not measured",
    }
    memory_budget = {
        "applicable": True,
        "estimated": True,
        "executed": False,
        "estimate_kind": "planning_estimate_not_measured",
        "per_case": {
            case["case_id"]: {
                "memory_peak_gb_base": case["memory_peak_gb_base"],
                "memory_peak_gb_high": case["memory_peak_gb_high"],
                "memory_gate_gb": case["memory_gate_gb"],
            }
            for case in cases
        },
        "stage_max_memory_gate_gb": summary["memory_gate_gb_max"],
        "runtime_available_memory_gate_required": True,
        "peak_process_memory_historically_measured": False,
        "historical_host_note": historical_host_note,
        "note": (
            "gate = max(5.0 GB, base_peak_gb + 2.0 GB) under the 10 GB per 1e6 elements planning "
            "assumption; the gate must be checked against actual available physical memory before any run"
        ),
    }
    time_budget = {
        "applicable": True,
        "estimated": True,
        "executed": False,
        "estimate_kind": "planning_estimate_not_measured",
        "per_case": {
            case["case_id"]: {
                "solve_s_low": case["solve_s_low"],
                "solve_s_base": case["solve_s_base"],
                "solve_s_high": case["solve_s_high"],
                "case_elapsed_s_low": case["case_elapsed_s_low"],
                "case_elapsed_s_base": case["case_elapsed_s_base"],
                "case_elapsed_s_high": case["case_elapsed_s_high"],
                "solve_s_worst_case_max_passes_base": case["solve_s_worst_case_max_passes_base"],
                "recommended_case_timebox_s": case["recommended_case_timebox_s"],
            }
            for case in cases
        },
        "required_case_elapsed_s_base_total": summary["required_case_elapsed_s_base_total"],
        "required_case_elapsed_s_high_total": summary["required_case_elapsed_s_high_total"],
        "stage_campaign_budget_s": stage_campaign_budget_s,
        "stage_campaign_budget_note": stage_campaign_budget_note,
        "note": "estimate assumes 2 adaptive passes; worst-case 12-pass time is reported separately",
    }
    return mesh_budget, memory_budget, time_budget, summary


HISTORICAL_HOST_NOTE = (
    "historical host total physical RAM 15.788 GB; available physical memory during V0.1.6/V0.1.7 "
    "successful solves was 4.222-6.202 GB (GlobalMemoryStatusEx snapshots, not peak process memory); "
    "cases whose memory gate exceeds currently available RAM must be deferred, not forced"
)


# ---------------------------------------------------------------------------
# Stage A - 2via coupon + pads + antipad
# ---------------------------------------------------------------------------
def build_stage_a() -> dict[str, Any]:
    base_coarse = spec.default_stage_a_baseline()
    base_fine = replace(
        base_coarse,
        design_name="via_pad_antipad_fine_EC",
        mesh_max_length_m=0.15e-3,
        mesh_max_elements=300_000,
    )
    spec_coarse = spec.TwoViaPadAntipadSpec(baseline=base_coarse)
    spec_fine = spec.TwoViaPadAntipadSpec(baseline=base_fine)
    checks_coarse = spec_coarse.check_geometry()
    checks_fine = spec_fine.check_geometry()
    draft = spec_coarse.geometry_plan_draft()

    case_defs = [
        {
            "case_id": "A1_coarse_100k",
            "design_name": base_coarse.design_name,
            "frequency_hz": 100.0e3,
            "frequency_khz": 100.0,
            "required": True,
            "mesh_max_length_m": 0.20e-3,
            "mesh_max_elements": 250_000,
            "geometry_factor": {"low": 1.30, "base": 1.55, "high": 2.00},
            "purpose": "Stage A coarse 100 kHz pads+antipad solve; primary reference case",
        },
        {
            "case_id": "A2_fine_100k",
            "design_name": base_fine.design_name,
            "frequency_hz": 100.0e3,
            "frequency_khz": 100.0,
            "required": True,
            "mesh_max_length_m": 0.15e-3,
            "mesh_max_elements": 450_000,
            "geometry_factor": {"low": 1.30, "base": 1.55, "high": 2.00},
            "purpose": "Stage A fine 100 kHz pads+antipad solve; second mesh level for convergence gate",
        },
        {
            "case_id": "A3_coarse_400k_optional",
            "design_name": "via_pad_antipad_400k_EC",
            "frequency_hz": 400.0e3,
            "frequency_khz": 400.0,
            "required": False,
            "mesh_max_length_m": 0.20e-3,
            "mesh_max_elements": 250_000,
            "geometry_factor": {"low": 1.30, "base": 1.55, "high": 2.00},
            "purpose": "optional 400 kHz coarse pads+antipad solve for frequency-trend and loss-attribution confidence",
        },
    ]
    cases: list[dict[str, Any]] = []
    for definition in case_defs:
        data = dict(definition)
        budget = spec.estimate_case_budget(
            data["case_id"],
            data.pop("geometry_factor"),
            data.pop("mesh_max_length_m"),
            mesh_max_elements=data.pop("mesh_max_elements"),
        )
        data.update(budget)
        data.pop("assumptions", None)
        data.update(
            {
                "case_status": "PLANNED_NOT_EXECUTED",
                "executed": False,
                "solution_type": "EddyCurrent",
                "maximum_passes": 12,
                "minimum_passes": 1,
                "percent_error": 1.0,
                "cores": 2,
            }
        )
        cases.append(data)

    mesh_budget, memory_budget, time_budget, summary = _budget_blocks(
        cases,
        stage_campaign_budget_s=1500,
        stage_campaign_budget_note=(
            "1500 s stage cap covers A1+A2 base estimate (~794 s) and high estimate (~1496 s); optional "
            "A3 adds ~310 s base and only runs if remaining budget/memory allow"
        ),
        historical_host_note=HISTORICAL_HOST_NOTE,
    )
    gates = [
        make_gate(
            "A-CONV-01",
            "A",
            SHARED_GATE_RULES["CONV"],
            {
                "energy_error_pct_max": GATE_THRESHOLDS["energy_error_pct_max"],
                "delta_energy_pct_max": GATE_THRESHOLDS["delta_energy_pct_max"],
                "planned_min_adaptive_passes": GATE_THRESHOLDS["planned_min_adaptive_passes"],
            },
            ["convergence.prop", "aedt_messages", "export_mesh_stats", "setup_props_readback"],
            [case["case_id"] for case in cases],
        ),
        make_gate(
            "A-MESH-01",
            "A",
            "Two-level mesh convergence of R_ac at 100 kHz between A1 (0.20 mm) and A2 (0.15 mm): "
            "abs(R_fine - R_coarse)/R_coarse <= threshold with real mesh refinement (more elements, smaller h).",
            {
                "mesh_convergence_rel_change_max": GATE_THRESHOLDS["mesh_convergence_rel_change_max_A"],
                "planned_mesh_min_levels": GATE_THRESHOLDS["planned_mesh_min_levels"],
            },
            ["A1 and A2 solved R_ac", "total and per-object element counts", "mesh_max_length readback"],
            ["A1_coarse_100k", "A2_fine_100k"],
        ),
        make_gate(
            "A-KCL-01",
            "A",
            "Terminal current balance: abs(I_top_in_outward + I_bottom_outward) / I_ref <= threshold and each "
            "terminal magnitude within 1% of I_ref; internal strip cut-plane current matches and dead-end stub cut <= 0.01 A.",
            {
                "kcl_relative_imbalance_max": GATE_THRESHOLDS["kcl_relative_imbalance_max"],
                "stub_cut_net_current_abs_max_a": 0.01,
            },
            ["terminal currents from fields calculator/terminal report", "internal cut-plane current"],
            ["A1_coarse_100k", "A2_fine_100k", "A3_coarse_400k_optional"],
        ),
        make_gate(
            "A-PWR-01",
            "A",
            "Active terminal power vs total SolidLoss: abs(P_terminal_active - SolidLoss_total)/SolidLoss_total <= 2% "
            "(target <= 1%); P_terminal_active from complex terminal power extraction.",
            {
                "terminal_power_vs_solid_loss_relative_diff_max": GATE_THRESHOLDS[
                    "terminal_power_vs_solid_loss_relative_diff_max"
                ],
                "terminal_power_target_relative_diff": GATE_THRESHOLDS["terminal_power_target_relative_diff"],
            },
            ["terminal V/I and complex power", "raw .sd SolidLoss", "peak/RMS convention confirmation"],
            ["A1_coarse_100k", "A2_fine_100k"],
        ),
        make_gate(
            "A-PWR-02",
            "A",
            "Resistance from terminal V/I vs from loss agree: abs(Re(V_drop/I) - 2*P_solid/I_peak^2) / "
            "(2*P_solid/I_peak^2) <= 1%; reactance X reported, not gated.",
            {"r_from_voltage_vs_r_from_loss_relative_diff_max": GATE_THRESHOLDS["r_from_voltage_vs_r_from_loss_relative_diff_max"]},
            ["terminal complex V/I", "raw SolidLoss", "confirmed amplitude convention"],
            ["A1_coarse_100k", "A2_fine_100k"],
        ),
        make_gate(
            "A-ATTR-01",
            "A",
            "Body-resolved loss attribution: SolidLoss(top_copper incl. pads/barrels) and SolidLoss(antipad_reference_plane) "
            "are non-negative and their sum equals total SolidLoss within 1%; delta R_ac vs V0.1.6 fine coupon is reported "
            "with sign and decomposition (no pre-assumed sign).",
            {"loss_attribution_sum_relative_diff_max": GATE_THRESHOLDS["loss_attribution_sum_relative_diff_max"]},
            ["per-body SolidLoss", "raw total SolidLoss", "quoted V0.1.6 baseline comparison"],
            ["A1_coarse_100k", "A2_fine_100k"],
        ),
        make_gate(
            "A-EXC-01",
            "A",
            "Excitation amplitude convention confirmed: peak-phasor R_ac = 2*P_solid/I_peak^2 is consistent with a "
            "low-frequency quasi-DC or DC-Conduction anchor within 1% (the V0.1.7 100 Hz anchor is NOT a certified R_dc "
            "and did not include terminal power balance).",
            {"rms_peak_anchor_relative_diff_max": GATE_THRESHOLDS["rms_peak_anchor_relative_diff_max"]},
            ["low-frequency/DC anchor comparison", "terminal V/I phase", "convention note"],
            ["A1_coarse_100k", "A2_fine_100k"],
        ),
        make_gate(
            "A-PROV-01",
            "A",
            SHARED_GATE_RULES["PROV"],
            {"required": True},
            ["settings/hash/messages/timestamps", "per-file SHA-256 cleanup manifest", "old-artifact hash check"],
            [case["case_id"] for case in cases],
        ),
    ]
    exports = [
        make_export(
            "A-EXP-01",
            "SolidLoss total and per-body split (top_copper incl. pads/barrels vs antipad_reference_plane)",
            "W",
            "raw .sd SolidLoss SL(<W>) for total (authoritative); per-object SolidLoss via candidate report/fields-calculator "
            "integration (UNVERIFIED API); parse all entries and record provenance",
        ),
        make_export(
            "A-EXP-02",
            "terminal V, I and complex power S = 0.5*V*conj(I_peak) per terminal (I_in, I_out): active P and reactive Q",
            "V, A, W, var",
            "candidate fields-calculator E line integral between terminal faces + terminal current/voltage reports; "
            "sign convention verified from extracted values (UNVERIFIED)",
        ),
        make_export(
            "A-EXP-03",
            "KCL checks: terminal sum, strip cut before first via, via mid-plane split sum, dead-end stub cut",
            "A",
            "candidate fields-calculator surface integral of J on cut planes at z=0.035/0.8/1.565 mm and y/z cut planes; "
            "sum within 1% (candidate locations, UNVERIFIED)",
        ),
        make_export(
            "A-EXP-04",
            "field/current-density sampling suggestions: |J| on via mid-plane z=0.80 mm and pad/barrel junctions, "
            "loss density along strip top surface and pad edge, |B| on x=L/2 plane",
            "A/m^2, W/m^3, T",
            "cut-plane / polyline samples via fields calculator; export sampled grids with coordinates and units; "
            "hash raw exports and delete raw AEDT files after manifest",
        ),
        make_export(
            "A-EXP-05",
            "convergence and mesh evidence: convergence.prop, export_mesh_stats, setup readback, geometry signature",
            "%, count, -",
            "existing V0.1.4/V0.1.7 export pattern (mesh stats and convergence.prop observed); include per-object tets",
        ),
        make_export(
            "A-EXP-06",
            "solver status and provenance: analyze/is_solved, messages, versions, timestamps, geometry/operating point",
            "-",
            "existing managed-child harness pattern; old V0.1.4-V0.1.7 summaries remain read-only",
        ),
    ]
    unverified = [
        "Face-contact boolean union of outer-face capture pads with the strip/barrel faces (z=0 and z=barrel_length) is unverified in AEDT 2026 R1 / PyAEDT 1.9.0; union may fail or yield a non-manifold body.",
        "Per-object SolidLoss split between two separate conducting bodies (top_copper and antipad_reference_plane) via report or fields calculator is unverified; V0.1.7 only extracted total SolidLoss.",
        "Terminal-face nearest-centre resolution and face IDs after adding pads and a floating body are unverified; IDs must be resolved at runtime and area-checked (never hard-coded).",
        "Terminal voltage / complex power extraction (E line integral or terminal report) is unverified; V0.1.4-V0.1.7 extracted no terminal V/I or power balance.",
        "Region bounding box with copper outside the original barrel z-range (pads) plus a floating sheet that touches no boundary is unverified.",
        "Multi-body eddy_effects_on assignment including a floating conductor has not been exercised.",
        "The 400 kHz optional case inherits the V0.1.6 frequency-trend evidence only for the bare coupon; pads/antipad frequency response is unverified.",
    ]
    return {
        "stage_id": "A",
        "title": spec.STAGE_TITLES["A"],
        "status": STATUS_PLAN,
        "executed": False,
        "stage_gate_status": STATUS_GATE,
        "solver_solution_types": ["EddyCurrent"],
        "prerequisite_stage": "none - extends the V0.1.6/V0.1.7 validated 2via coupon baseline (quoted read-only)",
        "geometry_parameter_draft": {
            "spec_summary_mm": spec_coarse.summary_mm(),
            "spec_check_identical_for_fine_mesh_variant": checks_fine["ok"],
            "pads_enabled": True,
            "antipad_plane_enabled": True,
            "capture_pad_count": 2 * len(base_coarse.via_centers_resolved_m),
            "objects_draft_count": draft["object_count"],
            "geometry_draft_note": (
                "outer-face circular copper lands on both ends of each plated via + one floating perforated copper "
                "sheet inside the dielectric gap; strips/vias/material/current identical to the validated 2via coupon"
            ),
        },
        "symmetry_and_simplifications": {
            "symmetry_used": False,
            "symmetry_note": (
                "No symmetry boundary in the first pass: terminals cross the y=0 mirror plane and the floating plane "
                "couples both vias; a y=0 symmetry reduction is a later option only after the full model is validated."
            ),
            "items": [
                "uniform isotropic copper 58 MS/m at fixed 20 degC-like conductivity; no surface roughness, no temperature dependence",
                "pads modeled as simple outer-face circular lands, no teardrops/fillets/plating step profile",
                "antipad plane modeled as one floating uniform copper sheet with two circular clearance holes; no substrate, no dielectric loss, no solder mask",
                "barrels remain coaxial annular cylinders united with strips as in the validated coupon",
                "no core, no winding layers, no thermal model in Stage A",
            ],
        },
        "planned_cases": cases,
        "budget_summary": summary,
        "mesh_budget": mesh_budget,
        "memory_budget": memory_budget,
        "time_budget": time_budget,
        "required_exports": exports,
        "acceptance_gates": gates,
        "api_unverified_items": unverified,
    }


# ---------------------------------------------------------------------------
# Stage B - 4-layer / multi-turn winding, series/parallel ports
# ---------------------------------------------------------------------------
def _compact_stage_b_spec(record: dict[str, Any], *, full: bool) -> dict[str, Any]:
    """Trim a Stage B spec record to keep the JSON artifact compact (<150 KB)."""
    conservation = record["current_conservation"]
    boundaries = record["boundary_conditions"]
    out: dict[str, Any] = {
        "schema_version": record["schema_version"],
        "status": record["status"],
        "executed": False,
        "config": record["config"],
        "derived": record["derived"],
        "current_conservation": {
            key: conservation[key]
            for key in (
                "ok",
                "terminals_checked",
                "per_layer_current_into_conductor_a",
                "layer_inlet_outlet_balance_ok",
                "total_current_into_all_conductors_a",
                "terminal_kcl_ok",
                "net_layer_current_a",
                "ampere_turn_residual_a_turns",
                "ampere_turn_balance_ok",
                "winding_port_currents_a",
                "magnetic_window_closed_1d",
            )
        },
        "boundary_conditions_ok": boundaries["ok"],
        "region_bounds_mm": boundaries["region_bounds_mm"],
        "live_region_pad_mm": boundaries["live_region_pad_mm"],
        "terminal_faces_on_region_x_planes": boundaries["terminal_faces_on_region_x_planes"],
    }
    if not full:
        out["note"] = (
            "compact record: layer/port/terminal details omitted for artifact size; same spec class and checks as "
            "the full records (current conservation and boundary checks both OK)"
        )
        return out
    out["layers"] = [
        {
            key: layer[key]
            for key in (
                "layer_index",
                "layer_id",
                "winding",
                "turns_per_layer",
                "z_bottom_mm",
                "z_top_mm",
                "gap_to_next_mm",
                "object_name",
                "current_flow_direction",
                "branch_current_rms_signed_a",
                "branch_current_rms_magnitude_a",
                "ampere_turns_contribution_a_turns",
            )
        }
        for layer in record["layers"]
    ]
    out["ports"] = [
        {
            key: port[key]
            for key in (
                "port_id",
                "winding",
                "role",
                "connection",
                "n_layers",
                "layer_ids",
                "turns_per_layer",
                "effective_turns",
                "net_port_current_into_winding_signed_a",
                "net_port_current_magnitude_a",
                "phase_deg",
                "n_branches",
                "branch_current_definition",
                "branches",
                "current_in_terminals",
                "current_out_terminals",
                "turns_contribution_a_turns",
            )
        }
        for port in record["ports"]
    ]
    out["terminals"] = [
        {
            key: terminal[key]
            for key in (
                "name",
                "layer_index",
                "layer_id",
                "winding",
                "role",
                "plane",
                "coordinate_mm",
                "expected_face_center_mm",
                "amplitude_a",
                "current_into_conductor_a",
                "swap_direction",
                "face_id_resolved",
            )
        }
        for terminal in record["terminals"]
    ]
    out["boundary_checks"] = [
        {"check_id": check["check_id"], "passed": check["passed"]} for check in boundaries["checks"]
    ]
    out["limitations"] = record["limitations"]
    return out


def build_stage_b() -> dict[str, Any]:
    spec_defs = {
        "B_block_series_series": spec.PlanarWinding4LayerSpec(
            layer_sequence="PPSS", turns_per_layer=2, winding_connections=("series", "series")
        ),
        "B_interleaved_series_series": spec.PlanarWinding4LayerSpec(
            layer_sequence="PSPS", turns_per_layer=2, winding_connections=("series", "series")
        ),
        "B_interleaved_series_parallel": spec.PlanarWinding4LayerSpec(
            layer_sequence="PSPS", turns_per_layer=2, winding_connections=("series", "parallel")
        ),
        "B_spiral_placeholder": spec.PlanarWinding4LayerSpec(
            layer_sequence="PSPS",
            turns_per_layer=2,
            winding_connections=("series", "series"),
            geometry_mode="spiral_turns",
        ),
    }
    raw_records = {key: value.geometry_port_spec() for key, value in spec_defs.items()}
    spec_checks_ok = all(
        record["current_conservation"]["ok"] and record["boundary_conditions"]["ok"] for record in raw_records.values()
    )
    full_record_keys = ("B_block_series_series", "B_interleaved_series_parallel")
    spec_records = {
        key: _compact_stage_b_spec(record, full=key in full_record_keys) for key, record in raw_records.items()
    }

    case_defs = [
        {
            "case_id": "B_block_ss_100k_coarse",
            "spec_key": "B_block_series_series",
            "layer_sequence": "PPSS",
            "winding_connections": ["series", "series"],
            "frequency_hz": 100.0e3,
            "required": True,
            "mesh_max_length_m": 0.20e-3,
            "mesh_max_elements": 350_000,
            "geometry_factor": {"low": 1.60, "base": 2.20, "high": 3.20},
            "purpose": "4-layer 2P2S block order, series P / series S, coarse 100 kHz",
        },
        {
            "case_id": "B_interleaved_ss_100k_coarse",
            "spec_key": "B_interleaved_series_series",
            "layer_sequence": "PSPS",
            "winding_connections": ["series", "series"],
            "frequency_hz": 100.0e3,
            "required": True,
            "mesh_max_length_m": 0.20e-3,
            "mesh_max_elements": 350_000,
            "geometry_factor": {"low": 1.60, "base": 2.20, "high": 3.20},
            "purpose": "4-layer 2P2S interleaved order, series P / series S, coarse 100 kHz",
        },
        {
            "case_id": "B_interleaved_sp_100k_coarse",
            "spec_key": "B_interleaved_series_parallel",
            "layer_sequence": "PSPS",
            "winding_connections": ["series", "parallel"],
            "frequency_hz": 100.0e3,
            "required": True,
            "mesh_max_length_m": 0.20e-3,
            "mesh_max_elements": 350_000,
            "geometry_factor": {"low": 1.60, "base": 2.20, "high": 3.20},
            "purpose": "4-layer 2P2S interleaved order, series P / parallel S (equal prescribed branch share)",
        },
        {
            "case_id": "B_block_ss_100k_fine",
            "spec_key": "B_block_series_series",
            "layer_sequence": "PPSS",
            "winding_connections": ["series", "series"],
            "frequency_hz": 100.0e3,
            "required": False,
            "mesh_max_length_m": 0.15e-3,
            "mesh_max_elements": 650_000,
            "geometry_factor": {"low": 1.60, "base": 2.20, "high": 3.20},
            "purpose": "second-wave fine mesh for block convergence; gated on available memory and coarse results",
        },
        {
            "case_id": "B_interleaved_ss_100k_fine",
            "spec_key": "B_interleaved_series_series",
            "layer_sequence": "PSPS",
            "winding_connections": ["series", "series"],
            "frequency_hz": 100.0e3,
            "required": False,
            "mesh_max_length_m": 0.15e-3,
            "mesh_max_elements": 650_000,
            "geometry_factor": {"low": 1.60, "base": 2.20, "high": 3.20},
            "purpose": "second-wave fine mesh for interleaved convergence; gated on available memory and coarse results",
        },
        {
            "case_id": "B_interleaved_ss_400k_coarse_optional",
            "spec_key": "B_interleaved_series_series",
            "layer_sequence": "PSPS",
            "winding_connections": ["series", "series"],
            "frequency_hz": 400.0e3,
            "required": False,
            "mesh_max_length_m": 0.20e-3,
            "mesh_max_elements": 350_000,
            "geometry_factor": {"low": 1.60, "base": 2.20, "high": 3.20},
            "purpose": "optional 400 kHz interleaved coarse point for frequency/proximity trend if budget/memory allow",
        },
    ]
    cases: list[dict[str, Any]] = []
    for definition in case_defs:
        data = dict(definition)
        budget = spec.estimate_case_budget(
            data["case_id"],
            data.pop("geometry_factor"),
            data.pop("mesh_max_length_m"),
            mesh_max_elements=data.pop("mesh_max_elements"),
        )
        data.update(budget)
        data.pop("assumptions", None)
        data["frequency_khz"] = round(float(data["frequency_hz"]) * 1e-3, 6)
        data.update(
            {
                "case_status": "PLANNED_NOT_EXECUTED",
                "executed": False,
                "solution_type": "EddyCurrent",
                "geometry_mode": "equivalent_plate",
                "turns_per_layer": 2,
                "primary_current_rms_a": 10.0,
                "maximum_passes": 12,
                "minimum_passes": 1,
                "percent_error": 1.0,
                "cores": 2,
            }
        )
        spec_record = spec_records[data["spec_key"]]
        data["secondary_current_rms_a"] = spec_record["derived"]["secondary_current_rms_a"]
        data["primary_total_turns"] = spec_record["derived"]["primary_total_turns"]
        data["secondary_total_turns"] = spec_record["derived"]["secondary_total_turns"]
        cases.append(data)

    mesh_budget, memory_budget, time_budget, summary = _budget_blocks(
        cases,
        stage_campaign_budget_s=3900,
        stage_campaign_budget_note=(
            "3900 s expected stage cap covers the 3 required coarse cases at base estimate (~1244 s) plus the 2 fine "
            "second-wave cases (~1324 s) if their memory gate passes; optional 400 kHz coarse excluded from cap. "
            "Per-case timeboxes (1500/2100 s) are hard ceilings and intentionally sum above the expected stage cap."
        ),
        historical_host_note=HISTORICAL_HOST_NOTE,
    )
    gates = [
        make_gate(
            "B-CONV-01",
            "B",
            SHARED_GATE_RULES["CONV"],
            {
                "energy_error_pct_max": GATE_THRESHOLDS["energy_error_pct_max"],
                "delta_energy_pct_max": GATE_THRESHOLDS["delta_energy_pct_max"],
                "planned_min_adaptive_passes": GATE_THRESHOLDS["planned_min_adaptive_passes"],
            },
            ["convergence.prop", "aedt_messages", "export_mesh_stats", "setup_props_readback"],
            [case["case_id"] for case in cases],
        ),
        make_gate(
            "B-MESH-01",
            "B",
            "Two-level mesh convergence at 100 kHz for both block and interleaved 4-layer models: "
            "abs(R_fine - R_coarse)/R_coarse <= 5% at 100 kHz with real mesh refinement; coarse-only results cannot pass.",
            {
                "mesh_convergence_rel_change_max": GATE_THRESHOLDS["mesh_convergence_rel_change_max_B"],
                "planned_mesh_min_levels": GATE_THRESHOLDS["planned_mesh_min_levels"],
            },
            ["block coarse/fine R_ac", "interleaved coarse/fine R_ac", "element counts and h readback"],
            ["B_block_ss_100k_coarse", "B_block_ss_100k_fine", "B_interleaved_ss_100k_coarse", "B_interleaved_ss_100k_fine"],
        ),
        make_gate(
            "B-KCL-01",
            "B",
            "Global terminal KCL: abs(sum of solved terminal currents into all conductors)/I_ref <= 1%; every layer "
            "inlet and outlet magnitude matches within 1% of its prescribed branch current.",
            {
                "kcl_relative_imbalance_max": GATE_THRESHOLDS["kcl_relative_imbalance_max"],
                "terminal_current_realization_relative_max": GATE_THRESHOLDS["terminal_current_realization_relative_max"],
            },
            ["all 8 terminal currents", "per-layer inlet/outlet pairs"],
            ["B_block_ss_100k_coarse", "B_interleaved_ss_100k_coarse", "B_interleaved_sp_100k_coarse"],
        ),
        make_gate(
            "B-PORT-01",
            "B",
            "Port / ampere-turn consistency from solved terminal currents: Np*Ip_solved + Ns*Is_solved = 0 within 1% "
            "relative; P port current = sum of P branches, S parallel port current = sum of S branch currents.",
            {
                "ampere_turn_relative_imbalance_max": GATE_THRESHOLDS["ampere_turn_relative_imbalance_max"],
                "terminal_current_realization_relative_max": GATE_THRESHOLDS["terminal_current_realization_relative_max"],
            },
            ["solved terminal currents", "port table branch definitions", "pass/fail per case"],
            ["B_block_ss_100k_coarse", "B_interleaved_ss_100k_coarse", "B_interleaved_sp_100k_coarse"],
        ),
        make_gate(
            "B-PWR-01",
            "B",
            "Active power balance: abs(P_terminal_P + P_terminal_S - SolidLoss_total)/SolidLoss_total <= 2% (target <= 1%), "
            "where P_terminal_winding is the active complex power entering the modeled winding at its terminals.",
            {
                "terminal_power_vs_solid_loss_relative_diff_max": GATE_THRESHOLDS[
                    "terminal_power_vs_solid_loss_relative_diff_max"
                ],
                "terminal_power_target_relative_diff": GATE_THRESHOLDS["terminal_power_target_relative_diff"],
            },
            ["terminal complex power per layer aggregated per port", "raw SolidLoss"],
            ["B_block_ss_100k_coarse", "B_interleaved_ss_100k_coarse", "B_interleaved_sp_100k_coarse"],
        ),
        make_gate(
            "B-PWR-02",
            "B",
            "Per-winding / per-layer resistance from terminal V/I vs from loss agree within 1% on the active part; "
            "reactive part X is reported and not gated.",
            {"r_from_voltage_vs_r_from_loss_relative_diff_max": GATE_THRESHOLDS["r_from_voltage_vs_r_from_loss_relative_diff_max"]},
            ["terminal complex V/I per layer", "per-layer and total SolidLoss"],
            ["B_block_ss_100k_coarse", "B_interleaved_ss_100k_coarse", "B_interleaved_sp_100k_coarse"],
        ),
        make_gate(
            "B-ATTR-01",
            "B",
            "Loss attribution: the sum of per-layer SolidLoss equals total SolidLoss within 1% and every per-layer "
            "loss is non-negative; winding-level P/S loss split is recorded.",
            {"loss_attribution_sum_relative_diff_max": GATE_THRESHOLDS["loss_attribution_sum_relative_diff_max"]},
            ["per-layer SolidLoss", "total SolidLoss"],
            ["B_block_ss_100k_coarse", "B_interleaved_ss_100k_coarse", "B_interleaved_sp_100k_coarse"],
        ),
        make_gate(
            "B-PAR-01",
            "B",
            "Parallel-secondary case: prescribed parallel branch currents are realized within 1% (current-driven boundary "
            "condition); per-branch terminal voltage/complex power and loss split are reported. Natural/optimal current "
            "sharing is explicitly OUT OF SCOPE and must not be claimed.",
            {"terminal_current_realization_relative_max": GATE_THRESHOLDS["terminal_current_realization_relative_max"]},
            ["solved S branch currents", "per-branch complex power and loss", "scope statement"],
            ["B_interleaved_sp_100k_coarse"],
        ),
        make_gate(
            "B-TREND-01",
            "B",
            "Block vs interleaved comparison at 100 kHz on equal mesh: report the signed difference in R_ac and "
            "SolidLoss and its direction; no pre-assumed direction is gated, both cases must pass convergence/KCL/power gates.",
            {"required_cases_matched": 2},
            ["block and interleaved solved R_ac", "per-layer loss profiles", "mesh/equivalence record"],
            ["B_block_ss_100k_coarse", "B_interleaved_ss_100k_coarse"],
        ),
        make_gate(
            "B-EXC-01",
            "B",
            "Excitation amplitude convention confirmed against a low-frequency quasi-DC or DC-Conduction anchor within 1% "
            "(the V0.1.7 100 Hz anchor is quasi-DC only and is not a certified R_dc).",
            {"rms_peak_anchor_relative_diff_max": GATE_THRESHOLDS["rms_peak_anchor_relative_diff_max"]},
            ["low-frequency/DC anchor comparison", "terminal V/I phase", "convention note"],
            ["B_block_ss_100k_coarse", "B_interleaved_ss_100k_coarse"],
        ),
        make_gate(
            "B-PROV-01",
            "B",
            SHARED_GATE_RULES["PROV"],
            {"required": True},
            ["settings/hash/messages/timestamps", "per-file SHA-256 cleanup manifest", "old-artifact hash check"],
            [case["case_id"] for case in cases],
        ),
    ]
    exports = [
        make_export(
            "B-EXP-01",
            "SolidLoss total + per-layer split (L1..L4) + winding-level P/S split",
            "W",
            "raw .sd SolidLoss total; per-layer/per-winding split via candidate report/fields-calculator integration "
            "over each layer body (UNVERIFIED)",
        ),
        make_export(
            "B-EXP-02",
            "terminal V, I and complex power per layer terminal (8 terminals) and aggregated per winding port PORT_P / PORT_S",
            "V, A, W, var",
            "candidate E line integral + terminal current/voltage reports; aggregation by port_table; phase/sign conventions "
            "verified from extracted values (UNVERIFIED)",
        ),
        make_export(
            "B-EXP-03",
            "KCL / port checks: global terminal sum, per-layer inlet/outlet, branch current shares, ampere-turn balance "
            "Np*Ip + Ns*Is from solved terminal currents",
            "A, A-turns",
            "computed from extracted terminal currents; compare to prescribed values in port_table/terminal_table",
        ),
        make_export(
            "B-EXP-04",
            "field/current-density sampling suggestions: mid-width x-line on each layer mid-plane, through-stack z-line at "
            "x=L/2 (proximity profile), J normal distribution on all x terminal faces, |B| on winding mid-plane",
            "A/m^2, T, W/m^3",
            "cut-plane / polyline samples via fields calculator; export sampled grids with coordinates and units; "
            "hash raw exports and clean raw AEDT files after manifest",
        ),
        make_export(
            "B-EXP-05",
            "convergence, per-object mesh statistics, setup readback, geometry signature and timestamps",
            "%, count, -",
            "existing V0.1.4/V0.1.7 export pattern extended to 4 copper bodies",
        ),
    ]
    unverified = [
        "Multi-layer multi-terminal assign_current (8 terminals on 4 separate layer bodies) with per-face amplitudes/phases is unverified; V0.1.4-V0.1.7 had at most 2 terminals on one united body.",
        "AEDT acceptance of 8 current terminals with net-zero total current and no external circuit is unverified; current direction/sign must be confirmed from extracted terminal currents.",
        "Per-layer / per-winding SolidLoss and per-terminal complex power extraction are unverified.",
        "Multi-point LinearStep sweep on a 4-layer multi-terminal model was not exercised (V0.1.4/V0.1.7 ran single-frequency setups).",
        "Physical multi-turn spiral geometry (spiral turns, turn-to-turn transitions, end-windings/vias) is NOT generated by this spec; relevant PyAEDT geometry/boolean APIs are unverified (B2 placeholder only).",
        "Natural current sharing among parallel layers requires an external circuit or circuit-coupled field model; equal sharing here is prescribed, not solved.",
        "No external circuit / lumped RL / mutual coupling / co-simulation API is planned or verified.",
    ]
    return {
        "stage_id": "B",
        "title": spec.STAGE_TITLES["B"],
        "status": STATUS_PLAN,
        "executed": False,
        "stage_gate_status": STATUS_GATE,
        "solver_solution_types": ["EddyCurrent"],
        "prerequisite_stage": "Stage A gates passed (pads/antipad loss attribution and terminal power balance understood)",
        "geometry_parameter_draft": {
            "n_layers": spec.SUPPORTED_WINDING_LAYER_COUNT,
            "layer_sequence_options": ["PPSS (block)", "PSPS (interleaved)"],
            "turns_per_layer": 2,
            "effective_turns": {"series_series": {"P": 4, "S": 4}, "series_parallel": {"P": 4, "S": 2}},
            "copper_thickness_mm": 0.07,
            "dielectric_gap_mm": 0.10,
            "outer_footprint_mm": [20.0, 10.0],
            "inner_window_recorded_mm": [10.0, 2.0],
            "stack_height_mm": 0.58,
            "currents": {
                "primary_current_rms_a": 10.0,
                "secondary_series_current_rms_a": -10.0,
                "secondary_parallel_current_rms_a": -20.0,
                "parallel_branch_current_rms_a": -10.0,
            },
            "geometry_modes": {
                "equivalent_plate": "B1 coupon: one equivalent solid plate per layer, inner window recorded not cut (existing box/terminal API baseline)",
                "spiral_turns": "B2 declaration only: physical multi-turn spirals/turn-arounds NOT generated; requires future unverified geometry API work",
            },
            "spec_checks_ok": spec_checks_ok,
        },
        "symmetry_and_simplifications": {
            "symmetry_used": False,
            "symmetry_note": "full 4-layer + Region model in the first pass; no symmetry plane is applied",
            "items": [
                "one equivalent solid copper plate per layer (20 x 10 mm); inner window 10 x 2 mm recorded but not cut",
                "turns_per_layer = 2 enters turns/ampere-turn/port definitions only; no spiral turn-around or end-winding geometry",
                "layers are electrically separate bodies with prescribed terminal currents; series links and parallel buses are not physically modeled in B1",
                "uniform copper 58 MS/m at fixed conductivity; no roughness, no temperature dependence",
                "no core, no substrate dielectric loss, no vias in Stage B1, no thermal model",
                "parallel layer current sharing is prescribed equally, not solved",
            ],
        },
        "planned_cases": cases,
        "budget_summary": summary,
        "mesh_budget": mesh_budget,
        "memory_budget": memory_budget,
        "time_budget": time_budget,
        "required_exports": exports,
        "acceptance_gates": gates,
        "api_unverified_items": unverified,
        "excitation_return_definition": {
            "series_series": spec_defs["B_block_series_series"].excitation_return_definition(),
            "series_parallel": spec_defs["B_interleaved_series_parallel"].excitation_return_definition(),
        },
        "spec_records": spec_records,
        "unbudgeted_follow_on": {
            "id": "B2_spiral_turns_geometry",
            "status": "NOT_GENERATED_NOT_BUDGETED",
            "executed": False,
            "reason": (
                "physical multi-turn spiral layers with turn-arounds/end-windings need new geometry primitives and "
                "connection modeling that are absent from the existing API baseline; spiral_turns spec shows only the "
                "electrical port/turn definition and generates no geometry"
            ),
        },
    }


# ---------------------------------------------------------------------------
# Stage C - planar core material/geometry + EddyCurrent vs Magnetic Transient
# ---------------------------------------------------------------------------
def build_stage_c() -> dict[str, Any]:
    core = spec.PlanarCoreSpec()
    checks = core.check_geometry()
    material_card = spec.core_material_card_placeholder()
    applicability = spec.core_solution_type_applicability()

    case_defs = [
        {
            "case_id": "C_core_eddy_100k_coarse",
            "frequency_hz": 100.0e3,
            "frequency_khz": 100.0,
            "required": True,
            "mesh_max_length_m": 0.20e-3,
            "mesh_max_elements": 600_000,
            "geometry_factor": {"low": 2.50, "base": 4.00, "high": 6.00},
            "purpose": "Stage C core + 4-layer winding coarse 100 kHz EddyCurrent solve; only after qualified material card exists",
        },
        {
            "case_id": "C_core_eddy_100k_fine",
            "frequency_hz": 100.0e3,
            "frequency_khz": 100.0,
            "required": False,
            "mesh_max_length_m": 0.15e-3,
            "mesh_max_elements": 1_000_000,
            "geometry_factor": {"low": 2.50, "base": 4.00, "high": 6.00},
            "purpose": (
                "Stage C fine mesh (second wave); planning memory gate (~14.16 GB) exceeds the 4.2-6.2 GB available "
                "during historical runs and leaves < 1.7 GB of the 15.788 GB historical host, so it requires model "
                "reduction or a larger host; high-case peak estimate (18.24 GB) exceeds the host total"
            ),
        },
    ]
    cases: list[dict[str, Any]] = []
    for definition in case_defs:
        data = dict(definition)
        budget = spec.estimate_case_budget(
            data["case_id"],
            data.pop("geometry_factor"),
            data.pop("mesh_max_length_m"),
            mesh_max_elements=data.pop("mesh_max_elements"),
        )
        data.update(budget)
        data.pop("assumptions", None)
        data.update(
            {
                "case_status": "PLANNED_NOT_EXECUTED",
                "executed": False,
                "solution_type": "EddyCurrent",
                "precondition_material_card_validated": False,
                "maximum_passes": 12,
                "minimum_passes": 1,
                "percent_error": 1.0,
                "cores": 2,
            }
        )
        cases.append(data)

    mesh_budget, memory_budget, time_budget, summary = _budget_blocks(
        cases,
        stage_campaign_budget_s=4200,
        stage_campaign_budget_note=(
            "4200 s stage cap covers C coarse base estimate (~705 s) plus fine second-wave (~1155 s) and exceeds the "
            "high-estimate total for both cases (~4009 s); fine still requires a host that passes its ~14.16 GB planning "
            "memory gate (defer on the 15.788 GB historical host), and material card validation is a hard precondition "
            "before any live attempt"
        ),
        historical_host_note=HISTORICAL_HOST_NOTE,
    )
    gates = [
        make_gate(
            "C-MAT-01",
            "C",
            "Qualified core material card present and validated: material name/revision, mu_i (or full B-H), B_sat and its "
            "temperature dependence, electrical conductivity, core loss model + coefficients with validity range, "
            "temperature range and provenance all populated from a qualified source; currently an unfilled placeholder.",
            {"material_card_fields_required": 6},
            ["qualified vendor datasheet/material card", "provenance + source hash", "engineer sign-off record"],
            ["C_core_eddy_100k_coarse", "C_core_eddy_100k_fine"],
            precondition_satisfied=False,
        ),
        make_gate(
            "C-EDDY-01",
            "C",
            "Solution-type applicability decision recorded before any live core run: EddyCurrent selected only when linear "
            "sinusoidal steady state without DC-bias saturation applies; otherwise escalate to Magnetic Transient with a "
            "separate material/waveform/budget plan. CoreLoss vs SolidLoss treatment and core conductivity treatment documented.",
            {"applicable_solution_types_considered": 2},
            ["applicability record", "operating-point flux/bias estimate", "material card loss model"],
            ["C_core_eddy_100k_coarse"],
            precondition_satisfied=False,
        ),
        make_gate(
            "C-CONV-01",
            "C",
            SHARED_GATE_RULES["CONV"],
            {
                "energy_error_pct_max": GATE_THRESHOLDS["energy_error_pct_max"],
                "delta_energy_pct_max": GATE_THRESHOLDS["delta_energy_pct_max"],
                "planned_min_adaptive_passes": GATE_THRESHOLDS["planned_min_adaptive_passes"],
            },
            ["convergence.prop", "aedt_messages", "export_mesh_stats", "setup_props_readback"],
            [case["case_id"] for case in cases],
            precondition_satisfied=False,
        ),
        make_gate(
            "C-CORE-01",
            "C",
            "CoreLoss is integrated over the core bodies with the validated loss model: CoreLoss > 0 and finite; SolidLoss "
            "and CoreLoss are attributed separately per body (core halves vs winding layers); no synthetic/placeholder "
            "coefficients allowed.",
            {"core_loss_must_be_positive_and_finite": True},
            ["CoreLoss total and per core half", "loss model + coefficients provenance", "body attribution table"],
            ["C_core_eddy_100k_coarse", "C_core_eddy_100k_fine"],
            precondition_satisfied=False,
        ),
        make_gate(
            "C-BSAT-01",
            "C",
            "Sampled maximum flux density in the core stays below saturation with margin: B_max <= (1 - margin) * B_sat(T) "
            "with margin >= 20% using the qualified B_sat; B is sampled in center leg, outer legs and back plates (quantile/max).",
            {"core_flux_margin_below_saturation_min": GATE_THRESHOLDS["core_flux_margin_below_saturation_min"]},
            ["qualified B_sat(T)", "B-field samples per core region", "operating temperature"],
            ["C_core_eddy_100k_coarse", "C_core_eddy_100k_fine"],
            precondition_satisfied=False,
        ),
        make_gate(
            "C-ENERGY-01",
            "C",
            "Energy/power balance: abs(P_terminal_active - (SolidLoss_conductors + CoreLoss_core)) / P_terminal_active <= 2%.",
            {"core_energy_balance_relative_diff_max": GATE_THRESHOLDS["core_energy_balance_relative_diff_max"]},
            ["terminal complex power", "SolidLoss per conductor", "CoreLoss total"],
            ["C_core_eddy_100k_coarse", "C_core_eddy_100k_fine"],
            precondition_satisfied=False,
        ),
        make_gate(
            "C-MESH-01",
            "C",
            "Two-level mesh convergence including core and winding: abs(R_ac_fine - R_ac_coarse)/R_ac_coarse <= 5% and "
            "abs(CoreLoss_fine - CoreLoss_coarse)/CoreLoss_coarse <= 5%; fine mesh requires sufficient host memory.",
            {"mesh_convergence_rel_change_max": GATE_THRESHOLDS["mesh_convergence_rel_change_max_C"]},
            ["coarse/fine R_ac and CoreLoss", "element counts for winding/core/Region"],
            ["C_core_eddy_100k_coarse", "C_core_eddy_100k_fine"],
            precondition_satisfied=False,
        ),
        make_gate(
            "C-KCL-01",
            "C",
            "Winding terminal KCL and ampere-turn balance inherited from Stage B: abs(sum terminal currents)/I_ref <= 1% "
            "and Np*Ip + Ns*Is <= 1% relative from solved terminal currents; the core has no terminals.",
            {
                "kcl_relative_imbalance_max": GATE_THRESHOLDS["kcl_relative_imbalance_max"],
                "ampere_turn_relative_imbalance_max": GATE_THRESHOLDS["ampere_turn_relative_imbalance_max"],
            },
            ["8 terminal currents", "per-layer inlet/outlet"],
            ["C_core_eddy_100k_coarse", "C_core_eddy_100k_fine"],
            precondition_satisfied=False,
        ),
        make_gate(
            "C-PROV-01",
            "C",
            SHARED_GATE_RULES["PROV"],
            {"required": True},
            ["settings/hash/messages/timestamps", "per-file SHA-256 cleanup manifest", "material card source hash"],
            [case["case_id"] for case in cases],
            precondition_satisfied=False,
        ),
    ]
    exports = [
        make_export(
            "C-EXP-01",
            "CoreLoss total + per core half and SolidLoss per conducting body (winding layers; core if conductive)",
            "W",
            "raw .sd CoreLoss/SolidLoss entries if present + candidate per-object report/fields-calculator integration; "
            "CoreLoss was enumerated in V0.1.7 but never produced a nonzero value (UNVERIFIED for core)",
        ),
        make_export(
            "C-EXP-02",
            "terminal V, I and complex power for winding ports (PORT_P, PORT_S), active/reactive power per port; "
            "candidate winding inductance/mutual inductance from reactive power or flux linkage (NOT verified)",
            "V, A, W, var, H",
            "candidate E line integral/terminal reports and flux-linkage integration; treat any inductance estimate as "
            "UNVERIFIED until checked against L0/measurement",
        ),
        make_export(
            "C-EXP-03",
            "KCL / ampere-turn checks from solved winding terminal currents",
            "A, A-turns",
            "computed from extracted terminal currents; inherited from Stage B port/terminal table",
        ),
        make_export(
            "C-EXP-04",
            "field sampling suggestions: |B| max/mean/quantiles in center leg, outer legs and back plates; B vector along "
            "center-leg centreline; H in air gap if air_gap > 0; core loss density; |J| in winding layers",
            "T, A/m, W/m^3, A/m^2",
            "cut-plane/volume sampling via fields calculator; export coordinate grids with units; hash raw exports and clean "
            "raw AEDT files after manifest",
        ),
        make_export(
            "C-EXP-05",
            "mesh/convergence/provenance for winding + core + Region; energy balance P_terminal vs SolidLoss + CoreLoss",
            "%, count, W",
            "convergence.prop, export_mesh_stats per object, setup readback, timestamps",
        ),
    ]
    unverified = [
        "Core material setup API (mu_r, conductivity, core loss model and coefficients) and any nonzero CoreLoss setup are unverified; CoreLoss expression was enumerated in V0.1.7 and returned 0.0 with no core present.",
        "Object-resolved CoreLoss and core loss density export APIs are unverified.",
        "Magnetic Transient solution type, setup properties, nonlinear B-H material setup, time-stepping controls and transient loss report names are entirely unverified; no transient attempt is planned in V0.1.18.",
        "Core geometry construction (two symmetric E halves with winding clearance) via PyAEDT box/subtract/unite is unverified.",
        "Core material card is unfilled: no Stage C live run can start until a qualified vendor datasheet/material card is supplied.",
        "Air-gap fringing loss, lamination/ferrite eddy homogenisation and temperature-dependent material updates within one solve are outside this plan.",
    ]
    return {
        "stage_id": "C",
        "title": spec.STAGE_TITLES["C"],
        "status": STATUS_PLAN,
        "executed": False,
        "stage_gate_status": STATUS_GATE,
        "solver_solution_types": ["EddyCurrent", "Magnetic Transient (conditional escalation, not planned)"],
        "prerequisite_stage": "Stage B gates passed and qualified core material card validated",
        "geometry_parameter_draft": {
            "core_spec": core.to_dict(),
            "material_card": material_card,
            "material_gate_satisfied": False,
            "applicability_summary": [
                {
                    "solution_type": item["solution_type"],
                    "planned_role": item["planned_role"],
                    "api_status": item["api_status"],
                    "budget_estimate_status": item["budget_estimate_status"],
                }
                for item in applicability
            ],
            "core_geometry_note": (
                "planning draft E+E symmetric halves around the 20 x 10 mm winding footprint with 0.3 mm winding "
                "clearance; dimensions are NOT a core datasheet; material numerics withheld as unfilled placeholder"
            ),
        },
        "symmetry_and_simplifications": {
            "symmetry_used": False,
            "symmetry_note": (
                "No symmetry boundary in the first pass; a half-model (symmetry plane) is a possible later memory "
                "reduction only after the full model is validated and terminal/return geometry permits it."
            ),
            "items": [
                "symmetric planar E+E core halves with back plate, outer side walls and center leg; air_gap default 0 mm (parameter for later variants)",
                "linear core material assumed for EddyCurrent; nonlinear B-H/hysteresis requires Magnetic Transient (not planned)",
                "no fringing shields, no thermal interface, no encapsulation, no manufacturing tolerances or DRC",
                "winding remains the Stage B1 equivalent-plate 4-layer model (no spiral turn-arounds) with prescribed currents",
            ],
        },
        "planned_cases": cases,
        "unbudgeted_follow_on": {
            "id": "C_core_transient_placeholder",
            "status": "NOT_BUDGETED_REQUIRES_TRANSIENT_PLAN_AFTER_MATERIAL_CARD",
            "executed": False,
            "estimated": False,
            "estimated_total_solve_time_s": None,
            "estimated_memory_gate_gb": None,
            "reason": (
                "Magnetic Transient needs a validated nonlinear B-H/hysteresis material card, waveform/time-step/stop-time "
                "definition and its own budget; not estimated or scheduled in V0.1.18"
            ),
        },
        "budget_summary": summary,
        "mesh_budget": mesh_budget,
        "memory_budget": memory_budget,
        "time_budget": time_budget,
        "required_exports": exports,
        "acceptance_gates": gates,
        "api_unverified_items": unverified,
    }


# ---------------------------------------------------------------------------
# Stage D - thermal coupling requirements only
# ---------------------------------------------------------------------------
def build_stage_d() -> dict[str, Any]:
    requirements = spec.ThermalCouplingRequirements()
    req_check = requirements.check_requirements()
    loss_inputs = requirements.required_loss_inputs()
    boundary_inputs = requirements.required_boundary_inputs()
    exports = [
        make_export(
            item["input_id"],
            item["name"],
            "-",
            "see required_loss_inputs / required_boundary_inputs for detail and status",
            status=item["status"],
        )
        for item in [*loss_inputs, *boundary_inputs]
    ]
    gates = [
        make_gate(
            "D-INPUT-01",
            "D",
            "All required loss inputs (D-LOSS-01..03) and boundary inputs (D-BC-01..04) are collected with provenance and "
            "uncertainty before any thermal solve starts; currently 0 collected (8 inputs not collected; D-BC-05 coupling rule "
            "is defined at L0 only).",
            {"required_loss_inputs_min": 3, "required_boundary_inputs_min": 4},
            ["loss map export per body", "core loss density", "operating point", "boundary condition sources"],
            ["D_stage_requirements_only"],
        ),
        make_gate(
            "D-COUPLE-01",
            "D",
            "If weak two-way electro-thermal iteration is used: converge within max 3 iterations with abs(dT) <= 1 K and "
            "abs(dLoss)/Loss <= 1% between the last two iterations; record iteration history. One-way results must be labelled "
            "as fixed-temperature with no feedback claim.",
            {
                "thermal_temperature_convergence_k": GATE_THRESHOLDS["thermal_temperature_convergence_k"],
                "thermal_loss_convergence_relative": GATE_THRESHOLDS["thermal_loss_convergence_relative"],
                "thermal_max_iterations": float(GATE_THRESHOLDS["thermal_max_iterations"]),
            },
            ["iteration history table", "sigma(T) rule and alpha provenance", "thermal solver settings/mesh/convergence"],
            ["D_stage_requirements_only"],
        ),
        make_gate(
            "D-MARGIN-01",
            "D",
            "Peak temperature stays at least 10 K below the qualified insulation/ambient limit (limit source explicitly "
            "recorded, not a repository default); hotspot locations review complete.",
            {"thermal_temperature_margin_k": GATE_THRESHOLDS["thermal_temperature_margin_k"]},
            ["qualified temperature limit + source", "peak temperature and hotspot coordinates", "uncertainty/sensitivity band"],
            ["D_stage_requirements_only"],
        ),
        make_gate(
            "D-NOCLAIM-01",
            "D",
            "No thermal FEA, temperature-rise, thermal-qualification or design-release claim may be made until a real thermal "
            "solver run with saved settings, mesh, convergence and independent check exists; all claim flags must stay False "
            "before that.",
            {"claim_flags_must_be_false": True},
            ["thermal solver run record", "mesh/convergence evidence", "independent verification record"],
            ["D_stage_requirements_only"],
        ),
    ]
    unverified = [
        "Thermal solver/tool selection (Icepak, Mechanical or external thermal tool) is not made; PyAEDT thermal coupling APIs are unverified.",
        "Loss-density map export from Maxwell to a thermal mesh (volume/surface loss mapping and interpolation-error control) is unverified.",
        "Automated weak electro-thermal iteration (update sigma(T), re-run field model, remap losses) is unverified and not implemented.",
        "Thermal boundary conditions (convection/radiation coefficients, TIM/dielectric thermal conductivities, via-array/spreading thermal resistance) are not defined.",
        "No thermal FEA run exists; no temperature value, temperature rise, thermal resistance or qualification claim is produced by Stage D.",
    ]
    return {
        "stage_id": "D",
        "title": spec.STAGE_TITLES["D"],
        "status": STATUS_PLAN,
        "executed": False,
        "stage_gate_status": STATUS_GATE,
        "solver_solution_types": [],
        "prerequisite_stage": "Stage B/C loss maps (or explicitly labelled analytical loss estimates) + thermal tool/boundary selection",
        "geometry_parameter_draft": {
            "applicable": False,
            "note": "Stage D defines NO geometry and NO mesh; it is a thermal coupling requirements plan only.",
            "thermal_requirements": requirements.to_dict(),
        },
        "symmetry_and_simplifications": {
            "symmetry_used": False,
            "items": [
                "not applicable to a Maxwell mesh; thermal model symmetry/tool choices are deferred until a thermal solver is selected",
                "no lumped thermal network result is claimed; L0 via-array/spreading formulas are inputs only, never FEA results",
            ],
        },
        "planned_cases": [],
        "budget_summary": spec.stage_d_budget_placeholder(),
        "mesh_budget": {
            "applicable": False,
            "executed": False,
            "per_case": {},
            "note": "no thermal mesh defined and no Maxwell mesh changes in Stage D",
        },
        "memory_budget": {
            "applicable": False,
            "executed": False,
            "per_case": {},
            "note": "not estimated: no thermal solver or mesh selected",
        },
        "time_budget": {
            "applicable": False,
            "executed": False,
            "per_case": {},
            "note": "not budgeted: Stage D is a requirements/coupling plan only",
        },
        "required_loss_inputs": loss_inputs,
        "required_boundary_inputs": boundary_inputs,
        "coupling_scheme": requirements.coupling_scheme(),
        "claim_flags": requirements.claim_flags(),
        "requirements_check": {"ok": req_check["ok"], "inputs_not_collected": req_check["inputs_not_collected"]},
        "required_exports": exports,
        "acceptance_gates": gates,
        "api_unverified_items": unverified,
    }


# ---------------------------------------------------------------------------
# Artifact assembly
# ---------------------------------------------------------------------------
def build_artifact(root: str | Path | None = None) -> dict[str, Any]:
    """Build the complete V0.1.8 dry-run plan artifact (pure in-memory; writes nothing)."""
    evidence = load_evidence(root)
    stage_a = build_stage_a()
    stage_b = build_stage_b()
    stage_c = build_stage_c()
    stage_d = build_stage_d()

    # Geometry/port pure-spec records (checks are spec-level only, never solver results).
    base_coarse = spec.default_stage_a_baseline()
    stage_a_spec = spec.TwoViaPadAntipadSpec(baseline=base_coarse)
    stage_a_record = {
        "schema_version": "maxwell_winding_core_stage_a_spec_v018",
        "status": STATUS_PLAN,
        "executed": False,
        "summary_mm": stage_a_spec.summary_mm(),
        "checks": stage_a_spec.check_geometry(),
        "excitation_balance": stage_a_spec.check_excitation_balance(),
        "geometry_plan_draft": stage_a_spec.geometry_plan_draft(),
    }
    # Keep only one representative geometry draft; drop the duplicate summary keys to bound artifact size.
    stage_b_stage = stage_b
    stages = [stage_a, stage_b, stage_c, stage_d]
    stage_b_specs = stage_b_stage.pop("spec_records")

    all_cases = [case for stage in stages for case in stage.get("planned_cases", [])]
    required_cases = [case for case in all_cases if case.get("required") is True]
    optional_cases = [case for case in all_cases if case.get("required") is not True]
    all_gates = [gate for stage in stages for gate in stage.get("acceptance_gates", [])]
    gate_ids = [gate["gate_id"] for gate in all_gates]
    if len(set(gate_ids)) != len(gate_ids):
        raise AssertionError("duplicate gate ids in plan")
    api_items: dict[str, list[str]] = {
        stage["stage_id"]: list(stage["api_unverified_items"]) for stage in stages
    }

    stage_a_budget = stage_a["budget_summary"]
    stage_b_budget = stage_b["budget_summary"]
    stage_c_budget = stage_c["budget_summary"]

    artifact: dict[str, Any] = {
        "schema_version": spec.ARTIFACT_SCHEMA_VERSION,
        "stage_plan_schema_version": spec.PLAN_SCHEMA_VERSION,
        "artifact_kind": "offline_dry_run_plan_only",
        "artifact_filename": spec.ARTIFACT_FILENAME,
        "markdown_filename": spec.MARKDOWN_FILENAME,
        "artifact_size_limit_bytes": spec.ARTIFACT_SIZE_LIMIT_BYTES,
        "campaign_label": spec.CAMPAIGN_LABEL,
        "status": STATUS_PLAN,
        "plan_only": True,
        "executed": False,
        "solve_included_in_plan": False,
        "solve_executed": False,
        "verified_live": False,
        "is_solver_result": False,
        "design_release_usable": False,
        "new_live_solver_runs": 0,
        "hardware_release_status": HARDWARE_RELEASE_STATUS,
        "generated_at_utc": utc_now(),
        "generator": GENERATOR,
        "no_new_solver_statement": (
            "V0.1.18 produced NO new Maxwell/AEDT solve, no model build and no convergence result. Every case, "
            "operation and gate is unexecuted; nothing in this artifact may be used for design release, "
            "fabrication, insulation or energization decisions. Hardware remains NOT_RELEASED."
        ),
        "existing_evidence": evidence,
        "geometry_port_specs": {
            "stage_a": stage_a_record,
            "stage_b": stage_b_specs,
            "stage_c": {
                "schema_version": "maxwell_winding_core_stage_c_spec_v018",
                "status": STATUS_PLAN,
                "executed": False,
                "checks": spec.PlanarCoreSpec().check_geometry(),
                "solution_type_applicability": spec.core_solution_type_applicability(),
            },
            "stage_d": {
                "schema_version": "maxwell_winding_core_stage_d_spec_v018",
                "status": STATUS_PLAN,
                "executed": False,
                "checks": spec.ThermalCouplingRequirements().check_requirements()["checks"],
            },
        },
        "budget_method": spec.BUDGET_ASSUMPTIONS,
        "stages": stages,
        "global_gate_thresholds": dict(GATE_THRESHOLDS),
        "shared_gate_rules": dict(SHARED_GATE_RULES),
        "api_unverified_items": {
            "count_by_stage": {stage_id: len(items) for stage_id, items in api_items.items()},
            "total": sum(len(items) for items in api_items.values()),
            "note": "full wording is listed per stage in stages[].api_unverified_items",
        },
        "cross_stage_sequence": [
            {
                "step": 0,
                "name": "static_api_and_material_recheck",
                "executed": False,
                "detail": (
                    "Read-only inspection of installed PyAEDT/AEDT sources and API signatures; collect/validate a "
                    "qualified core material card. No AEDT session, no import of ansys in planning tools."
                ),
                "exit_gate_ids": ["C-MAT-01"],
            },
            {
                "step": 1,
                "name": "Stage A - 2via coupon with pads and antipad plane",
                "executed": False,
                "entry_preconditions": ["explicit separate authorization for a live AEDT run", "A1/A2 memory gates checked at runtime"],
                "exit_gate_ids": [gate["gate_id"] for gate in stage_a["acceptance_gates"]],
            },
            {
                "step": 2,
                "name": "Stage B1 - 4-layer equivalent-plate winding (block/interleaved, series/parallel ports)",
                "executed": False,
                "entry_preconditions": ["Stage A gates passed", "explicit separate authorization", "runtime memory gate for fine wave"],
                "exit_gate_ids": [gate["gate_id"] for gate in stage_b["acceptance_gates"]],
            },
            {
                "step": 2.5,
                "name": "Stage B2 - physical multi-turn spiral geometry (placeholder, not generated)",
                "executed": False,
                "entry_preconditions": ["Stage B1 gates passed", "new geometry/connection API verification plan"],
                "exit_gate_ids": [],
            },
            {
                "step": 3,
                "name": "Stage C - core + winding EddyCurrent study (or transient escalation only after a separate plan)",
                "executed": False,
                "entry_preconditions": ["Stage B gates passed", "C-MAT-01 material card validated", "C-EDDY-01 decision recorded"],
                "exit_gate_ids": [gate["gate_id"] for gate in stage_c["acceptance_gates"]],
            },
            {
                "step": 4,
                "name": "Stage D - thermal requirements collection and sequential / weak two-way coupling",
                "executed": False,
                "entry_preconditions": ["validated loss maps", "thermal solver/tool and boundary conditions selected"],
                "exit_gate_ids": [gate["gate_id"] for gate in stage_d["acceptance_gates"]],
            },
        ],
        "plan_summary": {
            "stage_ids": [stage["stage_id"] for stage in stages],
            "stage_count": len(stages),
            "planned_case_count": len(all_cases),
            "required_case_count": len(required_cases),
            "optional_case_count": len(optional_cases),
            "planned_case_ids": [case["case_id"] for case in all_cases],
            "gate_count": len(all_gates),
            "evaluated_gates": 0,
            "all_executed_flags_false_by_construction": True,
            "new_live_solver_runs": 0,
            "spec_check_summary": {
                "stage_a_spec_geometry_ok": bool(stage_a_record["checks"]["ok"]),
                "stage_a_excitation_kcl_ok": bool(stage_a_record["excitation_balance"]["kcl_ok"]),
                "stage_b_spec_checks_ok": all(
                    record["current_conservation"]["ok"] and record.get("boundary_conditions_ok") is True
                    for record in stage_b_specs.values()
                ),
                "stage_c_geometry_ok": bool(spec.PlanarCoreSpec().check_geometry()["ok_geometry_only"]),
                "stage_c_material_gate_passed": False,
                "stage_d_requirements_ok": bool(spec.ThermalCouplingRequirements().check_requirements()["ok"]),
                "note": "spec-level arithmetic/geometry checks only; NOT solver validation and NOT a release gate result",
            },
            "estimated_required_cases_base_elapsed_s_total": round(
                float(stage_a_budget["required_case_elapsed_s_base_total"])
                + float(stage_b_budget["required_case_elapsed_s_base_total"])
                + float(stage_c_budget["required_case_elapsed_s_base_total"]),
                1,
            ),
            "estimated_required_cases_high_elapsed_s_total": round(
                float(stage_a_budget["required_case_elapsed_s_high_total"])
                + float(stage_b_budget["required_case_elapsed_s_high_total"])
                + float(stage_c_budget["required_case_elapsed_s_high_total"]),
                1,
            ),
            "stage_campaign_budget_s": {
                "A": stage_a_budget["stage_campaign_budget_s"],
                "B": stage_b_budget["stage_campaign_budget_s"],
                "C": stage_c_budget["stage_campaign_budget_s"],
                "D": None,
            },
            "stage_specs_embedded": {
                "A_geometry_plan_draft_operations": stage_a_record["geometry_plan_draft"]["object_count"],
                "B_spec_records": sorted(stage_b_specs.keys()),
                "C_material_card_status": spec.CORE_MATERIAL_STATUS,
                "D_claim_flags": spec.ThermalCouplingRequirements().claim_flags(),
            },
        },
        "limitations": [
            "PLAN ONLY: zero new solver runs in V0.1.18; every case/operation/gate is unexecuted and evaluated=False; no design release.",
            "Budgets are planning estimates scaled from 2via coupon history (179100/303940 elements, 2 passes); geometry multipliers are engineering assumptions, not measurements, and process peak memory was never recorded.",
            "Stage A/B/C/D specs are simplified research models/specs, not a complete planar transformer or manufacturing layout; no insulation, creepage/clearance, DRC or fabrication qualification.",
            "Stage B uses equivalent solid plates in B1; physical multi-turn spirals/turn-arounds and parallel-bus connections are not generated; parallel current sharing is prescribed, not solved.",
            "Stage C core material card is unfilled (no numeric material data) and CoreLoss/Magnetic Transient APIs are unverified; no core loss or saturation result exists.",
            "Stage D is a thermal requirements plan only: no thermal solver run, no temperature field, no temperature rise, no thermal qualification.",
            "Existing V0.1.4/V0.1.6/V0.1.7 evidence is quoted read-only; V0.1.4 and V0.1.7 remain UNVERIFIED_LIVE (V0.1.7 is quasi-DC EddyCurrent, not a certified R_dc), V0.1.6 remains a simplified 2via coupon benchmark.",
            "Hardware remains NOT_RELEASED; nothing here authorizes energization, fabrication or design release.",
        ],
    }
    return artifact


# ---------------------------------------------------------------------------
# Markdown rendering
# ---------------------------------------------------------------------------
def render_markdown(artifact: dict[str, Any]) -> str:
    lines: list[str] = []
    add = lines.append

    add("# Maxwell 3D Winding / Core / Thermal Staged Plan - V0.1.8 (dry-run only)")
    add("")
    add(f"- **Status:** `{artifact['status']}` (plan only; no solver executed)")
    add(f"- **Schema:** `{artifact['schema_version']}` / plan `{artifact['stage_plan_schema_version']}`")
    add(f"- **Campaign:** `{artifact['campaign_label']}`")
    add(f"- **Generated (UTC):** `{artifact['generated_at_utc']}`")
    add(f"- **Hardware release status:** `{artifact['hardware_release_status']}`")
    add(f"- **New live solver runs:** `{artifact['new_live_solver_runs']}` - every `executed` flag is `False`")
    add("")
    add("> **No new solver result.** This document is a pre-registered, unexecuted plan. No AEDT session was started, "
        "no model was built and no Maxwell solve was run. Nothing here is usable for design release, fabrication, "
        "insulation or energization decisions.")
    add("")

    add("## 1. Existing evidence quoted read-only")
    add("")
    evidence = artifact["existing_evidence"]
    add("| Evidence file (relative) | Exists | Size (bytes) | SHA-256 |")
    add("|---|---|---|---|")
    for entry in evidence["files"].values():
        add(
            f"| `{entry['relpath']}` | {entry['exists']} | {entry['size_bytes']} | "
            f"`{entry['sha256']}` |"
        )
    add("")
    history = evidence["quoted_history"]
    v016 = history.get("v016_complete", {})
    v017 = history.get("v017_lowfreq", {})
    v014 = history.get("v014_100khz_coarse", {})
    add("Key quoted values (read-only, not re-judged here):")
    add("")
    add(f"- V0.1.4 100 kHz coarse 2via: `{v014.get('status')}`, R_ac = {v014.get('r_ac_mohm')} mOhm, "
        f"{v014.get('total_mesh_elements')} elements.")
    add(f"- V0.1.6 complete 2via campaign: `{v016.get('status')}`, cases "
        + ", ".join(
            f"{cid}={c.get('case_status')} R_ac={c.get('r_ac_mohm')} mOhm ({c.get('total_mesh_elements')} elements)"
            for cid, c in (v016.get("cases") or {}).items()
        )
        + ".")
    add(f"- V0.1.7 low-frequency anchor: `{v017.get('status')}` (quasi-DC EddyCurrent, `is_certified_rdc={v017.get('is_certified_rdc')}`), "
        f"100 Hz R_ac = {(v017.get('anchor_100hz') or {}).get('r_ac_mohm')} mOhm.")
    add("- V0.1.6 anchor plan and planar3d study plan remain dry-run-only (all `executed=False`).")
    add("")

    add("## 2. Staged route overview")
    add("")
    add("| Stage | Scope | Planned solver | Required / optional cases | Campaign budget (s, estimate) |")
    add("|---|---|---|---|---|")
    for stage in artifact["stages"]:
        sid = stage["stage_id"]
        required = sum(1 for case in stage.get("planned_cases", []) if case.get("required") is True)
        optional = sum(1 for case in stage.get("planned_cases", []) if case.get("required") is not True)
        solver = ", ".join(stage.get("solver_solution_types") or []) or "none (requirements only)"
        budget = stage["budget_summary"].get("stage_campaign_budget_s")
        budget_text = f"{budget}" if budget is not None else "not budgeted"
        add(f"| {sid} | {stage['title']} | {solver} | {required} / {optional} | {budget_text} |")
    add("")

    add("## 3. Stage details")
    add("")
    for stage in artifact["stages"]:
        sid = stage["stage_id"]
        add(f"### Stage {sid} - {stage['title']}")
        add("")
        add(f"- Prerequisite: {stage['prerequisite_stage']}")
        add(f"- Status: `{stage['status']}`; gates `{stage['stage_gate_status']}`")
        add("")
        geometry = stage["geometry_parameter_draft"]
        add("**Geometry / parameter draft**")
        add("")
        if sid == "A":
            summary_mm = geometry["spec_summary_mm"]
            add(f"- Baseline coupon strips {summary_mm['strip_length_mm']} x {summary_mm['strip_width_mm']} x "
                f"{summary_mm['strip_thickness_mm']} mm; via d_fin {summary_mm['via_finished_diameter_mm']} mm, "
                f"plating {summary_mm['via_plating_thickness_mm']} mm, barrel {summary_mm['barrel_length_mm']} mm, "
                f"pitch {summary_mm['via_pitch_mm']} mm.")
            add(f"- Capture pads: diameter {summary_mm['pad_diameter_mm']} mm, thickness {summary_mm['pad_thickness_mm']} mm, "
                f"placement `{summary_mm['pad_placement']}`, annular ring width {summary_mm['pad_annular_ring_width_mm']} mm, "
                f"count {geometry['capture_pad_count']}.")
            plane = summary_mm["antipad_plane"]
            add(f"- Floating antipad plane `{plane['object_name']}`: {plane['x_range_mm']} x {plane['y_range_mm']} mm in x/y, "
                f"z range {plane['z_range_mm']} mm, thickness {plane['thickness_mm']} mm, antipad diameter "
                f"{plane['antipad_diameter_mm']} mm, radial clearance {plane['antipad_radial_clearance_mm']} mm, "
                f"terminated={plane['terminated']}.")
            add(f"- Draft geometry operations: {geometry['objects_draft_count']} (all unexecuted); spec checks OK: "
                f"{artifact['plan_summary']['spec_check_summary']['stage_a_spec_geometry_ok']}.")
        elif sid == "B":
            add(f"- {geometry['n_layers']} copper layers, {geometry['turns_per_layer']} turns/layer, "
                f"Cu {geometry['copper_thickness_mm']} mm, dielectric gap {geometry['dielectric_gap_mm']} mm, "
                f"outer footprint {geometry['outer_footprint_mm']} mm, recorded inner window "
                f"{geometry['inner_window_recorded_mm']} mm, stack height {geometry['stack_height_mm']} mm.")
            add(f"- Layer orders: {', '.join(geometry['layer_sequence_options'])}; effective turns "
                f"{geometry['effective_turns']}.")
            add(f"- Currents: {geometry['currents']}")
            add(f"- Geometry modes: `equivalent_plate` (B1 coupon) and `spiral_turns` (declaration only, no geometry generated).")
            add(f"- Spec-level port/KCL/boundary checks OK: {artifact['plan_summary']['spec_check_summary']['stage_b_spec_checks_ok']} "
                "(arithmetic/geometry only; NOT solver results).")
        elif sid == "C":
            core_spec = geometry["core_spec"]
            add(f"- Core draft: {core_spec['core_shape']}, outer {core_spec['core_outer_x_mm']} x {core_spec['core_outer_y_mm']} mm, "
                f"side wall {core_spec['side_wall_thickness_mm']} mm, center leg {core_spec['center_leg_x_mm']} x "
                f"{core_spec['center_leg_y_mm']} mm, winding clearance {core_spec['winding_clearance_mm']} mm, back plate "
                f"{core_spec['back_plate_thickness_mm']} mm, half height {core_spec['half_height_mm']} mm, air gap "
                f"{core_spec['air_gap_mm']} mm.")
            add(f"- Window {core_spec['window_x_mm']} x {core_spec['window_y_mm']} mm; back plate z_min "
                f"{core_spec['back_plate_z_min_mm']} mm from core midplane.")
            add(f"- Core material card: `{geometry['material_card']['status']}` (no numeric material values supplied; "
                f"material gate passed: {geometry['material_gate_satisfied']}).")
            add("- Solution-type applicability:")
            for item in artifact["geometry_port_specs"]["stage_c"]["solution_type_applicability"]:
                add(f"  - **{item['solution_type']}** - {item['planned_role']}. API status: {item['api_status']}")
        else:
            add(f"- {geometry['note']}")
            req = geometry["thermal_requirements"]
            add(f"- Coupling mode: `{req['mode']}`; ambient {req['ambient_temperature_c']} degC; convergence "
                f"|dT| <= {req['temperature_convergence_k']} K and |dLoss|/Loss <= {req['loss_convergence_relative']} "
                f"within max {req['max_iterations']} iterations; required margin {req['max_temperature_margin_k']} K.")
            add(f"- Claim flags: {stage['claim_flags']}")
        add("")
        add("**Symmetry / simplifications**")
        add("")
        for item in stage["symmetry_and_simplifications"]["items"]:
            add(f"- {item}")
        sym_note = stage["symmetry_and_simplifications"].get("symmetry_note")
        if sym_note:
            add(f"- Symmetry note: {sym_note}")
        add("")

        cases = stage.get("planned_cases", [])
        add("**Budget estimates (planning estimates only, not measured)**")
        add("")
        if cases:
            add("| Case | Req. | Freq (kHz) | h (mm) | Elements base (low-high) | Peak GB base (gate) | Case elapsed s base (high) | Timebox s |")
            add("|---|---|---|---|---|---|---|---|")
            for case in cases:
                add(
                    f"| `{case['case_id']}` | {'yes' if case['required'] else 'no'} | {case.get('frequency_khz')} | "
                    f"{case['mesh_max_length_mm']} | {case['elements_base']} ({case['elements_low']}-{case['elements_high']}) | "
                    f"{case['memory_peak_gb_base']} ({case['memory_gate_gb']}) | "
                    f"{case['case_elapsed_s_base']} ({case['case_elapsed_s_high']}) | {case['recommended_case_timebox_s']} |"
                )
            budget = stage["budget_summary"]
            add("")
            add(f"- Required cases base elapsed total: {budget['required_case_elapsed_s_base_total']} s; high: "
                f"{budget['required_case_elapsed_s_high_total']} s; stage campaign budget: "
                f"{budget['stage_campaign_budget_s']} s.")
            add(f"- Stage max memory gate: {stage['memory_budget']['stage_max_memory_gate_gb']} GB (planning rule; "
                "runtime available-memory check mandatory).")
            for follow in (stage.get("unbudgeted_follow_on"),):
                if follow:
                    add(f"- Unbudgeted follow-on `{follow['id']}`: {follow['reason']}")
        else:
            add(f"- Not budgeted: {stage['budget_summary'].get('reason')}")
        add("")

        add("**Required exports (planned, not extracted)**")
        add("")
        for export in stage["required_exports"]:
            add(f"- `{export['export_id']}` - {export['quantity']} [{export['unit']}]: {export['how']}")
        add("")
        add("**Pre-registered acceptance gates (all `NOT_EVALUATED_PLAN_ONLY`)**")
        add("")
        add("| Gate | Criterion | Thresholds |")
        add("|---|---|---|")
        for gate in stage["acceptance_gates"]:
            add(f"| `{gate['gate_id']}` | {gate['criterion']} | `{json.dumps(gate['thresholds'], sort_keys=True)}` |")
        add("")
        add("**API unverified items**")
        add("")
        for item in stage["api_unverified_items"]:
            add(f"- {item}")
        add("")

    add("## 4. Budget methodology (planning estimates)")
    add("")
    method = artifact["budget_method"]
    for key in (
        "element_scaling_rule",
        "element_scaling_basis",
        "memory_rule",
        "time_rule",
        "worst_case_passes",
        "known_risk",
    ):
        add(f"- **{key}:** {method[key]}")
    add("")
    add(f"- Totals: required cases base = {artifact['plan_summary']['estimated_required_cases_base_elapsed_s_total']} s, "
        f"high = {artifact['plan_summary']['estimated_required_cases_high_elapsed_s_total']} s "
        "(coarse/fine second-wave cases excluded where optional).")
    add("")

    add("## 5. Plan summary and release status")
    add("")
    summary = artifact["plan_summary"]
    add(f"- Stages: {', '.join(summary['stage_ids'])}; planned cases: {summary['planned_case_count']} "
        f"({summary['required_case_count']} required, {summary['optional_case_count']} optional); gates: "
        f"{summary['gate_count']} with {summary['evaluated_gates']} evaluated.")
    add(f"- Spec-level checks (not solver results): {json.dumps(summary['spec_check_summary'], sort_keys=True)}")
    add("")
    add("**Limitations**")
    add("")
    for item in artifact["limitations"]:
        add(f"- {item}")
    add("")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Artifact validation
# ---------------------------------------------------------------------------
_REQUIRED_STAGE_KEYS = (
    "stage_id",
    "title",
    "status",
    "executed",
    "geometry_parameter_draft",
    "symmetry_and_simplifications",
    "planned_cases",
    "mesh_budget",
    "memory_budget",
    "time_budget",
    "required_exports",
    "acceptance_gates",
    "api_unverified_items",
)


def validate_artifact(payload: Any, *, check_size: bool = True) -> list[str]:
    """Return a list of validation errors (empty list = valid plan artifact)."""
    errors: list[str] = []
    if not isinstance(payload, dict):
        return ["artifact JSON root must be an object"]
    if payload.get("schema_version") != spec.ARTIFACT_SCHEMA_VERSION:
        errors.append(f"schema_version must be {spec.ARTIFACT_SCHEMA_VERSION!r}")
    if payload.get("stage_plan_schema_version") != spec.PLAN_SCHEMA_VERSION:
        errors.append(f"stage_plan_schema_version must be {spec.PLAN_SCHEMA_VERSION!r}")
    expected_flags = {
        "status": STATUS_PLAN,
        "plan_only": True,
        "executed": False,
        "solve_included_in_plan": False,
        "solve_executed": False,
        "verified_live": False,
        "is_solver_result": False,
        "design_release_usable": False,
        "new_live_solver_runs": 0,
        "hardware_release_status": HARDWARE_RELEASE_STATUS,
    }
    for key, expected in expected_flags.items():
        if payload.get(key) != expected:
            errors.append(f"{key} must be {expected!r}, got {payload.get(key)!r}")
    ok, problems = _all_executed_false(payload)
    if not ok:
        errors.extend(f"non-False executed flag: {item}" for item in problems[:10])
    stages = payload.get("stages")
    if not isinstance(stages, list) or [s.get("stage_id") for s in stages if isinstance(s, dict)] != list(spec.STAGE_IDS):
        errors.append(f"stages must cover {list(spec.STAGE_IDS)} in order")
        stages = []
    for stage in stages:
        for key in _REQUIRED_STAGE_KEYS:
            if key not in stage:
                errors.append(f"stage {stage.get('stage_id')}: missing key {key!r}")
        if stage.get("executed") is not False:
            errors.append(f"stage {stage.get('stage_id')}: executed must be False")
        gates = stage.get("acceptance_gates")
        if not isinstance(gates, list) or not gates:
            errors.append(f"stage {stage.get('stage_id')}: acceptance_gates must be a non-empty list")
            continue
        for gate in gates:
            if gate.get("evaluated") is not False:
                errors.append(f"gate {gate.get('gate_id')}: evaluated must be False")
            if gate.get("status") != STATUS_GATE:
                errors.append(f"gate {gate.get('gate_id')}: status must be {STATUS_GATE!r}")
            if gate.get("passed") is not None:
                errors.append(f"gate {gate.get('gate_id')}: passed must be None (unexecuted)")
            thresholds = gate.get("thresholds")
            if not isinstance(thresholds, dict) or not thresholds:
                errors.append(f"gate {gate.get('gate_id')}: thresholds must be a non-empty dict")
            else:
                for key, value in thresholds.items():
                    if isinstance(value, bool):
                        continue
                    if isinstance(value, (int, float)) and (not math.isfinite(float(value)) or float(value) <= 0.0):
                        errors.append(f"gate {gate.get('gate_id')}: threshold {key} must be finite and > 0")
        if stage.get("stage_id") in ("A", "B", "C"):
            for key in ("elements_low", "elements_base", "elements_high", "memory_gate_gb", "case_elapsed_s_base", "recommended_case_timebox_s"):
                for case in stage.get("planned_cases", []):
                    value = case.get(key)
                    if not isinstance(value, (int, float)) or isinstance(value, bool) or value <= 0:
                        errors.append(f"stage {stage.get('stage_id')} case {case.get('case_id')}: {key} must be > 0")
            for key in ("mesh_budget", "memory_budget", "time_budget"):
                block = stage.get(key, {})
                if block.get("applicable") is not True:
                    errors.append(f"stage {stage.get('stage_id')}: {key}.applicable must be True")
        if stage.get("stage_id") == "D":
            budget = stage.get("budget_summary", {})
            if budget.get("applicable") is not False or budget.get("estimated") is not False:
                errors.append("stage D budget must be explicitly not applicable / not estimated")
            flags = stage.get("claim_flags", {})
            for key in (
                "thermal_fea_executed",
                "temperature_field_available",
                "temperature_rise_result_available",
                "thermally_qualified",
                "design_release_usable",
            ):
                if flags.get(key) is not False:
                    errors.append(f"stage D claim flag {key} must be False")
    # gate id uniqueness
    all_gate_ids = [
        gate.get("gate_id")
        for stage in stages
        for gate in stage.get("acceptance_gates", []) or []
        if isinstance(gate, dict)
    ]
    if len(set(all_gate_ids)) != len(all_gate_ids):
        errors.append("gate ids must be unique across stages")
    # host-path hygiene
    try:
        text = json.dumps(payload, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        errors.append(f"artifact is not strict JSON: {exc}")
        text = ""
    if _HOST_PATH_RE.search(text):
        errors.append("artifact contains a drive-letter/absolute host path pattern")
    if check_size and len(text.encode("utf-8")) > spec.ARTIFACT_SIZE_LIMIT_BYTES + 1024:
        errors.append(f"artifact JSON exceeds the {spec.ARTIFACT_SIZE_LIMIT_BYTES} byte limit")
    return errors


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _summary_payload(artifact: dict[str, Any], json_text: str) -> dict[str, Any]:
    summary = artifact["plan_summary"]
    return {
        "schema_version": artifact["schema_version"],
        "campaign_label": artifact["campaign_label"],
        "status": artifact["status"],
        "executed": False,
        "new_live_solver_runs": 0,
        "hardware_release_status": artifact["hardware_release_status"],
        "stage_ids": summary["stage_ids"],
        "planned_case_count": summary["planned_case_count"],
        "required_case_count": summary["required_case_count"],
        "optional_case_count": summary["optional_case_count"],
        "gate_count": summary["gate_count"],
        "evaluated_gates": summary["evaluated_gates"],
        "all_executed_flags_false": _all_executed_false(artifact)[0],
        "executed_flag_count": _count_executed_flags(artifact),
        "spec_check_summary": summary["spec_check_summary"],
        "estimated_required_cases_base_elapsed_s_total": summary["estimated_required_cases_base_elapsed_s_total"],
        "stage_campaign_budget_s": summary["stage_campaign_budget_s"],
        "artifact_json_utf8_bytes": len(json_text.encode("utf-8")),
        "artifact_size_limit_bytes": spec.ARTIFACT_SIZE_LIMIT_BYTES,
        "markdown_expected_bytes": len(render_markdown(artifact).encode("utf-8")),
        "note": (
            "Dry run only: no ansys.aedt.core import, no AEDT session, no solve and no file writes. "
            "Use --write-artifacts to write the compact JSON + Markdown artifacts."
        ),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="V0.1.8 offline dry-run Maxwell 3D winding/core staged plan generator (no AEDT, no solver)."
    )
    parser.add_argument("--write-artifacts", action="store_true", help="write JSON + Markdown artifacts atomically")
    parser.add_argument("--outdir", default=str(ARTIFACT_DIR), help="output directory for --write-artifacts (default artifacts/)")
    parser.add_argument("--print-json", action="store_true", help="print the full artifact JSON to stdout (no writes)")
    parser.add_argument("--validate-artifact", default=None, help="read-only validation of an existing artifact JSON")
    args = parser.parse_args(argv)

    if args.validate_artifact:
        path = Path(args.validate_artifact)
        if not path.is_file():
            print(json.dumps({"valid": False, "errors": ["artifact file not found"], "artifact": path.name}, indent=2))
            return 1
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            print(json.dumps({"valid": False, "errors": [f"JSON parse failed: {type(exc).__name__}: {exc}"]}, indent=2))
            return 1
        errors = validate_artifact(payload)
        if path.stat().st_size > spec.ARTIFACT_SIZE_LIMIT_BYTES:
            errors.append(f"artifact file size {path.stat().st_size} exceeds {spec.ARTIFACT_SIZE_LIMIT_BYTES} bytes")
        print(json.dumps({"valid": not errors, "errors": errors, "artifact": path.name, "size_bytes": path.stat().st_size}, indent=2))
        return 0 if not errors else 1

    artifact = build_artifact(ROOT)
    json_text = serialize_json(artifact)
    md_text = render_markdown(artifact)
    json_bytes = len(json_text.encode("utf-8"))
    md_bytes = len(md_text.encode("utf-8"))
    errors = validate_artifact(artifact)
    if _HOST_PATH_RE.search(md_text):
        errors.append("markdown contains a drive-letter/absolute host path pattern")
    if json_bytes > spec.ARTIFACT_SIZE_LIMIT_BYTES:
        errors.append(f"JSON artifact is {json_bytes} bytes (> {spec.ARTIFACT_SIZE_LIMIT_BYTES} byte limit)")
    if errors:
        print(json.dumps({"valid": False, "errors": errors}, indent=2), file=sys.stderr)
        return 1

    if args.print_json:
        sys.stdout.write(json_text)
        return 0

    if args.write_artifacts:
        outdir = Path(args.outdir)
        json_path = outdir / spec.ARTIFACT_FILENAME
        md_path = outdir / spec.MARKDOWN_FILENAME
        write_text_atomic(json_path, json_text)
        write_text_atomic(md_path, md_text)
        print(
            json.dumps(
                {
                    "written": [spec.ARTIFACT_FILENAME, spec.MARKDOWN_FILENAME],
                    "outdir_role": "artifacts" if outdir.resolve() == ARTIFACT_DIR.resolve() else "custom_outdir",
                    "json_bytes": json_bytes,
                    "markdown_bytes": md_bytes,
                    "json_size_limit_bytes": spec.ARTIFACT_SIZE_LIMIT_BYTES,
                    "status": artifact["status"],
                    "all_executed_flags_false": True,
                    "new_live_solver_runs": 0,
                    "hardware_release_status": HARDWARE_RELEASE_STATUS,
                },
                indent=2,
            )
        )
        return 0

    print(json.dumps(_summary_payload(artifact, json_text), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
