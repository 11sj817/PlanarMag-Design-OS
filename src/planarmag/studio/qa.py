"""Studio V1 independent QA, L4 experiment template/intake, and validation matrix (T20).

Scope and hard boundaries
------------------------
* Independent QA (``run_qa_checks``) inspects the existing Studio V1 modules,
  docs and tests read-only.  It never imports or calls production functions to
  compute its own reference values: all hand calculations live in this module
  (via barrel resistance, ``dT = Rth * P``, power/current/turns ratio/B, Dowell
  1-D limits/monotonicity, copper resistivity temperature correction, duty /
  rectangular-pulse harmonics, LLC resonant frequencies).  Production module
  outputs are compared *against* these independent values when the module is
  importable.
* Data provenance / leakage checks open SQLite databases strictly read-only
  (``file:...?mode=ro&immutable=1`` + ``PRAGMA query_only=ON``) and never modify
  databases, models, datasets, source artifacts or other agents' files.
* ``l4_template`` returns a blank low-energy measurement template with
  approval state ``PENDING`` and hardware ``NOT_RELEASED``; it contains no real
  measurement values.  ``import_l4_record`` reuses the existing
  ``planarmag.experiments.l4_measurements`` intake validator read-only, adds an
  independent SI/unit/uncertainty/source check, quarantines synthetic demo
  records unless ``demo_synthetic=True`` is explicit, and never writes to the
  main database.  Imported records always stay ``UNVERIFIED_L4_IMPORT``;
  ``formal_acceptance`` only means the strict raw-file SHA-256 gate passed.
* ``calibration_readiness`` is a process/validation gate only: it never
  calibrates, refits, promotes a model or releases hardware.
* ``build_validation_matrix`` maps the 20 V1 task roles to real deliverables
  on disk and optional passed-in statuses; it never hard-codes PASS/VERIFIED.
* Regression tests are optional (``run_tests=False`` by default); a missing
  module or an unexecuted check yields ``UNVERIFIED`` overall status, never
  ``VERIFIED``.

Hardware is always NOT_RELEASED.  Passing QA proves only the tested software
behaviour for the tested revision, never physical/hardware readiness.
"""

from __future__ import annotations

import ast
import copy
import hashlib
import importlib
import json
import math
import os
import re
import sqlite3
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

SCHEMA_VERSION = "1.0.0"
KIND = "studio_qa_v1"
HARDWARE_STATUS = "NOT_RELEASED"
QA_OUT_SUBDIR = Path("artifacts") / "v1_studio" / "qa"
ISSUE_STATUSES = ("PASS", "FAIL", "WARN", "UNVERIFIED")
OVERALL_STATUSES = ("VERIFIED", "FAILED", "UNVERIFIED")

MU_0_H_PER_M = 4.0e-7 * math.pi
COPPER_RHO_20_OHM_M = 1.724e-8
COPPER_ALPHA_20_PER_K = 3.93e-3

VIA_REF_D_M = 0.30e-3
VIA_REF_T_M = 25e-6
VIA_REF_L_M = 1.6e-3
VIA_REF_SIGMA_S_M = 58.0e6
VIA_REF_COUNT = 6


# ---------------------------------------------------------------------------
# Basic helpers
# ---------------------------------------------------------------------------


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _project_root() -> Path:
    return Path(__file__).resolve().parents[3]


def _json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (str, bool)):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, Mapping):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    if isinstance(value, (set, frozenset)):
        return sorted((_json_safe(v) for v in value), key=lambda x: str(x))
    return str(value)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _short(text: Any, limit: int = 300) -> str:
    s = str(text)
    return s if len(s) <= limit else s[: limit - 3] + "..."


def _rel_error(actual: float, expected: float) -> float | None:
    try:
        a = float(actual)
        e = float(expected)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(a) and math.isfinite(e)):
        return None
    denom = max(abs(e), 1e-300)
    return abs(a - e) / denom


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_finite_number(value: Any) -> bool:
    return _is_number(value) and math.isfinite(float(value))


def _check(
    cid: str,
    category: str,
    name: str,
    status: str,
    detail: str,
    **extra: Any,
) -> dict[str, Any]:
    if status not in ISSUE_STATUSES:
        raise ValueError(f"invalid check status {status!r}")
    out: dict[str, Any] = {
        "id": cid,
        "category": category,
        "name": name,
        "status": status,
        "detail": detail,
    }
    out.update({k: _json_safe(v) for k, v in extra.items()})
    return out


def _compare_check(
    cid: str,
    category: str,
    name: str,
    *,
    expected: float | None,
    actual: Any,
    rel_tol: float,
    abs_tol: float = 0.0,
    source: str = "",
    extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "expected": expected,
        "actual": actual,
        "rel_tol": rel_tol,
        "abs_tol": abs_tol,
        "source": source,
    }
    if extra:
        payload.update(extra)
    if expected is None or not _is_finite_number(expected):
        return _check(cid, category, name, "UNVERIFIED", "independent expected value unavailable", **payload)
    if not _is_finite_number(actual):
        return _check(cid, category, name, "FAIL", "module value missing or non-finite", **payload)
    a = float(actual)
    e = float(expected)
    diff = abs(a - e)
    rel = _rel_error(a, e)
    limit = max(abs_tol, rel_tol * abs(e))
    ok = diff <= limit
    payload["relative_error"] = rel
    payload["abs_error"] = diff
    return _check(
        cid,
        category,
        name,
        "PASS" if ok else "FAIL",
        f"|actual-expected|={diff:.3e}, rel_err={rel:.3e}, limit={limit:.3e}",
        **payload,
    )


# ---------------------------------------------------------------------------
# Independent hand-calculation helpers (pure math, no production imports)
# ---------------------------------------------------------------------------


def independent_via_rho(
    temp_c: float = 20.0,
    *,
    sigma_s_m: float = VIA_REF_SIGMA_S_M,
    rho20_ohm_m: float | None = None,
    alpha_per_k: float = COPPER_ALPHA_20_PER_K,
) -> float:
    rho20 = (1.0 / sigma_s_m) if rho20_ohm_m is None else rho20_ohm_m
    return rho20 * (1.0 + alpha_per_k * (temp_c - 20.0))


def independent_via_barrel(
    d_m: float = VIA_REF_D_M,
    t_m: float = VIA_REF_T_M,
    length_m: float = VIA_REF_L_M,
    sigma_s_m: float = VIA_REF_SIGMA_S_M,
    temp_c: float = 20.0,
    *,
    alpha_per_k: float = COPPER_ALPHA_20_PER_K,
    rho20_ohm_m: float | None = None,
    count: int = VIA_REF_COUNT,
) -> dict[str, float]:
    """Direct hand formula: A = pi*t*(d+t), R = rho(T)*L/A, parallel R/N."""
    area = math.pi * t_m * (d_m + t_m)
    rho20 = (1.0 / sigma_s_m) if rho20_ohm_m is None else rho20_ohm_m
    rho = rho20 * (1.0 + alpha_per_k * (temp_c - 20.0))
    single = rho * length_m / area
    return {
        "barrel_area_m2": area,
        "rho20_ohm_m": rho20,
        "rho_ohm_m": rho,
        "r_dc_single_ohm": single,
        "r_parallel_ohm": single / float(count),
        "count": float(count),
    }


def independent_copper_rho(
    temp_c: float,
    *,
    rho20_ohm_m: float = COPPER_RHO_20_OHM_M,
    alpha_per_k: float = COPPER_ALPHA_20_PER_K,
) -> float:
    return rho20_ohm_m * (1.0 + alpha_per_k * (temp_c - 20.0))


def independent_skin_depth(rho_ohm_m: float, frequency_hz: float, mu_r: float = 1.0) -> float:
    return math.sqrt(rho_ohm_m / (math.pi * frequency_hz * MU_0_H_PER_M * mu_r))


def independent_dowell_fr(
    thickness_m: float,
    frequency_hz: float,
    rho_ohm_m: float,
    m_layers: int = 1,
) -> float:
    """Dowell 1966 classical 1-D foil factor F_R = P_ac/P_dc (independent impl).

    Delta = t / skin_depth; F_R = Delta*[(sinh 2D + sin 2D)/(cosh 2D - cos 2D)
    + (2/3)*(m^2 - 1)*(sinh D - sin D)/(cosh D + cos D)].
    """
    if not (thickness_m > 0 and frequency_hz > 0 and rho_ohm_m > 0):
        raise ValueError("thickness, frequency and rho must be positive")
    if m_layers < 1:
        raise ValueError("m_layers must be >= 1")
    delta_skin = math.sqrt(rho_ohm_m / (math.pi * frequency_hz * MU_0_H_PER_M))
    d = thickness_m / delta_skin
    if d < 1e-3:
        term1 = 1.0 + (4.0 / 45.0) * d**4
        ratio = (d**3 / 3.0) / (2.0 + d * d)
    elif d > 50.0:
        term1 = d
        ratio = 1.0
    else:
        term1 = d * (math.sinh(2.0 * d) + math.sin(2.0 * d)) / (math.cosh(2.0 * d) - math.cos(2.0 * d))
        ratio = (math.sinh(d) - math.sin(d)) / (math.cosh(d) + math.cos(d))
    term2 = d * (2.0 / 3.0) * (m_layers * m_layers - 1) * ratio
    return term1 + term2


def independent_delta_t(
    rth_k_per_w: float,
    power_w: float,
    ambient_c: float | None = None,
) -> dict[str, float | None]:
    rise = rth_k_per_w * power_w
    return {
        "temperature_rise_k": rise,
        "hotspot_c": None if ambient_c is None else ambient_c + rise,
    }


def independent_rect_pulse(amplitude_a: float, duty: float) -> dict[str, Any]:
    """Unipolar rectangular pulse 0/A with duty D: DC=A*D, RMS=A*sqrt(D)."""
    if not (0.0 < duty <= 1.0) or amplitude_a <= 0:
        raise ValueError("duty must be in (0,1] and amplitude positive")
    return {
        "dc_a": amplitude_a * duty,
        "rms_a": amplitude_a * math.sqrt(duty),
        "fundamental_rms_a": math.sqrt(2.0) * amplitude_a * math.sin(math.pi * duty) / math.pi,
        "harmonic_rms": lambda h: math.sqrt(2.0) * amplitude_a * abs(math.sin(math.pi * h * duty)) / (math.pi * h),
    }


def independent_llc_tank(lr_h: float, lm_h: float, cr_f: float) -> dict[str, float]:
    fr = 1.0 / (2.0 * math.pi * math.sqrt(lr_h * cr_f))
    fp = 1.0 / (2.0 * math.pi * math.sqrt((lr_h + lm_h) * cr_f))
    return {
        "fr_hz": fr,
        "fp_hz": fp,
        "k_ratio": lm_h / lr_h,
        "zr_ohm": math.sqrt(lr_h / cr_f),
    }


def _first_present(mapping: Mapping[str, Any], keys: Sequence[str]) -> Any:
    for key in keys:
        if key in mapping and mapping[key] is not None:
            return mapping[key]
    return None


def independent_power_current_b(project: Mapping[str, Any]) -> dict[str, Any]:
    """Hand formulas for power/current/turns ratio/B from project SI fields."""
    out: dict[str, Any] = {"missing": []}
    vin = _first_present(project, ("input_voltage_v", "vin_v", "vin", "input_voltage"))
    vout = _first_present(project, ("output_voltage_v", "vout_v", "vout", "output_voltage"))
    pout = _first_present(project, ("output_power_w", "pout_w", "pout", "output_power"))
    freq = _first_present(project, ("frequency_hz", "switching_frequency_hz", "f_hz", "frequency"))
    eta = _first_present(project, ("efficiency_target", "efficiency", "target_efficiency", "eta_target", "eta"))
    winding = project.get("winding") if isinstance(project.get("winding"), Mapping) else {}
    core = project.get("core") if isinstance(project.get("core"), Mapping) else {}
    np_ = _first_present(winding, ("primary_turns", "primary_turns_total", "np", "n_primary"))
    ns_ = _first_present(winding, ("secondary_turns", "secondary_turns_total", "ns", "n_secondary"))
    ae = _first_present(core, ("ae_m2", "ae", "effective_area_m2"))
    for name, value in (("input_voltage_v", vin), ("output_voltage_v", vout), ("output_power_w", pout),
                        ("frequency_hz", freq), ("primary_turns", np_), ("secondary_turns", ns_), ("ae_m2", ae)):
        if value is None or not _is_finite_number(value):
            out["missing"].append(name)
    if out["missing"]:
        return out
    vin = float(vin); vout = float(vout); pout = float(pout); freq = float(freq)
    np_ = float(np_); ns_ = float(ns_); ae = float(ae)
    out["output_current_a"] = pout / vout
    out["turns_ratio"] = np_ / ns_
    out["volts_per_turn_v_per_turn"] = vin / np_
    out["volt_seconds_per_turn_vs"] = vin / (2.0 * freq * np_)
    vpri_pk = _first_present(project, ("primary_voltage_amplitude_v", "vpri_pk_v", "primary_voltage_v"))
    if vpri_pk is None:
        vpri_pk = vin
        if str(project.get("topology", "")).upper() == "LLC" and (
            str(project.get("llc_bridge", "")).lower() == "half" or str(project.get("bridge", "")).lower() == "half"
        ):
            vpri_pk = vin / 2.0
    out["vpri_pk_v"] = float(vpri_pk)
    out["b_pk_t"] = float(vpri_pk) / (4.0 * freq * np_ * ae)
    out["delta_b_t"] = 2.0 * out["b_pk_t"]
    if eta is not None and _is_finite_number(eta):
        eta_f = float(eta)
        if 1.0 < eta_f <= 100.0:
            eta_f = eta_f / 100.0
        if 0.0 < eta_f <= 1.0:
            out["input_power_w"] = pout / eta_f
            out["input_current_a"] = out["input_power_w"] / vin
        else:
            out["missing"].append("efficiency_target_range")
    else:
        out["missing"].append("efficiency_target")
    return out


def _selfcheck_constants() -> dict[str, Any]:
    """Validate independent formulas against literal hand-computed constants."""
    errors: list[str] = []
    via = independent_via_barrel()
    expectations = {
        "via_barrel_area_m2": (via["barrel_area_m2"], 2.5525440310417068e-08, 1e-12),
        "via_r_single_20c_ohm": (via["r_dc_single_ohm"], 1.0807338310749393e-03, 1e-12),
        "via_r_parallel6_20c_ohm": (via["r_parallel_ohm"], 1.8012230517915656e-04, 1e-12),
        "via_r_single_100c_ohm": (
            independent_via_barrel(temp_c=100.0)["r_dc_single_ohm"], 1.4205165475649002e-03, 1e-12
        ),
        "copper_rho_100c_ohm_m": (independent_copper_rho(100.0), 2.2660256e-08, 1e-12),
        "dowell_fr_m4_70um_200k": (independent_dowell_fr(70e-6, 200000.0, 1.0 / 58.0e6, 4), 1.0882186917043306, 1e-12),
        "delta_t_2k_per_w_10w_k": (independent_delta_t(2.0, 10.0, 25.0)["temperature_rise_k"], 20.0, 1e-12),
        "rect_dc_a": (independent_rect_pulse(10.0, 0.4)["dc_a"], 4.0, 1e-12),
        "rect_rms_a": (independent_rect_pulse(10.0, 0.4)["rms_a"], 6.324555320336759, 1e-12),
        "rect_fund_rms_a": (independent_rect_pulse(10.0, 0.4)["fundamental_rms_a"], 4.281258496040317, 1e-12),
        "llc_fr_hz": (independent_llc_tank(10e-6, 100e-6, 100e-9)["fr_hz"], 159154.94309189534, 1e-12),
        "llc_fp_hz": (independent_llc_tank(10e-6, 100e-6, 100e-9)["fp_hz"], 47987.02088783482, 1e-12),
    }
    max_rel = 0.0
    for name, (actual, expected, tol) in expectations.items():
        rel = _rel_error(actual, expected)
        if rel is None or rel > tol:
            errors.append(f"{name}: actual={actual!r} expected={expected!r} rel={rel!r}")
        else:
            max_rel = max(max_rel, rel)
    # Dowell limits / monotonicity of the independent function itself.
    low = independent_dowell_fr(70e-6, 1.0, 1.0 / 58.0e6, 4)
    if not (abs(low - 1.0) < 1e-6):
        errors.append(f"dowell low-frequency limit not 1: {low!r}")
    f_vals = [independent_dowell_fr(70e-6, f, 1.0 / 58.0e6, 4) for f in (50e3, 100e3, 200e3, 400e3)]
    t_vals = [independent_dowell_fr(t, 200e3, 1.0 / 58.0e6, 4) for t in (35e-6, 70e-6, 140e-6)]
    m_vals = [independent_dowell_fr(70e-6, 200e3, 1.0 / 58.0e6, m) for m in (1, 2, 4)]
    if not (all(b > a for a, b in zip(f_vals, f_vals[1:])) and all(b > a for a, b in zip(t_vals, t_vals[1:]))
            and all(b > a for a, b in zip(m_vals, m_vals[1:]))):
        errors.append("dowell independent monotonicity failed")
    return {"ok": not errors, "errors": errors, "max_relative_error": max_rel, "cases": len(expectations)}


# ---------------------------------------------------------------------------
# L4 low-energy experiment template, intake validation and calibration readiness
# ---------------------------------------------------------------------------

L4_SCHEMA_VERSION = "0.1.0"
L4_RECORD_TYPE = "L4_MEASUREMENT_RECORD_V016"
L4_DEFAULT_VERIFICATION_STATUS = "UNVERIFIED_L4_IMPORT"
L4_SYNTHETIC_MARKER = "SYNTHETIC_EXAMPLE_NOT_MEASUREMENT"
L4_SYNTHETIC_TAG_RE = re.compile(r"\bSYNTHETIC_[A-Z0-9_]+\b")
L4_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

L4_MEASUREMENT_TYPES = [
    "dc_4wire",
    "ac_impedance",
    "short_circuit_lcr",
    "open_circuit_lcr",
    "temperature_rise",
    "thermal_resistance",
]
L4_RAW_FILE_KINDS = [
    "instrument_csv",
    "instrument_export",
    "test_log",
    "calibration_record",
    "thermal_image",
    "photo",
    "other",
]
L4_COUPON_CLASSES = ["A_single_foil", "B_stack", "C_via", "D_transformer"]

L4_QUANTITY_RULES: dict[str, dict[str, Any]] = {
    "r_dc": {
        "si_unit": "ohm",
        "reported_units": {"ohm": 1.0, "mohm": 1e-3, "uohm": 1e-6, "kohm": 1e3},
        "measurement_types": ["dc_4wire"],
        "frequency_rule": "dc",
        "sign": "positive",
    },
    "r_ac": {
        "si_unit": "ohm",
        "reported_units": {"ohm": 1.0, "mohm": 1e-3, "uohm": 1e-6, "kohm": 1e3},
        "measurement_types": ["ac_impedance"],
        "frequency_rule": "ac",
        "sign": "positive",
    },
    "leakage_inductance": {
        "si_unit": "H",
        "reported_units": {"H": 1.0, "mH": 1e-3, "uH": 1e-6, "nH": 1e-9},
        "measurement_types": ["short_circuit_lcr"],
        "frequency_rule": "ac",
        "sign": "positive",
    },
    "magnetizing_inductance": {
        "si_unit": "H",
        "reported_units": {"H": 1.0, "mH": 1e-3, "uH": 1e-6, "nH": 1e-9},
        "measurement_types": ["open_circuit_lcr"],
        "frequency_rule": "ac",
        "sign": "positive",
    },
    "temperature_rise": {
        "si_unit": "K",
        "reported_units": {"K": 1.0, "mK": 1e-3, "degC": 1.0, "degF": 5.0 / 9.0},
        "measurement_types": ["temperature_rise"],
        "frequency_rule": "any",
        "sign": "non_negative",
    },
    "thermal_resistance": {
        "si_unit": "K/W",
        "reported_units": {"K/W": 1.0, "mK/W": 1e-3, "degC/W": 1.0},
        "measurement_types": ["thermal_resistance"],
        "frequency_rule": "any",
        "sign": "positive",
    },
    "r_ac_over_r_dc": {
        "si_unit": "1",
        "reported_units": {"1": 1.0, "%": 0.01},
        "measurement_types": ["ac_impedance"],
        "frequency_rule": "ac",
        "sign": "positive",
    },
}

L4_RESERVED_VERIFICATION_STATUSES = [
    "VERIFIED",
    "VALIDATED",
    "VALIDATED_INTERNAL",
    "VALIDATED_EXTERNAL",
    "REVIEWED",
    "UNVALIDATED",
    "REJECTED",
    "SUPERSEDED",
]


def _placeholder_fields(quantity: str | None, *, frequency_rule: str | None = None) -> dict[str, Any]:
    rule = L4_QUANTITY_RULES.get(quantity or "", {})
    return {
        "measurement_id": "<UNIQUE_MEASUREMENT_ID>",
        "sample_id": "<UNIQUE_SAMPLE_ID>",
        "value_si": None,
        "unit": rule.get("si_unit", "<SI_UNIT>"),
        "reported_value": None,
        "reported_unit": "<ENGINEERING_UNIT_OR_SI_UNIT>",
        "unit_conversion": {
            "from_unit": "<REPORTED_UNIT>",
            "to_unit": rule.get("si_unit", "<SI_UNIT>"),
            "factor": None,
            "provenance": "<WHY_THIS_FACTOR_IS_CORRECT>",
        },
        "uncertainty": {
            "standard_k1_si": None,
            "coverage_factor": "<k_GE_1>",
            "expanded_si": None,
            "method": "<GUM_OR_TRACEABLE_METHOD>",
            "budget_id": "<UNCERTAINTY_BUDGET_REF>",
        },
        "temperature_k": None,
        "conditions": {
            "measurement_type": rule.get("measurement_types", ["<MEASUREMENT_TYPE>"])[0],
            "frequency_hz": None,
            "excitation": {
                "kind": "<current|voltage>",
                "level": None,
                "unit": "<A_dc|A_rms|A_peak|V_dc|V_rms|V_peak>",
                "convention": "<dc|rms|peak>",
                "reversed": "<true|false>",
            },
            "calibration": {
                "open": "<true|false>",
                "short": "<true|false>",
                "load": "<true|false>",
                "reference_check": "<pass|fail>",
                "notes": "<CALIBRATION_NOTES>",
            },
            "sop_id": "<SOP_ID>",
            "humidity_rh": None,
            "ambient_temperature_k": None,
            "repetitions": None,
            "fixture": "<FIXTURE_ID>",
        },
        "measured_at": "<ISO8601_WITH_TIMEZONE>",
        "operator": "<OPERATOR_OR_ANON_CODE>",
        "instrument": {
            "model": "<INSTRUMENT_MODEL>",
            "serial": "<SERIAL>",
            "cal_due_utc": "<YYYY-MM-DD>",
            "fixture": "<FIXTURE_ID>",
        },
        "tier": "L4_EXPERIMENT",
        "raw_files": [
            {
                "kind": "<instrument_csv|instrument_export|test_log|calibration_record|thermal_image|photo|other>",
                "path": "<ARCHIVE_RELATIVE_PATH_NO_ABS_NO_DOTDOT>",
                "sha256": "<64_LOWERCASE_HEX_SHA256_OF_RAW_FILE>",
                "size_bytes": None,
                "description": "<RAW_FILE_DESCRIPTION>",
            }
        ],
        "verification_status": L4_DEFAULT_VERIFICATION_STATUS,
        "provenance": {
            "source_ref": "<DATA_SOURCE_OR_ARCHIVE_REF>",
            "version": "<SOURCE_VERSION>",
            "note": "<NOTES>",
        },
        "notes": "<OBSERVATIONS_OR_ANOMALIES_ONLY_NOT_VALUES>",
    }


