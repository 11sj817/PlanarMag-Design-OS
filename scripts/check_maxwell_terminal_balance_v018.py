#!/usr/bin/env python
"""Maxwell 3D 2via coupon terminal current / complex power / loss balance checker (V0.1.8).

Scope
-----
Read-only audit of the compact Maxwell 3D 2via-coupon summaries already in the
repository (V0.1.4 live, V0.1.5 validation campaign, V0.1.6 first partial
attempt, V0.1.6 complete campaign, V0.1.7 low-frequency anchor).  For every
case the tool:

* inventories which terminal quantities exist (per-terminal complex current,
  terminal voltage / voltage drop, terminal complex power, power phase,
  SolidLoss, excitation current and peak/RMS/dc convention, excitation-only
  ``terminal_props`` metadata);
* independently recomputes what the retained data allows: ``R_loss =
  P_solid / (factor * I_ref**2)`` (factor 0.5 peak phasor -> ``2*P/I_peak**2``,
  factor 1.0 for RMS / DC), the implied convention factor ``k = R_reported *
  I_ref**2 / P_solid`` (2.0 peak phasor, 1.0 RMS/DC) and SolidLoss provenance
  consistency (results <-> raw_points <-> postprocess <-> PyAEDT crosscheck);
* runs the general terminal-balance calculator (:func:`evaluate_terminal_balance`)
  on the canonical ``terminal_evidence`` block when present (or on flat reported
  scalar fields when present);
* lists every missing field as an explicit gap and never fills gaps by guessing.

Status vocabulary
-----------------
* ``PASS`` / verdict ``TERMINAL_BALANCE_PASS`` - every required terminal balance
  check passed on supplied data (KCL current sum, terminal complex power real
  part vs SolidLoss, R_from_V vs R_from_loss, reported-vs-derived consistency,
  convention factor, ...).
* ``FAIL`` / verdict ``FAILED`` - any hard data defect (non-finite / invalid
  value, non-SI unit declaration, malformed complex number, inconsistent
  representations) or any evaluated balance check failed.
* ``INSUFFICIENT_TERMINAL_EVIDENCE`` / verdict ``UNVERIFIED`` - no hard defect,
  but required terminal evidence is missing so the balance cannot be verified.
  This is the expected status for every V0.1.4-V0.1.7 solved case: those
  summaries retain only SolidLoss / R_ac and excitation metadata, no solved
  terminal currents, terminal voltages or terminal complex power.

Canonical terminal evidence block
---------------------------------
A ``terminal_evidence`` (aliases: ``terminal_balance_evidence``,
``terminal_measurements``, ``terminal_balance``) object placed under a solved
case or under ``results[0]`` is consumed by :func:`evaluate_terminal_balance`::

    {
      "solution_type": "EddyCurrent" | "DC Conduction",
      "frequency_hz": 100000.0,
      "excitation": {"current_a": 1.0, "convention": "peak_phasor" | "rms" | "dc"},
      "solid_loss_w": 0.0012,
      "reported_resistance_ohm": 0.0024,
      "terminals": [
        {"name": "I_in", "current_a": {"real": 1.0, "imag": 0.0},
         "voltage_v": {"real": 0.0026, "imag": 0.0004}},
        {"name": "I_out", "current_a": {"real": -1.0, "imag": 0.0},
         "voltage_v": {"real": 0.0002, "imag": 0.0001}}
      ],
      "voltage_drop_v": {"real": 0.0024, "imag": 0.0003},
      "reported_complex_power_va": {"real": 0.0012, "imag": 0.00015},
      "power_phase_deg": 7.125,
      "ports": [{"port_id": "P1", "turns": 10, "polarity": 1,
                 "current_a": {"real": 1.0, "imag": 0.0}}],
      "poynting_power_w": 0.0012,
      "dc_reference": {"solid_loss_w": 0.0024, "current_a": 1.0},
      "units": {"current": "A", "voltage": "V", "power": "W", "resistance": "ohm"}
    }

Sign convention: ``terminals[].current_a`` is the complex current *entering the
conductor body* at that terminal (the sum over terminals must vanish);
``voltage_v`` is the terminal potential on a common reference.  When
``voltage_drop_v`` is used instead of per-terminal voltages it means
``V(terminals[0]) - V(terminals[1])`` and ``terminals[0].current_a`` is the
entering reference current.  ``ports[]`` is multi-conductor / multi-winding port
data (turns, winding polarity, port current entering the dotted terminal) for
the net ampere-turn check ``sum N*polarity*I ~ 0``.

All inputs are SI.  Non-SI unit declarations (mA, mV, mW, mOhm, ...) are
rejected, never silently converted.  Complex values may be ``{"real", "imag"}``
or ``{"magnitude", "phase_deg"}`` (if both are given they must agree).

CLI
---
``python scripts/check_maxwell_terminal_balance_v018.py``
    Read-only scan of the repository summaries; writes the compact JSON
    (``artifacts/validation/maxwell_terminal_balance_v018.json``, < 150 KB) and
    Markdown report.  ``--root`` / ``--output`` / ``--md`` override paths.
``--self-test``
    Run the built-in synthetic fixture suite (balanced AC/DC, current
    imbalance, power imbalance, missing fields, non-finite values, wrong units,
    RMS/peak convention mismatch, multi-winding ampere-turn balance, parallel
    branches, peak-phasor vs DC loss ratio) in memory; writes no files.

Exit codes: ``0`` report written and overall verdict is not FAILED (or
self-test passed); ``1`` overall FAILED or self-test failure; ``2`` missing
inputs / bad arguments.  Hardware remains NOT_RELEASED.  This tool never
launches AEDT, never imports ansys / pyaedt and never modifies any input.
"""

from __future__ import annotations

import argparse
import copy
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
SCHEMA = "maxwell_terminal_balance_v018"
REVISION = "V0.1.8"
DEFAULT_OUTPUT_REL = Path("artifacts") / "validation" / "maxwell_terminal_balance_v018.json"
DEFAULT_MD_REL = Path("artifacts") / "validation" / "maxwell_terminal_balance_v018.md"
MAX_JSON_BYTES = 150 * 1024
HARDWARE_RELEASE_STATUS = "NOT_RELEASED"

STATUS_PASS = "PASS"
STATUS_FAIL = "FAIL"
STATUS_INSUFFICIENT = "INSUFFICIENT_TERMINAL_EVIDENCE"
STATUS_NE = "NOT_EVALUABLE"
STATUS_NA = "NOT_APPLICABLE"

VERDICT_PASS = "TERMINAL_BALANCE_PASS"
VERDICT_FAIL = "FAILED"
VERDICT_UNVERIFIED = "UNVERIFIED"

SOLUTION_EDDY = "EddyCurrent"
SOLUTION_DC = "DC Conduction"
CONV_PEAK = "peak_phasor"
CONV_RMS = "rms"
CONV_DC = "dc"

READ_ONLY_POLICY = (
    "Read-only: inputs are read once into memory (SHA-256 recorded); no input, old artifact, "
    "database or model is modified; AEDT/ansys/pyaedt are never imported or launched."
)

#: Existing compact Maxwell 3D 2via-coupon summaries scanned by default.  The
#: first V0.1.6 partial attempt is a preserved historical record and is included
#: with role ``historical_partial_attempt`` so that no solved/failed case is
#: hidden; its solved cases duplicate the completed campaign and are flagged as
#: duplicate evidence (they are not independent points).
DEFAULT_SOURCES: tuple[dict[str, str], ...] = (
    {
        "source_id": "v014_100k_live",
        "version": "V0.1.4",
        "role": "primary",
        "relpath": "artifacts/maxwell_via3d/via3d_live_summary.json",
    },
    {
        "source_id": "v015_validation",
        "version": "V0.1.5",
        "role": "primary",
        "relpath": "artifacts/maxwell_via3d_validation/via3d_validation_summary.json",
    },
    {
        "source_id": "v016_partial_attempt",
        "version": "V0.1.6-partial",
        "role": "historical_partial_attempt",
        "relpath": "artifacts/maxwell_via3d_validation_v016/via3d_validation_summary.json",
    },
    {
        "source_id": "v016_complete",
        "version": "V0.1.6",
        "role": "primary",
        "relpath": "artifacts/maxwell_via3d_validation_v016_complete/via3d_validation_summary.json",
    },
    {
        "source_id": "v017_lowfreq",
        "version": "V0.1.7",
        "role": "primary",
        "relpath": "artifacts/maxwell_via3d_lowfreq_v017/via3d_lowfreq_summary.json",
    },
)

#: Thresholds mirror the proposed criteria of artifacts/maxwell_via_anchor_plan_v016.json
#: (KCL-01, PWR-01, PWR-02, DC-01, LF-01, PHYS-02) so a future export is judged
#: against the already documented plan gates.
DEFAULT_THRESHOLDS: dict[str, float] = {
    "kcl_relative_imbalance_max": 0.01,
    "terminal_current_magnitude_relative_tol": 0.01,
    "terminal_power_vs_solid_loss_relative_diff_max": 0.02,
    "r_from_voltage_vs_r_from_loss_relative_diff_max": 0.01,
    "reported_resistance_relative_tol": 0.01,
    "reported_vs_derived_power_relative_tol": 0.02,
    "convention_factor_relative_tol": 0.01,
    "net_ampturn_relative_tol": 0.01,
    "phase_angle_tol_deg": 0.5,
    "dc_imaginary_relative_tol": 1e-9,
    "peak_phasor_dc_loss_ratio_target": 0.5,
    "peak_phasor_dc_loss_ratio_relative_tol": 0.01,
}

#: Gap catalogue used for existing-summary cases (ids are stable output keys).
GAP_CATALOG: dict[str, str] = {
    "terminal_evidence_block": (
        "No canonical 'terminal_evidence' block in results[]/case (per-terminal currents, voltages, "
        "complex power, phase); needed for an independent balance evaluation."
    ),
    "terminal_currents": (
        "Per-terminal complex current phasors I_k (peak-phasor A, entering-body sign or declared outward "
        "normal) - needed for KCL |sum_k I_k| / I_ref <= 1% and per-terminal magnitude checks."
    ),
    "terminal_voltages": (
        "Per-terminal complex potentials V_k on a common reference, or complex voltage drop V_drop "
        "between inlet and outlet - needed for S_in = 0.5*sum_k V_k*conj(I_k) and R_from_V = Re(S_in)/(0.5*I_ref^2)."
    ),
    "terminal_complex_power": (
        "Terminal complex power S_terminal = P + jQ (VA, peak-phasor convention S = 0.5*V_drop*conj(I_peak)) - "
        "needed to compare Re(S) with SolidLoss within 2%."
    ),
    "power_phase_deg": (
        "Terminal power phase angle angle(S) in degrees (or power factor) - cross-check of the derived complex "
        "power phase."
    ),
    "kcl_relative_imbalance": (
        "Recomputed KCL imbalance |sum_k I_k| / I_ref from per-terminal currents (a scalar reported value alone "
        "cannot be independently recomputed)."
    ),
    "via_current_split": (
        "Optional plan diagnostics: per-via mid-plane currents I_via_0, I_via_1 and via share sum (not a gate)."
    ),
    "multi_conductor_ports": (
        "Multi-conductor / multi-winding port data (port_id, turns N, polarity, complex port current) for the "
        "net ampere-turn check |sum N*polarity*I| / sum|N*I| <= 1%; not applicable to the 2-terminal "
        "single-loop coupon unless the model is extended to multiple windings/ports."
    ),
    "poynting_flux_power": (
        "Optional independent check: closed-surface time-average Poynting flux power over a vacuum box "
        "enclosing the copper body; compare with SolidLoss within 2%."
    ),
    "dc_conduction_anchor": (
        "No DC Conduction 1 A excitation case exists in any V0.1.4-V0.1.7 summary. Needed for a certified R_dc "
        "and the peak-phasor vs DC loss ratio P_ac(low-f, peak)/P_dc = 0.5*(I_ac/I_dc)^2."
    ),
}

#: Terminal key sets (normalized keys) used by the read-only scan.  The scan
#: deliberately excludes excitation-assignment metadata (terminal_props,
#: terminal_face_ids, current_amplitude_a, amplitude_convention, ...) and
#: narrative/plan fields (postchecks_not_performed, limitations, outputs, ...).
_CANONICAL_BLOCK_KEYS = {
    "terminal_evidence",
    "terminal_balance_evidence",
    "terminal_measurements",
    "terminal_balance",
    "terminal_balance_result",
}
_SCAN_SKIP_KEYS = {
    "terminal_props",
    "terminal_face_ids",
    "postchecks_not_performed",
    "postchecks",
    "limitations",
    "notes",
    "note",
    "description",
    "postprocess_steps",
    "report_quantity_candidates",
    "derived_quantities",
    "report_enumeration_call",
    "report_extraction_call",
    "acceptance_criterion_ids",
    "api_uncertainty_notes",
    "plan",
    "harness",
    "checkpoints",
    "child_log_tail",
    "api_call_sequence",
    "raw_cleanup",
    "cleanup_and_proof",
    "solve",
    "mesh_and_convergence",
    "raw_extraction",
    "postprocess",
    "geometry_mesh_settings",
    "criteria",
    "differences",
    "recommendations",
    "residual_limitations",
    "postchecks_passed",
    "failed_postchecks",
    "failure_reason",
    "skipped_reason",
    "purpose",
    "child_argv_summary",
}
_TERMINAL_KEY_EXACT: dict[str, str] = {
    # currents
    "terminal_currents": "terminal_current",
    "terminal_currents_a": "terminal_current",
    "terminal_current_phasors": "terminal_current",
    "terminal_current_phasors_a": "terminal_current",
    "port_currents": "terminal_current",
    "port_currents_a": "terminal_current",
    "winding_currents": "terminal_current",
    "terminal_current_sum": "terminal_current_sum",
    "terminal_current_sum_a": "terminal_current_sum",
    "terminal_current_sum_magnitude_a": "terminal_current_sum",
    "terminal_outward_current_sum_a": "terminal_current_sum",
    "kcl_current_sum_a": "terminal_current_sum",
    "kcl_relative_imbalance": "kcl_imbalance",
    "i_top_outward_a": "terminal_current",
    "i_bottom_outward_a": "terminal_current",
    "i_in_a": "terminal_current",
    "i_out_a": "terminal_current",
    "i_in_complex_a": "terminal_current",
    "i_out_complex_a": "terminal_current",
    "i_terminal_in_a": "terminal_current",
    "i_terminal_out_a": "terminal_current",
    "i_terminal_top_outward_a": "terminal_current",
    "i_terminal_bottom_outward_a": "terminal_current",
    "i_terminal_top_a": "terminal_current",
    "i_terminal_bottom_a": "terminal_current",
    "i_cut_top_a": "terminal_current",
    "i_cut_bottom_a": "terminal_current",
    "i_cut_stub_net_a": "terminal_current",
    "i_via_0_a": "terminal_current",
    "i_via_1_a": "terminal_current",
    "via_share_sum_a": "terminal_current",
    "net_terminal_current_a": "terminal_current_sum",
    # voltages
    "terminal_voltages": "terminal_voltage",
    "terminal_voltages_v": "terminal_voltage",
    "terminal_voltage_v": "terminal_voltage",
    "terminal_voltage_phasors": "terminal_voltage",
    "terminal_voltage_phasors_v": "terminal_voltage",
    "port_voltages": "terminal_voltage",
    "port_voltages_v": "terminal_voltage",
    "v_terminal_top_v": "terminal_voltage",
    "v_terminal_bottom_v": "terminal_voltage",
    "v_in_v": "terminal_voltage",
    "v_out_v": "terminal_voltage",
    "v_in_complex_v": "terminal_voltage",
    "v_out_complex_v": "terminal_voltage",
    "v_drop_complex_v": "terminal_voltage",
    "terminal_voltage_drop_v": "terminal_voltage",
    "voltage_drop_v": "terminal_voltage",
    "voltage_drop_100k_v": "terminal_voltage",
    "voltage_drop_complex_v": "terminal_voltage",
    "v_drop_v": "terminal_voltage",
    # power / phase
    "terminal_complex_power_va": "terminal_complex_power",
    "complex_power_va": "terminal_complex_power",
    "s_terminal_va": "terminal_complex_power",
    "s_terminal_complex_va": "terminal_complex_power",
    "terminal_power_va": "terminal_complex_power",
    "p_terminal_w": "terminal_complex_power",
    "terminal_active_power_w": "terminal_complex_power",
    "q_terminal_var": "terminal_complex_power",
    "terminal_reactive_power_var": "terminal_complex_power",
    "terminal_power_relative_difference": "terminal_complex_power",
    "power_relative_difference": "terminal_complex_power",
    "power_phase_deg": "terminal_power_phase",
    "terminal_power_phase_deg": "terminal_power_phase",
    "power_factor": "terminal_power_phase",
    "poynting_power_w": "poynting_power",
    "poynting_flux_power_w": "poynting_power",
    # multi-conductor ports
    "ports": "multi_conductor_ports",
    "port_data": "multi_conductor_ports",
    "multi_conductor_ports": "multi_conductor_ports",
    "winding_ports": "multi_conductor_ports",
    "net_ampturn_a_turns": "multi_conductor_ports",
}
_TERMINAL_KEY_PREFIXES: tuple[tuple[str, str], ...] = (
    ("i_terminal_", "terminal_current"),
    ("i_port_", "terminal_current"),
    ("v_terminal_", "terminal_voltage"),
    ("v_port_", "terminal_voltage"),
    ("terminal_current_", "terminal_current"),
    ("terminal_voltage_", "terminal_voltage"),
    ("terminal_complex_power_", "terminal_complex_power"),
    ("terminal_power_", "terminal_complex_power"),
    ("p_terminal_", "terminal_complex_power"),
    ("s_terminal_", "terminal_complex_power"),
    ("port_current_", "terminal_current"),
    ("port_voltage_", "terminal_voltage"),
)

# ---------------------------------------------------------------------------
# Generic helpers
# ---------------------------------------------------------------------------


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_finite_number(value: Any) -> bool:
    return _is_number(value) and math.isfinite(float(value))


def _norm_key(key: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(key).strip().lower()).strip("_")


def _rel_diff(a: float, b: float) -> float:
    return abs(a - b) / max(abs(a), abs(b), 1e-300)


def _round_sig(value: float, digits: int = 10) -> float:
    if value == 0.0:
        return 0.0
    return float(f"{value:.{digits}g}")


def _clean(value: Any, depth: int = 0) -> Any:
    """Recursively round floats and expand complex numbers for JSON output."""
    if depth > 10:
        return "..."
    if isinstance(value, dict):
        return {str(k): _clean(v, depth + 1) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(v, depth + 1) for v in value]
    if isinstance(value, complex):
        return {"real": _round_sig(value.real), "imag": _round_sig(value.imag)}
    if isinstance(value, float):
        if not math.isfinite(value):
            return str(value)
        return _round_sig(value)
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, (str, int, bool)) or value is None:
        return value
    return str(value)


def _wrap_deg(angle: float) -> float:
    return (angle + 180.0) % 360.0 - 180.0


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            os.remove(tmp_name)


def _fmt(value: Any, digits: int = 6) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        if not math.isfinite(float(value)):
            return str(value)
        return f"{float(value):.{digits}g}"
    return str(value)


# ---------------------------------------------------------------------------
# Unit / value parsing (shared by the balance calculator)
# ---------------------------------------------------------------------------

_SI_UNITS: dict[str, set[str]] = {
    "current": {"a", "amp", "amps", "ampere", "amperes"},
    "voltage": {"v", "volt", "volts"},
    "power": {"w", "watt", "watts"},
    "resistance": {"ohm", "ohms"},
    "apparent_power": {"va", "voltampere", "volt_ampere", "volt_amperes", "volt_ampere"},
    "reactive_power": {"var", "vars"},
    "phase": {"deg", "degree", "degrees", "\u00b0"},
}
_UNIT_KIND_LABEL = {
    "current": "ampere (A)",
    "voltage": "volt (V)",
    "power": "watt (W)",
    "resistance": "ohm",
    "apparent_power": "volt-ampere (VA)",
    "reactive_power": "var",
    "phase": "degree (deg)",
}


def _normalize_unit(unit: str) -> str:
    u = unit.strip()
    for token in ("\u03a9", "\u2126", "\u03c9", "\u212b"):
        u = u.replace(token, "ohm")
    return u.lower().replace(" ", "").strip()


def _add_issue(ctx: dict[str, Any], code: str, field: str, detail: str) -> None:
    ctx["issues"].append({"code": code, "field": field, "detail": detail})


