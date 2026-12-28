#!/usr/bin/env python
"""Independent read-only validator for Maxwell 3D via-coupon result summaries.

Scope
-----
Validates compact JSON summaries of Maxwell 3D EddyCurrent via-coupon runs:

* V0.1.4 single-frequency live summary
  (``artifacts/maxwell_via3d/via3d_live_summary.json``,
  schema ``maxwell_via3d_live_v1``), and
* multi-frequency / multi-mesh validation summaries written under
  ``artifacts/maxwell_via3d_validation/`` (``maxwell_via3d_validation_v1``
  campaign summary with ``cases[]``, or several per-run live summaries).

The validator never modifies an input or an old result.  It reads each file
once (SHA-256 recorded), independently derives evidence from the file itself
and writes only the compact validation summary
(``artifacts/validation/maxwell_via_validation_summary.json`` unless
``--output`` is given).

Independent checks per result point / case
------------------------------------------
* real solve evidence: ``analyze_returned is True``, ``is_solved is True``
  (and ``solve_completed`` when recorded), "Normal completion of simulation"
  in AEDT messages or a Normal Completion profile entry, and no solver error
  text;
* adaptive mesh evidence: non-empty adaptive passes, no non-convergence
  warning, and convergence corroboration (profile converged footnote /
  convergence text target-current check / adaptive postcheck);
* mesh statistics: positive integer total element count, internally
  consistent (statistics vs postcheck vs raw mesh-stats text);
* raw ``.sd`` SolidLoss provenance: non-empty ``sd_files`` with ``.sd`` path,
  byte size and SHA-256, authoritative source stating ``.sd`` SolidLoss in SI
  watts, positive raw loss values, per-point loss matching a raw ``.sd`` /
  raw point value at the same frequency, and no available-but-inconsistent
  PyAEDT mW/W cross-check;
* finite positive ``R_ac`` and excitation amplitude;
* peak-phasor convention explicitly declared (not RMS-only) and arithmetic
  consistency ``R_ac = 2 * SolidLoss / I_peak^2``;
* hardware release status, when recorded, must be ``NOT_RELEASED``;
* any self-reported VERIFIED / ``verified_live`` / mesh-converged /
  multi-frequency claim must be supported by the independently derived
  evidence, otherwise the file is ``FAILED`` (unsupported claim).

Coverage and status rules
-------------------------
* Multi-frequency validation requires result points at both 100 kHz and
  400 kHz (plus consistency with any declared frequency list).
* Mesh convergence requires at least two distinct mesh levels (different
  mesh element counts, or different max element size when counts are absent)
  sharing a common frequency, and the adjacent-level relative change of
  ``R_ac`` must be <= ``--mesh-tolerance`` (default 0.05, i.e. 5 %).
* A valid single-frequency and/or single-mesh file is only
  ``UNVERIFIED_LIVE`` (partial validation).  The V0.1.4 100 kHz single-mesh
  summary is therefore ``UNVERIFIED_LIVE``, never ``VERIFIED``.
* A file is ``VERIFIED`` only when every required evidence check passes AND
  both coverage checks pass.  Hard evidence failures / tampering / unsupported
  claims are ``FAILED``.  Mesh levels exceeding the tolerance are ``FAILED``.
* Per-file status is kept independent of other files.  In addition, points
  from non-failed files that share the same coupon config signature are
  aggregated into a group, so a directory of separate per-run summaries
  (e.g. 100 kHz + 400 kHz, coarse + fine) can collectively satisfy coverage.
  Inputs that are manifests/indexes without verified claims are recorded as
  auxiliary ``UNVERIFIED`` and do not block.

Exit codes: ``0`` = overall VERIFIED, ``1`` = overall FAILED,
``2`` = overall UNVERIFIED_LIVE / UNVERIFIED (partial, empty or missing input).
Hardware remains NOT_RELEASED; passing this software/data validator is not a
hardware release.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_V014_DIR = ROOT / "artifacts" / "maxwell_via3d"
DEFAULT_V015_DIR = ROOT / "artifacts" / "maxwell_via3d_validation"
DEFAULT_OUTPUT = ROOT / "artifacts" / "validation" / "maxwell_via_validation_summary.json"
SCHEMA_VERSION = "maxwell_via_validation_summary_v1"
HARDWARE_RELEASE_STATUS = "NOT_RELEASED"

DEFAULT_MESH_TOL = 0.05
DEFAULT_REQUIRED_FREQS_HZ = (100_000.0, 400_000.0)
FREQ_MATCH_REL_TOL = 1e-4
RAC_LOSS_REL_TOL = 1e-3
RAW_LOSS_REL_TOL = 1e-3
MESH_VALUE_CONSISTENCY_TOL = 1e-3
DUPLICATE_RAC_CONSISTENCY_TOL = 1e-3

MISSING = object()

# ---------------------------------------------------------------------------
# Key tables (normalized keys; order = priority)
# ---------------------------------------------------------------------------

_FREQ_KEYS: dict[str, float] = {
    "frequency_hz": 1.0,
    "freq_hz": 1.0,
    "f_hz": 1.0,
    "frequency": 1.0,
    "freq": 1.0,
    "frequency_khz": 1e3,
    "freq_khz": 1e3,
    "f_khz": 1e3,
    "frequency_mhz": 1e6,
    "f_mhz": 1e6,
}
_RAC_KEYS: dict[str, float] = {
    "r_ac_equivalent_ohm": 1.0,
    "r_ac_equivalent": 1.0,
    "r_ac_equiv_ohm": 1.0,
    "r_ac_ohm": 1.0,
    "rac_ohm": 1.0,
    "r_ac_total_ohm": 1.0,
    "r_ac": 1.0,
    "rac": 1.0,
    "ac_resistance_ohm": 1.0,
    "resistance_ac_ohm": 1.0,
    "r_ac_mohm": 1e-3,
    "rac_mohm": 1e-3,
    "r_ac_equivalent_mohm": 1e-3,
}
_LOSS_KEYS: dict[str, float] = {
    "raw_solid_loss_w": 1.0,
    "solid_loss_w": 1.0,
    "solidloss_w": 1.0,
    "raw_loss_w": 1.0,
    "loss_w": 1.0,
    "raw_solid_loss_mw": 1e-3,
    "solid_loss_mw": 1e-3,
}
_AMP_KEYS: dict[str, float] = {
    "amplitude_a": 1.0,
    "current_amplitude_a": 1.0,
    "i_peak_a": 1.0,
    "peak_current_a": 1.0,
    "current_a": 1.0,
    "i_a": 1.0,
}
_SCOPE_AMP_KEYS = set(_AMP_KEYS) | {"current_rms_a"}
_MESH_ELEMENT_KEYS: dict[str, float] = {
    "total_mesh_elements": 1.0,
    "mesh_elements": 1.0,
    "total_elements": 1.0,
    "num_elements": 1.0,
    "n_elements": 1.0,
    "mesh_cell_count": 1.0,
    "mesh_cells": 1.0,
    "element_count": 1.0,
}
_MESH_MAX_LEN_KEYS: dict[str, float] = {
    "mesh_max_length_m": 1.0,
    "maximum_length_m": 1.0,
    "max_length_m": 1.0,
    "mesh_max_length_mm": 1e-3,
    "maximum_length_mm": 1e-3,
    "max_length_mm": 1e-3,
}
_CONVENTION_KEYS = {
    "applied_amplitude_convention",
    "amplitude_convention",
    "current_amplitude_convention",
    "current_applied_convention",
    "excitation_amplitude_convention",
    "phasor_convention",
    "current_convention",
}
_FORMULA_KEYS = {"r_ac_formula", "rac_formula", "loss_convention", "r_ac_convention"}
_WARNING_KEYS = {
    "adaptive_converged_warning_present",
    "non_convergence_warning_present",
    "convergence_warning_present",
}
_PASS_COUNT_KEYS = {"passes_completed", "num_passes", "adaptive_passes_recorded"}
_CONVERGENCE_TEXT_KEYS = {"convergence_text_tail", "convergence_text", "profile_text"}
_MESSAGE_KEYS = {"aedt_messages", "aedt_messages_tail", "solver_messages"}
_MESH_TEXT_KEYS = {"statistics_raw_text", "mesh_stats_text"}
_DECLARED_FREQ_LIST_KEYS = {"frequencies_hz", "frequency_list_hz", "requested_frequencies_hz"}

_POINT_SKIP_TOKENS = {
    "raw_extraction",
    "postchecks",
    "post_checks",
    "postprocess",
    "r_dc_naive_reference",
    "limitations",
    "checkpoints",
    "raw_cleanup",
    "harness",
    "postchecks_not_performed",
    "notes",
    "note",
    "description",
    "reference_v014",
    "comparison_to_v014",
    "mesh_convergence",
    "frequency_trend",
    "reproducibility",
    "criteria",
    "raw_cleanup_total",
    "process_cleanup",
    "campaign",
    "checkpoint_meta",
    "child_log_tail",
    "api_call_sequence",
    "aedt_messages_tail",
    "aedt_messages",
    "indexed_loss_table_entries",
    "pyaedt_vs_raw_unit_crosscheck",
    "raw_points",
    "sd_files",
    "compactness_adjustments",
    "problems",
}

_SCOPE_SKIP_KEYS = {
    "results",
    "runs",
    "cases",
    "points",
    "levels",
    "mesh_levels",
    "frequency_points",
    "frequency_points_hz",
    "frequency_sweep",
    "sweep",
    "trials",
    "samples",
    "frequency_results",
    "mesh_study",
    "mesh_convergence_study",
    "mesh_convergence",
    "mesh_refinement",
    "mesh_refinement_study",
    "frequency_runs",
    "limitations",
    "postchecks_not_performed",
    "status_reason",
    "notes",
    "note",
    "description",
    "raw_cleanup",
    "checkpoints",
    "child_log_tail",
    "api_call_sequence",
    "checkpoint_history",
    "checkpoint_meta",
    "reference_v014",
    "comparison_to_v014",
    "frequency_trend",
    "reproducibility",
    "criteria",
    "raw_cleanup_total",
    "process_cleanup",
    "campaign",
    "r_dc_naive_reference",
    "compactness_adjustments",
    "problems",
}

_CLAIM_SKIP_KEYS = {
    "limitations",
    "notes",
    "note",
    "description",
    "status_reason",
    "postchecks_not_performed",
    "raw_cleanup",
    "checkpoints",
    "child_log_tail",
    "api_call_sequence",
    "differences",
    "problems",
    "missing_evidence",
    "reference_v014",
    "comparison_to_v014",
    "mesh_convergence",
    "frequency_trend",
    "reproducibility",
    "criteria",
    "raw_cleanup_total",
    "process_cleanup",
    "compactness_adjustments",
}

_CLAIM_BOOL_KEYS = {
    "verified_live",
    "verified_live_benchmark",
    "verified",
    "is_verified",
    "live_verified",
    "solver_verified",
    "verified_benchmark",
}
_MESH_CLAIM_BOOL_KEYS = {
    "mesh_converged",
    "mesh_convergence_verified",
    "mesh_convergence_passed",
    "mesh_convergence_all_passed",
}
_FREQ_CLAIM_BOOL_KEYS = {
    "multi_frequency_verified",
    "multi_freq_verified",
    "frequency_sweep_verified",
    "frequency_verified",
    "multi_frequency_validated",
}
_STATUS_KEYS = {
    "status",
    "live_status",
    "result_status",
    "overall_status",
    "verification_status",
    "validation_status",
    "runner_status",
}
_FAILURE_STATUS_TOKENS = ("FAIL", "ERROR", "ABORT", "CANCEL", "TIMEOUT", "TIMED_OUT", "BLOCKED")
_VOLATILE_CONFIG_TOKENS = (
    "freq",
    "mesh",
    "pass",
    "project",
    "design",
    "setup",
    "aedt",
    "cores",
    "graphical",
    "percent",
    "error",
    "version",
    "run_id",
    "workdir",
)

# ---------------------------------------------------------------------------
# Generic helpers
# ---------------------------------------------------------------------------


def _norm_key(key: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(key).strip().lower()).strip("_")


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_finite_number(value: Any) -> bool:
    return _is_number(value) and math.isfinite(float(value))


def _round_sig(value: Any, digits: int = 8) -> Any:
    if isinstance(value, float):
        if math.isnan(value):
            return "NaN"
        if math.isinf(value):
            return "Infinity" if value > 0 else "-Infinity"
        return float(f"{value:.{digits}g}")
    return value


def _json_safe(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {str(k): _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_safe(v) for v in obj]
    if isinstance(obj, float):
        if math.isnan(obj):
            return "NaN"
        if math.isinf(obj):
            return "Infinity" if obj > 0 else "-Infinity"
        return obj
    if isinstance(obj, Path):
        return str(obj)
    if isinstance(obj, (str, int, bool)) or obj is None:
        return obj
    return str(obj)


def _nonempty(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple, dict)):
        return len(value) > 0
    return True


def _lookup_scaled(d: Any, specs: dict[str, float] | list[tuple[str, float]]) -> tuple[bool, Any, str | None]:
    if not isinstance(d, dict):
        return False, None, None
    norm = {_norm_key(k): v for k, v in d.items()}
    items = specs.items() if isinstance(specs, dict) else specs
    for key, scale in items:
        if key in norm:
            value = norm[key]
            if _is_number(value):
                return True, float(value) * scale, key
            return True, value, key
    return False, None, None


def _get_norm(d: Any, norm_key: str) -> Any:
    if not isinstance(d, dict):
        return None
    for k, v in d.items():
        if _norm_key(k) == norm_key:
            return v
    return None


def _rel_diff(a: float, b: float) -> float:
    return abs(a - b) / max(abs(a), abs(b), 1e-300)


def _freq_close(a: Any, b: Any, rel_tol: float = FREQ_MATCH_REL_TOL) -> bool:
    if not (_is_finite_number(a) and _is_finite_number(b)):
        return False
    fa, fb = float(a), float(b)
    return abs(fa - fb) <= max(rel_tol * max(abs(fa), abs(fb)), 1e-6)


def _as_positive_int(value: Any) -> int | None:
    if not _is_finite_number(value):
        return None
    f = float(value)
    if f <= 0 or abs(f - round(f)) > 1e-9:
        return None
    return int(round(f))


def _claims_verified_text(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    up = value.strip().upper()
    if "UNVERIFIED" in up or "NOT_VERIFIED" in up or "NOT VERIFIED" in up:
        return False
    return bool(re.search(r"(?<![A-Z])VERIFIED", up))


def _check(cid: str, status: str, observed: Any, threshold: Any, *, required: bool = True) -> dict[str, Any]:
    return {
        "id": cid,
        "required": bool(required),
        "status": status,
        "observed": _compact(observed),
        "threshold": threshold,
    }


def _compact(value: Any, max_list: int = 8, depth: int = 0) -> Any:
    if depth > 4:
        return "..."
    if isinstance(value, dict):
        return {str(k): _compact(v, max_list, depth + 1) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        items = [_compact(v, max_list, depth + 1) for v in list(value)[:max_list]]
        if len(value) > max_list:
            items.append(f"... {len(value) - max_list} more")
        return items
    if isinstance(value, float):
        return _round_sig(value)
    return value


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(_json_safe(payload), ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            os.remove(tmp_name)


# ---------------------------------------------------------------------------
# Scope evidence walking
# ---------------------------------------------------------------------------


def _walk_scope(node: Any, path: tuple[str, ...] = ()):
    if isinstance(node, dict):
        for key, value in node.items():
            nk = _norm_key(key)
            if nk in _SCOPE_SKIP_KEYS:
                continue
            npath = path + (nk,)
            yield npath, nk, value, node
            if isinstance(value, (dict, list)):
                yield from _walk_scope(value, npath)
    elif isinstance(node, list):
        for idx, value in enumerate(node):
            if isinstance(value, (dict, list)):
                yield from _walk_scope(value, path + (f"#{idx}",))


def _empty_scope() -> dict[str, Any]:
    return {
        "analyze_returned": [],
        "is_solved": [],
        "solve_completed": [],
        "analyze_called": [],
        "adaptive_passes": [],
        "pass_counts": [],
        "profile_footnote": [],
        "warning_flags": [],
        "convergence_texts": [],
        "profile_entries": [],
        "aedt_messages": [],
        "messages_error": [],
        "profile_errors": [],
        "runner_errors": [],
        "mesh_elements": [],
        "mesh_max_lengths": [],
        "mesh_stats_texts": [],
        "raw_extraction": None,
        "amplitudes": [],
        "conventions": [],
        "formulas": [],
        "declared_frequencies": [],
        "postchecks": None,
        "failed_postchecks": [],
        "hardware_status": [],
        "timed_out": [],
    }


def analyze_scope(scope: Any) -> dict[str, Any]:
    ev = _empty_scope()
    if not isinstance(scope, dict):
        return ev
    for path, nk, value, _parent in _walk_scope(scope):
        pstr = "/".join(path)
        if nk in {"analyze_returned", "is_solved", "solved", "solve_completed", "analyze_called"}:
            # Only scalar boolean solve flags; ignore same-named postcheck sub-objects
            # (e.g. postchecks.solve_completed = {passed: true, ...}).
            if isinstance(value, bool):
                flag = value
            elif isinstance(value, int) and value in (0, 1):
                flag = bool(value)
            else:
                continue
            if nk == "analyze_returned":
                ev["analyze_returned"].append({"path": pstr, "value": flag})
            elif nk in {"is_solved", "solved"}:
                ev["is_solved"].append({"path": pstr, "value": flag})
            elif nk == "solve_completed":
                ev["solve_completed"].append({"path": pstr, "value": flag})
            else:
                ev["analyze_called"].append({"path": pstr, "value": flag})
        elif nk == "adaptive_passes":
            if isinstance(value, list):
                ev["adaptive_passes"].append({"path": pstr, "value": value})
            elif _is_number(value):
                ev["adaptive_passes"].append({"path": pstr, "value": value})
        elif nk in _PASS_COUNT_KEYS and _is_number(value):
            ev["pass_counts"].append({"path": pstr, "value": value})
        elif nk == "profile_converged_footnote":
            ev["profile_footnote"].append({"path": pstr, "value": value})
        elif nk in _WARNING_KEYS:
            ev["warning_flags"].append({"path": pstr, "value": value})
        elif nk in _CONVERGENCE_TEXT_KEYS and isinstance(value, str):
            ev["convergence_texts"].append({"path": pstr, "value": value})
        elif nk == "profile_entries" and isinstance(value, list):
            for item in value:
                if isinstance(item, dict):
                    ev["profile_entries"].append({"path": pstr, "value": item})
        elif nk in _MESSAGE_KEYS and isinstance(value, list):
            for msg in value:
                if isinstance(msg, str):
                    ev["aedt_messages"].append({"path": pstr, "value": msg})
        elif nk == "messages_error":
            ev["messages_error"].append({"path": pstr, "value": value})
        elif nk == "profile_error":
            ev["profile_errors"].append({"path": pstr, "value": value})
        elif nk == "runner_error":
            ev["runner_errors"].append({"path": pstr, "value": value})
        elif nk in _MESH_ELEMENT_KEYS and _is_number(value):
            ev["mesh_elements"].append({"path": pstr, "value": value})
        elif nk in _MESH_MAX_LEN_KEYS and _is_number(value):
            ev["mesh_max_lengths"].append({"path": pstr, "value": float(value) * _MESH_MAX_LEN_KEYS[nk]})
        elif nk in _MESH_TEXT_KEYS and isinstance(value, str):
            ev["mesh_stats_texts"].append({"path": pstr, "value": value})
        elif nk in {"raw_extraction", "raw_loss_extraction", "raw_sd_extraction"} and isinstance(value, dict):
            if ev["raw_extraction"] is None:
                ev["raw_extraction"] = {"path": pstr, "value": value}
        elif nk in _SCOPE_AMP_KEYS and _is_number(value):
            ev["amplitudes"].append({"path": pstr, "value": float(value)})
        elif nk in _CONVENTION_KEYS and isinstance(value, str):
            ev["conventions"].append({"path": pstr, "value": value})
        elif nk in _FORMULA_KEYS and isinstance(value, str):
            ev["formulas"].append({"path": pstr, "value": value})
        elif nk in _DECLARED_FREQ_LIST_KEYS and isinstance(value, (list, tuple)):
            vals = [float(v) for v in value if _is_finite_number(v)]
            if vals:
                ev["declared_frequencies"].append({"path": pstr, "values": vals})
        elif len(path) == 1 and nk in _FREQ_KEYS and _is_number(value):
            ev["declared_frequencies"].append({"path": pstr, "values": [float(value) * _FREQ_KEYS[nk]]})
        elif nk in {"postchecks", "post_checks"} and isinstance(value, dict):
            if ev["postchecks"] is None:
                ev["postchecks"] = {"path": pstr, "value": value}
        elif nk == "failed_postchecks" and isinstance(value, list):
            ev["failed_postchecks"].append({"path": pstr, "value": value})
        elif nk == "hardware_release_status":
            ev["hardware_status"].append({"path": pstr, "value": value})
        elif nk == "timed_out":
            ev["timed_out"].append({"path": pstr, "value": value})
    return ev


def _resolve_evidence(chain: list[dict[str, Any]], cache: dict[int, dict[str, Any]]) -> dict[str, Any]:
    resolved = _empty_scope()
    scopes = []
    for node in chain:
        key = id(node)
        if key not in cache:
            cache[key] = analyze_scope(node)
        scopes.append(cache[key])
    mesh_cats = ("mesh_elements", "mesh_max_lengths", "mesh_stats_texts")
    for cat in resolved:
        if cat in mesh_cats:
            continue
        for ev in reversed(scopes):  # nearest ancestor (or the point node itself) first
            val = ev[cat]
            if val:
                resolved[cat] = val
                break
    # Mesh fields are resolved together from the nearest scope that records any
    # of them, so per-point mesh overrides do not mix with an outer scope's
    # mesh-statistics text and trip a false statistics-text mismatch.
    for ev in reversed(scopes):
        if any(ev[c] for c in mesh_cats):
            for c in mesh_cats:
                resolved[c] = ev[c]
            break
    return resolved


# ---------------------------------------------------------------------------
# Point extraction
# ---------------------------------------------------------------------------


def _own_mesh_elements(node: dict[str, Any]) -> tuple[Any, str | None]:
    found, value, key = _lookup_scaled(node, _MESH_ELEMENT_KEYS)
    if found:
        return value, key
    for container_key in ("mesh", "mesh_stats", "mesh_statistics", "statistics", "mesh_and_convergence", "mesh_info"):
        sub = _get_norm(node, container_key)
        if not isinstance(sub, dict):
            continue
        f2, v2, k2 = _lookup_scaled(sub, _MESH_ELEMENT_KEYS)
        if f2:
            return v2, f"{container_key}.{k2}"
        for k3, v3 in sub.items():
            if isinstance(v3, dict):
                f4, v4, k4 = _lookup_scaled(v3, _MESH_ELEMENT_KEYS)
                if f4:
                    return v4, f"{container_key}.{_norm_key(k3)}.{k4}"
    return None, None


def _own_mesh_max_length(node: dict[str, Any]) -> tuple[Any, str | None]:
    found, value, key = _lookup_scaled(node, _MESH_MAX_LEN_KEYS)
    if found:
        return value, key
    for container_key in ("mesh", "mesh_settings", "mesh_operation", "mesh_and_convergence", "geometry_mesh_settings"):
        sub = _get_norm(node, container_key)
        if not isinstance(sub, dict):
            continue
        for k2, v2 in sub.items():
            nk2 = _norm_key(k2)
            if nk2 in _MESH_MAX_LEN_KEYS and _is_number(v2):
                return float(v2) * _MESH_MAX_LEN_KEYS[nk2], f"{container_key}.{nk2}"
            if isinstance(v2, dict):
                for k3, v3 in v2.items():
                    nk3 = _norm_key(k3)
                    if nk3 in _MESH_MAX_LEN_KEYS and _is_number(v3):
                        return float(v3) * _MESH_MAX_LEN_KEYS[nk3], f"{container_key}.{nk2}.{nk3}"
    return None, None


def _own_sources(node: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for key in ("source", "sources", "sd_source", "raw_source", "raw_sources"):
        val = _get_norm(node, key)
        if isinstance(val, str) and val.strip():
            out.append(val.strip())
        elif isinstance(val, list):
            for item in val:
                if isinstance(item, str) and item.strip():
                    out.append(item.strip())
    return out


def _extract_raw_points(doc: dict[str, Any]) -> list[dict[str, Any]]:
    raw_points: list[dict[str, Any]] = []

    def visit(node: Any, path: tuple[str, ...], ancestors: list[dict[str, Any]], ctx_freq: Any) -> None:
        if isinstance(node, dict):
            local_ctx = ctx_freq
            own_found, own_freq, _k = _lookup_scaled(node, _FREQ_KEYS)
            if own_found and _is_finite_number(own_freq) and float(own_freq) > 0:
                local_ctx = float(own_freq)
            elif not own_found and ctx_freq is None:
                for key in ("frequencies_hz", "frequency_list_hz"):
                    val = _get_norm(node, key)
                    if isinstance(val, list) and len(val) == 1 and _is_finite_number(val[0]) and float(val[0]) > 0:
                        local_ctx = float(val[0])
                        break
            rac_found, _rac_val, _ = _lookup_scaled(node, _RAC_KEYS)
            if rac_found:
                chain = ancestors + [node]
                raw_points.append(
                    {
                        "node": node,
                        "chain": chain,
                        "path": "/".join(path) if path else "(root)",
                        "ctx_freq": local_ctx,
                    }
                )
            for key, value in node.items():
                nk = _norm_key(key)
                if nk in _POINT_SKIP_TOKENS:
                    continue
                if isinstance(value, (dict, list)):
                    visit(value, path + (nk,), ancestors + [node], local_ctx)
        elif isinstance(node, list):
            for idx, value in enumerate(node):
                if isinstance(value, (dict, list)):
                    visit(value, path + (f"#{idx}",), ancestors, ctx_freq)

    visit(doc, (), [], None)
    return raw_points


def _coupon_signature(chain: list[dict[str, Any]]) -> str | None:
    """Stable geometry/material/excitation signature for cross-file grouping."""
    for node in reversed(chain):
        if not isinstance(node, dict):
            continue
        model = _get_norm(node, "model")
        cfg = _get_norm(model, "config") if isinstance(model, dict) else None
        if not isinstance(cfg, dict):
            cfg = _get_norm(node, "config") if isinstance(_get_norm(node, "config"), dict) else None
        if not isinstance(cfg, dict) or not cfg:
            continue
        cleaned: dict[str, Any] = {}
        for k, v in cfg.items():
            nk = _norm_key(k)
            if any(tok in nk for tok in _VOLATILE_CONFIG_TOKENS):
                continue
            if isinstance(v, (dict, list)):
                if len(json.dumps(_json_safe(v), sort_keys=True, default=str)) > 600:
                    continue
            cleaned[nk] = v
        if cleaned:
            return json.dumps(cleaned, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str)
    return None


def _raw_entries(raw: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    entries: list[dict[str, Any]] = []
    sd_files: list[dict[str, Any]] = []
    if not isinstance(raw, dict):
        return entries, sd_files
    raw_sd = raw.get("sd_files")
    if isinstance(raw_sd, list):
        for item in raw_sd:
            if not isinstance(item, dict):
                continue
            sd_files.append(item)
            rel = item.get("relative_path") or item.get("path") or item.get("name")
            file_entries = item.get("entries")
            if isinstance(file_entries, list):
                for e in file_entries:
                    if isinstance(e, dict):
                        entries.append(
                            {
                                "frequency_hz": e.get("frequency_hz"),
                                "solid_loss_w": e.get("solid_loss_w", e.get("raw_solid_loss_w")),
                                "source": rel,
                                "kind": "sd_entry",
                            }
                        )
    raw_points = raw.get("raw_points")
    if isinstance(raw_points, list):
        for p in raw_points:
            if isinstance(p, dict):
                entries.append(
                    {
                        "frequency_hz": p.get("frequency_hz"),
                        "solid_loss_w": p.get("solid_loss_w", p.get("raw_solid_loss_w")),
                        "sources": p.get("sources") or p.get("source"),
                        "consistent": p.get("consistent"),
                        "kind": "raw_point",
                    }
                )
    return entries, sd_files


# ---------------------------------------------------------------------------
# Evaluation of an individual point against resolved evidence
# ---------------------------------------------------------------------------


def _normal_completion_found(ev: dict[str, Any]) -> tuple[bool, str | None]:
    for entry in ev["aedt_messages"]:
        if "normal completion of simulation" in str(entry["value"]).lower():
            return True, "aedt_messages"
    for entry in ev["profile_entries"]:
        item = entry["value"]
        vals = " ".join(str(v).lower() for v in item.values() if isinstance(v, str))
        if "normal completion" in vals:
            return True, "profile_entries"
    return False, None


def _passes_count(ev: dict[str, Any]) -> int | None:
    counts: list[int] = []
    for entry in ev["adaptive_passes"]:
        val = entry["value"]
        if isinstance(val, list):
            counts.append(len(val))
        elif _is_finite_number(val):
            counts.append(int(val))
    for entry in ev["pass_counts"]:
        if _is_finite_number(entry["value"]):
            counts.append(int(entry["value"]))
    return max(counts) if counts else None


def _convergence_text_ok(text: str) -> bool:
    low = text.lower()
    if "adaptive passes converged" in low:
        return True
    m_target = re.search(r"target\s*:\s*\(([^)]*)\)", low)
    m_current = re.search(r"current\s*:\s*\(([^)]*)\)", low)
    if m_target and m_current:
        try:
            targets = [float(x) for x in re.split(r"[,\s]+", m_target.group(1).strip()) if x]
            currents = [float(x) for x in re.split(r"[,\s]+", m_current.group(1).strip()) if x]
        except ValueError:
            return False
        if targets and len(targets) == len(currents):
            return all(c <= t + 1e-12 for c, t in zip(currents, targets))
    return False


def _norm_src(value: Any) -> str:
    return str(value).replace("\\", "/").strip().lower()


def _entry_source_list(entry: dict[str, Any]) -> list[str]:
    out: list[str] = []
    src = entry.get("sources") or entry.get("source")
    if isinstance(src, str) and src.strip():
        out.append(_norm_src(src))
    elif isinstance(src, list):
        for item in src:
            if isinstance(item, str) and item.strip():
                out.append(_norm_src(item))
    return out


def _source_matches(entry: dict[str, Any], point_source_norms: list[str]) -> bool:
    if not point_source_norms:
        return True
    entry_srcs = _entry_source_list(entry)
    for a in point_source_norms:
        for b in entry_srcs:
            if a.endswith(b) or b.endswith(a) or Path(a).name == Path(b).name:
                return True
    return False


def _postcheck_passed(ev: dict[str, Any], name: str) -> bool | None:
    pc = ev.get("postchecks")
    if not isinstance(pc, dict):
        return None
    payload = pc.get("value") if isinstance(pc.get("value"), dict) else None
    if not isinstance(payload, dict):
        return None
    item = payload.get(name)
    if not isinstance(item, dict):
        love = {_norm_key(k): v for k, v in payload.items()}
        item = love.get(name)
    if not isinstance(item, dict):
        return None
    val = item.get("passed", item.get("ok", item.get("pass")))
    return val if isinstance(val, bool) else None


def _formula_is_peak_factor2(text: str) -> bool:
    low = re.sub(r"\s+", "", text.lower())
    if "rms" in low and "peak" not in low:
        return False
    if "2*p" in low or "2·p" in low or "2×p" in low or "2xp" in low or "2*p_solid" in low:
        return True
    return False


def _evaluate_point(
    index: int,
    raw: dict[str, Any],
    ev: dict[str, Any],
    thresholds: dict[str, Any],
) -> dict[str, Any]:
    node = raw["node"]
    issues: dict[str, list[str]] = {}

    def add(cat: str, msg: str) -> None:
        issues.setdefault(cat, []).append(msg)

    # ---- frequency / R_ac / loss / amplitude normalization ----
    f_found, f_val, _fk = _lookup_scaled(node, _FREQ_KEYS)
    frequency = f_val if f_found else raw.get("ctx_freq")
    r_found, r_val, _rk = _lookup_scaled(node, _RAC_KEYS)
    r_ac = r_val if r_found else None
    l_found, l_val, _lk = _lookup_scaled(node, _LOSS_KEYS)
    raw_loss = l_val if l_found else None

    # excitation amplitude
    a_found, a_val, _ak = _lookup_scaled(node, _AMP_KEYS)
    amplitude: float | None = None
    amplitude_conflict: list[float] = []
    if a_found and not _is_finite_number(a_val):
        add("amplitude_convention_peak", f"excitation amplitude {a_val!r} is not a finite number")
    elif a_found and float(a_val) <= 0:
        add("amplitude_convention_peak", f"excitation amplitude {a_val!r} must be > 0")
    elif a_found:
        amplitude = float(a_val)
    else:
        vals = [float(e["value"]) for e in ev["amplitudes"] if _is_finite_number(e["value"]) and float(e["value"]) > 0]
        distinct = sorted({round(v, 12) for v in vals})
        if len(distinct) == 1:
            amplitude = distinct[0]
        elif len(distinct) > 1:
            amplitude_conflict = distinct
            amplitude = distinct[0]
            add("amplitude_convention_peak", f"conflicting excitation amplitude values recorded in scope: {distinct}")

    # mesh elements (own point field first, then scope mesh statistics)
    own_me_val, own_me_key = _own_mesh_elements(node)
    scope_me_ints: list[int] = []
    scope_me_issues: list[str] = []
    if ev["mesh_elements"]:
        raw_vals = [e["value"] for e in ev["mesh_elements"]]
        for v in raw_vals:
            iv = _as_positive_int(v)
            if iv is None:
                scope_me_issues.append(f"mesh element statistic {v!r} is not a positive integer")
            else:
                scope_me_ints.append(iv)
        distinct_me = sorted(set(scope_me_ints))
        if len(distinct_me) > 1:
            scope_me_issues.append(f"conflicting total mesh element counts within scope: {distinct_me}")
        for text_entry in ev["mesh_stats_texts"]:
            m = re.search(r"total\s+number\s+of\s+mesh\s+elements\s*:\s*(\d+)", text_entry["value"], re.I)
            if m and distinct_me and len(distinct_me) == 1 and int(m.group(1)) != distinct_me[0]:
                scope_me_issues.append(
                    f"mesh statistics text total {int(m.group(1))} != numeric total_mesh_elements {distinct_me[0]}"
                )
    else:
        scope_me_issues.append("mesh statistics total element count missing")
    mesh_elements: int | None = None
    if own_me_val is not None:
        iv = _as_positive_int(own_me_val)
        if iv is None:
            add("mesh_statistics", f"point mesh element count {own_me_key}={own_me_val!r} is not a positive integer")
        else:
            mesh_elements = iv
    if mesh_elements is None:
        distinct_scope = sorted(set(scope_me_ints))
        if len(distinct_scope) == 1 and not scope_me_issues:
            mesh_elements = distinct_scope[0]
        elif len(distinct_scope) == 1 and own_me_val is None:
            mesh_elements = distinct_scope[0]

    # mesh max length
    own_ml_val, own_ml_key = _own_mesh_max_length(node)
    mesh_max_length: float | None = None
    if own_ml_val is not None:
        if _is_finite_number(own_ml_val) and float(own_ml_val) > 0:
            mesh_max_length = float(own_ml_val)
        else:
            add("mesh_statistics", f"point mesh max length {own_ml_key}={own_ml_val!r} is not a positive finite number")
    elif ev["mesh_max_lengths"]:
        vals = sorted({round(float(e["value"]), 12) for e in ev["mesh_max_lengths"] if _is_finite_number(e["value"])})
        if len(vals) == 1:
            mesh_max_length = vals[0]

    mesh_label = None
    for key in ("mesh_level", "mesh_level_id", "mesh_name", "case_id", "case_name", "run_id", "label"):
        val = _get_norm(node, key)
        if isinstance(val, str) and val.strip():
            mesh_label = val.strip()
            break

    # raw SolidLoss fallback: if the result row does not repeat the loss, use
    # the recorded raw .sd/raw point value at the same frequency.
    raw_payload = ev["raw_extraction"]["value"] if isinstance(ev.get("raw_extraction"), dict) else None
    raw_entries, sd_files = _raw_entries(raw_payload)
    loss_from_raw = False
    if not l_found and _is_finite_number(frequency):
        matching_raw = [
            e for e in raw_entries
            if _freq_close(e.get("frequency_hz"), frequency) and _is_finite_number(e.get("solid_loss_w"))
        ]
        if len(matching_raw) == 1:
            raw_loss = float(matching_raw[0]["solid_loss_w"])
            loss_from_raw = True

    sources = _own_sources(node)

    # ---- numeric checks ----
    if not _is_finite_number(frequency) or float(frequency) <= 0:
        add("numeric_values", f"frequency_hz={frequency!r} is missing/non-numeric/non-finite/non-positive")
    if l_found or loss_from_raw:
        if not _is_finite_number(raw_loss):
            add("numeric_values", f"raw SolidLoss={raw_loss!r} is not a finite number")
        elif float(raw_loss) <= 0:
            add("numeric_values", f"raw SolidLoss={raw_loss!r} must be > 0")
    if not r_found:
        add("r_ac_finite_positive", "R_ac value missing")
    elif not _is_finite_number(r_ac):
        add("r_ac_finite_positive", f"R_ac={r_ac!r} is not numeric/finite")
    elif float(r_ac) <= 0:
        add("r_ac_finite_positive", f"R_ac={r_ac!r} must be > 0 (finite positive required)")

    # ---- solve evidence ----
    if not ev["analyze_returned"]:
        add("solve_evidence", "solve.analyze_returned evidence missing")
    else:
        vals = [e["value"] for e in ev["analyze_returned"]]
        if not all(v is True for v in vals):
            add("solve_evidence", f"analyze_returned is not True for all recorded entries: {vals[:4]}")
    if not ev["is_solved"]:
        add("solve_evidence", "solve.is_solved evidence missing")
    else:
        vals = [e["value"] for e in ev["is_solved"]]
        if not all(v is True for v in vals):
            add("solve_evidence", f"is_solved is not True for all recorded entries: {vals[:4]}")
    if ev["solve_completed"]:
        vals = [e["value"] for e in ev["solve_completed"]]
        if not all(v is True for v in vals):
            add("solve_evidence", f"solve_completed is not True: {vals[:4]}")
    if ev["analyze_called"]:
        vals = [e["value"] for e in ev["analyze_called"]]
        if not all(v is True for v in vals):
            add("solve_evidence", f"analyze_called is not True: {vals[:4]}")

    # ---- normal completion ----
    normal_found, normal_source = _normal_completion_found(ev)
    if not normal_found:
        add(
            "normal_completion",
            "Normal completion evidence missing (no 'Normal completion of simulation' in AEDT messages and no Normal Completion profile entry)",
        )
    error_tokens = ("[error]", "simulation completed with execution error", "engine detected error")
    for entry in ev["aedt_messages"]:
        low = str(entry["value"]).lower()
        if any(tok in low for tok in error_tokens):
            add("normal_completion", f"AEDT message contains solver error text: {str(entry['value'])[:160]!r}")
    for cat, label in (("messages_error", "messages_error"), ("profile_errors", "profile_error"), ("runner_errors", "runner_error")):
        for entry in ev[cat]:
            if _nonempty(entry["value"]):
                add("normal_completion", f"{label} is set: {str(entry['value'])[:160]!r}")
    if _postcheck_passed(ev, "normal_completion_message") is False:
        add("normal_completion", "recorded postcheck normal_completion_message did not pass")
    pc = ev.get("postchecks")
    if isinstance(pc, dict) and isinstance(pc.get("value"), dict):
        ncm = pc["value"].get("normal_completion_message")
        if isinstance(ncm, dict):
            if ncm.get("normal_completion_found") is False:
                add("normal_completion", "postcheck records normal_completion_found=false")
            emc = ncm.get("error_message_count")
            if _is_finite_number(emc) and float(emc) > 0:
                add("normal_completion", f"postcheck records error_message_count={emc}")

    # ---- adaptive convergence ----
    pass_count = _passes_count(ev)
    if pass_count is None or pass_count < 1:
        add("adaptive_convergence", "adaptive passes evidence missing or empty")
    for entry in ev["warning_flags"]:
        if entry["value"] is True:
            add("adaptive_convergence", f"non-convergence warning flag set: {entry['path']}=true")
    for entry in ev["convergence_texts"]:
        low = entry["value"].lower()
        if "did not converge" in low or "not converged" in low or "unconverged" in low:
            add("adaptive_convergence", f"convergence text reports non-convergence ({entry['path']})")
    footnote_true = any(e["value"] is True for e in ev["profile_footnote"])
    footnote_false = any(e["value"] is False for e in ev["profile_footnote"])
    text_ok = any(_convergence_text_ok(e["value"]) for e in ev["convergence_texts"])
    postcheck_conv = _postcheck_passed(ev, "adaptive_mesh_converged")
    if postcheck_conv is False:
        add("adaptive_convergence", "recorded postcheck adaptive_mesh_converged did not pass")
    corroborated = bool(footnote_true or text_ok or postcheck_conv is True)
    if not corroborated:
        extra = " (profile_converged_footnote is false)" if footnote_false else ""
        add(
            "adaptive_convergence",
            "adaptive convergence corroboration missing (profile_converged_footnote / convergence text / adaptive postcheck)" + extra,
        )

    # ---- mesh statistics ----
    for msg in scope_me_issues:
        add("mesh_statistics", msg)
    if mesh_elements is None:
        add("mesh_statistics", "no positive total mesh element count resolved for this point")
    if not raw_payload:
        pass  # raw_sd_source reports the missing raw extraction block

    # ---- raw .sd provenance ----
    raw_ok = True
    if not raw_payload:
        add("raw_sd_source", "raw .sd SolidLoss extraction evidence missing (raw_extraction)")
        raw_ok = False
    else:
        auth_texts: list[str] = []
        for key in ("authoritative_source", "source", "units", "loss_units", "unit"):
            val = raw_payload.get(key)
            if isinstance(val, str) and val.strip():
                auth_texts.append(val)
        auth_text = " | ".join(auth_texts)
        low_auth = auth_text.lower()
        if not auth_texts:
            add("raw_sd_source", "raw authoritative source/units record missing")
            raw_ok = False
        else:
            if ".sd" not in low_auth:
                add("raw_sd_source", f"raw authoritative source does not record .sd origin: {auth_text[:160]!r}")
                raw_ok = False
            if not any(tok in low_auth for tok in ("solidloss", "solid_loss", "solid loss", "sl(")):
                add("raw_sd_source", f"raw authoritative source does not name SolidLoss: {auth_text[:160]!r}")
                raw_ok = False
            has_watt = bool(re.search(r"watt|<w>|\bwatts\b|\bsi\b", low_auth))
            mentions_mw = bool(re.search(r"milliwatt|\bmw\b", low_auth))
            if mentions_mw:
                add("raw_sd_source", f"raw source declares mW/milliwatt units instead of SI watts: {auth_text[:160]!r}")
                raw_ok = False
            elif not has_watt:
                add("raw_sd_source", f"raw authoritative source does not record SI watt units: {auth_text[:160]!r}")
                raw_ok = False
        if raw_payload.get("results_root_exists") is False:
            add("raw_sd_source", "raw_extraction.results_root_exists=false")
            raw_ok = False
        if not sd_files:
            add("raw_sd_source", "raw .sd file provenance missing (raw_extraction.sd_files empty or absent)")
            raw_ok = False
        else:
            sd_paths: list[str] = []
            for item in sd_files:
                rel = item.get("relative_path") or item.get("path") or item.get("name")
                if not isinstance(rel, str) or ".sd" not in rel.lower():
                    add("raw_sd_source", f"sd_files entry is not a .sd path: {rel!r}")
                    raw_ok = False
                    continue
                sd_paths.append(rel.replace("\\", "/").lower())
                sha = item.get("sha256")
                if not (isinstance(sha, str) and re.fullmatch(r"[0-9a-f]{64}", sha)):
                    add("raw_sd_source", f"sd_files entry {rel!r} missing valid SHA-256")
                    raw_ok = False
                size = item.get("size_bytes")
                if size is not None and (not _is_finite_number(size) or float(size) <= 0):
                    add("raw_sd_source", f"sd_files entry {rel!r} has invalid size_bytes={size!r}")
                    raw_ok = False
            if sources and sd_paths:
                for src in sources:
                    s = src.replace("\\", "/").lower()
                    if not any(p.endswith(s) or s.endswith(p) or Path(p).name == Path(s).name for p in sd_paths):
                        add("raw_sd_source", f"result source {src!r} is not listed in raw_extraction.sd_files")
                        raw_ok = False
        raw_values = [
            e for e in raw_entries
            if _is_finite_number(e.get("solid_loss_w")) and float(e["solid_loss_w"]) > 0
        ]
        if not raw_entries:
            add("raw_sd_source", "no raw SolidLoss entries (raw_points / sd_files entries) in raw_extraction")
            raw_ok = False
        elif not raw_values:
            add("raw_sd_source", "raw SolidLoss entries contain no positive finite value")
            raw_ok = False
        for e in raw_entries:
            if e.get("kind") == "raw_point" and e.get("consistent") is False:
                add("raw_sd_source", "raw_points entry records consistent=false")
                raw_ok = False
        cross = raw_payload.get("pyaedt_vs_raw_unit_crosscheck")
        if isinstance(cross, dict) and cross.get("available") is True:
            ratio = cross.get("raw_over_pyaedt_ratio")
            consistent = cross.get("consistent")
            if consistent is False or (_is_finite_number(ratio) and abs(float(ratio) - 1.0) > 0.02):
                add(
                    "raw_sd_source",
                    f"PyAEDT vs raw .sd unit crosscheck inconsistent (ratio={ratio!r}, consistent={consistent!r}; possible mW/W mismatch)",
                )
                raw_ok = False

    # ---- raw loss consistency at this frequency ----
    best_raw_rel: float | None = None
    if not l_found and not loss_from_raw:
        add("raw_loss_consistency", "raw_solid_loss_w missing on result point and no raw .sd value at its frequency")
    elif not _is_finite_number(raw_loss) or float(raw_loss) <= 0:
        add("raw_loss_consistency", f"raw SolidLoss {raw_loss!r} is not finite and positive")
    elif _is_finite_number(frequency):
        freq_matches = [
            e for e in raw_entries
            if _freq_close(e.get("frequency_hz"), frequency) and _is_finite_number(e.get("solid_loss_w"))
        ]
        point_src_norms = [_norm_src(s) for s in sources if isinstance(s, str) and s.strip()]
        matches = freq_matches
        source_mismatch = False
        if freq_matches and point_src_norms:
            src_matches = [e for e in freq_matches if _source_matches(e, point_src_norms)]
            if src_matches:
                matches = src_matches
            else:
                source_mismatch = True
                matches = []
                add(
                    "raw_loss_consistency",
                    f"no raw SolidLoss entry at {float(frequency):g} Hz matches result source {sources[:2]}",
                )
        if not matches and not source_mismatch:
            add("raw_loss_consistency", f"no raw .sd SolidLoss entry recorded at frequency {float(frequency):g} Hz")
        elif matches:
            raw_vals = [float(e["solid_loss_w"]) for e in matches]
            if len(raw_vals) > 1 and _rel_diff(max(raw_vals), min(raw_vals)) > RAW_LOSS_REL_TOL:
                add("raw_loss_consistency", f"conflicting raw .sd SolidLoss values at {float(frequency):g} Hz: {raw_vals[:4]}")
            else:
                loss_f = float(raw_loss)
                rels = [_rel_diff(loss_f, rv) for rv in raw_vals if rv > 0]
                best_raw_rel = min(rels) if rels else None
                if best_raw_rel is None or best_raw_rel > RAW_LOSS_REL_TOL:
                    add(
                        "raw_loss_consistency",
                        f"raw_solid_loss_w={loss_f:.9g} does not match raw .sd SolidLoss {raw_vals[:3]} at {float(frequency):g} Hz "
                        f"(best relative diff {best_raw_rel:.3g} > {RAW_LOSS_REL_TOL})",
                    )
    else:
        add("raw_loss_consistency", "frequency missing/invalid; cannot match raw .sd SolidLoss")

    # ---- amplitude / peak convention ----
    conv_strings = [e["value"] for e in ev["conventions"]]
    formula_strings = [e["value"] for e in ev["formulas"]]
    peak_any = any("peak" in s.lower() for s in conv_strings)
    rms_only = [s for s in conv_strings if "rms" in s.lower() and "peak" not in s.lower()]
    if rms_only:
        add("amplitude_convention_peak", f"RMS-only amplitude convention declared ({rms_only[:2]}); peak phasor convention required")
    elif not peak_any:
        add("amplitude_convention_peak", "peak amplitude convention not declared (applied_amplitude_convention/amplitude_convention)")
    if formula_strings and not any(_formula_is_peak_factor2(s) for s in formula_strings):
        add(
            "amplitude_convention_peak",
            f"R_ac formula/loss convention does not record R_ac = 2*P_solid/I_peak^2 (peak factor 2): {formula_strings[:2]}",
        )
    if amplitude is None and not amplitude_conflict:
        add("amplitude_convention_peak", "excitation amplitude (A) missing or not finite positive")

    # ---- R_ac arithmetic consistency ----
    rac_arith_rel: float | None = None
    if _is_finite_number(r_ac) and float(r_ac) > 0 and _is_finite_number(raw_loss) and float(raw_loss) > 0 and amplitude is not None and amplitude > 0:
        expected = 2.0 * float(raw_loss) / (amplitude * amplitude)
        rac_arith_rel = _rel_diff(float(r_ac), expected)
        if rac_arith_rel > RAC_LOSS_REL_TOL:
            add(
                "r_ac_peak_arithmetic",
                f"R_ac={float(r_ac):.9g} != 2*SolidLoss/I_peak^2={expected:.9g} "
                f"(relative diff {rac_arith_rel:.3g} > {RAC_LOSS_REL_TOL})",
            )

    # ---- postchecks recorded as failed ----
    if isinstance(pc, dict) and isinstance(pc.get("value"), dict):
        for name, item in pc["value"].items():
            if isinstance(item, dict) and item.get("required") is True and item.get("passed") is False:
                add("postchecks_consistent", f"required postcheck {name!r} passed=false")
    for entry in ev["failed_postchecks"]:
        if isinstance(entry["value"], list) and entry["value"]:
            add("postchecks_consistent", f"failed_postchecks non-empty: {entry['value']}")

    core_issues = {cat: msgs for cat, msgs in issues.items() if cat in _POINT_CORE_CATEGORIES}
    core_ok = not core_issues
    return {
        "index": index,
        "path": raw["path"],
        "frequency_hz": frequency,
        "r_ac_ohm": r_ac,
        "raw_solid_loss_w": raw_loss,
        "amplitude_a": amplitude,
        "mesh_elements": mesh_elements,
        "mesh_max_length_m": mesh_max_length,
        "mesh_label": mesh_label,
        "sources": sources,
        "issues": issues,
        "core_ok": core_ok,
        "best_raw_rel": best_raw_rel,
        "rac_arith_rel": rac_arith_rel,
        "conventions": conv_strings,
        "normal_completion_source": normal_source,
        "pass_count": pass_count,
        "loss_from_raw": loss_from_raw,
        "scope_mesh_values": sorted(set(scope_me_ints)),
    }


_POINT_CORE_CATEGORIES = (
    "numeric_values",
    "r_ac_finite_positive",
    "solve_evidence",
    "normal_completion",
    "adaptive_convergence",
    "mesh_statistics",
    "raw_sd_source",
    "raw_loss_consistency",
    "amplitude_convention_peak",
    "r_ac_peak_arithmetic",
)


# ---------------------------------------------------------------------------
# Coverage evaluation (frequencies + mesh convergence)
# ---------------------------------------------------------------------------


def _valid_coverage_points(points: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for p in points:
        if _is_finite_number(p.get("frequency_hz")) and float(p["frequency_hz"]) > 0 and _is_finite_number(p.get("r_ac_ohm")) and float(p["r_ac_ohm"]) > 0:
            out.append(p)
    return out


def _mesh_identity(p: dict[str, Any]) -> tuple[str, Any]:
    me = p.get("mesh_elements")
    if _is_finite_number(me) and float(me) > 0:
        return ("elements", int(round(float(me))))
    ml = p.get("mesh_max_length_m")
    if _is_finite_number(ml) and float(ml) > 0:
        return ("max_length_m", round(float(ml), 12))
    label = p.get("mesh_label")
    if isinstance(label, str) and label.strip():
        return ("label", label.strip())
    return ("unspecified", "")


def _mesh_sort_key(key: tuple[str, Any]) -> tuple:
    kind, value = key
    if kind == "elements":
        return (0, 0, value)
    if kind == "max_length_m":
        return (1, -value, 0)  # larger max element length = coarser -> first
    if kind == "label":
        return (2, 0, str(value))
    return (3, 0, str(value))


def evaluate_frequency_coverage(points: list[dict[str, Any]], required_freqs_hz: tuple[float, ...]) -> tuple[dict[str, Any], dict[str, Any]]:
    valid = _valid_coverage_points(points)
    freqs = sorted({round(float(p["frequency_hz"]), 6) for p in valid})
    missing = []
    present = {}
    for req in required_freqs_hz:
        found = any(_freq_close(f, req) for f in freqs)
        present[f"{req:g}"] = found
        if not found:
            missing.append(float(req))
    observed = bool(freqs)
    if not observed:
        status = "UNVERIFIED"
        reason = "no finite positive frequency/R_ac result points"
    elif missing:
        status = "UNVERIFIED"
        reason = (
            f"missing required frequency point(s) {missing} Hz for multi-frequency validation "
            f"(observed: {freqs} Hz; required: {list(required_freqs_hz)} Hz)"
        )
    else:
        status = "PASS"
        reason = None
    coverage = {
        "frequencies_hz": freqs,
        "required_frequencies_hz": [float(f) for f in required_freqs_hz],
        "present_frequencies": present,
        "missing_frequencies_hz": missing,
        "multi_frequency_verified": status == "PASS",
        "status": status,
        "reason": reason,
    }
    observed_payload = {
        "frequencies_hz": freqs,
        "required_frequencies_hz": [float(f) for f in required_freqs_hz],
        "present": present,
        "missing_frequencies_hz": missing,
        "multi_frequency_verified": status == "PASS",
    }
    if reason:
        observed_payload = {"reason": reason, **observed_payload}
    check = _check(
        "frequency_coverage",
        status,
        observed_payload,
        f"result points at all required frequencies {list(required_freqs_hz)} Hz (+/- {FREQ_MATCH_REL_TOL:g} relative)",
        required=True,
    )
    return coverage, check


def evaluate_mesh_convergence(points: list[dict[str, Any]], mesh_tolerance: float) -> tuple[dict[str, Any], dict[str, Any]]:
    valid = _valid_coverage_points(points)
    levels: dict[tuple[str, Any], list[dict[str, Any]]] = {}
    for p in valid:
        levels.setdefault(_mesh_identity(p), []).append(p)
    ordered_keys = sorted(levels.keys(), key=_mesh_sort_key)
    level_summaries = []
    for key in ordered_keys:
        pts = levels[key]
        level_summaries.append(
            {
                "mesh_key": f"{key[0]}:{key[1]}",
                "mesh_elements": key[1] if key[0] == "elements" else None,
                "mesh_max_length_m": key[1] if key[0] == "max_length_m" else None,
                "mesh_label": key[1] if key[0] == "label" else None,
                "n_points": len(pts),
                "frequencies_hz": sorted({round(float(p["frequency_hz"]), 6) for p in pts}),
                "r_ac_ohm": [round(float(p["r_ac_ohm"]), 12) for p in pts],
            }
        )
    n_levels = len(levels)
    comparisons: list[dict[str, Any]] = []
    conflict_issues: list[str] = []
    max_rel: float | None = None
    if n_levels < 2:
        status = "UNVERIFIED"
        reason = (
            f"mesh convergence not verified: only {n_levels} distinct mesh level(s) "
            f"({[ls['mesh_key'] for ls in level_summaries]}); >=2 distinct mesh/refinement levels at a common frequency required"
        )
    else:
        # common frequency analysis across levels
        freq_maps: dict[Any, dict[tuple[str, Any], list[float]]] = {}
        for key in ordered_keys:
            for p in levels[key]:
                fkey = f"{float(p['frequency_hz']):.6g}"
                freq_maps.setdefault(fkey, {}).setdefault(key, []).append(float(p["r_ac_ohm"]))
        common_freqs = sorted(float(f) for f, mapping in freq_maps.items() if len(mapping) >= 2)
        if not common_freqs:
            status = "UNVERIFIED"
            reason = (
                "mesh levels share no common frequency; cannot evaluate R_ac relative change across mesh levels "
                f"(levels: {[ls['mesh_key'] for ls in level_summaries]})"
            )
        else:
            for fval in common_freqs:
                fkey = f"{fval:.6g}"
                mapping = freq_maps[fkey]
                keys_sorted = sorted(mapping.keys(), key=_mesh_sort_key)
                values: dict[tuple[str, Any], float] = {}
                for key in keys_sorted:
                    vals = mapping[key]
                    if len(vals) > 1 and _rel_diff(max(vals), min(vals)) > DUPLICATE_RAC_CONSISTENCY_TOL:
                        conflict_issues.append(
                            f"inconsistent duplicate R_ac values at {fval:g} Hz for mesh level {key[0]}:{key[1]}: {vals}"
                        )
                    values[key] = vals[0]
                for coarse_key, fine_key in zip(keys_sorted[:-1], keys_sorted[1:]):
                    coarse_r = values[coarse_key]
                    fine_r = values[fine_key]
                    rel = abs(fine_r - coarse_r) / abs(coarse_r) if coarse_r else math.inf
                    comparisons.append(
                        {
                            "frequency_hz": fval,
                            "coarse_mesh": f"{coarse_key[0]}:{coarse_key[1]}",
                            "fine_mesh": f"{fine_key[0]}:{fine_key[1]}",
                            "coarse_r_ac_ohm": round(coarse_r, 12),
                            "fine_r_ac_ohm": round(fine_r, 12),
                            "relative_change": round(rel, 8),
                            "signed_relative_change": round((fine_r - coarse_r) / coarse_r, 8) if coarse_r else None,
                        }
                    )
                    if max_rel is None or rel > max_rel:
                        max_rel = rel
            if conflict_issues:
                status = "FAIL"
                reason = "; ".join(conflict_issues[:4])
            elif max_rel is not None and max_rel <= mesh_tolerance:
                status = "PASS"
                reason = None
            else:
                status = "FAIL"
                reason = f"R_ac relative change {max_rel:.6g} exceeds mesh tolerance {mesh_tolerance:.6g}"

    coverage = {
        "n_distinct_mesh_levels": n_levels,
        "mesh_levels": level_summaries,
        "mesh_tolerance": float(mesh_tolerance),
        "comparisons": comparisons,
        "relative_change_formula": "abs(R_ac_fine - R_ac_coarse) / R_ac_coarse",
        "max_relative_change": round(max_rel, 8) if max_rel is not None else None,
        "mesh_convergence_verified": status == "PASS",
        "status": status,
        "reason": reason,
    }
    observed_payload: dict[str, Any] = {
        "n_distinct_mesh_levels": n_levels,
        "mesh_levels": level_summaries,
        "mesh_tolerance": float(mesh_tolerance),
        "comparisons": comparisons,
        "max_relative_change": round(max_rel, 8) if max_rel is not None else None,
        "mesh_convergence_verified": status == "PASS",
    }
    if reason:
        observed_payload = {"reason": reason, **observed_payload}
    check = _check(
        "mesh_convergence",
        status,
        observed_payload,
        f">=2 distinct mesh levels at a common frequency with |R_ac_fine - R_ac_coarse| / R_ac_coarse <= {mesh_tolerance:g}",
        required=True,
    )
    return coverage, check


# ---------------------------------------------------------------------------
# Claims, statuses, doc-level scans
# ---------------------------------------------------------------------------


def _walk_claims(node: Any, path: tuple[str, ...] = ()):
    if isinstance(node, dict):
        for key, value in node.items():
            nk = _norm_key(key)
            if nk in _CLAIM_SKIP_KEYS:
                continue
            npath = path + (nk,)
            yield npath, nk, value, node
            if isinstance(value, (dict, list)):
                yield from _walk_claims(value, npath)
    elif isinstance(node, list):
        for idx, value in enumerate(node):
            if isinstance(value, (dict, list)):
                yield from _walk_claims(value, path + (f"#{idx}",))


def _scan_claims(doc: dict[str, Any]) -> list[dict[str, Any]]:
    claims: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()

    def add_claim(path: tuple[str, ...], kind: str, detail: str) -> None:
        pstr = "/".join(path)
        if (pstr, kind) in seen:
            return
        seen.add((pstr, kind))
        claims.append({"path": pstr, "kind": kind, "detail": detail})

    for path, nk, value, _parent in _walk_claims(doc):
        low_path = "/".join(path).lower()
        if isinstance(value, bool) and value is True:
            if nk in _CLAIM_BOOL_KEYS:
                add_claim(path, "full", f"{nk}=true")
            elif nk in _MESH_CLAIM_BOOL_KEYS:
                add_claim(path, "mesh", f"{nk}=true")
            elif nk in _FREQ_CLAIM_BOOL_KEYS:
                add_claim(path, "freq", f"{nk}=true")
            elif nk in {"verified", "verified_live", "is_verified"}:
                # e.g. {"mesh_convergence": {"verified": true}} handled by path context below
                if "freq" in low_path:
                    add_claim(path, "freq", f"{nk}=true")
                elif "mesh" in low_path:
                    add_claim(path, "mesh", f"{nk}=true")
        if isinstance(value, str) and (nk in _STATUS_KEYS or nk.endswith("_status")):
            if nk in {"hardware_release_status", "release_status"}:
                continue
            if _claims_verified_text(value):
                if "mesh" in low_path and "freq" not in low_path and nk != "status":
                    add_claim(path, "mesh", f"{nk}={value!r}")
                elif "freq" in low_path and nk != "status":
                    add_claim(path, "freq", f"{nk}={value!r}")
                else:
                    add_claim(path, "full", f"{nk}={value!r}")
    return claims


def _scan_declared_failures(doc: dict[str, Any]) -> tuple[list[str], list[str]]:
    failures: list[str] = []
    timed_out_paths: list[str] = []
    for path, nk, value, _parent in _walk_claims(doc):
        pstr = "/".join(path)
        if nk == "timed_out" and value is True:
            timed_out_paths.append(pstr)
        if isinstance(value, str) and (nk in _STATUS_KEYS or nk.endswith("_status")):
            if nk in {"hardware_release_status", "release_status"}:
                continue
            compact = re.sub(r"[^A-Z0-9]+", "_", value.strip().upper()).strip("_")
            if any(tok in compact for tok in _FAILURE_STATUS_TOKENS):
                failures.append(f"{pstr}={value!r}")
    return failures, timed_out_paths


def _scan_hardware_status(doc: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for path, nk, value, _parent in _walk_claims(doc):
        if nk == "hardware_release_status":
            out.append({"path": "/".join(path), "value": value})
    return out


def _evaluate_case_statuses(doc: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any] | None]:
    cases = doc.get("cases")
    campaign_complete = doc.get("campaign_complete") if "campaign_complete" in doc else None
    if cases is None:
        return {}, None
    if not isinstance(cases, list):
        return {}, _check("campaign_cases_status", "FAIL", {"reason": "cases field is not a list"}, "cases list with SOLVED real solves", required=True)
    failed: list[str] = []
    incomplete: list[str] = []
    solved_cases: list[str] = []
    for idx, case in enumerate(cases):
        if not isinstance(case, dict):
            incomplete.append(f"cases[{idx}] is not an object")
            continue
        cid = str(case.get("case_id") or f"case_{idx}")
        st = case.get("case_status")
        required = case.get("required", True)
        solved = case.get("solved")
        if isinstance(st, str):
            st_up = st.strip().upper()
        else:
            st_up = None
        if st_up in {"FAILED", "TIMEOUT"}:
            failed.append(f"{cid}:{st_up}")
        elif st_up in {"NOT_RUN", "SKIPPED_BUDGET", "SKIPPED"}:
            if required is not False:
                incomplete.append(f"{cid}:{st_up}")
        elif st_up == "SOLVED":
            if solved is not True:
                failed.append(f"{cid}:case_status=SOLVED but solved={solved!r}")
            else:
                solved_cases.append(cid)
        elif st_up is None:
            if solved is False and required is not False:
                incomplete.append(f"{cid}:not solved")
        else:
            failed.append(f"{cid}:{st_up}")
    camp_incomplete = campaign_complete is False
    observed = {
        "cases_total": len(cases),
        "solved_cases": solved_cases,
        "failed_cases": failed,
        "incomplete_required_cases": incomplete,
        "campaign_complete": campaign_complete,
    }
    if failed:
        return observed, _check(
            "campaign_cases_status",
            "FAIL",
            {**observed, "reason": "one or more cases FAILED/TIMEOUT or inconsistent solved flag"},
            "all executed campaign cases SOLVED with solved=true and no failed/timed-out cases",
            required=True,
        )
    if incomplete or camp_incomplete:
        return observed, _check(
            "campaign_cases_status",
            "UNVERIFIED",
            {
                **observed,
                "reason": "campaign incomplete: required cases not executed/not solved or campaign_complete=false",
            },
            "all required campaign cases SOLVED (optional skipped cases allowed)",
            required=True,
        )
    return observed, _check(
        "campaign_cases_status",
        "PASS",
        observed,
        "all required campaign cases SOLVED (optional skipped cases allowed)",
        required=True,
    )


def _claim_consistency_check(
    claims: list[dict[str, Any]],
    base_status: str,
    freq_status: str,
    mesh_status: str,
) -> dict[str, Any]:
    unsupported: list[dict[str, Any]] = []
    for c in claims:
        kind = c["kind"]
        if kind == "full" and base_status != "VERIFIED":
            unsupported.append({**c, "reason": f"full-verification claim not supported by independently derived status {base_status}"})
        elif kind == "mesh" and mesh_status != "PASS":
            unsupported.append({**c, "reason": f"mesh-convergence claim not supported (mesh_convergence check is {mesh_status})"})
        elif kind == "freq" and freq_status != "PASS":
            unsupported.append({**c, "reason": f"multi-frequency claim not supported (frequency_coverage check is {freq_status})"})
    if unsupported:
        return _check(
            "claim_consistency",
            "FAIL",
            {
                "claims_verified": True,
                "claims": claims[:12],
                "unsupported_claims": unsupported[:8],
                "derived_status_without_claims": base_status,
            },
            "self-reported VERIFIED / verified_live / mesh-converged / multi-frequency claims must be supported by independently derived evidence",
            required=True,
        )
    return _check(
        "claim_consistency",
        "PASS",
        {"claims_verified_any": bool(claims), "claims": claims[:12], "derived_status_without_claims": base_status},
        "self-reported VERIFIED / verified_live / mesh-converged / multi-frequency claims must be supported by independently derived evidence",
        required=True,
    )


def _aggregate_point_public(p: dict[str, Any]) -> dict[str, Any]:
    return {
        "file": p.get("file"),
        "index": p["index"],
        "path": p["path"],
        "frequency_hz": _round_sig(p["frequency_hz"], 8) if _is_finite_number(p["frequency_hz"]) else p["frequency_hz"],
        "r_ac_ohm": _round_sig(p["r_ac_ohm"], 10),
        "mesh_elements": p.get("mesh_elements"),
        "mesh_max_length_m": _round_sig(p.get("mesh_max_length_m"), 8),
    }


def _point_public(p: dict[str, Any]) -> dict[str, Any]:
    out = {
        "index": p["index"],
        "path": p["path"],
        "frequency_hz": _round_sig(p["frequency_hz"], 8) if _is_finite_number(p["frequency_hz"]) else p["frequency_hz"],
        "r_ac_ohm": _round_sig(p["r_ac_ohm"], 10),
        "raw_solid_loss_w": _round_sig(p["raw_solid_loss_w"], 10),
        "amplitude_a": _round_sig(p["amplitude_a"], 8),
        "mesh_elements": p["mesh_elements"],
        "mesh_max_length_m": _round_sig(p["mesh_max_length_m"], 8),
        "mesh_label": p["mesh_label"],
        "core_checks_passed": bool(p["core_ok"]),
    }
    if p.get("issues"):
        out["issues"] = [
            f"{cat}: {msg}" for cat, msgs in p["issues"].items() for msg in msgs
        ][:12]
    return out


def _aggregate_point_issues(points: list[dict[str, Any]], category: str) -> list[str]:
    out: list[str] = []
    for p in points:
        for msg in p["issues"].get(category, []):
            out.append(f"point[{p['index']}] ({p['path']}): {msg}")
    # preserve order, drop duplicates
    return list(dict.fromkeys(out))


# ---------------------------------------------------------------------------
# Per-file validation
# ---------------------------------------------------------------------------


def _base_file_result(path: Path, raw_bytes: bytes, result_path: str | None = None) -> dict[str, Any]:
    return {
        "file": path.name,
        "path": result_path if result_path is not None else str(path),
        "sha256": _sha256_bytes(raw_bytes),
        "bytes": len(raw_bytes),
        "kind": "via_summary",
        "status": "FAILED",
        "declared_status": None,
        "coverage": None,
        "points": [],
        "checks": [],
        "missing_evidence": [],
        "errors": [],
        "problems": [],
    }


def _looks_auxiliary(doc: dict[str, Any], path: Path) -> tuple[str, str] | None:
    name = path.name.lower()
    keys = {_norm_key(k) for k in doc.keys()}
    schema = doc.get("schema_version")
    if isinstance(schema, str) and schema.startswith("maxwell_via_validation"):
        return "validator_output", "validator summary output, not an input"
    record_type = None
    for k, v in doc.items():
        if _norm_key(k) in {"record_type", "artifact_type", "record_kind"} and isinstance(v, str) and v.strip():
            record_type = v.strip().lower()
            break
    if record_type and any(tok in record_type for tok in ("manifest", "cleanup", "index", "catalog", "probe", "derived", "rollup", "summary", "supplement")):
        return "auxiliary_record", f"auxiliary record_type={record_type!r}, not a full via result summary"
    if any(tok in name for tok in ("manifest", "cleanup", "index")) and not ({"results", "cases"} & keys) and "solve" not in keys:
        return "auxiliary_manifest", "cleanup/manifest/index file, not a via result summary"
    has_solve_evidence = bool(
        keys & {"solve", "analyze_returned", "is_solved", "raw_extraction", "mesh_and_convergence", "postchecks"}
    )
    if not has_solve_evidence:
        # an index/rollup that only references other JSON files and embeds no own evidence
        references: list[str] = []

        def gather_refs(node: Any, depth: int = 0) -> None:
            if depth > 5:
                return
            if isinstance(node, dict):
                for k, v in node.items():
                    if isinstance(v, str) and v.lower().endswith(".json"):
                        references.append(v)
                    elif isinstance(v, (dict, list)):
                        gather_refs(v, depth + 1)
            elif isinstance(node, list):
                for item in node:
                    if isinstance(item, dict):
                        gather_refs(item, depth + 1)

        if "runs" in keys or "files" in keys or "children" in keys or "source_files" in keys:
            ref_payload = {k: v for k, v in doc.items() if _norm_key(k) in {"runs", "files", "children", "source_files", "references"}}
            gather_refs(ref_payload)
            if references:
                return "auxiliary_index", f"index/rollup referencing {len(references)} JSON file(s); no own solve evidence"
        if doc.get("derived") is True or ("summary" in name and not ({"results", "cases"} & keys)):
            return "auxiliary_derived", "derived summary without own solve/raw evidence"
    return None


def _validate_via_document(
    path: Path,
    raw_bytes: bytes,
    doc: dict[str, Any],
    *,
    mesh_tolerance: float,
    required_freqs_hz: tuple[float, ...],
    result_path: str | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    thresholds = {
        "mesh_tolerance": float(mesh_tolerance),
        "required_frequencies_hz": [float(f) for f in required_freqs_hz],
        "frequency_match_rel_tol": FREQ_MATCH_REL_TOL,
        "r_ac_loss_relative_tol": RAC_LOSS_REL_TOL,
        "raw_loss_relative_tol": RAW_LOSS_REL_TOL,
    }
    result = _base_file_result(path, raw_bytes, result_path)
    checks: list[dict[str, Any]] = result["checks"]
    result["kind"] = "via_summary"
    declared = doc.get("status")
    result["declared_status"] = declared if isinstance(declared, str) else None
    result["schema_version"] = doc.get("schema_version") if isinstance(doc.get("schema_version"), str) else None

    scope_cache: dict[int, dict[str, Any]] = {}
    raw_points = _extract_raw_points(doc)
    evaluated: list[dict[str, Any]] = []
    internal_points: list[dict[str, Any]] = []

    for idx, raw in enumerate(raw_points):
        ev = _resolve_evidence(raw["chain"], scope_cache)
        point = _evaluate_point(idx, raw, ev, thresholds)
        point["signature"] = _coupon_signature(raw["chain"])
        evaluated.append(point)
        internal_points.append(
            {
                "file": path.name,
                "index": idx,
                "path": point["path"],
                "frequency_hz": float(point["frequency_hz"]) if _is_finite_number(point["frequency_hz"]) else None,
                "r_ac_ohm": float(point["r_ac_ohm"]) if _is_finite_number(point["r_ac_ohm"]) else None,
                "mesh_elements": point["mesh_elements"],
                "mesh_max_length_m": point["mesh_max_length_m"],
                "mesh_label": point["mesh_label"],
                "core_ok": point["core_ok"],
                "signature": point["signature"],
            }
        )
        result["points"].append(_point_public(point))

    # ---- result points ----
    if not evaluated:
        checks.append(
            _check(
                "result_points",
                "FAIL",
                {"n_points": 0, "reason": "no R_ac result points found (no solve result or unrecognized schema)"},
                ">=1 result point with R_ac / frequency / raw loss / solve evidence",
                required=True,
            )
        )
    else:
        checks.append(
            _check(
                "result_points",
                "PASS",
                {"n_points": len(evaluated), "paths": [p["path"] for p in evaluated]},
                ">=1 result point with R_ac / frequency / raw loss / solve evidence",
                required=True,
            )
        )

    # ---- point-level evidence categories ----
    for cat in _POINT_CORE_CATEGORIES:
        if not evaluated:
            checks.append(
                _check(
                    cat,
                    "UNVERIFIED",
                    {"reason": "no result points to evaluate", "n_points": 0},
                    _category_threshold(cat, thresholds),
                    required=True,
                )
            )
            continue
        issues = _aggregate_point_issues(evaluated, cat)
        if issues:
            checks.append(
                _check(
                    cat,
                    "FAIL",
                    {"issues": issues[:12], "n_issues": len(issues)},
                    _category_threshold(cat, thresholds),
                    required=True,
                )
            )
        else:
            checks.append(
                _check(cat, "PASS", _category_pass_observed(cat, evaluated), _category_threshold(cat, thresholds), required=True)
            )

    # ---- postchecks consistency ----
    pc_issues = _aggregate_point_issues(evaluated, "postchecks_consistent")
    if pc_issues:
        checks.append(
            _check(
                "postchecks_consistent",
                "FAIL",
                {"issues": pc_issues[:12]},
                "no required postcheck passed=false and empty failed_postchecks when postchecks recorded",
                required=False,
            )
        )
    else:
        any_pc = any(isinstance(ev.get("postchecks"), dict) for ev in scope_cache.values())
        checks.append(
            _check(
                "postchecks_consistent",
                "PASS" if any_pc or not evaluated else "UNVERIFIED",
                {"postchecks_recorded": bool(any_pc)},
                "no required postcheck passed=false and empty failed_postchecks when postchecks recorded",
                required=False,
            )
        )

    # ---- campaign cases status (v015 campaign summary) ----
    case_obs, case_check = _evaluate_case_statuses(doc)
    if case_check is not None:
        checks.append(case_check)
        result["campaign_cases"] = case_obs

    # ---- hardware release status ----
    hw_entries = _scan_hardware_status(doc)
    if hw_entries:
        bad_hw = [e for e in hw_entries if not (isinstance(e["value"], str) and e["value"].strip().upper() == HARDWARE_RELEASE_STATUS)]
        if bad_hw:
            checks.append(
                _check(
                    "hardware_release_status",
                    "FAIL",
                    {"issues": [f"{e['path']}={e['value']!r}" for e in bad_hw[:6]], "expected": HARDWARE_RELEASE_STATUS},
                    f"hardware_release_status must be {HARDWARE_RELEASE_STATUS}",
                    required=True,
                )
            )
        else:
            checks.append(
                _check(
                    "hardware_release_status",
                    "PASS",
                    {"values": [e["value"] for e in hw_entries[:4]]},
                    f"hardware_release_status must be {HARDWARE_RELEASE_STATUS}",
                    required=False,
                )
            )
    else:
        checks.append(
            _check(
                "hardware_release_status",
                "UNVERIFIED",
                {"reason": "hardware_release_status not recorded"},
                f"hardware_release_status must be {HARDWARE_RELEASE_STATUS}",
                required=False,
            )
        )

    # ---- declared failure status / timeout ----
    declared_failures, timed_out_paths = _scan_declared_failures(doc)
    if declared_failures or timed_out_paths:
        checks.append(
            _check(
                "declared_status_not_failed",
                "FAIL",
                {"declared_failures": declared_failures[:8], "timed_out": timed_out_paths[:4]},
                "no FAILED/ERROR/TIMEOUT declared status and no timed_out=true",
                required=True,
            )
        )
    else:
        checks.append(
            _check(
                "declared_status_not_failed",
                "PASS",
                {"declared_status": result["declared_status"]},
                "no FAILED/ERROR/TIMEOUT declared status and no timed_out=true",
                required=True,
            )
        )

    # ---- frequency coverage & list consistency ----
    coverage_points = [p for p in evaluated]  # coverage only meaningful for valid finite frequency/R_ac points
    freq_cov, freq_check = evaluate_frequency_coverage(coverage_points, required_freqs_hz)
    checks.append(freq_check)

    freq_obs = sorted({round(float(p["frequency_hz"]), 6) for p in evaluated if _is_finite_number(p["frequency_hz"])})
    declared_sets: list[dict[str, Any]] = []
    root_ev = analyze_scope(doc)
    for entry in root_ev["declared_frequencies"]:
        declared_sets.append({"path": entry["path"], "values": entry["values"], "scope": "root"})
    for idx, raw in enumerate(raw_points):
        ev = _resolve_evidence(raw["chain"], scope_cache)
        for entry in ev["declared_frequencies"]:
            declared_sets.append({"path": f"point[{idx}]:{entry['path']}", "values": entry["values"], "scope": "point"})
    decl_issues: list[str] = []
    seen_sets: set[tuple[float, ...]] = set()
    if declared_sets:
        for ds in declared_sets:
            key = tuple(sorted({round(float(v), 3) for v in ds["values"]}))
            seen_sets.add(key)
        if len(seen_sets) > 1:
            # different scopes can legitimately declare different single frequencies
            # in a combined campaign; flag only when a declared frequency has no result
            pass
        for ds in declared_sets:
            for fv in ds["values"]:
                if not any(_freq_close(fv, obs) for obs in freq_obs):
                    decl_issues.append(f"{ds['path']} declares {fv:g} Hz but no result point at that frequency")
        # a root-level multi-frequency declaration must have all its entries observed
        for ds in declared_sets:
            if ds["scope"] == "root":
                for fv in ds["values"]:
                    if not any(_freq_close(fv, obs) for obs in freq_obs):
                        decl_issues.append(f"{ds['path']} declares {fv:g} Hz but no result point at that frequency")
        decl_issues = list(dict.fromkeys(decl_issues))
        if decl_issues:
            checks.append(
                _check(
                    "frequency_list_consistency",
                    "FAIL",
                    {"issues": decl_issues[:8], "declared": [{"path": d["path"], "values": d["values"]} for d in declared_sets[:8]], "observed_hz": freq_obs},
                    "every declared/requested frequency has a result point",
                    required=False,
                )
            )
        else:
            checks.append(
                _check(
                    "frequency_list_consistency",
                    "PASS",
                    {"declared": [{"path": d["path"], "values": d["values"]} for d in declared_sets[:8]], "observed_hz": freq_obs},
                    "every declared/requested frequency has a result point",
                    required=False,
                )
            )
    else:
        checks.append(
            _check(
                "frequency_list_consistency",
                "UNVERIFIED",
                {"reason": "no declared frequency list recorded", "observed_hz": freq_obs},
                "every declared/requested frequency has a result point",
                required=False,
            )
        )

    # ---- mesh convergence ----
    mesh_cov, mesh_check = evaluate_mesh_convergence(coverage_points, mesh_tolerance)
    checks.append(mesh_check)

    # ---- claims vs independent evidence ----
    def compute_base_status(check_list: list[dict[str, Any]]) -> str:
        if any(c["status"] == "FAIL" for c in check_list):
            return "FAILED"
        if any(c["status"] == "UNVERIFIED" and c["required"] for c in check_list):
            return "UNVERIFIED_LIVE"
        return "VERIFIED"

    base_status = compute_base_status(checks)
    claims = _scan_claims(doc)
    claim_check = _claim_consistency_check(claims, base_status, freq_check["status"], mesh_check["status"])
    checks.append(claim_check)

    final_status = compute_base_status(checks)
    result["status"] = final_status
    result["coverage"] = {
        "frequencies": freq_cov,
        "mesh": mesh_cov,
    }

    # ---- missing evidence / errors / problems ----
    missing: list[str] = []
    errors: list[str] = []
    problems: list[str] = []
    for c in checks:
        if c["status"] == "UNVERIFIED":
            obs = c["observed"]
            reason = None
            if isinstance(obs, dict):
                reason = obs.get("reason")
            text = f"{c['id']}: {reason if reason else 'required evidence not verified'}"
            missing.append(text)
            problems.append(f"{c['id']} UNVERIFIED: {reason if reason else 'required evidence not verified'}")
        elif c["status"] == "FAIL":
            obs = c["observed"]
            detail = ""
            if isinstance(obs, dict):
                for key in ("issues", "unsupported_claims", "declared_failures", "reason"):
                    if obs.get(key):
                        detail = obs[key]
                        break
            errors.append(f"{c['id']}: {detail if detail else 'failed'}")
            problems.append(f"{c['id']} FAIL: {detail if detail else 'failed'}")
    result["missing_evidence"] = missing
    result["errors"] = errors
    result["problems"] = problems
    if final_status == "VERIFIED":
        result["status_reason"] = "all required evidence checks and multi-frequency + mesh-convergence coverage passed"
    elif final_status == "UNVERIFIED_LIVE":
        result["status_reason"] = "real-solve evidence present but coverage incomplete: " + "; ".join(missing[:2])
    else:
        result["status_reason"] = "; ".join(errors[:3]) if errors else "validation failed"

    # internal points only when status not FAILED are useful to aggregate
    if final_status == "FAILED":
        for p in internal_points:
            p["core_ok"] = False
    return result, internal_points


def _category_threshold(cat: str, thresholds: dict[str, Any]) -> Any:
    return {
        "numeric_values": "frequency finite > 0; raw SolidLoss finite > 0 when recorded",
        "r_ac_finite_positive": "R_ac present, numeric, finite and > 0",
        "solve_evidence": "solve.analyze_returned is True and solve.is_solved is True (solve_completed/analyze_called True when recorded)",
        "normal_completion": "'Normal completion of simulation' in AEDT messages or Normal Completion profile entry; no solver error text/error fields",
        "adaptive_convergence": ">=1 adaptive pass, no non-convergence warning, convergence corroborated (profile footnote / convergence text / adaptive postcheck)",
        "mesh_statistics": "positive integer total mesh elements, consistent between statistics/postcheck/mesh-stats text",
        "raw_sd_source": "raw .sd SolidLoss provenance (sd_files with .sd path + SHA-256, authoritative SI-watt source, positive raw loss, consistent PyAEDT crosscheck)",
        "raw_loss_consistency": f"result raw SolidLoss matches raw .sd / raw point SolidLoss at same frequency within {thresholds['raw_loss_relative_tol']:g} relative",
        "amplitude_convention_peak": "peak phasor convention explicitly declared (not RMS-only), amplitude finite > 0, formula records factor 2 with I_peak when present",
        "r_ac_peak_arithmetic": f"|R_ac - 2*SolidLoss/I_peak^2| / max(...) <= {thresholds['r_ac_loss_relative_tol']:g}",
    }.get(cat, "required evidence")


def _category_pass_observed(cat: str, points: list[dict[str, Any]]) -> dict[str, Any]:
    if cat == "numeric_values":
        return {
            "n_points": len(points),
            "frequencies_hz": [round(float(p["frequency_hz"]), 6) for p in points],
            "all_frequencies_finite_positive": True,
            "all_losses_finite_positive": True,
        }
    if cat == "r_ac_finite_positive":
        return {"n_points": len(points), "r_ac_ohm": [round(float(p["r_ac_ohm"]), 12) for p in points], "all_finite_positive": True}
    if cat == "solve_evidence":
        return {"n_points": len(points), "analyze_returned_all_true": True, "is_solved_all_true": True}
    if cat == "normal_completion":
        return {
            "n_points": len(points),
            "normal_completion_verified": True,
            "sources": sorted({str(p.get("normal_completion_source")) for p in points}),
        }
    if cat == "adaptive_convergence":
        return {"n_points": len(points), "adaptive_passes": sorted({p.get("pass_count") for p in points}, key=lambda x: (x is None, x)), "converged": True}
    if cat == "mesh_statistics":
        return {"n_points": len(points), "total_mesh_elements": sorted({p.get("mesh_elements") for p in points}, key=lambda x: (x is None, x))}
    if cat == "raw_sd_source":
        return {"n_points": len(points), "raw_sd_provenance_verified": True}
    if cat == "raw_loss_consistency":
        rels = [p["best_raw_rel"] for p in points if p.get("best_raw_rel") is not None]
        return {"n_points": len(points), "max_relative_error": round(max(rels), 8) if rels else None}
    if cat == "amplitude_convention_peak":
        convs = sorted({c for p in points for c in p.get("conventions", [])})
        return {"n_points": len(points), "conventions": convs[:6], "peak_convention_declared": True}
    if cat == "r_ac_peak_arithmetic":
        rels = [p["rac_arith_rel"] for p in points if p.get("rac_arith_rel") is not None]
        return {"n_points": len(points), "max_relative_error": round(max(rels), 8) if rels else None}
    return {"n_points": len(points)}


def validate_via_object(
    path: Path,
    doc: dict[str, Any],
    raw_bytes: bytes,
    *,
    mesh_tolerance: float = DEFAULT_MESH_TOL,
    required_freqs_hz: tuple[float, ...] = DEFAULT_REQUIRED_FREQS_HZ,
) -> dict[str, Any]:
    result, _internal = _validate_via_document(
        path,
        raw_bytes,
        doc,
        mesh_tolerance=mesh_tolerance,
        required_freqs_hz=required_freqs_hz,
    )
    return result


def validate_file(
    path: str | Path,
    *,
    mesh_tolerance: float = DEFAULT_MESH_TOL,
    required_freqs_hz: tuple[float, ...] = DEFAULT_REQUIRED_FREQS_HZ,
) -> dict[str, Any]:
    """Validate one via summary JSON (read-only); returns the per-file result."""
    p = Path(path)
    raw_bytes = p.read_bytes()
    result, _internal = _validate_path_bytes(p, raw_bytes, mesh_tolerance=mesh_tolerance, required_freqs_hz=required_freqs_hz)
    return result


def _validate_path_bytes(
    path: Path,
    raw_bytes: bytes,
    *,
    mesh_tolerance: float,
    required_freqs_hz: tuple[float, ...],
    result_path: str | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    try:
        text = raw_bytes.decode("utf-8-sig")
        doc = json.loads(text)
    except Exception as exc:  # noqa: BLE001
        result = _base_file_result(path, raw_bytes, result_path)
        result["kind"] = "invalid_json"
        msg = f"{type(exc).__name__}: {exc}"
        check = _check(
            "json_parse",
            "FAIL",
            {"valid_json": False, "error": msg},
            "valid UTF-8 JSON object",
            required=True,
        )
        result["checks"].append(check)
        result["errors"] = [f"json_parse: {msg}"]
        result["problems"] = [f"json_parse FAIL: {msg}"]
        result["missing_evidence"] = []
        result["status"] = "FAILED"
        result["status_reason"] = f"invalid JSON: {msg}"
        return result, []
    if not isinstance(doc, dict):
        result = _base_file_result(path, raw_bytes, result_path)
        result["kind"] = "invalid_json"
        msg = f"top-level JSON value is {type(doc).__name__}, expected object"
        check = _check("json_parse", "FAIL", {"valid_json": True, "is_object": False}, "valid JSON object", required=True)
        result["checks"].append(check)
        result["errors"] = [f"json_parse: {msg}"]
        result["problems"] = [f"json_parse FAIL: {msg}"]
        result["status"] = "FAILED"
        result["status_reason"] = msg
        return result, []

    auxiliary = _looks_auxiliary(doc, path)
    if auxiliary is not None:
        role, reason = auxiliary
        result = _base_file_result(path, raw_bytes, result_path)
        result["kind"] = "auxiliary"
        result["artifact_role"] = role
        claims = _scan_claims(doc)
        unsupported = [
            {**c, "reason": "auxiliary/non-result record claims verification without full via-solve evidence"}
            for c in claims
            if c["kind"] == "full"
        ]
        check = _check(
            "auxiliary_no_verified_claim",
            "FAIL" if unsupported else "PASS",
            {"claims_verified": bool(unsupported), "unsupported_claims": unsupported[:6], "claims": claims[:6]},
            "auxiliary/non-result record must not claim VERIFIED/verified_live",
            required=True,
        )
        result["checks"].append(check)
        if unsupported:
            result["status"] = "FAILED"
            result["errors"] = [f"auxiliary_no_verified_claim: {unsupported[:3]}"]
            result["problems"] = [f"auxiliary_no_verified_claim FAIL: {unsupported[:3]}"]
            result["status_reason"] = "auxiliary record falsely claims VERIFIED without full evidence"
        else:
            result["status"] = "UNVERIFIED"
            result["missing_evidence"] = [f"artifact_role: {role} ({reason}); not a via result summary"]
            result["problems"] = [f"artifact_role UNVERIFIED: {role} ({reason})"]
            result["status_reason"] = f"auxiliary record ({role}); not a via result summary"
        return result, []

    result, internal = _validate_via_document(
        path,
        raw_bytes,
        doc,
        mesh_tolerance=mesh_tolerance,
        required_freqs_hz=required_freqs_hz,
        result_path=result_path,
    )
    parse_check = _check(
        "json_parse",
        "PASS",
        {"valid_json": True, "is_object": True, "schema_version": doc.get("schema_version")},
        "valid UTF-8 JSON object",
        required=True,
    )
    result["checks"].insert(0, parse_check)
    return result, internal


# ---------------------------------------------------------------------------
# Aggregate groups (cross-file coverage for per-run summaries)
# ---------------------------------------------------------------------------


def _aggregate_groups(
    per_file: list[tuple[dict[str, Any], list[dict[str, Any]]]],
    *,
    mesh_tolerance: float,
    required_freqs_hz: tuple[float, ...],
) -> list[dict[str, Any]]:
    signature_files: dict[str, list[tuple[str, list[dict[str, Any]]]]] = {}
    group_order: list[str] = []
    for result, internal_points in per_file:
        if result["kind"] != "via_summary" or result["status"] == "FAILED":
            continue
        if not internal_points:
            continue
        sigs = {p.get("signature") for p in internal_points}
        if len(sigs) == 1 and None not in sigs:
            sig = next(iter(sigs))
            key = "sig:" + hashlib.sha256(sig.encode("utf-8")).hexdigest()[:16]
            if key not in signature_files:
                signature_files[key] = []
                group_order.append(key)
            signature_files[key].append((result["file"], internal_points))
            result.setdefault("aggregate_group", key)
        else:
            key = "file:" + result["file"]
            signature_files[key] = [(result["file"], internal_points)]
            group_order.append(key)
            result.setdefault("aggregate_group", key)

    groups: list[dict[str, Any]] = []
    for key in group_order:
        entries = signature_files[key]
        files = [name for name, _ in entries]
        merged: list[dict[str, Any]] = []
        seen: dict[tuple[str, tuple[str, Any]], dict[str, Any]] = {}
        duplicate_notes: list[dict[str, Any]] = []
        for name, pts in entries:
            for p in pts:
                if not p.get("core_ok"):
                    continue
                freq = p.get("frequency_hz")
                if freq is None:
                    continue
                mesh_key = _mesh_identity(p)
                dedupe_key = (f"{float(freq):.6g}", mesh_key)
                if mesh_key[0] == "unspecified":
                    dedupe_key = (dedupe_key[0], ("file", name, p.get("index")))
                if dedupe_key in seen:
                    prev = seen[dedupe_key]
                    same_rac = _rel_diff(float(prev["r_ac_ohm"]), float(p["r_ac_ohm"])) <= DUPLICATE_RAC_CONSISTENCY_TOL
                    if same_rac:
                        duplicate_notes.append(
                            {"frequency_hz": p["frequency_hz"], "mesh": f"{mesh_key[0]}:{mesh_key[1]}", "files": [prev["file"], name], "deduplicated": True}
                        )
                        continue
                    # conflicting duplicate: keep both so mesh consistency check catches it
                    dup_index = len(merged)
                    q = dict(p)
                    q["index"] = dup_index
                    q["path"] = f"{name}:{p['path']}"
                    merged.append(q)
                else:
                    q = dict(p)
                    q["file"] = name
                    seen[dedupe_key] = q
                    merged.append(q)
        if not merged:
            continue
        freq_cov, freq_check = evaluate_frequency_coverage(merged, required_freqs_hz)
        mesh_cov, mesh_check = evaluate_mesh_convergence(merged, mesh_tolerance)
        if mesh_check["status"] == "FAIL":
            status = "FAILED"
        elif freq_check["status"] == "PASS" and mesh_check["status"] == "PASS":
            status = "VERIFIED"
        else:
            status = "UNVERIFIED_LIVE"
        missing = []
        errors = []
        if freq_check["status"] == "UNVERIFIED":
            missing.append(f"frequency_coverage: {freq_check['observed'].get('reason')}")
        if mesh_check["status"] == "UNVERIFIED":
            missing.append(f"mesh_convergence: {mesh_check['observed'].get('reason')}")
        if freq_check["status"] == "FAIL":
            errors.append(f"frequency_coverage: {freq_check['observed'].get('reason')}")
        if mesh_check["status"] == "FAIL":
            errors.append(f"mesh_convergence: {mesh_check['observed'].get('reason')}")
        groups.append(
            {
                "group_id": key,
                "files": files,
                "status": status,
                "points": [_aggregate_point_public(p) for p in merged],
                "coverage": {"frequencies": freq_cov, "mesh": mesh_cov},
                "checks": [freq_check, mesh_check],
                "missing_evidence": missing,
                "errors": errors,
                "notes": duplicate_notes[:12],
            }
        )
    return groups


# ---------------------------------------------------------------------------
# Input collection, directory-level validation and CLI
# ---------------------------------------------------------------------------


def _peek_is_own_output(path: Path) -> bool:
    try:
        doc = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return False
    return isinstance(doc, dict) and isinstance(doc.get("schema_version"), str) and doc["schema_version"].startswith("maxwell_via_validation")


def validate_inputs(
    via_summaries: list[str | Path] | None = None,
    input_dirs: list[str | Path] | None = None,
    *,
    mesh_tolerance: float = DEFAULT_MESH_TOL,
    required_freqs_hz: tuple[float, ...] = DEFAULT_REQUIRED_FREQS_HZ,
    output_path: str | Path | None = None,
    default_dirs: bool = False,
) -> tuple[dict[str, Any], int]:
    output = Path(output_path) if output_path is not None else None
    out_resolved = output.resolve() if output is not None else None
    problems: list[str] = []
    input_entries: list[tuple[Path, str | None]] = []  # (path, label override for display)
    missing_entries: list[tuple[Path, str | None]] = []
    seen_paths: set[Path] = set()
    refused_output = False

    explicit_summaries = [Path(p) for p in (via_summaries or [])]
    dirs = [Path(p) for p in (input_dirs or [])]
    if default_dirs and not explicit_summaries and not dirs:
        for cand in (DEFAULT_V015_DIR, DEFAULT_V014_DIR):
            if cand.is_dir():
                dirs.append(cand)
        if not dirs:
            dirs.append(DEFAULT_V014_DIR)

    def add_file(p: Path, display: str | None = None) -> None:
        nonlocal refused_output
        if p.is_dir():
            scan_dir(p)
            return
        res = p.resolve()
        if out_resolved is not None and res == out_resolved:
            if _peek_is_own_output(p):
                return
            refused_output = True
            return
        if res in seen_paths:
            return
        seen_paths.add(res)
        if not p.is_file():
            missing_entries.append((p, display))
            return
        input_entries.append((p, display))

    def scan_dir(d: Path) -> None:
        nonlocal refused_output
        if not d.exists() or not d.is_dir():
            problems.append(f"input directory not found: {d}")
            return
        for cand in sorted(d.rglob("*.json"), key=lambda x: str(x).lower()):
            if not cand.is_file():
                continue
            res = cand.resolve()
            if out_resolved is not None and res == out_resolved:
                if not _peek_is_own_output(cand):
                    refused_output = True
                continue
            if res in seen_paths:
                continue
            seen_paths.add(res)
            input_entries.append((cand, None))

    for item in explicit_summaries:
        add_file(item)
    for d in dirs:
        if not d.exists() or not d.is_dir():
            problems.append(f"input directory not found: {d}")
            continue
        scan_dir(d)

    # Validate each explicit/ scanned file in order.
    per_file: list[tuple[dict[str, Any], list[dict[str, Any]]]] = []
    files_out: list[dict[str, Any]] = []
    for p, display in input_entries:
        raw_bytes = p.read_bytes()
        try:
            result_path = str(p.resolve())
        except OSError:
            result_path = str(p)
        if display is not None and display != str(p):
            # keep canonical file name; display path recorded in path field
            pass
        result, internal = _validate_path_bytes(
            p,
            raw_bytes,
            mesh_tolerance=mesh_tolerance,
            required_freqs_hz=required_freqs_hz,
            result_path=result_path,
        )
        if display is not None and display != str(p):
            result["path"] = display
        per_file.append((result, internal))
        files_out.append(result)
        if result["kind"] in {"via_summary", "invalid_json"} or result["status"] == "FAILED":
            for problem in result["problems"]:
                problems.append(f"{result['file']}: {problem}")
    for p, display in missing_entries:
        result = {
            "file": p.name,
            "path": display if display is not None else str(p),
            "sha256": None,
            "bytes": None,
            "kind": "missing_file",
            "status": "FAILED",
            "declared_status": None,
            "coverage": None,
            "points": [],
            "checks": [
                _check(
                    "file_exists",
                    "FAIL",
                    {"path": str(p), "reason": "via summary file not found"},
                    "existing readable via summary JSON file",
                    required=True,
                )
            ],
            "missing_evidence": [],
            "errors": ["file_exists: via summary file not found"],
            "problems": ["file_exists FAIL: via summary file not found"],
            "status_reason": "via summary file not found",
        }
        per_file.append((result, []))
        files_out.append(result)
        problems.append(f"{p.name}: file_exists FAIL: via summary file not found")

    if refused_output:
        # Safety: never overwrite something that is not a validator output / an explicit input.
        refusal = {
            "schema_version": SCHEMA_VERSION,
            "overall_status": "UNVERIFIED",
            "reason": f"refusing to overwrite {output} because it is an input or not a validator output",
            "problems": [f"refusing to write output path {output!r}: it resolves to an input file"],
        }
        return refusal, 2

    # Aggregate groups
    groups = _aggregate_groups(per_file, mesh_tolerance=mesh_tolerance, required_freqs_hz=required_freqs_hz)

    via_files = [f for f in files_out if f["kind"] == "via_summary"]
    aux_files = [f for f in files_out if f["kind"] == "auxiliary"]
    other_files = [f for f in files_out if f["kind"] not in {"via_summary", "auxiliary"}]
    counts = {
        "verified": sum(1 for f in via_files if f["status"] == "VERIFIED"),
        "unverified_live": sum(1 for f in via_files if f["status"] == "UNVERIFIED_LIVE"),
        "failed": sum(1 for f in files_out if f["status"] == "FAILED"),
        "auxiliary": sum(1 for f in aux_files if f["status"] != "FAILED"),
        "total": len(files_out),
    }
    group_failed = any(g["status"] == "FAILED" for g in groups)
    group_verified = any(g["status"] == "VERIFIED" for g in groups)
    group_partial = any(g["status"] == "UNVERIFIED_LIVE" for g in groups)

    if counts["failed"] > 0 or group_failed:
        overall = "FAILED"
        reasons = []
        if counts["failed"] > 0:
            reasons.append(f"{counts['failed']} file(s) failed validation")
        if group_failed:
            reasons.append("aggregate group mesh-convergence/consistency check failed")
        overall_reason = "; ".join(reasons)
    elif counts["verified"] > 0 or group_verified:
        overall = "VERIFIED"
        bits = []
        if counts["verified"] > 0:
            bits.append(f"{counts['verified']} via summary file(s) independently verified (multi-frequency 100/400 kHz + mesh convergence)")
        if group_verified and counts["verified"] == 0:
            gfiles = [name for g in groups if g["status"] == "VERIFIED" for name in g["files"]]
            bits.append(
                "aggregate multi-file group independently verified (multi-frequency 100/400 kHz + mesh convergence): "
                + ", ".join(gfiles)
            )
        if counts["unverified_live"] > 0:
            bits.append(f"{counts['unverified_live']} partial single-frequency/single-mesh file(s) remain UNVERIFIED_LIVE")
        overall_reason = "; ".join(bits)
    elif counts["unverified_live"] > 0 or group_partial:
        overall = "UNVERIFIED_LIVE"
        overall_reason = (
            f"real-solve evidence present but multi-frequency (100 kHz + 400 kHz) and multi-level mesh convergence "
            f"coverage is incomplete (n_unverified_live={counts['unverified_live']}, n_verified=0, n_failed=0)"
        )
    else:
        overall = "UNVERIFIED"
        if not files_out:
            if problems:
                overall_reason = "; ".join(problems[:3]) + "; no via summary JSON validated"
            else:
                overall_reason = "no via summary JSON files found; no Maxwell via result validated"
                problems.append(overall_reason)
        else:
            overall_reason = "no via summary result validated (only auxiliary/invalid records)"
    exit_code = {"VERIFIED": 0, "FAILED": 1, "UNVERIFIED_LIVE": 2, "UNVERIFIED": 2}[overall]

    summary = {
        "schema_version": SCHEMA_VERSION,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "validator": "scripts/validate_maxwell_via_results.py",
        "inputs": [
            {
                "file": f["file"],
                "path": f["path"],
                "sha256": f["sha256"],
                "bytes": f["bytes"],
                "kind": f["kind"],
                "status": f["status"],
            }
            for f in files_out
        ],
        "input_dirs": [str(d) for d in dirs],
        "output_path": str(output) if output is not None else None,
        "thresholds": {
            "required_frequencies_hz": [float(f) for f in required_freqs_hz],
            "mesh_relative_change_max": float(mesh_tolerance),
            "min_distinct_mesh_levels": 2,
            "frequency_match_rel_tol": FREQ_MATCH_REL_TOL,
            "r_ac_loss_relative_tol": RAC_LOSS_REL_TOL,
            "raw_loss_relative_tol": RAW_LOSS_REL_TOL,
            "required_amplitude_convention": "peak",
            "duplicate_rac_consistency_tol": DUPLICATE_RAC_CONSISTENCY_TOL,
        },
        "hardware_release_status": HARDWARE_RELEASE_STATUS,
        "overall_status": overall,
        "overall_reason": overall_reason,
        "counts": counts,
        "files": files_out,
        "aggregate_groups": groups,
        "problems": problems,
    }
    if output is not None:
        _atomic_write_json(output, summary)
    return summary, exit_code


def _collect_cli_inputs(args: argparse.Namespace) -> tuple[list[str], list[str], bool]:
    via = list(args.via_summary or [])
    dirs = list(args.input_dir or [])
    default_dirs = not via and not dirs
    return via, dirs, default_dirs


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Independent read-only validator for Maxwell 3D via-coupon result summaries "
            "(V0.1.4 100 kHz live summary and multi-frequency/multi-mesh validation summaries)."
        )
    )
    parser.add_argument(
        "--via-summary",
        action="append",
        default=None,
        metavar="PATH",
        help="via summary JSON to validate (repeatable; a directory path is scanned recursively)",
    )
    parser.add_argument(
        "--input-dir",
        action="append",
        default=None,
        metavar="DIR",
        help=(
            "directory scanned recursively for via summary JSON files (repeatable; default when no "
            "--via-summary/--input-dir: artifacts/maxwell_via3d_validation if present plus artifacts/maxwell_via3d)"
        ),
    )
    parser.add_argument(
        "--output",
        default=str(DEFAULT_OUTPUT),
        help="validation summary JSON output path (default: artifacts/validation/maxwell_via_validation_summary.json)",
    )
    parser.add_argument(
        "--mesh-tolerance",
        type=float,
        default=DEFAULT_MESH_TOL,
        help="maximum allowed relative R_ac change between adjacent mesh levels (default: 0.05 = 5%%)",
    )
    args = parser.parse_args(argv)

    if not (math.isfinite(args.mesh_tolerance) and 0.0 < args.mesh_tolerance < 1.0):
        print(f"ERROR: --mesh-tolerance must be in (0, 1), got {args.mesh_tolerance!r}", file=sys.stderr)
        return 2

    output_path = Path(args.output)
    via, dirs, default_dirs = _collect_cli_inputs(args)

    # Never let --output point at an explicitly supplied summary file.
    out_res = output_path.resolve()
    for item in via:
        p = Path(item)
        if p.is_file() and p.resolve() == out_res:
            print(f"ERROR: --output {output_path} points at an input JSON file; refusing to overwrite", file=sys.stderr)
            return 2

    summary, exit_code = validate_inputs(
        via,
        dirs,
        mesh_tolerance=args.mesh_tolerance,
        output_path=output_path,
        default_dirs=default_dirs,
    )
    if "reason" in summary and "overall_status" in summary and "counts" not in summary:
        print(f"ERROR: {summary['reason']}", file=sys.stderr)
        return exit_code
    concise = {
        "overall_status": summary["overall_status"],
        "exit_code": exit_code,
        "n_files": len(summary["files"]),
        "counts": summary["counts"],
        "aggregate_groups": [(g["group_id"], g["status"], g["files"]) for g in summary["aggregate_groups"]],
        "output": str(output_path),
        "problems_count": len(summary["problems"]),
        "overall_reason": summary["overall_reason"],
    }
    print(json.dumps(concise, ensure_ascii=False))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