def l4_template() -> dict[str, Any]:
    """Blank low-energy L4 measurement template (no real measurement values).

    All value-bearing slots are ``None`` or ``<PLACEHOLDER>`` strings; approval
    state is ``PENDING`` and hardware stays ``NOT_RELEASED``.
    """
    approved_pending = "PENDING"
    sections = [
        {
            "section_id": "dc_resistance",
            "label": "DC R (4-wire, reversed current)",
            "intake_record_target": True,
            "target_quantity": "r_dc",
            "measurement_type": "dc_4wire",
            "status": "TEMPLATE_NOT_MEASUREMENT",
            "approval_state": approved_pending,
            "fields": _placeholder_fields("r_dc"),
            "notes": "Use 4-wire DC with forward/reverse reversal; frequency_hz must be 0; excitation convention 'dc'.",
        },
        {
            "section_id": "ac_resistance",
            "label": "AC R (4-terminal impedance, single frequency)",
            "intake_record_target": True,
            "target_quantity": "r_ac",
            "measurement_type": "ac_impedance",
            "status": "TEMPLATE_NOT_MEASUREMENT",
            "approval_state": approved_pending,
            "fields": _placeholder_fields("r_ac"),
            "notes": "frequency_hz > 0; record open/short compensation and reference check; series-equivalent Rs convention.",
        },
        {
            "section_id": "lcr_short_leakage",
            "label": "LCR short-circuit leakage inductance",
            "intake_record_target": True,
            "target_quantity": "leakage_inductance",
            "measurement_type": "short_circuit_lcr",
            "status": "TEMPLATE_NOT_MEASUREMENT",
            "approval_state": approved_pending,
            "fields": _placeholder_fields("leakage_inductance"),
            "notes": "Primary-referred short-circuit LCR; SI unit H; AC frequency > 0; open/short calibration required.",
        },
        {
            "section_id": "lcr_open_magnetizing",
            "label": "LCR open-circuit magnetizing inductance (Lm)",
            "intake_record_target": True,
            "target_quantity": "magnetizing_inductance",
            "measurement_type": "open_circuit_lcr",
            "status": "TEMPLATE_NOT_MEASUREMENT",
            "approval_state": approved_pending,
            "fields": _placeholder_fields("magnetizing_inductance"),
            "notes": "Open-circuit LCR with explicit frequency, excitation level, temperature and calibration status.",
        },
        {
            "section_id": "lcr_table",
            "label": "LCR frequency-sweep table (LCR 表)",
            "intake_record_target": False,
            "target_quantity": None,
            "measurement_types": ["ac_impedance", "short_circuit_lcr", "open_circuit_lcr"],
            "status": "TEMPLATE_NOT_MEASUREMENT",
            "approval_state": approved_pending,
            "fields": {
                "raw_table_file": "<ARCHIVE_RELATIVE_LCR_EXPORT_WITH_SHA256>",
                "columns": ["frequency_hz", "r_s_ohm", "l_s_h", "q", "temperature_k", "excitation", "calibration_state"],
                "rows": None,
                "row_to_record_rule": "Each reported scalar (R_ac, leakage L, Lm, R_ac/R_dc) is imported as its own L4MeasurementRecord citing the raw file SHA-256.",
            },
            "notes": "Table template only; no numeric rows are stored here. Raw instrument export file must be archived with SHA-256.",
        },
        {
            "section_id": "oscilloscope_waveform",
            "label": "Oscilloscope waveform (raw capture + derived quantities)",
            "intake_record_target": False,
            "target_quantity": None,
            "status": "TEMPLATE_NOT_MEASUREMENT",
            "approval_state": approved_pending,
            "fields": {
                "raw_waveform_file": "<ARCHIVE_RELATIVE_CSV_OR_WFM_WITH_SHA256>",
                "channel_metadata": None,
                "timebase_s_per_div": None,
                "sample_rate_hz": None,
                "probe_attenuation": None,
                "trigger_and_bandwidth": "<TRIGGER_BANDWIDTH_LIMIT_SETTINGS>",
                "derived_rms_and_power_ref": "<ARCHIVE_RELATIVE_DERIVED_FILE_WITH_SHA256>",
                "uncertainty_budget_id": None,
            },
            "notes": "Raw waveform and derived RMS/power/efficiency are appendix artifacts (not a core L4MeasurementRecord target in the current intake schema). Derived values must cite the raw waveform SHA-256.",
        },
        {
            "section_id": "temperature",
            "label": "Temperature rise / thermal resistance",
            "intake_record_target": True,
            "target_quantity": "temperature_rise",
            "measurement_type": "temperature_rise",
            "alternative_target_quantity": "thermal_resistance",
            "status": "TEMPLATE_NOT_MEASUREMENT",
            "approval_state": approved_pending,
            "fields": _placeholder_fields("temperature_rise"),
            "notes": "temperature_rise in K (delta, offset-free; degC delta allowed via explicit conversion); thermal_resistance in K/W. Record ambient temperature, sensor calibration and self-heating check.",
        },
        {
            "section_id": "efficiency",
            "label": "Efficiency (derived from calibrated power measurements)",
            "intake_record_target": False,
            "target_quantity": None,
            "status": "TEMPLATE_NOT_MEASUREMENT",
            "approval_state": approved_pending,
            "fields": {
                "raw_input_power_file": "<ARCHIVE_RELATIVE_PATH_WITH_SHA256>",
                "raw_output_power_file": "<ARCHIVE_RELATIVE_PATH_WITH_SHA256>",
                "efficiency": None,
                "uncertainty_k1": None,
                "method": "<DIRECT_POWER_ANALYZER_OR_SCOPE_INTEGRATION>",
                "conditions_ref": "<TEST_CONDITION_ID>",
            },
            "notes": "Efficiency is a derived quantity (not a core L4MeasurementRecord target in the current schema); keep raw channel data with SHA-256 and propagate uncertainty to the efficiency value.",
        },
    ]
    template: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "template_type": "L4_LOW_ENERGY_EXPERIMENT_TEMPLATE_V1",
        "template_status": "TEMPLATE_NOT_MEASUREMENT",
        "contains_real_measurements": False,
        "hardware_status": HARDWARE_STATUS,
        "safety_state": "NOT_RELEASED",
        "approval_state": "PENDING",
        "energization_authorized": False,
        "notice": (
            "Blank low-energy L4 experiment template. It contains no real measurement values, "
            "is not an instrument output, does not authorize energization, fabrication or "
            "hardware release. All approvals are PENDING and hardware is NOT_RELEASED."
        ),
        "purpose": (
            "Collect traceable L4 low-energy coupon measurements (DC R, AC R, LCR leakage/Lm, "
            "temperature rise, efficiency, oscilloscope waveforms) and validate records before "
            "any read-only observation comparison. Import never promotes a record to VERIFIED."
        ),
        "required_approvals": [
            {"approval_id": "user_or_project_lead_written_authorization", "approver_role": "User / project lead", "state": "PENDING", "evidence_required": "<SIGNED_AUTHORIZATION_REF_AND_DATE>"},
            {"approval_id": "independent_engineering_review", "approver_role": "Independent qualified engineer", "state": "PENDING", "evidence_required": "<REVIEW_RECORD_REF_AND_DATE>"},
            {"approval_id": "test_plan_and_criteria_freeze", "approver_role": "Engineering review board", "state": "PENDING", "evidence_required": "<FROZEN_PLAN_VERSION_AND_APPROVAL_REF>"},
            {"approval_id": "lab_ehs_approval", "approver_role": "Laboratory safety / EHS officer", "state": "PENDING", "evidence_required": "<EHS_APPROVAL_REF_AND_DATE>"},
            {"approval_id": "data_management_approval", "approver_role": "Data owner / project lead", "state": "PENDING", "evidence_required": "<ARCHIVE_POLICY_REF_AND_OWNER>"},
            {"approval_id": "procurement_or_fab_approval_if_needed", "approver_role": "User / project lead", "state": "PENDING", "evidence_required": "<PURCHASE_OR_FAB_APPROVAL_REF_OR_NOT_APPLICABLE>"},
            {"approval_id": "model_or_code_change_approval_if_needed", "approver_role": "Repository maintainer / reviewer", "state": "PENDING", "evidence_required": "<CHANGE_REVIEW_REF_OR_NOT_APPLICABLE>"},
        ],
        "safety_envelope_proposed": {
            "status": "TEMPLATE_NOT_MEASUREMENT",
            "approval_state": "PROPOSED_PENDING_EHS_APPROVAL",
            "limits": "<SET_AND_APPROVE_WITH_EHS_BEFORE_ANY_ENERGIZATION>",
            "requires_current_limit_and_fast_trip": True,
            "requires_fuse_or_electronic_breaker": True,
            "requires_emergency_stop_or_main_disconnect": True,
            "unattended_operation_prohibited": True,
            "high_voltage_hipot_or_partial_discharge_in_scope": False,
            "reference_plan": "docs/workflows/l4_low_energy_experiment_package_v018.md",
        },
        "supported_measurement_types": list(L4_MEASUREMENT_TYPES),
        "supported_quantity_rules": copy.deepcopy(L4_QUANTITY_RULES),
        "supported_raw_file_kinds": list(L4_RAW_FILE_KINDS),
        "supported_coupon_classes": list(L4_COUPON_CLASSES),
        "measurement_sections": sections,
        "record_required_fields": [
            "schema_version",
            "record_type",
            "data_class",
            "measurement_id",
            "sample_id",
            "coupon",
            "target_quantity",
            "value_si",
            "unit",
            "uncertainty",
            "temperature_k",
            "conditions",
            "measured_at",
            "operator",
            "instrument",
            "tier",
            "raw_files",
            "verification_status",
        ],
        "si_rules": {
            "value_si": "finite JSON number in the SI unit for target_quantity; no NaN/Infinity/bool/string",
            "unit": "must equal the SI unit for target_quantity; engineering units only via reported_value/reported_unit + explicit unit_conversion provenance",
            "positive": "r_dc/r_ac/leakage_inductance/magnetizing_inductance/thermal_resistance/r_ac_over_r_dc must be > 0; temperature_rise must be >= 0",
            "frequency_hz": "DC quantities require 0.0; AC quantities require > 0; temperature/thermal-resistance allow >= 0",
            "temperature_k": "absolute temperature in K within supported low-energy bench range",
            "reported_conversion": "value_si must equal reported_value * factor within 1e-9; non-SI reported_unit requires unit_conversion with factor and provenance",
        },
        "uncertainty_requirements": {
            "standard_k1_si": "required finite non-negative number (standard uncertainty, coverage factor k=1, in the SI unit); strict QA intake requires > 0",
            "coverage_factor": "required number in [1, 10]",
            "expanded_si": "optional; if present must equal coverage_factor * standard_k1_si within 1e-6 relative",
            "method": "required non-empty uncertainty method description",
            "budget_id": "required non-empty uncertainty budget identifier",
            "plausibility": "standard_k1_si must be < |value_si| for non-zero values",
        },
        "raw_file_requirements": {
            "min_raw_files": 1,
            "allowed_kinds": list(L4_RAW_FILE_KINDS),
            "path": "archive-relative POSIX path; no absolute/drive/UNC/file-URI/dot-dot traversal",
            "sha256": "required 64 lowercase hex characters; placeholder single repeated character rejected",
            "size_bytes": "optional non-negative integer; if declared must match actual file size in strict mode",
            "strict_intake": "strict=True requires raw_files_dir (archive root); every raw file must exist inside the root with matching SHA-256 and size",
            "preflight_intake": "strict=False is schema/preflight only; missing archive root/files are warnings and formal_acceptance is always False",
        },
        "provenance_requirements": {
            "source_ref": "required non-empty source reference for QA strict intake; recommended in preflight",
            "version": "optional source/package version",
            "note": "optional provenance note",
        },
        "synthetic_policy": {
            "marker": L4_SYNTHETIC_MARKER,
            "tag_pattern": "SYNTHETIC_[A-Z0-9_]+ anywhere in the record",
            "default": "synthetic/synthetic-tagged records are quarantined (SYNTHETIC_QUARANTINED) and rejected as measured data",
            "demo_override": "demo_synthetic=True accepts a clearly tagged synthetic record only as SYNTHETIC_DEMO_ONLY demo material; never real L4, never formally accepted, never written to DB",
            "strict": "strict measured intake never accepts synthetic records",
        },
        "verification_status_policy": {
            "intake_default": L4_DEFAULT_VERIFICATION_STATUS,
            "reserved_statuses_not_self_declarable": list(L4_RESERVED_VERIFICATION_STATUSES),
            "never_promote_on_import": True,
            "independent_review_required_for_any_promotion": True,
        },
        "import_policy": {
            "writes_to_main_db": False,
            "default_status_for_measured_unverified": "UNVERIFIED_L4_IMPORT",
            "synthetic_status": "SYNTHETIC_QUARANTINED",
            "synthetic_demo_status": "SYNTHETIC_DEMO_ONLY",
            "rejected_status": "REJECTED",
            "real_l4_count_expected_in_repository_db": 0,
        },
        "calibration_policy": {
            "calibration_performed_on_import": False,
            "model_release_allowed": False,
            "hardware_release_allowed": False,
            "records_are_observation_inputs_only": True,
        },
        "references": {
            "intake_module": "src/planarmag/experiments/l4_measurements.py",
            "intake_spec": "docs/workflows/l4_measurement_intake_v016.md",
            "hardening_spec": "docs/workflows/l4_measurement_hardening_v018.md",
            "low_energy_package": "docs/workflows/l4_low_energy_experiment_package_v018.md",
            "validation_plan": "docs/workflows/l4_validation_plan_v015.md",
            "studio_qa_doc": "docs/v1/qa_and_l4.md",
        },
        "limitations": [
            "Template only; no real L4 measurement exists in this repository (real L4 count = 0).",
            "No energization, fabrication, insulation or thermal qualification is authorized.",
            "Efficiency and oscilloscope waveform sections are appendix/derived artifacts, not core L4MeasurementRecord targets in the current intake schema.",
            "Calibration/refit/promotion is never performed by import or readiness checks; hardware stays NOT_RELEASED.",
        ],
    }
    return _json_safe(template)


def _fixture_record(*, synthetic: bool = False, raw_sha: str | None = None, raw_size: int | None = None,
                    raw_path: str = "raw/qa_selfcheck_dc.csv") -> dict[str, Any]:
    raw_bytes = b"QA_SELFCHECK_FIXTURE_RAW_NOT_MEASUREMENT\n"
    sha = raw_sha or _sha256_bytes(raw_bytes)
    size = len(raw_bytes) if raw_size is None else raw_size
    mid = "QA-SYN-RDC-001" if synthetic else "QA-SELFCHECK-RDC-001"
    rec: dict[str, Any] = {
        "schema_version": L4_SCHEMA_VERSION,
        "record_type": L4_RECORD_TYPE,
        "data_class": L4_SYNTHETIC_MARKER if synthetic else "MEASURED_L4",
        "measurement_id": mid,
        "sample_id": "QA-SELFCHECK-SAMPLE-001",
        "coupon": {
            "sample_id": "QA-SELFCHECK-SAMPLE-001",
            "coupon_class": "A_single_foil",
            "geometry_id": "QA-GEOM-001",
            "geometry_version": "qa-v1",
            "geometry_basis": "as_built",
            "material_id": "QA-MAT-001",
            "material_version": "qa-b1",
            "material_name": "QA selfcheck fixture (not a real coupon)",
        },
        "target_quantity": "r_dc",
        "value_si": 0.00069,
        "unit": "ohm",
        "reported_value": 0.69,
        "reported_unit": "mohm",
        "unit_conversion": {
            "from_unit": "mohm",
            "to_unit": "ohm",
            "factor": 0.001,
            "provenance": "SI prefix definition: 1 mohm = 1e-3 ohm (QA selfcheck fixture)",
        },
        "uncertainty": {
            "standard_k1_si": 8.0e-06,
            "coverage_factor": 2.0,
            "expanded_si": 1.6e-05,
            "method": "QA selfcheck illustrative uncertainty budget (not an evaluation)",
            "budget_id": "QA-UB-001",
        },
        "temperature_k": 296.15,
        "conditions": {
            "measurement_type": "dc_4wire",
            "frequency_hz": 0.0,
            "excitation": {
                "kind": "current",
                "level": 0.1,
                "unit": "A_dc",
                "convention": "dc",
                "reversed": True,
            },
            "sop_id": "QA-SOP-001",
            "humidity_rh": 45.0,
            "repetitions": 5,
            "fixture": "QA-FIXTURE-A",
            "notes": "QA selfcheck fixture only; not measurement data",
        },
        "measured_at": "2026-01-15T09:30:00Z",
        "operator": "QA-SELFCHECK-OPERATOR",
        "instrument": {
            "model": "QA-MODEL",
            "serial": "QA-SN-0001",
            "cal_due_utc": "2027-06-30",
            "fixture": "QA-FIXTURE-A",
        },
        "tier": "L4_EXPERIMENT",
        "raw_files": [
            {
                "kind": "instrument_csv",
                "path": raw_path,
                "sha256": sha,
                "size_bytes": size,
                "description": "QA selfcheck placeholder file",
            }
        ],
        "verification_status": L4_DEFAULT_VERIFICATION_STATUS,
        "provenance": {
            "source_ref": "QA-SELFCHECK/README",
            "version": "qa-selfcheck-v1",
            "note": "QA selfcheck fixture; never store as L4 evidence.",
        },
        "notes": "QA selfcheck fixture only; never store as L4 evidence.",
    }
    if synthetic:
        rec["raw_files"][0]["path"] = "SYNTHETIC_EXAMPLE_NOT_MEASUREMENT/raw/qa_selfcheck_dc.csv"
        rec["notes"] = L4_SYNTHETIC_MARKER
        rec["provenance"]["source_ref"] = L4_SYNTHETIC_MARKER + "/README"
        rec["provenance"]["note"] = "Synthetic demo fixture; not measurement data."
    return rec


def _detect_synthetic_tags(record: Any) -> list[str]:
    tags: set[str] = set()
    if not isinstance(record, Mapping):
        return []

    def walk(value: Any) -> None:
        if isinstance(value, str):
            tags.update(L4_SYNTHETIC_TAG_RE.findall(value))
        elif isinstance(value, Mapping):
            for key, item in value.items():
                if isinstance(key, str):
                    tags.update(L4_SYNTHETIC_TAG_RE.findall(key))
                walk(item)
        elif isinstance(value, (list, tuple)):
            for item in value:
                walk(item)

    walk(record)
    if record.get("data_class") == L4_SYNTHETIC_MARKER:
        tags.add(L4_SYNTHETIC_MARKER)
    return sorted(tags)


def _load_l4_module() -> Any | None:
    try:
        from planarmag.experiments import l4_measurements as l4  # lazy import; existing module, read-only
        return l4
    except Exception:
        return None


def _independent_l4_si_checks(record: Mapping[str, Any], parsed: Any | None = None) -> dict[str, Any]:
    checks: dict[str, Any] = {
        "unit_is_si": False,
        "value_finite": False,
        "value_sign_ok": False,
        "uncertainty_k1_finite_nonneg": False,
        "uncertainty_k1_positive": False,
        "raw_sha256_format_ok": False,
        "source_ref_present": False,
        "issues": [],
    }
    tq = record.get("target_quantity")
    rule = L4_QUANTITY_RULES.get(tq) if isinstance(tq, str) else None
    value = record.get("value_si")
    unit = record.get("unit")
    if rule is not None:
        checks["unit_is_si"] = unit == rule["si_unit"]
        if not checks["unit_is_si"]:
            checks["issues"].append(f"unit {unit!r} is not SI unit {rule['si_unit']!r} for {tq!r}")
        if _is_finite_number(value):
            checks["value_finite"] = True
            v = float(value)
            checks["value_sign_ok"] = (v > 0.0) if rule["sign"] == "positive" else (v >= 0.0)
            if not checks["value_sign_ok"]:
                checks["issues"].append(f"value_si {v!r} violates {rule['sign']} requirement for {tq!r}")
        else:
            checks["issues"].append("value_si is not a finite JSON number")
    else:
        checks["issues"].append(f"unknown or missing target_quantity {tq!r}")
    unc = record.get("uncertainty")
    if isinstance(unc, Mapping) and _is_finite_number(unc.get("standard_k1_si")):
        u1 = float(unc["standard_k1_si"])
        checks["uncertainty_k1_finite_nonneg"] = u1 >= 0.0
        checks["uncertainty_k1_positive"] = u1 > 0.0
        if u1 < 0.0:
            checks["issues"].append("uncertainty.standard_k1_si is negative")
    else:
        checks["issues"].append("uncertainty.standard_k1_si missing or non-finite")
    raw_files = record.get("raw_files")
    if isinstance(raw_files, list) and raw_files:
        shas_ok = True
        for item in raw_files:
            sha = item.get("sha256") if isinstance(item, Mapping) else None
            if not (isinstance(sha, str) and L4_SHA256_RE.fullmatch(sha) and len(set(sha)) > 1):
                shas_ok = False
                break
        checks["raw_sha256_format_ok"] = shas_ok
        if not shas_ok:
            checks["issues"].append("raw_files sha256 format invalid or placeholder")
    else:
        checks["issues"].append("raw_files missing or empty")
    prov = record.get("provenance")
    checks["source_ref_present"] = bool(
        isinstance(prov, Mapping) and isinstance(prov.get("source_ref"), str) and prov["source_ref"].strip()
    )
    if parsed is not None:
        try:
            checks["parsed_value_si_matches"] = math.isclose(float(parsed.value_si), float(value), rel_tol=1e-12, abs_tol=0.0) if _is_finite_number(value) else False
        except Exception:
            checks["parsed_value_si_matches"] = False
    return checks