def _validate_unit(unit: Any, kind: str, field: str, ctx: dict[str, Any]) -> bool:
    """Validate an explicit unit declaration.  Missing unit = SI implied by key."""
    if unit is None:
        return True
    if not isinstance(unit, str):
        _add_issue(ctx, "wrong_unit", field, f"unit declaration {unit!r} is not a string")
        return False
    norm = _normalize_unit(unit)
    allowed = _SI_UNITS.get(kind, set())
    if norm in allowed:
        return True
    _add_issue(
        ctx,
        "wrong_unit",
        field,
        f"declared unit {unit!r} is not SI {_UNIT_KIND_LABEL.get(kind, kind)}; non-SI units are rejected, not silently converted",
    )
    return False


def _parse_real(
    raw: Any,
    field: str,
    unit_kind: str | None,
    ctx: dict[str, Any],
    *,
    positive: bool = False,
) -> float | None:
    """Parse a real scalar (number or {'value': x, 'unit': '...'})."""
    if isinstance(raw, dict):
        norm = {_norm_key(k): v for k, v in raw.items()}
        unit = norm.get("unit", norm.get("units"))
        if unit is not None and unit_kind is not None:
            if not _validate_unit(unit, unit_kind, field, ctx):
                return None
        if "value" in norm:
            raw = norm["value"]
        elif "val" in norm:
            raw = norm["val"]
        else:
            _add_issue(ctx, "incomplete_value", field, f"object {sorted(raw.keys())} has no 'value'")
            return None
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        _add_issue(ctx, "non_finite_or_invalid_value", field, f"expected a finite number, got {raw!r}")
        return None
    value = float(raw)
    if not math.isfinite(value):
        _add_issue(ctx, "non_finite_value", field, f"value {raw!r} is not finite")
        return None
    if positive and value <= 0.0:
        _add_issue(ctx, "non_positive_value", field, f"value {value!r} must be > 0")
        return None
    return value


_REAL_KEYS = ("real", "re", "real_part")
_IMAG_KEYS = ("imag", "im", "imag_part", "imaginary")
_MAG_KEYS = ("magnitude", "mag", "abs", "modulus", "amplitude")
_PHASE_DEG_KEYS = ("phase_deg", "angle_deg", "angle_degrees", "phase", "angle", "phase_degrees")
_PHASE_RAD_KEYS = ("phase_rad", "angle_rad")


def _parse_complex(raw: Any, field: str, unit_kind: str, ctx: dict[str, Any]) -> complex | None:
    """Parse a complex value as {real, imag} or {magnitude, phase_deg} (SI units only)."""
    if isinstance(raw, bool):
        _add_issue(ctx, "non_finite_or_invalid_value", field, f"expected complex value, got bool {raw!r}")
        return None
    if isinstance(raw, (int, float)):
        if not math.isfinite(float(raw)):
            _add_issue(ctx, "non_finite_value", field, f"value {raw!r} is not finite")
            return None
        return complex(float(raw), 0.0)
    if not isinstance(raw, dict):
        _add_issue(
            ctx,
            "non_finite_or_invalid_value",
            field,
            f"expected complex object {{real, imag}} or {{magnitude, phase_deg}}, got {raw!r}",
        )
        return None
    norm = {_norm_key(k): v for k, v in raw.items()}
    unit = norm.get("unit", norm.get("units"))
    if unit is not None and not _validate_unit(unit, unit_kind, field, ctx):
        return None
    p_unit = norm.get("phase_unit", norm.get("angle_unit"))
    if p_unit is not None:
        if not isinstance(p_unit, str) or _normalize_unit(p_unit) not in {
            "deg", "degree", "degrees", "\u00b0", "rad", "radian", "radians",
        }:
            _add_issue(ctx, "wrong_unit", field + ".phase_unit", f"unsupported phase unit {p_unit!r}")
            return None

    z_rect: complex | None = None
    rect_pair = None
    for rk, ik in zip(_REAL_KEYS, _IMAG_KEYS):
        if rk in norm or ik in norm:
            rect_pair = (rk, ik)
            break
    if rect_pair is not None:
        rk, ik = rect_pair
        if rk not in norm or ik not in norm:
            _add_issue(
                ctx,
                "incomplete_complex_value",
                field,
                f"both '{rk}' and '{ik}' are required (keys: {sorted(raw.keys())})",
            )
            return None
        rv, iv = norm[rk], norm[ik]
        if not (_is_finite_number(rv) and _is_finite_number(iv)):
            numeric_bad = [
                v for v in (rv, iv)
                if not _is_finite_number(v) and _is_number(v)
            ]
            non_numeric_bad = [
                v for v in (rv, iv)
                if not _is_finite_number(v) and not _is_number(v)
            ]
            code = "non_finite_or_invalid_value" if non_numeric_bad else "non_finite_value"
            _add_issue(
                ctx,
                code,
                field,
                f"real/imag parts must be finite numbers, got {rv!r}/{iv!r}",
            )
            return None
        z_rect = complex(float(rv), float(iv))

    mag_key = next((k for k in _MAG_KEYS if k in norm), None)
    ph_deg_key = next((k for k in _PHASE_DEG_KEYS if k in norm), None)
    ph_rad_key = next((k for k in _PHASE_RAD_KEYS if k in norm), None)
    mag_val: float | None = None
    if mag_key is not None:
        mv = norm[mag_key]
        if not _is_finite_number(mv):
            _add_issue(ctx, "non_finite_or_invalid_value", f"{field}.{mag_key}", f"magnitude must be finite, got {mv!r}")
            return None
        mag_val = float(mv)
        if mag_val < 0.0:
            _add_issue(ctx, "non_finite_or_invalid_value", f"{field}.{mag_key}", f"magnitude must be >= 0, got {mv!r}")
            return None
    phase_deg_val: float | None = None
    if ph_deg_key is not None:
        pv = norm[ph_deg_key]
        if not _is_finite_number(pv):
            _add_issue(ctx, "non_finite_or_invalid_value", f"{field}.{ph_deg_key}", f"phase must be finite, got {pv!r}")
            return None
        phase_deg_val = float(pv)
    if ph_rad_key is not None:
        pv = norm[ph_rad_key]
        if not _is_finite_number(pv):
            _add_issue(ctx, "non_finite_or_invalid_value", f"{field}.{ph_rad_key}", f"phase must be finite, got {pv!r}")
            return None
        if phase_deg_val is not None:
            _add_issue(ctx, "incomplete_complex_value", field, "both phase_deg and phase_rad provided")
            return None
        phase_deg_val = math.degrees(float(pv))

    z_polar: complex | None = None
    if mag_val is not None and phase_deg_val is not None:
        z_polar = complex(
            mag_val * math.cos(math.radians(phase_deg_val)),
            mag_val * math.sin(math.radians(phase_deg_val)),
        )
    if z_rect is not None and z_polar is not None:
        tol = 1e-6 * max(1.0, abs(z_rect), abs(z_polar))
        if abs(z_rect - z_polar) > tol:
            _add_issue(
                ctx,
                "inconsistent_complex_representation",
                field,
                f"real/imag {z_rect!r} inconsistent with magnitude/phase {z_polar!r}",
            )
            return None
        return z_rect
    if z_rect is not None:
        if mag_val is not None and abs(abs(z_rect) - mag_val) > 1e-6 * max(1.0, abs(z_rect)):
            _add_issue(
                ctx,
                "inconsistent_complex_representation",
                field,
                f"magnitude {mag_val!r} != |z| {abs(z_rect)!r}",
            )
            return None
        if phase_deg_val is not None and abs(z_rect) > 1e-15:
            ang = math.degrees(math.atan2(z_rect.imag, z_rect.real))
            if abs(_wrap_deg(ang - phase_deg_val)) > 1e-4:
                _add_issue(
                    ctx,
                    "inconsistent_complex_representation",
                    field,
                    f"phase {phase_deg_val!r} deg != angle(z) {ang!r} deg",
                )
                return None
        return z_rect
    if z_polar is not None:
        return z_polar
    _add_issue(
        ctx,
        "incomplete_complex_value",
        field,
        f"expected {{real, imag}} or {{magnitude, phase_deg}}; got keys {sorted(raw.keys())}",
    )
    return None