def _import_l4_core(
    record: Any,
    raw_files_dir: str | Path | None,
    strict: bool,
    demo_synthetic: bool,
) -> dict[str, Any]:
    if not isinstance(strict, bool):
        raise ValueError("strict must be a JSON boolean")
    if not isinstance(demo_synthetic, bool):
        raise ValueError("demo_synthetic must be a JSON boolean")
    result: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "kind": "l4_import_validation",
        "api": "import_l4_record",
        "hardware_status": HARDWARE_STATUS,
        "verification_status": L4_DEFAULT_VERIFICATION_STATUS,
        "strict": strict,
        "demo_synthetic": demo_synthetic,
        "supported_measurement_types": list(L4_MEASUREMENT_TYPES),
        "reused_module": "planarmag.experiments.l4_measurements.validate_l4_record",
        "formal_acceptance": False,
        "acceptance_status": "REJECTED",
        "quarantined": False,
        "demo_accepted": False,
        "imported": False,
        "ok": False,
        "status": "REJECTED",
        "errors": [],
        "warnings": [],
        "quarantine_reason": None,
        "raw_file_checks": [],
        "si_checks": {},
        "synthetic_tags": [],
        "record_summary": None,
        "validated_record": None,
        "db_written": False,
        "real_l4_count_in_db": None,
        "l4_db_counts": None,
        "notes": [
            "L4 import is read-only: no main DB write is performed; real L4 DB count is reported as read.",
            "Imported measured records remain UNVERIFIED_L4_IMPORT; formal_acceptance only means the strict raw-file SHA-256 gate passed.",
            "Hardware remains NOT_RELEASED.",
        ],
    }
    if not isinstance(record, Mapping):
        result["errors"] = ["record must be a JSON object (dict)"]
        return result
    rec = copy.deepcopy(dict(record))
    # Convenience: accept top-level measurement_type and move it into conditions.
    if "measurement_type" in rec:
        mt = rec.pop("measurement_type")
        conds = rec.get("conditions")
        if isinstance(conds, dict):
            if "measurement_type" not in conds:
                if isinstance(mt, list):
                    if len(mt) == 1 and isinstance(mt[0], str):
                        conds["measurement_type"] = mt[0]
                    else:
                        result["errors"] = [
                            "top-level measurement_type list must contain exactly one type per record; "
                            f"supported types: {', '.join(L4_MEASUREMENT_TYPES)}"
                        ]
                        result["si_checks"] = _independent_l4_si_checks(rec)
                        return result
                elif isinstance(mt, str):
                    conds["measurement_type"] = mt
                else:
                    result["errors"] = ["top-level measurement_type must be a string or single-item list"]
                    return result
            elif isinstance(mt, str) and conds.get("measurement_type") != mt:
                result["errors"] = ["top-level measurement_type conflicts with conditions.measurement_type"]
                return result
        else:
            result["errors"] = ["top-level measurement_type given but conditions object is missing"]
            return result

    tags = _detect_synthetic_tags(rec)
    result["synthetic_tags"] = tags
    result["si_checks"] = _independent_l4_si_checks(rec)
    l4 = _load_l4_module()
    if l4 is None:
        result["errors"] = ["planarmag.experiments.l4_measurements could not be imported"]
        return result

    archive_root = str(Path(raw_files_dir)) if raw_files_dir is not None else None
    if raw_files_dir is not None:
        rp = Path(raw_files_dir)
        result["raw_files_dir"] = str(rp)
        result["raw_files_dir_exists"] = rp.exists() and rp.is_dir()
    else:
        result["raw_files_dir"] = None
        result["raw_files_dir_exists"] = False

    if tags:
        result["quarantined"] = True
        validation = l4.validate_l4_record(
            rec,
            archive_root=archive_root,
            require_raw_files_present=False,
            allow_synthetic_example=True,
            strict=False,
        )
        errors = list(validation.errors)
        warnings = list(validation.warnings)
        if strict:
            errors.append("strict measured intake cannot accept synthetic/synthetic-tagged records")
            result["status"] = "SYNTHETIC_QUARANTINED"
            result["quarantine_reason"] = "synthetic record in strict measured intake"
        elif not demo_synthetic:
            result["status"] = "SYNTHETIC_QUARANTINED"
            result["quarantine_reason"] = (
                "synthetic/synthetic-tagged record quarantined; set demo_synthetic=True only for explicit demo inspection"
            )
        else:
            if validation.record is not None and not errors:
                result["status"] = "SYNTHETIC_DEMO_ONLY"
                result["ok"] = True
                result["demo_accepted"] = True
                result["acceptance_status"] = "SYNTHETIC_EXAMPLE_NOT_MEASUREMENT"
                result["quarantine_reason"] = "explicit demo_synthetic=True: synthetic demo material only"
            else:
                result["status"] = "REJECTED"
                result["ok"] = False
                result["quarantine_reason"] = "synthetic record failed schema/validation"
        result["errors"] = list(dict.fromkeys(errors)) if not (not strict and not demo_synthetic and not errors) else []
        result["warnings"] = list(dict.fromkeys(warnings))
        result["raw_file_checks"] = [c.as_dict() for c in validation.raw_file_checks]
        if validation.record is not None:
            result["validated_record"] = validation.record.model_dump(mode="json")
            result["record_summary"] = _l4_record_summary(validation.record)
        return result

    validation = l4.validate_l4_record(
        rec,
        archive_root=archive_root,
        require_raw_files_present=False,
        allow_synthetic_example=False,
        strict=strict,
    )
    errors = list(validation.errors)
    warnings = list(validation.warnings)
    if strict:
        if raw_files_dir is None:
            errors.append("strict QA gate: raw_files_dir (archive root) is required")
        elif not (Path(raw_files_dir).exists() and Path(raw_files_dir).is_dir()):
            errors.append(f"strict QA gate: raw_files_dir does not exist or is not a directory: {raw_files_dir}")
        prov = rec.get("provenance")
        if not (isinstance(prov, Mapping) and isinstance(prov.get("source_ref"), str) and prov["source_ref"].strip()):
            errors.append("strict QA gate: provenance.source_ref (data source) is required")
        unc = rec.get("uncertainty")
        u1_raw = unc.get("standard_k1_si") if isinstance(unc, Mapping) else None
        if _is_finite_number(u1_raw) and float(u1_raw) <= 0.0:
            errors.append("strict QA gate: uncertainty.standard_k1_si must be > 0 (k=1 budget required)")
    elif validation.record is not None:
        if validation.record.provenance is None:
            warnings.append("preflight QA: provenance.source_ref missing (required at strict intake)")
        if validation.record.uncertainty.standard_k1_si == 0.0:
            warnings.append("preflight QA: uncertainty.standard_k1_si is 0 (no uncertainty budget)")
    # Independent SI/uncertainty/source cross-check (do not rely only on pydantic).
    si = result["si_checks"]
    if validation.record is not None:
        if not si.get("unit_is_si") or not si.get("value_finite") or not si.get("value_sign_ok"):
            errors.append("independent QA SI check failed: " + "; ".join(si.get("issues", [])[:3]))
        if strict:
            if not si.get("uncertainty_k1_positive"):
                errors.append("independent QA check: uncertainty k=1 must be finite and > 0 in strict mode")
            if not si.get("source_ref_present"):
                errors.append("independent QA check: provenance.source_ref required in strict mode")
        if not si.get("raw_sha256_format_ok"):
            errors.append("independent QA check: raw_files SHA-256 format invalid")
    errors = list(dict.fromkeys(errors))
    warnings = list(dict.fromkeys(warnings))
    ok = validation.record is not None and not errors
    formal = bool(strict and ok and validation.formal_acceptance)
    if strict and ok and not formal:
        errors.append("strict QA gate: raw-file SHA-256/size formal acceptance not achieved")
        errors = list(dict.fromkeys(errors))
        ok = False
        formal = False
    result["errors"] = errors
    result["warnings"] = warnings
    result["raw_file_checks"] = [c.as_dict() for c in validation.raw_file_checks]
    result["ok"] = ok
    result["imported"] = ok
    result["formal_acceptance"] = formal
    if ok:
        result["status"] = "UNVERIFIED_L4_IMPORT"
        result["acceptance_status"] = (
            "STRICT_INTAKE_ACCEPTED_RAW_HASH_VERIFIED" if formal else "PREFLIGHT_ONLY_NOT_FORMAL_ACCEPTANCE"
        )
        result["validated_record"] = validation.record.model_dump(mode="json")
        result["record_summary"] = _l4_record_summary(validation.record)
    else:
        result["status"] = "REJECTED"
        result["acceptance_status"] = "REJECTED"
    return result


def _l4_record_summary(parsed: Any) -> dict[str, Any]:
    cond = parsed.conditions
    return {
        "measurement_id": parsed.measurement_id,
        "sample_id": parsed.sample_id,
        "target_quantity": parsed.target_quantity,
        "value_si": parsed.value_si,
        "unit": parsed.unit,
        "measurement_type": cond.measurement_type,
        "frequency_hz": cond.frequency_hz,
        "temperature_k": parsed.temperature_k,
        "uncertainty_k1_si": parsed.uncertainty.standard_k1_si,
        "verification_status": parsed.verification_status,
        "data_class": parsed.data_class,
        "tier": parsed.tier,
        "coupon_class": parsed.coupon.coupon_class,
        "geometry_basis": parsed.coupon.geometry_basis,
        "raw_file_count": len(parsed.raw_files),
        "raw_files": [
            {"kind": r.kind, "path": r.path, "sha256": r.sha256, "size_bytes": r.size_bytes}
            for r in parsed.raw_files
        ],
        "source_ref": parsed.provenance.source_ref if parsed.provenance is not None else None,
        "synthetic_tags": list(parsed.synthetic_tags()),
    }


def import_l4_record(
    record: dict,
    raw_files_dir: str | Path | None = None,
    strict: bool = False,
    demo_synthetic: bool = False,
) -> dict[str, Any]:
    """Validate/quarantine one L4 record without writing any database.

    Returns ``UNVERIFIED_L4_IMPORT`` for valid measured records (preflight or
    strict raw-hash accepted), ``SYNTHETIC_QUARANTINED`` for synthetic records
    unless ``demo_synthetic=True`` (then ``SYNTHETIC_DEMO_ONLY``), and
    ``REJECTED`` for invalid records.  Never promotes to VERIFIED and never
    writes to the main DB; the real L4 count is read from existing DBs.
    """
    res = _import_l4_core(record, raw_files_dir=raw_files_dir, strict=strict, demo_synthetic=demo_synthetic)
    counts = _l4_counts(_project_root())
    res["l4_db_counts"] = counts.get("db_counts", {})
    res["real_l4_count_in_db"] = counts.get("real_l4_total")
    res["db_written"] = False
    return _json_safe(res)


def calibration_readiness(records: list) -> dict[str, Any]:
    """Process/validation readiness only; never calibrates or releases models."""
    if not isinstance(records, (list, tuple)):
        raise ValueError("records must be a list of L4 record dictionaries")
    valid: list[dict[str, Any]] = []
    quarantined: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    for idx, rec in enumerate(records):
        if not isinstance(rec, Mapping):
            rejected.append({"index": idx, "measurement_id": None, "errors": ["record must be a dict"]})
            continue
        res = _import_l4_core(rec, raw_files_dir=None, strict=False, demo_synthetic=False)
        summary = res.get("record_summary") or {}
        entry = {
            "index": idx,
            "measurement_id": summary.get("measurement_id") or (rec.get("measurement_id") if isinstance(rec, Mapping) else None),
            "status": res["status"],
            "ok": res["ok"],
            "errors": res["errors"][:5],
            "warnings_count": len(res["warnings"]),
        }
        if res["status"] == "UNVERIFIED_L4_IMPORT" and res["ok"]:
            valid.append({"summary": summary, "entry": entry})
        elif res["status"] == "SYNTHETIC_QUARANTINED":
            quarantined.append(entry)
        else:
            rejected.append({**entry, "errors": res["errors"][:5]})
    # Duplicate measurement ids among valid unverified records.
    seen: dict[str, int] = {}
    duplicates: list[str] = []
    for item in valid:
        mid = item["summary"].get("measurement_id")
        if mid in seen:
            duplicates.append(mid)
        else:
            seen[mid] = 1
    # Observational summary only (never calibration).
    observations: list[dict[str, Any]] = []
    grouped: dict[str, list[float]] = {}
    for item in valid:
        s = item["summary"]
        grouped.setdefault(s["target_quantity"], []).append(float(s["value_si"]))
        observations.append(
            {
                "measurement_id": s["measurement_id"],
                "target_quantity": s["target_quantity"],
                "value_si": s["value_si"],
                "unit": s["unit"],
                "measurement_type": s["measurement_type"],
                "frequency_hz": s["frequency_hz"],
                "temperature_k": s["temperature_k"],
                "uncertainty_k1_si": s["uncertainty_k1_si"],
                "verification_status": s["verification_status"],
            }
        )
    observational_summary = []
    for qty, vals in sorted(grouped.items()):
        rule = L4_QUANTITY_RULES.get(qty, {})
        observational_summary.append(
            {
                "target_quantity": qty,
                "unit": rule.get("si_unit"),
                "n": len(vals),
                "min_si": min(vals),
                "max_si": max(vals),
                "median_si": statistics.median(vals),
                "label": "UNVERIFIED_L4_IMPORT_OBSERVATION_ONLY_NOT_CALIBRATION",
            }
        )
    counts = _l4_counts(_project_root())
    real_count = counts.get("real_l4_total")
    missing_for_calibration = [
        "verified real L4 records: repository DB real L4 count = %s (must be > 0 after independent review)" % (real_count,),
        "strict archive-root raw-file SHA-256 verification passed for every record (formal_acceptance=True)",
        "independent reviewer sign-off promoting records beyond UNVERIFIED_L4_IMPORT",
        "frozen calibration/held-out split with repeated measurements and evaluated uncertainty budget",
        "reference model outputs and residual analysis (only observation-only comparison is allowed here)",
        "approved low-energy experiment package (approvals PENDING; hardware NOT_RELEASED)",
    ]
    l4 = _load_l4_module()
    template = l4_template()
    main_count = (counts.get("db_counts", {}).get("simulation_factory") or {})
    readiness_checks = [
        {
            "id": "template_available",
            "status": "PASS" if template.get("contains_real_measurements") is False and template.get("approval_state") == "PENDING" else "FAIL",
            "detail": "blank template has no real measurements, approvals PENDING, hardware NOT_RELEASED",
        },
        {
            "id": "intake_module_available",
            "status": "PASS" if l4 is not None and hasattr(l4, "validate_l4_record") and hasattr(l4, "require_formal_acceptance") else "UNVERIFIED",
            "detail": "reuses planarmag.experiments.l4_measurements read-only with strict/formality guard",
        },
        {
            "id": "synthetic_quarantined",
            "status": "PASS",
            "detail": f"{len(quarantined)} synthetic record(s) quarantined; excluded from observation/calibration inputs",
        },
        {
            "id": "db_real_l4_count_zero",
            "status": "PASS" if (real_count == 0 and main_count.get("exists")) else ("FAIL" if isinstance(real_count, int) and real_count > 0 else "UNVERIFIED"),
            "detail": f"read-only existing DB real L4 count = {real_count}",
        },
        {
            "id": "no_calibration_performed",
            "status": "PASS",
            "detail": "this function never fits, calibrates, promotes or writes a model/DB",
        },
    ]
    if valid:
        status = "UNVERIFIED_L4_OBSERVATION_ONLY"
        conclusion = (
            "Valid schema-level L4 records are present but remain UNVERIFIED_L4_IMPORT; only observational "
            "summary is reported. Calibration is NOT performed, no model is released, hardware NOT_RELEASED."
        )
    else:
        status = "NO_REAL_L4_DATA_PROCESS_ONLY"
        conclusion = (
            "No valid unverified real L4 records supplied (repository real L4 count = 0). Only intake process "
            "and validation readiness are reported. Calibration is NOT performed, hardware NOT_RELEASED."
        )
    out = {
        "schema_version": SCHEMA_VERSION,
        "kind": "l4_calibration_readiness",
        "status": status,
        "calibration_performed": False,
        "calibration_claim": "NONE",
        "model_released": False,
        "release_authorized": False,
        "hardware_status": HARDWARE_STATUS,
        "real_l4_count_in_db": real_count,
        "l4_db_counts": counts.get("db_counts", {}),
        "input_count": len(records),
        "valid_unverified_count": len(valid),
        "synthetic_quarantined_count": len(quarantined),
        "rejected_count": len(rejected),
        "duplicate_measurement_ids": sorted(set(duplicates)),
        "observational_summary": observational_summary,
        "observations": observations,
        "records_summary": [item["entry"] for item in valid] + quarantined + [r for r in rejected if "errors" in r],
        "readiness_checks": readiness_checks,
        "missing_for_calibration": missing_for_calibration,
        "can_calibrate": False,
        "notes": [
            "calibration_readiness is a process/validation gate only; it never calibrates, refits, promotes a model or releases hardware.",
            "Unverified L4 records are observation inputs only; missing inputs must be closed before any calibration claim.",
            "Hardware remains NOT_RELEASED.",
        ],
        "conclusion": conclusion,
    }
    return _json_safe(out)


# ---------------------------------------------------------------------------
# Read-only database helpers and data authenticity / leakage checks
# ---------------------------------------------------------------------------


def _connect_ro(path: Path) -> sqlite3.Connection:
    uri = path.resolve().as_uri() + "?mode=ro&immutable=1"
    con = sqlite3.connect(uri, uri=True, timeout=5.0)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA query_only = ON")
    return con


def _table_names(con: sqlite3.Connection) -> set[str]:
    return {str(r[0]) for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _table_columns(con: sqlite3.Connection, table: str) -> list[str]:
    return [str(r[1]) for r in con.execute(f"PRAGMA table_info({table})")]


def _count_l4_in_sqlite(path: Path, *, datalab: bool = False) -> dict[str, Any]:
    info: dict[str, Any] = {"path": str(path), "exists": path.exists()}
    if not path.exists():
        return info
    try:
        con = _connect_ro(path)
        try:
            tables = _table_names(con)
            if "samples" not in tables:
                info["error"] = "no samples table"
                return info
            cols = _table_columns(con, "samples")
            info["total_samples"] = int(con.execute("SELECT COUNT(*) FROM samples").fetchone()[0])
            if "tier" in cols:
                info["l4_samples"] = int(
                    con.execute("SELECT COUNT(*) FROM samples WHERE UPPER(COALESCE(tier,'')) LIKE 'L4%'").fetchone()[0]
                )
                info["tier_counts"] = {
                    str(r[0]): int(r[1])
                    for r in con.execute("SELECT tier, COUNT(*) FROM samples GROUP BY tier ORDER BY tier")
                }
            else:
                info["l4_samples"] = None
                info["error"] = "no tier column"
            if datalab and "verified" in cols:
                info["verified_l4_samples"] = int(
                    con.execute(
                        "SELECT COUNT(*) FROM samples WHERE verified=1 AND UPPER(COALESCE(tier,'')) LIKE 'L4%'"
                    ).fetchone()[0]
                )
            if datalab and "models" in tables:
                mcols = _table_columns(con, "models")
                if "kind" in mcols and "status" in mcols:
                    info["models_by_status"] = {
                        str(r[0]): int(r[1])
                        for r in con.execute("SELECT status, COUNT(*) FROM models GROUP BY status ORDER BY status")
                    }
                    info["data_lab_model_statuses"] = {
                        str(r[0]): int(r[1])
                        for r in con.execute(
                            "SELECT status, COUNT(*) FROM models WHERE kind='data_lab' GROUP BY status ORDER BY status"
                        )
                    }
        finally:
            con.close()
    except Exception as exc:  # pragma: no cover - defensive
        info["error"] = f"{type(exc).__name__}: {_short(exc, 180)}"
    return info


def _l4_counts(root: Path | None = None) -> dict[str, Any]:
    root = Path(root) if root is not None else _project_root()
    db_counts: dict[str, Any] = {
        "simulation_factory": _count_l4_in_sqlite(root / "databases" / "simulation_factory.sqlite"),
        "v1_data_lab": _count_l4_in_sqlite(
            root / "artifacts" / "v1_studio" / "data_lab" / "research.sqlite", datalab=True
        ),
        "pm020_factory": _count_l4_in_sqlite(
            root / "artifacts" / "experiments" / "PM020-20261229-01a2c024" / "report" / "factory.sqlite"
        ),
    }
    pm_meas_path = root / "artifacts" / "experiments" / "PM020-20261229-01a2c024" / "report" / "measurements.json"
    pm_meas: dict[str, Any] = {"path": str(pm_meas_path), "exists": pm_meas_path.exists()}
    if pm_meas_path.exists():
        try:
            data = json.loads(pm_meas_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                pm_meas["real_count"] = data.get("real_count")
                pm_meas["matched_count"] = data.get("matched_count")
                pm_meas["records_len"] = len(data.get("records") or []) if isinstance(data.get("records"), list) else None
                pm_meas["hardware"] = data.get("hardware")
        except Exception as exc:
            pm_meas["error"] = f"{type(exc).__name__}: {_short(exc, 120)}"
    totals: list[int] = []
    for key in ("simulation_factory", "v1_data_lab", "pm020_factory"):
        v = db_counts[key].get("l4_samples")
        if isinstance(v, int):
            totals.append(v)
    if isinstance(pm_meas.get("real_count"), int):
        totals.append(int(pm_meas["real_count"]))
    return {
        "db_counts": db_counts,
        "pm020_measurements": pm_meas,
        "real_l4_total": int(sum(totals)) if totals else None,
    }


def _load_datlab_state(root: Path) -> dict[str, Any] | None:
    db_path = root / "artifacts" / "v1_studio" / "data_lab" / "research.sqlite"
    if not db_path.exists():
        return None
    con = _connect_ro(db_path)
    try:
        tables = _table_names(con)
        if not {"samples", "datasets", "models"} <= tables:
            return {"error": "missing samples/datasets/models tables", "tables": sorted(tables)}
        samples = [dict(r) for r in con.execute("SELECT * FROM samples ORDER BY sample_uid")]
        datasets = [dict(r) for r in con.execute("SELECT * FROM datasets ORDER BY dataset_id")]
        models = [dict(r) for r in con.execute("SELECT * FROM models ORDER BY model_uid")]
        model_metrics = []
        if "model_metrics" in tables:
            model_metrics = [dict(r) for r in con.execute("SELECT * FROM model_metrics")]
        return {"samples": samples, "datasets": datasets, "models": models, "model_metrics": model_metrics}
    finally:
        con.close()


def _canonical_physical_design(params: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    skip = {"family", "sample_id", "run_id", "id", "group_id", "source", "note", "notes", "split", "geometry_family"}
    cleaned = {k: v for k, v in params.items() if k not in skip}
    canonical = json.dumps(_json_safe(cleaned), sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return _sha256_bytes(canonical.encode("utf-8"))[:16], cleaned


def _parse_json_maybe(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except Exception:
            return None
    return value


def _evaluate_training_leakage(root: Path) -> dict[str, Any]:
    state = _load_datlab_state(root)
    if state is None:
        return {
            "available": False,
            "failures": [],
            "warnings": [],
            "counts": {},
            "details": {"reason": "V1 DataLab research.sqlite not present"},
        }
    if "error" in state:
        return {"available": True, "failures": [state["error"]], "warnings": [], "counts": {}, "details": {}}
    failures: list[str] = []
    warnings: list[str] = []
    info: dict[str, Any] = {}
    samples = state["samples"]
    datasets = state["datasets"]
    models = state["models"]
    by_origin: dict[str, list[dict[str, Any]]] = {}
    by_uid = {s["sample_uid"]: s for s in samples}
    for s in samples:
        by_origin.setdefault(str(s["origin_sample_id"]), []).append(s)
    datasets_summary: list[dict[str, Any]] = []
    datalab_models = [m for m in models if m.get("kind") == "data_lab"]
    external_ds_summary: dict[str, Any] = {}
    ds_json_path = root / "artifacts" / "v1_studio" / "data_lab" / "dataset_summary.json"
    if ds_json_path.exists():
        try:
            loaded = json.loads(ds_json_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                external_ds_summary = loaded
        except Exception:
            external_ds_summary = {}
    if not datasets:
        warnings.append("no dataset rows in V1 DataLab DB")
    all_dataset_origin_ids: set[str] = set()
    dataset_index: dict[str, dict[str, Any]] = {}
    for ds in datasets:
        did = str(ds["dataset_id"])
        split_summary = _parse_json_maybe(ds.get("split_summary_json")) or {}
        details = _parse_json_maybe(ds.get("details_json")) or {}
        if not isinstance(split_summary, dict):
            split_summary = {}
        split_ids: dict[str, list[str]] = {}
        split_groups: dict[str, set[str]] = {}
        missing_samples: list[str] = []
        unverified_in_dataset: list[str] = []
        tier_mismatch: list[str] = []
        original_split_mismatch: list[str] = []
        all_rows: list[tuple[str, dict[str, Any]]] = []
        for split_name, block in split_summary.items():
            ids = list(block.get("sample_ids") or []) if isinstance(block, dict) else []
            split_ids[str(split_name)] = [str(x) for x in ids]
            groups: set[str] = set()
            for sid in ids:
                sid = str(sid)
                all_dataset_origin_ids.add(sid)
                candidates = by_origin.get(sid) or ([by_uid[sid]] if sid in by_uid else [])
                if not candidates:
                    missing_samples.append(f"{split_name}:{sid}")
                    continue
                row = candidates[0]
                all_rows.append((str(split_name), row))
                g = row.get("group_id") or row.get("geometry_family")
                if g is not None:
                    groups.add(str(g))
                if int(row.get("verified") or 0) != 1:
                    unverified_in_dataset.append(str(sid))
                if str(row.get("tier")) != str(ds.get("tier")):
                    tier_mismatch.append(f"{sid}:{row.get('tier')}!={ds.get('tier')}")
                row_split = str(row.get("split") or "")
                allowed = {
                    "FIT": {"FIT"},
                    "VAL": {"VAL"},
                    "TEST": {"TEST"},
                    "HOLDOUT": {"VERIFY", "VERIFY2"},
                }.get(str(split_name), set())
                if allowed and row_split not in allowed:
                    original_split_mismatch.append(f"{sid}:split={row_split},dataset_split={split_name}")
            split_groups[str(split_name)] = groups
        # Independent group overlap calculation.
        train_groups = split_groups.get("FIT", set()) | split_groups.get("VAL", set())
        eval_groups = split_groups.get("TEST", set()) | split_groups.get("HOLDOUT", set())
        train_eval_overlap = sorted(train_groups & eval_groups)
        fit_val_overlap = sorted(split_groups.get("FIT", set()) & split_groups.get("VAL", set()))
        test_holdout_overlap = sorted(split_groups.get("TEST", set()) & split_groups.get("HOLDOUT", set()))
        # Independent physical-design duplicate detection across/within splits.
        phys: dict[str, list[tuple[str, str]]] = {}
        grid: dict[str, list[tuple[str, str]]] = {}
        for split_name, row in all_rows:
            params = _parse_json_maybe(row.get("params_json")) or {}
            if isinstance(params, dict) and params:
                key, _ = _canonical_physical_design(params)
            else:
                key = "empty:" + str(row.get("origin_sample_id"))
            phys.setdefault(key, []).append((split_name, str(row["origin_sample_id"])))
            grid_key = _sha256_bytes(
                json.dumps(
                    [
                        key,
                        row.get("target_name"),
                        row.get("target_unit"),
                        round(float(row.get("target_value")), 12) if _is_finite_number(row.get("target_value")) else None,
                    ],
                    sort_keys=True,
                ).encode("utf-8")
            )[:16]
            grid.setdefault(grid_key, []).append((split_name, str(row["origin_sample_id"])))
        dup_cross_split: list[dict[str, Any]] = []
        dup_within_split: list[dict[str, Any]] = []
        for key, items in phys.items():
            if len(items) < 2:
                continue
            splits = {s for s, _ in items}
            rec = {"physical_key": key, "entries": [{"split": s, "sample": sid} for s, sid in items]}
            if len(splits) > 1:
                dup_cross_split.append(rec)
            else:
                dup_within_split.append(rec)
        grid_cross_split: list[dict[str, Any]] = []
        grid_within_split: list[dict[str, Any]] = []
        for key, items in grid.items():
            if len(items) < 2:
                continue
            splits = {s for s, _ in items}
            rec = {"grid_key": key, "entries": [{"split": s, "sample": sid} for s, sid in items]}
            if len(splits) > 1:
                grid_cross_split.append(rec)
            else:
                grid_within_split.append(rec)
        # Compare against DataLab's own reported leakage block if present.
        reported = details.get("leakage") if isinstance(details, dict) else None
        reported_cmp: dict[str, Any] = {}
        if isinstance(reported, dict):
            if isinstance(reported.get("train_eval_group_overlap"), list):
                reported_cmp["train_eval_group_overlap_matches"] = sorted(reported["train_eval_group_overlap"]) == train_eval_overlap
                if not reported_cmp["train_eval_group_overlap_matches"]:
                    failures.append(f"dataset[{did}]: reported train_eval_group_overlap contradicts independent calculation")
            if isinstance(reported.get("test_holdout_group_overlap"), list):
                reported_cmp["test_holdout_group_overlap_matches"] = sorted(reported["test_holdout_group_overlap"]) == test_holdout_overlap
                if not reported_cmp["test_holdout_group_overlap_matches"]:
                    failures.append(f"dataset[{did}]: reported test_holdout_group_overlap contradicts independent calculation")
            if "duplicate_designs_removed" in reported and reported.get("duplicate_designs_removed") != 0:
                reported_cmp["reported_duplicate_designs_removed"] = reported.get("duplicate_designs_removed")
        if missing_samples:
            failures.append(f"dataset[{did}]: split references missing samples: {missing_samples[:5]}")
        if unverified_in_dataset:
            failures.append(f"dataset[{did}]: unverified samples included in dataset: {unverified_in_dataset[:5]}")
        if tier_mismatch:
            failures.append(f"dataset[{did}]: tier mismatch samples: {tier_mismatch[:5]}")
        if original_split_mismatch:
            failures.append(f"dataset[{did}]: original split mismatch: {original_split_mismatch[:5]}")
        if train_eval_overlap:
            failures.append(f"dataset[{did}]: same family in train pool and evaluation splits: {train_eval_overlap}")
        if dup_cross_split:
            failures.append(f"dataset[{did}]: duplicate physical design across splits: {len(dup_cross_split)}")
        if grid_cross_split:
            failures.append(f"dataset[{did}]: duplicate grid/target across splits: {len(grid_cross_split)}")
        if dup_within_split:
            warnings.append(f"dataset[{did}]: duplicate physical design within same split: {len(dup_within_split)}")
        if grid_within_split:
            warnings.append(f"dataset[{did}]: duplicate grid/target within same split: {len(grid_within_split)}")
        ds_info = {
            "dataset_id": did,
            "tier": ds.get("tier"),
            "target_name": ds.get("target_name"),
            "target_unit": ds.get("target_unit"),
            "split_counts": {k: len(v) for k, v in split_ids.items()},
            "split_groups": {k: sorted(v) for k, v in split_groups.items()},
            "train_eval_group_overlap": train_eval_overlap,
            "documented_fit_val_group_overlap": fit_val_overlap,
            "documented_test_holdout_group_overlap": test_holdout_overlap,
            "duplicate_physical_design_cross_split": dup_cross_split[:5],
            "duplicate_physical_design_within_split": len(dup_within_split),
            "duplicate_grid_cross_split": grid_cross_split[:5],
            "duplicate_grid_within_split": len(grid_within_split),
            "missing_samples": missing_samples[:5],
            "unverified_samples_in_dataset": unverified_in_dataset[:5],
            "reported_leakage_comparison": reported_cmp,
        }
        datasets_summary.append(ds_info)
        dataset_index[did] = {"split_ids": split_ids, "split_groups": split_groups, "rows": all_rows}
    # Model-level leakage checks (data_lab models only).
    model_checks: list[dict[str, Any]] = []
    for m in datalab_models:
        meta = _parse_json_maybe(m.get("metadata_json")) or {}
        if not isinstance(meta, dict):
            meta = {}
        mid = f"{m.get('model_id')}:{m.get('version')}"
        tr = [str(x) for x in (meta.get("training_sample_ids") or [])]
        va = [str(x) for x in (meta.get("val_sample_ids") or [])]
        te = [str(x) for x in (meta.get("test_sample_ids") or [])]
        ho = [str(x) for x in (meta.get("holdout_sample_ids") or [])]
        ds_id = meta.get("dataset_id")
        issues: list[str] = []
        if not tr:
            issues.append("no training_sample_ids in metadata")
        tr_set, va_set, te_set, ho_set = set(tr), set(va), set(te), set(ho)
        overlap_test = sorted((tr_set | va_set) & te_set)
        overlap_ho = sorted((tr_set | va_set) & ho_set)
        if overlap_test or overlap_ho:
            issues.append(f"train/val ids intersect evaluation ids: test={overlap_test[:3]} holdout={overlap_ho[:3]}")
        # Resolve rows and check verification/tier/split/group.
        tr_rows = []
        for sid in sorted(tr_set | va_set):
            candidates = by_origin.get(sid) or []
            if not candidates:
                issues.append(f"training sample not found in DB: {sid}")
                continue
            row = candidates[0]
            tr_rows.append(row)
            if int(row.get("verified") or 0) != 1:
                issues.append(f"unverified sample used in training/selection: {sid}")
            if str(row.get("split") or "") == "LAYOUT_SCAN":
                issues.append(f"LAYOUT_SCAN sample used in training/selection: {sid}")
        tr_groups = {str(r.get("group_id") or r.get("geometry_family")) for r in tr_rows if (r.get("group_id") or r.get("geometry_family"))}
        eval_rows = []
        for sid in sorted(te_set | ho_set):
            candidates = by_origin.get(sid) or []
            if not candidates:
                issues.append(f"evaluation sample not found in DB: {sid}")
                continue
            row = candidates[0]
            eval_rows.append(row)
            if int(row.get("verified") or 0) != 1:
                issues.append(f"unverified evaluation sample: {sid}")
        eval_groups = {str(r.get("group_id") or r.get("geometry_family")) for r in eval_rows if (r.get("group_id") or r.get("geometry_family"))}
        group_overlap = sorted(tr_groups & eval_groups)
        if group_overlap:
            issues.append(f"training/selection family overlaps evaluation family: {group_overlap}")
        if isinstance(ds_id, str) and ds_id in dataset_index:
            allowed_ids = set()
            for ids in dataset_index[ds_id]["split_ids"].values():
                allowed_ids.update(ids)
            extra = sorted((tr_set | va_set | te_set | ho_set) - allowed_ids)
            if extra:
                issues.append(f"sample ids not in referenced dataset: {extra[:5]}")
        else:
            issues.append(f"referenced dataset_id not found: {ds_id!r}")
        if issues:
            failures.extend(f"model[{mid}]: {x}" for x in issues)
        model_checks.append(
            {
                "model_uid": m.get("model_uid"),
                "model_id": m.get("model_id"),
                "version": m.get("version"),
                "status": m.get("status"),
                "dataset_id": ds_id,
                "n_training": len(tr_set),
                "n_val": len(va_set),
                "n_test": len(te_set),
                "n_holdout": len(ho_set),
                "train_eval_id_overlap": {"test": overlap_test[:5], "holdout": overlap_ho[:5]},
                "train_eval_group_overlap": group_overlap,
                "issues": issues,
            }
        )
    if not datalab_models:
        warnings.append("no data_lab models in V1 DataLab DB")
    info.update(
        {
            "db_path": str(root / "artifacts" / "v1_studio" / "data_lab" / "research.sqlite"),
            "sample_count": len(samples),
            "dataset_count": len(datasets),
            "data_lab_model_count": len(datalab_models),
            "legacy_model_count": len([m for m in models if m.get("kind") != "data_lab"]),
            "datasets": datasets_summary,
            "external_dataset_summary": {
                "present": bool(external_ds_summary),
                "dataset_id": external_ds_summary.get("dataset_id"),
                "data_hash": external_ds_summary.get("data_hash"),
                "leakage": external_ds_summary.get("leakage"),
            },
            "models": model_checks,
        }
    )
    return {"available": True, "failures": failures, "warnings": warnings, "counts": info, "details": info}


def _check_l4_count(root: Path) -> dict[str, Any]:
    counts = _l4_counts(root)
    dbc = counts["db_counts"]
    main = dbc["simulation_factory"]
    failures: list[str] = []
    unverified_reasons: list[str] = []
    if not main.get("exists"):
        unverified_reasons.append("databases/simulation_factory.sqlite not found")
    elif main.get("error"):
        failures.append(f"simulation_factory DB error: {main['error']}")
    elif isinstance(main.get("l4_samples"), int) and main["l4_samples"] > 0:
        failures.append(f"simulation_factory DB contains {main['l4_samples']} L4 sample(s)")
    for key in ("v1_data_lab", "pm020_factory"):
        entry = dbc[key]
        if entry.get("exists") and isinstance(entry.get("l4_samples"), int) and entry["l4_samples"] > 0:
            failures.append(f"{key} DB contains {entry['l4_samples']} L4 sample(s)")
        if entry.get("exists") and entry.get("error"):
            failures.append(f"{key} DB error: {entry['error']}")
    if dbc["v1_data_lab"].get("exists") and isinstance(dbc["v1_data_lab"].get("verified_l4_samples"), int):
        if dbc["v1_data_lab"]["verified_l4_samples"] > 0:
            failures.append("V1 DataLab DB has verified L4 sample(s)")
    pm = counts["pm020_measurements"]
    if pm.get("exists"):
        if isinstance(pm.get("real_count"), int) and pm["real_count"] != 0:
            failures.append(f"PM020 measurements.json real_count={pm['real_count']} (expected 0)")
        if isinstance(pm.get("matched_count"), int) and pm["matched_count"] != 0:
            failures.append(f"PM020 measurements.json matched_count={pm['matched_count']} (expected 0)")
    real_total = counts["real_l4_total"]
    if failures:
        status = "FAIL"
        detail = "; ".join(failures[:4])
    elif unverified_reasons:
        status = "UNVERIFIED"
        detail = "; ".join(unverified_reasons)
    else:
        status = "PASS"
        detail = f"existing DB real L4 sample count = 0 (real_l4_total={real_total}); PM020 real/matched measurements = 0/0"
    return _check(
        "data.l4_real_count_zero",
        "data_authenticity",
        "Existing databases contain zero real L4 samples (read-only)",
        status,
        detail,
        db_counts=dbc,
        pm020_measurements=pm,
        real_l4_total=real_total,
    )


def _datlab_json_scan(root: Path) -> dict[str, Any]:
    dl = root / "artifacts" / "v1_studio" / "data_lab"
    result: dict[str, Any] = {"dir_exists": dl.exists(), "files": 0, "bad": [], "status_violations": [], "unit_violations": []}
    if not dl.exists():
        return result
    def _reject(token: str) -> Any:
        raise ValueError(f"non-finite JSON token {token!r}")
    for p in sorted(dl.rglob("*.json")):
        result["files"] += 1
        rel = str(p.relative_to(root))
        try:
            obj = json.loads(p.read_text(encoding="utf-8"), parse_constant=_reject)
        except Exception as exc:
            result["bad"].append({"path": rel, "error": _short(exc, 160)})
            continue
        if p.parent.parent.name == "models" and p.name == "metadata.json" and isinstance(obj, dict):
            status = obj.get("status")
            if status not in {"CANDIDATE_RESEARCH_ONLY", "UNVERIFIED"}:
                result["status_violations"].append({"path": rel, "status": status, "reason": "data_lab model status outside allowed research set"})
            if obj.get("hardware") != HARDWARE_STATUS or obj.get("never_released") is not True:
                result["status_violations"].append({"path": rel, "hardware": obj.get("hardware"), "never_released": obj.get("never_released"), "reason": "hardware not marked NOT_RELEASED/never_released"})
            if not (isinstance(obj.get("target_unit"), str) and obj["target_unit"].strip()):
                result["unit_violations"].append({"path": rel, "reason": "missing target_unit"})
        if p.name in {"stats.json", "model_report.json", "dataset_summary.json"} and isinstance(obj, dict):
            if obj.get("hardware") != HARDWARE_STATUS:
                result["status_violations"].append({"path": rel, "hardware": obj.get("hardware"), "reason": "hardware field is not NOT_RELEASED"})
            if p.name == "dataset_summary.json":
                if not (isinstance(obj.get("target_unit"), str) and obj["target_unit"].strip()):
                    result["unit_violations"].append({"path": rel, "reason": "missing target_unit"})
                if obj.get("contains_real_measurements") not in (None, False):
                    result["status_violations"].append({"path": rel, "reason": "dataset marked contains_real_measurements"})
    return result


def _check_datlab_labels_and_units(root: Path) -> dict[str, Any]:
    state = _load_datlab_state(root)
    if state is None or "error" in state:
        return _check(
            "data.labels_and_units",
            "data_authenticity",
            "Tier/simulation/real/synthetic labels and SI unit fields",
            "UNVERIFIED",
            "V1 DataLab DB not present" if state is None else state["error"],
        )
    failures: list[str] = []
    samples = state["samples"]
    models = state["models"]
    tier_counts: dict[str, dict[str, int]] = {}
    for s in samples:
        tier = str(s.get("tier") or "UNKNOWN")
        entry = tier_counts.setdefault(tier, {"total": 0, "verified": 0})
        entry["total"] += 1
        if int(s.get("verified") or 0) == 1:
            entry["verified"] += 1
    bad_units: list[str] = []
    nonfinite: list[str] = []
    verified_lit: list[str] = []
    verified_l4: list[str] = []
    synthetic_verified: list[str] = []
    for s in samples:
        unit = s.get("target_unit")
        if not (isinstance(unit, str) and unit.strip()):
            bad_units.append(str(s.get("sample_uid")))
        if not _is_finite_number(s.get("target_value")):
            nonfinite.append(str(s.get("sample_uid")))
        tier = str(s.get("tier") or "")
        if int(s.get("verified") or 0) == 1:
            if tier.startswith("LITERATURE") or "LITERATURE" in str(s.get("solver") or "").upper():
                verified_lit.append(str(s.get("sample_uid")))
            if tier.upper().startswith("L4"):
                verified_l4.append(str(s.get("sample_uid")))
            if "SYNTHETIC" in tier.upper() or "SYNTHETIC" in str(s.get("source") or "").upper() or "SYNTHETIC" in str(s.get("state") or "").upper():
                synthetic_verified.append(str(s.get("sample_uid")))
    if bad_units:
        failures.append(f"{len(bad_units)} samples missing target_unit: {bad_units[:3]}")
    if nonfinite:
        failures.append(f"{len(nonfinite)} samples with non-finite target_value: {nonfinite[:3]}")
    if verified_lit:
        failures.append(f"literature samples marked verified: {verified_lit[:3]}")
    if verified_l4:
        failures.append(f"L4 samples marked verified: {verified_l4[:3]}")
    if synthetic_verified:
        failures.append(f"synthetic-labelled samples marked verified: {synthetic_verified[:3]}")
    allowed_dl_statuses = {"CANDIDATE_RESEARCH_ONLY", "UNVERIFIED"}
    dl_models = [m for m in models if m.get("kind") == "data_lab"]
    bad_status = [f"{m.get('model_uid')}={m.get('status')}" for m in dl_models if m.get("status") not in allowed_dl_statuses]
    if bad_status:
        failures.append(f"data_lab model status outside allowed set: {bad_status[:3]}")
    for m in dl_models:
        meta = _parse_json_maybe(m.get("metadata_json")) or {}
        if isinstance(meta, dict):
            if not (isinstance(meta.get("target_unit"), str) and meta["target_unit"].strip()):
                failures.append(f"data_lab model {m.get('model_uid')} metadata missing target_unit")
            if meta.get("hardware") != HARDWARE_STATUS or meta.get("never_released") is not True:
                failures.append(f"data_lab model {m.get('model_uid')} metadata not marked NOT_RELEASED/never_released")
    ds_summary_path = root / "artifacts" / "v1_studio" / "data_lab" / "dataset_summary.json"
    if ds_summary_path.exists():
        try:
            dss = json.loads(ds_summary_path.read_text(encoding="utf-8"))
            if isinstance(dss, dict) and not (isinstance(dss.get("target_unit"), str) and dss["target_unit"].strip()):
                failures.append("dataset_summary.json missing target_unit")
        except Exception as exc:
            failures.append(f"dataset_summary.json unreadable: {type(exc).__name__}")
    pm_summary = root / "artifacts" / "experiments" / "PM020-20261229-01a2c024" / "report" / "summary.json"
    pm_counts_cmp: dict[str, Any] = {}
    if pm_summary.exists():
        try:
            summary = json.loads(pm_summary.read_text(encoding="utf-8"))
            expected_counts = summary.get("factory_sample_counts") or {}
            pm_db = root / "artifacts" / "experiments" / "PM020-20261229-01a2c024" / "report" / "factory.sqlite"
            if pm_db.exists():
                con = _connect_ro(pm_db)
                try:
                    actual = {str(r[0]): int(r[1]) for r in con.execute("SELECT tier, COUNT(*) FROM samples GROUP BY tier")}
                finally:
                    con.close()
                pm_counts_cmp = {"expected": expected_counts, "actual": actual, "match": expected_counts == actual}
                if expected_counts != actual:
                    failures.append("PM020 factory.sqlite tier counts contradict summary.factory_sample_counts")
        except Exception as exc:
            failures.append(f"PM020 factory count cross-check failed: {type(exc).__name__}")
    if failures:
        status, detail = "FAIL", "; ".join(failures[:4])
    else:
        status = "PASS"
        detail = (
            f"{len(samples)} samples: explicit tiers; unit fields present; finite targets; no verified literature/L4/synthetic rows; "
            f"{len(dl_models)} data_lab model statuses in allowed research set"
        )
    return _check(
        "data.labels_and_units",
        "data_authenticity",
        "Tier/simulation/real/synthetic labels and SI unit fields",
        status,
        detail,
        failures=failures,
        tier_counts=tier_counts,
        verified_literature=verified_lit[:5],
        verified_l4=verified_l4[:5],
        synthetic_verified=synthetic_verified[:5],
        pm020_factory_counts=pm_counts_cmp,
    )


def _check_pm020_consistency(root: Path) -> dict[str, Any]:
    base = root / "artifacts" / "experiments" / "PM020-20261229-01a2c024" / "report"
    band_dir = root / "artifacts" / "experiments" / "PM020-BAND-400-01a2c024" / "report"
    summary_p = base / "summary.json"
    meas_p = base / "measurements.json"
    brief_p = base / "研究简报.md"
    band_summary_p = band_dir / "summary.json"
    band_brief_p = band_dir / "研究简报.md"
    readme_p = root / "README.md"
    required = [summary_p, meas_p, brief_p, band_summary_p, readme_p]
    missing = [str(p.relative_to(root)) for p in required if not p.exists()]
    if missing:
        return _check(
            "data.pm020_consistency",
            "data_authenticity",
            "PM020 key numbers/status consistent with README and experiment brief (read-only)",
            "UNVERIFIED",
            f"required files missing: {missing}",
            missing=missing,
        )
    failures: list[str] = []
    subchecks: list[dict[str, Any]] = []
    try:
        summary = json.loads(summary_p.read_text(encoding="utf-8"))
        measurements = json.loads(meas_p.read_text(encoding="utf-8"))
        brief = brief_p.read_text(encoding="utf-8-sig")
        band = json.loads(band_summary_p.read_text(encoding="utf-8"))
        readme = readme_p.read_text(encoding="utf-8-sig")
    except Exception as exc:
        return _check(
            "data.pm020_consistency",
            "data_authenticity",
            "PM020 key numbers/status consistent with README and experiment brief (read-only)",
            "FAIL",
            f"failed to read/parse PM020 evidence: {type(exc).__name__}: {_short(exc, 160)}",
        )

    def sub(name: str, ok: bool, detail: str) -> None:
        subchecks.append({"name": name, "ok": bool(ok), "detail": detail})
        if not ok:
            failures.append(f"{name}: {detail}")

    sub("hardware_not_released",
        summary.get("hardware") == HARDWARE_STATUS and measurements.get("hardware") == HARDWARE_STATUS and band.get("hardware") == HARDWARE_STATUS,
        f"summary={summary.get('hardware')}, measurements={measurements.get('hardware')}, band={band.get('hardware')}")
    sub("pm020_l4_zero",
        summary.get("L4_count") == 0 and summary.get("L4_matched") == 0
        and measurements.get("real_count") == 0 and measurements.get("matched_count") == 0
        and (measurements.get("records") in ([], None)),
        f"summary L4_count={summary.get('L4_count')}/{summary.get('L4_matched')}, measurements real={measurements.get('real_count')}/matched={measurements.get('matched_count')}")
    sub("brief_reports_zero_real",
        bool(re.search(r"本机实测\s*0\s*条", brief)) and bool(re.search(r"成功配对\s*0\s*条", brief)),
        "brief states 本机实测 0 条 / 成功配对 0 条")
    sub("brief_35_of_35",
        bool(re.search(r"35\s*个配置中有\s*35\s*个通过", brief)) and (summary.get("counts") or {}).get("VERIFIED") == 35,
        f"brief says 35/35; summary counts={summary.get('counts')}")
    groups = summary.get("groups") or []
    sub("candidate_count_16", len(groups) == 16 and bool(re.search(r"共\s*16\s*个候选工况", brief)), f"summary groups={len(groups)}")
    j_bad = sum(1 for g in groups if isinstance(g, dict) and (g.get("checks") or {}).get("j_max_mesh_fraction", 0) > 0.05)
    sub("j_peak_mesh_count_12", j_bad == 12 and bool(re.search(r"12\s*个\s*J\s*峰值网格差超过\s*5\.0%", brief)), f"independent count={j_bad}")
    # Compare brief fine-mesh table values to summary groups.
    table_rows: list[tuple[str, str, float, str, float, float]] = []
    for line in brief.splitlines():
        parts = [p.strip() for p in line.strip().strip("|").split("|")]
        if len(parts) >= 6 and parts[0] in {"bare", "landed"} and parts[1] in {"axial", "transverse"} and parts[3] == "fine":
            try:
                table_rows.append((parts[0], parts[1], float(parts[2]), parts[3], float(parts[4]), float(parts[5])))
            except ValueError:
                continue
    group_map = {
        (str(g.get("variant")), str(g.get("layout")), float(g.get("hz")), str(g.get("mesh"))): g
        for g in groups if isinstance(g, dict)
    }
    table_mismatch: list[str] = []
    matched = 0
    for variant, layout, hz, mesh, r_mohm, loss_mw in table_rows:
        g = group_map.get((variant, layout, hz, mesh))
        if g is None:
            table_mismatch.append(f"missing group {variant}/{layout}/{hz}/{mesh}")
            continue
        r_expected = float(g.get("R_ohm")) * 1e3
        loss_expected = float(g.get("loss_w")) * 1e3
        if abs(r_mohm - r_expected) > 1e-6 * max(1.0, abs(r_expected)) + 5e-7 or abs(loss_mw - loss_expected) > 1e-6 * max(1.0, abs(loss_expected)) + 5e-7:
            table_mismatch.append(f"{variant}/{layout}/{hz}: brief R={r_mohm} loss={loss_mw} vs summary R={r_expected:.6f} loss={loss_expected:.6f}")
        else:
            matched += 1
    sub("brief_table_matches_summary", len(table_rows) == 16 and matched == 16 and not table_mismatch,
        f"rows={len(table_rows)}, matched={matched}, mismatches={table_mismatch[:3]}")
    sub("old_boundary_failed", (summary.get("old_boundary") or {}).get("state") == "FAILED" and "FAILED" in brief,
        f"old_boundary={(summary.get('old_boundary') or {}).get('state')}")
    # PM020 factory DB tier counts vs summary.
    pm_db = base / "factory.sqlite"
    if pm_db.exists():
        try:
            con = _connect_ro(pm_db)
            try:
                actual = {str(r[0]): int(r[1]) for r in con.execute("SELECT tier, COUNT(*) FROM samples GROUP BY tier")}
            finally:
                con.close()
            expected = summary.get("factory_sample_counts") or {}
            sub("factory_counts_match", actual == expected, f"actual_sum={sum(actual.values())}, expected_sum={sum(expected.values())}")
        except Exception as exc:
            sub("factory_counts_match", False, f"{type(exc).__name__}: {_short(exc, 100)}")
    # Band 400 kHz README consistency.
    band_groups = [g for g in (band.get("groups") or []) if isinstance(g, dict) and g.get("mesh") == "fine" and int(g.get("hz") or 0) == 400000]
    band_map = {str(g.get("layout")): g for g in band_groups}
    if {"axial", "transverse"} <= set(band_map):
        ga, gt = band_map["axial"], band_map["transverse"]
        r_axial_mohm = float(ga["R_ohm"]) * 1e3
        r_trans_mohm = float(gt["R_ohm"]) * 1e3
        unb_axial_pct = float(ga["unbalance"]) * 100.0
        unb_trans_pct = float(gt["unbalance"]) * 100.0
        loss_diff_uw = (float(gt["loss_w"]) - float(ga["loss_w"])) * 1e6
        checks_readme = {
            "axial_R_2.603890": f"{r_axial_mohm:.6f}" in readme and abs(r_axial_mohm - 2.603890) < 5e-6,
            "transverse_R_2.630538": f"{r_trans_mohm:.6f}" in readme and abs(r_trans_mohm - 2.630538) < 5e-6,
            "axial_unbalance_24.3167": f"{unb_axial_pct:.4f}" in readme and abs(unb_axial_pct - 24.3167) < 5e-4,
            "transverse_unbalance_0.00150": "0.00150" in readme and abs(unb_trans_pct - 0.00150) < 1e-5,
            "loss_diff_13.324": f"{loss_diff_uw:.3f}" in readme and abs(loss_diff_uw - 13.324) < 5e-4,
        }
        bad = [k for k, v in checks_readme.items() if not v]
        sub("readme_band400_numbers_match_summary", not bad, f"checks={checks_readme}")
        # Band brief table values.
        if band_brief_p.exists():
            bt = band_brief_p.read_text(encoding="utf-8-sig")
            sub("band_brief_shows_verified_failed",
                f"{r_axial_mohm:.6f}" in bt and f"{r_trans_mohm:.6f}" in bt and "VERIFIED" in bt and "FAILED" in bt,
                "band brief contains fine R values and VERIFIED/FAILED states")
    else:
        sub("band400_groups_present", False, "band summary missing fine 400 kHz axial/transverse groups")
    status = "FAIL" if failures else "PASS"
    return _check(
        "data.pm020_consistency",
        "data_authenticity",
        "PM020 key numbers/status consistent with README and experiment brief (read-only)",
        status,
        "; ".join(failures[:4]) if failures else f"{len(subchecks)} sub-consistency checks passed",
        subchecks=subchecks,
        truth_table={
            "pm020_counts": summary.get("counts"),
            "pm020_L4_count": summary.get("L4_count"),
            "pm020_L4_matched": summary.get("L4_matched"),
            "measurements_real_count": measurements.get("real_count"),
            "measurements_matched_count": measurements.get("matched_count"),
            "old_boundary_state": (summary.get("old_boundary") or {}).get("state"),
            "band400_counts": band.get("counts"),
        },
    )


# ---------------------------------------------------------------------------
# Optional regression test subset runner
# ---------------------------------------------------------------------------


def _run_test_subset(root: Path, test_modules: Sequence[str], timeout_s: float = 240.0) -> dict[str, Any]:
    import subprocess  # lazy import: only used when run_tests=True

    modules = [str(m).strip() for m in test_modules if str(m).strip()]
    bad = [m for m in modules if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_\.]*", m)]
    if bad:
        return {
            "requested": True,
            "run": False,
            "status": "UNVERIFIED",
            "error": f"invalid test module name(s): {bad[:3]}",
            "modules": modules,
        }
    if not modules:
        return {"requested": True, "run": False, "status": "UNVERIFIED", "error": "no test modules specified", "modules": []}
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    cmd = [sys.executable, "-B", "-m", "unittest", *modules, "-v"]
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(root),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            encoding="utf-8",
            errors="replace",
        )
    except Exception as exc:
        return {
            "requested": True,
            "run": False,
            "status": "FAIL",
            "modules": modules,
            "command": cmd,
            "error": f"{type(exc).__name__}: {_short(exc, 200)}",
        }
    output = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
    lines = output.strip().splitlines()
    ran_match = None
    for line in reversed(lines):
        m = re.match(r"Ran\s+(\d+)\s+tests?\s+in\s+([0-9.]+)s", line.strip())
        if m:
            ran_match = (int(m.group(1)), float(m.group(2)))
            break
    result_line = lines[-1].strip() if lines else ""
    ok = proc.returncode == 0 and (result_line == "OK" or result_line.startswith("OK ("))
    return {
        "requested": True,
        "run": True,
        "status": "PASS" if ok else "FAIL",
        "modules": modules,
        "command": cmd,
        "returncode": proc.returncode,
        "tests_ran": ran_match[0] if ran_match else None,
        "duration_s": ran_match[1] if ran_match else None,
        "result_line": result_line,
        "log_tail": lines[-12:],
        "log_chars": len(output),
    }


# ---------------------------------------------------------------------------
# Module registry (20 V1 tasks) and static inventory checks
# ---------------------------------------------------------------------------

_TASK_SPECS: list[dict[str, Any]] = [
    {
        "task_id": "01", "key": "environment", "role": "项目架构与环境管理",
        "modules": ["environment.py"], "doc_globs": ["environment_setup.md"], "test_globs": ["test_studio_environment.py"],
        "api": ["scan_environment"], "aliases": ["env", "architecture"],
        "acceptance": "read-only environment scan, offline, no secrets; module/test/doc present",
    },
    {
        "task_id": "02", "key": "tasks", "role": "自动化任务调度系统",
        "modules": ["tasks.py"], "doc_globs": ["task_engine.md"], "test_globs": ["test_studio_tasks.py"],
        "api": ["TaskEngine"], "aliases": ["task_engine", "jobs"],
        "acceptance": "persistent job engine with pause/resume/cancel; offline tests; module/test/doc present",
    },
    {
        "task_id": "03", "key": "theory", "role": "理论公式与基础参数设计",
        "modules": ["design_theory.py"], "doc_globs": ["theory_engine.md"], "test_globs": ["test_studio_theory.py"],
        "api": ["calculate_all"], "aliases": ["design_theory"],
        "acceptance": "L0/L1 deterministic theory facade; independent power/current/B/Dowell/via/thermal hand-calc comparisons",
    },
    {
        "task_id": "04", "key": "core_library", "role": "磁芯材料与磁芯选型",
        "modules": ["core_library.py"], "doc_globs": ["core_library.md"], "test_globs": ["test_studio_core_library.py"],
        "api": ["list_cores", "select_cores", "get_material"], "aliases": ["core", "cores", "materials"],
        "acceptance": "read-only material/core library with explicit teaching/unknown provenance; no fabricated vendor geometry",
    },
    {
        "task_id": "05", "key": "winding", "role": "绕组拓扑与层叠设计",
        "modules": ["winding_designer.py"], "doc_globs": ["winding_designer.md"], "test_globs": ["test_studio_winding_designer.py"],
        "api": ["design_winding"], "aliases": ["winding_designer", "winding_design"],
        "acceptance": "deterministic layer topology/MMF/Dowell checks; hardware NOT_RELEASED",
    },
    {
        "task_id": "06", "key": "pcb_geometry", "role": "PCB绕组几何自动生成",
        "modules": ["pcb_geometry.py"], "doc_globs": ["pcb_geometry.md"], "test_globs": ["test_studio_pcb_geometry.py"],
        "api": ["generate_geometry"], "aliases": ["geometry", "pcb"],
        "acceptance": "solver-neutral planar winding geometry/checks/export; research/teaching only, not fabrication release",
    },
    {
        "task_id": "07", "key": "via", "role": "过孔设计与优化",
        "modules": ["via_designer.py"], "doc_globs": ["via_designer.md"], "test_globs": ["test_studio_via_designer.py"],
        "api": ["design_vias"], "aliases": ["via_designer", "vias"],
        "acceptance": "L0 via single/parallel R hand-calc (0.3mm/25um/1.6mm/58MS/m), temperature correction, checks/tests/docs",
    },
    {
        "task_id": "08", "key": "termination", "role": "端接与铜箔出线设计",
        "modules": ["termination_designer.py"], "doc_globs": ["termination_designer.md"], "test_globs": ["test_studio_termination_designer.py"],
        "api": ["design_terminations"], "aliases": ["terminations", "termination_designer"],
        "acceptance": "termination topology comparison/checks; L0/geometry pre-check only; not solver/experiment evidence",
    },
    {
        "task_id": "09", "key": "loss", "role": "Dowell与解析损耗模型",
        "modules": ["loss_analyzer.py"], "doc_globs": ["loss_analyzer.md"], "test_globs": ["test_studio_loss_analyzer.py"],
        "api": ["analyze_losses"], "aliases": ["loss_analyzer", "dowell", "losses"],
        "acceptance": "Dowell 1-D classical/layer-resolved loss, harmonics, copper temperature correction, external L1/L2 comparison read-only",
    },
    {
        "task_id": "10", "key": "femm", "role": "FEMM自动化仿真",
        "modules": ["femm_runner.py"], "doc_globs": ["femm_automation.md"], "test_globs": ["test_studio_femm_runner.py"],
        "api": ["preflight_femm", "catalog_existing_evidence", "run_femm_case"], "aliases": ["femm_runner"],
        "acceptance": "offline preflight/case validation/mock tests; real FEMM live solve opt-in and not run by QA",
    },
    {
        "task_id": "11", "key": "maxwell_audit", "role": "Maxwell基础验证",
        "modules": ["maxwell_audit.py"], "doc_globs": ["maxwell_validation.md"], "test_globs": ["test_studio_maxwell_audit.py"],
        "api": ["catalog_maxwell_evidence", "audit_terminal_records"], "aliases": ["maxwell_validation"],
        "acceptance": "read-only evidence catalog/terminal audit; no new AEDT launch; existing statuses preserved",
    },
    {
        "task_id": "12", "key": "maxwell_design", "role": "Maxwell完整变压器三维建模",
        "modules": ["maxwell_design.py"], "doc_globs": ["maxwell_transformer_design.md"], "test_globs": ["test_studio_maxwell_design.py"],
        "api": ["maxwell_stage_specs", "import_existing_maxwell_results"], "aliases": ["maxwell3d", "maxwell_transformer"],
        "acceptance": "A-F dry-run stage specs and read-only evidence import; no solver execution in QA; all executed flags false/dry-run",
    },
    {
        "task_id": "13", "key": "plecs", "role": "PLECS自动化与联合仿真",
        "modules": ["plecs_cosim.py"], "doc_globs": ["plecs_cosim.md"], "test_globs": ["test_studio_plecs_cosim.py"],
        "api": ["preflight_plecs", "catalog_plecs_evidence", "build_cosim_exchange"], "aliases": ["plecs_cosim"],
        "acceptance": "offline preflight/catalog/waveform assessment; no live RPC in QA; partial waveform remains UNVERIFIED",
    },
    {
        "task_id": "14", "key": "thermal", "role": "热仿真与电磁热耦合",
        "modules": ["thermal_coupled.py"], "doc_globs": ["thermal_coupled.md"], "test_globs": ["test_studio_thermal_coupled.py"],
        "api": ["analyze_thermal"], "aliases": ["thermal_coupled", "thermal_network"],
        "acceptance": "explicit lumped thermal network; independent dT=Rth*P check; no fabricated Rth/h; not 3-D CFD/calibrated",
    },
    {
        "task_id": "15", "key": "literature", "role": "文献自动检索与知识库",
        "modules": ["literature_hub.py"], "doc_globs": ["literature_hub.md"], "test_globs": ["test_studio_literature_hub.py"],
        "api": ["search_literature", "library_stats", "get_benchmark_pack"], "aliases": ["literature_hub", "lit"],
        "acceptance": "local read-only catalog search; no network/Zotero writes; evidence status/labels preserved",
    },
    {
        "task_id": "16", "key": "benchmarks", "role": "论文复现与外部基准验证",
        "modules": ["benchmarks.py"], "doc_globs": ["benchmark_framework.md"], "test_globs": ["test_studio_benchmarks.py"],
        "api": ["get_benchmark_pack", "build_comparison_matrix"], "aliases": ["benchmark"],
        "acceptance": "benchmark pack/comparison matrix/sensitivity; no VERIFIED reproduction without real reproduction evidence",
    },
    {
        "task_id": "17", "key": "data_lab", "role": "仿真数据库与机器学习",
        "modules": ["data_lab.py"], "doc_globs": ["data_lab.md"], "test_globs": ["test_studio_data_lab.py"],
        "api": ["DataLab"], "aliases": ["datalab", "ml", "database"],
        "acceptance": "read-only source import, leakage-safe dataset/model lab; QA independently checks DB L4=0, leakage and labels",
    },
    {
        "task_id": "18", "key": "optimization", "role": "自动设计与多目标优化",
        "modules": [],
        "module_globs": ["optimizer*.py", "optimization*.py", "design_optim*.py", "multiobjective*.py"],
        "doc_globs": ["*optim*.md"], "test_globs": ["test_studio_optim*.py", "test_studio_design_optim*.py"],
        "api_any": ["optimize_design", "nsga2_optimize", "bayesian_optimize", "run_optimization", "Optimizer"], "aliases": ["optimizer", "multiobjective"],
        "acceptance": "deterministic multi-objective search/Pareto with offline tests/docs; hardware NOT_RELEASED",
    },
    {
        "task_id": "19", "key": "kicad_ui", "role": "KiCad自动绘板与图形化界面",
        "modules": ["kicad_export.py", "report_exporter.py", "service.py", "server.py"],
        "module_file_api": {
            "kicad_export.py": ["export_kicad_research_board"],
            "report_exporter.py": ["export_report"],
            "service.py": ["StudioService"],
            "server.py": ["create_server"],
        },
        "extra_files": ["index.html", "app.js", "style.css"], "extra_dir": "static",
        "doc_globs": ["*kicad*.md", "*report*.md", "*ui*.md", "*export*.md", "*service*.md", "*studio*ui*.md"],
        "docs_required": False,
        "test_globs": ["test_studio_kicad*.py", "test_studio_report*.py", "test_studio_service.py", "test_studio_server*.py", "test_studio_ui*.py", "test_studio_frontend*.py"],
        "aliases": ["kicad", "ui", "server", "service", "report", "kicad_export", "report_exporter"],
        "acceptance": "KiCad research board export (not for fabrication) + report export + local HTTP service/UI; frontend honesty for NOT_IMPLEMENTED/NOT_RELEASED",
    },
    {
        "task_id": "20", "key": "qa", "role": "独立验收、实验与质量控制",
        "modules": ["qa.py"], "doc_globs": ["qa_and_l4.md"], "test_globs": ["test_studio_qa.py"],
        "api": ["run_qa_checks", "l4_template", "import_l4_record", "calibration_readiness", "build_validation_matrix"],
        "aliases": ["quality", "independent_qa"],
        "acceptance": "independent hand-calc QA, L4 template/intake/quarantine, validation matrix not hard-coding PASS, three-state status, offline tests",
    },
]

_TASK_BY_KEY = {t["key"]: t for t in _TASK_SPECS}
_TASK_BY_ID = {t["task_id"]: t for t in _TASK_SPECS}

_ALIAS_INDEX: dict[str, str] = {}
for _t in _TASK_SPECS:
    _ALIAS_INDEX[_t["key"].lower()] = _t["key"]
    _ALIAS_INDEX[_t["task_id"]] = _t["key"]
    _ALIAS_INDEX["t" + _t["task_id"]] = _t["key"]
    _ALIAS_INDEX["task" + _t["task_id"]] = _t["key"]
    _ALIAS_INDEX[_t["role"].lower()] = _t["key"]
    for _a in _t.get("aliases", []):
        _ALIAS_INDEX[str(_a).lower()] = _t["key"]
    for _m in _t.get("modules", []):
        _stem = Path(_m).stem.lower()
        _ALIAS_INDEX.setdefault(_stem, _t["key"])
        _ALIAS_INDEX[_stem + ".py"] = _t["key"]
    for _m in _t.get("module_globs", []):
        _stem = Path(_m).stem.lower().replace("*", "")
        if _stem:
            _ALIAS_INDEX.setdefault(_stem, _t["key"])


def _resolve_module_keys(modules: Sequence[str] | None) -> tuple[list[str], list[str]]:
    if modules is None:
        return [t["key"] for t in _TASK_SPECS], []
    selected: list[str] = []
    unknown: list[str] = []
    for raw in modules:
        name = str(raw).strip()
        if not name:
            continue
        low = name.lower()
        if low in {"all", "*"}:
            for t in _TASK_SPECS:
                if t["key"] not in selected:
                    selected.append(t["key"])
            continue
        key = _ALIAS_INDEX.get(low)
        if key is None:
            # allow full/relative paths and glob-ish names ending in .py
            stem = Path(name).stem.lower()
            key = _ALIAS_INDEX.get(stem) or _ALIAS_INDEX.get(stem + ".py")
        if key is None:
            unknown.append(name)
        elif key not in selected:
            selected.append(key)
    return selected, unknown


def _find_task_files(task: Mapping[str, Any], root: Path) -> dict[str, Any]:
    studio = root / "src" / "planarmag" / "studio"
    docs = root / "docs" / "v1"
    tests = root / "tests"
    module_names: list[str] = []
    missing_modules: list[str] = []
    for name in task.get("modules", []):
        if (studio / name).exists():
            module_names.append(name)
        else:
            missing_modules.append(name)
    for pattern in task.get("module_globs", []):
        found = sorted(p.name for p in studio.glob(pattern) if p.is_file())
        for name in found:
            if name not in module_names:
                module_names.append(name)
    extra_names: list[str] = []
    missing_extra: list[str] = []
    extra_dir = studio / str(task.get("extra_dir", "static"))
    for name in task.get("extra_files", []):
        if (extra_dir / name).exists():
            extra_names.append(f"{task.get('extra_dir', 'static')}/{name}")
        else:
            missing_extra.append(f"{task.get('extra_dir', 'static')}/{name}")
    doc_names = sorted({p.name for pat in task.get("doc_globs", []) for p in docs.glob(pat) if p.is_file()})
    test_names = sorted({p.name for pat in task.get("test_globs", []) for p in tests.glob(pat) if p.is_file()})
    return {
        "modules": module_names,
        "missing_module_files": missing_modules,
        "extra_files": extra_names,
        "missing_extra_files": missing_extra,
        "docs": doc_names,
        "tests": test_names,
        "module_paths": [studio / n for n in module_names],
        "doc_paths": [docs / n for n in doc_names],
        "test_paths": [tests / n for n in test_names],
    }


def _ast_top_level_symbols(tree: ast.AST) -> set[str]:
    symbols: set[str] = set()
    if not isinstance(tree, ast.Module):
        return symbols
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            symbols.add(node.name)
        elif isinstance(node, ast.Assign):
            for tgt in node.targets:
                if isinstance(tgt, ast.Name):
                    symbols.add(tgt.id)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            symbols.add(node.target.id)
    return symbols


_FORBIDDEN_NETWORK_IMPORTS = {"requests", "httpx", "aiohttp", "websockets", "websocket", "http.client", "urllib.request"}
_FORBIDDEN_SOLVER_IMPORTS = {"pyfemm", "win32com", "pyaedt", "ansys", "plecs", "femm", "pymaxwell"}
_ALLOWED_OS_IMPORTS = {"socket", "subprocess", "ctypes"}


def _scan_module_file(path: Path) -> dict[str, Any]:
    info: dict[str, Any] = {"path": path.name, "exists": path.exists(), "syntax_ok": None, "symbols": [], "parse_error": None,
                            "forbidden_imports": [], "os_imports": [], "has_not_released": False}
    if not path.exists():
        return info
    try:
        text = path.read_text(encoding="utf-8-sig")
    except Exception as exc:
        info["parse_error"] = f"read error: {type(exc).__name__}: {_short(exc, 120)}"
        info["syntax_ok"] = False
        return info
    info["has_not_released"] = "NOT_RELEASED" in text
    try:
        tree = ast.parse(text, filename=str(path))
    except SyntaxError as exc:
        info["syntax_ok"] = False
        info["parse_error"] = f"SyntaxError line {exc.lineno}: {exc.msg}"
        return info
    info["syntax_ok"] = True
    info["symbols"] = sorted(_ast_top_level_symbols(tree))
    for node in ast.walk(tree):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            names = [mod] + [f"{mod}.{alias.name}" if mod else alias.name for alias in node.names]
        for name in names:
            root_name = name.split(".")[0]
            if root_name in {"requests", "httpx", "aiohttp", "websockets", "websocket"} or name in _FORBIDDEN_NETWORK_IMPORTS or name.startswith("urllib.request") or name.startswith("http.client"):
                info["forbidden_imports"].append(name)
            if root_name in _FORBIDDEN_SOLVER_IMPORTS:
                info["forbidden_imports"].append(name)
            if root_name in _ALLOWED_OS_IMPORTS:
                info["os_imports"].append(name)
    return info


def _module_inventory_checks(task: Mapping[str, Any], root: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    key = task["key"]
    files = _find_task_files(task, root)
    checks: list[dict[str, Any]] = []
    # 1. module files
    expected_modules = list(task.get("modules", []))
    has_globs = bool(task.get("module_globs"))
    if expected_modules or has_globs:
        if files["modules"] and not files["missing_module_files"]:
            status, detail = "PASS", f"module files present: {files['modules']}"
        elif files["modules"]:
            status, detail = "UNVERIFIED", f"partial module files present {files['modules']}; missing {files['missing_module_files']}"
        else:
            status, detail = "UNVERIFIED", f"module files missing: {files['missing_module_files'] or expected_modules}"
        if task.get("extra_files"):
            if files["missing_extra_files"]:
                if status == "PASS":
                    status = "UNVERIFIED"
                detail += f"; extra files missing: {files['missing_extra_files']}"
            else:
                detail += f"; extra files present: {files['extra_files']}"
        checks.append(_check(f"module.{key}.files", "module_inventory", f"{task['task_id']} {task['role']} deliverable files", status, detail,
                             present=files["modules"], extra_present=files["extra_files"], missing=files["missing_module_files"] + files["missing_extra_files"]))
    # 2. docs
    if task.get("doc_globs"):
        if files["docs"]:
            checks.append(_check(f"module.{key}.docs", "module_inventory", f"{task['task_id']} documentation", "PASS", f"docs present: {files['docs']}"))
        else:
            checks.append(_check(f"module.{key}.docs", "module_inventory", f"{task['task_id']} documentation", "UNVERIFIED", f"documentation not found for globs {task.get('doc_globs')}"))
    # 3. tests
    if task.get("test_globs"):
        if files["tests"]:
            checks.append(_check(f"module.{key}.tests", "module_inventory", f"{task['task_id']} tests", "PASS", f"tests present: {files['tests']}"))
        else:
            checks.append(_check(f"module.{key}.tests", "module_inventory", f"{task['task_id']} tests", "UNVERIFIED", f"tests not found for globs {task.get('test_globs')}"))
    # 4. syntax + static imports + API symbols
    scans = [_scan_module_file(p) for p in files["module_paths"]]
    if not scans:
        checks.append(_check(f"module.{key}.syntax", "module_static", f"{task['task_id']} module syntax/AST", "UNVERIFIED", "no module files to parse"))
        checks.append(_check(f"module.{key}.api", "module_static", f"{task['task_id']} stable API symbols", "UNVERIFIED", f"module not present; expected {task.get('api') or task.get('api_any') or sorted((task.get('module_file_api') or {}).keys())}"))
        checks.append(_check(f"module.{key}.static_io", "module_static", f"{task['task_id']} offline static import scan", "UNVERIFIED", "no module files to scan"))
        checks.append(_check(f"module.{key}.hardware_label", "module_static", f"{task['task_id']} hardware NOT_RELEASED label", "UNVERIFIED", "no module files to scan"))
        return checks, {"files": files, "scans": scans}
    bad_syntax = [f"{s['path']}: {s['parse_error']}" for s in scans if s["syntax_ok"] is False]
    if bad_syntax:
        checks.append(_check(f"module.{key}.syntax", "module_static", f"{task['task_id']} module syntax/AST", "FAIL", "; ".join(bad_syntax)))
    else:
        checks.append(_check(f"module.{key}.syntax", "module_static", f"{task['task_id']} module syntax/AST", "PASS", f"parsed {len(scans)} module file(s)"))
    all_symbols = sorted({sym for s in scans for sym in s["symbols"]})
    api_missing: list[str] = []
    api_found: list[str] = []
    if task.get("module_file_api"):
        by_file = {s["path"]: set(s["symbols"]) for s in scans}
        for fname, required in task["module_file_api"].items():
            if fname in by_file:
                for sym in required:
                    (api_found if sym in by_file[fname] else api_missing).append(sym)
            else:
                api_missing.append(f"{fname}:<file_missing>")
        api_status = "FAIL" if any(not m.endswith("<file_missing>") for m in api_missing) else ("UNVERIFIED" if api_missing else "PASS")
    elif task.get("api_any"):
        cands = list(task["api_any"])
        found = [a for a in cands if a in all_symbols]
        api_found = found
        if found:
            api_status = "PASS"
        else:
            api_status, api_missing = "FAIL", cands
    else:
        required = list(task.get("api", []))
        api_found = [a for a in required if a in all_symbols]
        api_missing = [a for a in required if a not in all_symbols]
        api_status = "FAIL" if api_missing else "PASS"
    checks.append(_check(f"module.{key}.api", "module_static", f"{task['task_id']} stable API symbols", api_status,
                         f"found={api_found}; missing={api_missing}" if api_missing else f"found={api_found}", found=api_found, missing=api_missing))
    forbidden = sorted({imp for s in scans for imp in s["forbidden_imports"]})
    os_imports = sorted({imp for s in scans for imp in s["os_imports"]})
    checks.append(_check(f"module.{key}.static_io", "module_static", f"{task['task_id']} offline static import scan",
                         "FAIL" if forbidden else "PASS",
                         f"forbidden network/solver imports: {forbidden}" if forbidden else "no direct network-client or solver-library imports",
                         forbidden_imports=forbidden, allowed_os_imports=os_imports))
    has_label = any(s["has_not_released"] for s in scans)
    checks.append(_check(f"module.{key}.hardware_label", "module_static", f"{task['task_id']} hardware NOT_RELEASED label",
                         "PASS" if has_label else "WARN",
                         "NOT_RELEASED label present in module source" if has_label else "NOT_RELEASED string not found in module source (may re-export from service)",))
    return checks, {"files": files, "scans": scans}


# ---------------------------------------------------------------------------
# Dynamic independent hand-calculation comparisons against existing modules
# ---------------------------------------------------------------------------


def _builtin_demo_project() -> dict[str, Any]:
    return {
        "schema_version": "1.0.0",
        "id": "QA-BUILTIN-DEMO-FALLBACK",
        "name": "QA builtin demo fallback",
        "study_status": "TEACHING_EXAMPLE",
        "hardware": HARDWARE_STATUS,
        "topology": "LLC",
        "input_voltage_v": 48.0,
        "output_voltage_v": 12.0,
        "output_power_w": 100.0,
        "frequency_hz": 200000.0,
        "switching_frequency_hz": 200000.0,
        "efficiency_target": 0.96,
        "ambient_c": 40.0,
        "max_temp_c": 100.0,
        "constraints": {"bmax_t": 0.30, "j_max_a_mm2": 20.0, "max_footprint_m": 0.03, "max_height_m": 0.012},
        "core": {
            "core_id": "EXAMPLE-E-CORE-01", "shape": "E", "material": "3C95", "temperature_c": 100.0,
            "ae_m2": 0.000130, "le_m": 0.074, "ve_m3": 9.6e-06, "aw_m2": 0.00010, "bmax_t": 0.30,
            "gap_m": 0.0002, "mu_r": 2300.0, "data_status": "TEACHING_EXAMPLE_ASSUMPTION",
            "source": "parametric teaching example; not a vendor datasheet", "temp_c": 100.0,
        },
        "winding": {
            "sequence": "SPPS", "layer_sequence": "SPPS", "layer_count": 4, "layers": 4,
            "primary_turns": 4, "secondary_turns": 1, "primary_turns_total": 4, "secondary_turns_total": 1,
            "primary_series_parallel": "series", "secondary_series_parallel": "parallel",
            "parallel_primary": 1, "parallel_secondary": 2, "mean_turn_length_m": 0.055,
            "primary_current_rms_a": 2.170, "secondary_current_rms_a": 8.333,
            "windings": {
                "P": {"connection": "series", "turns_per_layer": 2, "expected_turns": 4},
                "S": {"connection": "parallel", "turns_per_layer": 1, "expected_turns": 1},
            },
            "foil_thickness_m": 7.0e-05, "foil_width_m": 0.006, "sigma_s_m": 58000000.0,
            "layer_currents_a": {"P1": 2.170, "P2": 2.170, "S1": 4.170, "S2": 4.170},
            "current_direction": {"P1": 1, "P2": 1, "S1": -1, "S2": -1},
            "dot_polarity": {"P1": 1, "P2": 1, "S1": 1, "S2": 1},
            "center_tap": False, "rectifier": "full_bridge",
        },
        "vias": {
            "count": 6, "type": "plated_through_hole", "finished_diameter_m": 0.00030, "plating_m": 2.5e-05,
            "length_m": 0.0016, "sigma_s_m": 58000000.0, "pitch_m": 0.0010, "arrangement": "rectangular",
            "layers": "1-4", "allow_direct_copper": True, "location_preference": "near_core_leg",
        },
        "terminations": {"primary": "interior_series", "secondary": "dual_side_distributed", "sr_pads": True, "output_cap": False},
        "thermal": {"rth_core_ambient_k_per_w": None, "rth_winding_ambient_k_per_w": None, "cooling": "natural", "explicit_thermal_inputs": False},
    }


def _load_project_for_qa(project: Any, root: Path) -> tuple[dict[str, Any], str, str | None]:
    if isinstance(project, Mapping):
        return copy.deepcopy(dict(project)), "provided", None
    if project is not None:
        return copy.deepcopy(_builtin_demo_project()), "builtin_fallback", "project argument was not a dict; fallback used"
    demo = root / "projects" / "V1-STUDIO-DEMO" / "project.json"
    if demo.exists():
        try:
            obj = json.loads(demo.read_text(encoding="utf-8"))
            if isinstance(obj, dict):
                return obj, "demo_default", None
            return copy.deepcopy(_builtin_demo_project()), "builtin_fallback", "demo project JSON is not an object"
        except Exception as exc:
            return copy.deepcopy(_builtin_demo_project()), "builtin_fallback", f"demo project read failed: {type(exc).__name__}"
    return copy.deepcopy(_builtin_demo_project()), "builtin_fallback", None


def _via_probe_project(base: Mapping[str, Any]) -> dict[str, Any]:
    probe = copy.deepcopy(dict(base))
    vias = probe.get("vias") if isinstance(probe.get("vias"), Mapping) else {}
    vias = dict(vias)
    vias.update(
        {
            "count": VIA_REF_COUNT,
            "type": "through",
            "finished_diameter_m": VIA_REF_D_M,
            "plating_m": VIA_REF_T_M,
            "length_m": VIA_REF_L_M,
            "sigma_s_m": VIA_REF_SIGMA_S_M,
            "pitch_m": 1.0e-3,
            "arrangement": "rect",
            "layers": "1-4",
            "allow_direct_copper": True,
            "location_preference": "near_core_leg",
        }
    )
    probe["vias"] = vias
    probe.setdefault("max_temp_c", 100.0)
    return probe


def _import_studio_module(root: Path, module_name: str) -> tuple[Any | None, str | None]:
    path = root / "src" / "planarmag" / "studio" / module_name
    if not path.exists():
        return None, f"module file missing: {module_name}"
    try:
        mod = importlib.import_module(f"planarmag.studio.{Path(module_name).stem}")
    except Exception as exc:
        return None, f"import failed: {type(exc).__name__}: {_short(exc, 180)}"
    return mod, None


def _call_module_check(
    cid: str,
    name: str,
    root: Path,
    task_key: str,
    module_name: str,
    fn: Any,
) -> dict[str, Any]:
    task = _TASK_BY_KEY[task_key]
    files = _find_task_files(task, root)
    if module_name not in files["modules"]:
        return _check(cid, "independent_calc", name, "UNVERIFIED", f"module {module_name} not present on disk; comparison not run",
                      module=module_name, requires=task_key)
    mod, err = _import_studio_module(root, module_name)
    if mod is None:
        return _check(cid, "independent_calc", name, "FAIL", err or "import failed", module=module_name, requires=task_key)
    try:
        return fn(mod)
    except Exception as exc:
        return _check(cid, "independent_calc", name, "FAIL",
                      f"module call raised {type(exc).__name__}: {_short(exc, 220)}", module=module_name, requires=task_key)


def _calc_checks_for_task(
    task_key: str,
    root: Path,
    base_project: dict[str, Any],
) -> list[dict[str, Any]]:
    via_probe = _via_probe_project(base_project)
    expected_via20 = independent_via_barrel()
    expected_via100 = independent_via_barrel(temp_c=100.0)
    checks: list[dict[str, Any]] = []

    if task_key == "via":
        def _via_designer_calc(mod: Any) -> dict[str, Any]:
            r20 = mod.design_vias(copy.deepcopy(via_probe), {"include_evidence": False, "search": False, "temperature_c": 20.0})
            sel = r20.get("selected") or r20.get("baseline") or {}
            r100 = mod.design_vias(copy.deepcopy(via_probe), {"include_evidence": False, "search": False, "temperature_c": 100.0})
            sel100 = r100.get("selected") or r100.get("baseline") or {}
            exp_single = expected_via20["r_dc_single_ohm"]
            exp_par = expected_via20["r_parallel_ohm"]
            single = sel.get("r_dc_single_ohm")
            par = sel.get("r_group_barrel_only_ohm", sel.get("r_group_effective_ohm"))
            e_s = _rel_error(single, exp_single) if _is_finite_number(single) else None
            e_p = _rel_error(par, exp_par) if _is_finite_number(par) else None
            e_100 = _rel_error(sel100.get("r_dc_single_ohm"), expected_via100["r_dc_single_ohm"]) if _is_finite_number(sel100.get("r_dc_single_ohm")) else None
            rho100 = sel100.get("rho_ohm_m")
            ratio = None
            if _is_finite_number(single) and _is_finite_number(sel100.get("r_dc_single_ohm")) and float(single) != 0:
                ratio = float(sel100["r_dc_single_ohm"]) / float(single)
            ok = all(x is not None and x <= 1e-6 for x in (e_s, e_p, e_100)) and rho100 is not None and _rel_error(rho100, expected_via100["rho_ohm_m"]) <= 1e-6
            return _check(
                "calc.via_single_parallel.via_designer",
                "independent_calc",
                "Independent via single/parallel R and 100C temperature correction vs via_designer",
                "PASS" if ok else "FAIL",
                f"single={single!r} expected={exp_single:.9e}; parallel6={par!r} expected={exp_par:.9e}; 100C single={sel100.get('r_dc_single_ohm')!r} expected={expected_via100['r_dc_single_ohm']:.9e}; ratio={ratio!r}",
                module="via_designer.py",
                reference={
                    "d_m": VIA_REF_D_M, "t_m": VIA_REF_T_M, "length_m": VIA_REF_L_M, "sigma_s_m": VIA_REF_SIGMA_S_M, "count": VIA_REF_COUNT,
                    "barrel_area_m2": expected_via20["barrel_area_m2"],
                    "r_single_20c_ohm": exp_single, "r_parallel_20c_ohm": exp_par,
                    "rho_100c_ohm_m": expected_via100["rho_ohm_m"], "r_single_100c_ohm": expected_via100["r_dc_single_ohm"],
                },
                actual={"single_20c_ohm": single, "parallel_20c_ohm": par, "single_100c_ohm": sel100.get("r_dc_single_ohm"), "rho_100c_ohm_m": rho100, "temp_ratio": ratio},
                expected_temp_ratio=1.0 + COPPER_ALPHA_20_PER_K * 80.0,
                relative_errors={"single_20c": e_s, "parallel_20c": e_p, "single_100c": e_100},
                module_status=r20.get("status"),
                hardware=HARDWARE_STATUS,
            )

        checks.append(_call_module_check(
            "calc.via_single_parallel.via_designer",
            "Independent via single/parallel R and 100C temperature correction vs via_designer",
            root, "via", "via_designer.py", _via_designer_calc,
        ))

    if task_key == "theory":
        def _theory_via(mod: Any) -> dict[str, Any]:
            res = mod.calculate_all(copy.deepcopy(via_probe))
            if res.get("ok") is False:
                return _check("calc.via_single_parallel.design_theory", "independent_calc",
                              "Independent via single/parallel R vs design_theory", "UNVERIFIED",
                              f"design_theory rejected incomplete/invalid project input (status={res.get('status')})",
                              module="design_theory.py")
            s = res.get("summary") or {}
            exp_s = expected_via20["r_dc_single_ohm"]
            exp_p = expected_via20["r_parallel_ohm"]
            e_s = _rel_error(s.get("r_via_single_ohm"), exp_s) if _is_finite_number(s.get("r_via_single_ohm")) else None
            e_p = _rel_error(s.get("r_via_parallel_ohm"), exp_p) if _is_finite_number(s.get("r_via_parallel_ohm")) else None
            ok = e_s is not None and e_p is not None and e_s <= 1e-6 and e_p <= 1e-6
            return _check(
                "calc.via_single_parallel.design_theory", "independent_calc",
                "Independent via single/parallel R vs design_theory",
                "PASS" if ok else "FAIL",
                f"single={s.get('r_via_single_ohm')!r} expected={exp_s:.9e}; parallel={s.get('r_via_parallel_ohm')!r} expected={exp_p:.9e}",
                module="design_theory.py",
                expected={"r_via_single_ohm": exp_s, "r_via_parallel_ohm": exp_p},
                actual={"r_via_single_ohm": s.get("r_via_single_ohm"), "r_via_parallel_ohm": s.get("r_via_parallel_ohm")},
                relative_errors={"single": e_s, "parallel": e_p},
                theory_status=res.get("status"), hardware=HARDWARE_STATUS,
            )

        checks.append(_call_module_check(
            "calc.via_single_parallel.design_theory",
            "Independent via single/parallel R vs design_theory",
            root, "theory", "design_theory.py", _theory_via,
        ))

        def _theory_temp(mod: Any) -> dict[str, Any]:
            probe = copy.deepcopy(via_probe)
            probe["winding"] = dict(probe.get("winding") or {})
            probe["winding"].pop("sigma_s_m", None)
            probe["vias"] = dict(probe.get("vias") or {})
            probe["vias"].pop("sigma_s_m", None)
            probe["winding_temp_c"] = 100.0
            probe["max_temp_c"] = 100.0
            res = mod.calculate_all(probe)
            if res.get("ok") is False:
                return _check("calc.copper_temp.design_theory", "independent_calc",
                              "Independent copper resistivity / via R temperature correction vs design_theory", "UNVERIFIED",
                              f"design_theory rejected incomplete/invalid project input (status={res.get('status')})",
                              module="design_theory.py")
            s = res.get("summary") or {}
            rho_exp = independent_copper_rho(100.0)
            r_exp = independent_via_barrel(temp_c=100.0, rho20_ohm_m=COPPER_RHO_20_OHM_M)["r_dc_single_ohm"]
            freq = _first_present(probe, ("frequency_hz", "switching_frequency_hz"))
            skin_exp = independent_skin_depth(rho_exp, float(freq)) if _is_finite_number(freq) and float(freq) > 0 else None
            errs = {
                "copper_resistivity_ohm_m": _rel_error(s.get("copper_resistivity_ohm_m"), rho_exp) if _is_finite_number(s.get("copper_resistivity_ohm_m")) else None,
                "r_via_single_ohm": _rel_error(s.get("r_via_single_ohm"), r_exp) if _is_finite_number(s.get("r_via_single_ohm")) else None,
                "skin_depth_m": _rel_error(s.get("skin_depth_m"), skin_exp) if (skin_exp is not None and _is_finite_number(s.get("skin_depth_m"))) else None,
            }
            ok = all(v is not None and v <= 1e-6 for v in errs.values())
            return _check(
                "calc.copper_temp.design_theory", "independent_calc",
                "Independent copper resistivity / via R temperature correction vs design_theory",
                "PASS" if ok else "FAIL",
                f"rho(100C)={s.get('copper_resistivity_ohm_m')!r} expected={rho_exp:.9e}; via(100C)={s.get('r_via_single_ohm')!r} expected={r_exp:.9e}; skin={s.get('skin_depth_m')!r} expected={skin_exp!r}",
                module="design_theory.py", expected={"copper_resistivity_ohm_m": rho_exp, "r_via_single_ohm": r_exp, "skin_depth_m": skin_exp},
                actual={"copper_resistivity_ohm_m": s.get("copper_resistivity_ohm_m"), "r_via_single_ohm": s.get("r_via_single_ohm"), "skin_depth_m": s.get("skin_depth_m")},
                relative_errors=errs, hardware=HARDWARE_STATUS,
            )

        checks.append(_call_module_check(
            "calc.copper_temp.design_theory",
            "Independent copper resistivity / via R temperature correction vs design_theory",
            root, "theory", "design_theory.py", _theory_temp,
        ))

        def _theory_power(mod: Any) -> dict[str, Any]:
            exp = independent_power_current_b(base_project)
            if exp.get("missing"):
                return _check("calc.power_current_b.design_theory", "independent_calc",
                              "Independent power/current/turns ratio/B vs design_theory", "UNVERIFIED",
                              f"project missing required inputs for hand calc: {exp['missing']}", module="design_theory.py")
            res = mod.calculate_all(copy.deepcopy(base_project))
            if res.get("ok") is False:
                return _check("calc.power_current_b.design_theory", "independent_calc",
                              "Independent power/current/turns ratio/B vs design_theory", "UNVERIFIED",
                              f"design_theory rejected incomplete/invalid project input (status={res.get('status')})",
                              module="design_theory.py")
            s = res.get("summary") or {}
            keys = ["output_current_a", "input_current_a", "input_power_w", "turns_ratio",
                    "volts_per_turn_v_per_turn", "volt_seconds_per_turn_vs", "b_pk_t", "delta_b_t"]
            errs: dict[str, float | None] = {}
            actual: dict[str, Any] = {}
            for k in keys:
                actual[k] = s.get(k)
                errs[k] = _rel_error(s.get(k), exp[k]) if _is_finite_number(s.get(k)) else None
            # If efficiency_target missing, input_power/input_current are legitimately UNVERIFIED by design.
            compare_keys = [k for k in keys if k in exp]
            bad = [k for k in compare_keys if errs.get(k) is None or errs[k] > 1e-9]
            ok = not bad
            return _check(
                "calc.power_current_b.design_theory", "independent_calc",
                "Independent power/current/turns ratio/B vs design_theory",
                "PASS" if ok else "FAIL",
                f"mismatched keys: {bad}" if bad else f"{len(compare_keys)} keys match independent formulas within 1e-9 relative",
                module="design_theory.py",
                expected={k: exp[k] for k in compare_keys},
                actual={k: actual.get(k) for k in compare_keys},
                relative_errors={k: errs.get(k) for k in compare_keys},
                theory_status=res.get("status"), hardware=HARDWARE_STATUS,
            )

        checks.append(_call_module_check(
            "calc.power_current_b.design_theory",
            "Independent power/current/turns ratio/B vs design_theory",
            root, "theory", "design_theory.py", _theory_power,
        ))

        def _theory_delta_t(mod: Any) -> dict[str, Any]:
            probe = copy.deepcopy(base_project)
            probe["thermal"] = {"rth_k_per_w": 2.0, "power_w": 10.0}
            ambient = _first_present(probe, ("ambient_c", "ambient_temp_c", "ta_c"))
            exp = independent_delta_t(2.0, 10.0, float(ambient) if _is_finite_number(ambient) else None)
            res = mod.calculate_all(probe)
            if res.get("ok") is False:
                return _check("calc.delta_t.design_theory", "independent_calc",
                              "Independent dT=Rth*P vs design_theory", "UNVERIFIED",
                              f"design_theory rejected incomplete/invalid project input (status={res.get('status')})",
                              module="design_theory.py")
            s = res.get("summary") or {}
            e_rise = _rel_error(s.get("temperature_rise_k"), exp["temperature_rise_k"]) if _is_finite_number(s.get("temperature_rise_k")) else None
            e_hot = (
                _rel_error(s.get("hotspot_c"), exp["hotspot_c"]) if (exp["hotspot_c"] is not None and _is_finite_number(s.get("hotspot_c"))) else None
            )
            ok = e_rise is not None and e_rise <= 1e-9 and (exp["hotspot_c"] is None or (e_hot is not None and e_hot <= 1e-9))
            return _check(
                "calc.delta_t.design_theory", "independent_calc",
                "Independent dT=Rth*P vs design_theory",
                "PASS" if ok else "FAIL",
                f"temperature_rise_k={s.get('temperature_rise_k')!r} expected=20.0; hotspot_c={s.get('hotspot_c')!r} expected={exp['hotspot_c']!r}",
                module="design_theory.py",
                reference={"rth_k_per_w": 2.0, "power_w": 10.0, "ambient_c": ambient},
                expected=exp, actual={"temperature_rise_k": s.get("temperature_rise_k"), "hotspot_c": s.get("hotspot_c")},
                relative_errors={"temperature_rise_k": e_rise, "hotspot_c": e_hot}, hardware=HARDWARE_STATUS,
            )

        checks.append(_call_module_check(
            "calc.delta_t.design_theory",
            "Independent dT=Rth*P vs design_theory",
            root, "theory", "design_theory.py", _theory_delta_t,
        ))

        def _theory_dowell(mod: Any) -> dict[str, Any]:
            res = mod.calculate_all(copy.deepcopy(base_project))
            if res.get("ok") is False:
                return _check("calc.dowell_classical.design_theory", "independent_calc",
                              "Independent Dowell classical F_R vs design_theory", "UNVERIFIED",
                              f"design_theory rejected incomplete/invalid project input (status={res.get('status')})",
                              module="design_theory.py")
            s = res.get("summary") or {}
            records = res.get("records") or []
            rec = next((x for x in records if isinstance(x, dict) and x.get("id") == "conductor.dowell_f_r"), None)
            if rec is not None and rec.get("method") not in (None, "classical_foil_factor"):
                return _check("calc.dowell_classical.design_theory", "independent_calc",
                              "Independent Dowell classical F_R vs design_theory", "UNVERIFIED",
                              f"theory used method={rec.get('method')!r}; independent check covers classical formula only",
                              module="design_theory.py")
            winding = base_project.get("winding") if isinstance(base_project.get("winding"), Mapping) else {}
            t = winding.get("foil_thickness_m")
            f = _first_present(base_project, ("frequency_hz", "switching_frequency_hz"))
            m = winding.get("layers") or winding.get("layer_count")
            if winding.get("sigma_s_m") is not None and _is_finite_number(winding.get("sigma_s_m")):
                rho = 1.0 / float(winding["sigma_s_m"])
            else:
                t_c = _first_present(base_project, ("winding_temp_c", "copper_temp_c", "max_temp_c")) or 100.0
                rho = independent_copper_rho(float(t_c))
            if not (_is_finite_number(t) and _is_finite_number(f) and _is_finite_number(m)):
                return _check("calc.dowell_classical.design_theory", "independent_calc",
                              "Independent Dowell classical F_R vs design_theory", "UNVERIFIED",
                              "project missing foil_thickness_m/frequency_hz/layers for classical Dowell hand calc")
            exp = independent_dowell_fr(float(t), float(f), rho, int(m))
            actual = s.get("rac_ratio")
            e = _rel_error(actual, exp) if _is_finite_number(actual) else None
            ok = e is not None and e <= 1e-6
            return _check(
                "calc.dowell_classical.design_theory", "independent_calc",
                "Independent Dowell classical F_R vs design_theory",
                "PASS" if ok else "FAIL",
                f"F_R={actual!r} expected={exp:.12f} (t={t}, f={f}, rho={rho:.9e}, m={m})",
                module="design_theory.py", expected=exp, actual=actual, relative_error=e,
                inputs={"thickness_m": t, "frequency_hz": f, "rho_ohm_m": rho, "m_layers": m},
                method=(rec or {}).get("method"), hardware=HARDWARE_STATUS,
            )

        checks.append(_call_module_check(
            "calc.dowell_classical.design_theory",
            "Independent Dowell classical F_R vs design_theory",
            root, "theory", "design_theory.py", _theory_dowell,
        ))

        def _theory_no_fabricated_parasitics(mod: Any) -> dict[str, Any]:
            res = mod.calculate_all(copy.deepcopy(base_project))
            if res.get("ok") is False:
                return _check("calc.no_fabricated_parasitics.design_theory", "independent_calc",
                              "design_theory keeps leakage/parasitic capacitance UNVERIFIED (no fabricated values)", "UNVERIFIED",
                              f"design_theory rejected incomplete/invalid project input (status={res.get('status')})",
                              module="design_theory.py")
            s = res.get("summary") or {}
            records = {x.get("id"): x for x in (res.get("records") or []) if isinstance(x, dict)}
            leak = s.get("leakage_inductance_h")
            cap = s.get("parasitic_capacitance_f")
            leak_rec = records.get("parasitic.leakage_inductance") or {}
            cap_rec = records.get("parasitic.parasitic_capacitance") or {}
            ok = leak is None and cap is None and leak_rec.get("status") == "UNVERIFIED" and cap_rec.get("status") == "UNVERIFIED"
            return _check(
                "calc.no_fabricated_parasitics.design_theory", "independent_calc",
                "design_theory keeps leakage/parasitic capacitance UNVERIFIED (no fabricated values)",
                "PASS" if ok else "FAIL",
                f"leakage={leak!r} ({leak_rec.get('status')}), capacitance={cap!r} ({cap_rec.get('status')})",
                module="design_theory.py", hardware=HARDWARE_STATUS,
            )

        checks.append(_call_module_check(
            "calc.no_fabricated_parasitics.design_theory",
            "design_theory keeps leakage/parasitic capacitance UNVERIFIED (no fabricated values)",
            root, "theory", "design_theory.py", _theory_no_fabricated_parasitics,
        ))

    if task_key == "thermal":
        def _thermal_calc(mod: Any) -> dict[str, Any]:
            simple = {
                "id": "QA-THERMAL-SIMPLE",
                "ambient_c": 25.0,
                "max_temp_c": 100.0,
                "thermal": {
                    "ambient_c": 25.0,
                    "edges": [{"node_a": "winding", "node_b": "ambient", "rth_k_per_w": 2.0}],
                    "losses": {"p_cu_w": 10.0, "p_core_w": 0.0, "p_via_w": 0.0, "p_other_w": 0.0},
                    "loss_nodes": {"p_cu_w": "winding", "p_core_w": "winding", "p_via_w": "winding", "p_other_w": "winding"},
                },
            }
            exp = independent_delta_t(2.0, 10.0, 25.0)
            res = mod.analyze_thermal(simple)
            r = res.get("result") or {}
            hotspot = res.get("hotspot") or {}
            rises = r.get("node_rises_k") or {}
            temps = r.get("node_temperatures_c") or {}
            vals = {
                "temperature_rise_k": rises.get("winding"),
                "max_rise_k": r.get("max_rise_k"),
                "hotspot_temperature_c": hotspot.get("temperature_c", temps.get("winding")),
                "hotspot_temperature_rise_k": hotspot.get("temperature_rise_k", rises.get("winding")),
            }
            expected = {
                "temperature_rise_k": exp["temperature_rise_k"],
                "max_rise_k": exp["temperature_rise_k"],
                "hotspot_temperature_c": exp["hotspot_c"],
                "hotspot_temperature_rise_k": exp["temperature_rise_k"],
            }
            errs = {k: (_rel_error(vals[k], expected[k]) if _is_finite_number(vals[k]) else None) for k in expected}
            ok = all(v is not None and v <= 1e-9 for v in errs.values())
            return _check(
                "calc.delta_t.thermal_coupled", "independent_calc",
                "Independent dT=Rth*P vs thermal_coupled",
                "PASS" if ok else "FAIL",
                f"winding rise={vals['temperature_rise_k']!r} K, hotspot={vals['hotspot_temperature_c']!r} C; expected rise 20.0 K at ambient 25 C -> 45.0 C",
                module="thermal_coupled.py",
                reference={"rth_k_per_w": 2.0, "power_w": 10.0, "ambient_c": 25.0},
                expected=expected, actual=vals,
                relative_errors=errs, thermal_status=res.get("status"), hardware=HARDWARE_STATUS,
            )

        checks.append(_call_module_check(
            "calc.delta_t.thermal_coupled",
            "Independent dT=Rth*P vs thermal_coupled",
            root, "thermal", "thermal_coupled.py", _thermal_calc,
        ))

    if task_key == "loss":
        def _loss_dowell(mod: Any) -> dict[str, Any]:
            res = mod.analyze_losses(copy.deepcopy(base_project))
            s = res.get("summary") or {}
            if s.get("copper_model_method") != "classical_fallback":
                return _check("calc.dowell_classical.loss_analyzer", "independent_calc",
                              "Independent Dowell classical F_R vs loss_analyzer", "UNVERIFIED",
                              f"loss_analyzer method={s.get('copper_model_method')!r}; hand check covers classical_fallback only",
                              module="loss_analyzer.py")
            t = s.get("thickness_m")
            f = s.get("frequency_hz")
            m = s.get("m_layers_classical_equivalent")
            rho = s.get("rho_ohm_m")
            if not all(_is_finite_number(x) for x in (t, f, m, rho)):
                return _check("calc.dowell_classical.loss_analyzer", "independent_calc",
                              "Independent Dowell classical F_R vs loss_analyzer", "UNVERIFIED",
                              "loss_analyzer summary missing thickness/frequency/m/rho")
            exp = independent_dowell_fr(float(t), float(f), float(rho), int(m))
            actual = s.get("f_r_total")
            e = _rel_error(actual, exp) if _is_finite_number(actual) else None
            ok = e is not None and e <= 1e-6
            return _check(
                "calc.dowell_classical.loss_analyzer", "independent_calc",
                "Independent Dowell classical F_R vs loss_analyzer",
                "PASS" if ok else "FAIL",
                f"F_R={actual!r} expected={exp:.12f} (t={t}, f={f}, rho={rho}, m={m})",
                module="loss_analyzer.py", expected=exp, actual=actual, relative_error=e,
                inputs={"thickness_m": t, "frequency_hz": f, "rho_ohm_m": rho, "m_layers": m},
                loss_status=res.get("status"), hardware=HARDWARE_STATUS,
            )

        checks.append(_call_module_check(
            "calc.dowell_classical.loss_analyzer",
            "Independent Dowell classical F_R vs loss_analyzer",
            root, "loss", "loss_analyzer.py", _loss_dowell,
        ))

        def _loss_monotonic(mod: Any) -> dict[str, Any]:
            sweep = copy.deepcopy(base_project)
            winding = dict(sweep.get("winding") or {})
            winding["sigma_s_m"] = VIA_REF_SIGMA_S_M
            sweep["winding"] = winding
            f_list = [1.0, 50e3, 100e3, 200e3, 400e3]
            f_fr: list[float] = []
            for f in f_list:
                p = copy.deepcopy(sweep)
                p["frequency_hz"] = f
                p["switching_frequency_hz"] = f
                r = mod.analyze_losses(p)
                fr = (r.get("summary") or {}).get("f_r_total")
                if not _is_finite_number(fr):
                    return _check("calc.dowell_monotonicity.loss_analyzer", "independent_calc",
                                  "Dowell limits and monotonicity vs loss_analyzer", "UNVERIFIED",
                                  f"f_r_total unavailable at f={f}", module="loss_analyzer.py")
                f_fr.append(float(fr))
            t_fr: list[float] = []
            for t in (35e-6, 70e-6, 140e-6):
                p = copy.deepcopy(sweep)
                p["winding"] = dict(p.get("winding") or {})
                p["winding"]["foil_thickness_m"] = t
                p["frequency_hz"] = 200e3
                p["switching_frequency_hz"] = 200e3
                r = mod.analyze_losses(p)
                fr = (r.get("summary") or {}).get("f_r_total")
                if not _is_finite_number(fr):
                    return _check("calc.dowell_monotonicity.loss_analyzer", "independent_calc",
                                  "Dowell limits and monotonicity vs loss_analyzer", "UNVERIFIED",
                                  f"f_r_total unavailable at t={t}", module="loss_analyzer.py")
                t_fr.append(float(fr))
            low_ok = abs(f_fr[0] - 1.0) <= 1e-3
            f_mono = all(b > a for a, b in zip(f_fr[1:], f_fr[2:]))
            t_mono = all(b > a for a, b in zip(t_fr, t_fr[1:]))
            ok = low_ok and f_mono and t_mono
            return _check(
                "calc.dowell_monotonicity.loss_analyzer", "independent_calc",
                "Dowell limits and monotonicity vs loss_analyzer",
                "PASS" if ok else "FAIL",
                f"F_R(f->0)={f_fr[0]:.9f} (limit 1); f-sweep={['%.6f' % v for v in f_fr]}; t-sweep={['%.6f' % v for v in t_fr]}",
                module="loss_analyzer.py",
                frequencies_hz=f_list, f_r_by_frequency=f_fr, thicknesses_m=[35e-6, 70e-6, 140e-6], f_r_by_thickness=t_fr,
                low_frequency_limit_ok=low_ok, frequency_monotonic_ok=f_mono, thickness_monotonic_ok=t_mono,
                relative_errors={},
                hardware=HARDWARE_STATUS,
            )

        checks.append(_call_module_check(
            "calc.dowell_monotonicity.loss_analyzer",
            "Dowell limits and monotonicity vs loss_analyzer",
            root, "loss", "loss_analyzer.py", _loss_monotonic,
        ))

        def _loss_copper_temp(mod: Any) -> dict[str, Any]:
            r20 = mod.analyze_losses(copy.deepcopy(base_project), {"copper_temperature_c": 20.0})
            r100 = mod.analyze_losses(copy.deepcopy(base_project), {"copper_temperature_c": 100.0})
            s20, s100 = r20.get("summary") or {}, r100.get("summary") or {}
            rho20 = independent_copper_rho(20.0)
            rho100 = independent_copper_rho(100.0)
            ratio_exp = rho100 / rho20
            errs = {
                "rho_20c": _rel_error(s20.get("rho_ohm_m"), rho20) if _is_finite_number(s20.get("rho_ohm_m")) else None,
                "rho_100c": _rel_error(s100.get("rho_ohm_m"), rho100) if _is_finite_number(s100.get("rho_ohm_m")) else None,
            }
            p_ratio = None
            if _is_finite_number(s20.get("p_dc_total_w")) and _is_finite_number(s100.get("p_dc_total_w")) and float(s20["p_dc_total_w"]) != 0:
                p_ratio = float(s100["p_dc_total_w"]) / float(s20["p_dc_total_w"])
            errs["p_dc_ratio"] = _rel_error(p_ratio, ratio_exp) if p_ratio is not None else None
            pcu_inc = None
            if _is_finite_number(s20.get("p_cu_total_w")) and _is_finite_number(s100.get("p_cu_total_w")):
                pcu_inc = float(s100["p_cu_total_w"]) > float(s20["p_cu_total_w"])
            ok = all(v is not None and v <= 1e-6 for v in errs.values()) and pcu_inc is True
            return _check(
                "calc.copper_temp.loss_analyzer", "independent_calc",
                "Independent copper-loss temperature correction (rho ratio 1.3144) vs loss_analyzer",
                "PASS" if ok else "FAIL",
                f"rho20={s20.get('rho_ohm_m')!r} expected={rho20:.9e}; rho100={s100.get('rho_ohm_m')!r} expected={rho100:.9e}; p_dc ratio={p_ratio!r} expected={ratio_exp!r}; p_cu increases={pcu_inc}",
                module="loss_analyzer.py",
                expected={"rho_20c_ohm_m": rho20, "rho_100c_ohm_m": rho100, "p_dc_ratio_100_over_20": ratio_exp},
                actual={"rho_20c_ohm_m": s20.get("rho_ohm_m"), "rho_100c_ohm_m": s100.get("rho_ohm_m"), "p_dc_ratio": p_ratio,
                        "p_cu_20c_w": s20.get("p_cu_total_w"), "p_cu_100c_w": s100.get("p_cu_total_w")},
                relative_errors=errs, hardware=HARDWARE_STATUS,
            )

        checks.append(_call_module_check(
            "calc.copper_temp.loss_analyzer",
            "Independent copper-loss temperature correction (rho ratio 1.3144) vs loss_analyzer",
            root, "loss", "loss_analyzer.py", _loss_copper_temp,
        ))

        def _loss_duty(mod: Any) -> dict[str, Any]:
            probe = copy.deepcopy(base_project)
            winding = dict(probe.get("winding") or {})
            winding["current_waveform"] = {"type": "rectangular", "i_amplitude_a": 10.0, "duty": 0.4, "max_harmonic": 100}
            probe["winding"] = winding
            res = mod.analyze_losses(probe)
            h = res.get("harmonics") or {}
            waveform = h.get("waveform") or {}
            exp = independent_rect_pulse(10.0, 0.4)
            comps = h.get("components") or []
            first = next((c for c in comps if isinstance(c, dict) and c.get("h") == 1), None)
            h5 = next((c for c in comps if isinstance(c, dict) and c.get("h") == 5), None)
            vals = {
                "rms_a": waveform.get("expected_time_domain_rms_a"),
                "dc_a": (h.get("dc") or {}).get("i_dc_a"),
                "fundamental_rms_a": first.get("i_rms_a") if first else h.get("fundamental_a"),
                "h5_rms_a": h5.get("i_rms_a") if h5 else 0.0,
            }
            expected = {
                "rms_a": exp["rms_a"],
                "dc_a": exp["dc_a"],
                "fundamental_rms_a": exp["fundamental_rms_a"],
                "h5_rms_a": 0.0,
            }
            errs = {}
            for k in ("rms_a", "dc_a", "fundamental_rms_a"):
                errs[k] = _rel_error(vals[k], expected[k]) if _is_finite_number(vals[k]) else None
            h5_ok = _is_finite_number(vals["h5_rms_a"]) and abs(float(vals["h5_rms_a"])) <= 1e-9 * max(1.0, float(expected["rms_a"]))
            ok = all(v is not None and v <= 1e-6 for v in errs.values()) and h5_ok
            return _check(
                "calc.duty_harmonics.loss_analyzer", "independent_calc",
                "Independent rectangular-pulse duty DC/RMS/fundamental vs loss_analyzer harmonics",
                "PASS" if ok else "FAIL",
                f"rms={vals['rms_a']!r} expected={expected['rms_a']!r}; dc={vals['dc_a']!r} expected={expected['dc_a']!r}; fundamental={vals['fundamental_rms_a']!r} expected={expected['fundamental_rms_a']!r}; h5_null_ok={h5_ok}",
                module="loss_analyzer.py", reference={"amplitude_a": 10.0, "duty": 0.4},
                expected=expected, actual=vals, relative_errors=errs,
                harmonics_source=h.get("source"), hardware=HARDWARE_STATUS,
            )

        checks.append(_call_module_check(
            "calc.duty_harmonics.loss_analyzer",
            "Independent rectangular-pulse duty DC/RMS/fundamental vs loss_analyzer harmonics",
            root, "loss", "loss_analyzer.py", _loss_duty,
        ))

    if task_key == "winding":
        def _winding_dowell(mod: Any) -> dict[str, Any]:
            res = mod.design_winding(copy.deepcopy(base_project))
            dow = res.get("dowell") or {}
            classical = dow.get("classical") or {}
            inputs = dow.get("inputs") or {}
            if not classical or dow.get("status") == "UNVERIFIED":
                return _check("calc.dowell_classical.winding_designer", "independent_calc",
                              "Independent Dowell classical F_R vs winding_designer", "UNVERIFIED",
                              f"winding_designer dowell status={dow.get('status')!r}, missing={dow.get('missing')}")
            t = inputs.get("copper_thickness_m")
            f = inputs.get("frequency_hz")
            rho = inputs.get("rho_ohm_m")
            m = classical.get("m_layers") or dow.get("classical", {}).get("m_layers")
            if not all(_is_finite_number(x) for x in (t, f, rho, m)):
                return _check("calc.dowell_classical.winding_designer", "independent_calc",
                              "Independent Dowell classical F_R vs winding_designer", "UNVERIFIED",
                              "winding_designer dowell inputs missing thickness/frequency/rho/m_layers")
            exp = independent_dowell_fr(float(t), float(f), float(rho), int(m))
            actual = classical.get("f_r")
            e = _rel_error(actual, exp) if _is_finite_number(actual) else None
            ok = e is not None and e <= 1e-6
            return _check(
                "calc.dowell_classical.winding_designer", "independent_calc",
                "Independent Dowell classical F_R vs winding_designer",
                "PASS" if ok else "FAIL",
                f"F_R={actual!r} expected={exp:.12f} (t={t}, f={f}, rho={rho}, m={m})",
                module="winding_designer.py", expected=exp, actual=actual, relative_error=e,
                inputs={"thickness_m": t, "frequency_hz": f, "rho_ohm_m": rho, "m_layers": m},
                dowell_status=dow.get("status"), winding_status=res.get("status"), hardware=HARDWARE_STATUS,
            )

        checks.append(_call_module_check(
            "calc.dowell_classical.winding_designer",
            "Independent Dowell classical F_R vs winding_designer",
            root, "winding", "winding_designer.py", _winding_dowell,
        ))

    return checks


def _global_independent_checks(root: Path) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    sc = _selfcheck_constants()
    checks.append(_check(
        "qa.selfcheck.independent_formulas", "independent_calc",
        "QA independent formula self-check against literal hand constants",
        "PASS" if sc["ok"] else "FAIL",
        f"{sc['cases']} hand-constant cases; max relative error={sc['max_relative_error']:.3e}" + ("" if sc["ok"] else f"; errors={sc['errors'][:3]}"),
        max_relative_error=sc["max_relative_error"], errors=sc["errors"],
    ))
    # Self-check L4 template/quarantine behaviour in memory only (no DB write).
    template = l4_template()
    synth_plain = _import_l4_core(_fixture_record(synthetic=True), None, False, False)
    synth_demo = _import_l4_core(_fixture_record(synthetic=True), None, False, True)
    measured = _import_l4_core(_fixture_record(synthetic=False), None, False, False)
    template_sections = {s.get("section_id") for s in template.get("measurement_sections", [])}
    required_sections = {"dc_resistance", "ac_resistance", "lcr_short_leakage", "lcr_open_magnetizing", "lcr_table",
                         "oscilloscope_waveform", "temperature", "efficiency"}
    problems: list[str] = []
    if template.get("contains_real_measurements") is not False:
        problems.append("template contains_real_measurements is not False")
    if template.get("approval_state") != "PENDING" or template.get("hardware_status") != HARDWARE_STATUS:
        problems.append("template approval/hardware state wrong")
    if not required_sections <= template_sections:
        problems.append(f"template sections missing: {sorted(required_sections - template_sections)}")
    if synth_plain["status"] != "SYNTHETIC_QUARANTINED" or synth_plain["ok"] is not False:
        problems.append(f"synthetic quarantine failed: {synth_plain['status']} ok={synth_plain['ok']}")
    if synth_demo["status"] != "SYNTHETIC_DEMO_ONLY" or synth_demo["ok"] is not True or synth_demo["formal_acceptance"] is not False:
        problems.append(f"synthetic demo handling failed: {synth_demo['status']} ok={synth_demo['ok']}")
    if measured["status"] != "UNVERIFIED_L4_IMPORT" or measured["ok"] is not True or measured["formal_acceptance"] is not False:
        problems.append(f"preflight measured fixture handling failed: {measured['status']} ok={measured['ok']} errors={measured['errors'][:2]}")
    checks.append(_check(
        "qa.selfcheck.l4_template_and_quarantine", "l4_intake",
        "QA self-check: blank L4 template, synthetic quarantine and UNVERIFIED preflight import",
        "PASS" if not problems else "FAIL",
        "template has no real values; synthetic -> SYNTHETIC_QUARANTINED; demo_synthetic -> SYNTHETIC_DEMO_ONLY; measured preflight -> UNVERIFIED_L4_IMPORT"
        if not problems else "; ".join(problems[:4]),
        problems=problems,
    ))
    # LLC resonance independent check (existing analytical dependency, read-only).
    tank = independent_llc_tank(10e-6, 100e-6, 100e-9)
    try:
        from planarmag.analytical import llc as llc_mod  # lazy import; existing library, read-only
        params = llc_mod.llc_fha_tank_parameters(lr_h=10e-6, lm_h=100e-6, cr_f=100e-9)
        actual = {
            "fr_hz": getattr(params, "fr_hz", None),
            "fp_hz": getattr(params, "fp_hz", None),
            "k_ratio": getattr(params, "k_ratio", None),
            "zr_ohm": getattr(params, "zr_ohm", None),
        }
        errs = {k: (_rel_error(actual[k], tank[k]) if _is_finite_number(actual[k]) else None) for k in tank}
        ok = all(v is not None and v <= 1e-9 for v in errs.values())
        checks.append(_check(
            "calc.resonance.llc_analytical", "independent_calc",
            "Independent LLC resonant frequencies vs analytical.llc dependency",
            "PASS" if ok else "FAIL",
            f"fr={actual['fr_hz']!r} expected={tank['fr_hz']:.9f} Hz; fp={actual['fp_hz']!r} expected={tank['fp_hz']:.9f} Hz; zr={actual['zr_ohm']!r}",
            module="planarmag.analytical.llc (existing dependency; no Studio module exposes LLC resonance yet)",
            expected=tank, actual=actual, relative_errors=errs,
            note="No Studio module currently exposes LLC/duty resonance API; check covers the read-only analytical dependency and hand formula.",
        ))
    except Exception as exc:
        checks.append(_check(
            "calc.resonance.llc_analytical", "independent_calc",
            "Independent LLC resonant frequencies vs analytical.llc dependency",
            "UNVERIFIED",
            f"analytical.llc unavailable: {type(exc).__name__}: {_short(exc, 160)}",
            module="planarmag.analytical.llc", expected=tank,
        ))
    return checks


# ---------------------------------------------------------------------------
# Validation matrix (20 V1 task roles / acceptance template)
# ---------------------------------------------------------------------------


def _normalize_status(value: Any) -> tuple[str, Any, str | None]:
    notes = None
    raw = value
    if isinstance(value, Mapping):
        raw = value.get("status", value.get("state"))
        notes = value.get("notes") or value.get("note") or value.get("evidence")
    if not isinstance(raw, str):
        return "UNVERIFIED", raw, notes
    token = raw.strip().upper()
    if token in {"VERIFIED", "PASS", "PASSED", "COMPLETED", "OK"}:
        return "VERIFIED", raw, notes
    if token in {"FAILED", "FAIL", "ERROR"}:
        return "FAILED", raw, notes
    return "UNVERIFIED", raw, notes


def build_validation_matrix(
    module_status: dict | None = None,
    *,
    root: str | Path | None = None,
) -> dict[str, Any]:
    """V1 20-task role / acceptance matrix; never hard-codes PASS/VERIFIED."""
    root_p = Path(root).resolve() if root is not None else _project_root()
    passed: dict[str, Any] = {}
    if module_status is not None:
        if not isinstance(module_status, Mapping):
            raise ValueError("module_status must be a dict or None")
        passed = dict(module_status)
    # Map passed keys to task keys.
    declared_by_key: dict[str, dict[str, Any]] = {}
    ignored_keys: list[str] = []
    for raw_key, raw_val in passed.items():
        low = str(raw_key).strip().lower()
        key = _ALIAS_INDEX.get(low)
        if key is None:
            stem = Path(str(raw_key)).stem.lower()
            key = _ALIAS_INDEX.get(stem)
        if key is None:
            ignored_keys.append(str(raw_key))
            continue
        norm, raw_status, notes = _normalize_status(raw_val)
        declared_by_key[key] = {"normalized": norm, "raw": raw_status, "notes": notes}
    entries: list[dict[str, Any]] = []
    counts = {"VERIFIED": 0, "FAILED": 0, "UNVERIFIED": 0}
    for task in _TASK_SPECS:
        key = task["key"]
        files = _find_task_files(task, root_p)
        # API check
        scans = [_scan_module_file(p) for p in files["module_paths"]]
        all_symbols = {sym for s in scans for sym in s["symbols"]}
        api_expected: list[str] = []
        api_missing: list[str] = []
        if task.get("module_file_api"):
            api_expected = [sym for syms in task["module_file_api"].values() for sym in syms]
            for fname, syms in task["module_file_api"].items():
                found_syms = next((set(s["symbols"]) for s in scans if s["path"] == fname), set())
                for sym in syms:
                    if sym not in found_syms:
                        api_missing.append(sym)
        elif task.get("api_any"):
            api_expected = list(task["api_any"])
            if not any(sym in all_symbols for sym in api_expected):
                api_missing = list(api_expected)
        else:
            api_expected = list(task.get("api", []))
            api_missing = [sym for sym in api_expected if sym not in all_symbols]
        parse_errors = [f"{s['path']}: {s['parse_error']}" for s in scans if s["parse_error"]]
        # Required deliverable gaps.
        missing_required: list[str] = []
        modules_required = bool(task.get("modules") or task.get("module_globs"))
        docs_required = bool(task.get("doc_globs")) and bool(task.get("docs_required", True))
        tests_required = bool(task.get("test_globs"))
        extra_required = bool(task.get("extra_files")) and bool(task.get("extra_required", True))
        if modules_required:
            if files["missing_module_files"]:
                missing_required.extend(f"module:{m}" for m in files["missing_module_files"])
            if not files["modules"]:
                missing_required.append("modules:none_found")
        if tests_required and not files["tests"]:
            missing_required.append("tests:none_found")
        if docs_required and not files["docs"]:
            missing_required.append("docs:none_found")
        if extra_required and files["missing_extra_files"]:
            missing_required.extend(f"extra:{m}" for m in files["missing_extra_files"])
        # Also require at least one test when tests_required true even if globs found.
        if parse_errors:
            missing_required.append("syntax_errors")
        if not files["modules"] and not files["extra_files"]:
            disk_state = "MISSING"
        elif missing_required:
            disk_state = "PARTIAL"
        else:
            disk_state = "PRESENT"
        declared = declared_by_key.get(key)
        notes_list: list[str] = []
        if declared:
            if declared.get("notes"):
                notes_list.append(f"passed_in_note: {_short(declared['notes'], 200)}")
            if declared["normalized"] == "FAILED":
                status = "FAILED"
                source = "passed_in"
            elif declared["normalized"] == "VERIFIED":
                if disk_state == "PRESENT" and not api_missing:
                    status = "VERIFIED"
                    source = "passed_in_with_disk_evidence"
                else:
                    status = "UNVERIFIED"
                    source = "passed_in_downgraded"
                    notes_list.append(
                        "declared VERIFIED rejected/downgraded: "
                        + (f"deliverable gaps={missing_required}; " if missing_required else "")
                        + (f"api_missing={api_missing}" if api_missing else "")
                    )
            else:
                status = "UNVERIFIED"
                source = "passed_in"
        else:
            status = "UNVERIFIED"
            source = "disk_only_pending_verification" if disk_state == "PRESENT" else "disk_only_missing_or_partial"
        counts[status] += 1
        entries.append(
            {
                "task_id": task["task_id"],
                "key": key,
                "role": task["role"],
                "status": status,
                "status_source": source,
                "disk_state": disk_state,
                "declared_status": declared["raw"] if declared else None,
                "deliverables": {
                    "modules": files["modules"],
                    "extra_files": files["extra_files"],
                    "docs": files["docs"],
                    "tests": files["tests"],
                },
                "missing_required": missing_required,
                "api_expected": api_expected,
                "api_found": [sym for sym in api_expected if sym not in api_missing] if not task.get("api_any") else sorted(set(api_expected) & all_symbols),
                "api_missing": api_missing,
                "syntax_errors": parse_errors,
                "hardware_status": HARDWARE_STATUS,
                "acceptance": task["acceptance"],
                "notes": notes_list,
            }
        )
    if counts["FAILED"] > 0:
        overall = "FAILED"
    elif entries and all(e["status"] == "VERIFIED" for e in entries):
        overall = "VERIFIED"
    else:
        overall = "UNVERIFIED"
    return _json_safe(
        {
            "schema_version": SCHEMA_VERSION,
            "kind": "v1_validation_matrix",
            "generated_at": _utc_now(),
            "hardware_status": HARDWARE_STATUS,
            "overall_status": overall,
            "task_count": len(entries),
            "status_counts": counts,
            "tasks": entries,
            "passed_in_keys_used": sorted(declared_by_key.keys()),
            "ignored_module_status_keys": ignored_keys,
            "disclaimer": (
                "Validation matrix is an acceptance/status template only. Disk presence proves deliverables exist; "
                "it does not prove physics correctness, solver validation or hardware release. VERIFIED is only "
                "shown when passed-in evidence is supplied for a task whose deliverables exist; hardware NOT_RELEASED."
            ),
        }
    )


# ---------------------------------------------------------------------------
# QA report writer (confined to artifacts/v1_studio/qa/)
# ---------------------------------------------------------------------------


def _render_markdown_report(result: Mapping[str, Any]) -> str:
    lines: list[str] = []
    lines.append("# PM-DOS Studio V1 QA 报告（自动生成）")
    lines.append("")
    lines.append(f"- 生成时间: {result.get('generated_at')}")
    lines.append(f"- 总体状态: **{result.get('status')}**")
    lines.append(f"- 硬件状态: **{result.get('hardware_status', HARDWARE_STATUS)}**")
    summary = result.get("summary") or {}
    counts = summary.get("by_status") or {}
    lines.append(f"- 检查计数: total={summary.get('total')} PASS={counts.get('PASS', 0)} FAIL={counts.get('FAIL', 0)} WARN={counts.get('WARN', 0)} UNVERIFIED={counts.get('UNVERIFIED', 0)}")
    if result.get("missing_modules"):
        lines.append(f"- 缺失/未完成模块: {', '.join(result.get('missing_modules', []))}")
    lines.append("")
    lines.append("> 研究用途 · 硬件 NOT_RELEASED。软件检查通过仅证明所测行为，不代表全项目/物理/硬件验证通过。")
    lines.append("")
    lines.append("## 检查列表")
    lines.append("")
    lines.append("| ID | 类别 | 状态 | 名称 | 详情 |")
    lines.append("|---|---|---|---|---|")
    for chk in result.get("checks", []):
        detail = str(chk.get("detail", "")).replace("|", "\\|").replace("\n", " ")
        if len(detail) > 240:
            detail = detail[:237] + "..."
        lines.append(f"| `{chk.get('id')}` | {chk.get('category')} | {chk.get('status')} | {chk.get('name')} | {detail} |")
    lines.append("")
    if result.get("limitations"):
        lines.append("## 局限与未验证项")
        lines.append("")
        for item in result["limitations"]:
            lines.append(f"- {item}")
        lines.append("")
    return "\n".join(lines) + "\n"


def write_qa_report(
    result: Mapping[str, Any],
    out_path: str | Path,
    *,
    qa_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Atomically write a QA report/JSON only inside artifacts/v1_studio/qa/."""
    if not isinstance(result, Mapping):
        raise ValueError("result must be a mapping")
    base = Path(qa_dir).resolve() if qa_dir is not None else (_project_root() / QA_OUT_SUBDIR).resolve()
    base.mkdir(parents=True, exist_ok=True)
    raw = Path(out_path)
    target = raw.resolve() if raw.is_absolute() else (base / raw).resolve()
    if target == base or not target.is_relative_to(base):
        raise ValueError("write_qa_report may only write inside artifacts/v1_studio/qa/")
    if target.exists() and target.is_dir():
        raise ValueError("out_path must be a file path, not a directory")
    target.parent.mkdir(parents=True, exist_ok=True)
    safe = _json_safe(dict(result))
    if target.suffix.lower() in {".md", ".markdown"}:
        text = _render_markdown_report(safe)
    else:
        text = json.dumps(safe, ensure_ascii=False, indent=2, allow_nan=False, sort_keys=False)
    data = text.encode("utf-8")
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, target)
    return {
        "ok": True,
        "path": str(target),
        "bytes": len(data),
        "sha256": _sha256_bytes(data),
        "format": "markdown" if target.suffix.lower() in {".md", ".markdown"} else "json",
    }


# ---------------------------------------------------------------------------
# Main QA orchestrator
# ---------------------------------------------------------------------------


def _overall_status(checks: Sequence[Mapping[str, Any]]) -> str:
    statuses = [c["status"] for c in checks]
    if any(s == "FAIL" for s in statuses):
        return "FAILED"
    if checks and all(s == "PASS" for s in statuses):
        return "VERIFIED"
    return "UNVERIFIED"


def run_qa_checks(
    project: dict | None = None,
    modules: list[str] | None = None,
    *,
    run_tests: bool = False,
    test_modules: list[str] | None = None,
    test_timeout_s: float = 240.0,
    root: str | Path | None = None,
) -> dict[str, Any]:
    """Run read-only independent/static/dynamic QA over Studio V1 modules.

    ``modules`` selects module keys/ids/file names (``None`` = all 20 tasks).
    Missing modules are listed and yield ``UNVERIFIED`` checks (never a crash
    and never an overall ``VERIFIED``).  ``status`` is three-state:
    ``FAILED`` if any check fails, ``VERIFIED`` only when every check passes
    (including executed regression tests), otherwise ``UNVERIFIED``.
    """
    root_p = Path(root).resolve() if root is not None else _project_root()
    base_project, project_source, project_note = _load_project_for_qa(project, root_p)
    selected_keys, unknown_modules = _resolve_module_keys(modules)
    checks: list[dict[str, Any]] = []
    if project_note:
        checks.append(_check("project.input", "module_inventory", "Project input", "WARN", project_note))
    for name in unknown_modules:
        checks.append(_check(f"module.{name}.requested", "module_inventory", f"Requested module {name!r}",
                             "UNVERIFIED", f"unrecognized module identifier {name!r}; not in 20-task registry"))

    module_reports: dict[str, Any] = {}
    missing_modules: list[str] = []
    for key in selected_keys:
        task = _TASK_BY_KEY[key]
        inv_checks, inv_info = _module_inventory_checks(task, root_p)
        checks.extend(inv_checks)
        files = inv_info["files"]
        present = bool(files["modules"] or files.get("extra_files"))
        module_reports[key] = {
            "task_id": task["task_id"],
            "role": task["role"],
            "present": present,
            "modules": files["modules"],
            "missing_module_files": files["missing_module_files"],
            "extra_files": files.get("extra_files", []),
            "missing_extra_files": files.get("missing_extra_files", []),
            "docs": files["docs"],
            "tests": files["tests"],
            "disk_state": "PRESENT" if present and not files["missing_module_files"] and not files.get("missing_extra_files") else ("PARTIAL" if present else "MISSING"),
        }
        if not present:
            missing_modules.append(key)
        # Dynamic independent hand-calc checks for task keys that have them.
        if key in {"via", "theory", "thermal", "loss", "winding"}:
            checks.extend(_calc_checks_for_task(key, root_p, base_project))

    # Global independent formula + LLC dependency checks.
    checks.extend(_global_independent_checks(root_p))

    # Data authenticity / provenance checks (global, always run).
    checks.append(_check_l4_count(root_p))
    leakage = _evaluate_training_leakage(root_p)
    if not leakage["available"]:
        checks.append(_check("data.training_leakage", "data_leakage",
                             "V1 DataLab training data leakage / duplicate physical design / grid checks",
                             "UNVERIFIED", "V1 DataLab research.sqlite not present; leakage check not executed",
                             details=leakage["details"]))
        checks.append(_check("data.unverified_not_in_training", "data_authenticity",
                             "Unverified samples are not used in dataset/training",
                             "UNVERIFIED", "V1 DataLab research.sqlite not present"))
    else:
        if leakage["failures"]:
            checks.append(_check("data.training_leakage", "data_leakage",
                                 "V1 DataLab training data leakage / duplicate physical design / grid checks",
                                 "FAIL", "; ".join(leakage["failures"][:4]),
                                 failures=leakage["failures"], warnings=leakage["warnings"], counts=leakage["counts"]))
        elif leakage["warnings"]:
            checks.append(_check("data.training_leakage", "data_leakage",
                                 "V1 DataLab training data leakage / duplicate physical design / grid checks",
                                 "UNVERIFIED", "; ".join(leakage["warnings"][:4]),
                                 failures=[], warnings=leakage["warnings"], counts=leakage["counts"]))
        else:
            cnt = leakage["counts"]
            checks.append(_check("data.training_leakage", "data_leakage",
                                 "V1 DataLab training data leakage / duplicate physical design / grid checks",
                                 "PASS",
                                 f"datasets={cnt.get('dataset_count')}, data_lab_models={cnt.get('data_lab_model_count')}: no train/eval family overlap, no duplicate physical design or grid across splits, model train/eval ids disjoint; documented overlaps reported",
                                 failures=[], warnings=[], counts=cnt))
        # Unverified-not-in-training check derived independently.
        state = _load_datlab_state(root_p)
        if state is None or "error" in state:
            checks.append(_check("data.unverified_not_in_training", "data_authenticity",
                                 "Unverified samples are not used in dataset/training",
                                 "UNVERIFIED", "V1 DataLab DB missing or unreadable"))
        else:
            samples = state["samples"]
            unverified_ids = {str(s["origin_sample_id"]) for s in samples if int(s.get("verified") or 0) != 1}
            datasets = state["datasets"]
            models = [m for m in state["models"] if m.get("kind") == "data_lab"]
            used_unverified: list[str] = []
            dataset_used: set[str] = set()
            for ds in datasets:
                ss = _parse_json_maybe(ds.get("split_summary_json")) or {}
                for block in ss.values():
                    if isinstance(block, dict):
                        for sid in block.get("sample_ids") or []:
                            dataset_used.add(str(sid))
                            if str(sid) in unverified_ids:
                                used_unverified.append(str(sid))
                for sid in (_parse_json_maybe(ds.get("sample_ids_json")) or []):
                    dataset_used.add(str(sid))
            for m in models:
                meta = _parse_json_maybe(m.get("metadata_json")) or {}
                if isinstance(meta, dict):
                    for k in ("training_sample_ids", "val_sample_ids", "test_sample_ids", "holdout_sample_ids", "fit_sample_ids"):
                        for sid in meta.get(k) or []:
                            if str(sid) in unverified_ids:
                                used_unverified.append(str(sid))
            used_unverified = sorted(set(used_unverified))
            if used_unverified:
                checks.append(_check("data.unverified_not_in_training", "data_authenticity",
                                     "Unverified samples are not used in dataset/training",
                                     "FAIL", f"unverified samples referenced: {used_unverified[:5]}",
                                     unverified_samples_in_db=len(unverified_ids), used_unverified=used_unverified[:10]))
            elif not datasets and not models:
                checks.append(_check("data.unverified_not_in_training", "data_authenticity",
                                     "Unverified samples are not used in dataset/training",
                                     "UNVERIFIED", "no datasets/data_lab models present to verify"))
            else:
                multi = [
                    m for m in models
                    if len({int(s.get("verified") or 0) for s in samples if str(s.get("origin_sample_id")) in set((_parse_json_maybe(m.get("metadata_json")) or {}).get("training_sample_ids") or [])}) != 1
                ]
                bad_multi = [m.get("model_uid") for m in multi]
                if bad_multi:
                    checks.append(_check("data.unverified_not_in_training", "data_authenticity",
                                         "Unverified samples are not used in dataset/training",
                                         "FAIL", f"training sets mix verified/unverified samples: {bad_multi[:3]}"))
                else:
                    checks.append(_check("data.unverified_not_in_training", "data_authenticity",
                                         "Unverified samples are not used in dataset/training",
                                         "PASS",
                                         f"unverified samples in DB={len(unverified_ids)}; none referenced by {len(datasets)} dataset(s) or {len(models)} data_lab model training/selection/evaluation ids",
                                         unverified_samples_in_db=len(unverified_ids), dataset_samples=len(dataset_used), data_lab_models=len(models)))
    checks.append(_check_datlab_labels_and_units(root_p))
    json_scan = _datlab_json_scan(root_p)
    if not json_scan["dir_exists"]:
        checks.append(_check("data.json_nonfinite_and_status", "data_authenticity",
                             "V1 DataLab artifacts JSON finite values, units and status fields",
                             "UNVERIFIED", "artifacts/v1_studio/data_lab directory not present"))
    else:
        problems = []
        if json_scan["bad"]:
            problems.append(f"{len(json_scan['bad'])} JSON file(s) with non-finite/invalid tokens: {json_scan['bad'][:3]}")
        if json_scan["status_violations"]:
            problems.append(f"{len(json_scan['status_violations'])} status/hardware violations: {json_scan['status_violations'][:3]}")
        if json_scan["unit_violations"]:
            problems.append(f"{len(json_scan['unit_violations'])} unit field violations: {json_scan['unit_violations'][:3]}")
        if json_scan["files"] == 0:
            checks.append(_check("data.json_nonfinite_and_status", "data_authenticity",
                                 "V1 DataLab artifacts JSON finite values, units and status fields",
                                 "UNVERIFIED", "no JSON artifacts found under data_lab"))
        else:
            checks.append(_check("data.json_nonfinite_and_status", "data_authenticity",
                                 "V1 DataLab artifacts JSON finite values, units and status fields",
                                 "FAIL" if problems else "PASS",
                                 "; ".join(problems[:4]) if problems else f"{json_scan['files']} JSON files strict-parsed: no NaN/Infinity; data_lab model statuses restricted to CANDIDATE_RESEARCH_ONLY/UNVERIFIED; hardware NOT_RELEASED; units present",
                                 scan=json_scan))
    checks.append(_check_pm020_consistency(root_p))

    # Optional regression test subset / summary.
    saved_log = root_p / "artifacts" / "v1_studio" / "qa" / "test_log.txt"
    saved_info: dict[str, Any] = {"path": str(saved_log), "exists": saved_log.exists()}
    if saved_log.exists():
        try:
            txt = saved_log.read_text(encoding="utf-8", errors="replace")
            m = re.search(r"Ran\s+(\d+)\s+tests?\s+in\s+([0-9.]+)s", txt)
            tail = [ln.strip() for ln in txt.strip().splitlines() if ln.strip()][-1] if txt.strip() else ""
            saved_info.update({"tests_ran": int(m.group(1)) if m else None, "duration_s": float(m.group(2)) if m else None,
                               "result_line": tail[:120], "log_chars": len(txt)})
        except Exception as exc:
            saved_info["error"] = f"{type(exc).__name__}: {_short(exc, 120)}"
    if run_tests:
        if test_modules is None:
            derived: list[str] = []
            for key in selected_keys:
                for tname in module_reports.get(key, {}).get("tests", []):
                    modname = "tests." + Path(tname).stem
                    if modname not in derived:
                        derived.append(modname)
            test_modules_resolved = derived
        else:
            test_modules_resolved = list(test_modules)
        test_summary = _run_test_subset(root_p, test_modules_resolved, timeout_s=test_timeout_s)
        test_summary["source"] = "live_run"
        test_summary["saved_log"] = saved_info
        if not test_summary.get("run"):
            t_status = "UNVERIFIED"
            t_detail = test_summary.get("error") or "test subset not executed"
        elif test_summary["status"] == "PASS":
            t_status = "PASS"
            t_detail = f"live unittest subset passed: {test_summary.get('tests_ran')} tests in {test_summary.get('duration_s')}s ({', '.join(test_summary.get('modules', []))})"
        else:
            t_status = "FAIL"
            t_detail = f"live unittest subset failed (returncode={test_summary.get('returncode')}): {test_summary.get('result_line')}"
        checks.append(_check("stability.regression_tests", "stability", "Selected regression test subset executed live",
                             t_status, t_detail, tests=test_summary))
    else:
        detail = "run_tests=False (default): regression tests not executed in this call"
        if saved_info.get("exists"):
            detail += f"; saved log present (not live evidence): {saved_info.get('result_line')}"
        test_summary = {
            "requested": False,
            "run": False,
            "status": "UNVERIFIED",
            "modules": list(test_modules or []),
            "source": "not_run",
            "saved_log": saved_info,
        }
        checks.append(_check("stability.regression_tests", "stability", "Selected regression test subset executed live",
                             "UNVERIFIED", detail, tests=test_summary))

    # Summaries and top-level result.
    checks_sorted = checks
    by_status = {s: 0 for s in ISSUE_STATUSES}
    by_category: dict[str, dict[str, int]] = {}
    for c in checks_sorted:
        by_status[c["status"]] = by_status.get(c["status"], 0) + 1
        cat = by_category.setdefault(c["category"], {s: 0 for s in ISSUE_STATUSES})
        cat[c["status"]] += 1
    overall = _overall_status(checks_sorted)
    l4_counts_now = _l4_counts(root_p)
    limitations = [
        "QA is offline and read-only: no FEMM/Maxwell/PLECS/AEDT/KiCad run, no RPC, no network, no database/model edit.",
        "Independent hand calculations cover L0 via/thermal/power/Dowell/copper-temperature/duty/LLC formulas only; they do not validate 3-D fields, thermal CFD, insulation, EMC or hardware.",
        "Missing or incomplete modules/deliverables yield UNVERIFIED checks and can never produce an overall VERIFIED status.",
        "Data leakage checks read V1 DataLab research.sqlite read-only; documented TEST/HOLDOUT and FIT/VAL family sharing is reported as info, while train/eval overlap, duplicate physical designs/grids across splits and unverified training samples are failures.",
        "Solver/live-solver evidence is not re-run or re-validated here; existing statuses/limitations remain as recorded in source artifacts.",
        "L4 real measurements remain 0; L4 template is blank, approvals PENDING; import never writes DB and never promotes records to VERIFIED.",
        "Hardware is NOT_RELEASED. Passing software QA never authorizes fabrication, energization, insulation or thermal qualification.",
    ]
    result = {
        "schema_version": SCHEMA_VERSION,
        "kind": KIND,
        "tool": "planarmag.studio.qa",
        "generated_at": _utc_now(),
        "root": str(root_p),
        "project_id": base_project.get("id") if isinstance(base_project, dict) else None,
        "project_source": project_source,
        "scope": "independent_studio_v1_qa_phase1",
        "status": overall,
        "hardware_status": HARDWARE_STATUS,
        "selected_modules": selected_keys,
        "unknown_modules": unknown_modules,
        "missing_modules": missing_modules,
        "modules": module_reports,
        "summary": {
            "total": len(checks_sorted),
            "by_status": by_status,
            "by_category": by_category,
            "failed_ids": [c["id"] for c in checks_sorted if c["status"] == "FAIL"],
            "warn_ids": [c["id"] for c in checks_sorted if c["status"] == "WARN"],
            "unverified_ids": [c["id"] for c in checks_sorted if c["status"] == "UNVERIFIED"],
            "passed_ids": [c["id"] for c in checks_sorted if c["status"] == "PASS"],
        },
        "checks": checks_sorted,
        "tests": test_summary,
        "l4": {
            "real_l4_total": l4_counts_now.get("real_l4_total"),
            "db_counts": l4_counts_now.get("db_counts"),
            "pm020_measurements": l4_counts_now.get("pm020_measurements"),
            "template_status": "TEMPLATE_NOT_MEASUREMENT",
            "template_approval_state": "PENDING",
            "calibration_performed": False,
            "hardware_status": HARDWARE_STATUS,
        },
        "regression_summary": {
            "requested": bool(run_tests),
            "run": bool(test_summary.get("run")),
            "status": test_summary.get("status"),
            "modules": test_summary.get("modules"),
            "tests_ran": test_summary.get("tests_ran"),
            "result_line": test_summary.get("result_line"),
            "source": test_summary.get("source"),
        },
        "limitations": limitations,
        "not_verified": [
            "Full-project test suite and final integrated acceptance (main controller runs after all agents finish).",
            "Real FEMM/Maxwell/PLECS live solver execution and physical validation.",
            "3-D field, 3-D thermal/CFD, insulation/EMC qualification and hardware release (NOT_RELEASED).",
            "Real L4 experimental measurements (repository real L4 count = 0; hardware NOT_RELEASED).",
        ],
        "statement": (
            "Three-state overall status: FAILED if any check fails; VERIFIED only if every executed check passes "
            "(including live regression tests); otherwise UNVERIFIED. Missing modules or unexecuted tests never yield VERIFIED."
        ),
    }
    return _json_safe(result)


__all__ = [
    "COPPER_ALPHA_20_PER_K",
    "COPPER_RHO_20_OHM_M",
    "HARDWARE_STATUS",
    "L4_MEASUREMENT_TYPES",
    "L4_QUANTITY_RULES",
    "MU_0_H_PER_M",
    "build_validation_matrix",
    "calibration_readiness",
    "import_l4_record",
    "independent_copper_rho",
    "independent_delta_t",
    "independent_dowell_fr",
    "independent_llc_tank",
    "independent_power_current_b",
    "independent_rect_pulse",
    "independent_skin_depth",
    "independent_via_barrel",
    "independent_via_rho",
    "l4_template",
    "run_qa_checks",
    "write_qa_report",
]