def _normalize_solution_type(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    low = re.sub(r"[^a-z0-9]+", "_", value.strip().lower()).strip("_")
    if any(tok in low for tok in ("eddy", "ac_magnetic", "ac_magnetics", "magnetic_ac")):
        return SOLUTION_EDDY
    if any(tok in low for tok in ("dc_conduction", "dcconduction", "dc_ohmic", "ohmic_conduction")):
        return SOLUTION_DC
    if low in {"dc", "conduction", "direct_current"}:
        return SOLUTION_DC
    return None


def _normalize_convention(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    low = value.strip().lower()
    if "peak" in low:
        return CONV_PEAK
    if "rms" in low:
        return CONV_RMS
    tokens = re.sub(r"[^a-z0-9]+", "_", low).strip("_").split("_")
    if "dc" in tokens or low.startswith("dc"):
        return CONV_DC
    return None


# ---------------------------------------------------------------------------
# Terminal balance calculator
# ---------------------------------------------------------------------------


def _finalize_balance(
    ctx: dict[str, Any],
    checks: list[dict[str, Any]],
    recomputed: dict[str, Any],
    th: dict[str, float],
    *,
    mode: str | None = None,
    convention: str | None = None,
) -> dict[str, Any]:
    schema_issues = list(ctx["issues"])
    schema_check: dict[str, Any] = {
        "id": "input_schema_and_units",
        "required": True,
        "status": STATUS_FAIL if schema_issues else STATUS_PASS,
    }
    if schema_issues:
        schema_check["observed"] = _clean({"issues": schema_issues})
        schema_check["reason"] = "; ".join(f"{i['field']}: {i['detail']}" for i in schema_issues[:4])
    else:
        schema_check["observed"] = {"issues": [], "si_units": True, "finite_values": True, "well_formed_complex": True}
    all_checks = [schema_check] + checks
    failed = [c["id"] for c in all_checks if c["status"] == STATUS_FAIL]
    ne_required = [c["id"] for c in all_checks if c["status"] == STATUS_NE and c["required"]]
    if failed:
        status, verdict = STATUS_FAIL, VERDICT_FAIL
        summary = f"FAIL: {len(failed)} check(s) failed ({', '.join(failed[:4])})"
    elif ne_required:
        status, verdict = STATUS_INSUFFICIENT, VERDICT_UNVERIFIED
        summary = (
            "INSUFFICIENT_TERMINAL_EVIDENCE: required terminal evidence missing for "
            f"{len(ne_required)} check(s) ({', '.join(ne_required[:6])})"
        )
    else:
        status, verdict = STATUS_PASS, VERDICT_PASS
        summary = "PASS: terminal current, complex power, loss and resistance balance checks all passed"
    missing_fields = list(dict.fromkeys(ctx["missing"]))
    return {
        "status": status,
        "verdict": verdict,
        "summary": summary,
        "solution_mode": mode,
        "declared_convention_normalized": convention,
        "checks_total": len(all_checks),
        "failed_checks": failed,
        "not_evaluable_required_checks": ne_required,
        "missing_fields": missing_fields,
        "issues": _clean(ctx["issues"]),
        "checks": all_checks,
        "recomputed": _clean(recomputed),
        "thresholds": dict(th),
    }


def evaluate_terminal_balance(evidence: Any, thresholds: dict[str, Any] | None = None) -> dict[str, Any]:
    """Evaluate terminal current / complex power / loss balance on canonical evidence.

    Pure function: never reads files, never launches a solver.  See module
    docstring for the input schema, sign convention and status vocabulary.
    """
    th = dict(DEFAULT_THRESHOLDS)
    if thresholds:
        th.update(thresholds)
    ctx: dict[str, Any] = {"issues": [], "missing": []}
    checks: list[dict[str, Any]] = []
    recomputed: dict[str, Any] = {}

    def add_check(
        cid: str,
        status: str,
        required: bool = True,
        observed: Any = None,
        reason: str | None = None,
        threshold: str | None = None,
    ) -> dict[str, Any]:
        entry: dict[str, Any] = {"id": cid, "required": bool(required), "status": status}
        if observed is not None:
            entry["observed"] = _clean(observed)
        if threshold is not None:
            entry["threshold"] = threshold
        if reason is not None:
            entry["reason"] = str(reason)
        checks.append(entry)
        return entry

    if not isinstance(evidence, dict):
        _add_issue(ctx, "invalid_evidence", "$", "terminal evidence must be a JSON object")
        return _finalize_balance(ctx, checks, recomputed, th)

    # ---- optional top-level units block -----------------------------------
    units = evidence.get("units")
    if units is not None:
        if not isinstance(units, dict):
            _add_issue(ctx, "invalid_units_block", "units", "units must be an object mapping quantity kind to SI unit")
        else:
            kind_by_key = {
                "current": "current", "current_a": "current",
                "voltage": "voltage", "voltage_v": "voltage",
                "power": "power", "power_w": "power",
                "resistance": "resistance", "resistance_ohm": "resistance",
                "complex_power": "apparent_power", "apparent_power": "apparent_power",
                "apparent_power_va": "apparent_power",
                "reactive_power": "reactive_power", "reactive_power_var": "reactive_power",
                "phase": "phase", "phase_deg": "phase",
            }
            for k, v in units.items():
                kind = kind_by_key.get(_norm_key(k))
                if kind is not None:
                    _validate_unit(v, kind, f"units.{k}", ctx)

    # ---- solution type / excitation convention ----------------------------
    st_raw = evidence.get("solution_type")
    st: str | None = None
    if st_raw is None:
        ctx["missing"].append("solution_type")
    else:
        st = _normalize_solution_type(st_raw)
        if st is None:
            _add_issue(
                ctx,
                "unsupported_solution_type",
                "solution_type",
                f"unrecognized solution_type {st_raw!r}; expected 'EddyCurrent' or 'DC Conduction'",
            )

    exc_raw = evidence.get("excitation")
    i_ref: float | None = None
    conv: str | None = None
    conv_raw: Any = None
    if exc_raw is None:
        ctx["missing"].append("excitation.current_a")
        ctx["missing"].append("excitation.convention")
    elif not isinstance(exc_raw, dict):
        _add_issue(ctx, "invalid_excitation", "excitation", "excitation must be an object with current_a and convention")
    else:
        if exc_raw.get("current_a") is None:
            ctx["missing"].append("excitation.current_a")
        else:
            i_ref = _parse_real(exc_raw.get("current_a"), "excitation.current_a", "current", ctx, positive=True)
        conv_raw = exc_raw.get("convention")
        if conv_raw is None:
            conv_raw = exc_raw.get("amplitude_convention")
        if conv_raw is None:
            ctx["missing"].append("excitation.convention")
        else:
            conv = _normalize_convention(conv_raw)
            if conv is None:
                _add_issue(
                    ctx,
                    "unsupported_convention",
                    "excitation.convention",
                    f"unrecognized convention {conv_raw!r}; expected peak_phasor / rms / dc",
                )

    # ---- solid loss -------------------------------------------------------
    loss: float | None = None
    if evidence.get("solid_loss_w") is None:
        ctx["missing"].append("solid_loss_w")
    else:
        loss = _parse_real(evidence.get("solid_loss_w"), "solid_loss_w", "power", ctx, positive=True)

    # ---- reported quantities ---------------------------------------------
    r_rep: float | None = None
    if evidence.get("reported_resistance_ohm") is not None:
        r_rep = _parse_real(evidence["reported_resistance_ohm"], "reported_resistance_ohm", "resistance", ctx, positive=True)

    s_rep: complex | None = None
    if evidence.get("reported_complex_power_va") is not None:
        s_rep = _parse_complex(evidence["reported_complex_power_va"], "reported_complex_power_va", "apparent_power", ctx)

    phase_rep: float | None = None
    if evidence.get("power_phase_deg") is not None:
        phase_rep = _parse_real(evidence["power_phase_deg"], "power_phase_deg", "phase", ctx)

    p_poynt: float | None = None
    if evidence.get("poynting_power_w") is not None:
        p_poynt = _parse_real(evidence["poynting_power_w"], "poynting_power_w", "power", ctx)

    # ---- terminals ---------------------------------------------------------
    terminals_raw = evidence.get("terminals")
    terminals: list[dict[str, Any]] = []
    terminals_ok = False
    if terminals_raw is None:
        ctx["missing"].append("terminals[] (per-terminal complex currents)")
        ctx["missing"].append("terminals[].voltage_v or voltage_drop_v")
    elif not isinstance(terminals_raw, list):
        _add_issue(ctx, "invalid_terminals", "terminals", "terminals must be a list of terminal objects")
    elif len(terminals_raw) < 2:
        ctx["missing"].append("terminals[] with >= 2 terminals (inlet and outlet)")
    else:
        all_curr = True
        for idx, t in enumerate(terminals_raw):
            if not isinstance(t, dict):
                _add_issue(ctx, "invalid_terminal_entry", f"terminals[{idx}]", "terminal entry must be an object")
                all_curr = False
                continue
            tname = t.get("name") or t.get("terminal") or f"T{idx}"
            cur_raw = t.get("current_a")
            if cur_raw is None and "current" in t:
                cur_raw = t.get("current")
            if cur_raw is None:
                ctx["missing"].append(f"terminals[{tname}].current_a")
                cur = None
                all_curr = False
            else:
                cur = _parse_complex(cur_raw, f"terminals[{tname}].current_a", "current", ctx)
                if cur is None:
                    all_curr = False
            vol_raw = t.get("voltage_v")
            if vol_raw is None and "voltage" in t:
                vol_raw = t.get("voltage")
            vol = None
            if vol_raw is not None:
                vol = _parse_complex(vol_raw, f"terminals[{tname}].voltage_v", "voltage", ctx)
            terminals.append({"name": str(tname), "current": cur, "voltage": vol})
        terminals_ok = len(terminals) >= 2 and all_curr

    vdrop: complex | None = None
    if evidence.get("voltage_drop_v") is not None:
        vdrop = _parse_complex(evidence["voltage_drop_v"], "voltage_drop_v", "voltage", ctx)
    all_voltages = terminals_ok and all(t["voltage"] is not None for t in terminals)
    has_voltage = all_voltages or vdrop is not None
    if (
        isinstance(terminals_raw, list)
        and len(terminals_raw) >= 2
        and terminals_ok
        and not has_voltage
    ):
        ctx["missing"].append("terminals[].voltage_v or voltage_drop_v")

    # ---- multi-conductor ports --------------------------------------------
    ports_raw = evidence.get("ports")
    ports: list[dict[str, Any]] = []
    ports_requested = isinstance(ports_raw, list) and len(ports_raw) > 0
    ports_ok = False
    if ports_raw is not None and not isinstance(ports_raw, list):
        _add_issue(ctx, "invalid_ports", "ports", "ports must be a list")
    elif ports_requested:
        ok = True
        for idx, p in enumerate(ports_raw):
            if not isinstance(p, dict):
                _add_issue(ctx, "invalid_port_entry", f"ports[{idx}]", "port entry must be an object")
                ok = False
                continue
            pid = str(p.get("port_id") or p.get("name") or f"P{idx}")
            turns: float | None = None
            if p.get("turns") is None:
                ctx["missing"].append(f"ports[{pid}].turns")
                ok = False
            else:
                turns = _parse_real(p.get("turns"), f"ports[{pid}].turns", None, ctx)
                if turns is None:
                    ok = False
                elif turns == 0.0:
                    _add_issue(ctx, "non_positive_value", f"ports[{pid}].turns", "turns must be non-zero")
                    ok = False
            pol_raw = p.get("polarity")
            pol: int | None = None
            if pol_raw is None:
                ctx["missing"].append(f"ports[{pid}].polarity")
                ok = False
            elif _is_finite_number(pol_raw) and float(pol_raw) in (1.0, -1.0):
                pol = int(float(pol_raw))
            else:
                _add_issue(ctx, "invalid_polarity", f"ports[{pid}].polarity", f"polarity must be +1 or -1, got {pol_raw!r}")
                ok = False
            cur: complex | None = None
            if p.get("current_a") is None:
                ctx["missing"].append(f"ports[{pid}].current_a")
                ok = False
            else:
                cur = _parse_complex(p.get("current_a"), f"ports[{pid}].current_a", "current", ctx)
                if cur is None:
                    ok = False
            ports.append({"port_id": pid, "turns": turns, "polarity": pol, "current": cur})
        ports_ok = ok and len(ports) >= 2

    # ---- optional DC reference (peak-phasor vs DC loss ratio) -------------
    dc_ref = evidence.get("dc_reference")
    dc_loss: float | None = None
    dc_i: float | None = None
    dc_ref_requested = isinstance(dc_ref, dict)
    if dc_ref is not None and not isinstance(dc_ref, dict):
        _add_issue(ctx, "invalid_dc_reference", "dc_reference", "dc_reference must be an object with solid_loss_w and current_a")
    elif dc_ref_requested:
        if dc_ref.get("solid_loss_w") is None:
            ctx["missing"].append("dc_reference.solid_loss_w")
        else:
            dc_loss = _parse_real(dc_ref.get("solid_loss_w"), "dc_reference.solid_loss_w", "power", ctx, positive=True)
        if dc_ref.get("current_a") is None:
            ctx["missing"].append("dc_reference.current_a")
        else:
            dc_i = _parse_real(dc_ref.get("current_a"), "dc_reference.current_a", "current", ctx, positive=True)

    # ---- flat reported scalar fields (optional supporting evidence) -------
    flat_kcl: float | None = None
    if evidence.get("reported_kcl_relative_imbalance") is not None:
        flat_kcl = _parse_real(
            evidence["reported_kcl_relative_imbalance"], "reported_kcl_relative_imbalance", None, ctx
        )
    flat_sum: float | None = None
    if evidence.get("reported_terminal_current_sum_a") is not None:
        flat_sum = _parse_real(
            evidence["reported_terminal_current_sum_a"], "reported_terminal_current_sum_a", "current", ctx
        )
    flat_p: float | None = None
    if evidence.get("reported_terminal_active_power_w") is not None:
        flat_p = _parse_real(
            evidence["reported_terminal_active_power_w"], "reported_terminal_active_power_w", "power", ctx
        )
    if evidence.get("reported_net_ampturn_a_turns") is not None:
        flat_at = _parse_real(evidence["reported_net_ampturn_a_turns"], "reported_net_ampturn_a_turns", None, ctx)
        if flat_at is not None:
            recomputed["reported_net_ampturn_a_turns"] = flat_at

    # ---- convention / factor mapping --------------------------------------
    factor: float | None = None
    k_expected: float | None = None
    conv_problem: str | None = None
    if st == SOLUTION_EDDY and conv == CONV_PEAK:
        factor, k_expected = 0.5, 2.0
    elif st == SOLUTION_EDDY and conv == CONV_RMS:
        factor, k_expected = 1.0, 1.0
    elif st == SOLUTION_DC and conv == CONV_DC:
        factor, k_expected = 1.0, 1.0
    elif st is None or conv is None:
        conv_problem = "solution_type or excitation.convention missing"
    elif st == SOLUTION_DC and conv in (CONV_PEAK, CONV_RMS):
        conv_problem = (
            f"DC Conduction must declare convention 'dc' (no peak/RMS factor and no 0.5 factor); got {conv_raw!r}"
        )
    elif st == SOLUTION_EDDY and conv == CONV_DC:
        conv_problem = f"EddyCurrent cannot declare convention 'dc'; got {conv_raw!r}"
    else:
        conv_problem = f"inconsistent solution_type / convention: {st_raw!r} / {conv_raw!r}"

    conv_fields_bad = any(i["field"] in ("solution_type", "excitation.convention") for i in ctx["issues"])
    conv_threshold = (
        "EddyCurrent -> peak_phasor (complex power factor 0.5, k=2) or rms (factor 1.0, k=1); "
        "DC Conduction -> dc (factor 1.0, k=1)"
    )
    if conv_fields_bad:
        add_check(
            "convention_declared", STATUS_NE, True,
            {"solution_type": st, "declared_convention_raw": conv_raw},
            "solution_type / excitation.convention invalid (see input_schema_and_units)", conv_threshold,
        )
    elif conv_problem:
        if factor is None and st is not None and conv is not None and (st in (SOLUTION_EDDY, SOLUTION_DC)):
            add_check(
                "convention_declared", STATUS_FAIL, True,
                {"solution_type": st, "declared_convention_raw": conv_raw, "normalized_convention": conv},
                conv_problem, conv_threshold,
            )
        else:
            add_check(
                "convention_declared", STATUS_NE, True,
                {"solution_type": st, "declared_convention_raw": conv_raw},
                conv_problem, conv_threshold,
            )
    else:
        add_check(
            "convention_declared", STATUS_PASS, True,
            {
                "solution_type": st,
                "declared_convention_raw": conv_raw,
                "normalized_convention": conv,
                "complex_power_factor": factor,
                "expected_loss_to_resistance_factor_k": k_expected,
            },
            None, conv_threshold,
        )

    # ---- finite positive base values --------------------------------------
    if i_ref is None or loss is None:
        add_check(
            "values_finite_positive", STATUS_NE, True,
            {"excitation_current_a": i_ref, "solid_loss_w": loss},
            "excitation.current_a and solid_loss_w must be finite positive numbers",
            "excitation current finite > 0; solid loss finite > 0",
        )
    else:
        add_check(
            "values_finite_positive", STATUS_PASS, True,
            {"excitation_current_a": i_ref, "solid_loss_w": loss}, None,
            "excitation current finite > 0; solid loss finite > 0",
        )

    # ---- R_loss = P_solid / (factor * I_ref^2) ----------------------------
    r_loss: float | None = None
    if factor is not None and i_ref is not None and loss is not None:
        r_loss = loss / (factor * i_ref * i_ref)
        recomputed["r_loss_from_solid_loss_ohm"] = r_loss
        add_check(
            "r_loss_recompute", STATUS_PASS, True,
            {"r_loss_ohm": r_loss, "solid_loss_w": loss, "excitation_current_a": i_ref, "factor": factor},
            None,
            "R_loss = P_solid / (factor * I_ref^2); factor 0.5 peak phasor -> 2*P_solid/I_peak^2, 1.0 rms/dc",
        )
    else:
        add_check(
            "r_loss_recompute", STATUS_NE, True, None,
            "needs valid solution_type + convention + excitation.current_a + solid_loss_w",
            "R_loss = P_solid / (factor * I_ref^2)",
        )

    # ---- reported resistance vs R_loss ------------------------------------
    k_implied: float | None = None
    if r_loss is not None and r_rep is not None and i_ref is not None and loss is not None and loss > 0:
        k_implied = r_rep * i_ref * i_ref / loss
        recomputed["implied_factor_k_from_reported_r"] = k_implied
    if r_rep is None:
        add_check(
            "loss_vs_reported_resistance", STATUS_NE, False, {"reported_resistance_ohm": None},
            "reported_resistance_ohm not supplied (optional cross-check vs R_loss)",
            f"|R_reported - R_loss| / max <= {th['reported_resistance_relative_tol']}",
        )
    elif r_loss is None or i_ref is None or loss is None:
        add_check(
            "loss_vs_reported_resistance", STATUS_NE, True, {"reported_resistance_ohm": r_rep},
            "R_loss not computable because required inputs are missing or invalid",
            f"|R_reported - R_loss| / max <= {th['reported_resistance_relative_tol']}",
        )
    else:
        rel = _rel_diff(r_rep, r_loss)
        recomputed["r_reported_vs_loss_relative_diff"] = rel
        ok = rel <= th["reported_resistance_relative_tol"]
        add_check(
            "loss_vs_reported_resistance", STATUS_PASS if ok else STATUS_FAIL, True,
            {"reported_resistance_ohm": r_rep, "r_loss_ohm": r_loss, "relative_difference": rel},
            None if ok else (
                f"reported resistance {r_rep!r} ohm != R_loss {r_loss!r} ohm "
                f"(relative diff {rel:.4g} > {th['reported_resistance_relative_tol']}); "
                "typical cause: mOhm entered as ohm, mW/W unit slip or wrong loss factor"
            ),
            f"|R_reported - R_loss| / max(|R_reported|, |R_loss|) <= {th['reported_resistance_relative_tol']}",
        )

    # ---- peak / RMS / dc convention factor consistency --------------------
    if r_rep is None and s_rep is None:
        add_check(
            "peak_rms_convention_consistency", STATUS_NE, True, {"declared_convention": conv},
            "no reported resistance or reported complex power to verify the declared peak/RMS/dc factor against P_solid and I_ref",
            f"implied k = R_reported*I_ref^2/P_solid must equal {k_expected} within {th['convention_factor_relative_tol']} relative",
        )
    elif r_rep is not None:
        if k_implied is None or k_expected is None or i_ref is None or loss is None:
            add_check(
                "peak_rms_convention_consistency", STATUS_NE, True, {"declared_convention": conv},
                "cannot compute implied factor k = R_reported*I_ref^2/P_solid because inputs are missing or invalid",
                f"implied k = R_reported*I_ref^2/P_solid must equal {k_expected} within {th['convention_factor_relative_tol']} relative",
            )
        else:
            rel_k = abs(k_implied - k_expected) / k_expected
            ok = rel_k <= th["convention_factor_relative_tol"]
            add_check(
                "peak_rms_convention_consistency", STATUS_PASS if ok else STATUS_FAIL, True,
                {
                    "declared_convention": conv,
                    "expected_factor_k": k_expected,
                    "implied_factor_k": k_implied,
                    "relative_difference": rel_k,
                    "formula": "k = R_reported * I_ref^2 / P_solid",
                },
                None if ok else (
                    f"declared convention {conv!r} requires factor k={k_expected}, but reported R implies "
                    f"k={k_implied:.6g} (peak/RMS convention swap or unit-scale error)"
                ),
                f"|k_implied - k_expected| / k_expected <= {th['convention_factor_relative_tol']}",
            )
    else:
        # only reported complex power available
        if loss is None or k_expected is None:
            add_check(
                "peak_rms_convention_consistency", STATUS_NE, True, {"declared_convention": conv},
                "reported complex power present but solid_loss_w / convention factor unavailable",
                f"Re(S_reported) vs P_solid consistent with factor k={k_expected}",
            )
        else:
            p_rep = s_rep.real
            rel_p = abs(p_rep - loss) / max(abs(loss), 1e-300)
            ok = rel_p <= th["terminal_power_vs_solid_loss_relative_diff_max"]
            add_check(
                "peak_rms_convention_consistency", STATUS_PASS if ok else STATUS_FAIL, True,
                {
                    "declared_convention": conv,
                    "expected_factor_k": k_expected,
                    "reported_complex_power_va": s_rep,
                    "solid_loss_w": loss,
                    "relative_difference": rel_p,
                },
                None if ok else (
                    f"reported Re(S)={p_rep:.6g} W does not match solid_loss_w={loss:.6g} W under declared "
                    f"convention {conv!r} (relative diff {rel_p:.4g}); check peak/RMS factor (0.5 vs 1.0) and mW/W units"
                ),
                f"Re(S_reported) vs P_solid within {th['terminal_power_vs_solid_loss_relative_diff_max']} relative",
            )

    # ---- KCL: terminal currents sum to zero -------------------------------
    currents_ok = terminals_ok and all(t["current"] is not None for t in terminals) and len(terminals) >= 2
    i_scale: float | None = i_ref
    if i_scale is None and currents_ok:
        mags = [abs(t["current"]) for t in terminals]
        i_scale = max(mags) if mags else None
    if not currents_ok:
        add_check(
            "kcl_terminal_current_sum", STATUS_NE, True, None,
            "per-terminal complex current phasors missing; cannot recompute sum(I_k) / I_ref",
            f"|sum_k I_k| / I_ref <= {th['kcl_relative_imbalance_max']} (I_k entering conductor body)",
        )
    elif i_scale is None or i_scale <= 0:
        add_check(
            "kcl_terminal_current_sum", STATUS_NE, True, None,
            "reference current I_ref (excitation.current_a) missing or non-positive",
            f"|sum_k I_k| / I_ref <= {th['kcl_relative_imbalance_max']}",
        )
    else:
        sum_i = sum((t["current"] for t in terminals), complex(0.0, 0.0))
        kcl_rel = abs(sum_i) / i_scale
        ok = kcl_rel <= th["kcl_relative_imbalance_max"]
        recomputed["kcl_sum_a"] = sum_i
        recomputed["kcl_relative_imbalance"] = kcl_rel
        add_check(
            "kcl_terminal_current_sum", STATUS_PASS if ok else STATUS_FAIL, True,
            {
                "sum_current_a": sum_i,
                "abs_sum_a": abs(sum_i),
                "reference_current_a": i_scale,
                "kcl_relative_imbalance": kcl_rel,
                "terminal_currents": [{"name": t["name"], "current_a": t["current"]} for t in terminals],
            },
            None if ok else (
                f"terminal currents do not sum to zero: |sum_k I_k| / I_ref = {kcl_rel:.6g} > "
                f"{th['kcl_relative_imbalance_max']}"
            ),
            f"|sum_k I_k| / I_ref <= {th['kcl_relative_imbalance_max']} (I_k entering conductor body, or all outward-normal)",
        )

    # ---- terminal current magnitudes vs I_ref (2-terminal single path) ---
    single_path = currents_ok and len(terminals) == 2 and not ports_requested
    mag_threshold = f"each ||I_k| - I_ref| / I_ref <= {th['terminal_current_magnitude_relative_tol']} (2-terminal single path only)"
    if not single_path:
        if currents_ok:
            add_check(
                "terminal_current_magnitude_vs_reference", STATUS_NA, False,
                {"n_terminals": len(terminals), "ports_present": ports_requested},
                "multi-terminal/port topology: individual terminal magnitudes are not gated against I_ref; KCL sum and port checks apply",
                mag_threshold,
            )
        else:
            add_check(
                "terminal_current_magnitude_vs_reference", STATUS_NE, True, None,
                "terminal current phasors missing", mag_threshold,
            )
    elif i_ref is None:
        add_check(
            "terminal_current_magnitude_vs_reference", STATUS_NE, True, None,
            "I_ref (excitation.current_a) missing or invalid", mag_threshold,
        )
    else:
        mags = [{"name": t["name"], "abs_current_a": abs(t["current"])} for t in terminals]
        dev = max(abs(m["abs_current_a"] - i_ref) / i_ref for m in mags)
        ok = dev <= th["terminal_current_magnitude_relative_tol"]
        recomputed["terminal_current_magnitude_max_relative_deviation"] = dev
        add_check(
            "terminal_current_magnitude_vs_reference", STATUS_PASS if ok else STATUS_FAIL, True,
            {"reference_current_a": i_ref, "terminals": mags, "max_relative_deviation": dev},
            None if ok else (
                f"terminal current magnitude deviates from I_ref={i_ref!r} A by {dev:.6g} > "
                f"{th['terminal_current_magnitude_relative_tol']}"
            ),
            mag_threshold,
        )

    # ---- terminal complex power S_in = factor * sum V_k conj(I_k) ---------
    s_calc: complex | None = None
    p_calc: float | None = None
    q_calc: float | None = None
    r_from_v: float | None = None
    x_from_v: float | None = None
    if currents_ok and factor is not None:
        if all_voltages:
            s_calc = factor * sum((t["voltage"] * t["current"].conjugate() for t in terminals), complex(0.0, 0.0))
        elif vdrop is not None:
            s_calc = factor * vdrop * terminals[0]["current"].conjugate()
    if s_calc is not None:
        p_calc, q_calc = s_calc.real, s_calc.imag
        recomputed["s_in_complex_va"] = s_calc
        recomputed["p_terminal_w"] = p_calc
        recomputed["q_terminal_var"] = q_calc
        if i_ref is not None and factor is not None and factor > 0:
            z_ref = s_calc / (factor * i_ref * i_ref)
            r_from_v, x_from_v = z_ref.real, z_ref.imag
            recomputed["r_from_voltage_ohm"] = r_from_v
            recomputed["x_from_voltage_ohm"] = x_from_v

    s_for_power = s_calc if s_calc is not None else s_rep
    pow_threshold = f"|Re(S_in) - P_solid| / P_solid <= {th['terminal_power_vs_solid_loss_relative_diff_max']} and Re(S_in) > 0"
    if s_for_power is None:
        add_check(
            "terminal_complex_power_real_vs_solid_loss", STATUS_NE, True, None,
            "terminal complex power not derivable: need terminal currents + (terminals[].voltage_v or voltage_drop_v), or reported_complex_power_va",
            pow_threshold,
        )
    elif loss is None:
        add_check("terminal_complex_power_real_vs_solid_loss", STATUS_NE, True, None, "solid_loss_w missing or invalid", pow_threshold)
    else:
        p_used = s_for_power.real
        rel_pow = abs(p_used - loss) / max(abs(loss), 1e-300)
        source_label = (
            "derived: factor * sum_k V_k conj(I_k)" if s_calc is not None else "reported_complex_power_va (no V/I derivation)"
        )
        ok = rel_pow <= th["terminal_power_vs_solid_loss_relative_diff_max"] and p_used > 0
        recomputed["terminal_power_relative_difference"] = rel_pow
        if ok:
            reason = None
        elif p_used <= 0:
            reason = (
                f"terminal active power Re(S)={p_used:.6g} W is not positive (sign/convention or passivity failure); "
                f"|diff|/P_solid={rel_pow:.4g}"
            )
        else:
            reason = (
                f"Re(S_in)={p_used:.6g} W != solid_loss_w={loss:.6g} W "
                f"(relative diff {rel_pow:.4g} > {th['terminal_power_vs_solid_loss_relative_diff_max']})"
            )
        add_check(
            "terminal_complex_power_real_vs_solid_loss", STATUS_PASS if ok else STATUS_FAIL, True,
            {
                "source": source_label,
                "re_terminal_power_w": p_used,
                "im_terminal_power_var": s_for_power.imag,
                "solid_loss_w": loss,
                "relative_difference": rel_pow,
            },
            reason, pow_threshold,
        )

    # ---- reported vs derived complex power --------------------------------
    if s_rep is None:
        add_check(
            "reported_complex_power_consistency", STATUS_NE, False, {"reported_complex_power_va": None},
            "reported_complex_power_va not supplied (optional cross-check)",
            f"|S_reported - S_derived| / max <= {th['reported_vs_derived_power_relative_tol']}",
        )
    elif s_calc is None:
        if loss is None:
            add_check(
                "reported_complex_power_consistency", STATUS_NE, True, None,
                "reported complex power present but neither terminal V/I nor solid_loss_w is available to compare against",
                f"|S_reported - S_derived| / max <= {th['reported_vs_derived_power_relative_tol']}",
            )
        else:
            rel = abs(s_rep.real - loss) / max(abs(loss), 1e-300)
            ok = rel <= th["reported_vs_derived_power_relative_tol"] and s_rep.real > 0
            add_check(
                "reported_complex_power_consistency", STATUS_PASS if ok else STATUS_FAIL, True,
                {"reported_complex_power_va": s_rep, "solid_loss_w": loss, "real_relative_difference": rel},
                None if ok else (
                    f"Re(S_reported)={s_rep.real:.6g} W != P_solid={loss:.6g} W (relative diff {rel:.4g}); "
                    "check 0.5 peak-phasor factor and mW/W units"
                ),
                f"Re(S_reported) vs P_solid within {th['reported_vs_derived_power_relative_tol']} relative",
            )
    else:
        denom = max(abs(s_rep), abs(s_calc), 1e-300)
        rel_complex = abs(s_rep - s_calc) / denom
        ok = rel_complex <= th["reported_vs_derived_power_relative_tol"]
        recomputed["reported_vs_derived_power_relative_diff"] = rel_complex
        add_check(
            "reported_complex_power_consistency", STATUS_PASS if ok else STATUS_FAIL, True,
            {"reported_complex_power_va": s_rep, "derived_s_in_va": s_calc, "relative_difference": rel_complex},
            None if ok else (
                f"reported S={s_rep!r} VA inconsistent with derived S=factor*sum(V*conj(I))={s_calc!r} VA "
                f"(relative diff {rel_complex:.4g}); check 0.5 peak-phasor factor, RMS-vs-peak convention or VA/W unit"
            ),
            f"|S_reported - S_derived| / max(|S_reported|, |S_derived|) <= {th['reported_vs_derived_power_relative_tol']}",
        )

    # ---- R_from_V vs R_loss ------------------------------------------------
    rv_threshold = (
        f"|R_from_V - R_loss| / max <= {th['r_from_voltage_vs_r_from_loss_relative_diff_max']} and R_from_V > 0"
    )
    if r_from_v is None or r_loss is None:
        add_check(
            "resistance_from_voltage_vs_loss", STATUS_NE, True,
            {"r_from_voltage_ohm": r_from_v, "r_loss_ohm": r_loss},
            "needs terminal currents + terminal voltages/voltage_drop_v + valid convention + I_ref + solid_loss_w",
            rv_threshold,
        )
    else:
        rel_r = abs(r_from_v - r_loss) / max(abs(r_from_v), abs(r_loss), 1e-300)
        ok = rel_r <= th["r_from_voltage_vs_r_from_loss_relative_diff_max"] and r_from_v > 0
        recomputed["r_from_voltage_vs_loss_relative_diff"] = rel_r
        if ok:
            reason = None
        elif r_from_v <= 0:
            reason = f"R_from_V={r_from_v:.6g} ohm is not positive (sign convention or non-passive data)"
        else:
            reason = (
                f"R_from_V={r_from_v:.6g} ohm != R_loss={r_loss:.6g} ohm "
                f"(relative diff {rel_r:.4g} > {th['r_from_voltage_vs_r_from_loss_relative_diff_max']})"
            )
        add_check(
            "resistance_from_voltage_vs_loss", STATUS_PASS if ok else STATUS_FAIL, True,
            {
                "r_from_voltage_ohm": r_from_v,
                "x_from_voltage_ohm": x_from_v,
                "r_loss_ohm": r_loss,
                "relative_difference": rel_r,
            },
            reason, rv_threshold,
        )

    # ---- power phase consistency ------------------------------------------
    if phase_rep is None:
        add_check(
            "terminal_power_phase_consistency", STATUS_NE, False, {"power_phase_deg": None},
            "power_phase_deg not supplied (optional cross-check)",
            f"|angle(S) - power_phase_deg| <= {th['phase_angle_tol_deg']} deg",
        )
    elif s_for_power is None:
        add_check(
            "terminal_power_phase_consistency", STATUS_NE, False, {"power_phase_deg": phase_rep},
            "power_phase_deg supplied but terminal complex power unavailable",
            f"|angle(S) - power_phase_deg| <= {th['phase_angle_tol_deg']} deg",
        )
    else:
        ang = math.degrees(math.atan2(s_for_power.imag, s_for_power.real))
        diff = abs(_wrap_deg(ang - phase_rep))
        ok = diff <= th["phase_angle_tol_deg"]
        recomputed["power_phase_calculated_deg"] = ang
        recomputed["power_phase_difference_deg"] = diff
        add_check(
            "terminal_power_phase_consistency", STATUS_PASS if ok else STATUS_FAIL, True,
            {"reported_power_phase_deg": phase_rep, "calculated_angle_s_deg": ang, "absolute_difference_deg": diff},
            None if ok else (
                f"reported power_phase_deg={phase_rep!r} != angle(S)={ang:.6g} deg (|diff|={diff:.6g} > {th['phase_angle_tol_deg']})"
            ),
            f"|angle(S) - power_phase_deg| <= {th['phase_angle_tol_deg']} deg",
        )

    # ---- net ampere-turn (multi-conductor ports) --------------------------
    at_threshold = f"|sum_p N_p*polarity_p*I_p| / sum_p |N_p*I_p| <= {th['net_ampturn_relative_tol']}"
    if not ports_requested:
        add_check(
            "net_ampturn_zero", STATUS_NA, False, {"ports_present": False},
            "no multi-conductor port data (ports[] absent); net ampere-turn check applies only when multi-conductor/multi-winding port evidence is supplied",
            at_threshold,
        )
    elif not ports_ok:
        add_check(
            "net_ampturn_zero", STATUS_NE, True, {"ports_present": True},
            "multi-conductor port entries incomplete or invalid (need >=2 ports with turns, polarity and complex current_a)",
            at_threshold,
        )
    else:
        net_at = sum((p["turns"] * p["polarity"] * p["current"] for p in ports), complex(0.0, 0.0))
        sum_abs = sum(abs(p["turns"] * p["current"]) for p in ports)
        if sum_abs > 1e-300:
            rel_at = abs(net_at) / sum_abs
        else:
            rel_at = 0.0 if abs(net_at) == 0.0 else math.inf
        ok = rel_at <= th["net_ampturn_relative_tol"]
        recomputed["net_ampturn_a_turns"] = net_at
        recomputed["net_ampturn_relative_imbalance"] = rel_at
        add_check(
            "net_ampturn_zero", STATUS_PASS if ok else STATUS_FAIL, True,
            {
                "net_ampturn_a_turns": net_at,
                "sum_abs_ni": sum_abs,
                "relative_imbalance": rel_at,
                "ports": [
                    {"port_id": p["port_id"], "turns": p["turns"], "polarity": p["polarity"], "current_a": p["current"]}
                    for p in ports
                ],
            },
            None if ok else (
                f"net ampere-turn |sum N*polarity*I| / sum|N*I| = {rel_at:.6g} > {th['net_ampturn_relative_tol']} "
                f"(net={net_at!r} A-turns)"
            ),
            at_threshold,
        )

    # ---- DC imaginary component -------------------------------------------
    dc_imag_threshold = "|Im(X)| <= 1e-9 * max(1, |Re(X)|) for DC terminal currents and voltages"
    if st != SOLUTION_DC:
        add_check(
            "dc_imaginary_component_zero", STATUS_NA, False, {"solution_type": st},
            "only applicable to DC Conduction evidence", dc_imag_threshold,
        )
    else:
        offenders: list[dict[str, Any]] = []
        max_imag = 0.0
        if currents_ok:
            for t in terminals:
                for kind, z in (("current_a", t["current"]), ("voltage_v", t["voltage"])):
                    if z is None:
                        continue
                    lim = th["dc_imaginary_relative_tol"] * max(1.0, abs(z.real))
                    max_imag = max(max_imag, abs(z.imag))
                    if abs(z.imag) > lim:
                        offenders.append({"terminal": t["name"], "quantity": kind, "value": z})
        if vdrop is not None:
            lim = th["dc_imaginary_relative_tol"] * max(1.0, abs(vdrop.real))
            max_imag = max(max_imag, abs(vdrop.imag))
            if abs(vdrop.imag) > lim:
                offenders.append({"terminal": "voltage_drop_v", "quantity": "voltage_drop_v", "value": vdrop})
        if not currents_ok and vdrop is None:
            add_check(
                "dc_imaginary_component_zero", STATUS_NE, True, None,
                "no DC terminal currents/voltages supplied", dc_imag_threshold,
            )
        else:
            ok = not offenders
            add_check(
                "dc_imaginary_component_zero", STATUS_PASS if ok else STATUS_FAIL, True,
                {"max_abs_imag": max_imag, "offenders": offenders[:6]},
                None if ok else "DC Conduction terminal quantities contain non-zero imaginary parts (AC phasor data or wrong solution type)",
                dc_imag_threshold,
            )

    # ---- peak-phasor vs DC loss ratio (PHYS-02) ---------------------------
    ratio_threshold = (
        f"P_ac/P_dc = {th['peak_phasor_dc_loss_ratio_target']} * (I_ac/I_dc)^2 within "
        f"{th['peak_phasor_dc_loss_ratio_relative_tol']} relative"
    )
    if not dc_ref_requested:
        add_check(
            "peak_phasor_vs_dc_loss_ratio", STATUS_NA, False, {"dc_reference": None},
            "no dc_reference {solid_loss_w, current_a} supplied (optional low-frequency peak-phasor vs DC cross-check)",
            ratio_threshold,
        )
    elif st != SOLUTION_EDDY or conv != CONV_PEAK:
        add_check(
            "peak_phasor_vs_dc_loss_ratio", STATUS_NA, False,
            {"solution_type": st, "declared_convention": conv},
            "dc_reference ratio applies only to EddyCurrent peak_phasor evidence; not evaluated for this solution_type/convention",
            ratio_threshold,
        )
    elif loss is None or i_ref is None or dc_loss is None or dc_i is None:
        add_check(
            "peak_phasor_vs_dc_loss_ratio", STATUS_NE, True, {"dc_reference": dc_ref},
            "dc_reference or solid_loss_w / excitation.current_a missing or invalid",
            ratio_threshold,
        )
    else:
        ratio = loss / dc_loss
        expected = th["peak_phasor_dc_loss_ratio_target"] * (i_ref / dc_i) ** 2
        rel = abs(ratio - expected) / expected
        ok = rel <= th["peak_phasor_dc_loss_ratio_relative_tol"]
        recomputed["ac_over_dc_loss_ratio"] = ratio
        recomputed["expected_ac_over_dc_loss_ratio"] = expected
        add_check(
            "peak_phasor_vs_dc_loss_ratio", STATUS_PASS if ok else STATUS_FAIL, True,
            {
                "loss_ratio_ac_over_dc": ratio,
                "expected_ratio": expected,
                "relative_difference": rel,
                "solid_loss_ac_w": loss,
                "solid_loss_dc_w": dc_loss,
                "current_ac_a": i_ref,
                "current_dc_a": dc_i,
            },
            None if ok else (
                f"P_ac/P_dc={ratio:.6g} != expected {expected:.6g} (relative diff {rel:.4g}); peak-phasor time-average "
                "loss is 0.5*P_dc at equal numeric current - check RMS-vs-peak convention and DC peak-factor slip"
            ),
            ratio_threshold,
        )

    # ---- optional Poynting flux power -------------------------------------
    if p_poynt is None:
        add_check(
            "poynting_flux_vs_solid_loss", STATUS_NE, False, {"poynting_power_w": None},
            "poynting_power_w not supplied (optional independent check)",
            f"|P_poynting - P_solid| / P_solid <= {th['terminal_power_vs_solid_loss_relative_diff_max']}",
        )
    elif loss is None:
        add_check(
            "poynting_flux_vs_solid_loss", STATUS_NE, True, None, "solid_loss_w missing or invalid",
            f"|P_poynting - P_solid| / P_solid <= {th['terminal_power_vs_solid_loss_relative_diff_max']}",
        )
    else:
        rel = abs(p_poynt - loss) / max(abs(loss), 1e-300)
        ok = rel <= th["terminal_power_vs_solid_loss_relative_diff_max"] and p_poynt > 0
        recomputed["poynting_vs_solid_loss_relative_diff"] = rel
        add_check(
            "poynting_flux_vs_solid_loss", STATUS_PASS if ok else STATUS_FAIL, True,
            {"poynting_power_w": p_poynt, "solid_loss_w": loss, "relative_difference": rel},
            None if ok else (
                f"Poynting flux power {p_poynt:.6g} W != solid_loss_w {loss:.6g} W (relative diff {rel:.4g})"
            ),
            f"|P_poynting - P_solid| / P_solid <= {th['terminal_power_vs_solid_loss_relative_diff_max']}",
        )

    # ---- flat reported scalar fields (optional supporting checks) ---------
    if flat_kcl is not None:
        ok = 0.0 <= flat_kcl <= th["kcl_relative_imbalance_max"]
        add_check(
            "kcl_relative_imbalance_reported", STATUS_PASS if ok else STATUS_FAIL, False,
            {"reported_kcl_relative_imbalance": flat_kcl},
            None if ok else f"reported kcl_relative_imbalance {flat_kcl!r} exceeds {th['kcl_relative_imbalance_max']}",
            f"<= {th['kcl_relative_imbalance_max']} (reported scalar; does not replace independent per-terminal recomputation)",
        )
    if flat_sum is not None:
        if i_ref is None:
            add_check(
                "terminal_current_sum_reported", STATUS_NE, True, {"reported_terminal_current_sum_a": flat_sum},
                "excitation.current_a missing or invalid",
                f"|I_sum| / I_ref <= {th['kcl_relative_imbalance_max']}",
            )
        else:
            rel = abs(flat_sum) / i_ref
            ok = rel <= th["kcl_relative_imbalance_max"]
            recomputed["kcl_relative_imbalance_from_reported_sum"] = rel
            add_check(
                "terminal_current_sum_reported", STATUS_PASS if ok else STATUS_FAIL, True,
                {"reported_terminal_current_sum_a": flat_sum, "reference_current_a": i_ref, "kcl_relative_imbalance": rel},
                None if ok else (
                    f"reported terminal current sum {flat_sum!r} A / I_ref = {rel:.6g} > {th['kcl_relative_imbalance_max']}"
                ),
                f"|I_sum| / I_ref <= {th['kcl_relative_imbalance_max']} (reported scalar; does not replace per-terminal currents)",
            )
    if flat_p is not None:
        if loss is None:
            add_check(
                "terminal_active_power_reported_vs_solid_loss", STATUS_NE, True,
                {"reported_terminal_active_power_w": flat_p}, "solid_loss_w missing or invalid",
                f"|P_terminal - P_solid| / P_solid <= {th['terminal_power_vs_solid_loss_relative_diff_max']}",
            )
        else:
            rel = abs(flat_p - loss) / max(abs(loss), 1e-300)
            ok = rel <= th["terminal_power_vs_solid_loss_relative_diff_max"] and flat_p > 0
            add_check(
                "terminal_active_power_reported_vs_solid_loss", STATUS_PASS if ok else STATUS_FAIL, True,
                {"reported_terminal_active_power_w": flat_p, "solid_loss_w": loss, "relative_difference": rel},
                None if ok else f"reported terminal active power {flat_p!r} W != solid_loss_w {loss!r} W (relative diff {rel:.4g})",
                f"|P_terminal - P_solid| / P_solid <= {th['terminal_power_vs_solid_loss_relative_diff_max']}",
            )

    return _finalize_balance(ctx, checks, recomputed, th, mode=st, convention=conv)


# ---------------------------------------------------------------------------
# Synthetic fixtures (calculator verification)
# ---------------------------------------------------------------------------


def _cpx(re: float, im: float = 0.0) -> dict[str, float]:
    return {"real": float(re), "imag": float(im)}


def _balanced_ac_evidence() -> dict[str, Any]:
    """Real balanced 100 kHz, 1 A peak-phasor fixture: P_solid=1.2 mW, R_ac=2.4 mOhm."""
    return {
        "solution_type": "EddyCurrent",
        "frequency_hz": 100000.0,
        "excitation": {"current_a": 1.0, "convention": "peak_phasor"},
        "solid_loss_w": 0.0012,
        "reported_resistance_ohm": 0.0024,
        "terminals": [
            {"name": "I_in", "current_a": _cpx(1.0, 0.0), "voltage_v": _cpx(0.0026, 0.0004)},
            {"name": "I_out", "current_a": _cpx(-1.0, 0.0), "voltage_v": _cpx(0.0002, 0.0001)},
        ],
        "reported_complex_power_va": _cpx(0.0012, 0.00015),
        "power_phase_deg": math.degrees(math.atan2(0.00015, 0.0012)),
    }


def _balanced_dc_evidence() -> dict[str, Any]:
    """Balanced DC Conduction 1 A fixture: P_dc=2.4 mW, R_dc=2.4 mOhm (no factor 2)."""
    return {
        "solution_type": "DC Conduction",
        "frequency_hz": 0.0,
        "excitation": {"current_a": 1.0, "convention": "dc"},
        "solid_loss_w": 0.0024,
        "reported_resistance_ohm": 0.0024,
        "terminals": [
            {"name": "I_in", "current_a": _cpx(1.0, 0.0), "voltage_v": _cpx(0.0025, 0.0)},
            {"name": "I_out", "current_a": _cpx(-1.0, 0.0), "voltage_v": _cpx(0.0001, 0.0)},
        ],
        "reported_complex_power_va": _cpx(0.0024, 0.0),
        "power_phase_deg": 0.0,
    }


def _multi_winding_evidence() -> dict[str, Any]:
    """4 terminals / 2 ports: N1=10, I1=1 A; N2=20, I2=-0.5 A -> net ampere-turn 0."""
    return {
        "solution_type": "EddyCurrent",
        "frequency_hz": 100000.0,
        "excitation": {"current_a": 1.0, "convention": "peak_phasor"},
        "solid_loss_w": 0.012,
        "reported_resistance_ohm": 0.024,
        "terminals": [
            {"name": "P1_in", "current_a": _cpx(1.0, 0.0), "voltage_v": _cpx(0.012, 0.0)},
            {"name": "P1_out", "current_a": _cpx(-1.0, 0.0), "voltage_v": _cpx(0.0, 0.0)},
            {"name": "P2_in", "current_a": _cpx(-0.5, 0.0), "voltage_v": _cpx(-0.024, 0.0)},
            {"name": "P2_out", "current_a": _cpx(0.5, 0.0), "voltage_v": _cpx(0.0, 0.0)},
        ],
        "ports": [
            {"port_id": "P1", "turns": 10, "polarity": 1, "current_a": _cpx(1.0, 0.0)},
            {"port_id": "P2", "turns": 20, "polarity": 1, "current_a": _cpx(-0.5, 0.0)},
        ],
    }


def _parallel_branch_evidence() -> dict[str, Any]:
    """Parallel branches: 1.2 A + 0.8 A = 2.0 A total, equal branch voltage drop."""
    return {
        "solution_type": "EddyCurrent",
        "frequency_hz": 100000.0,
        "excitation": {"current_a": 2.0, "convention": "peak_phasor"},
        "solid_loss_w": 0.0024,
        "reported_resistance_ohm": 0.0012,
        "terminals": [
            {"name": "branch_A_in", "current_a": _cpx(1.2, 0.0), "voltage_v": _cpx(0.0024, 0.0)},
            {"name": "branch_B_in", "current_a": _cpx(0.8, 0.0), "voltage_v": _cpx(0.0024, 0.0)},
            {"name": "return_out", "current_a": _cpx(-2.0, 0.0), "voltage_v": _cpx(0.0, 0.0)},
        ],
    }


def build_synthetic_fixtures() -> list[dict[str, Any]]:
    """Built-in tamper/balance fixtures verified by ``--self-test`` and the unit tests."""
    fixtures: list[dict[str, Any]] = []

    def add(
        name: str,
        description: str,
        evidence: dict[str, Any],
        expected_status: str,
        *,
        expected_failed_checks: list[str] | None = None,
        expected_missing: list[str] | None = None,
    ) -> None:
        fixtures.append(
            {
                "name": name,
                "description": description,
                "evidence": evidence,
                "expected_status": expected_status,
                "expected_failed_checks": list(expected_failed_checks or []),
                "expected_missing": list(expected_missing or []),
            }
        )

    # 1. truly balanced AC (peak phasor)
    add("ac_balanced_peak_phasor", "100 kHz, 1 A peak phasor; KCL, S_real=P_solid, R_from_V=R_loss, k=2 all consistent",
        _balanced_ac_evidence(), STATUS_PASS)

    # 2. current imbalance (KCL violated by 2%)
    ev = _balanced_ac_evidence()
    ev["terminals"][1]["current_a"] = _cpx(-0.98, 0.0)
    add("ac_current_imbalance", "I_out=-0.98 A instead of -1.0 A -> |sum I|/I_ref = 2% > 1%",
        ev, STATUS_FAIL, expected_failed_checks=["kcl_terminal_current_sum"])

    # 3. power imbalance (terminal power 20% above SolidLoss)
    ev = _balanced_ac_evidence()
    ev["terminals"][0]["voltage_v"] = _cpx(0.0031, 0.0004)
    ev["terminals"][1]["voltage_v"] = _cpx(0.0002, 0.0001)
    ev.pop("reported_complex_power_va")
    ev.pop("power_phase_deg")
    add("ac_power_imbalance", "V_drop=0.0029+j0.0003 -> P_terminal=1.45 mW vs SolidLoss=1.2 mW (20.8% > 2%) and R_from_V 20.8% off",
        ev, STATUS_FAIL,
        expected_failed_checks=["terminal_complex_power_real_vs_solid_loss", "resistance_from_voltage_vs_loss"])

    # 4. missing terminal evidence (no terminals at all)
    ev = _balanced_ac_evidence()
    ev.pop("terminals")
    ev.pop("reported_complex_power_va")
    ev.pop("power_phase_deg")
    add("ac_missing_terminals", "only SolidLoss/R_ac/convention present; terminal currents and voltages missing",
        ev, STATUS_INSUFFICIENT, expected_missing=["terminals[] (per-terminal complex currents)"])

    # 5. missing solid loss with terminals present
    ev = _balanced_ac_evidence()
    ev.pop("solid_loss_w")
    add("ac_missing_solid_loss", "terminals present but solid_loss_w removed",
        ev, STATUS_INSUFFICIENT, expected_missing=["solid_loss_w"])

    # 6. missing terminal voltages (currents only)
    ev = _balanced_ac_evidence()
    for t in ev["terminals"]:
        t.pop("voltage_v")
    ev.pop("reported_complex_power_va")
    ev.pop("power_phase_deg")
    add("ac_missing_voltages", "current phasors present, terminal voltages/voltage_drop_v missing",
        ev, STATUS_INSUFFICIENT, expected_missing=["terminals[].voltage_v or voltage_drop_v"])

    # 7. non-finite current component
    ev = _balanced_ac_evidence()
    ev["terminals"][0]["current_a"] = {"real": float("nan"), "imag": 0.0}
    add("ac_non_finite_current", "terminal current real part = NaN",
        ev, STATUS_FAIL)

    # 8. non-finite / invalid solid loss
    ev = _balanced_ac_evidence()
    ev["solid_loss_w"] = float("inf")
    add("ac_non_finite_solid_loss", "solid_loss_w = +Infinity",
        ev, STATUS_FAIL)

    # 9. wrong declared unit (mW for a *_w field)
    ev = _balanced_ac_evidence()
    ev["solid_loss_w"] = {"value": 1.2, "unit": "mW"}
    add("ac_wrong_unit_mw", "solid_loss_w declared as 1.2 mW (non-SI unit rejected, not converted)",
        ev, STATUS_FAIL)

    # 10. wrong declared unit (mA for a *_a terminal current)
    ev = _balanced_ac_evidence()
    ev["terminals"][0]["current_a"] = {"magnitude": 1000.0, "phase_deg": 0.0, "unit": "mA"}
    add("ac_wrong_unit_ma", "terminal current declared as 1000 mA (non-SI unit rejected)",
        ev, STATUS_FAIL)

    # 11. wrong unit scale without unit label: mOhm value entered as ohm
    ev = _balanced_ac_evidence()
    ev["reported_resistance_ohm"] = 2.4  # 2.4 mOhm typed as ohm
    add("ac_resistance_mohm_entered_as_ohm", "reported R_ac=2.4 (mOhm value in an ohm field) -> 1000x vs R_loss, k=2000",
        ev, STATUS_FAIL,
        expected_failed_checks=["loss_vs_reported_resistance", "peak_rms_convention_consistency"])

    # 12. RMS/peak convention mismatch (declared rms but R implies peak factor 2)
    ev = _balanced_ac_evidence()
    ev["excitation"]["convention"] = "rms"
    add("ac_rms_convention_factor_mismatch", "declared rms (expected k=1) but reported R=2P/I^2 implies k=2",
        ev, STATUS_FAIL, expected_failed_checks=["peak_rms_convention_consistency"])

    # 13. reported complex power computed with RMS factor (no 0.5) while peak declared
    ev = _balanced_ac_evidence()
    ev["reported_complex_power_va"] = _cpx(0.0024, 0.0003)
    add("ac_reported_power_rms_factor", "reported S=V*I* (no 0.5 factor) while peak phasor convention declared",
        ev, STATUS_FAIL, expected_failed_checks=["reported_complex_power_consistency"])

    # 14. balanced DC Conduction 1 A
    add("dc_balanced_1a", "DC Conduction 1 A: P_dc=2.4 mW, R_dc=P/I^2=0.0024 ohm, R_from_V=(V_in-V_out)/I matches",
        _balanced_dc_evidence(), STATUS_PASS)

    # 15. DC with peak factor 2 wrongly applied
    ev = _balanced_dc_evidence()
    ev["reported_resistance_ohm"] = 0.0048
    add("dc_peak_factor2_mismatch", "DC reported R_dc=2*P/I^2 (0.0048 ohm) -> implied k=2 vs expected 1",
        ev, STATUS_FAIL, expected_failed_checks=["peak_rms_convention_consistency"])

    # 16. DC with imaginary component
    ev = _balanced_dc_evidence()
    ev["terminals"][0]["voltage_v"] = _cpx(0.0025, 0.0001)
    add("dc_imaginary_component", "DC Conduction terminal voltage carries a non-zero imaginary part",
        ev, STATUS_FAIL, expected_failed_checks=["dc_imaginary_component_zero"])

    # 17. multi-winding ampere-turn balanced
    add("multi_winding_ampturn_balanced", "N1=10/I1=1 A, N2=20/I2=-0.5 A -> net ampere-turn 0, S_total=P_solid",
        _multi_winding_evidence(), STATUS_PASS)

    # 18. multi-winding ampere-turn imbalance (only port data tampered; terminal KCL/power stay consistent)
    ev = _multi_winding_evidence()
    ev["ports"][1]["current_a"] = _cpx(-0.48, 0.0)
    add("multi_winding_ampturn_imbalance", "N2*I2 = 20*(-0.48) = -9.6 vs N1*I1 = 10 -> |net|/sum|NI| = 2.04% > 1%",
        ev, STATUS_FAIL, expected_failed_checks=["net_ampturn_zero"])

    # 19. parallel branches balanced
    add("parallel_branches_balanced", "1.2 A + 0.8 A parallel branches return through -2.0 A terminal; KCL and power balance hold",
        _parallel_branch_evidence(), STATUS_PASS)

    # 20. low-frequency peak phasor vs DC loss ratio (0.5)
    ev = _balanced_ac_evidence()
    ev["dc_reference"] = {"solid_loss_w": 0.0024, "current_a": 1.0}
    add("ac_lowfreq_peak_phasor_vs_dc_ratio", "P_ac(1 A peak)=1.2 mW vs P_dc(1 A)=2.4 mW -> ratio 0.5 as required",
        ev, STATUS_PASS)

    # 21. AC loss equals DC loss (RMS-style error)
    ev = _balanced_ac_evidence()
    ev["solid_loss_w"] = 0.0024
    ev["reported_resistance_ohm"] = 0.0048
    ev["terminals"][0]["voltage_v"] = _cpx(0.0050, 0.0005)
    ev["terminals"][1]["voltage_v"] = _cpx(0.0002, 0.0002)
    ev.pop("reported_complex_power_va")
    ev.pop("power_phase_deg")
    ev["dc_reference"] = {"solid_loss_w": 0.0024, "current_a": 1.0}
    add("ac_lowfreq_equals_dc_loss", "P_ac = P_dc = 2.4 mW (ratio 1.0) while all other checks hold -> RMS-vs-peak convention failure",
        ev, STATUS_FAIL, expected_failed_checks=["peak_phasor_vs_dc_loss_ratio"])

    # 22. Poynting flux corroboration consistent / inconsistent
    ev = _balanced_ac_evidence()
    ev["poynting_power_w"] = 0.00121
    add("ac_poynting_consistent", "independent Poynting flux power 1.21 mW vs SolidLoss 1.2 mW (0.83% <= 2%)",
        ev, STATUS_PASS)
    ev = _balanced_ac_evidence()
    ev["poynting_power_w"] = 0.0016
    add("ac_poynting_inconsistent", "Poynting flux power 1.6 mW vs SolidLoss 1.2 mW (33% > 2%)",
        ev, STATUS_FAIL, expected_failed_checks=["poynting_flux_vs_solid_loss"])

    # 23. voltage_drop_v alternative form, magnitude+phase complex form
    ev = {
        "solution_type": "EddyCurrent",
        "frequency_hz": 100000.0,
        "excitation": {"current_a": 1.0, "convention": "peak_phasor"},
        "solid_loss_w": 0.0012,
        "reported_resistance_ohm": 0.0024,
        "voltage_drop_v": {"magnitude": 0.002418677613, "phase_deg": math.degrees(math.atan2(0.0003, 0.0024))},
        "terminals": [
            {"name": "I_in", "current_a": {"magnitude": 1.0, "phase_deg": 0.0}},
            {"name": "I_out", "current_a": {"magnitude": 1.0, "phase_deg": 180.0}},
        ],
    }
    add("ac_voltage_drop_mag_phase", "voltage_drop_v supplied as magnitude/phase_deg with 2-terminal currents as magnitude/phase",
        ev, STATUS_PASS)

    # 24. wrong sign / passivity failure (voltage drop reversed)
    ev = _balanced_ac_evidence()
    ev["terminals"][0]["voltage_v"] = _cpx(0.0002, 0.0001)
    ev["terminals"][1]["voltage_v"] = _cpx(0.0026, 0.0004)
    ev.pop("reported_complex_power_va")
    ev.pop("power_phase_deg")
    add("ac_reversed_voltage_sign", "V_drop sign reversed -> negative terminal power and negative R_from_V (passivity/sign failure)",
        ev, STATUS_FAIL,
        expected_failed_checks=["terminal_complex_power_real_vs_solid_loss", "resistance_from_voltage_vs_loss"])

    # 25. reported phase inconsistent with derived S
    ev = _balanced_ac_evidence()
    ev["power_phase_deg"] = 45.0
    add("ac_phase_mismatch", "reported power_phase_deg=45 deg vs angle(S)=7.125 deg",
        ev, STATUS_FAIL, expected_failed_checks=["terminal_power_phase_consistency"])

    # 26. inconsistent complex representation (real/imag vs magnitude/phase)
    ev = _balanced_ac_evidence()
    ev["terminals"][0]["current_a"] = {"real": 1.0, "imag": 0.0, "magnitude": 0.8, "phase_deg": 0.0}
    add("ac_inconsistent_complex_rep", "current declared real=1.0 but magnitude=0.8 -> inconsistent representation",
        ev, STATUS_FAIL)

    return fixtures


def run_self_test() -> dict[str, Any]:
    """Evaluate every synthetic fixture and compare against its expected verdict."""
    results: list[dict[str, Any]] = []
    passed = 0
    for fx in build_synthetic_fixtures():
        res = evaluate_terminal_balance(fx["evidence"])
        ok = res["status"] == fx["expected_status"]
        missing_ok = all(m in res["missing_fields"] for m in fx["expected_missing"])
        checks_ok = all(c in res["failed_checks"] for c in fx["expected_failed_checks"])
        ok = ok and missing_ok and checks_ok
        if ok:
            passed += 1
        results.append(
            {
                "name": fx["name"],
                "description": fx["description"],
                "expected_status": fx["expected_status"],
                "actual_status": res["status"],
                "actual_verdict": res["verdict"],
                "failed_checks": res["failed_checks"],
                "missing_fields": res["missing_fields"],
                "ok": ok,
                "detail": None if ok else res["summary"],
            }
        )
    return {
        "total": len(results),
        "passed": passed,
        "failed": len(results) - passed,
        "all_ok": passed == len(results),
        "fixtures": results,
    }


# ---------------------------------------------------------------------------
# Read-only scan of existing summaries
# ---------------------------------------------------------------------------


def _mesh_level_from_mm(mm: Any) -> str | None:
    if not _is_finite_number(mm):
        return None
    value = float(mm)
    if abs(value - 0.20) <= 1e-9:
        return "coarse"
    if abs(value - 0.15) <= 1e-9:
        return "fine"
    return "other"


def _classify_terminal_key(nk: str) -> str | None:
    if nk in _TERMINAL_KEY_EXACT:
        return _TERMINAL_KEY_EXACT[nk]
    for prefix, category in _TERMINAL_KEY_PREFIXES:
        if nk.startswith(prefix):
            if any(tok in nk for tok in ("face_id", "props", "amplitude_a", "convention", "field_name", "candidate", "requested", "status")):
                return None
            return category
    return None


def _collect_terminal_fields(node: Any, path: str = "", out: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Scan a case node for terminal measurement fields outside skipped metadata subtrees."""
    if out is None:
        out = []
    if isinstance(node, dict):
        for k, v in node.items():
            nk = _norm_key(k)
            np = f"{path}/{k}" if path else str(k)
            if nk in _SCAN_SKIP_KEYS or nk in ("results_summary",):
                continue
            if isinstance(v, dict) and nk in _CANONICAL_BLOCK_KEYS:
                out.append({"path": np, "key": nk, "category": "canonical_terminal_evidence_block", "value_type": "object"})
                for ck, cv in v.items():
                    cnk = _norm_key(ck)
                    cat = _classify_terminal_key(cnk)
                    if cat is not None:
                        out.append(
                            {
                                "path": f"{np}/{ck}",
                                "key": cnk,
                                "category": cat,
                                "value": _clean(cv) if _is_short_value(cv) else "<complex>",
                                "inside_canonical_block": True,
                            }
                        )
                continue
            cat = _classify_terminal_key(nk)
            if cat is not None:
                entry: dict[str, Any] = {"path": np, "key": nk, "category": cat}
                if _is_short_value(v):
                    entry["value"] = _clean(v)
                out.append(entry)
            if isinstance(v, (dict, list)):
                _collect_terminal_fields(v, np, out)
    elif isinstance(node, list):
        for idx, item in enumerate(node):
            if isinstance(item, (dict, list)):
                _collect_terminal_fields(item, f"{path}[{idx}]", out)
    return out


def _is_short_value(value: Any) -> bool:
    try:
        text = json.dumps(_clean(value), ensure_ascii=False)
    except Exception:
        return False
    return len(text) <= 160


def _find_canonical_block(rec: dict[str, Any]) -> dict[str, Any] | None:
    for container in (rec.get("result"), rec.get("node")):
        if isinstance(container, dict):
            for k, v in container.items():
                if _norm_key(k) in _CANONICAL_BLOCK_KEYS and isinstance(v, dict):
                    return v
    return None


def _solution_type_from_case(rec: dict[str, Any]) -> str | None:
    node = rec.get("node") if isinstance(rec.get("node"), dict) else {}
    gm = rec.get("gm") if isinstance(rec.get("gm"), dict) else {}
    candidates: list[Any] = []
    harness = node.get("harness")
    if isinstance(harness, dict):
        candidates.append(harness.get("solution_type_requested"))
        candidates.append(harness.get("solution_type_runtime"))
    for container in (node.get("postprocess"), gm, rec.get("model_config"), node.get("setup")):
        if isinstance(container, dict):
            for key in ("active_category", "solution_type", "setup_type_requested", "setup_type"):
                candidates.append(container.get(key))
    for cand in candidates:
        norm = _normalize_solution_type(cand)
        if norm is not None:
            return norm
    return None


def _extract_single_run_cases(source: dict[str, str], doc: dict[str, Any], source_sha: str) -> list[dict[str, Any]]:
    """V0.1.4-style single-run summary: one implicit 100 kHz case under results[]."""
    model = doc.get("model") if isinstance(doc.get("model"), dict) else {}
    setup = doc.get("setup") if isinstance(doc.get("setup"), dict) else {}
    op = doc.get("operating_point") if isinstance(doc.get("operating_point"), dict) else {}
    solve = doc.get("solve") if isinstance(doc.get("solve"), dict) else {}
    results = doc.get("results") if isinstance(doc.get("results"), list) else []
    res = results[0] if results and isinstance(results[0], dict) else None
    freq: float | None = None
    if isinstance(res, dict) and _is_finite_number(res.get("frequency_hz")):
        freq = float(res["frequency_hz"])
    elif isinstance(op.get("frequencies_hz"), list) and op["frequencies_hz"] and _is_finite_number(op["frequencies_hz"][0]):
        freq = float(op["frequencies_hz"][0])
    mesh_op = setup.get("mesh_operation") if isinstance(setup.get("mesh_operation"), dict) else {}
    mesh_m = mesh_op.get("maximum_length_m")
    mesh_mm = float(mesh_m) * 1e3 if _is_finite_number(mesh_m) else None
    solved = solve.get("is_solved") is True and res is not None
    if solved:
        solve_status = "SOLVED"
    elif str(doc.get("status") or "").upper() == "FAILED" or solve.get("is_solved") is False:
        solve_status = "FAILED"
    else:
        solve_status = str(doc.get("status") or "UNKNOWN")
    case_id = f"{freq / 1000.0:g}k_live" if isinstance(freq, float) and freq >= 1000 else "single_run_live"
    gm = {
        "terminal_props": model.get("terminal_props"),
        "terminal_face_ids": model.get("terminal_face_ids"),
        "current_amplitude_a": op.get("current_amplitude_a"),
        "current_applied_convention": op.get("applied_amplitude_convention"),
        "mesh_max_length_m": mesh_op.get("maximum_length_m"),
        "mesh_max_length_mm": mesh_mm,
        "setup_type_requested": setup.get("setup_type_requested"),
        "active_category": (doc.get("postprocess") or {}).get("active_category") if isinstance(doc.get("postprocess"), dict) else None,
    }
    return [
        {
            "source_id": source["source_id"],
            "version": source["version"],
            "role": source["role"],
            "source_relpath": source["relpath"],
            "source_sha256": source_sha,
            "case_id": case_id,
            "frequency_hz": freq,
            "mesh_level": _mesh_level_from_mm(mesh_mm),
            "mesh_max_length_mm": mesh_mm,
            "required": True,
            "solve_status": solve_status,
            "solved": solved,
            "declared_case_status": doc.get("status"),
            "node": doc,
            "result": res,
            "solve": solve,
            "gm": gm,
            "postprocess": doc.get("postprocess") if isinstance(doc.get("postprocess"), dict) else {},
            "raw_extraction": doc.get("raw_extraction") if isinstance(doc.get("raw_extraction"), dict) else {},
            "not_performed": doc.get("postchecks_not_performed") if isinstance(doc.get("postchecks_not_performed"), list) else [],
            "model_config": model.get("config") if isinstance(model.get("config"), dict) else {},
            "status_detail": None,
        }
    ]


def _extract_campaign_cases(source: dict[str, str], doc: dict[str, Any], source_sha: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    cases = doc.get("cases")
    if not isinstance(cases, list):
        return out
    for idx, c in enumerate(cases):
        if not isinstance(c, dict):
            continue
        results = c.get("results") if isinstance(c.get("results"), list) else []
        res = results[0] if results and isinstance(results[0], dict) else None
        status_raw = c.get("case_status")
        solve_status = str(status_raw) if isinstance(status_raw, str) and status_raw.strip() else "UNKNOWN"
        solved = c.get("solved") is True and solve_status.upper() == "SOLVED" and res is not None
        gm = c.get("geometry_mesh_settings") if isinstance(c.get("geometry_mesh_settings"), dict) else {}
        mesh_mm: float | None = None
        if _is_finite_number(c.get("mesh_max_length_mm")):
            mesh_mm = float(c["mesh_max_length_mm"])
        elif _is_finite_number(gm.get("mesh_max_length_mm")):
            mesh_mm = float(gm["mesh_max_length_mm"])
        elif _is_finite_number(gm.get("mesh_max_length_m")):
            mesh_mm = float(gm["mesh_max_length_m"]) * 1e3
        freq: float | None = None
        if _is_finite_number(c.get("frequency_hz")):
            freq = float(c["frequency_hz"])
        elif isinstance(res, dict) and _is_finite_number(res.get("frequency_hz")):
            freq = float(res["frequency_hz"])
        case_not_performed = c.get("postchecks_not_performed")
        if not isinstance(case_not_performed, list):
            case_not_performed = doc.get("postchecks_not_performed") if isinstance(doc.get("postchecks_not_performed"), list) else []
        detail = None
        for key in ("failure_reason", "skipped_reason"):
            val = c.get(key)
            if isinstance(val, str) and val.strip():
                detail = val.strip()[:240]
                break
        out.append(
            {
                "source_id": source["source_id"],
                "version": source["version"],
                "role": source["role"],
                "source_relpath": source["relpath"],
                "source_sha256": source_sha,
                "case_id": str(c.get("case_id") or f"case_{idx}"),
                "frequency_hz": freq,
                "mesh_level": c.get("mesh_level") if isinstance(c.get("mesh_level"), str) else _mesh_level_from_mm(mesh_mm),
                "mesh_max_length_mm": mesh_mm,
                "required": bool(c.get("required", True)),
                "solve_status": solve_status,
                "solved": solved,
                "declared_case_status": status_raw,
                "node": c,
                "result": res,
                "solve": c.get("solve") if isinstance(c.get("solve"), dict) else {},
                "gm": gm,
                "postprocess": c.get("postprocess") if isinstance(c.get("postprocess"), dict) else {},
                "raw_extraction": c.get("raw_extraction") if isinstance(c.get("raw_extraction"), dict) else {},
                "not_performed": case_not_performed,
                "model_config": {},
                "status_detail": detail,
            }
        )
    return out


def _reported_resistance(result: dict[str, Any] | None) -> Any:
    if not isinstance(result, dict):
        return None
    if "r_ac_equivalent_ohm" in result:
        return result.get("r_ac_equivalent_ohm")
    if _is_finite_number(result.get("r_ac_mohm")):
        return float(result["r_ac_mohm"]) * 1e-3
    if "r_dc_ohm" in result:
        return result.get("r_dc_ohm")
    if _is_finite_number(result.get("r_dc_mohm")):
        return float(result["r_dc_mohm"]) * 1e-3
    return None


def _merge_evidence(base: dict[str, Any], block: dict[str, Any]) -> dict[str, Any]:
    merged = copy.deepcopy(base)
    for k, v in block.items():
        if k == "excitation" and isinstance(v, dict) and isinstance(merged.get("excitation"), dict):
            for ek, ev in v.items():
                if ev is not None:
                    merged["excitation"][ek] = ev
        elif v is not None:
            merged[k] = copy.deepcopy(v)
    return merged


def _evidence_from_case(rec: dict[str, Any]) -> dict[str, Any]:
    res = rec["result"] if isinstance(rec["result"], dict) else {}
    gm = rec["gm"] if isinstance(rec["gm"], dict) else {}
    amp = res.get("amplitude_a")
    if amp is None:
        amp = gm.get("current_amplitude_a")
    conv = res.get("amplitude_convention") or gm.get("current_applied_convention")
    ev: dict[str, Any] = {
        "solution_type": _solution_type_from_case(rec),
        "frequency_hz": rec.get("frequency_hz"),
        "excitation": {"current_a": amp, "convention": conv},
        "solid_loss_w": res.get("raw_solid_loss_w"),
        "reported_resistance_ohm": _reported_resistance(res),
    }
    block = rec.get("canonical_block")
    if isinstance(block, dict):
        ev = _merge_evidence(ev, block)
    for item in rec.get("flat_fields") or []:
        k = item.get("key")
        v = item.get("value")
        if not _is_finite_number(v):
            continue
        if k == "kcl_relative_imbalance":
            ev["reported_kcl_relative_imbalance"] = float(v)
        elif k in ("terminal_current_sum_a", "terminal_current_sum_magnitude_a", "terminal_current_sum", "terminal_outward_current_sum_a", "net_terminal_current_a"):
            ev["reported_terminal_current_sum_a"] = float(v)
        elif k in ("p_terminal_w", "terminal_active_power_w"):
            ev["reported_terminal_active_power_w"] = float(v)
        elif k == "net_ampturn_a_turns":
            ev["reported_net_ampturn_a_turns"] = float(v)
    return ev


def _extract_loss_consistency(rec: dict[str, Any]) -> dict[str, Any]:
    """Compare result SolidLoss against raw_points, postprocess and PyAEDT crosscheck."""
    res = rec["result"] if isinstance(rec["result"], dict) else {}
    p_res = res.get("raw_solid_loss_w")
    freq = rec.get("frequency_hz")
    raw = rec.get("raw_extraction") if isinstance(rec["raw_extraction"], dict) else {}
    post = rec.get("postprocess") if isinstance(rec.get("postprocess"), dict) else {}

    p_raw: float | None = None
    raw_points = raw.get("raw_points")
    if isinstance(raw_points, list):
        matches = []
        for rp in raw_points:
            if not isinstance(rp, dict):
                continue
            if _is_finite_number(rp.get("solid_loss_w")) and _is_finite_number(freq) and _is_finite_number(rp.get("frequency_hz")):
                if abs(float(rp["frequency_hz"]) - float(freq)) <= max(1e-4 * abs(float(freq)), 1e-9):
                    matches.append(float(rp["solid_loss_w"]))
        if len(matches) == 1:
            p_raw = matches[0]
        elif len(matches) > 1:
            p_raw = matches[0]

    p_post: float | None = None
    extracted = post.get("extracted")
    if isinstance(extracted, dict):
        solid = extracted.get("SolidLoss")
        if isinstance(solid, dict):
            xs = solid.get("x_as_returned")
            ys = solid.get("value_as_returned")
            if isinstance(xs, list) and isinstance(ys, list) and len(xs) == len(ys):
                matches = [
                    float(y) for x, y in zip(xs, ys)
                    if _is_finite_number(x) and _is_finite_number(y) and _is_finite_number(freq)
                    and abs(float(x) - float(freq)) <= max(1e-4 * abs(float(freq)), 1e-9)
                ]
                if len(matches) == 1:
                    p_post = matches[0]

    p_py: float | None = None
    cross = raw.get("pyaedt_vs_raw_unit_crosscheck")
    if isinstance(cross, dict):
        if _is_finite_number(cross.get("raw_w")):
            p_py = float(cross["raw_w"])
        elif _is_finite_number(cross.get("pyaedt_value")):
            p_py = float(cross["pyaedt_value"])

    values = [v for v in (p_res, p_raw, p_post, p_py) if _is_finite_number(v) and float(v) > 0]
    if _is_finite_number(p_res) and float(p_res) > 0 and values:
        rels = [_rel_diff(float(p_res), float(v)) for v in values]
        max_rel = max(rels)
        status = "PASS" if max_rel <= 1e-3 else "FAIL"
    else:
        max_rel = None
        status = "NOT_EVALUABLE"
    return {
        "result_raw_solid_loss_w": p_res,
        "raw_points_solid_loss_w": p_raw,
        "postprocess_solid_loss_w": p_post,
        "pyaedt_crosscheck_raw_w": p_py,
        "max_relative_diff": max_rel,
        "status": status,
    }


def _inventory_from_evidence(evidence: dict[str, Any], rec: dict[str, Any], flat_fields: list[dict[str, Any]]) -> dict[str, bool]:
    terms = evidence.get("terminals")
    terms_list = terms if isinstance(terms, list) else []
    has_curr = len(terms_list) >= 2 and all(isinstance(t, dict) and t.get("current_a") is not None for t in terms_list)
    has_volt = bool(evidence.get("voltage_drop_v") is not None) or (
        len(terms_list) >= 2 and all(isinstance(t, dict) and (t.get("voltage_v") is not None or t.get("voltage") is not None) for t in terms_list)
    )
    ports = evidence.get("ports")
    gm = rec.get("gm") if isinstance(rec.get("gm"), dict) else {}
    formula = rec["result"].get("loss_convention") if isinstance(rec.get("result"), dict) and isinstance(rec["result"].get("loss_convention"), str) else ""
    flat_keys = {f.get("key") for f in flat_fields}
    return {
        "excitation_current_a": evidence.get("excitation", {}).get("current_a") is not None,
        "excitation_convention": evidence.get("excitation", {}).get("convention") is not None,
        "solid_loss_w": evidence.get("solid_loss_w") is not None,
        "reported_r_ac_or_r_dc_ohm": evidence.get("reported_resistance_ohm") is not None,
        "peak_factor2_loss_formula_text": ("2*p" in formula.lower().replace(" ", "")) or bool(rec.get("formula_peak_factor2")),
        "terminal_assignment_metadata_only": bool(gm.get("terminal_props")),
        "terminal_evidence_block": bool(rec.get("canonical_block")),
        "terminal_currents": has_curr,
        "terminal_voltages_or_drop": has_volt,
        "terminal_complex_power": bool(evidence.get("reported_complex_power_va") is not None) or (has_curr and has_volt),
        "power_phase_deg": evidence.get("power_phase_deg") is not None,
        "multi_conductor_port_data": isinstance(ports, list) and len(ports) > 0,
        "poynting_flux_power": evidence.get("poynting_power_w") is not None,
        "dc_conduction_case": evidence.get("solution_type") == SOLUTION_DC,
        "flat_scalar_terminal_fields": sorted(k for k in flat_keys if k),
    }


def _compact_terminal_balance(term: dict[str, Any]) -> dict[str, Any]:
    """Compact case-level view of a calculator result (thresholds live once at top level)."""
    out = {k: v for k, v in term.items() if k not in ("checks", "thresholds")}
    compact_checks: list[dict[str, Any]] = []
    for ch in term.get("checks", []):
        entry: dict[str, Any] = {"id": ch["id"], "required": bool(ch.get("required", True)), "status": ch["status"]}
        if ch["status"] in (STATUS_PASS, STATUS_FAIL):
            if "observed" in ch:
                entry["observed"] = ch["observed"]
            if ch.get("reason"):
                entry["reason"] = ch["reason"]
        elif ch.get("reason"):
            entry["reason"] = ch["reason"]
        compact_checks.append(entry)
    out["checks"] = compact_checks
    return out


def _case_gaps(inv: dict[str, bool], solved: bool) -> list[str]:
    gaps: list[str] = []
    if not inv.get("terminal_evidence_block"):
        gaps.append("terminal_evidence_block")
    if not inv.get("terminal_currents"):
        gaps.append("terminal_currents")
    if not inv.get("terminal_voltages_or_drop"):
        gaps.append("terminal_voltages")
    if not inv.get("terminal_complex_power"):
        gaps.append("terminal_complex_power")
    if not inv.get("power_phase_deg"):
        gaps.append("power_phase_deg")
    if not inv.get("terminal_currents"):
        gaps.append("kcl_relative_imbalance")
    gaps.append("via_current_split")
    gaps.append("multi_conductor_ports")
    gaps.append("poynting_flux_power")
    gaps.append("dc_conduction_anchor")
    return gaps


def _not_performed_terminal_items(rec: dict[str, Any]) -> list[str]:
    items: list[str] = []
    for raw in rec.get("not_performed") or []:
        if isinstance(raw, str):
            low = raw.lower()
            if any(tok in low for tok in ("terminal", "balance", "kcl", "power", "voltage", "current")):
                items.append(raw)
    # de-duplicate preserving order
    return list(dict.fromkeys(items))


def _build_case_record(rec: dict[str, Any]) -> dict[str, Any]:
    res = rec["result"] if isinstance(rec["result"], dict) else {}
    scan = _collect_terminal_fields(rec["node"])
    canonical = _find_canonical_block(rec)
    # flat fields are scanned fields outside the canonical block that carry a scalar value
    flat_fields: list[dict[str, Any]] = []
    for item in scan:
        if item.get("inside_canonical_block"):
            continue
        if item["category"] in ("terminal_current_sum", "kcl_imbalance", "terminal_complex_power", "multi_conductor_ports"):
            if "value" in item and _is_finite_number(item["value"]):
                flat_fields.append({"key": item["key"], "value": float(item["value"]), "path": item["path"]})
    rec["canonical_block"] = canonical
    rec["flat_fields"] = flat_fields

    base: dict[str, Any] = {
        "case_uid": f"{rec['source_id']}:{rec['case_id']}",
        "source_id": rec["source_id"],
        "version": rec["version"],
        "source_role": rec["role"],
        "source_relpath": rec["source_relpath"],
        "source_sha256": rec["source_sha256"],
        "case_id": rec["case_id"],
        "frequency_hz": rec["frequency_hz"],
        "mesh_level": rec["mesh_level"],
        "mesh_max_length_mm": rec["mesh_max_length_mm"],
        "required": rec["required"],
        "solve_status": rec["solve_status"],
        "solved": rec["solved"],
        "solution_type": _solution_type_from_case(rec),
    }
    if not rec["solved"]:
        reason = f"case not solved (solve_status={rec['solve_status']}); no field solution exists, so terminal currents/voltages/complex power cannot be extracted"
        empty_inv = {
            "excitation_current_a": False,
            "excitation_convention": False,
            "solid_loss_w": False,
            "reported_r_ac_or_r_dc_ohm": False,
            "peak_factor2_loss_formula_text": False,
            "terminal_assignment_metadata_only": bool(rec["gm"].get("terminal_props")) if isinstance(rec["gm"], dict) else False,
            "terminal_evidence_block": bool(canonical),
            "terminal_currents": False,
            "terminal_voltages_or_drop": False,
            "terminal_complex_power": False,
            "power_phase_deg": False,
            "multi_conductor_port_data": False,
            "poynting_flux_power": False,
            "dc_conduction_case": False,
            "flat_scalar_terminal_fields": [],
        }
        base["terminal_balance"] = {
            "status": STATUS_INSUFFICIENT,
            "verdict": VERDICT_UNVERIFIED,
            "summary": f"INSUFFICIENT_TERMINAL_EVIDENCE: {reason}",
            "checks_total": 0,
            "failed_checks": [],
            "not_evaluable_required_checks": ["case_not_solved"],
            "missing_fields": [
                "terminal_currents",
                "terminal_voltages_or_drop",
                "terminal_complex_power",
                "power_phase_deg",
            ],
            "issues": [],
            "checks": [],
            "recomputed": {},
        }
        base["recomputed"] = {
            "frequency_hz": rec["frequency_hz"],
            "solve_status": rec["solve_status"],
            "not_solved_reason": rec.get("status_detail") or rec.get("declared_case_status"),
        }
        base["evidence_inventory"] = empty_inv
        base["detected_terminal_fields"] = scan
        base["gaps"] = _case_gaps(empty_inv, solved=False)
        base["not_performed_declared"] = _not_performed_terminal_items(rec)
        return base

    evidence = _evidence_from_case(rec)
    term = evaluate_terminal_balance(evidence)
    inv = _inventory_from_evidence(evidence, rec, flat_fields)

    # independent recomputation on the retained summary fields
    p = res.get("raw_solid_loss_w")
    amp = res.get("amplitude_a")
    r_rep = _reported_resistance(res)
    r_recomp: float | None = None
    r_rel: float | None = None
    k_factor: float | None = None
    freq_result = res.get("frequency_hz")
    if _is_finite_number(p) and _is_finite_number(amp) and float(amp) > 0 and float(p) > 0:
        r_recomp = 2.0 * float(p) / (float(amp) ** 2)  # peak-phasor convention declared in all summaries
        if _is_finite_number(r_rep) and float(r_rep) > 0:
            r_rel = _rel_diff(float(r_rep), r_recomp)
            k_factor = float(r_rep) * float(amp) ** 2 / float(p)
    convention_text = res.get("amplitude_convention") if isinstance(res.get("amplitude_convention"), str) else None
    loss_text = res.get("loss_convention") if isinstance(res.get("loss_convention"), str) else None
    gm_conv = rec["gm"].get("current_applied_convention") if isinstance(rec["gm"], dict) else None
    text_peak_ok = bool(
        (convention_text and "peak" in convention_text.lower())
        or (isinstance(gm_conv, str) and "peak" in gm_conv.lower())
    )
    formula_factor2 = bool(loss_text and "2*p" in loss_text.lower().replace(" ", ""))
    loss_cons = _extract_loss_consistency(rec)
    peak_consistent = bool(
        text_peak_ok
        and formula_factor2
        and k_factor is not None
        and abs(k_factor - 2.0) <= 0.01 * 2.0
    )
    base["recomputed"] = {
        "frequency_hz": freq_result if _is_finite_number(freq_result) else rec["frequency_hz"],
        "result_frequency_matches_case": bool(
            _is_finite_number(freq_result)
            and _is_finite_number(rec["frequency_hz"])
            and abs(float(freq_result) - float(rec["frequency_hz"])) <= 1e-6 * max(abs(float(rec["frequency_hz"])), 1.0)
        ),
        "raw_solid_loss_w": p,
        "amplitude_a": amp,
        "amplitude_convention": convention_text or (gm_conv if isinstance(gm_conv, str) else None),
        "loss_convention": loss_text,
        "r_ac_reported_ohm": r_rep,
        "r_ac_recomputed_ohm": r_recomp,
        "r_ac_relative_diff": r_rel,
        "implied_peak_factor_k": k_factor,
        "expected_peak_factor_k": 2.0,
        "peak_phasor_consistency": "CONSISTENT" if peak_consistent else "CHECK_FAILED",
        "loss_source_consistency": loss_cons,
        "solve_flags": {
            k: rec["solve"].get(k)
            for k in ("analyze_called", "analyze_returned", "is_solved", "solve_completed")
            if k in rec["solve"]
        },
    }
    base["terminal_balance"] = _compact_terminal_balance(term)
    base["evidence_inventory"] = inv
    base["detected_terminal_fields"] = scan
    base["gaps"] = _case_gaps(inv, solved=True)
    base["not_performed_declared"] = _not_performed_terminal_items(rec)
    return base


# ---------------------------------------------------------------------------
# Recommendations (static guidance for future Maxwell runs)
# ---------------------------------------------------------------------------


def _canonical_example() -> dict[str, Any]:
    return {
        "description": (
            "Illustrative balanced 100 kHz, 1 A peak-phasor example (Arithmetic example only, NOT a solver result): "
            "SolidLoss=0.0012 W, V_drop=0.0024+j0.0003 V, R_ac=0.0024 ohm, S=0.0012+j0.00015 VA. "
            "evaluate_terminal_balance() returns PASS on this object."
        ),
        "solution_type": "EddyCurrent",
        "frequency_hz": 100000.0,
        "excitation": {"current_a": 1.0, "convention": "peak_phasor"},
        "solid_loss_w": 0.0012,
        "reported_resistance_ohm": 0.0024,
        "terminals": [
            {"name": "I_in", "conductor": "top_copper", "role": "in", "current_a": _cpx(1.0, 0.0), "voltage_v": _cpx(0.0026, 0.0004)},
            {"name": "I_out", "conductor": "top_copper", "role": "out", "current_a": _cpx(-1.0, 0.0), "voltage_v": _cpx(0.0002, 0.0001)},
        ],
        "reported_complex_power_va": _cpx(0.0012, 0.00015),
        "power_phase_deg": round(math.degrees(math.atan2(0.00015, 0.0012)), 6),
        "ports": [],
        "dc_reference": None,
        "units": {"current": "A", "voltage": "V", "power": "W", "resistance": "ohm"},
    }


def _recommended_exports() -> dict[str, Any]:
    ac_fields = [
        {"field": "solution_type", "unit": "-", "meaning": "'EddyCurrent' (AEDT runtime category 'AC Magnetic')", "existing_summaries": "available"},
        {"field": "excitation.current_a", "unit": "A", "meaning": "numeric assign_current amplitude (1.0 A)", "existing_summaries": "available (results[].amplitude_a)"},
        {"field": "excitation.convention", "unit": "-", "meaning": "'peak_phasor' (numeric assign_current is a peak phasor; SolidLoss is time-average W)", "existing_summaries": "available (peak_phasor_AEDT_assign_current_numeric)"},
        {"field": "solid_loss_w", "unit": "W", "meaning": "time-average SolidLoss from raw .sd SL(<W>) or PyAEDT SI crosscheck", "existing_summaries": "available"},
        {"field": "reported_resistance_ohm", "unit": "ohm", "meaning": "R_ac reported by runner = 2*P_solid/I_peak^2", "existing_summaries": "available (r_ac_equivalent_ohm)"},
        {"field": "terminals[].name / role / conductor", "unit": "-", "meaning": "inlet I_in and outlet I_out, face ids, plane, normal, sign convention", "existing_summaries": "assignment metadata only (terminal_props; NOT a solved measurement)"},
        {"field": "terminals[].current_a", "unit": "A (complex phasor)", "meaning": "complex terminal current entering the conductor body; {real, imag} or {magnitude, phase_deg}; surface integral of normal J over each terminal face", "existing_summaries": "MISSING"},
        {"field": "terminals[].voltage_v", "unit": "V (complex phasor)", "meaning": "terminal potentials on a common reference, OR voltage_drop_v", "existing_summaries": "MISSING"},
        {"field": "voltage_drop_v", "unit": "V (complex phasor)", "meaning": "V_drop = V(terminals[0]) - V(terminals[1]) along an explicitly recorded conductor path from inlet to outlet (AC line integral of E is path-dependent: record path waypoints; if no reliable path, record the gap instead of fabricating a voltage)", "existing_summaries": "MISSING"},
        {"field": "reported_complex_power_va", "unit": "VA (complex)", "meaning": "terminal complex power S = P + jQ = 0.5*V_drop*conj(I_peak)", "existing_summaries": "MISSING"},
        {"field": "power_phase_deg", "unit": "deg", "meaning": "angle(S) = angle(V_drop) - angle(I_peak)", "existing_summaries": "MISSING"},
        {"field": "poynting_power_w", "unit": "W", "meaning": "optional independent closed-surface time-average Poynting flux over a vacuum box around the copper", "existing_summaries": "MISSING (optional)"},
    ]
    return {
        "purpose": (
            "Minimum fields a future Maxwell 3D 2via-coupon run must export (SI units, per solved case) so "
            "scripts/check_maxwell_terminal_balance_v018.py can verify terminal current, complex power and loss "
            "balance instead of returning INSUFFICIENT_TERMINAL_EVIDENCE."
        ),
        "where_to_record": (
            "Add one 'terminal_evidence' object per solved case (sibling of results[] or inside results[0]) matching "
            "canonical_terminal_evidence_schema; keep existing excitation / solid-loss / R_ac fields unchanged."
        ),
        "eddy_current": {
            "solution_type": "EddyCurrent (AEDT 2026 R1 runtime category 'AC Magnetic')",
            "excitation": "1 A numeric assign_current at phase 0 deg on the inlet terminal face; convention 'peak_phasor'.",
            "fields": ac_fields,
            "postprocess_formulas": [
                "S_in = 0.5 * sum_k( V_k * conj(I_k) )   [peak phasor; I_k entering conductor body, or all outward-normal with S_in = -0.5*sum_k V_k*conj(I_k_out)]",
                "P_terminal = Re(S_in);  Q_terminal = Im(S_in)",
                "R_loss = 2 * P_solid / I_peak^2 ;  R_from_V = Re(S_in) / (0.5 * I_ref^2) = Re(V_drop / I_ref)",
                "X_from_V = Im(S_in) / (0.5 * I_ref^2) = Im(V_drop / I_ref)   [reported, not gated]",
                "kcl_relative_imbalance = abs(sum_k I_k) / I_ref",
                "terminal_power_relative_difference = abs(P_terminal - P_solid) / P_solid",
                "r_relative_difference = abs(R_from_V - R_loss) / R_loss",
                "power_phase_deg = degrees(atan2(Im(S_in), Re(S_in)))",
                "implied_factor_k = R_reported * I_ref^2 / P_solid   [2.0 for peak_phasor; 1.0 for rms/dc]",
            ],
            "acceptance_thresholds": {
                "kcl_relative_imbalance": 0.01,
                "terminal_magnitude_relative_deviation": 0.01,
                "terminal_power_vs_solid_loss_relative_diff": 0.02,
                "r_from_voltage_vs_r_from_loss_relative_diff": 0.01,
                "reported_complex_power_consistency": 0.02,
                "power_phase_deg": 0.5,
                "convention_factor_k": 0.01,
            },
            "extraction_notes": [
                "V0.1.4-V0.1.7 raw .aedt/.aedtresults files were deleted after SHA-256 manifests; compact summaries alone cannot supply field integrals, so a new solve with field data retained until postprocessing is required (reuse artifacts/maxwell_via_anchor_plan_v016.json, all executed=false).",
                "Terminal currents: surface integral of normal J over each terminal face; record face ids, plane, normal and sign. Terminal faces border the Region at x=0; resolve face ids at runtime (V0.1.4 observed 10 and 38, reference only).",
                "Fields-calculator and report expression names are candidates: enumerate them at runtime with m3d.post.available_report_quantities before extracting; do not assume syntax.",
                "Record complex values as {real, imag} or {magnitude, phase_deg} in SI units; never store mW/mA/mV/mOhm values in *_w/*_a/*_v/*_ohm fields.",
            ],
        },
        "dc_conduction": {
            "solution_type": "DC Conduction (separate solution type; NO case exists in V0.1.4-V0.1.7 summaries)",
            "excitation": "1 A DC (0 Hz) current excitation; convention 'dc'; no peak/RMS factor, no 0.5 factor, no factor 2 in R = P/I^2.",
            "fields": [
                {"field": "solution_type", "unit": "-", "meaning": "'DC Conduction'", "existing_summaries": "MISSING (no DC case)"},
                {"field": "excitation.current_a", "unit": "A", "meaning": "1.0 A DC excitation amplitude", "existing_summaries": "MISSING"},
                {"field": "excitation.convention", "unit": "-", "meaning": "'dc'", "existing_summaries": "MISSING"},
                {"field": "solid_loss_w", "unit": "W", "meaning": "DC ohmic loss (OhmicLoss / DC ohmic SolidLoss; exact report quantity name to be enumerated at runtime)", "existing_summaries": "MISSING"},
                {"field": "terminals[].current_a", "unit": "A (real)", "meaning": "terminal DC currents entering body; sum must vanish", "existing_summaries": "MISSING"},
                {"field": "terminals[].voltage_v", "unit": "V (real)", "meaning": "DC terminal potentials on a common reference, or voltage_drop_v = V_in - V_out", "existing_summaries": "MISSING"},
                {"field": "reported_resistance_ohm", "unit": "ohm", "meaning": "R_dc reported by runner = P_dc/I_dc^2 (equals (V_in - V_out)/I_dc)", "existing_summaries": "MISSING"},
                {"field": "dc_reference", "unit": "-", "meaning": "carry {solid_loss_w, current_a} into the low-frequency EddyCurrent case for the 0.5 loss-ratio check", "existing_summaries": "MISSING"},
            ],
            "postprocess_formulas": [
                "P_dc = DC ohmic loss (W);  R_dc_from_loss = P_dc / I_dc^2   [NO factor 2]",
                "R_dc_from_voltage = (V_in - V_out) / I_dc = Re(sum_k V_k conj(I_k)) / I_dc^2",
                "kcl_relative_imbalance = abs(sum_k I_k) / I_dc",
                "dc_resistance_consistency = abs(R_dc_from_loss - R_dc_from_voltage) / R_dc <= 1%",
                "P_ac(low-f, peak phasor) / P_dc = 0.5 * (I_ac / I_dc)^2   -> 0.5 at equal numeric amplitude (PHYS-02)",
                "R_dc anchor consistency: abs(R_ac(low f) - R_dc) / R_dc <= 1% (LF-01)",
            ],
            "notes": [
                "DC Conduction setup/report quantity names (e.g. OhmicLoss, SolidLoss) are unverified candidates; enumerate at runtime before a live attempt.",
                "Keep the DC case on the same geometry signature as the EddyCurrent coupon so R_dc and R_ac(low f) are comparable.",
            ],
        },
        "series_parallel_ports": {
            "series": {
                "rule": (
                    "For conductors in series record every terminal pair; each terminal pair of a series path must carry the same "
                    "complex current (|I_a| = |I_b| = I_ref within 1%, opposite entering signs), terminal voltage drops add: "
                    "V_drop_total = sum_segments V_drop_k, S_total = sum_segments S_k, and per-conductor net current sum_k I_k = 0."
                ),
                "required_fields": ["terminals[].current_a (every terminal)", "terminals[].voltage_v or per-segment voltage_drop_v", "ports[] with turns/polarity when a segment is a winding"],
            },
            "parallel": {
                "rule": (
                    "For parallel branches record every branch terminal and the common return: sum_k I_branch_k = I_total complex "
                    "within 1% (all branches enter at the split node), branch voltage drops are equal within 1%, "
                    "I_total = excitation.current_a, and S_in = 0.5*I_total*conj(V_drop) is compared with SolidLoss as usual."
                ),
                "required_fields": ["terminals[].current_a for each branch and return", "terminals[].voltage_v at split/return nodes or voltage_drop_v", "excitation.current_a = total port current"],
                "note": "The checker skips the per-terminal |I_k| = I_ref gate when >2 terminals or ports[] are present, and applies KCL sum(I_k)=0 plus the power/voltage-drop checks.",
            },
            "multi_conductor_net_ampturn": {
                "rule": "For multi-winding / multi-port models export ports[] with port_id, turns N, polarity (+1/-1), complex port current entering the dotted terminal; gate |sum_p N_p*polarity_p*I_p| / sum_p |N_p*I_p| <= 1%.",
                "required_fields": ["ports[].port_id", "ports[].turns", "ports[].polarity", "ports[].current_a"],
                "applicability": "Not applicable to the existing 2-terminal single-loop coupon; required only when the model has multiple conductors/windings where net MMF balance is expected.",
            },
        },
        "peak_phasor_convention": {
            "declaration": "excitation.convention = 'peak_phasor' for EddyCurrent runs; 'dc' for DC Conduction; 'rms' only if currents are truly RMS-scaled.",
            "rules": [
                "Peak phasor: S = 0.5 * V_drop * conj(I_peak); P_solid (time-average) = 0.5 * R_ac * I_peak^2; R_ac = 2*P_solid/I_peak^2; R_from_V = Re(V_drop/I_peak).",
                "RMS phasor (only if declared rms): S = V_drop * conj(I_rms); R = P_solid/I_rms^2; implied factor k = R*I^2/P_solid = 1.0.",
                "DC Conduction: real quantities only; P_dc = V_drop*I_dc; R_dc = P_dc/I_dc^2; implied k = 1.0; no factor 2 and no 0.5 factor.",
                "Low-frequency check: at the same numeric amplitude, time-average P_solid(low-f EddyCurrent, peak phasor) must equal 0.5 * P_dc; if P_ac ~ P_dc, the amplitude was RMS-scaled or the DC factor 2 was misapplied.",
                "Wrong-DC check: reporting R_dc = 2*P_dc/I_dc^2 (implied k=2 instead of 1) or P_ac(low f, peak) ~ P_dc both indicate factor-2 / RMS-vs-peak mixing; the checker rejects both.",
                "The config field name current_rms_a is a legacy misnomer; the numeric assign_current amplitude is applied as a peak phasor and SolidLoss is time-averaged (inherited from the validated block benchmark; independent DC Conduction confirmation still missing).",
                "Never mix 0.5*V*I* with RMS-scaled currents or V*I* with peak currents; the checker flags reported R/S that imply k != expected within 1%.",
            ],
        },
        "canonical_terminal_evidence_schema": _canonical_example(),
    }


def _recommendations() -> list[str]:
    return [
        "Treat terminal current / complex-power / loss balance as UNVERIFIED (INSUFFICIENT_TERMINAL_EVIDENCE) for every V0.1.4-V0.1.7 solved case: no summary retains per-terminal complex currents, terminal voltages, or terminal complex power; only excitation metadata (terminal_props, peak-phasor convention) and SolidLoss->R_ac arithmetic exist.",
        "Before any new live AEDT run, budget one 100 kHz EddyCurrent solve plus one 1 A DC Conduction solve on the same coupon geometry, keeping field results until postprocessing (reuse artifacts/maxwell_via_anchor_plan_v016.json, all executed=false); enumerate report quantities/fields-calculator syntax at runtime.",
        "Record a canonical 'terminal_evidence' block per solved case (per-terminal complex currents, terminal voltages or voltage_drop_v with a recorded path, reported S, power_phase_deg, turns/polarity for any multi-conductor ports, dc_reference for the low-frequency ratio) so this checker can return PASS/FAIL instead of INSUFFICIENT_TERMINAL_EVIDENCE.",
        "Keep SI units in *_a/*_v/*_w/*_ohm fields and label the convention explicitly ('peak_phasor' | 'rms' | 'dc'); never mix 0.5*V*I* with RMS currents or apply the peak factor 2 to DC (P_dc = I^2*R, R_dc = P_dc/I^2).",
        "For series/parallel/multi-winding extensions export every terminal and port (series carries the same complex current, parallel branch currents sum to the total with equal branch voltage drops, multi-winding net ampere-turn sum N*polarity*I = 0).",
        "Do not promote the V0.1.6 VERIFIED_LIVE_BENCHMARK status or the V0.1.7 UNVERIFIED_LIVE low-frequency anchor to terminal-balance / power-balance verified: those scopes cover R_ac and mesh convergence of the simplified 2via coupon only. Hardware remains NOT_RELEASED.",
        "Re-run `python scripts/check_maxwell_terminal_balance_v018.py` (read-only) after new summaries are added; it re-derives balances purely from the retained summary fields and never launches AEDT.",
    ]


def _residual_limitations() -> list[str]:
    return [
        "Read-only scan of compact summaries only; raw .aedt/.aedtresults field data for V0.1.4-V0.1.7 were deleted after SHA-256 manifests, so no field-level re-extraction was possible. The tool never imported ansys/pyaedt or launched AEDT.",
        "No DC Conduction summary exists in V0.1.4-V0.1.7: DC 1 A balance checks are implemented in the calculator and verified only on synthetic fixtures, not on solver output.",
        "The calculator verifies arithmetic / convention consistency of supplied terminal evidence; it cannot detect physically consistent but solver-fabricated data, discretization error of V, or path-dependent voltage ambiguity in EddyCurrent beyond requiring the path to be recorded.",
        "The first V0.1.6 partial attempt (artifacts/maxwell_via3d_validation_v016/) is included as historical evidence only; its two solved cases duplicate the V0.1.6 complete campaign with identical values and are not independent evidence.",
        "Terminal assignment metadata (terminal_props: 1.0 A, phase 0 deg, faces 10/38, point-out flags) is excitation setup, not a solved terminal measurement, and is never counted as terminal evidence.",
        "Passing the synthetic fixture suite proves only the tested calculator behavior on synthetic data; it is not hardware release, transformer-level validation, thermal qualification or proof of solver accuracy.",
        "Hardware remains NOT_RELEASED; no fabrication, insulation, thermal or energization claim is made.",
    ]


# ---------------------------------------------------------------------------
# Audit orchestration
# ---------------------------------------------------------------------------


def run_balance_audit(root: Path = ROOT) -> dict[str, Any]:
    """Read-only scan of all default summaries under ``root``; returns the report dict."""
    root = Path(root)
    inputs: list[dict[str, Any]] = []
    case_records: list[dict[str, Any]] = []
    hashes_before: dict[str, str | None] = {}
    total_errors: list[str] = []

    for source in DEFAULT_SOURCES:
        rel = source["relpath"]
        path = root / rel
        entry: dict[str, Any] = {
            "source_id": source["source_id"],
            "version": source["version"],
            "role": source["role"],
            "relpath": rel,
            "exists": path.is_file(),
            "size_bytes": None,
            "sha256": None,
            "schema_version": None,
            "declared_status": None,
            "verified_live_benchmark": None,
            "n_cases": 0,
            "n_solved": 0,
            "kind": None,
            "parse_error": None,
            "read_only_unchanged": None,
        }
        if not path.is_file():
            inputs.append(entry)
            hashes_before[source["source_id"]] = None
            total_errors.append(f"missing input: {rel}")
            continue
        raw = path.read_bytes()
        canonical = raw.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
        sha = _sha256_bytes(canonical)
        hashes_before[source["source_id"]] = sha
        entry["size_bytes"] = len(canonical)
        entry["sha256"] = sha
        try:
            doc = json.loads(raw.decode("utf-8"))
            if not isinstance(doc, dict):
                raise ValueError("top-level JSON value is not an object")
        except Exception as exc:  # malformed / unreadable input is recorded, never hidden
            entry["parse_error"] = f"{type(exc).__name__}: {exc}"
            total_errors.append(f"parse error in {rel}: {exc}")
            inputs.append(entry)
            continue

        entry["schema_version"] = doc.get("schema_version") if isinstance(doc.get("schema_version"), str) else None
        entry["declared_status"] = doc.get("status") if isinstance(doc.get("status"), str) else None
        if isinstance(doc.get("verified_live_benchmark"), bool):
            entry["verified_live_benchmark"] = doc["verified_live_benchmark"]

        if isinstance(doc.get("cases"), list):
            entry["kind"] = "campaign_summary"
            records = _extract_campaign_cases(source, doc, sha)
        elif isinstance(doc.get("results"), list):
            entry["kind"] = "single_run_summary"
            records = _extract_single_run_cases(source, doc, sha)
        else:
            entry["kind"] = "unrecognized"
            entry["parse_error"] = "neither cases[] nor results[] found"
            total_errors.append(f"unrecognized summary layout: {rel}")
            records = []
        entry["n_cases"] = len(records)
        entry["n_solved"] = sum(1 for r in records if r["solved"])
        inputs.append(entry)
        for rec in records:
            case_records.append(_build_case_record(rec))

    # read-only verification: re-read and compare SHA-256 after the scan
    for entry in inputs:
        path = root / entry["relpath"]
        before = hashes_before.get(entry["source_id"])
        after = (
            _sha256_bytes(path.read_bytes().replace(b"\r\n", b"\n").replace(b"\r", b"\n"))
            if path.is_file()
            else None
        )
        entry["read_only_unchanged"] = (before is not None and before == after) if entry["exists"] else None
        entry["sha256_after"] = after

    # ---- summaries --------------------------------------------------------
    solved = [c for c in case_records if c["solved"]]
    failed_cases = [c for c in case_records if (not c["solved"]) and str(c["solve_status"]).upper() == "FAILED"]
    skipped_cases = [c for c in case_records if (not c["solved"]) and str(c["solve_status"]).upper() != "FAILED"]
    primary_ids = {s["source_id"] for s in DEFAULT_SOURCES if s["role"] == "primary"}
    primary_cases = [c for c in case_records if c["source_id"] in primary_ids]
    tb_pass = [c["case_uid"] for c in solved if c["terminal_balance"]["status"] == STATUS_PASS]
    tb_fail = [c["case_uid"] for c in solved if c["terminal_balance"]["status"] == STATUS_FAIL]
    tb_insufficient = [c["case_uid"] for c in solved if c["terminal_balance"]["status"] == STATUS_INSUFFICIENT]

    # duplicate / distinct physical points among solved cases
    groups: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
    for c in solved:
        rc = c["recomputed"]
        sig = (
            round(float(c["frequency_hz"]), 6) if _is_finite_number(c["frequency_hz"]) else None,
            round(float(c["mesh_max_length_mm"]), 6) if _is_finite_number(c["mesh_max_length_mm"]) else None,
            round(float(rc.get("r_ac_recomputed_ohm")), 12) if _is_finite_number(rc.get("r_ac_recomputed_ohm")) else None,
            round(float(rc.get("raw_solid_loss_w")), 12) if _is_finite_number(rc.get("raw_solid_loss_w")) else None,
        )
        groups.setdefault(sig, []).append(c)
    duplicates: list[dict[str, Any]] = []
    for sig, members in groups.items():
        if len(members) < 2:
            continue
        # only report cross-source duplicates or same-source repeated cases
        duplicates.append(
            {
                "signature": {
                    "frequency_hz": sig[0],
                    "mesh_max_length_mm": sig[1],
                    "r_ac_ohm": sig[2],
                    "raw_solid_loss_w": sig[3],
                },
                "cases": [m["case_uid"] for m in members],
                "source_ids": sorted({m["source_id"] for m in members}),
                "values_identical": True,
                "note": "identical (frequency, mesh, R_ac, SolidLoss) values: duplicate evidence, counted once as a physical point",
            }
        )
    duplicates.sort(key=lambda d: (d["cases"][0], d["cases"][1]))
    distinct_solved = len(groups)

    # ---- gap summary ------------------------------------------------------
    gap_counts: dict[str, dict[str, Any]] = {}
    for gap_id in GAP_CATALOG:
        present_in_solved = [
            c["case_uid"]
            for c in solved
            if gap_id not in c["gaps"]
        ]
        missing_in_solved = [c["case_uid"] for c in solved if gap_id in c["gaps"]]
        gap_counts[gap_id] = {
            "description": GAP_CATALOG[gap_id],
            "present_in_solved_cases": len(present_in_solved),
            "missing_in_solved_cases": len(missing_in_solved),
            "missing_in_all_cases": sum(1 for c in case_records if gap_id in c["gaps"]),
        }

    # ---- overall verdict --------------------------------------------------
    if tb_fail:
        overall_verdict = VERDICT_FAIL
        overall_status = STATUS_FAIL
        overall_reason = f"FAIL: terminal balance check failed for {tb_fail[:4]}"
    elif solved and len(tb_pass) == len(solved):
        overall_verdict = VERDICT_PASS
        overall_status = STATUS_PASS
        overall_reason = "PASS: terminal balance verified for every solved case"
    else:
        overall_verdict = VERDICT_UNVERIFIED
        overall_status = STATUS_INSUFFICIENT
        overall_reason = (
            f"INSUFFICIENT_TERMINAL_EVIDENCE: {len(tb_insufficient)} of {len(solved)} solved 2via-coupon cases retain "
            "no per-terminal complex current, terminal voltage or terminal complex power data; only SolidLoss->R_ac "
            "arithmetic and excitation metadata (peak-phasor convention, terminal_props) exist, so KCL / complex power / "
            "loss balance cannot be verified from existing summaries. No DC Conduction case exists."
        )

    example = _canonical_example()
    example_result = evaluate_terminal_balance({k: v for k, v in example.items() if k != "description"})

    report: dict[str, Any] = {
        "schema": SCHEMA,
        "schema_version": SCHEMA + "_v1",
        "revision": REVISION,
        "generated_at_utc": _utc_now(),
        "read_only": True,
        "read_only_policy": READ_ONLY_POLICY,
        "hardware_release_status": HARDWARE_RELEASE_STATUS,
        "scope": (
            "Maxwell 3D 2via double-layer copper coupon terminal current / complex power / loss balance evidence audit "
            "(existing V0.1.4, V0.1.5, V0.1.6 partial + complete and V0.1.7 low-frequency summaries read-only). "
            "Simplified coupon only - NOT a transformer, NOT hardware release."
        ),
        "overall_status": overall_status,
        "overall_verdict": overall_verdict,
        "overall_reason": overall_reason,
        "terminal_balance_verified": overall_status == STATUS_PASS,
        "thresholds": dict(DEFAULT_THRESHOLDS),
        "inputs": inputs,
        "summary": {
            "sources_total": len(DEFAULT_SOURCES),
            "sources_found": sum(1 for i in inputs if i["exists"]),
            "sources_parsed": sum(1 for i in inputs if i["exists"] and not i["parse_error"]),
            "inputs_read_only_unchanged": all(i["read_only_unchanged"] is not False for i in inputs),
            "cases_total": len(case_records),
            "cases_solved": len(solved),
            "cases_failed": len(failed_cases),
            "cases_skipped_or_not_run": len(skipped_cases),
            "primary_sources_cases_total": len(primary_cases),
            "primary_sources_cases_solved": sum(1 for c in primary_cases if c["solved"]),
            "distinct_solved_physical_points": distinct_solved,
            "duplicate_solved_case_records": len(solved) - distinct_solved,
            "solved_cases_with_terminal_currents": sum(1 for c in solved if c["evidence_inventory"]["terminal_currents"]),
            "solved_cases_with_terminal_voltages_or_drop": sum(1 for c in solved if c["evidence_inventory"]["terminal_voltages_or_drop"]),
            "solved_cases_with_terminal_complex_power": sum(1 for c in solved if c["evidence_inventory"]["terminal_complex_power"]),
            "solved_cases_with_power_phase_deg": sum(1 for c in solved if c["evidence_inventory"]["power_phase_deg"]),
            "solved_cases_with_poynting_flux_power": sum(1 for c in solved if c["evidence_inventory"]["poynting_flux_power"]),
            "solved_cases_with_canonical_terminal_block": sum(1 for c in solved if c["evidence_inventory"]["terminal_evidence_block"]),
            "solved_cases_with_flat_terminal_fields": sum(1 for c in solved if c["evidence_inventory"]["flat_scalar_terminal_fields"]),
            "dc_conduction_cases": sum(1 for c in case_records if c["solution_type"] == SOLUTION_DC),
            "multi_conductor_port_cases": sum(1 for c in case_records if c["evidence_inventory"]["multi_conductor_port_data"]),
            "solved_terminal_balance_pass": tb_pass,
            "solved_terminal_balance_fail": tb_fail,
            "solved_terminal_balance_insufficient": tb_insufficient,
            "all_solved_peak_phasor_arithmetic_consistent": all(
                c["recomputed"].get("peak_phasor_consistency") == "CONSISTENT"
                and (c["recomputed"].get("loss_source_consistency") or {}).get("status") == "PASS"
                and (c["recomputed"].get("r_ac_relative_diff") is not None and c["recomputed"]["r_ac_relative_diff"] <= 1e-6)
                for c in solved
            ) if solved else False,
        },
        "gap_summary": gap_counts,
        "cross_source_consistency": {
            "duplicate_solved_points": duplicates,
            "distinct_solved_physical_points": distinct_solved,
            "solved_case_records": len(solved),
            "notes": [
                "V0.1.5 optional 100k_coarse_repro reproduces the V0.1.4 100 kHz value exactly; it is duplicate evidence, not an independent point.",
                "The two solved V0.1.6 first-attempt cases are identical to the V0.1.6 complete campaign cases (same frequency/mesh/R_ac/SolidLoss); they are flagged as duplicates and not counted twice.",
                "All solved points are EddyCurrent; no DC Conduction case exists in any summary.",
            ],
        },
        "cases": case_records,
        "recommended_exports": _recommended_exports(),
        "canonical_example_verdict": {
            "status": example_result["status"],
            "verdict": example_result["verdict"],
            "checks_total": example_result["checks_total"],
            "failed_checks": example_result["failed_checks"],
            "note": "illustrative arithmetic example only, NOT a solver result; confirms the canonical terminal_evidence schema is accepted by the calculator",
        },
        "recommendations": _recommendations(),
        "residual_limitations": _residual_limitations(),
        "input_errors": total_errors,
    }
    return _clean(report)


# ---------------------------------------------------------------------------
# Markdown rendering
# ---------------------------------------------------------------------------


def render_markdown(report: dict[str, Any]) -> str:
    lines: list[str] = []
    s = report.get("summary") or {}
    lines.append("# Maxwell 3D 2via coupon terminal current / complex power / loss balance audit (V0.1.8)")
    lines.append("")
    lines.append(f"- Overall status: **`{report['overall_status']}`** / verdict `{report['overall_verdict']}`")
    lines.append(f"- Terminal balance verified: `{_fmt(report.get('terminal_balance_verified'))}` · Hardware: `{report.get('hardware_release_status')}`")
    lines.append(f"- Generated (UTC): `{report.get('generated_at_utc')}` · schema `{report.get('schema')}` · read-only `{_fmt(report.get('read_only'))}`")
    lines.append(f"- Scope: {report.get('scope')}")
    lines.append(f"- Reason: {report.get('overall_reason')}")
    lines.append("")
    lines.append("## Inputs (read-only, SHA-256 verified unchanged)")
    lines.append("")
    lines.append("| Source | Version | Role | Relpath | Status | Cases | Solved | Size (B) | SHA-256 (16) | Unchanged |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|")
    for inp in report.get("inputs", []):
        lines.append(
            f"| `{inp['source_id']}` | {inp['version']} | {inp['role']} | `{inp['relpath']}` | `{inp['declared_status']}` | "
            f"{inp['n_cases']} | {inp['n_solved']} | {inp['size_bytes']} | `{(inp['sha256'] or '')[:16]}` | `{_fmt(inp['read_only_unchanged'])}` |"
        )
    lines.append("")
    lines.append("## Summary")
    lines.append("")
    lines.append(f"- Summaries scanned: {s.get('sources_found')}/{s.get('sources_total')} found, {s.get('sources_parsed')} parsed; all inputs unchanged: `{_fmt(s.get('inputs_read_only_unchanged'))}`")
    lines.append(
        f"- Case records: {s.get('cases_total')} total = {s.get('cases_solved')} solved + {s.get('cases_failed')} failed + "
        f"{s.get('cases_skipped_or_not_run')} skipped/not-run; primary sources (V0.1.4/V0.1.5/V0.1.6-complete/V0.1.7): "
        f"{s.get('primary_sources_cases_total')} cases / {s.get('primary_sources_cases_solved')} solved"
    )
    lines.append(
        f"- Distinct solved physical points: {s.get('distinct_solved_physical_points')} "
        f"(duplicate solved case records: {s.get('duplicate_solved_case_records')})"
    )
    lines.append(
        f"- Solved cases with terminal currents: {s.get('solved_cases_with_terminal_currents')} · terminal voltages/drop: "
        f"{s.get('solved_cases_with_terminal_voltages_or_drop')} · terminal complex power: {s.get('solved_cases_with_terminal_complex_power')} · "
        f"power phase: {s.get('solved_cases_with_power_phase_deg')} · Poynting power: {s.get('solved_cases_with_poynting_flux_power')} · "
        f"canonical terminal_evidence block: {s.get('solved_cases_with_canonical_terminal_block')}"
    )
    lines.append(
        f"- Terminal balance verdicts on solved cases: PASS {len(s.get('solved_terminal_balance_pass') or [])} · FAIL "
        f"{len(s.get('solved_terminal_balance_fail') or [])} · INSUFFICIENT_TERMINAL_EVIDENCE "
        f"{len(s.get('solved_terminal_balance_insufficient') or [])}"
    )
    lines.append(
        f"- Peak-phasor arithmetic `R_ac = 2*SolidLoss/I^2`, implied factor k=2 and loss provenance consistent on all solved cases: "
        f"`{_fmt(s.get('all_solved_peak_phasor_arithmetic_consistent'))}` · DC Conduction cases: {s.get('dc_conduction_cases')} · "
        f"multi-conductor port cases: {s.get('multi_conductor_port_cases')}"
    )
    lines.append("")
    lines.append("## Per-case terminal evidence, recomputation and verdict")
    lines.append("")
    lines.append("| Case (source:case_id) | f (kHz) | Mesh (mm) | Solve | R_ac rep. (mΩ) | R_ac recomp. (mΩ) | rel diff | k = R·I²/P | Peak conv. | Terminals? | TB status |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|---|")
    for c in report.get("cases", []):
        rc = c.get("recomputed") or {}
        freq_khz = (c["frequency_hz"] / 1000.0) if _is_finite_number(c.get("frequency_hz")) else None
        r_rep = rc.get("r_ac_reported_ohm")
        r_rec = rc.get("r_ac_recomputed_ohm")
        inv = c.get("evidence_inventory") or {}
        terms = "yes" if inv.get("terminal_currents") and inv.get("terminal_voltages_or_drop") else "no"
        lines.append(
            f"| `{c['case_uid']}` | {_fmt(freq_khz)} | {_fmt(c.get('mesh_max_length_mm'))} | `{c['solve_status']}` | "
            f"{_fmt(r_rep * 1e3 if _is_finite_number(r_rep) else None)} | {_fmt(r_rec * 1e3 if _is_finite_number(r_rec) else None)} | "
            f"{_fmt(rc.get('r_ac_relative_diff'), 3)} | {_fmt(rc.get('implied_peak_factor_k'), 5)} | "
            f"`{rc.get('peak_phasor_consistency', 'n/a')}` | {terms} | `{c['terminal_balance']['status']}` |"
        )
    lines.append("")
    lines.append("### Per-case details")
    lines.append("")
    for c in report.get("cases", []):
        tb = c["terminal_balance"]
        rc = c.get("recomputed") or {}
        inv = c.get("evidence_inventory") or {}
        lines.append(f"#### `{c['case_uid']}` — `{tb['status']}` / `{tb['verdict']}`")
        lines.append("")
        if c["solved"]:
            lines.append(
                f"- Recomputed: SolidLoss={_fmt(rc.get('raw_solid_loss_w'))} W, I={_fmt(rc.get('amplitude_a'))} A, "
                f"R_ac_reported={_fmt(rc.get('r_ac_reported_ohm'))} Ω, R_ac_recomputed={_fmt(rc.get('r_ac_recomputed_ohm'))} Ω "
                f"(rel diff {_fmt(rc.get('r_ac_relative_diff'), 3)}), implied k={_fmt(rc.get('implied_peak_factor_k'), 6)}, "
                f"peak convention `{rc.get('peak_phasor_consistency')}`"
            )
            lc = rc.get("loss_source_consistency") or {}
            lines.append(
                f"- Loss provenance: result={_fmt(lc.get('result_raw_solid_loss_w'))} W, raw_points={_fmt(lc.get('raw_points_solid_loss_w'))} W, "
                f"postprocess={_fmt(lc.get('postprocess_solid_loss_w'))} W, PyAEDT crosscheck raw={_fmt(lc.get('pyaedt_crosscheck_raw_w'))} W, "
                f"max rel diff {_fmt(lc.get('max_relative_diff'), 3)} -> `{lc.get('status')}`"
            )
            lines.append(
                f"- Terminal evidence available: terminal currents `{_fmt(inv.get('terminal_currents'))}`, terminal voltages/drop "
                f"`{_fmt(inv.get('terminal_voltages_or_drop'))}`, terminal complex power `{_fmt(inv.get('terminal_complex_power'))}`, "
                f"power phase `{_fmt(inv.get('power_phase_deg'))}`, multi-conductor ports `{_fmt(inv.get('multi_conductor_port_data'))}`, "
                f"Poynting power `{_fmt(inv.get('poynting_flux_power'))}`; excitation assignment metadata only (not a measurement): "
                f"`{_fmt(inv.get('terminal_assignment_metadata_only'))}`"
            )
            tb_checks = tb.get("checks") or []
            passed = [x["id"] for x in tb_checks if x["status"] == STATUS_PASS]
            ne = [x["id"] for x in tb_checks if x["status"] == STATUS_NE and x["required"]]
            lines.append(
                f"- Calculator: checks PASS ({len(passed)}): {', '.join('`' + p + '`' for p in passed[:8])}; "
                f"required NOT_EVALUABLE ({len(ne)}): {', '.join('`' + p + '`' for p in ne)}"
            )
            if tb.get("recomputed"):
                trc = tb["recomputed"]
                lines.append(f"- Calculator recomputed: {json.dumps({k: trc[k] for k in ('r_loss_from_solid_loss_ohm', 'p_terminal_w', 'r_from_voltage_ohm', 'kcl_relative_imbalance', 'implied_factor_k_from_reported_r') if k in trc}, ensure_ascii=False)}")
            if c.get("not_performed_declared"):
                lines.append("- Declared not performed in the summary: " + "; ".join(c["not_performed_declared"]))
        else:
            lines.append(f"- Not solved (`{c['solve_status']}`): {rc.get('not_solved_reason')!r}; no field solution exists, so no terminal quantities can be extracted.")
        lines.append(
            "- Gaps: "
            + ", ".join(f"`{g}`" for g in c.get("gaps", []))
        )
        lines.append("")
    lines.append("## Gaps across solved cases")
    lines.append("")
    lines.append("| Gap id | Present in solved cases | Missing in solved cases | Missing in all cases | Description |")
    lines.append("|---|---|---|---|---|")
    for gid, g in (report.get("gap_summary") or {}).items():
        lines.append(
            f"| `{gid}` | {g['present_in_solved_cases']} | {g['missing_in_solved_cases']} | {g['missing_in_all_cases']} | {g['description']} |"
        )
    lines.append("")
    lines.append("## Cross-source consistency")
    lines.append("")
    cs = report.get("cross_source_consistency") or {}
    for dup in cs.get("duplicate_solved_points") or []:
        sig = dup["signature"]
        lines.append(
            f"- Duplicate solved point ({_fmt(sig['frequency_hz'] / 1000.0 if _is_finite_number(sig['frequency_hz']) else None)} kHz, "
            f"{_fmt(sig['mesh_max_length_mm'])} mm mesh, R_ac={_fmt(sig['r_ac_ohm'])} Ω, SolidLoss={_fmt(sig['raw_solid_loss_w'])} W): "
            + ", ".join(f"`{x}`" for x in dup["cases"])
        )
    lines.append(f"- Distinct solved physical points: {cs.get('distinct_solved_physical_points')} from {cs.get('solved_case_records')} solved case records.")
    for note in cs.get("notes") or []:
        lines.append(f"- {note}")
    lines.append("")
    ex = report.get("canonical_example_verdict") or {}
    lines.append("## Canonical terminal_evidence example (arithmetic, not a solver result)")
    lines.append("")
    lines.append(
        f"- `evaluate_terminal_balance(canonical_terminal_evidence_schema)` -> `{ex.get('status')}` / `{ex.get('verdict')}` "
        f"({ex.get('checks_total')} checks, failed: {ex.get('failed_checks')})."
    )
    lines.append("")
    lines.append("## Recommended export fields and postprocessing for a future Maxwell run")
    lines.append("")
    rx = report.get("recommended_exports") or {}
    lines.append(f"- Where to record: {rx.get('where_to_record')}")
    lines.append("")
    lines.append("### EddyCurrent (1 A peak phasor, 100 kHz balance point and low-frequency anchor)")
    lines.append("")
    lines.append("| Field | Unit | Meaning | In existing summaries |")
    lines.append("|---|---|---|---|")
    for f in (rx.get("eddy_current") or {}).get("fields", []):
        lines.append(f"| `{f['field']}` | {f['unit']} | {f['meaning']} | {f['existing_summaries']} |")
    lines.append("")
    lines.append("Formulas (peak-phasor convention, `factor = 0.5`):")
    lines.append("")
    for formula in (rx.get("eddy_current") or {}).get("postprocess_formulas", []):
        lines.append(f"- `{formula}`")
    lines.append("")
    for note in (rx.get("eddy_current") or {}).get("extraction_notes", []):
        lines.append(f"- {note}")
    lines.append("")
    lines.append("### DC Conduction (1 A DC, separate solution type — absent from all existing summaries)")
    lines.append("")
    lines.append("| Field | Unit | Meaning | In existing summaries |")
    lines.append("|---|---|---|---|")
    for f in (rx.get("dc_conduction") or {}).get("fields", []):
        lines.append(f"| `{f['field']}` | {f['unit']} | {f['meaning']} | {f['existing_summaries']} |")
    lines.append("")
    lines.append("Formulas (DC: real quantities, no factor 2, no 0.5 factor):")
    lines.append("")
    for formula in (rx.get("dc_conduction") or {}).get("postprocess_formulas", []):
        lines.append(f"- `{formula}`")
    lines.append("")
    for note in (rx.get("dc_conduction") or {}).get("notes", []):
        lines.append(f"- {note}")
    lines.append("")
    lines.append("### Series / parallel ports and multi-conductor ampere-turn")
    lines.append("")
    sp = rx.get("series_parallel_ports") or {}
    for section in ("series", "parallel", "multi_conductor_net_ampturn"):
        sec = sp.get(section) or {}
        lines.append(f"- **{section}**: {sec.get('rule')}")
        if sec.get("required_fields"):
            lines.append(f"  - fields: {', '.join('`' + x + '`' for x in sec['required_fields'])}")
        if sec.get("note"):
            lines.append(f"  - note: {sec['note']}")
        if sec.get("applicability"):
            lines.append(f"  - applicability: {sec['applicability']}")
    lines.append("")
    lines.append("### Peak / RMS / DC convention rules")
    lines.append("")
    pc = rx.get("peak_phasor_convention") or {}
    lines.append(f"- Declaration: {pc.get('declaration')}")
    for rule in pc.get("rules", []):
        lines.append(f"- {rule}")
    lines.append("")
    schema_ex = rx.get("canonical_terminal_evidence_schema") or {}
    lines.append("### Canonical `terminal_evidence` block (JSON schema example)")
    lines.append("")
    lines.append("```json")
    lines.append(json.dumps({k: v for k, v in schema_ex.items() if k != "description"}, ensure_ascii=False, indent=2))
    lines.append("```")
    lines.append("")
    lines.append(f"_{schema_ex.get('description', '')}_")
    lines.append("")
    lines.append("## Recommendations")
    lines.append("")
    for item in report.get("recommendations", []):
        lines.append(f"- {item}")
    lines.append("")
    lines.append("## Residual limitations")
    lines.append("")
    for item in report.get("residual_limitations", []):
        lines.append(f"- {item}")
    lines.append("")
    lines.append("_Hardware remains NOT_RELEASED. This record-level audit did not launch AEDT or import ansys/pyaedt; passing synthetic fixtures proves only the tested calculator behavior._")
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _resolve_cli_path(root: Path, value: str | None, default_rel: Path) -> Path:
    if value is None:
        return root / default_rel
    candidate = Path(value)
    return candidate if candidate.is_absolute() else (root / candidate)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Read-only Maxwell 3D 2via coupon terminal current / complex power / loss balance checker and evidence-gap audit (V0.1.8)."
    )
    parser.add_argument("--root", default=str(ROOT), help="Project root to scan (default: repository root).")
    parser.add_argument("--output", default=None, help="Output JSON path (default: artifacts/validation/maxwell_terminal_balance_v018.json).")
    parser.add_argument("--md", default=None, help="Output Markdown path (default: artifacts/validation/maxwell_terminal_balance_v018.md).")
    parser.add_argument("--self-test", action="store_true", help="Run the built-in synthetic balance fixtures in memory and exit.")
    parser.add_argument("--quiet", action="store_true", help="Suppress stdout summary.")
    args = parser.parse_args(argv)

    if args.self_test:
        st = run_self_test()
        if not args.quiet:
            for fx in st["fixtures"]:
                flag = "OK  " if fx["ok"] else "FAIL"
                print(f"[{flag}] {fx['name']}: expected={fx['expected_status']} actual={fx['actual_status']} failed_checks={fx['failed_checks']}")
            print(f"self-test: {st['passed']}/{st['total']} fixtures matched expected verdicts")
        return 0 if st["all_ok"] else 1

    root = Path(args.root).resolve()
    report = run_balance_audit(root)
    out_path = _resolve_cli_path(root, args.output, DEFAULT_OUTPUT_REL)
    md_path = _resolve_cli_path(root, args.md, DEFAULT_MD_REL)
    json_text = json.dumps(_clean(report), ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    json_bytes = len(json_text.encode("utf-8"))
    if json_bytes > MAX_JSON_BYTES:
        print(f"ERROR: JSON report {json_bytes} B exceeds limit {MAX_JSON_BYTES} B", file=sys.stderr)
        return 2
    md_text = render_markdown(report)
    _atomic_write_text(out_path, json_text)
    _atomic_write_text(md_path, md_text)
    if not args.quiet:
        print(f"overall: {report['overall_status']} / {report['overall_verdict']}")
        s = report["summary"]
        print(
            f"cases: {s['cases_total']} total, {s['cases_solved']} solved, "
            f"{s['distinct_solved_physical_points']} distinct solved points; "
            f"terminal balance PASS {len(s['solved_terminal_balance_pass'])} / FAIL {len(s['solved_terminal_balance_fail'])} / "
            f"INSUFFICIENT {len(s['solved_terminal_balance_insufficient'])}"
        )
        print(f"json: {out_path} ({json_bytes} bytes)")
        print(f"md:   {md_path}")
    if report["overall_status"] == STATUS_FAIL:
        return 1
    if any(inp["exists"] is False and inp["role"] == "primary" for inp in report["inputs"]):
        return 2
    if report["input_errors"]:
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
